/**
 * Sampling simulation engine — JavaScript mirror of samplingsim/engine.py.
 *
 * The Python package is the source of truth. This file reproduces it operation
 * for operation, and both are pinned to shared/fixtures.json by their
 * respective test suites, so neither can be changed alone without a test
 * failure. If you edit the maths here, edit samplingsim/engine.py too,
 * regenerate the fixture, and run both suites.
 *
 * Zero dependencies. Usable from a browser as an ES module and from Node.
 */

export const SECONDS_PER_DAY = 86400.0;
export const DAYS_PER_MONTH = 30.4375;
export const BYTES_PER_GB = 1e9;

const HOUR = 3600.0;
const DAY = SECONDS_PER_DAY;
const WEEK = 7.0 * SECONDS_PER_DAY;

export const KINDS = [
  'none',
  'head_probabilistic',
  'head_rate_limit',
  'tail_errors',
  'tail_latency',
  'tail_composite',
  'adaptive',
];

export const DEFAULT_PROFILE = Object.freeze({
  requests_per_sec: 1000.0,
  spans_per_trace: 20.0,
  span_size_bytes: 500.0,
  error_rate: 0.02,
  slow_trace_rate: 0.01,
  rare_event_one_in: 5000000.0,
  rare_event_is_error: true,
  retention_days: 14.0,
  num_services: 12.0,
  peak_to_avg_ratio: 3.0,
  compression_ratio: 8.0,
  decision_wait_seconds: 10.0,
  memory_overhead_factor: 2.0,
  collector_instances: 3.0,
  bill_ingest_pre_sampling: false,
});

export const PRESETS = Object.freeze({
  'self-hosted-tempo-s3': {
    name: 'self-hosted-tempo-s3',
    per_gb_ingest: 0.0,
    per_gb_stored_month: 0.023,
    per_million_spans: 0.0,
    fixed_monthly: 250.0,
    note:
      'Grafana Tempo writing blocks to S3 Standard at $0.023/GB-month. Ingest is free ' +
      'because you run the collectors; the fixed term is an estimate of ' +
      'distributor/ingester/querier compute.',
  },
  'jaeger-elasticsearch': {
    name: 'jaeger-elasticsearch',
    per_gb_ingest: 0.0,
    per_gb_stored_month: 0.1,
    per_million_spans: 0.0,
    fixed_monthly: 600.0,
    note:
      'Jaeger with an Elasticsearch backend. Storage is priced as attached block storage ' +
      'rather than object storage, and the index roughly doubles the on-disk footprint ' +
      'versus raw spans, which is why the per-GB figure is four times the S3 one.',
  },
  'vendor-per-span': {
    name: 'vendor-per-span',
    per_gb_ingest: 0.0,
    per_gb_stored_month: 0.0,
    per_million_spans: 0.5,
    fixed_monthly: 0.0,
    note:
      'A generic per-span SaaS price of $0.50 per million retained spans, retention ' +
      'included. Real quotes range from roughly $0.10 to $2.00 per million depending on ' +
      'volume and retention tier.',
  },
  'vendor-per-gb': {
    name: 'vendor-per-gb',
    per_gb_ingest: 0.3,
    per_gb_stored_month: 0.05,
    per_million_spans: 0.0,
    fixed_monthly: 0.0,
    note: 'A generic per-GB SaaS price: $0.30 per ingested GB plus $0.05 per GB-month retained.',
  },
  free: {
    name: 'free',
    per_gb_ingest: 0.0,
    per_gb_stored_month: 0.0,
    per_million_spans: 0.0,
    fixed_monthly: 0.0,
    note: 'All unit prices zero. Useful when you only care about volumes.',
  },
});

export const DEFAULT_PRESET = 'self-hosted-tempo-s3';

export function makeProfile(overrides = {}) {
  const profile = { ...DEFAULT_PROFILE, ...overrides };
  validateProfile(profile);
  return profile;
}

export function validateProfile(p) {
  for (const name of [
    'requests_per_sec',
    'spans_per_trace',
    'span_size_bytes',
    'retention_days',
    'decision_wait_seconds',
  ]) {
    if (!(p[name] >= 0)) throw new RangeError(`${name} must be >= 0`);
  }
  for (const name of ['error_rate', 'slow_trace_rate']) {
    if (!(p[name] >= 0 && p[name] <= 1)) throw new RangeError(`${name} must be between 0 and 1`);
  }
  if (!(p.rare_event_one_in > 0)) throw new RangeError('rare_event_one_in must be > 0');
  for (const name of [
    'num_services',
    'peak_to_avg_ratio',
    'compression_ratio',
    'collector_instances',
    'memory_overhead_factor',
  ]) {
    if (!(p[name] > 0)) throw new RangeError(`${name} must be > 0`);
  }
  return p;
}

function pctLabel(value) {
  let text = (value * 100).toFixed(6);
  if (text.includes('.')) text = text.replace(/0+$/, '').replace(/\.$/, '');
  return `${text}%`;
}

function num(value) {
  // Mirrors Python's %g-style formatting for the small integers used in names.
  return Number.isInteger(value) ? String(value) : String(value);
}

export function defaultName(kind, params = {}) {
  switch (kind) {
    case 'none':
      return 'No sampling';
    case 'head_probabilistic': {
      const rate = params.rate ?? 0.1;
      const suffix = params.consistent === false ? ', inconsistent' : '';
      return `Head probabilistic ${pctLabel(rate)}${suffix}`;
    }
    case 'head_rate_limit':
      return `Head rate limit ${num(params.limit_per_service_per_sec ?? 5.0)}/s/service`;
    case 'tail_errors':
      return `Tail: all errors + ${pctLabel(params.baseline_rate ?? 0.01)} baseline`;
    case 'tail_latency':
      return `Tail: slow traces + ${pctLabel(params.baseline_rate ?? 0.01)} baseline`;
    case 'tail_composite':
      return `Tail: errors OR slow + ${pctLabel(params.baseline_rate ?? 0.01)} baseline`;
    case 'adaptive':
      return `Adaptive budget ${num(params.target_traces_per_sec ?? 50.0)} traces/s`;
    default:
      return kind;
  }
}

export function makeStrategy(kind, params = {}, name = '') {
  if (!KINDS.includes(kind)) throw new RangeError(`unknown strategy kind ${kind}`);
  return { kind, name: name || defaultName(kind, params), params: { ...params } };
}

const clamp01 = (v) => (v < 0 ? 0 : v > 1 ? 1 : v);

/** P(A or B) for independent A and B. */
const union = (a, b) => a + b - a * b;

export function decide(profile, strategy) {
  const kind = strategy.kind;
  const params = strategy.params || {};
  const rps = profile.requests_per_sec;
  const peakRps = rps * profile.peak_to_avg_ratio;

  switch (kind) {
    case 'none':
      return {
        keep_fraction: 1.0,
        keep_fraction_peak: 1.0,
        error_keep_fraction: 1.0,
        rare_keep_fraction: 1.0,
        is_tail: false,
        complete_trace_fraction: 1.0,
        notes: [],
      };

    case 'head_probabilistic': {
      const rate = clamp01(params.rate ?? 0.1);
      const consistent = params.consistent !== false;
      const complete = consistent ? 1.0 : Math.pow(rate, profile.num_services - 1.0);
      const notes = consistent
        ? []
        : [
            'Each service samples independently, so only ' +
              `${(complete * 100).toFixed(2)}% of the traces you keep are complete.`,
          ];
      return {
        keep_fraction: rate,
        keep_fraction_peak: rate,
        error_keep_fraction: rate,
        rare_keep_fraction: rate,
        is_tail: false,
        complete_trace_fraction: complete,
        notes,
      };
    }

    case 'head_rate_limit': {
      const budget = (params.limit_per_service_per_sec ?? 5.0) * profile.num_services;
      const keep = rps <= 0 ? 1.0 : Math.min(1.0, budget / rps);
      const keepPeak = peakRps <= 0 ? 1.0 : Math.min(1.0, budget / peakRps);
      return {
        keep_fraction: keep,
        keep_fraction_peak: keepPeak,
        error_keep_fraction: keep,
        rare_keep_fraction: keep,
        is_tail: false,
        complete_trace_fraction: 1.0,
        notes: [
          'A rate limiter is blind to content: at peak it drops the same share of ' +
            'errors as of successes.',
        ],
      };
    }

    case 'adaptive': {
      const target = params.target_traces_per_sec ?? 50.0;
      const keep = rps <= 0 ? 1.0 : Math.min(1.0, target / rps);
      const keepPeak = peakRps <= 0 ? 1.0 : Math.min(1.0, target / peakRps);
      return {
        keep_fraction: keep,
        keep_fraction_peak: keepPeak,
        error_keep_fraction: keep,
        rare_keep_fraction: keep,
        is_tail: false,
        complete_trace_fraction: 1.0,
        notes: [
          'Holding a fixed trace budget means the sampling rate falls exactly when ' +
            'traffic — and usually incident volume — rises.',
        ],
      };
    }

    case 'tail_errors': {
      const baseline = clamp01(params.baseline_rate ?? 0.01);
      const keep = union(profile.error_rate, baseline);
      return {
        keep_fraction: keep,
        keep_fraction_peak: keep,
        error_keep_fraction: 1.0,
        rare_keep_fraction: profile.rare_event_is_error ? 1.0 : baseline,
        is_tail: true,
        complete_trace_fraction: 1.0,
        notes: [],
      };
    }

    case 'tail_latency': {
      const baseline = clamp01(params.baseline_rate ?? 0.01);
      const keep = union(profile.slow_trace_rate, baseline);
      // Under the independence assumption an error trace is slow with
      // probability slow_trace_rate, so errors are kept at the base rate.
      return {
        keep_fraction: keep,
        keep_fraction_peak: keep,
        error_keep_fraction: keep,
        rare_keep_fraction: keep,
        is_tail: true,
        complete_trace_fraction: 1.0,
        notes: [],
      };
    }

    case 'tail_composite': {
      const baseline = clamp01(params.baseline_rate ?? 0.01);
      const interesting = union(profile.error_rate, profile.slow_trace_rate);
      const keep = union(interesting, baseline);
      return {
        keep_fraction: keep,
        keep_fraction_peak: keep,
        error_keep_fraction: 1.0,
        rare_keep_fraction: profile.rare_event_is_error
          ? 1.0
          : union(profile.slow_trace_rate, baseline),
        is_tail: true,
        complete_trace_fraction: 1.0,
        notes: [
          'Error and latency policies are OR-ed and assumed independent; in practice ' +
            'errors correlate with latency, so the real union is a little smaller than ' +
            'modelled.',
        ],
      };
    }

    default:
      throw new RangeError(`unhandled kind ${kind}`);
  }
}

/**
 * P(at least one capture) = 1 - (1 - p)^n, evaluated with log1p/expm1 so that
 * it stays accurate for the very small p this tool deals in.
 */
export function captureProbability(perRequestProb, requests) {
  if (perRequestProb <= 0.0 || requests <= 0.0) return 0.0;
  if (perRequestProb >= 1.0) return 1.0;
  return -Math.expm1(requests * Math.log1p(-perRequestProb));
}

export function evaluate(profile, strategy, cost) {
  const d = decide(profile, strategy);

  const rps = profile.requests_per_sec;
  const spansPerTrace = profile.spans_per_trace;
  const spanBytes = profile.span_size_bytes;
  const peakRps = rps * profile.peak_to_avg_ratio;

  const tracesTotal = rps;
  const spansTotal = rps * spansPerTrace;
  const tracesRetained = rps * d.keep_fraction;
  const spansRetained = tracesRetained * spansPerTrace;
  const completeTracesRetained = tracesRetained * d.complete_trace_fraction;

  const rawBytesPerSec = spansTotal * spanBytes;
  let wireBytesPerSec;
  let peakWireBytesPerSec;
  if (d.is_tail) {
    wireBytesPerSec = rawBytesPerSec;
    peakWireBytesPerSec = peakRps * spansPerTrace * spanBytes;
  } else {
    wireBytesPerSec = spansRetained * spanBytes;
    peakWireBytesPerSec = peakRps * d.keep_fraction_peak * spansPerTrace * spanBytes;
  }
  const backendBytesPerSec = spansRetained * spanBytes;

  const storedBytesPerDay =
    (backendBytesPerSec * SECONDS_PER_DAY) / profile.compression_ratio;
  const storedBytesWindow = storedBytesPerDay * profile.retention_days;

  let spansBuffered = 0.0;
  let bufferBytesTotal = 0.0;
  let bufferBytesPerInstance = 0.0;
  if (d.is_tail) {
    spansBuffered = peakRps * spansPerTrace * profile.decision_wait_seconds;
    bufferBytesTotal = spansBuffered * spanBytes * profile.memory_overhead_factor;
    bufferBytesPerInstance = bufferBytesTotal / profile.collector_instances;
  }

  const billedIngestBytesPerSec =
    profile.bill_ingest_pre_sampling && d.is_tail ? rawBytesPerSec : backendBytesPerSec;
  const ingestGbPerMonth =
    (billedIngestBytesPerSec * SECONDS_PER_DAY * DAYS_PER_MONTH) / BYTES_PER_GB;
  const storedGb = storedBytesWindow / BYTES_PER_GB;
  const spansPerMonth = spansRetained * SECONDS_PER_DAY * DAYS_PER_MONTH;

  const ingestUsd = ingestGbPerMonth * cost.per_gb_ingest;
  const storageUsd = storedGb * cost.per_gb_stored_month;
  const spanUsd = (spansPerMonth / 1e6) * cost.per_million_spans;
  const totalUsd = ingestUsd + storageUsd + spanUsd + cost.fixed_monthly;

  const errorsPerDay = rps * SECONDS_PER_DAY * profile.error_rate;
  const errorsCapturedPerDay = errorsPerDay * d.error_keep_fraction;
  const errorsDroppedPerDay = errorsPerDay - errorsCapturedPerDay;

  const pEvent = 1.0 / profile.rare_event_one_in;
  const pCapture = pEvent * d.rare_keep_fraction;
  const occurrencesPerDay = rps * SECONDS_PER_DAY * pEvent;
  const capturesPerDay = rps * SECONDS_PER_DAY * pCapture;
  const captureRatePerSec = rps * pCapture;

  const meanSecondsToCapture = captureRatePerSec > 0 ? 1.0 / captureRatePerSec : null;
  const medianSecondsToCapture =
    captureRatePerSec > 0 ? Math.log(2.0) / captureRatePerSec : null;

  return {
    strategy: { kind: strategy.kind, name: strategy.name, params: { ...strategy.params } },
    sampling: {
      keep_fraction: d.keep_fraction,
      keep_fraction_peak: d.keep_fraction_peak,
      error_keep_fraction: d.error_keep_fraction,
      rare_keep_fraction: d.rare_keep_fraction,
      is_tail: d.is_tail,
      complete_trace_fraction: d.complete_trace_fraction,
    },
    notes: d.notes.slice(),
    volume: {
      traces_per_sec_total: tracesTotal,
      traces_per_sec_retained: tracesRetained,
      complete_traces_per_sec_retained: completeTracesRetained,
      spans_per_sec_total: spansTotal,
      spans_per_sec_retained: spansRetained,
      traces_per_day_retained: tracesRetained * SECONDS_PER_DAY,
      spans_per_day_retained: spansRetained * SECONDS_PER_DAY,
    },
    bandwidth: {
      raw_bytes_per_sec: rawBytesPerSec,
      wire_bytes_per_sec: wireBytesPerSec,
      wire_bytes_per_sec_compressed: wireBytesPerSec / profile.compression_ratio,
      peak_wire_bytes_per_sec: peakWireBytesPerSec,
      peak_wire_bytes_per_sec_compressed: peakWireBytesPerSec / profile.compression_ratio,
      backend_bytes_per_sec: backendBytesPerSec,
      reduction_factor: wireBytesPerSec > 0 ? rawBytesPerSec / wireBytesPerSec : null,
    },
    storage: {
      bytes_per_day_uncompressed: backendBytesPerSec * SECONDS_PER_DAY,
      bytes_per_day: storedBytesPerDay,
      bytes_window: storedBytesWindow,
      gb_window: storedGb,
    },
    collector: {
      applies: d.is_tail,
      spans_buffered: spansBuffered,
      buffer_bytes_total: bufferBytesTotal,
      buffer_bytes_per_instance: bufferBytesPerInstance,
      buffer_gb_per_instance: bufferBytesPerInstance / BYTES_PER_GB,
    },
    cost: {
      preset: cost.name,
      ingest_gb_per_month: ingestGbPerMonth,
      stored_gb: storedGb,
      spans_per_month: spansPerMonth,
      ingest_usd: ingestUsd,
      storage_usd: storageUsd,
      span_usd: spanUsd,
      fixed_usd: cost.fixed_monthly,
      total_usd_per_month: totalUsd,
    },
    errors: {
      errors_per_day: errorsPerDay,
      errors_captured_per_day: errorsCapturedPerDay,
      errors_dropped_per_day: errorsDroppedPerDay,
    },
    rare_event: {
      one_in: profile.rare_event_one_in,
      event_probability: pEvent,
      per_request_capture_probability: pCapture,
      occurrences_per_day: occurrencesPerDay,
      captures_per_day: capturesPerDay,
      mean_seconds_to_first_capture: meanSecondsToCapture,
      median_seconds_to_first_capture: medianSecondsToCapture,
      p_capture_1h: captureProbability(pCapture, rps * HOUR),
      p_capture_24h: captureProbability(pCapture, rps * DAY),
      p_capture_7d: captureProbability(pCapture, rps * WEEK),
    },
  };
}

export const SORT_KEYS = [
  'cost',
  'traces',
  'spans',
  'storage',
  'rare-24h',
  'errors-dropped',
  'none',
];

const SORT_FUNCS = {
  cost: (r) => r.cost.total_usd_per_month,
  traces: (r) => r.volume.traces_per_sec_retained,
  spans: (r) => r.volume.spans_per_sec_retained,
  storage: (r) => r.storage.gb_window,
  'errors-dropped': (r) => r.errors.errors_dropped_per_day,
  'rare-24h': (r) => -r.rare_event.p_capture_24h,
};

export function sortResults(results, sortBy = 'cost') {
  if (sortBy === 'none') return results.slice();
  const keyfn = SORT_FUNCS[sortBy];
  if (!keyfn) throw new RangeError(`unknown sort key ${sortBy}`);
  return results
    .map((r, i) => [keyfn(r), i, r])
    .sort((a, b) => a[0] - b[0] || a[1] - b[1])
    .map((entry) => entry[2]);
}

export function defaultStrategies() {
  return [
    makeStrategy('none'),
    makeStrategy('head_probabilistic', { rate: 0.1 }),
    makeStrategy('head_probabilistic', { rate: 0.01 }),
    makeStrategy('head_probabilistic', { rate: 0.1, consistent: false }),
    makeStrategy('head_rate_limit', { limit_per_service_per_sec: 5.0 }),
    makeStrategy('adaptive', { target_traces_per_sec: 50.0 }),
    makeStrategy('tail_errors', { baseline_rate: 0.01 }),
    makeStrategy('tail_latency', { baseline_rate: 0.01 }),
    makeStrategy('tail_composite', { baseline_rate: 0.01 }),
  ];
}

export function compare(profile, strategies, cost, sortBy = 'cost') {
  return sortResults(
    strategies.map((s) => evaluate(profile, s, cost)),
    sortBy,
  );
}
