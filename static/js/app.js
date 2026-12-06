/* ============================================================
   app.js: search, market rendering, and progressive brief
   ============================================================ */

(function () {
  'use strict';

  var boot = { areas: [], aiEnabled: false };
  try {
    boot = JSON.parse(document.getElementById('bootstrap-data').textContent) || boot;
  } catch (e) { /* fall back to defaults */ }

  var areaInput = document.getElementById('area-input');
  var suggestionsEl = document.getElementById('suggestions');
  var searchBtn = document.getElementById('search-btn');
  var loadingEl = document.getElementById('loading');
  var loadingText = document.getElementById('loading-text');
  var loadingSub = document.getElementById('loading-sub');
  var resultsEl = document.getElementById('results');
  var snapshotEl = document.getElementById('market-snapshot');

  var selectedType = 'House';
  var activeIndex = -1;
  var inFlight = null;
  var loadingTimers = [];

  /* --------------------------------------------------------
     Utilities
     -------------------------------------------------------- */

  function escapeHtml(value) {
    if (value === null || value === undefined) return '';
    return String(value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#039;');
  }

  function debounce(fn, wait) {
    var timer;
    return function () {
      var args = arguments, self = this;
      clearTimeout(timer);
      timer = setTimeout(function () { fn.apply(self, args); }, wait);
    };
  }

  function looksLikeQuestion(text) {
    if (/\b(under|below|above|over|cheap|best|budget|bed|bedroom|crore|lakh|rs|pkr)\b/i.test(text)) {
      return true;
    }
    var exact = boot.areas.some(function (a) { return a.toLowerCase() === text.toLowerCase(); });
    return !exact && text.split(/\s+/).length >= 4;
  }

  function hideSnapshot() {
    if (snapshotEl) snapshotEl.classList.add('hidden');
  }

  /* --------------------------------------------------------
     Autocomplete
     -------------------------------------------------------- */

  function showSuggestions(items) {
    suggestionsEl.innerHTML = '';
    activeIndex = -1;

    if (!items.length) {
      hideSuggestions();
      return;
    }

    items.forEach(function (name) {
      var li = document.createElement('li');
      li.setAttribute('role', 'option');
      li.innerHTML = '<span>' + escapeHtml(name) + '</span><span class="hint">Karachi</span>';
      li.addEventListener('mousedown', function (event) {
        event.preventDefault();
        areaInput.value = name;
        hideSuggestions();
        runSearch();
      });
      suggestionsEl.appendChild(li);
    });

    suggestionsEl.classList.add('open');
    areaInput.setAttribute('aria-expanded', 'true');
  }

  function hideSuggestions() {
    suggestionsEl.classList.remove('open');
    suggestionsEl.innerHTML = '';
    areaInput.setAttribute('aria-expanded', 'false');
    activeIndex = -1;
  }

  function updateActive(items) {
    items.forEach(function (li, i) {
      li.classList.toggle('active', i === activeIndex);
      li.setAttribute('aria-selected', i === activeIndex ? 'true' : 'false');
    });
  }

  var handleInput = debounce(function () {
    var query = areaInput.value.trim().toLowerCase();
    if (query.length < 2 || looksLikeQuestion(areaInput.value.trim())) {
      hideSuggestions();
      return;
    }

    var starts = [], contains = [];
    for (var i = 0; i < boot.areas.length; i++) {
      var name = boot.areas[i], lower = name.toLowerCase();
      if (lower.indexOf(query) === 0) starts.push(name);
      else if (lower.indexOf(query) > -1) contains.push(name);
      if (starts.length >= 8) break;
    }
    showSuggestions(starts.concat(contains).slice(0, 8));
  }, 130);

  areaInput.addEventListener('input', handleInput);

  areaInput.addEventListener('keydown', function (event) {
    var items = suggestionsEl.querySelectorAll('li');

    if (event.key === 'Enter') {
      event.preventDefault();
      if (activeIndex >= 0 && items[activeIndex]) {
        areaInput.value = items[activeIndex].querySelector('span').textContent;
        hideSuggestions();
      }
      runSearch();
      return;
    }
    if (event.key === 'Escape') { hideSuggestions(); return; }
    if (!items.length) return;

    if (event.key === 'ArrowDown') {
      event.preventDefault();
      activeIndex = Math.min(activeIndex + 1, items.length - 1);
      updateActive(items);
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      activeIndex = Math.max(activeIndex - 1, -1);
      updateActive(items);
    }
  });

  document.addEventListener('click', function (event) {
    if (!event.target.closest('.search-input-wrap')) hideSuggestions();
  });

  /* --------------------------------------------------------
     Type selector, chips, and snapshot cards
     -------------------------------------------------------- */

  document.querySelectorAll('.type-btn[data-type]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      selectedType = btn.dataset.type;
      document.querySelectorAll('.type-btn[data-type]').forEach(function (other) {
        other.setAttribute('aria-pressed', other === btn ? 'true' : 'false');
      });
      if (areaInput.value.trim()) runSearch();
    });
  });

  function setType(type) {
    if (!type) return;
    selectedType = type;
    document.querySelectorAll('.type-btn[data-type]').forEach(function (btn) {
      btn.setAttribute('aria-pressed', btn.dataset.type === type ? 'true' : 'false');
    });
  }

  document.querySelectorAll('[data-area][data-type]').forEach(function (trigger) {
    trigger.addEventListener('click', function () {
      areaInput.value = trigger.dataset.area;
      setType(trigger.dataset.type);
      runSearch();
      window.scrollTo({ top: 0, behavior: 'smooth' });
    });
  });

  searchBtn.addEventListener('click', function () { runSearch(); });

  /* --------------------------------------------------------
     Loading state
     -------------------------------------------------------- */

  var LOADING_STAGES = [
    [0,     'Analysing market data...',        'Checking stored listings for this neighbourhood.'],
    [2500,  'Fetching live listings...',       'Reading active sale listings from Zameen.'],
    [9000,  'Collecting rental listings...',   'Measuring real rents to compute gross yield.'],
    [16000, 'Still working...',                'First analysis of a new area takes longer; repeat searches load from cache.']
  ];

  function startLoading() {
    hideSnapshot();
    loadingEl.classList.add('show');
    resultsEl.innerHTML = '';
    searchBtn.disabled = true;
    searchBtn.textContent = 'Analysing...';

    clearLoadingTimers();
    LOADING_STAGES.forEach(function (stage) {
      loadingTimers.push(setTimeout(function () {
        loadingText.textContent = stage[1];
        loadingSub.textContent = stage[2];
      }, stage[0]));
    });
  }

  function clearLoadingTimers() {
    loadingTimers.forEach(clearTimeout);
    loadingTimers = [];
  }

  function stopLoading() {
    clearLoadingTimers();
    loadingEl.classList.remove('show');
    searchBtn.disabled = false;
    searchBtn.textContent = 'Analyse';
  }

  /* --------------------------------------------------------
     Search
     -------------------------------------------------------- */

  async function runSearch(overrideArea, overrideType, forceRefresh) {
    var raw = (overrideArea !== undefined ? overrideArea : areaInput.value).trim();
    if (!raw) {
      areaInput.focus();
      return;
    }

    if (inFlight) inFlight.abort();
    inFlight = new AbortController();

    hideSuggestions();
    startLoading();

    var area = raw;
    var type = overrideType || selectedType;

    try {
      if (overrideArea === undefined && looksLikeQuestion(raw)) {
        loadingText.textContent = 'Parsing your query...';
        loadingSub.textContent = 'Identifying the Karachi neighbourhood and property type.';

        var nlRes = await fetch('/api/nl-search', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ query: raw }),
          signal: inFlight.signal
        });
        var nlData = await nlRes.json();

        if (!nlData.understood) {
          stopLoading();
          renderNotUnderstood(nlData);
          return;
        }

        area = nlData.area;
        type = nlData.property_type || type;
        setType(type);
        areaInput.value = area;
      }

      var res = await fetch('/api/search', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ area: area, property_type: type, refresh: !!forceRefresh }),
        signal: inFlight.signal
      });

      if (res.status === 429) {
        stopLoading();
        var limitData = await res.json();
        renderState('warn', 'Slow down a moment', limitData.message || 'Too many requests.');
        return;
      }

      if (!res.ok && res.status >= 500) {
        stopLoading();
        renderState(
          'warn',
          'Live lookup timed out',
          'Upstream property portals took too long to respond for this neighbourhood. Please try again in a moment.',
          '<button type="button" class="btn-primary" data-retry="1">Try again</button>'
        );
        return;
      }

      var data = await res.json();
      stopLoading();

      if (res.status === 404 || data.found === false) {
        renderNotFound(data, area);
      } else if (!data.has_data) {
        renderNoData(data);
      } else {
        renderResults(data);
      }
    } catch (err) {
      if (err.name === 'AbortError') return;
      stopLoading();
      renderState(
        'warn',
        'Could not finish lookup',
        'The server connection was interrupted while fetching live listings. Try again or pick another area.',
        '<button type="button" class="btn-primary" data-retry="1">Try again</button>'
      );
    } finally {
      inFlight = null;
    }
  }

  /* --------------------------------------------------------
     Rendering
     -------------------------------------------------------- */

  function renderState(kind, title, message, actionsHtml) {
    resultsEl.innerHTML =
      '<div class="card state-card animate-in">' +
        '<div class="state-icon ' + (kind === 'warn' ? 'warn' : '') + '">' +
          '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" ' +
          'stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>' +
        '</div>' +
        '<div class="state-title">' + escapeHtml(title) + '</div>' +
        '<p class="state-msg">' + escapeHtml(message) + '</p>' +
        (actionsHtml ? '<div class="state-actions">' + actionsHtml + '</div>' : '') +
      '</div>';
    bindSuggestionButtons();
  }

  function renderNotFound(data, area) {
    var actions = '';
    if (data.did_you_mean) {
      actions = '<button type="button" class="btn-primary" data-goto="' +
        escapeHtml(data.did_you_mean) + '">Search ' + escapeHtml(data.did_you_mean) + '</button>';
    } else if (data.suggestions_areas && data.suggestions_areas.length) {
      actions = data.suggestions_areas.map(function (name) {
        return '<button type="button" class="btn-secondary" data-goto="' +
          escapeHtml(name) + '">' + escapeHtml(name) + '</button>';
      }).join('');
    }
    renderState('warn', 'Area not found',
      data.message || ('No Karachi area matching "' + area + '" was found.'), actions);
  }

  function renderNotUnderstood(data) {
    renderState('warn', 'Could not read that query',
      data.message || 'Try naming a Karachi neighbourhood.',
      '<button type="button" class="btn-secondary" data-goto="DHA Phase 6">Try DHA Phase 6</button>');
  }

  function renderNoData(data) {
    renderState('warn', 'No live listings right now', data.message,
      '<button type="button" class="btn-secondary" data-refresh="1">Force a fresh scrape</button>');
  }

  function bindSuggestionButtons() {
    resultsEl.querySelectorAll('[data-goto]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        areaInput.value = btn.dataset.goto;
        runSearch();
      });
    });
    resultsEl.querySelectorAll('[data-refresh]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        runSearch(areaInput.value.trim(), selectedType, true);
      });
    });
    resultsEl.querySelectorAll('[data-retry]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        runSearch(areaInput.value.trim(), selectedType, false);
      });
    });
  }

  function confidenceBadge(confidence) {
    var map = { high: 'green', medium: 'amber', low: 'brick' };
    return '<span class="badge ' + (map[confidence] || '') + '">' +
      escapeHtml(confidence) + ' confidence</span>';
  }

  function renderResults(data) {
    var color = data.score_color;
    var plot = data.property_type === 'Plot';

    var yieldTile = plot
      ? tile('Plot investment', 'Capital growth', 'Plots generate no rent. Returns come from capital appreciation.')
      : (data.rent_is_observed
        ? tile('Rental yield', data.annual_yield_pct + '% / year',
            'Median rent ' + escapeHtml(data.monthly_rent_display) + ' from ' +
            data.rent_listing_count + ' live rental listing' + (data.rent_listing_count === 1 ? '' : 's'))
        : tile('Rental yield', 'Not measured',
            'No rental listings found for this area and property type.', true));

    var growthDisplay = data.growth_pct_display && data.growth_pct_display !== 'N/A'
      ? data.growth_pct_display
      : (data.price_history_points >= 2 ? '+0.0%' : 'Building');

    var growthTile = data.price_history_points >= 2
      ? tile('3-year growth', escapeHtml(growthDisplay), 'Normalised from ' + data.price_history_points + ' monthly snapshots.')
      : tile('3-year growth', 'Building', 'Price history accumulates each month this area is analysed.', true);

    var compareUrl = '/compare?a1=' + encodeURIComponent(data.area) +
      '&type=' + encodeURIComponent(data.property_type);

    resultsEl.innerHTML =
      '<div class="card score-hero animate-in">' +
        '<div>' +
          '<div class="score-meta-top">' +
            '<span class="badge accent">' + escapeHtml(data.property_type) + '</span>' +
            '<span class="badge">' + data.listing_count + ' listings analysed</span>' +
            confidenceBadge(data.confidence) +
          '</div>' +
          '<h2 class="score-area-name">' + escapeHtml(data.area) + '</h2>' +
          '<p class="score-verdict">' + escapeHtml(data.explanation_points[0] || '') + '</p>' +
          '<div class="score-actions">' +
            '<a href="' + compareUrl + '" class="btn-secondary">Compare with another area</a>' +
            '<a href="/rankings" class="btn-secondary">See rankings</a>' +
          '</div>' +
        '</div>' +
        '<div class="score-ring-wrap">' +
          '<div class="score-ring">' +
            '<div id="score-ring-target"></div>' +
            '<div class="score-ring-center">' +
              '<div class="score-value" style="color:' + color + '">' + data.investment_score + '</div>' +
              '<div class="score-denom">out of 10</div>' +
            '</div>' +
          '</div>' +
          '<div class="score-label" style="color:' + color + '">' + escapeHtml(data.score_label) + '</div>' +
        '</div>' +
      '</div>' +

      '<div class="grid grid-4 animate-in">' +
        tile('Median asking price', escapeHtml(data.median_price_display),
             'Range ' + escapeHtml(data.min_price_display) + ' to ' + escapeHtml(data.max_price_display)) +
        tile('Price per Marla', escapeHtml(data.price_per_marla_display),
             'Median across listings with a stated plot or unit size.') +
        yieldTile +
        growthTile +
      '</div>' +

      (boot.aiEnabled && data.ai_available ? briefSkeleton() : '') +

      '<div class="card animate-in">' +
        '<div class="card-head">' +
          '<h3 class="card-title">Score breakdown</h3>' +
          '<span class="card-note">Weighted across four measures</span>' +
        '</div>' +
        '<div id="breakdown-list"></div>' +
      '</div>' +

      '<div class="grid grid-2 animate-in">' +
        '<div class="card">' +
          '<div class="card-head"><h3 class="card-title">Score profile</h3></div>' +
          '<div id="chart-radar"></div>' +
        '</div>' +
        '<div class="card">' +
          '<div class="card-head"><h3 class="card-title">Dimension scores</h3></div>' +
          '<div id="chart-bars"></div>' +
        '</div>' +
      '</div>' +
      '<div class="grid grid-2 animate-in">' +
        '<div class="card">' +
          '<div class="card-head"><h3 class="card-title">Asking price distribution</h3>' +
            '<span class="card-note">' + data.listing_count + ' listings</span></div>' +
          '<div id="chart-hist"></div>' +
        '</div>' +
        '<div class="card">' +
          '<div class="card-head"><h3 class="card-title">Price history</h3></div>' +
          '<div id="chart-trend"></div>' +
        '</div>' +
      '</div>' +

      '<div class="card animate-in">' +
        '<div class="card-head"><h3 class="card-title">Detailed notes</h3></div>' +
        '<ul class="reasons">' +
          data.explanation_points.map(function (p) {
            return '<li>' + escapeHtml(p) + '</li>';
          }).join('') +
        '</ul>' +
      '</div>' +

      provenance(data);

    Charts.ring(document.getElementById('score-ring-target'), data.investment_score, color);
    renderBreakdown(data.breakdown);
    Charts.radar(document.getElementById('chart-radar'), data.chart_data.radar);
    Charts.bars(document.getElementById('chart-bars'), data.chart_data.bars);
    Charts.histogram(document.getElementById('chart-hist'), data.chart_data.distribution);
    Charts.trend(document.getElementById('chart-trend'), data.chart_data.trend);

    bindProvenanceButtons(data);

    if (boot.aiEnabled && data.ai_available) {
      loadMarketBrief(data.area, data.property_type);
    }
  }

  function tile(label, value, sub, estimated) {
    return '<div class="stat">' +
      '<div class="stat-label">' + escapeHtml(label) +
        (estimated ? ' <span class="tag-estimated">est</span>' : '') + '</div>' +
      '<div class="stat-value">' + value + '</div>' +
      '<div class="stat-sub">' + sub + '</div>' +
    '</div>';
  }

  function renderBreakdown(breakdown) {
    var host = document.getElementById('breakdown-list');
    host.innerHTML = breakdown.map(function (item) {
      var color = Charts.scoreColor(item.score);
      return '<div class="breakdown-item">' +
        '<div class="breakdown-top">' +
          '<div class="breakdown-name">' + escapeHtml(item.label) +
            '<span class="breakdown-weight">' + item.weight + '%</span>' +
            (item.is_estimated ? '<span class="tag-estimated">neutral</span>' : '') +
          '</div>' +
          '<div class="breakdown-score" style="color:' + color + '">' + item.score.toFixed(1) + '</div>' +
        '</div>' +
        '<div class="bar-track"><div class="bar-fill" data-w="' + (item.score * 10) +
          '" style="background:' + color + '"></div></div>' +
        '<p class="breakdown-detail">' + escapeHtml(item.detail) + '</p>' +
      '</div>';
    }).join('');

    requestAnimationFrame(function () {
      host.querySelectorAll('.bar-fill').forEach(function (bar) {
        bar.style.width = bar.dataset.w + '%';
      });
    });
  }

  var SOURCE_LABEL = { zameen: 'Zameen.com', hamariweb: 'Hamariweb', olx: 'OLX Pakistan' };

  function provenance(data) {
    var feeds = (data.source_breakdown || []).map(function (feed) {
      var label = SOURCE_LABEL[feed.source] || feed.source;
      var parts = [];
      if (feed.sale) parts.push(feed.sale + ' sale');
      if (feed.rent) parts.push(feed.rent + ' rent');
      return '<span class="prov-item">' +
        '<span class="dot-ok"></span>' +
        '<strong>' + escapeHtml(label) + '</strong> ' +
        escapeHtml(parts.join(', ') || 'no listings') +
      '</span>';
    }).join('');

    var silent = Object.keys(data.sources || {}).filter(function (name) {
      var contributed = (data.source_breakdown || []).some(function (f) {
        return f.source === name && f.total > 0;
      });
      return !contributed;
    }).map(function (name) {
      var label = SOURCE_LABEL[name] || name;
      return '<span class="prov-item"><span class="dot-warn"></span>' +
        '<strong>' + escapeHtml(label) + '</strong> ' +
        escapeHtml(data.sources[name]) + '</span>';
    }).join('');

    var age = data.from_cache
      ? 'cached ' + (data.cache_age_hours || 0).toFixed(1) + 'h ago'
      : (data.data_age_hours !== undefined ? 'scraped ' + data.data_age_hours + 'h ago' : 'fresh');

    return '<div class="provenance animate-in">' +
      feeds + silent +
      '<span class="prov-item"><strong>Data</strong> ' + escapeHtml(age) + '</span>' +
      (data.market_total ? '<span class="prov-item"><strong>Market</strong> ' +
        data.market_total.toLocaleString() + ' listings</span>' : '') +
      '<button type="button" class="btn-secondary" id="refresh-btn" style="margin-left:auto">' +
        'Refresh data' +
      '</button>' +
    '</div>';
  }

  function bindProvenanceButtons(data) {
    var btn = document.getElementById('refresh-btn');
    if (!btn) return;
    btn.addEventListener('click', async function () {
      btn.disabled = true;
      btn.textContent = 'Queuing...';
      try {
        var res = await fetch('/api/refresh', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ area: data.area, property_type: data.property_type })
        });
        var body = await res.json();
        btn.textContent = body.queued ? 'Refreshing in background...' : 'Already refreshing...';
      } catch (e) {
        btn.textContent = 'Refresh failed';
        btn.disabled = false;
      }
    });
  }

  /* --------------------------------------------------------
     Market brief (progressive enhancement, clean editorial card)
     -------------------------------------------------------- */

  function briefSkeleton() {
    return '<div class="card brief-card animate-in" id="brief-card">' +
      '<div class="brief-head">' +
        '<span class="brief-icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
        'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
        '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>' +
        '<polyline points="14 2 14 8 20 8"/><line x1="8" y1="13" x2="16" y2="13"/>' +
        '<line x1="8" y1="17" x2="13" y2="17"/></svg></span>' +
        '<span class="brief-title">Market brief</span>' +
        '<span class="brief-meta" id="brief-meta">Preparing summary...</span>' +
      '</div>' +
      '<div id="brief-body">' +
        '<div class="skeleton skeleton-line" style="width:88%"></div>' +
        '<div class="skeleton skeleton-line" style="width:74%"></div>' +
        '<div class="skeleton skeleton-line" style="width:56%"></div>' +
      '</div>' +
    '</div>';
  }

  async function loadMarketBrief(area, propertyType) {
    var card = document.getElementById('brief-card');
    if (!card) return;

    try {
      var res = await fetch('/api/analysis', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ area: area, property_type: propertyType })
      });
      var data = await res.json();

      if (!data.available || !data.analysis) {
        card.remove();
        return;
      }

      var a = data.analysis;
      var meta = document.getElementById('brief-meta');
      if (meta) meta.textContent = 'From measured figures';
      document.getElementById('brief-body').innerHTML =
        '<p class="brief-verdict">' + escapeHtml(a.verdict) + '</p>' +
        (a.suits ? '<p class="brief-suits">' + escapeHtml(a.suits) + '</p>' : '') +
        '<div class="brief-cols">' +
          '<div>' +
            '<div class="brief-col-title pos">Strengths</div>' +
            '<ul class="brief-list">' + (a.strengths || []).map(function (s) {
              return '<li>' + escapeHtml(s) + '</li>';
            }).join('') + '</ul>' +
          '</div>' +
          '<div>' +
            '<div class="brief-col-title neg">Risks</div>' +
            '<ul class="brief-list">' + (a.risks || []).map(function (s) {
              return '<li>' + escapeHtml(s) + '</li>';
            }).join('') + '</ul>' +
          '</div>' +
        '</div>' +
        (a.watch ? '<div class="brief-watch"><strong>Verify before buying:</strong> ' +
          escapeHtml(a.watch) + '</div>' : '');
    } catch (e) {
      card.remove();
    }
  }

  /* --------------------------------------------------------
     Deep links: /?area=DHA+Phase+6&type=House
     -------------------------------------------------------- */

  var params = new URLSearchParams(window.location.search);
  if (params.get('area')) {
    areaInput.value = params.get('area');
    setType(params.get('type') || 'House');
    runSearch();
  }
})();
