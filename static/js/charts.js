/* ============================================================
   charts.js — dependency-free SVG charts
   ------------------------------------------------------------
   Replaces the Plotly CDN the previous version loaded (~3.5MB,
   blocked by this app's Content-Security-Policy, and styled with
   dark-theme colours hardcoded in the API response).

   These read colours from CSS custom properties, so they follow
   the light/dark theme automatically and need no server input
   beyond the numbers themselves.
   ============================================================ */

(function (global) {
  'use strict';

  var NS = 'http://www.w3.org/2000/svg';

  function cssVar(name, fallback) {
    var value = getComputedStyle(document.documentElement).getPropertyValue(name);
    return (value || '').trim() || fallback;
  }

  function el(tag, attrs, text) {
    var node = document.createElementNS(NS, tag);
    for (var key in attrs) {
      if (Object.prototype.hasOwnProperty.call(attrs, key) && attrs[key] !== null) {
        node.setAttribute(key, attrs[key]);
      }
    }
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function svgRoot(width, height) {
    var svg = el('svg', {
      viewBox: '0 0 ' + width + ' ' + height,
      class: 'chart-svg',
      role: 'img',
      preserveAspectRatio: 'xMidYMid meet'
    });
    return svg;
  }

  function empty(message) {
    var div = document.createElement('div');
    div.className = 'chart-empty';
    div.textContent = message;
    return div;
  }

  function scoreColor(value) {
    if (value >= 8.0) return cssVar('--green', '#1a7f52');
    if (value >= 6.5) return cssVar('--olive', '#5c8a3a');
    if (value >= 5.0) return cssVar('--amber', '#c67c1e');
    if (value >= 3.5) return cssVar('--burnt', '#c2410c');
    return cssVar('--brick', '#b3261e');
  }

  /* --------------------------------------------------------
     Radar — score across all four weighted dimensions
     -------------------------------------------------------- */
  function radar(container, data) {
    container.innerHTML = '';
    if (!data || data.length < 3) {
      container.appendChild(empty('Not enough dimensions to plot.'));
      return;
    }

    var W = 320, H = 260, cx = W / 2, cy = H / 2 + 4, R = 84;
    var svg = svgRoot(W, H);
    svg.setAttribute('aria-label', 'Radar chart of the four score dimensions');

    var line = cssVar('--border', '#e6e3d9');
    var accent = cssVar('--accent', '#d97757');
    var muted = cssVar('--muted', '#78756e');
    var n = data.length;

    function point(index, radius) {
      var angle = (Math.PI * 2 * index) / n - Math.PI / 2;
      return [cx + Math.cos(angle) * radius, cy + Math.sin(angle) * radius];
    }

    // Concentric grid rings
    [0.25, 0.5, 0.75, 1].forEach(function (ratio) {
      var pts = [];
      for (var i = 0; i < n; i++) pts.push(point(i, R * ratio).join(','));
      svg.appendChild(el('polygon', {
        points: pts.join(' '), fill: 'none', stroke: line, 'stroke-width': 1
      }));
    });

    // Spokes
    for (var i = 0; i < n; i++) {
      var p = point(i, R);
      svg.appendChild(el('line', {
        x1: cx, y1: cy, x2: p[0], y2: p[1], stroke: line, 'stroke-width': 1
      }));
    }

    // Data polygon
    var dataPts = data.map(function (item, index) {
      return point(index, R * Math.max(0, Math.min(10, item.value)) / 10).join(',');
    });
    svg.appendChild(el('polygon', {
      points: dataPts.join(' '),
      fill: accent, 'fill-opacity': 0.16,
      stroke: accent, 'stroke-width': 2, 'stroke-linejoin': 'round'
    }));

    // Vertex dots
    data.forEach(function (item, index) {
      var p = point(index, R * Math.max(0, Math.min(10, item.value)) / 10);
      svg.appendChild(el('circle', {
        cx: p[0], cy: p[1], r: 3.5, fill: accent,
        stroke: cssVar('--surface', '#fff'), 'stroke-width': 1.5
      }));
    });

    // Axis labels
    data.forEach(function (item, index) {
      var p = point(index, R + 26);
      var anchor = 'middle';
      if (p[0] < cx - 12) anchor = 'end';
      else if (p[0] > cx + 12) anchor = 'start';

      var label = el('text', {
        x: p[0], y: p[1], 'text-anchor': anchor, 'dominant-baseline': 'middle',
        'font-size': 10.5, 'font-weight': 550, fill: muted,
        'font-family': 'inherit'
      });
      // Wrap two-word labels onto two lines to avoid clipping.
      var words = String(item.axis).split(' ');
      if (words.length > 1) {
        label.appendChild(el('tspan', { x: p[0], dy: '-0.4em' }, words[0]));
        label.appendChild(el('tspan', { x: p[0], dy: '1.15em' }, words.slice(1).join(' ')));
      } else {
        label.textContent = item.axis;
      }
      svg.appendChild(label);
    });

    container.appendChild(svg);
  }

  /* --------------------------------------------------------
     Horizontal bars — weighted contribution per dimension
     -------------------------------------------------------- */
  function bars(container, data) {
    container.innerHTML = '';
    if (!data || !data.length) {
      container.appendChild(empty('No breakdown available.'));
      return;
    }

    var rowH = 44, padTop = 8, W = 420;
    var H = padTop + data.length * rowH;
    var svg = svgRoot(W, H);
    svg.setAttribute('aria-label', 'Bar chart of each score dimension');

    var track = cssVar('--surface-3', '#efeee6');
    var textColor = cssVar('--text-2', '#4a4844');
    var mutedColor = cssVar('--muted', '#78756e');
    var labelW = 128, barX = labelW + 8, barW = W - barX - 46;

    data.forEach(function (item, index) {
      var y = padTop + index * rowH;
      var value = Math.max(0, Math.min(10, item.value));
      var color = scoreColor(value);

      svg.appendChild(el('text', {
        x: 0, y: y + 15, 'font-size': 12, 'font-weight': 550,
        fill: textColor, 'font-family': 'inherit'
      }, item.label));

      svg.appendChild(el('text', {
        x: 0, y: y + 30, 'font-size': 10.5, fill: mutedColor, 'font-family': 'inherit'
      }, item.weight + '% weight'));

      svg.appendChild(el('rect', {
        x: barX, y: y + 10, width: barW, height: 9, rx: 4.5, fill: track
      }));

      var fill = el('rect', {
        x: barX, y: y + 10, width: 0, height: 9, rx: 4.5, fill: color
      });
      svg.appendChild(fill);

      svg.appendChild(el('text', {
        x: W, y: y + 19, 'text-anchor': 'end', 'font-size': 12.5,
        'font-weight': 600, fill: color, 'font-family': 'inherit'
      }, value.toFixed(1)));

      // Animate on the next frame so the transition actually runs.
      (function (node, target) {
        requestAnimationFrame(function () {
          node.style.transition = 'width 0.7s cubic-bezier(0.32,0.72,0,1)';
          node.setAttribute('width', target);
        });
      })(fill, (barW * value) / 10);
    });

    container.appendChild(svg);
  }

  /* --------------------------------------------------------
     Histogram — distribution of asking prices
     -------------------------------------------------------- */
  function histogram(container, data) {
    container.innerHTML = '';
    if (!data || data.length < 3) {
      container.appendChild(empty('Not enough listings to plot a price distribution.'));
      return;
    }

    var W = 460, H = 220, padL = 8, padR = 8, padB = 42, padT = 12;
    var svg = svgRoot(W, H);
    svg.setAttribute('aria-label', 'Distribution of asking prices');

    var accent = cssVar('--accent', '#d97757');
    var mutedColor = cssVar('--muted', '#78756e');
    var line = cssVar('--border', '#e6e3d9');

    var plotW = W - padL - padR;
    var plotH = H - padT - padB;
    var maxCount = Math.max.apply(null, data.map(function (d) { return d.count; })) || 1;
    var gap = 3;
    var barW = (plotW - gap * (data.length - 1)) / data.length;

    svg.appendChild(el('line', {
      x1: padL, y1: padT + plotH, x2: W - padR, y2: padT + plotH,
      stroke: line, 'stroke-width': 1
    }));

    data.forEach(function (bucket, index) {
      var h = Math.max(2, (bucket.count / maxCount) * plotH);
      var x = padL + index * (barW + gap);
      var y = padT + plotH - h;

      var rect = el('rect', {
        x: x, y: padT + plotH, width: barW, height: 0, rx: 3,
        fill: accent, 'fill-opacity': 0.75
      });
      rect.appendChild(el('title', {}, bucket.count + ' listings from ' + bucket.label));
      svg.appendChild(rect);

      (function (node, targetY, targetH) {
        requestAnimationFrame(function () {
          node.style.transition = 'y 0.6s cubic-bezier(0.32,0.72,0,1), height 0.6s cubic-bezier(0.32,0.72,0,1)';
          node.setAttribute('y', targetY);
          node.setAttribute('height', targetH);
        });
      })(rect, y, h);

      if (bucket.count > 0) {
        svg.appendChild(el('text', {
          x: x + barW / 2, y: y - 4, 'text-anchor': 'middle',
          'font-size': 9.5, fill: mutedColor, 'font-family': 'inherit'
        }, bucket.count));
      }

      // Label every other bucket so the axis stays readable.
      if (index % 2 === 0 || data.length <= 6) {
        svg.appendChild(el('text', {
          x: x + barW / 2, y: padT + plotH + 15, 'text-anchor': 'middle',
          'font-size': 9.5, fill: mutedColor, 'font-family': 'inherit'
        }, bucket.label));
      }
    });

    svg.appendChild(el('text', {
      x: W / 2, y: H - 6, 'text-anchor': 'middle',
      'font-size': 10.5, fill: mutedColor, 'font-family': 'inherit'
    }, 'Asking price (PKR)'));

    container.appendChild(svg);
  }

  /* --------------------------------------------------------
     Trend line — monthly average price history
     -------------------------------------------------------- */
  function trend(container, data) {
    container.innerHTML = '';
    if (!data || data.length < 2) {
      container.appendChild(empty(
        'Price history builds up as this area is re-analysed each month. ' +
        'At least two monthly snapshots are needed to plot a trend.'
      ));
      return;
    }

    var W = 460, H = 200, padL = 8, padR = 8, padT = 14, padB = 30;
    var svg = svgRoot(W, H);
    svg.setAttribute('aria-label', 'Monthly average asking price trend');

    var accent = cssVar('--accent', '#d97757');
    var mutedColor = cssVar('--muted', '#78756e');
    var line = cssVar('--border', '#e6e3d9');

    var plotW = W - padL - padR;
    var plotH = H - padT - padB;
    var prices = data.map(function (d) { return d.price; });
    var min = Math.min.apply(null, prices);
    var max = Math.max.apply(null, prices);
    if (max === min) { max = min * 1.1 || 1; min = min * 0.9; }

    function px(i) { return padL + (plotW * i) / (data.length - 1); }
    function py(v) { return padT + plotH - ((v - min) / (max - min)) * plotH; }

    [0, 0.5, 1].forEach(function (ratio) {
      var y = padT + plotH * ratio;
      svg.appendChild(el('line', {
        x1: padL, y1: y, x2: W - padR, y2: y,
        stroke: line, 'stroke-width': 1, 'stroke-dasharray': ratio === 1 ? null : '3 4'
      }));
    });

    var linePts = data.map(function (d, i) { return px(i) + ',' + py(d.price); });
    var areaPts = [padL + ',' + (padT + plotH)]
      .concat(linePts)
      .concat([(W - padR) + ',' + (padT + plotH)]);

    svg.appendChild(el('polygon', {
      points: areaPts.join(' '), fill: accent, 'fill-opacity': 0.1
    }));
    svg.appendChild(el('polyline', {
      points: linePts.join(' '), fill: 'none', stroke: accent,
      'stroke-width': 2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round'
    }));

    data.forEach(function (d, i) {
      var dot = el('circle', {
        cx: px(i), cy: py(d.price), r: 3.5, fill: accent,
        stroke: cssVar('--surface', '#fff'), 'stroke-width': 1.5
      });
      dot.appendChild(el('title', {}, d.month + ': ' + formatPkr(d.price)));
      svg.appendChild(dot);

      if (i === 0 || i === data.length - 1 || data.length <= 6) {
        svg.appendChild(el('text', {
          x: px(i), y: H - 10, 'text-anchor': i === 0 ? 'start' : (i === data.length - 1 ? 'end' : 'middle'),
          'font-size': 9.5, fill: mutedColor, 'font-family': 'inherit'
        }, d.month));
      }
    });

    container.appendChild(svg);
  }

  function formatPkr(value) {
    if (!value) return 'N/A';
    if (value >= 1e7) return (value / 1e7).toFixed(2).replace(/\.?0+$/, '') + ' Crore';
    if (value >= 1e5) return (value / 1e5).toFixed(1).replace(/\.?0+$/, '') + ' Lakh';
    return Math.round(value).toLocaleString();
  }

  /* --------------------------------------------------------
     Score ring — the headline dial
     -------------------------------------------------------- */
  function ring(container, score, color) {
    container.innerHTML = '';
    var size = 150, stroke = 10, r = (size - stroke) / 2, c = 2 * Math.PI * r;
    var svg = svgRoot(size, size);
    svg.setAttribute('width', size);
    svg.setAttribute('height', size);
    svg.setAttribute('aria-label', 'Investment score ' + score + ' out of 10');

    svg.appendChild(el('circle', {
      cx: size / 2, cy: size / 2, r: r, fill: 'none',
      stroke: cssVar('--surface-3', '#efeee6'), 'stroke-width': stroke
    }));

    var arc = el('circle', {
      cx: size / 2, cy: size / 2, r: r, fill: 'none',
      stroke: color, 'stroke-width': stroke, 'stroke-linecap': 'round',
      'stroke-dasharray': c, 'stroke-dashoffset': c
    });
    svg.appendChild(arc);
    container.appendChild(svg);

    requestAnimationFrame(function () {
      arc.style.transition = 'stroke-dashoffset 0.9s cubic-bezier(0.32,0.72,0,1)';
      arc.setAttribute('stroke-dashoffset', c * (1 - Math.max(0, Math.min(10, score)) / 10));
    });
  }

  global.Charts = {
    radar: radar,
    bars: bars,
    histogram: histogram,
    trend: trend,
    ring: ring,
    scoreColor: scoreColor,
    formatPkr: formatPkr
  };
})(window);
