/**
 * Shareable state in the URL hash.
 *
 * The hash is deliberately readable rather than base64-packed, so a colleague
 * can see what changed in a pasted link and edit it by hand. Short keys keep it
 * to roughly one line.
 */

import { DEFAULT_PROFILE, DEFAULT_PRESET, PRESETS, validateProfile } from './engine.js';

const PROFILE_KEYS = {
  rps: 'requests_per_sec',
  spt: 'spans_per_trace',
  sz: 'span_size_bytes',
  err: 'error_rate',
  slow: 'slow_trace_rate',
  rare: 'rare_event_one_in',
  ret: 'retention_days',
  svc: 'num_services',
  peak: 'peak_to_avg_ratio',
  comp: 'compression_ratio',
  dw: 'decision_wait_seconds',
  mem: 'memory_overhead_factor',
  coll: 'collector_instances',
};

const BOOL_KEYS = {
  rerr: 'rare_event_is_error',
  pre: 'bill_ingest_pre_sampling',
};

export const DEFAULT_TUNING = Object.freeze({
  headRate: 0.1,
  rateLimit: 5,
  adaptiveTarget: 50,
  baseline: 0.01,
});

const TUNING_KEYS = {
  hr: 'headRate',
  rl: 'rateLimit',
  at: 'adaptiveTarget',
  bl: 'baseline',
};

export function encodeState({ profile, tuning, preset, sort }) {
  const params = new URLSearchParams();
  for (const [short, field] of Object.entries(PROFILE_KEYS)) {
    if (profile[field] !== DEFAULT_PROFILE[field]) params.set(short, trim(profile[field]));
  }
  for (const [short, field] of Object.entries(BOOL_KEYS)) {
    if (profile[field] !== DEFAULT_PROFILE[field]) params.set(short, profile[field] ? '1' : '0');
  }
  for (const [short, field] of Object.entries(TUNING_KEYS)) {
    if (tuning[field] !== DEFAULT_TUNING[field]) params.set(short, trim(tuning[field]));
  }
  if (preset !== DEFAULT_PRESET) params.set('cost', preset);
  if (sort && sort !== 'cost') params.set('sort', sort);
  return params.toString();
}

export function decodeState(hash) {
  const params = new URLSearchParams((hash || '').replace(/^#/, ''));
  const profile = { ...DEFAULT_PROFILE };
  const tuning = { ...DEFAULT_TUNING };
  let preset = DEFAULT_PRESET;
  let sort = 'cost';

  for (const [short, field] of Object.entries(PROFILE_KEYS)) {
    const raw = params.get(short);
    if (raw === null) continue;
    const value = Number(raw);
    if (Number.isFinite(value)) profile[field] = value;
  }
  for (const [short, field] of Object.entries(BOOL_KEYS)) {
    const raw = params.get(short);
    if (raw !== null) profile[field] = raw === '1' || raw === 'true';
  }
  for (const [short, field] of Object.entries(TUNING_KEYS)) {
    const raw = params.get(short);
    if (raw === null) continue;
    const value = Number(raw);
    if (Number.isFinite(value)) tuning[field] = value;
  }
  const costParam = params.get('cost');
  if (costParam && Object.hasOwn(PRESETS, costParam)) preset = costParam;
  const sortParam = params.get('sort');
  if (sortParam) sort = sortParam;

  let valid = true;
  try {
    validateProfile(profile);
  } catch {
    valid = false;
  }
  return { profile: valid ? profile : { ...DEFAULT_PROFILE }, tuning, preset, sort, valid };
}

function trim(value) {
  return String(Number(value.toPrecision(12)));
}
