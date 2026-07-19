"""Human- and machine-readable renderings of engine results."""

from __future__ import annotations

import csv
import io
import json
import math
from typing import Any, Callable, Iterable

from .profile import Profile

# Article deep links, used by the CLI's --explain output and by the web app.
SITE = "https://www.distributed-tracing.com/"
ARTICLES: dict[str, tuple[str, str]] = {
    "head_vs_tail": (
        "Choosing between head-based and tail-based sampling",
        SITE
        + "distributed-tracing-fundamentals-architecture/"
        "choosing-between-head-based-and-tail-based-sampling/",
    ),
    "cheatsheet": (
        "Head-based vs tail-based sampling cheatsheet",
        SITE
        + "distributed-tracing-fundamentals-architecture/"
        "choosing-between-head-based-and-tail-based-sampling/"
        "head-based-vs-tail-based-sampling-cheatsheet/",
    ),
    "when_tail": (
        "When to use tail-based sampling for microservices",
        SITE
        + "distributed-tracing-fundamentals-architecture/"
        "choosing-between-head-based-and-tail-based-sampling/"
        "when-to-use-tail-based-sampling-for-microservices/",
    ),
    "storage": (
        "Trace storage backend comparison: Jaeger vs Tempo",
        SITE
        + "distributed-tracing-fundamentals-architecture/"
        "trace-storage-backend-comparison-jaeger-vs-tempo/",
    ),
    "retention": (
        "Configuring Jaeger retention policies for compliance",
        SITE
        + "distributed-tracing-fundamentals-architecture/"
        "trace-storage-backend-comparison-jaeger-vs-tempo/"
        "configuring-jaeger-retention-policies-for-compliance/",
    ),
    "collector": (
        "OpenTelemetry Collector pipeline configuration",
        SITE
        + "sdk-implementation-context-propagation/"
        "opentelemetry-collector-pipeline-configuration/",
    ),
    "memory_limiter": (
        "Configuring the batch and memory_limiter processors",
        SITE
        + "sdk-implementation-context-propagation/"
        "opentelemetry-collector-pipeline-configuration/"
        "configuring-the-batch-and-memory-limiter-processors/",
    ),
    "span_lifecycle": (
        "Span lifecycle and parent-child relationships",
        SITE
        + "distributed-tracing-fundamentals-architecture/"
        "span-lifecycle-and-parent-child-relationships/",
    ),
}

STRATEGY_ARTICLE: dict[str, str] = {
    "none": "head_vs_tail",
    "head_probabilistic": "head_vs_tail",
    "head_rate_limit": "cheatsheet",
    "adaptive": "cheatsheet",
    "tail_errors": "when_tail",
    "tail_latency": "when_tail",
    "tail_composite": "when_tail",
}

STRATEGY_EXPLAINER: dict[str, str] = {
    "none": "Keep everything. The honest baseline every other row is measured against.",
    "head_probabilistic": (
        "Decide at the root span and propagate the decision, so traces stay whole. "
        "Cheap and stateless, but blind: it cannot know the trace was interesting."
    ),
    "head_rate_limit": (
        "Each service admits at most N traces/sec. Bounds cost precisely and "
        "degrades hardest exactly when traffic spikes."
    ),
    "adaptive": (
        "Continuously retune the head rate to hold a fixed trace budget. Predictable "
        "bills, but the effective rate drops during the incident you wanted to see."
    ),
    "tail_errors": (
        "Buffer each trace until it completes, then keep every error plus a "
        "baseline sample of successes. Perfect error recall, full ingest bandwidth."
    ),
    "tail_latency": (
        "Keep traces slower than a threshold, plus a baseline. Finds the tail of "
        "the latency distribution; misses fast failures."
    ),
    "tail_composite": (
        "OR several policies together — errors, latency, plus a baseline — which is "
        "what most production tail configurations actually look like."
    ),
}


def human_bytes(value: float) -> str:
    if value is None:
        return "-"
    if value < 1000:
        return f"{value:.0f} B"
    for unit, scale in (
        ("TB", 1e12),
        ("GB", 1e9),
        ("MB", 1e6),
        ("kB", 1e3),
    ):
        if value >= scale:
            return f"{value / scale:.2f} {unit}"
    return f"{value:.0f} B"


def human_rate(value: float) -> str:
    return f"{human_bytes(value)}/s"


def human_duration(seconds: float | None) -> str:
    if seconds is None or math.isinf(seconds):
        return "never"
    if seconds < 1:
        return f"{seconds * 1000:.0f} ms"
    if seconds < 90:
        return f"{seconds:.1f} s"
    if seconds < 5400:
        return f"{seconds / 60:.1f} min"
    if seconds < 172800:
        return f"{seconds / 3600:.1f} h"
    if seconds < 63113852:
        return f"{seconds / 86400:.1f} d"
    return f"{seconds / 31556952:.1f} y"


def human_count(value: float) -> str:
    if value == 0:
        return "0"
    if value < 0.01:
        return f"{value:.2e}"
    if value < 1000:
        return f"{value:,.2f}".rstrip("0").rstrip(".")
    return f"{value:,.0f}"


def pct(value: float) -> str:
    """Percent with four significant figures, falling back to scientific
    notation only below 0.01% — where a decimal rendering would be all zeros."""
    if value == 0:
        return "0%"
    scaled = value * 100
    if scaled >= 0.01:
        return f"{scaled:.4g}%"
    return f"{scaled:.2e}%"


def usd(value: float) -> str:
    return f"${value:,.2f}"


def _kv(label: str, value: str, width: int = 26) -> str:
    """One aligned ``label   value`` line for the detail report."""
    return f"  {label:<{width}}{value}"


Column = tuple[str, Callable[[dict[str, Any]], str], str]

COLUMNS: list[Column] = [
    ("Strategy", lambda r: r["strategy"]["name"], "left"),
    ("Keep", lambda r: pct(r["sampling"]["keep_fraction"]), "right"),
    ("Whole", lambda r: pct(r["sampling"]["complete_trace_fraction"]), "right"),
    ("Traces/s", lambda r: human_count(r["volume"]["traces_per_sec_retained"]), "right"),
    ("Spans/s", lambda r: human_count(r["volume"]["spans_per_sec_retained"]), "right"),
    ("Wire", lambda r: human_rate(r["bandwidth"]["wire_bytes_per_sec"]), "right"),
    ("Stored", lambda r: human_bytes(r["storage"]["bytes_window"]), "right"),
    ("$/month", lambda r: usd(r["cost"]["total_usd_per_month"]), "right"),
    (
        "Errors lost/day",
        lambda r: human_count(r["errors"]["errors_dropped_per_day"]),
        "right",
    ),
    ("P(rare|24h)", lambda r: pct(r["rare_event"]["p_capture_24h"]), "right"),
    (
        "TTFC",
        lambda r: human_duration(r["rare_event"]["mean_seconds_to_first_capture"]),
        "right",
    ),
    (
        "Buffer/instance",
        lambda r: (
            human_bytes(r["collector"]["buffer_bytes_per_instance"])
            if r["collector"]["applies"]
            else "-"
        ),
        "right",
    ),
]


def _rows(results: Iterable[dict[str, Any]]) -> list[list[str]]:
    return [[fn(r) for _, fn, _ in COLUMNS] for r in results]


def render_table(results: list[dict[str, Any]]) -> str:
    headers = [h for h, _, _ in COLUMNS]
    aligns = [a for _, _, a in COLUMNS]
    rows = _rows(results)
    widths = [
        max(len(headers[i]), *(len(row[i]) for row in rows)) if rows else len(headers[i])
        for i in range(len(headers))
    ]

    def fmt(cells: list[str]) -> str:
        out = []
        for i, cell in enumerate(cells):
            out.append(cell.ljust(widths[i]) if aligns[i] == "left" else cell.rjust(widths[i]))
        return "  ".join(out).rstrip()

    lines = [fmt(headers), "  ".join("-" * w for w in widths)]
    lines.extend(fmt(row) for row in rows)
    return "\n".join(lines)


def render_markdown(results: list[dict[str, Any]]) -> str:
    headers = [h for h, _, _ in COLUMNS]
    aligns = [a for _, _, a in COLUMNS]
    sep = ["---" if a == "left" else "---:" for a in aligns]
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(sep) + " |"]
    for row in _rows(results):
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


CSV_FIELDS: list[tuple[str, Callable[[dict[str, Any]], Any]]] = [
    ("strategy", lambda r: r["strategy"]["name"]),
    ("kind", lambda r: r["strategy"]["kind"]),
    ("keep_fraction", lambda r: r["sampling"]["keep_fraction"]),
    ("keep_fraction_peak", lambda r: r["sampling"]["keep_fraction_peak"]),
    ("error_keep_fraction", lambda r: r["sampling"]["error_keep_fraction"]),
    ("traces_per_sec_retained", lambda r: r["volume"]["traces_per_sec_retained"]),
    ("spans_per_sec_retained", lambda r: r["volume"]["spans_per_sec_retained"]),
    ("wire_bytes_per_sec", lambda r: r["bandwidth"]["wire_bytes_per_sec"]),
    ("peak_wire_bytes_per_sec", lambda r: r["bandwidth"]["peak_wire_bytes_per_sec"]),
    ("stored_bytes_per_day", lambda r: r["storage"]["bytes_per_day"]),
    ("stored_gb_window", lambda r: r["storage"]["gb_window"]),
    ("buffer_bytes_per_instance", lambda r: r["collector"]["buffer_bytes_per_instance"]),
    ("total_usd_per_month", lambda r: r["cost"]["total_usd_per_month"]),
    ("errors_dropped_per_day", lambda r: r["errors"]["errors_dropped_per_day"]),
    ("p_capture_1h", lambda r: r["rare_event"]["p_capture_1h"]),
    ("p_capture_24h", lambda r: r["rare_event"]["p_capture_24h"]),
    ("p_capture_7d", lambda r: r["rare_event"]["p_capture_7d"]),
    (
        "mean_seconds_to_first_capture",
        lambda r: r["rare_event"]["mean_seconds_to_first_capture"],
    ),
]


def render_csv(results: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow([name for name, _ in CSV_FIELDS])
    for r in results:
        writer.writerow(["" if (v := fn(r)) is None else v for _, fn in CSV_FIELDS])
    return buf.getvalue().rstrip("\n")


def render_json(
    profile: Profile, results: list[dict[str, Any]], cost_note: str = ""
) -> str:
    payload = {
        "profile": profile.to_dict(),
        "cost_note": cost_note,
        "results": results,
    }
    return json.dumps(payload, indent=2, allow_nan=False)


def render_detail(profile: Profile, result: dict[str, Any]) -> str:
    """Long-form single-strategy report."""
    s, v, b = result["strategy"], result["volume"], result["bandwidth"]
    st, c, e = result["storage"], result["cost"], result["errors"]
    rare, coll, samp = result["rare_event"], result["collector"], result["sampling"]
    L: list[str] = []
    add = L.append

    add(s["name"])
    add("=" * len(s["name"]))
    add("")
    add(STRATEGY_EXPLAINER[s["kind"]])
    key = STRATEGY_ARTICLE[s["kind"]]
    title, url = ARTICLES[key]
    add(f"Background: {title} — {url}")
    add("")

    add("Sampling")
    add(f"  keep fraction (avg)     {pct(samp['keep_fraction'])}")
    add(f"  keep fraction (peak)    {pct(samp['keep_fraction_peak'])}")
    add(f"  error traces kept       {pct(samp['error_keep_fraction'])}")
    add(f"  rare-event traces kept  {pct(samp['rare_keep_fraction'])}")
    if samp["complete_trace_fraction"] < 1.0:
        add(f"  complete traces kept    {pct(samp['complete_trace_fraction'])}")
    add("")

    add("Volume")
    add(
        f"  traces/s   {human_count(v['traces_per_sec_retained'])}"
        f" of {human_count(v['traces_per_sec_total'])}"
    )
    add(
        f"  spans/s    {human_count(v['spans_per_sec_retained'])}"
        f" of {human_count(v['spans_per_sec_total'])}"
    )
    add(f"  spans/day  {human_count(v['spans_per_day_retained'])}")
    add("")

    add("Bandwidth (app -> collector)")
    add(_kv("uncompressed", human_rate(b["wire_bytes_per_sec"])))
    add(
        _kv(
            f"compressed {profile.compression_ratio:g}:1",
            human_rate(b["wire_bytes_per_sec_compressed"]),
        )
    )
    add(_kv(f"at peak x{profile.peak_to_avg_ratio:g}", human_rate(b["peak_wire_bytes_per_sec"])))
    if b["reduction_factor"]:
        add(_kv("reduction vs no sampling", f"{b['reduction_factor']:.1f}x"))
    add("")

    add(f"Storage (compression {profile.compression_ratio:g}:1, retention {profile.retention_days:g} d)")
    add(f"  per day        {human_bytes(st['bytes_per_day'])}")
    add(f"  steady state   {human_bytes(st['bytes_window'])}")
    add("")

    if coll["applies"]:
        add(f"Tail sampler decision buffer (decision_wait {profile.decision_wait_seconds:g}s, sized at peak)")
        add(_kv("spans held in memory", human_count(coll["spans_buffered"])))
        add(_kv("total", human_bytes(coll["buffer_bytes_total"])))
        add(
            _kv(
                f"per instance (x{profile.collector_instances:g})",
                human_bytes(coll["buffer_bytes_per_instance"]),
            )
        )
        add("  This is the number that OOMs tail-sampling collectors. Size the")
        add("  memory_limiter processor above it, and remember every span of a")
        add("  trace must reach the same instance.")
        title, url = ARTICLES["memory_limiter"]
        add(f"  See: {title} — {url}")
        add("")

    add(f"Cost ({c['preset']} preset — an estimate, not a quote)")
    for label, quantity, amount in (
        ("ingest", f"{c['ingest_gb_per_month']:,.1f} GB/month", c["ingest_usd"]),
        ("storage", f"{c['stored_gb']:,.1f} GB retained", c["storage_usd"]),
        ("spans", f"{c['spans_per_month'] / 1e6:,.1f} M/month", c["span_usd"]),
        ("fixed", "", c["fixed_usd"]),
    ):
        add(f"  {label:<9}{quantity:<22}{usd(amount):>12}")
    add(f"  {'total':<9}{'':<22}{usd(c['total_usd_per_month']) + '/month':>12}")
    add("")

    add("What you would miss")
    add(f"  error traces/day      {human_count(e['errors_per_day'])}")
    add(f"  captured              {human_count(e['errors_captured_per_day'])}")
    add(f"  dropped               {human_count(e['errors_dropped_per_day'])}")
    add("")

    add(f"Rare event (1 in {rare['one_in']:,.0f} requests)")
    add(f"  occurrences/day       {human_count(rare['occurrences_per_day'])}")
    add(f"  captured/day          {human_count(rare['captures_per_day'])}")
    add(f"  P(>=1 capture) 1h     {pct(rare['p_capture_1h'])}")
    add(f"  P(>=1 capture) 24h    {pct(rare['p_capture_24h'])}")
    add(f"  P(>=1 capture) 7d     {pct(rare['p_capture_7d'])}")
    add(f"  mean time to capture  {human_duration(rare['mean_seconds_to_first_capture'])}")
    add(f"  median                {human_duration(rare['median_seconds_to_first_capture'])}")

    if result["notes"]:
        add("")
        add("Notes")
        for note in result["notes"]:
            add(f"  - {note}")

    return "\n".join(L)
