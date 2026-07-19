/**
 * Hand-rolled SVG charts. No chart library, no dependencies.
 *
 * Everything is drawn against CSS custom properties (--series-1..4, --grid,
 * --text-*) so light and dark mode are two selected palettes rather than an
 * automatic inversion. Colours come from the validated categorical order; no
 * chart relies on colour alone — every series is direct-labelled or legended,
 * and the results table is the table view.
 */

import { shortNumber, pct, pctAxis, usd } from './format.js';

const NS = 'http://www.w3.org/2000/svg';

const PAD = { top: 28, right: 78, bottom: 46, left: 66 };

function el(name, attrs = {}, text) {
  const node = document.createElementNS(NS, name);
  for (const [k, v] of Object.entries(attrs)) {
    if (v !== null && v !== undefined) node.setAttribute(k, String(v));
  }
  if (text !== undefined) node.textContent = text;
  return node;
}

function frame(container, { width = 640, height = 300, title, desc }) {
  container.textContent = '';
  const svg = el('svg', {
    viewBox: `0 0 ${width} ${height}`,
    preserveAspectRatio: 'xMidYMid meet',
    role: 'img',
    'aria-label': desc ? `${title}. ${desc}` : title,
    class: 'chart-svg',
  });
  svg.appendChild(el('title', {}, title));
  if (desc) svg.appendChild(el('desc', {}, desc));
  container.appendChild(svg);
  return svg;
}

/* ---------- scales ---------- */

function linearScale(domain, range) {
  const [d0, d1] = domain;
  const [r0, r1] = range;
  const span = d1 - d0 || 1;
  const fn = (v) => r0 + ((v - d0) / span) * (r1 - r0);
  fn.domain = domain;
  fn.range = range;
  fn.invert = (p) => d0 + ((p - r0) / (r1 - r0)) * span;
  return fn;
}

function logScale(domain, range) {
  const [d0, d1] = domain;
  const [r0, r1] = range;
  const l0 = Math.log10(d0);
  const l1 = Math.log10(d1);
  const span = l1 - l0 || 1;
  const fn = (v) => r0 + ((Math.log10(Math.max(v, d0)) - l0) / span) * (r1 - r0);
  fn.domain = domain;
  fn.range = range;
  fn.invert = (p) => Math.pow(10, l0 + ((p - r0) / (r1 - r0)) * span);
  return fn;
}

function niceTicks(min, max, count = 5) {
  if (!(max > min)) return [min];
  const raw = (max - min) / count;
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const norm = raw / mag;
  const step = (norm >= 5 ? 10 : norm >= 2 ? 5 : norm >= 1 ? 2 : 1) * mag;
  const ticks = [];
  for (let t = Math.ceil(min / step) * step; t <= max + step * 1e-9; t += step) {
    ticks.push(Math.abs(t) < step * 1e-9 ? 0 : t);
  }
  return ticks;
}

function decadeTicks(min, max) {
  const ticks = [];
  for (let e = Math.floor(Math.log10(min)); e <= Math.ceil(Math.log10(max)); e += 1) {
    const v = Math.pow(10, e);
    if (v >= min * 0.999 && v <= max * 1.001) ticks.push(v);
  }
  return ticks;
}

/* ---------- shared chrome ---------- */

function drawAxes(svg, { x, y, width, height, xTicks, yTicks, xFormat, yFormat, xLabel, yLabel }) {
  const grid = el('g', { class: 'grid' });
  for (const t of yTicks) {
    const py = y(t);
    grid.appendChild(el('line', { x1: PAD.left, x2: width - PAD.right, y1: py, y2: py }));
  }
  svg.appendChild(grid);

  const axis = el('g', { class: 'axis' });
  axis.appendChild(
    el('line', {
      x1: PAD.left,
      x2: width - PAD.right,
      y1: height - PAD.bottom,
      y2: height - PAD.bottom,
    }),
  );
  svg.appendChild(axis);

  const labels = el('g', { class: 'tick-label' });
  for (const t of yTicks) {
    labels.appendChild(
      el('text', { x: PAD.left - 8, y: y(t) + 4, 'text-anchor': 'end' }, yFormat(t)),
    );
  }
  for (const t of xTicks) {
    labels.appendChild(
      el(
        'text',
        { x: x(t), y: height - PAD.bottom + 18, 'text-anchor': 'middle' },
        xFormat(t),
      ),
    );
  }
  svg.appendChild(labels);

  const axisTitles = el('g', { class: 'axis-title' });
  axisTitles.appendChild(
    el(
      'text',
      { x: (PAD.left + width - PAD.right) / 2, y: height - 8, 'text-anchor': 'middle' },
      xLabel,
    ),
  );
  axisTitles.appendChild(
    el(
      'text',
      {
        x: 14,
        y: (PAD.top + height - PAD.bottom) / 2,
        'text-anchor': 'middle',
        transform: `rotate(-90 14 ${(PAD.top + height - PAD.bottom) / 2})`,
      },
      yLabel,
    ),
  );
  svg.appendChild(axisTitles);
}

/**
 * Push overlapping labels apart along y while keeping their original order,
 * so converging series stay individually readable.
 */
function separate(labels, minGap, top, bottom) {
  const sorted = [...labels].sort((a, b) => a.y - b.y);
  for (let i = 1; i < sorted.length; i += 1) {
    const gap = sorted[i].y - sorted[i - 1].y;
    if (gap < minGap) sorted[i].y = sorted[i - 1].y + minGap;
  }
  const overflow = sorted[sorted.length - 1].y - bottom;
  if (overflow > 0) for (const l of sorted) l.y -= overflow;
  if (sorted[0].y < top) {
    const shift = top - sorted[0].y;
    for (const l of sorted) l.y += shift;
  }
  return sorted;
}

function path(points) {
  return points.map((p, i) => `${i === 0 ? 'M' : 'L'}${p[0].toFixed(2)} ${p[1].toFixed(2)}`).join(' ');
}

/**
 * Crosshair + tooltip layer. Reads the nearest sample on the x axis and calls
 * back with the datum so each chart formats its own readout.
 */
function attachHover(svg, { width, height, x, samples, render, container }) {
  const tip = document.createElement('div');
  tip.className = 'chart-tooltip';
  tip.hidden = true;
  container.appendChild(tip);

  const cross = el('line', {
    class: 'crosshair',
    y1: PAD.top,
    y2: height - PAD.bottom,
    x1: 0,
    x2: 0,
    visibility: 'hidden',
  });
  svg.appendChild(cross);

  const surface = el('rect', {
    x: PAD.left,
    y: PAD.top,
    width: Math.max(0, width - PAD.left - PAD.right),
    height: Math.max(0, height - PAD.top - PAD.bottom),
    fill: 'transparent',
    class: 'hover-surface',
  });
  svg.appendChild(surface);

  const move = (event) => {
    const rect = svg.getBoundingClientRect();
    const px = ((event.clientX - rect.left) / rect.width) * width;
    let best = samples[0];
    let bestDistance = Infinity;
    for (const s of samples) {
      const d = Math.abs(x(s.x) - px);
      if (d < bestDistance) {
        bestDistance = d;
        best = s;
      }
    }
    if (!best) return;
    cross.setAttribute('x1', x(best.x));
    cross.setAttribute('x2', x(best.x));
    cross.setAttribute('visibility', 'visible');
    tip.innerHTML = render(best);
    tip.hidden = false;
    const box = container.getBoundingClientRect();
    const left = ((x(best.x) / width) * box.width) + 12;
    tip.style.left = `${Math.min(left, box.width - 190)}px`;
    tip.style.top = '12px';
  };
  const leave = () => {
    cross.setAttribute('visibility', 'hidden');
    tip.hidden = true;
  };
  surface.addEventListener('pointermove', move);
  surface.addEventListener('pointerleave', leave);
  svg.addEventListener('pointerleave', leave);
}

/* ---------- chart 1: retained volume vs head sampling rate ---------- */

export function drawVolumeChart(container, sweep, current) {
  const width = 640;
  const height = 300;
  const svg = frame(container, {
    width,
    height,
    title: 'Retained spans per second against head sampling rate',
    desc:
      'Retained span throughput rises linearly with the sampling rate on a logarithmic ' +
      'rate axis, so each tenfold rate increase is a tenfold volume increase.',
  });

  const x = logScale([sweep[0].rate, sweep[sweep.length - 1].rate], [PAD.left, width - PAD.right]);
  const maxY = Math.max(...sweep.map((s) => s.spans));
  const y = logScale([Math.max(maxY / 1e5, 1e-3), maxY], [height - PAD.bottom, PAD.top]);

  drawAxes(svg, {
    x,
    y,
    width,
    height,
    xTicks: decadeTicks(x.domain[0], x.domain[1]),
    yTicks: decadeTicks(y.domain[0], y.domain[1]),
    xFormat: (v) => pctAxis(v),
    yFormat: (v) => shortNumber(v),
    xLabel: 'Head sampling rate (log scale)',
    yLabel: 'Spans/s retained',
  });

  svg.appendChild(
    el('path', {
      class: 'series series-1',
      d: path(sweep.map((s) => [x(s.rate), y(Math.max(s.spans, y.domain[0]))])),
    }),
  );

  if (current) {
    markCurrent(svg, x(current.rate), y(Math.max(current.spans, y.domain[0])), width);
  }

  attachHover(svg, {
    width,
    height,
    x,
    container,
    samples: sweep.map((s) => ({ x: s.rate, ...s })),
    render: (s) =>
      `<strong>${pct(s.rate)} head rate</strong>` +
      `<span>${shortNumber(s.spans)} spans/s retained</span>` +
      `<span>${shortNumber(s.traces)} traces/s retained</span>`,
  });
}

/* ---------- chart 2: monthly cost vs head sampling rate ---------- */

export function drawCostChart(container, sweep, current, presetName) {
  const width = 640;
  const height = 300;
  const svg = frame(container, {
    width,
    height,
    title: `Estimated monthly cost against head sampling rate (${presetName})`,
    desc:
      'Monthly cost against sampling rate. Where the curve flattens at low rates, a fixed ' +
      'monthly term dominates and sampling harder buys nothing.',
  });

  const x = logScale([sweep[0].rate, sweep[sweep.length - 1].rate], [PAD.left, width - PAD.right]);
  const maxY = Math.max(...sweep.map((s) => s.cost), 1);
  const y = linearScale([0, maxY * 1.08], [height - PAD.bottom, PAD.top]);

  drawAxes(svg, {
    x,
    y,
    width,
    height,
    xTicks: decadeTicks(x.domain[0], x.domain[1]),
    yTicks: niceTicks(0, maxY * 1.08, 5),
    xFormat: (v) => pctAxis(v),
    yFormat: (v) => usd(v),
    xLabel: 'Head sampling rate (log scale)',
    yLabel: 'Estimated USD / month',
  });

  const points = sweep.map((s) => [x(s.rate), y(s.cost)]);
  const area = `${path(points)} L${points[points.length - 1][0].toFixed(2)} ${
    height - PAD.bottom
  } L${points[0][0].toFixed(2)} ${height - PAD.bottom} Z`;
  svg.appendChild(el('path', { class: 'area area-1', d: area }));
  svg.appendChild(el('path', { class: 'series series-1', d: path(points) }));

  if (current) markCurrent(svg, x(current.rate), y(current.cost), width);

  attachHover(svg, {
    width,
    height,
    x,
    container,
    samples: sweep.map((s) => ({ x: s.rate, ...s })),
    render: (s) =>
      `<strong>${pct(s.rate)} head rate</strong>` +
      `<span>${usd(s.cost)} / month</span>` +
      `<span>${shortNumber(s.storedGb)} GB retained</span>`,
  });
}

/* ---------- chart 3: rare-event capture probability vs rate ---------- */

const WINDOW_SERIES = [
  { key: 'p1h', label: '1 hour', slot: 1 },
  { key: 'p24h', label: '24 hours', slot: 2 },
  { key: 'p7d', label: '7 days', slot: 3 },
];

export function drawCaptureChart(container, sweep, current, oneIn) {
  const width = 640;
  const height = 300;
  const svg = frame(container, {
    width,
    height,
    title: `Probability of capturing a 1-in-${shortNumber(oneIn)} event`,
    desc:
      'Probability of catching at least one instance of the rare event within a window, ' +
      'against head sampling rate on a logarithmic axis. Three windows are shown: one hour, ' +
      'twenty-four hours and seven days.',
  });

  const x = logScale([sweep[0].rate, sweep[sweep.length - 1].rate], [PAD.left, width - PAD.right]);
  const y = linearScale([0, 1], [height - PAD.bottom, PAD.top]);

  drawAxes(svg, {
    x,
    y,
    width,
    height,
    xTicks: decadeTicks(x.domain[0], x.domain[1]),
    yTicks: [0, 0.25, 0.5, 0.75, 1],
    xFormat: (v) => pctAxis(v),
    yFormat: (v) => `${Math.round(v * 100)}%`,
    xLabel: 'Head sampling rate (log scale)',
    yLabel: 'P(at least one capture)',
  });

  const labels = [];
  for (const series of WINDOW_SERIES) {
    const points = sweep.map((s) => [x(s.rate), y(s[series.key])]);
    svg.appendChild(el('path', { class: `series series-${series.slot}`, d: path(points) }));
    const last = points[points.length - 1];
    labels.push({ ...series, x: last[0] + 8, y: last[1] + 4 });
  }
  // Direct labels at the right-hand end — identity is never colour-alone. The
  // three curves converge at high sampling rates, so nudge the labels apart.
  for (const label of separate(labels, 14, PAD.top + 6, height - PAD.bottom)) {
    svg.appendChild(
      el('text', { class: `direct-label label-${label.slot}`, x: label.x, y: label.y }, label.label),
    );
  }

  if (current) markCurrent(svg, x(current.rate), y(current.p24h), width);

  attachHover(svg, {
    width,
    height,
    x,
    container,
    samples: sweep.map((s) => ({ x: s.rate, ...s })),
    render: (s) =>
      `<strong>${pct(s.rate)} head rate</strong>` +
      `<span>1 h: ${pct(s.p1h)}</span>` +
      `<span>24 h: ${pct(s.p24h)}</span>` +
      `<span>7 d: ${pct(s.p7d)}</span>`,
  });
}

/* ---------- chart 4: stacked storage breakdown by strategy ---------- */

export function drawStorageChart(container, rows, retentionDays) {
  const width = 640;
  const barHeight = 26;
  const gap = 12;
  const height = PAD.top + rows.length * (barHeight + gap) + 52;
  const svg = frame(container, {
    width,
    height,
    title: `Stored bytes over a ${retentionDays}-day retention window, by strategy`,
    desc:
      'Horizontal stacked bars, one per strategy, splitting retained storage into the part ' +
      'occupied by traces containing an error and the part occupied by every other trace.',
  });

  const labelWidth = 190;
  const plotLeft = labelWidth + 12;
  const plotRight = width - 96;
  const maxValue = Math.max(...rows.map((r) => r.total), 1);
  const x = linearScale([0, maxValue], [plotLeft, plotRight]);

  rows.forEach((row, i) => {
    const top = PAD.top + i * (barHeight + gap);
    svg.appendChild(
      el(
        'text',
        { class: 'row-label', x: labelWidth, y: top + barHeight / 2 + 4, 'text-anchor': 'end' },
        row.label,
      ),
    );

    const segments = [
      { value: row.errorBytes, slot: 1 },
      { value: row.otherBytes, slot: 2 },
    ];
    let cursor = plotLeft;
    for (const seg of segments) {
      const w = x(seg.value) - x(0);
      if (w <= 0.5) continue;
      // 2px surface gap between stacked segments.
      const drawn = Math.max(w - 2, 1);
      svg.appendChild(
        el('rect', {
          class: `bar bar-${seg.slot}`,
          x: cursor,
          y: top,
          width: drawn,
          height: barHeight,
          rx: 3,
        }),
      );
      cursor += w;
    }
    svg.appendChild(
      el(
        'text',
        { class: 'value-label', x: cursor + 8, y: top + barHeight / 2 + 4 },
        `${shortNumber(row.total / 1e9)} GB`,
      ),
    );

    const hit = el('rect', {
      x: plotLeft,
      y: top,
      width: Math.max(1, plotRight - plotLeft),
      height: barHeight,
      fill: 'transparent',
    });
    hit.appendChild(
      el(
        'title',
        {},
        `${row.label}: ${(row.total / 1e9).toFixed(2)} GB total — ` +
          `${(row.errorBytes / 1e9).toFixed(2)} GB error traces, ` +
          `${(row.otherBytes / 1e9).toFixed(2)} GB other traces`,
      ),
    );
    svg.appendChild(hit);
  });

  const legend = el('g', { class: 'legend', transform: `translate(${plotLeft}, ${height - 22})` });
  [
    { label: 'Traces containing an error', slot: 1 },
    { label: 'All other traces', slot: 2 },
  ].forEach((entry, i) => {
    const dx = i * 220;
    legend.appendChild(
      el('rect', { class: `bar bar-${entry.slot}`, x: dx, y: -9, width: 11, height: 11, rx: 2 }),
    );
    legend.appendChild(el('text', { class: 'legend-label', x: dx + 17, y: 0 }, entry.label));
  });
  svg.appendChild(legend);
}

function markCurrent(svg, px, py, width) {
  svg.appendChild(
    el('line', {
      class: 'current-marker',
      x1: px,
      x2: px,
      y1: PAD.top,
      y2: py,
    }),
  );
  svg.appendChild(el('circle', { class: 'current-dot', cx: px, cy: py, r: 5 }));
  const anchor = px > width * 0.7 ? 'end' : 'start';
  svg.appendChild(
    el(
      'text',
      { class: 'current-label', x: px + (anchor === 'end' ? -9 : 9), y: PAD.top - 10, 'text-anchor': anchor },
      'current rate',
    ),
  );
}
