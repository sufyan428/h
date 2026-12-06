/* ============================================================
   compare.js: side-by-side Karachi neighbourhood comparison
   ============================================================ */

(function () {
  'use strict';

  var host = document.getElementById('compare-host');
  var input1 = document.getElementById('compare-area-1');
  var input2 = document.getElementById('compare-area-2');
  var input3 = document.getElementById('compare-area-3');
  var compareBtn = document.getElementById('compare-btn');
  var propertyType = 'House';

  function escapeHtml(value) {
    if (value === null || value === undefined) return '';
    return String(value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#039;');
  }

  function setType(type) {
    if (!type) return;
    propertyType = type;
    document.querySelectorAll('[data-ctype]').forEach(function (btn) {
      btn.setAttribute('aria-pressed', btn.dataset.ctype === type ? 'true' : 'false');
    });
  }

  document.querySelectorAll('[data-ctype]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      setType(btn.dataset.ctype);
      runCompare();
    });
  });

  document.querySelectorAll('[data-pair]').forEach(function (chip) {
    chip.addEventListener('click', function () {
      var parts = chip.dataset.pair.split('|');
      input1.value = parts[0] || '';
      input2.value = parts[1] || '';
      input3.value = parts[2] || '';
      setType(chip.dataset.ptype || 'House');
      runCompare();
    });
  });

  compareBtn.addEventListener('click', runCompare);

  [input1, input2, input3].forEach(function (el) {
    el.addEventListener('keydown', function (event) {
      if (event.key === 'Enter') {
        event.preventDefault();
        runCompare();
      }
    });
  });

  async function runCompare() {
    var areas = [input1.value, input2.value, input3.value]
      .map(function (v) { return v.trim(); })
      .filter(Boolean);

    if (areas.length < 2) {
      host.innerHTML =
        '<div class="card state-card">' +
          '<div class="state-title">Enter at least two areas</div>' +
          '<p class="state-msg">Choose two or three Karachi neighbourhoods to compare side by side.</p>' +
        '</div>';
      return;
    }

    compareBtn.disabled = true;
    compareBtn.textContent = 'Comparing...';
    host.innerHTML =
      '<div class="card state-card">' +
        '<div class="spinner" aria-hidden="true"></div>' +
        '<p class="state-msg" style="margin-top:12px">Loading comparison data...</p>' +
      '</div>';

    try {
      var res = await fetch('/api/compare', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ areas: areas, property_type: propertyType })
      });
      var data = await res.json();
      render(data);
    } catch (err) {
      host.innerHTML =
        '<div class="card state-card">' +
          '<div class="state-title">Could not load comparison</div>' +
          '<p class="state-msg">Check your connection and try again.</p>' +
        '</div>';
    } finally {
      compareBtn.disabled = false;
      compareBtn.textContent = 'Compare';
    }
  }

  function render(data) {
    var items = data.results || [];
    if (!items.length) {
      host.innerHTML =
        '<div class="card state-card">' +
          '<div class="state-title">No comparable data found</div>' +
          '<p class="state-msg">Try selecting another property type or pick one of the quick pairs above.</p>' +
        '</div>';
      return;
    }

    var maxScore = Math.max.apply(null, items.map(function (r) { return r.investment_score || 0; }));

    host.innerHTML =
      '<div class="compare-grid animate-in">' +
        items.map(function (item) {
          var isTop = items.length > 1 && item.investment_score === maxScore;
          var yieldText = item.annual_yield_pct && item.annual_yield_pct > 0
            ? item.annual_yield_pct.toFixed(2) + '% / yr'
            : (data.property_type === 'Plot' ? 'Capital growth' : 'Not measured');
          var depth = item.market_total
            ? item.market_total.toLocaleString() + ' listings'
            : (item.listing_count || 0) + ' sampled';

          var bars = (item.breakdown || []).map(function (b) {
            return '<div style="margin-top:8px">' +
              '<div class="compare-kv-row" style="font-size:12.5px;margin-bottom:4px">' +
                '<span>' + escapeHtml(b.label) + '</span>' +
                '<strong>' + Number(b.score).toFixed(1) + '/10</strong>' +
              '</div>' +
              '<div class="bar-track"><div class="bar-fill" style="width:' +
                (Number(b.score) * 10) + '%;background:' + (item.score_color || '#1c3a5e') +
              '"></div></div>' +
            '</div>';
          }).join('');

          return '<div class="compare-col ' + (isTop ? 'winner' : '') + '">' +
            '<div class="compare-col-head">' +
              '<div>' +
                (isTop ? '<span class="badge accent" style="margin-bottom:8px">Highest score</span>' : '') +
                '<h2 class="compare-col-title">' + escapeHtml(item.area) + '</h2>' +
                '<span class="cell-sub">' + escapeHtml(data.property_type) + ' / ' +
                  escapeHtml(item.confidence || 'n/a') + ' confidence</span>' +
              '</div>' +
              '<div style="text-align:right">' +
                '<div class="compare-col-score" style="color:' + (item.score_color || '#1c3a5e') + '">' +
                  Number(item.investment_score).toFixed(1) +
                '</div>' +
                '<span class="cell-sub">' + escapeHtml(item.score_label || '') + '</span>' +
              '</div>' +
            '</div>' +
            '<div class="compare-kv">' +
              '<div class="compare-kv-row"><span>Median price</span><strong>' + escapeHtml(item.median_price_display || 'N/A') + '</strong></div>' +
              '<div class="compare-kv-row"><span>Price per Marla</span><strong>' + escapeHtml(item.price_per_marla_display || 'N/A') + '</strong></div>' +
              '<div class="compare-kv-row"><span>Gross yield</span><strong>' + escapeHtml(yieldText) + '</strong></div>' +
              '<div class="compare-kv-row"><span>Median rent</span><strong>' + escapeHtml(item.monthly_rent_display || 'N/A') + '</strong></div>' +
              '<div class="compare-kv-row"><span>Market depth</span><strong>' + escapeHtml(depth) + '</strong></div>' +
            '</div>' +
            '<div style="padding-top:10px;border-top:1px solid var(--border)">' + bars + '</div>' +
            '<a class="btn-secondary" href="/?area=' + encodeURIComponent(item.area) +
              '&type=' + encodeURIComponent(data.property_type) + '" style="margin-top:auto">Open full report</a>' +
          '</div>';
        }).join('') +
      '</div>';
  }

  // Support deep links from the analysis page: /compare?a1=DHA+Phase+6&type=House
  var params = new URLSearchParams(window.location.search);
  if (params.get('a1')) {
    input1.value = params.get('a1');
    if (params.get('a2')) {
      input2.value = params.get('a2');
    } else {
      var ptype = params.get('type') || 'House';
      if (ptype === 'Flat') {
        input2.value = input1.value.toLowerCase() === 'clifton' ? 'Gulshan e Iqbal' : 'Clifton';
      } else if (ptype === 'Plot') {
        input2.value = input1.value.toLowerCase() === 'scheme 33' ? 'Bahria Town Karachi' : 'Scheme 33';
      } else {
        input2.value = input1.value.toLowerCase() === 'dha phase 6' ? 'DHA Phase 8' : 'DHA Phase 6';
      }
    }
  }
  if (params.get('type')) {
    setType(params.get('type'));
  }

  runCompare();
})();
