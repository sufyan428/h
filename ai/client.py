"""
client.py - OpenRouter chat client
============================================================
Thin, dependency-light wrapper over the OpenRouter chat completions
API with the properties this app actually needs:

  - Model fallback: free-tier models are frequently rate-limited
    (HTTP 429), so a second model is tried before giving up.
  - Reasoning-preamble stripping: several open models emit their
    chain of thought before the answer. JSON is extracted from
    anywhere in the response rather than assuming it starts at
    character zero.
  - Never raises. AI is an enhancement here, not a dependency —
    every caller has a deterministic fallback.
  - In-process TTL cache, because the same area is analysed
    repeatedly and free-tier quota is finite.
============================================================
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time

import requests

from config import settings

logger = logging.getLogger(__name__)

API_URL = "https://openrouter.ai/api/v1/chat/completions"
CACHE_TTL_SECONDS = 60 * 60 * 6
MAX_CACHE_ENTRIES = 500

_cache: dict[str, tuple[float, str]] = {}
_cache_lock = threading.Lock()

# Tracks consecutive failures so a hard-down API stops being retried
# on every request. Reset on the first success.
_circuit = {"failures": 0, "open_until": 0.0}
_circuit_lock = threading.Lock()
CIRCUIT_THRESHOLD = 4
CIRCUIT_COOLDOWN_SECONDS = 300


class AIUnavailable(RuntimeError):
    """Raised internally when the AI layer cannot serve a request."""


def is_available() -> bool:
    if not settings.has_ai:
        return False
    with _circuit_lock:
        return time.time() >= _circuit["open_until"]


def _cache_key(model: str, messages: list[dict], temperature: float) -> str:
    blob = json.dumps([model, messages, temperature], sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _cache_get(key: str) -> str | None:
    with _cache_lock:
        entry = _cache.get(key)
        if not entry:
            return None
        expires_at, value = entry
        if time.time() > expires_at:
            _cache.pop(key, None)
            return None
        return value


def _cache_put(key: str, value: str) -> None:
    with _cache_lock:
        if len(_cache) >= MAX_CACHE_ENTRIES:
            # Drop the entry closest to expiry.
            oldest = min(_cache, key=lambda k: _cache[k][0])
            _cache.pop(oldest, None)
        _cache[key] = (time.time() + CACHE_TTL_SECONDS, value)


def _record_failure() -> None:
    with _circuit_lock:
        _circuit["failures"] += 1
        if _circuit["failures"] >= CIRCUIT_THRESHOLD:
            _circuit["open_until"] = time.time() + CIRCUIT_COOLDOWN_SECONDS
            logger.warning(
                "AI circuit opened after %d failures — pausing for %ds",
                _circuit["failures"], CIRCUIT_COOLDOWN_SECONDS,
            )


def _record_success() -> None:
    with _circuit_lock:
        _circuit["failures"] = 0
        _circuit["open_until"] = 0.0


def complete(
    messages: list[dict],
    temperature: float = 0.3,
    max_tokens: int = 2400,
    use_cache: bool = True,
    models: list[str] | None = None,
    timeout: int | None = None,
) -> str | None:
    """
    Runs a chat completion. Returns the assistant text, or None if
    the AI layer is unavailable for any reason.

    models
        Override the model chain. Used by the extractor, which needs a
        model suited to emitting long JSON arrays rather than prose.
    """
    if not is_available():
        return None

    if models:
        models = list(models)
    else:
        models = [settings.openrouter_model]
        if settings.openrouter_fallback_model and settings.openrouter_fallback_model not in models:
            models.append(settings.openrouter_fallback_model)
        if settings.openrouter_extract_model and settings.openrouter_extract_model not in models:
            models.append(settings.openrouter_extract_model)

    request_timeout = timeout or settings.openrouter_timeout

    key = _cache_key(models[0], messages, temperature)
    if use_cache:
        cached = _cache_get(key)
        if cached is not None:
            logger.debug("AI cache hit")
            return cached

    headers = {
        "Authorization": f"Bearer {settings.openrouter_key}",
        "Content-Type": "application/json",
        # OpenRouter uses these for attribution on free-tier traffic.
        "HTTP-Referer": "https://marla.pk",
        "X-Title": "Marla",
    }

    for model in models:
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            # Several strong free models (Nemotron, GLM) are reasoning models.
            # "exclude" keeps the chain-of-thought out of the response, but it
            # still consumes the completion budget (measured: ~625 reasoning
            # tokens on a 550-token prompt), so max_tokens must cover reasoning
            # AND the answer or the reply is truncated to nothing. Callers size
            # max_tokens accordingly. Providers without this field ignore it.
            "reasoning": {"effort": "low", "exclude": True},
        }
        try:
            response = requests.post(
                API_URL, headers=headers, json=payload, timeout=request_timeout
            )
        except requests.RequestException as exc:
            logger.warning("AI request failed for %s: %s", model, exc)
            continue

        if response.status_code == 429:
            logger.info("AI model %s rate-limited, trying next", model)
            continue
        if response.status_code >= 400:
            logger.warning("AI HTTP %s for %s: %s", response.status_code, model, response.text[:200])
            continue

        try:
            body = response.json()
            content = body["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            logger.warning("AI response unparseable from %s: %s", model, exc)
            continue

        finish_reason = (body.get("choices") or [{}])[0].get("finish_reason")
        if not content or not content.strip():
            if finish_reason == "length":
                logger.warning(
                    "AI model %s hit the token limit before answering — "
                    "raise max_tokens (currently %d)", model, max_tokens,
                )
            else:
                logger.info("AI model %s returned empty content", model)
            continue

        content = content.strip()
        _record_success()
        if use_cache:
            _cache_put(key, content)
        return content

    _record_failure()
    return None


# ============================================================
# JSON HELPERS
# ============================================================

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def extract_json(text: str):
    """
    Pulls the first valid JSON object or array out of a model response.

    Handles fenced code blocks and models that narrate before answering.
    Returns None when nothing parses.
    """
    if not text:
        return None

    candidates: list[str] = []

    for match in _FENCE_RE.findall(text):
        candidates.append(match.strip())

    candidates.append(text.strip())

    # Brace matching for JSON embedded mid-sentence.
    for opener, closer in (("{", "}"), ("[", "]")):
        start = text.find(opener)
        if start == -1:
            continue
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(text)):
            char = text[index]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == opener:
                depth += 1
            elif char == closer:
                depth -= 1
                if depth == 0:
                    candidates.append(text[start : index + 1])
                    break

    for candidate in candidates:
        if not candidate:
            continue
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue

    return None


def complete_json(
    messages: list[dict],
    temperature: float = 0.2,
    max_tokens: int = 2400,
    use_cache: bool = True,
    models: list[str] | None = None,
    timeout: int | None = None,
):
    """complete() plus JSON parsing. Returns None on any failure."""
    text = complete(messages, temperature, max_tokens, use_cache, models, timeout)
    if not text:
        return None
    parsed = extract_json(text)
    if parsed is None:
        logger.info("AI returned non-JSON content: %s", text[:180])
    return parsed


def status() -> dict:
    """Reports AI availability for the health endpoint."""
    with _circuit_lock:
        open_until = _circuit["open_until"]
        failures = _circuit["failures"]
    return {
        "configured": bool(settings.has_ai),
        "model": settings.openrouter_model if settings.has_ai else None,
        "fallback_model": settings.openrouter_fallback_model if settings.has_ai else None,
        "circuit_open": time.time() < open_until,
        "recent_failures": failures,
        "cached_responses": len(_cache),
    }
