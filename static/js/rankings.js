/* ============================================================
   rankings.js — area leaderboard
   ============================================================ */

(function () {
  'use strict';

  var host = document.getElementById('rankings-host');
  var filterType = '';
  var sortBy = 'score';

  function escapeHtml(value) {
    if (value === null || value === undefined) return '';
    return String(value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#039;');
  }

  function bindGroup(attr, onPick) {
    document.querySelectorAll('[data-' + attr + ']').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var group = btn.closest('.type-group');
        group.querySelectorAll('.type-btn').forEach(function (other) {
          other.setAttribute('aria-pressed', other === btn ? 'true' : 'false');
        });
        onPick(btn.dataset[attr]);
        load();
      });
    });
  }

  bindGroup('filter', function (value) { filterType = value || ''; });
  bindGroup('sort', function (value) { sortBy = value || 'score'; });

  async function load() {
    try {
      var params = new URLSearchParams({ sort: sortBy });
      if (filterType) params.set('type', filterType);

      var res = await fetch('/api/rankings?' + params.toString());
      var data = await res.json();
      render(data);
    } catch (err) {
      host.innerHTML =
        '<div class="card state-card">' +
          '<div class="state-title">Could not load rankings</div>' +
          '<p class="state-msg">Check your connection and try again.</p>' +
        '</div>';
    }
  }

  function confidencePill(confidence) {
    var map = { high: 'green', medium: 'amber', low: 'brick' };
    return '<span class="badge ' + (map[confidence] || '') + '">' +
      escapeHtml(confidence || 'n/a') + '</span>';
  }

  function render(data) {
    if (!data.results || !data.results.length) {
      host.innerHTML =
        '<div class="card state-card">' +
          '<div class="state-title">No areas analysed yet</div>' +
          '<p class="state-msg">' +
            'Rankings build up as areas get analysed. Search a few areas and ' +
            'they will appear here automatically.' +
          '</p>' +
          '<div class="state-actions">' +
            '<a href="/" class="btn-primary" style="color:#fff;text-decoration:none">' +
              'Analyse an area</a>' +
          '</div>' +
        '</div>';
      return;
    }

    var rows = data.results.map(function (row, index) {
      var score = row.investment_score;
      var color = row.score_color || '#78756e';
      var yieldCell = row.rent_is_observed && row.annual_yield_pct
        ? '<strong>' + row.annual_yield_pct.toFixed(2) + '%</strong>' +
          '<span class="cell-sub">' + escapeHtml(row.monthly_rent_display || '') + '</span>'
        : '<span class="cell-muted">not measured</span>';

      var depth = row.market_total
        ? row.market_total.toLocaleString() + '<span class="cell-sub">on market</span>'
        : (row.listing_count || 0) + '<span class="cell-sub">sampled</span>';

      return '<tr data-area="' + escapeHtml(row.area) +
             '" data-type="' + escapeHtml(row.property_type) + '">' +
        '<td class="rank-num">' + (index + 1) + '</td>' +
        '<td>' +
          '<div class="rank-area">' + escapeHtml(row.area) + '</div>' +
          '<div class="cell-sub">' + escapeHtml(row.property_type) + '</div>' +
        '</td>' +
        '<td>' +
          '<span class="rank-score" style="color:' + color + '">' +
            (score !== null ? score.toFixed(1) : '—') +
          '</span>' +
          '<span class="cell-sub">' + escapeHtml(row.score_label || '') + '</span>' +
        '</td>' +
        '<td>' + yieldCell + '</td>' +
        '<td>' +
          '<strong>' + escapeHtml(row.median_price_display || '—') + '</strong>' +
          '<span class="cell-sub">' + escapeHtml(row.price_per_marla_display || '') +
          ' / Marla</span>' +
        '</td>' +
        '<td>' + depth + '</td>' +
        '<td>' + confidencePill(row.confidence) + '</td>' +
      '</tr>';
    }).join('');

    host.innerHTML =
      '<div class="card animate-in" style="padding:0;overflow:hidden">' +
        '<div class="table-scroll">' +
          '<table class="data rank-table">' +
            '<thead><tr>' +
              '<th style="width:44px">#</th>' +
              '<th>Area</th><th>Score</th><th>Gross yield</th>' +
              '<th>Median price</th><th>Market</th><th>Confidence</th>' +
            '</tr></thead>' +
            '<tbody>' + rows + '</tbody>' +
          '</table>' +
        '</div>' +
      '</div>' +
      '<p class="rank-note">' +
        data.count + ' area' + (data.count === 1 ? '' : 's') + ' analysed so far. ' +
        'Areas join the ranking the first time they are searched. Click a row to open its full analysis.' +
      '</p>';

    host.querySelectorAll('tbody tr').forEach(function (tr) {
      tr.addEventListener('click', function () {
        window.location.href = '/?area=' + encodeURIComponent(tr.dataset.area) +
          '&type=' + encodeURIComponent(tr.dataset.type);
      });
    });
  }

  load();
})();
