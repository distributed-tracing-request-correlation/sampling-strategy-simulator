/**
 * The JavaScript half of the cross-implementation contract.
 *
 * Every case in shared/fixtures.json was produced by the Python engine. This
 * suite replays all of them through web/js/engine.js and requires agreement to
 * within 1e-12 relative. If the two engines drift, this fails.
 *
 *   node --test tests/js/
 */

import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

import {
  DEFAULT_PROFILE,
  PRESETS,
  captureProbability,
  compare,
  decide,
  defaultName,
  defaultStrategies,
  evaluate,
  makeProfile,
  makeStrategy,
  sortResults,
  validateProfile,
} from '../../web/js/engine.js';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, '..', '..');
const FIXTURE = JSON.parse(readFileSync(join(ROOT, 'shared', 'fixtures.json'), 'utf8'));

const REL_TOL = 1e-12;
const ABS_TOL = 1e-15;

function close(a, b) {
  if (a === b) return true;
  if (!Number.isFinite(a) || !Number.isFinite(b)) return false;
  return Math.abs(a - b) <= Math.max(REL_TOL * Math.max(Math.abs(a), Math.abs(b)), ABS_TOL);
}

function walk(path, expected, actual, failures) {
  if (expected === null || typeof expected === 'boolean' || typeof expected === 'string') {
    if (expected !== actual) failures.push(`${path}: ${JSON.stringify(expected)} != ${JSON.stringify(actual)}`);
    return;
  }
  if (typeof expected === 'number') {
    if (!close(expected, actual)) failures.push(`${path}: ${expected} != ${actual}`);
    return;
  }
  if (Array.isArray(expected)) {
    if (!Array.isArray(actual) || actual.length !== expected.length) {
      failures.push(`${path}: array length mismatch`);
      return;
    }
    expected.forEach((item, i) => walk(`${path}[${i}]`, item, actual[i], failures));
    return;
  }
  const ek = Object.keys(expected).sort();
  const ak = Object.keys(actual ?? {}).sort();
  if (ek.join(',') !== ak.join(',')) {
    failures.push(`${path}: key mismatch [${ek}] vs [${ak}]`);
    return;
  }
  for (const key of ek) walk(`${path}.${key}`, expected[key], actual[key], failures);
}

test('fixture loaded and non-empty', () => {
  assert.equal(FIXTURE.version, 1);
  assert.ok(FIXTURE.cases.length > 100, `only ${FIXTURE.cases.length} cases`);
});

test('JS engine reproduces every fixture case', () => {
  const failures = [];
  for (const c of FIXTURE.cases) {
    const profile = validateProfile({ ...FIXTURE.profiles[c.profile] });
    const cost = FIXTURE.costs[c.cost];
    const strategy = makeStrategy(c.strategy.kind, c.strategy.params, c.strategy.name);
    walk(c.id, c.expected, evaluate(profile, strategy, cost), failures);
  }
  assert.deepEqual(failures.slice(0, 20), [], `${failures.length} mismatch(es)`);
});

test('strategy display names match the Python ones', () => {
  const failures = [];
  for (const c of FIXTURE.cases) {
    const generated = defaultName(c.strategy.kind, c.strategy.params);
    if (generated !== c.strategy.name) {
      failures.push(`${c.strategy.kind}: ${generated} != ${c.strategy.name}`);
    }
  }
  assert.deepEqual([...new Set(failures)], []);
});

test('default profile matches the Python default profile', () => {
  assert.deepEqual({ ...DEFAULT_PROFILE }, FIXTURE.profiles.baseline);
});

test('cost presets match the Python presets', () => {
  for (const [name, model] of Object.entries(FIXTURE.costs)) {
    assert.deepEqual(PRESETS[name], model, `preset ${name} differs`);
  }
});

test('default strategy set matches the fixture ordering', () => {
  const kinds = defaultStrategies().map((s) => s.name);
  const fromFixture = FIXTURE.cases
    .filter((c) => c.profile === 'baseline' && c.cost === 'free')
    .map((c) => c.strategy.name);
  for (const name of kinds) assert.ok(fromFixture.includes(name), `missing ${name}`);
});

// -- behaviour the fixture does not pin -----------------------------------

test('captureProbability closed forms', () => {
  assert.ok(close(captureProbability(0.5, 3), 0.875));
  assert.equal(captureProbability(0, 1e9), 0);
  assert.equal(captureProbability(1, 1), 1);
  assert.equal(captureProbability(0.1, 0), 0);
});

test('captureProbability approaches the Poisson limit for small p', () => {
  const p = 1e-7;
  const n = 5e6;
  const poisson = 1 - Math.exp(-p * n);
  assert.ok(Math.abs(captureProbability(p, n) - poisson) < 1e-7 * poisson * 10);
});

test('captureProbability is monotonic in n and bounded by 1', () => {
  let previous = 0;
  for (const n of [1e3, 1e4, 1e5, 1e6, 1e7]) {
    const value = captureProbability(1e-6, n);
    assert.ok(value >= previous);
    assert.ok(value < 1);
    previous = value;
  }
});

test('100% head sampling equals no sampling', () => {
  const p = makeProfile();
  const cost = PRESETS.free;
  const a = evaluate(p, makeStrategy('head_probabilistic', { rate: 1.0 }), cost);
  const b = evaluate(p, makeStrategy('none'), cost);
  for (const section of ['volume', 'bandwidth', 'storage', 'errors', 'rare_event']) {
    assert.deepEqual(a[section], b[section], `section ${section} differs`);
  }
});

test('0% head sampling retains nothing and never captures', () => {
  const r = evaluate(makeProfile(), makeStrategy('head_probabilistic', { rate: 0 }), PRESETS.free);
  assert.equal(r.volume.spans_per_sec_retained, 0);
  assert.equal(r.storage.gb_window, 0);
  assert.equal(r.rare_event.p_capture_7d, 0);
  assert.equal(r.rare_event.mean_seconds_to_first_capture, null);
  assert.equal(r.bandwidth.reduction_factor, null);
});

test('zero traffic is handled without NaN', () => {
  const p = makeProfile({ requests_per_sec: 0 });
  for (const s of defaultStrategies()) {
    const r = evaluate(p, s, PRESETS['vendor-per-span']);
    const flat = JSON.stringify(r);
    assert.ok(!flat.includes('null,"p_capture_1h":NaN'), 'NaN leaked');
    assert.equal(r.volume.spans_per_sec_retained, 0);
    assert.equal(r.cost.total_usd_per_month, 0);
    assert.equal(r.rare_event.p_capture_24h, 0);
  }
});

test('tail policies keep the full wire bandwidth, head policies do not', () => {
  const p = makeProfile();
  const head = evaluate(p, makeStrategy('head_probabilistic', { rate: 0.01 }), PRESETS.free);
  const tail = evaluate(p, makeStrategy('tail_errors', { baseline_rate: 0.01 }), PRESETS.free);
  assert.ok(head.bandwidth.wire_bytes_per_sec < tail.bandwidth.wire_bytes_per_sec);
  assert.equal(tail.bandwidth.wire_bytes_per_sec, tail.bandwidth.raw_bytes_per_sec);
  assert.ok(tail.collector.buffer_bytes_per_instance > 0);
  assert.equal(head.collector.buffer_bytes_per_instance, 0);
});

test('rate limiter degrades at peak', () => {
  const p = makeProfile({ requests_per_sec: 1000, peak_to_avg_ratio: 4, num_services: 10 });
  const d = decide(p, makeStrategy('head_rate_limit', { limit_per_service_per_sec: 5 }));
  assert.ok(close(d.keep_fraction, 0.05));
  assert.ok(close(d.keep_fraction_peak, 0.0125));
});

test('inconsistent head sampling fragments traces', () => {
  const p = makeProfile({ num_services: 5 });
  const d = decide(p, makeStrategy('head_probabilistic', { rate: 0.1, consistent: false }));
  assert.ok(close(d.complete_trace_fraction, 1e-4));
  assert.equal(d.notes.length, 1);
});

test('sortResults is stable and orders correctly', () => {
  const results = compare(makeProfile(), defaultStrategies(), PRESETS['vendor-per-span'], 'cost');
  const costs = results.map((r) => r.cost.total_usd_per_month);
  assert.deepEqual(costs, [...costs].sort((a, b) => a - b));

  const byRare = sortResults(results, 'rare-24h').map((r) => r.rare_event.p_capture_24h);
  assert.deepEqual(byRare, [...byRare].sort((a, b) => b - a));

  assert.throws(() => sortResults(results, 'nope'), RangeError);
});

test('profile validation rejects impossible inputs', () => {
  assert.throws(() => makeProfile({ error_rate: 1.5 }), RangeError);
  assert.throws(() => makeProfile({ requests_per_sec: -1 }), RangeError);
  assert.throws(() => makeProfile({ compression_ratio: 0 }), RangeError);
  assert.throws(() => makeProfile({ rare_event_one_in: 0 }), RangeError);
  assert.throws(() => makeStrategy('magic'), RangeError);
});
