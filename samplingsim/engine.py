"""The simulation engine.

This module is the single source of truth for every number the project
produces. ``web/js/engine.js`` mirrors it operation for operation, and
``shared/fixtures.json`` — generated from this file — is asserted against by
both test suites so the two implementations cannot drift.

All formulas are written out in the README. Where an assumption is made it is
flagged in a comment, because an unflagged assumption in a cost model is how
you end up defending a spreadsheet in a budget meeting.
"""

from __future__ import annotations

import math
from typing import Any

from .cost import CostModel
from .profile import BYTES_PER_GB, DAYS_PER_MONTH, SECONDS_PER_DAY, Profile
from .strategy import Decision, Strategy, decide

HOUR = 3600.0
DAY = SECONDS_PER_DAY
WEEK = 7.0 * SECONDS_PER_DAY

CAPTURE_WINDOWS = (("1h", HOUR), ("24h", DAY), ("7d", WEEK))


def capture_probability(per_request_prob: float, requests: float) -> float:
    """P(at least one capture) = 1 - (1 - p)^n.

    ``per_request_prob`` is the probability that a single request both exhibits
    the rare event and survives sampling. ``requests`` is the number of requests
    in the window; it may be fractional, in which case this is the natural
    continuous extension (and agrees with the Poisson form 1 - e^(-λ q t) to
    within O(p) for small p).
    """
    if per_request_prob <= 0.0 or requests <= 0.0:
        return 0.0
    if per_request_prob >= 1.0:
        return 1.0
    # log1p/expm1 keep precision when p is tiny, which it always is here.
    return -math.expm1(requests * math.log1p(-per_request_prob))


def evaluate(profile: Profile, strategy: Strategy, cost: CostModel) -> dict[str, Any]:
    """Run one strategy against one profile and return a plain-dict result."""
    d: Decision = decide(profile, strategy)

    rps = profile.requests_per_sec
    spans_per_trace = profile.spans_per_trace
    span_bytes = profile.span_size_bytes
    peak_rps = profile.peak_requests_per_sec

    # -- volume ------------------------------------------------------------
    traces_total = rps
    spans_total = rps * spans_per_trace
    traces_retained = rps * d.keep_fraction
    spans_retained = traces_retained * spans_per_trace
    complete_traces_retained = traces_retained * d.complete_trace_fraction

    # -- bandwidth ---------------------------------------------------------
    # Head sampling drops the trace in the SDK, so the bytes never leave the
    # process. Tail sampling must see every span, so the app-to-collector link
    # carries the full firehose no matter how aggressive the policy is.
    raw_bytes_per_sec = spans_total * span_bytes
    if d.is_tail:
        wire_bytes_per_sec = raw_bytes_per_sec
        peak_wire_bytes_per_sec = peak_rps * spans_per_trace * span_bytes
    else:
        wire_bytes_per_sec = spans_retained * span_bytes
        peak_wire_bytes_per_sec = (
            peak_rps * d.keep_fraction_peak * spans_per_trace * span_bytes
        )
    backend_bytes_per_sec = spans_retained * span_bytes

    # -- storage -----------------------------------------------------------
    stored_bytes_per_day = backend_bytes_per_sec * SECONDS_PER_DAY / profile.compression_ratio
    stored_bytes_window = stored_bytes_per_day * profile.retention_days

    # -- tail-sampling decision buffer -------------------------------------
    # The thing that OOMs people. A tail sampler holds every span of every
    # in-flight trace until decision_wait elapses, sized for PEAK traffic.
    if d.is_tail:
        spans_buffered = peak_rps * spans_per_trace * profile.decision_wait_seconds
        buffer_bytes_total = spans_buffered * span_bytes * profile.memory_overhead_factor
        buffer_bytes_per_instance = buffer_bytes_total / profile.collector_instances
    else:
        spans_buffered = 0.0
        buffer_bytes_total = 0.0
        buffer_bytes_per_instance = 0.0

    # -- cost --------------------------------------------------------------
    billed_ingest_bytes_per_sec = (
        raw_bytes_per_sec
        if (profile.bill_ingest_pre_sampling and d.is_tail)
        else backend_bytes_per_sec
    )
    ingest_gb_per_month = (
        billed_ingest_bytes_per_sec * SECONDS_PER_DAY * DAYS_PER_MONTH / BYTES_PER_GB
    )
    stored_gb = stored_bytes_window / BYTES_PER_GB
    spans_per_month = spans_retained * SECONDS_PER_DAY * DAYS_PER_MONTH

    ingest_usd = ingest_gb_per_month * cost.per_gb_ingest
    storage_usd = stored_gb * cost.per_gb_stored_month
    span_usd = spans_per_month / 1e6 * cost.per_million_spans
    total_usd = ingest_usd + storage_usd + span_usd + cost.fixed_monthly

    # -- errors ------------------------------------------------------------
    errors_per_day = rps * SECONDS_PER_DAY * profile.error_rate
    errors_captured_per_day = errors_per_day * d.error_keep_fraction
    errors_dropped_per_day = errors_per_day - errors_captured_per_day

    # -- rare events -------------------------------------------------------
    p_event = profile.rare_event_probability
    p_capture = p_event * d.rare_keep_fraction
    occurrences_per_day = rps * SECONDS_PER_DAY * p_event
    captures_per_day = rps * SECONDS_PER_DAY * p_capture
    capture_rate_per_sec = rps * p_capture

    if capture_rate_per_sec > 0.0:
        mean_seconds_to_capture: float | None = 1.0 / capture_rate_per_sec
        median_seconds_to_capture: float | None = math.log(2.0) / capture_rate_per_sec
    else:
        mean_seconds_to_capture = None
        median_seconds_to_capture = None

    windows = {
        label: capture_probability(p_capture, rps * seconds)
        for label, seconds in CAPTURE_WINDOWS
    }

    return {
        "strategy": strategy.to_dict(),
        "sampling": d.to_dict(),
        "notes": list(d.notes),
        "volume": {
            "traces_per_sec_total": traces_total,
            "traces_per_sec_retained": traces_retained,
            "complete_traces_per_sec_retained": complete_traces_retained,
            "spans_per_sec_total": spans_total,
            "spans_per_sec_retained": spans_retained,
            "traces_per_day_retained": traces_retained * SECONDS_PER_DAY,
            "spans_per_day_retained": spans_retained * SECONDS_PER_DAY,
        },
        "bandwidth": {
            "raw_bytes_per_sec": raw_bytes_per_sec,
            "wire_bytes_per_sec": wire_bytes_per_sec,
            "wire_bytes_per_sec_compressed": wire_bytes_per_sec / profile.compression_ratio,
            "peak_wire_bytes_per_sec": peak_wire_bytes_per_sec,
            "peak_wire_bytes_per_sec_compressed": peak_wire_bytes_per_sec
            / profile.compression_ratio,
            "backend_bytes_per_sec": backend_bytes_per_sec,
            "reduction_factor": (
                raw_bytes_per_sec / wire_bytes_per_sec if wire_bytes_per_sec > 0 else None
            ),
        },
        "storage": {
            "bytes_per_day_uncompressed": backend_bytes_per_sec * SECONDS_PER_DAY,
            "bytes_per_day": stored_bytes_per_day,
            "bytes_window": stored_bytes_window,
            "gb_window": stored_gb,
        },
        "collector": {
            "applies": d.is_tail,
            "spans_buffered": spans_buffered,
            "buffer_bytes_total": buffer_bytes_total,
            "buffer_bytes_per_instance": buffer_bytes_per_instance,
            "buffer_gb_per_instance": buffer_bytes_per_instance / BYTES_PER_GB,
        },
        "cost": {
            "preset": cost.name,
            "ingest_gb_per_month": ingest_gb_per_month,
            "stored_gb": stored_gb,
            "spans_per_month": spans_per_month,
            "ingest_usd": ingest_usd,
            "storage_usd": storage_usd,
            "span_usd": span_usd,
            "fixed_usd": cost.fixed_monthly,
            "total_usd_per_month": total_usd,
        },
        "errors": {
            "errors_per_day": errors_per_day,
            "errors_captured_per_day": errors_captured_per_day,
            "errors_dropped_per_day": errors_dropped_per_day,
        },
        "rare_event": {
            "one_in": profile.rare_event_one_in,
            "event_probability": p_event,
            "per_request_capture_probability": p_capture,
            "occurrences_per_day": occurrences_per_day,
            "captures_per_day": captures_per_day,
            "mean_seconds_to_first_capture": mean_seconds_to_capture,
            "median_seconds_to_first_capture": median_seconds_to_capture,
            "p_capture_1h": windows["1h"],
            "p_capture_24h": windows["24h"],
            "p_capture_7d": windows["7d"],
        },
    }


def compare(
    profile: Profile,
    strategies: list[Strategy],
    cost: CostModel,
    sort_by: str = "cost",
) -> list[dict[str, Any]]:
    results = [evaluate(profile, s, cost) for s in strategies]
    return sort_results(results, sort_by)


SORT_KEYS = ("cost", "traces", "spans", "storage", "rare-24h", "errors-dropped", "none")


def sort_results(results: list[dict[str, Any]], sort_by: str) -> list[dict[str, Any]]:
    if sort_by == "none":
        return list(results)
    keyfuncs = {
        "cost": lambda r: r["cost"]["total_usd_per_month"],
        "traces": lambda r: r["volume"]["traces_per_sec_retained"],
        "spans": lambda r: r["volume"]["spans_per_sec_retained"],
        "storage": lambda r: r["storage"]["gb_window"],
        "errors-dropped": lambda r: r["errors"]["errors_dropped_per_day"],
        "rare-24h": lambda r: -r["rare_event"]["p_capture_24h"],
    }
    try:
        keyfunc = keyfuncs[sort_by]
    except KeyError:
        raise ValueError(
            f"unknown sort key {sort_by!r}; expected one of " + ", ".join(SORT_KEYS)
        ) from None
    return sorted(results, key=keyfunc)
