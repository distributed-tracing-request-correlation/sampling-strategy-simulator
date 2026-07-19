/** Presentation helpers shared by the table, the cards and the charts. */

export function humanBytes(value) {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  if (value < 1000) return `${value.toFixed(0)} B`;
  for (const [unit, scale] of [
    ['PB', 1e15],
    ['TB', 1e12],
    ['GB', 1e9],
    ['MB', 1e6],
    ['kB', 1e3],
  ]) {
    if (value >= scale) return `${(value / scale).toFixed(2)} ${unit}`;
  }
  return `${value.toFixed(0)} B`;
}

export function humanRate(value) {
  return `${humanBytes(value)}/s`;
}

export function humanCount(value) {
  if (!Number.isFinite(value)) return '—';
  if (value === 0) return '0';
  if (value < 0.01) return value.toExponential(2);
  if (value < 1000) {
    const text = value.toFixed(2);
    return text.replace(/\.?0+$/, '');
  }
  return Math.round(value).toLocaleString('en-US');
}

export function humanDuration(seconds) {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return 'never';
  if (seconds < 1) return `${(seconds * 1000).toFixed(0)} ms`;
  if (seconds < 90) return `${seconds.toFixed(1)} s`;
  if (seconds < 5400) return `${(seconds / 60).toFixed(1)} min`;
  if (seconds < 172800) return `${(seconds / 3600).toFixed(1)} h`;
  if (seconds < 63113852) return `${(seconds / 86400).toFixed(1)} d`;
  return `${(seconds / 31556952).toFixed(1)} y`;
}

export function pct(value) {
  if (!Number.isFinite(value)) return '—';
  if (value === 0) return '0%';
  // Scientific notation only below 0.01%, where a decimal rendering is all zeros.
  const scaled = value * 100;
  if (scaled >= 0.01) return `${trimNumber(scaled, 4)}%`;
  return `${scaled.toExponential(1)}%`;
}

function trimNumber(value, sigfigs) {
  const text = value.toPrecision(sigfigs);
  return text.includes('.') ? text.replace(/\.?0+$/, '') : text;
}

/**
 * Percent formatting for axis ticks: always plain decimal, never exponential,
 * so a log rate axis reads 0.01% / 0.1% / 1% / 10% / 100%.
 */
export function pctAxis(value) {
  if (!Number.isFinite(value)) return '—';
  const scaled = value * 100;
  if (scaled === 0) return '0%';
  const decimals = Math.max(0, Math.min(6, Math.ceil(-Math.log10(Math.abs(scaled)))));
  return `${scaled.toFixed(decimals)}%`;
}

export function usd(value) {
  if (!Number.isFinite(value)) return '—';
  const abs = Math.abs(value);
  const digits = abs >= 100 ? 0 : 2;
  return `$${value.toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })}`;
}

export function shortNumber(value) {
  if (!Number.isFinite(value)) return '—';
  const abs = Math.abs(value);
  if (abs >= 1e12) return `${trimNumber(value / 1e12, 3)}T`;
  if (abs >= 1e9) return `${trimNumber(value / 1e9, 3)}B`;
  if (abs >= 1e6) return `${trimNumber(value / 1e6, 3)}M`;
  if (abs >= 1e3) return `${trimNumber(value / 1e3, 3)}k`;
  if (abs === 0) return '0';
  if (abs < 0.01) return value.toExponential(1);
  return trimNumber(value, 3);
}
