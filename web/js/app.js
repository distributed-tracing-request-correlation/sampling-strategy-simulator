/**
 * UI wiring. All maths lives in engine.js; this file only reads controls,
 * re-renders, and keeps the URL hash in sync.
 */

import {
  DEFAULT_PRESET,
  PRESETS,
  evaluate,
  makeStrategy,
  sortResults,
  validateProfile,
} from './engine.js';
import { ARTICLES, STRATEGY_ARTICLE, STRATEGY_EXPLAINER } from './articles.js';
import { humanBytes, humanCount, humanDuration, pct, shortNumber, usd } from './format.js';
import { drawCaptureChart, drawCostChart, drawStorageChart, drawVolumeChart } from './charts.js';
import { DEFAULT_TUNING, decodeState, encodeState } from './state.js';
import { TABLE_COLUMNS, download, toCsv, toMarkdown } from './export.js';

const $ = (id) => document.getElementById(id);

const CONTROLS = [
  { id: 'rps', field: 'requests_per_sec' },
  { id: 'spans-per-trace', field: 'spans_per_trace' },
  { id: 'span-size', field: 'span_size_bytes' },
  { id: 'error-rate', field: 'error_rate', scale: 0.01 },
  { id: 'slow-rate', field: 'slow_trace_rate', scale: 0.01 },
  { id: 'rare-one-in', field: 'rare_event_one_in' },
  { id: 'retention', field: 'retention_days' },
  { id: 'services', field: 'num_services' },
  { id: 'peak-ratio', field: 'peak_to_avg_ratio' },
  { id: 'compression', field: 'compression_ratio' },
  { id: 'decision-wait', field: 'decision_wait_seconds' },
  { id: 'memory-overhead', field: 'memory_overhead_factor' },
  { id: 'collectors', field: 'collector_instances' },
];

const TUNING_CONTROLS = [
  { id: 'head-rate', field: 'headRate', scale: 0.01 },
  { id: 'rate-limit', field: 'rateLimit' },
  { id: 'adaptive-target', field: 'adaptiveTarget' },
  { id: 'baseline', field: 'baseline', scale: 0.01 },
];

let state = { profile: null, tuning: null, preset: DEFAULT_PRESET, sort: 'cost' };
let latest = { results: [], cost: null };
let suppressHashRead = false;

function strategiesFor(tuning) {
  return [
    makeStrategy('none'),
    makeStrategy('head_probabilistic', { rate: tuning.headRate }),
    makeStrategy('head_probabilistic', { rate: tuning.headRate, consistent: false }),
    makeStrategy('head_rate_limit', { limit_per_service_per_sec: tuning.rateLimit }),
    makeStrategy('adaptive', { target_traces_per_sec: tuning.adaptiveTarget }),
    makeStrategy('tail_errors', { baseline_rate: tuning.baseline }),
    makeStrategy('tail_latency', { baseline_rate: tuning.baseline }),
    makeStrategy('tail_composite', { baseline_rate: tuning.baseline }),
  ];
}

/* ---------- control plumbing ---------- */

function readControls() {
  const profile = { ...state.profile };
  for (const c of CONTROLS) {
    const input = $(c.id);
    if (!input) continue;
    const raw = Number(input.value);
    if (Number.isFinite(raw)) profile[c.field] = c.scale ? raw * c.scale : raw;
  }
  profile.rare_event_is_error = $('rare-is-error').checked;
  profile.bill_ingest_pre_sampling = $('bill-pre-sampling').checked;

  const tuning = { ...state.tuning };
  for (const c of TUNING_CONTROLS) {
    const raw = Number($(c.id).value);
    if (Number.isFinite(raw)) tuning[c.field] = c.scale ? raw * c.scale : raw;
  }
  return { profile, tuning, preset: $('cost-preset').value, sort: $('sort-by').value };
}

function writeControls() {
  for (const c of CONTROLS) {
    const input = $(c.id);
    if (!input) continue;
    const value = c.scale ? state.profile[c.field] / c.scale : state.profile[c.field];
    input.value = String(Number(value.toPrecision(12)));
    syncPair(input);
  }
  for (const c of TUNING_CONTROLS) {
    const input = $(c.id);
    const value = c.scale ? state.tuning[c.field] / c.scale : state.tuning[c.field];
    input.value = String(Number(value.toPrecision(12)));
    syncPair(input);
  }
  $('rare-is-error').checked = state.profile.rare_event_is_error;
  $('bill-pre-sampling').checked = state.profile.bill_ingest_pre_sampling;
  $('cost-preset').value = state.preset;
  $('sort-by').value = state.sort;
}

/** Range and number inputs are paired via data-pair; keep them equal. */
function syncPair(input) {
  const partnerId = input.dataset.pair;
  if (!partnerId) return;
  const partner = $(partnerId);
  if (partner && partner.value !== input.value) partner.value = input.value;
}

/* ---------- rendering ---------- */

function render() {
  const cost = PRESETS[state.preset];
  const profile = state.profile;
  const strategies = strategiesFor(state.tuning);
  const results = sortResults(
    strategies.map((s) => evaluate(profile, s, cost)),
    state.sort,
  );
  latest = { results, cost };

  renderHeadline(results, profile);
  renderTable(results);
  renderCards(results, profile);
  renderCharts(profile, cost, results);
  $('cost-note').textContent = cost.note;

  const hash = encodeState(state);
  suppressHashRead = true;
  window.location.replace(`${window.location.pathname}${window.location.search}#${hash}`);
  window.setTimeout(() => {
    suppressHashRead = false;
  }, 0);
}

function renderHeadline(results, profile) {
  const none = results.find((r) => r.strategy.kind === 'none');
  const composite = results.find((r) => r.strategy.kind === 'tail_composite');
  const head = results.find(
    (r) => r.strategy.kind === 'head_probabilistic' && r.sampling.complete_trace_fraction === 1,
  );
  const tiles = [
    {
      label: 'Unsampled span throughput',
      value: `${shortNumber(none.volume.spans_per_sec_total)} spans/s`,
      note: `${humanBytes(none.bandwidth.raw_bytes_per_sec)}/s uncompressed`,
    },
    {
      label: `Head @ ${pct(head.sampling.keep_fraction)} — errors lost/day`,
      value: humanCount(head.errors.errors_dropped_per_day),
      note: `of ${humanCount(head.errors.errors_per_day)} error traces per day`,
    },
    {
      label: 'Tail composite — decision buffer per collector',
      value: humanBytes(composite.collector.buffer_bytes_per_instance),
      note: `${profile.decision_wait_seconds} s wait, sized at peak x${profile.peak_to_avg_ratio}`,
    },
    {
      label: `Head @ ${pct(head.sampling.keep_fraction)} — P(catch rare event, 24 h)`,
      value: pct(head.rare_event.p_capture_24h),
      note: `mean wait ${humanDuration(head.rare_event.mean_seconds_to_first_capture)}`,
    },
  ];
  $('headline').innerHTML = tiles
    .map(
      (t) =>
        `<div class="tile"><span class="tile-label">${escapeHtml(t.label)}</span>` +
        `<span class="tile-value">${escapeHtml(t.value)}</span>` +
        `<span class="tile-note">${escapeHtml(t.note)}</span></div>`,
    )
    .join('');
}

function renderTable(results) {
  const head = `<tr>${TABLE_COLUMNS.map(
    ([label, , align]) => `<th scope="col" class="align-${align}">${escapeHtml(label)}</th>`,
  ).join('')}</tr>`;
  const body = results
    .map((r) => {
      const cells = TABLE_COLUMNS.map(([, fn, align], i) =>
        i === 0
          ? `<th scope="row" class="align-${align}">${escapeHtml(fn(r))}</th>`
          : `<td class="align-${align}">${escapeHtml(fn(r))}</td>`,
      ).join('');
      return `<tr>${cells}</tr>`;
    })
    .join('');
  $('results-head').innerHTML = head;
  $('results-body').innerHTML = body;
}

function renderCards(results, profile) {
  $('cards').innerHTML = results
    .map((r) => {
      const article = ARTICLES[STRATEGY_ARTICLE[r.strategy.kind]];
      const notes = r.notes.map((n) => `<p class="card-note">${escapeHtml(n)}</p>`).join('');
      const buffer = r.collector.applies
        ? `<div><dt>Decision buffer / collector</dt><dd>${escapeHtml(
            humanBytes(r.collector.buffer_bytes_per_instance),
          )}</dd></div>`
        : '';
      const peak =
        r.sampling.keep_fraction_peak !== r.sampling.keep_fraction
          ? `<div><dt>Keep rate at peak</dt><dd>${escapeHtml(
              pct(r.sampling.keep_fraction_peak),
            )}</dd></div>`
          : '';
      return `<article class="card">
  <h3>${escapeHtml(r.strategy.name)}</h3>
  <p class="card-explainer">${escapeHtml(STRATEGY_EXPLAINER[r.strategy.kind])}
    <a href="${article.url}" rel="noopener">${escapeHtml(article.title)}</a></p>
  <dl class="card-stats">
    <div><dt>Traces kept</dt><dd>${escapeHtml(
      humanCount(r.volume.traces_per_sec_retained),
    )}/s</dd></div>
    ${peak}
    <div><dt>App &rarr; collector</dt><dd>${escapeHtml(
      humanBytes(r.bandwidth.wire_bytes_per_sec),
    )}/s</dd></div>
    <div><dt>Stored over ${escapeHtml(String(profile.retention_days))} d</dt><dd>${escapeHtml(
      humanBytes(r.storage.bytes_window),
    )}</dd></div>
    <div><dt>Estimated cost</dt><dd>${escapeHtml(usd(r.cost.total_usd_per_month))}/mo</dd></div>
    <div><dt>Error traces dropped</dt><dd>${escapeHtml(
      humanCount(r.errors.errors_dropped_per_day),
    )}/day</dd></div>
    <div><dt>P(catch rare event, 24 h)</dt><dd>${escapeHtml(
      pct(r.rare_event.p_capture_24h),
    )}</dd></div>
    <div><dt>Mean time to first capture</dt><dd>${escapeHtml(
      humanDuration(r.rare_event.mean_seconds_to_first_capture),
    )}</dd></div>
    ${buffer}
  </dl>
  ${notes}
</article>`;
    })
    .join('');
}

const SWEEP_MIN = 1e-4;
const SWEEP_MAX = 1;
const SWEEP_STEPS = 80;

function sweepRates() {
  const rates = [];
  const l0 = Math.log10(SWEEP_MIN);
  const l1 = Math.log10(SWEEP_MAX);
  for (let i = 0; i <= SWEEP_STEPS; i += 1) {
    rates.push(Math.pow(10, l0 + ((l1 - l0) * i) / SWEEP_STEPS));
  }
  return rates;
}

function renderCharts(profile, cost, results) {
  const sweep = sweepRates().map((rate) => {
    const r = evaluate(profile, makeStrategy('head_probabilistic', { rate }), cost);
    return {
      rate,
      traces: r.volume.traces_per_sec_retained,
      spans: r.volume.spans_per_sec_retained,
      cost: r.cost.total_usd_per_month,
      storedGb: r.storage.gb_window,
      p1h: r.rare_event.p_capture_1h,
      p24h: r.rare_event.p_capture_24h,
      p7d: r.rare_event.p_capture_7d,
    };
  });

  const currentRate = Math.min(Math.max(state.tuning.headRate, SWEEP_MIN), SWEEP_MAX);
  const at = evaluate(profile, makeStrategy('head_probabilistic', { rate: currentRate }), cost);
  const current = {
    rate: currentRate,
    spans: at.volume.spans_per_sec_retained,
    cost: at.cost.total_usd_per_month,
    p24h: at.rare_event.p_capture_24h,
  };

  drawVolumeChart($('chart-volume'), sweep, current);
  drawCostChart($('chart-cost'), sweep, current, cost.name);
  drawCaptureChart($('chart-capture'), sweep, current, profile.rare_event_one_in);

  const rows = results.map((r) => {
    const totalRetained = r.volume.traces_per_sec_retained;
    const errorRetained =
      profile.requests_per_sec * profile.error_rate * r.sampling.error_keep_fraction;
    const errorShare = totalRetained > 0 ? Math.min(1, errorRetained / totalRetained) : 0;
    const total = r.storage.bytes_window;
    return {
      label: r.strategy.name,
      total,
      errorBytes: total * errorShare,
      otherBytes: total * (1 - errorShare),
    };
  });
  drawStorageChart($('chart-storage'), rows, profile.retention_days);
}

function escapeHtml(value) {
  return String(value).replace(
    /[&<>"']/g,
    (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch],
  );
}

/* ---------- events ---------- */

function onInput() {
  const next = readControls();
  try {
    validateProfile(next.profile);
  } catch (error) {
    $('validation').textContent = error.message;
    $('validation').hidden = false;
    return;
  }
  $('validation').hidden = true;
  state = next;
  render();
}

function flash(button, message) {
  const original = button.dataset.label || button.textContent;
  button.dataset.label = original;
  button.textContent = message;
  window.setTimeout(() => {
    button.textContent = button.dataset.label;
  }, 1600);
}

function wire() {
  const inputs = document.querySelectorAll('input[type="range"], input[type="number"]');
  for (const input of inputs) {
    input.addEventListener('input', (event) => {
      syncPair(event.target);
      onInput();
    });
  }
  for (const id of ['rare-is-error', 'bill-pre-sampling', 'cost-preset', 'sort-by']) {
    $(id).addEventListener('change', onInput);
  }

  $('reset').addEventListener('click', () => {
    const fresh = decodeState('');
    state = { profile: fresh.profile, tuning: fresh.tuning, preset: fresh.preset, sort: 'cost' };
    writeControls();
    render();
  });

  $('share').addEventListener('click', async (event) => {
    const url = window.location.href;
    try {
      await navigator.clipboard.writeText(url);
      flash(event.currentTarget, 'Link copied');
    } catch {
      window.prompt('Copy this link', url);
    }
  });

  $('export-csv').addEventListener('click', () => {
    download('sampling-comparison.csv', toCsv(latest.results), 'text/csv');
  });
  $('export-md').addEventListener('click', () => {
    download(
      'sampling-comparison.md',
      toMarkdown(latest.results, state.profile, latest.cost.note),
      'text/markdown',
    );
  });
  $('copy-md').addEventListener('click', async (event) => {
    const text = toMarkdown(latest.results, state.profile, latest.cost.note);
    try {
      await navigator.clipboard.writeText(text);
      flash(event.currentTarget, 'Markdown copied');
    } catch {
      window.prompt('Copy the markdown table', text);
    }
  });

  window.addEventListener('hashchange', () => {
    if (suppressHashRead) return;
    const decoded = decodeState(window.location.hash);
    state = {
      profile: decoded.profile,
      tuning: decoded.tuning,
      preset: decoded.preset,
      sort: decoded.sort,
    };
    writeControls();
    render();
  });
}

function boot() {
  const decoded = decodeState(window.location.hash);
  state = {
    profile: decoded.profile,
    tuning: decoded.tuning,
    preset: decoded.preset,
    sort: decoded.sort,
  };
  const presetSelect = $('cost-preset');
  presetSelect.innerHTML = Object.keys(PRESETS)
    .map((name) => `<option value="${name}">${name}</option>`)
    .join('');
  writeControls();
  wire();
  render();
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', boot);
} else {
  boot();
}

export { DEFAULT_TUNING };
