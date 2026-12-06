"""
app.py - Flask application
============================================================
Marla — Karachi property, scored. HTTP layer.

Run locally:
    python app.py

Run in production:
    gunicorn -w 4 -k gthread --threads 4 -b 0.0.0.0:8000 "app:create_app()"

Design notes
------------
* App factory, so tests get an isolated instance.
* The AI analyst lives behind its own endpoint. It takes ~20s on a
  free-tier model, which is fine as progressive enhancement but
  unacceptable inside the main search request.
* Every handler returns JSON on error; nothing leaks a stack trace.
============================================================
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from functools import wraps

from flask import Flask, jsonify, render_template, request
from flask_cors import CORS

from config import ConfigError, settings

logger = logging.getLogger(__name__)

VALID_TYPES = ("House", "Flat", "Plot")
MAX_QUERY_LENGTH = 200


def _num(value):
    """Postgres returns NUMERIC columns as strings; SQLite returns floats."""
    if value is None:
        return None
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


# ============================================================
# RATE LIMITING
# ============================================================

_hits: dict[str, deque] = defaultdict(deque)


def _client_ip() -> str:
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.remote_addr or "unknown"


def rate_limit(max_per_minute: int | None = None):
    """
    Fixed-window limiter, per IP per endpoint.

    In-process only, which is the right scope for a single-instance
    deployment. Behind multiple workers, put a shared limiter
    (Redis) or the platform's own rate limiting in front.
    """
    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if not settings.rate_limit_enabled:
                return view(*args, **kwargs)

            limit = max_per_minute or settings.rate_limit_per_minute
            key = f"{_client_ip()}:{request.endpoint}"
            now = time.monotonic()
            window = _hits[key]

            while window and now - window[0] > 60:
                window.popleft()

            if len(window) >= limit:
                retry_after = int(60 - (now - window[0])) + 1
                response = jsonify({
                    "error": "rate_limited",
                    "message": f"Too many requests. Try again in {retry_after}s.",
                })
                response.status_code = 429
                response.headers["Retry-After"] = str(retry_after)
                return response

            window.append(now)
            return view(*args, **kwargs)

        return wrapper
    return decorator


# ============================================================
# VALIDATION
# ============================================================

def _json_body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _validated_search(data: dict) -> tuple[str, str] | tuple[None, None]:
    area = str(data.get("area") or "").strip()[:MAX_QUERY_LENGTH]
    property_type = str(data.get("property_type") or "House").strip()
    if not area or property_type not in VALID_TYPES:
        return None, None
    return area, property_type


# ============================================================
# APP FACTORY
# ============================================================

def create_app(config_overrides: dict | None = None) -> Flask:
    logging.basicConfig(
        level=logging.DEBUG if settings.debug else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    for warning in settings.validate():
        logger.warning("Config: %s", warning)

    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=settings.secret_key,
        JSON_SORT_KEYS=False,
        MAX_CONTENT_LENGTH=64 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=not settings.debug,
    )
    if config_overrides:
        app.config.update(config_overrides)

    origins = settings.cors_origin_list
    if origins:
        CORS(app, resources={r"/api/*": {"origins": origins}})

    _register_routes(app)
    _register_errors(app)
    _register_security_headers(app)

    logger.info(
        "App ready — storage=%s ai=%s debug=%s",
        settings.resolved_backend, settings.has_ai, settings.debug,
    )
    return app


def _register_security_headers(app: Flask) -> None:
    @app.after_request
    def add_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com; "
            "img-src 'self' data:; "
            "connect-src 'self'; "
            "base-uri 'self'; frame-ancestors 'none'",
        )
        if not settings.debug:
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response


def _register_errors(app: Flask) -> None:
    @app.errorhandler(404)
    def not_found(_error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "not_found", "message": "Endpoint not found"}), 404
        return render_template("error.html", code=404,
                               message="That page does not exist."), 404

    @app.errorhandler(429)
    def too_many(_error):
        return jsonify({"error": "rate_limited", "message": "Too many requests."}), 429

    @app.errorhandler(500)
    @app.errorhandler(Exception)
    def server_error(error):
        logger.exception("Unhandled error: %s", error)
        if request.path.startswith("/api/"):
            body = {"error": "server_error", "message": "Something went wrong on our side."}
            if settings.debug:
                body["detail"] = str(error)
            return jsonify(body), 500
        return render_template("error.html", code=500,
                               message="Something went wrong on our side."), 500


# ============================================================
# ROUTES
# ============================================================

def _register_routes(app: Flask) -> None:
    from ai import analysis as ai_analysis
    from ai import client as ai_client
    from ai import nlq
    from database import db
    from processing import processing

    # --- Pages ---------------------------------------------------

    @app.route("/favicon.ico")
    def favicon():
        import os
        from flask import send_from_directory
        return send_from_directory(
            os.path.join(app.root_path, "static", "img"),
            "favicon.svg",
            mimetype="image/svg+xml",
        )

    @app.route("/")
    def index():
        try:
            areas = db.get_all_areas()
        except Exception as exc:  # noqa: BLE001
            logger.error("Could not load areas for homepage: %s", exc)
            areas = []

        top_ranked = []
        try:
            import json as _json
            rows = db.list_scores(None, limit=60)
            for row in rows:
                payload = row.get("payload")
                if isinstance(payload, str):
                    try:
                        payload = _json.loads(payload)
                    except ValueError:
                        payload = {}
                payload = payload if isinstance(payload, dict) else {}
                top_ranked.append({
                    "area": row.get("area"),
                    "property_type": row.get("property_type"),
                    "investment_score": _num(row.get("investment_score")),
                    "score_label": payload.get("score_label") or "",
                    "score_color": payload.get("score_color") or "#1c3a5e",
                    "confidence": payload.get("confidence") or "",
                    "median_price_display": payload.get("median_price_display") or "N/A",
                    "price_per_marla_display": payload.get("price_per_marla_display") or "N/A",
                    "annual_yield_pct": _num(payload.get("annual_yield_pct")),
                    "rent_is_observed": bool(row.get("rent_is_observed")),
                    "market_total": row.get("market_total"),
                    "listing_count": row.get("listing_count") or 0,
                })
            top_ranked.sort(key=lambda r: (-(r["investment_score"] or 0), r["area"] or ""))
            top_ranked = top_ranked[:6]
        except Exception as exc:  # noqa: BLE001
            logger.error("Could not load top ranked areas: %s", exc)
            top_ranked = []

        return render_template(
            "index.html",
            areas=areas,
            top_ranked=top_ranked,
            ai_enabled=settings.has_ai,
            current_year=datetime.now().year,
        )

    @app.route("/rankings")
    def rankings_page():
        return render_template(
            "rankings.html",
            ai_enabled=settings.has_ai,
            current_year=datetime.now().year,
        )

    @app.route("/compare")
    def compare_page():
        try:
            areas = db.get_all_areas()
        except Exception as exc:  # noqa: BLE001
            logger.error("Could not load areas for compare page: %s", exc)
            areas = []
        return render_template(
            "compare.html",
            areas=areas,
            ai_enabled=settings.has_ai,
            current_year=datetime.now().year,
        )

    @app.route("/about")
    def about():
        from processing.scoring import WEIGHTS

        return render_template(
            "about.html",
            weights=WEIGHTS,
            ai_enabled=settings.has_ai,
            current_year=datetime.now().year,
        )

    # --- Health --------------------------------------------------

    @app.route("/api/health")
    def health():
        storage_ok, storage_detail = db.healthcheck()
        try:
            area_count = len(db.get_all_areas())
        except Exception:  # noqa: BLE001
            area_count = 0

        body = {
            "status": "healthy" if storage_ok else "degraded",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "storage": {
                "backend": db.backend_name(),
                "ok": storage_ok,
                "detail": storage_detail if storage_ok else "unreachable",
                "areas_loaded": area_count,
            },
            "ai": ai_client.status(),
        }
        return jsonify(body), (200 if storage_ok else 503)

    # --- Areas ---------------------------------------------------

    @app.route("/api/areas")
    @rate_limit(60)
    def areas():
        names = db.get_all_areas()
        return jsonify({"areas": names, "count": len(names)}), 200

    @app.route("/api/areas/search")
    @rate_limit(120)
    def area_search():
        query = str(request.args.get("q") or "").strip()[:MAX_QUERY_LENGTH]
        if len(query) < 2:
            return jsonify({"results": [], "count": 0}), 200
        results = db.search_areas(query)
        return jsonify({"results": results, "count": len(results)}), 200

    # --- Main search ---------------------------------------------

    @app.route("/api/search", methods=["POST"])
    @rate_limit()
    def search():
        data = _json_body()
        area, property_type = _validated_search(data)
        if not area:
            return jsonify({
                "error": "invalid_request",
                "message": f"'area' is required and 'property_type' must be one of {', '.join(VALID_TYPES)}.",
            }), 400

        force = bool(data.get("refresh"))
        logger.info("Search: %s / %s (refresh=%s)", area, property_type, force)

        try:
            result = processing.analyse(area, property_type, force_refresh=force)
        except ValueError as exc:
            return jsonify({"error": "invalid_request", "message": str(exc)}), 400

        if not result.get("has_data"):
            known = db.area_exists(area)
            if not known:
                from scraper.locations import resolve

                match = resolve(area)
                if match:
                    result["did_you_mean"] = match[1]
                else:
                    suggestions = db.search_areas(area[:12])
                    result["suggestions_areas"] = [s["area_name"] for s in suggestions[:4]]
                    result["found"] = False
                    result["message"] = f"No Karachi area matching '{area}' was found."
                    return jsonify(result), 404

        result["ai_available"] = ai_client.is_available()
        return jsonify(result), 200

    # --- AI analyst (separate: ~20s on free models) ---------------

    @app.route("/api/analysis", methods=["POST"])
    @rate_limit(10)
    def ai_analysis_endpoint():
        data = _json_body()
        area, property_type = _validated_search(data)
        if not area:
            return jsonify({"error": "invalid_request", "message": "'area' is required."}), 400

        if not ai_client.is_available():
            return jsonify({
                "available": False,
                "message": "AI analysis is not configured or is temporarily unavailable.",
            }), 200

        result = processing.analyse(area, property_type)
        if not result.get("has_data"):
            return jsonify({"available": False, "message": "No data to analyse."}), 200

        block = ai_analysis.analyse(result)
        if not block:
            return jsonify({
                "available": False,
                "message": "The AI model did not return a usable analysis. "
                           "Free-tier models are rate-limited; try again shortly.",
            }), 200

        return jsonify({"available": True, "analysis": block}), 200

    # --- Natural language search ---------------------------------

    @app.route("/api/nl-search", methods=["POST"])
    @rate_limit(20)
    def nl_search():
        data = _json_body()
        query = str(data.get("query") or "").strip()[:MAX_QUERY_LENGTH]
        if not query:
            return jsonify({"error": "invalid_request", "message": "'query' is required."}), 400

        parsed = nlq.parse(query)
        if not parsed.get("area"):
            return jsonify({
                "understood": False,
                "parsed": parsed,
                "message": "Could not identify a Karachi area in that query. "
                           "Try naming an area, for example 'flats in Clifton under 3 crore'.",
            }), 200

        return jsonify({
            "understood": True,
            "parsed": parsed,
            "area": parsed["area"],
            "property_type": parsed.get("property_type") or "House",
        }), 200

    # --- Manual refresh ------------------------------------------

    @app.route("/api/refresh", methods=["POST"])
    @rate_limit(5)
    def refresh():
        data = _json_body()
        area, property_type = _validated_search(data)
        if not area:
            return jsonify({"error": "invalid_request", "message": "'area' is required."}), 400

        if processing.refresh_in_progress(area, property_type):
            return jsonify({
                "queued": False,
                "message": "A refresh for this area is already running.",
            }), 202

        processing.queue_refresh(area, property_type)
        return jsonify({
            "queued": True,
            "message": f"Refreshing {property_type} listings for {area} in the background. "
                       "Search again in about a minute to see updated figures.",
        }), 202

    # --- Rankings ------------------------------------------------

    @app.route("/api/rankings")
    @rate_limit(60)
    def rankings():
        """
        Every area already analysed, ranked.

        Cache-only: this never triggers a scrape, so the page is instant
        no matter how many areas have been analysed. Areas appear here
        once they have been searched at least once.
        """
        property_type = str(request.args.get("type") or "").strip()
        if property_type and property_type not in VALID_TYPES:
            return jsonify({"error": "invalid_request",
                            "message": "Invalid type."}), 400

        sort = str(request.args.get("sort") or "score").strip()
        rows = db.list_scores(property_type or None, limit=300)

        results = []
        for row in rows:
            payload = row.get("payload")
            if isinstance(payload, str):
                try:
                    import json as _json
                    payload = _json.loads(payload)
                except ValueError:
                    payload = None
            payload = payload if isinstance(payload, dict) else {}

            results.append({
                "area": row.get("area"),
                "property_type": row.get("property_type"),
                "investment_score": _num(row.get("investment_score")),
                "score_label": payload.get("score_label"),
                "score_color": payload.get("score_color"),
                "confidence": payload.get("confidence"),
                "median_price": _num(row.get("median_price")),
                "median_price_display": payload.get("median_price_display"),
                "price_per_marla_display": payload.get("price_per_marla_display"),
                "monthly_rent_display": payload.get("monthly_rent_display"),
                "annual_yield_pct": _num(payload.get("annual_yield_pct")),
                "rent_is_observed": bool(row.get("rent_is_observed")),
                "listing_count": row.get("listing_count") or 0,
                "market_total": row.get("market_total"),
            })

        sorters = {
            "score": lambda r: (-(r["investment_score"] or 0), r["area"] or ""),
            "yield": lambda r: (-(r["annual_yield_pct"] or 0), r["area"] or ""),
            "price": lambda r: (r["median_price"] or float("inf"), r["area"] or ""),
            "price_desc": lambda r: (-(r["median_price"] or 0), r["area"] or ""),
            "listings": lambda r: (-(r["market_total"] or r["listing_count"] or 0),
                                   r["area"] or ""),
        }
        results.sort(key=sorters.get(sort, sorters["score"]))

        return jsonify({
            "results": results,
            "count": len(results),
            "property_type": property_type or "all",
            "sort": sort,
        }), 200

    # --- Compare -------------------------------------------------

    @app.route("/api/compare", methods=["POST"])
    @rate_limit(10)
    def compare():
        data = _json_body()
        areas_in = data.get("areas")
        property_type = str(data.get("property_type") or "House").strip()

        if not isinstance(areas_in, list) or not 2 <= len(areas_in) <= 4:
            return jsonify({
                "error": "invalid_request",
                "message": "'areas' must be a list of 2 to 4 area names.",
            }), 400
        if property_type not in VALID_TYPES:
            return jsonify({"error": "invalid_request", "message": "Invalid property_type."}), 400

        results = []
        for name in areas_in:
            name = str(name).strip()[:MAX_QUERY_LENGTH]
            if not name:
                continue
            try:
                item = processing.analyse(name, property_type)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Compare failed for %s: %s", name, exc)
                continue
            if item.get("has_data"):
                results.append({
                    "area": item["area"],
                    "investment_score": item["investment_score"],
                    "score_label": item["score_label"],
                    "score_color": item["score_color"],
                    "median_price": item["median_price"],
                    "median_price_display": item["median_price_display"],
                    "price_per_marla_display": item["price_per_marla_display"],
                    "monthly_rent_display": item["monthly_rent_display"],
                    "annual_yield_pct": item["annual_yield_pct"],
                    "listing_count": item["listing_count"],
                    "market_total": item["market_total"],
                    "confidence": item["confidence"],
                    "breakdown": item["breakdown"],
                })

        return jsonify({"property_type": property_type, "results": results,
                        "count": len(results)}), 200


# ============================================================
# ENTRY POINT
# ============================================================

try:
    app = create_app()
except Exception as _boot_exc:  # noqa: BLE001
    logger.exception("App failed during create_app(): %s", _boot_exc)
    app = Flask(__name__)

    @app.route("/api/health")
    def _boot_health():
        return jsonify({
            "status": "error",
            "boot_error": type(_boot_exc).__name__,
            "message": str(_boot_exc),
        }), 500


if __name__ == "__main__":
    try:
        settings.validate()
    except ConfigError as exc:
        raise SystemExit(f"\nConfiguration error:\n  {exc}\n")

    host = settings.host
    banner = f"""
  Marla — Karachi property, scored
  --------------------------------
  URL      http://{'localhost' if host in ('127.0.0.1', '0.0.0.0') else host}:{settings.port}
  Storage  {settings.resolved_backend}
  AI       {'on (' + settings.openrouter_model + ')' if settings.has_ai else 'off'}
  Debug    {settings.debug}
"""
    print(banner)

    from database import db

    db.clear_empty_score_cache()
    app.run(host=host, port=settings.port, debug=settings.debug, threaded=True)
