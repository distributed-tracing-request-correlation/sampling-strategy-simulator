"""Closed-form checks of the engine against answers worked out by hand."""

from __future__ import annotations

import math

import pytest

from samplingsim.cost import CostModel, get_preset
from samplingsim.engine import DAYS_PER_MONTH, SECONDS_PER_DAY, capture_probability, evaluate
from samplingsim.profile import Profile
from samplingsim.strategy import Strategy, decide

FREE = get_preset("free")

# A profile with round numbers so every expected value below can be checked
# with mental arithmetic.
ROUND = Profile(
    requests_per_sec=1000.0,
    spans_per_trace=10.0,
    span_size_bytes=1000.0,  # 1 kB per span
    error_rate=0.02,
    slow_trace_rate=0.01,
    rare_event_one_in=1_000_000.0,
    retention_days=10.0,
    num_services=5.0,
    peak_to_avg_ratio=2.0,
    compression_ratio=10.0,
    decision_wait_seconds=10.0,
    memory_overhead_factor=2.0,
    collector_instances=2.0,
)


def test_no_sampling_volumes():
    r = evaluate(ROUND, Strategy("none"), FREE)
    assert r["volume"]["traces_per_sec_retained"] == 1000.0
    assert r["volume"]["spans_per_sec_retained"] == 10_000.0
    # 10,000 spans/s x 1 kB = 10 MB/s
    assert r["bandwidth"]["wire_bytes_per_sec"] == 10_000_000.0
    # 10 MB/s x 86400 s / 10:1 = 86.4 GB/day
    assert r["storage"]["bytes_per_day"] == pytest.approx(86.4e9)
    assert r["storage"]["bytes_window"] == pytest.approx(864e9)
    assert r["storage"]["gb_window"] == pytest.approx(864.0)


def test_head_probabilistic_scales_linearly():
    full = evaluate(ROUND, Strategy("none"), FREE)
    tenth = evaluate(ROUND, Strategy("head_probabilistic", params={"rate": 0.1}), FREE)
    for section, key in (
        ("volume", "traces_per_sec_retained"),
        ("volume", "spans_per_sec_retained"),
        ("bandwidth", "wire_bytes_per_sec"),
        ("storage", "bytes_window"),
    ):
        assert tenth[section][key] == pytest.approx(full[section][key] * 0.1)


def test_head_sampling_reduces_wire_bandwidth_but_tail_does_not():
    head = evaluate(ROUND, Strategy("head_probabilistic", params={"rate": 0.01}), FREE)
    tail = evaluate(ROUND, Strategy("tail_errors", params={"baseline_rate": 0.01}), FREE)
    assert head["bandwidth"]["wire_bytes_per_sec"] == pytest.approx(100_000.0)
    # Tail sampling must see every span, so the app->collector link is unchanged.
    assert tail["bandwidth"]["wire_bytes_per_sec"] == pytest.approx(10_000_000.0)
    assert tail["bandwidth"]["backend_bytes_per_sec"] < tail["bandwidth"]["wire_bytes_per_sec"]


def test_tail_errors_keep_fraction_is_the_union():
    r = evaluate(ROUND, Strategy("tail_errors", params={"baseline_rate": 0.01}), FREE)
    # 0.02 + 0.98 x 0.01 = 0.0298
    assert r["sampling"]["keep_fraction"] == pytest.approx(0.0298)
    assert r["sampling"]["error_keep_fraction"] == 1.0
    assert r["errors"]["errors_dropped_per_day"] == 0.0


def test_tail_composite_union_of_three_policies():
    r = evaluate(ROUND, Strategy("tail_composite", params={"baseline_rate": 0.01}), FREE)
    interesting = 0.02 + 0.01 - 0.02 * 0.01  # 0.0298
    expected = interesting + (1 - interesting) * 0.01
    assert r["sampling"]["keep_fraction"] == pytest.approx(expected)
    assert r["sampling"]["keep_fraction"] >= 0.0298  # never worse than errors alone


def test_tail_latency_drops_fast_failures():
    r = evaluate(ROUND, Strategy("tail_latency", params={"baseline_rate": 0.01}), FREE)
    assert r["sampling"]["error_keep_fraction"] == pytest.approx(0.0199)
    assert r["errors"]["errors_dropped_per_day"] > 0


def test_rate_limit_clamps_and_degrades_at_peak():
    # 5/s/service x 5 services = 25 traces/s out of 1000 -> 2.5%
    r = evaluate(ROUND, Strategy("head_rate_limit", params={"limit_per_service_per_sec": 5.0}), FREE)
    assert r["sampling"]["keep_fraction"] == pytest.approx(0.025)
    # At peak the offered load doubles, so the same budget is half the share.
    assert r["sampling"]["keep_fraction_peak"] == pytest.approx(0.0125)
    assert r["volume"]["traces_per_sec_retained"] == pytest.approx(25.0)


def test_rate_limit_above_offered_load_keeps_everything():
    r = evaluate(
        ROUND, Strategy("head_rate_limit", params={"limit_per_service_per_sec": 1e6}), FREE
    )
    assert r["sampling"]["keep_fraction"] == 1.0
    assert r["sampling"]["keep_fraction_peak"] == 1.0


def test_adaptive_holds_the_budget():
    r = evaluate(ROUND, Strategy("adaptive", params={"target_traces_per_sec": 50.0}), FREE)
    assert r["volume"]["traces_per_sec_retained"] == pytest.approx(50.0)
    assert r["sampling"]["keep_fraction_peak"] == pytest.approx(0.025)


def test_inconsistent_head_sampling_fragments_traces():
    rate = 0.1
    r = evaluate(
        ROUND,
        Strategy("head_probabilistic", params={"rate": rate, "consistent": False}),
        FREE,
    )
    # 5 services, root already sampled -> 4 further independent decisions.
    assert r["sampling"]["complete_trace_fraction"] == pytest.approx(rate**4)
    assert r["volume"]["complete_traces_per_sec_retained"] == pytest.approx(100 * rate**4)
    # Span volume is unaffected; only trace completeness suffers.
    consistent = evaluate(ROUND, Strategy("head_probabilistic", params={"rate": rate}), FREE)
    assert r["volume"]["spans_per_sec_retained"] == pytest.approx(
        consistent["volume"]["spans_per_sec_retained"]
    )


def test_decision_buffer_is_sized_at_peak():
    r = evaluate(ROUND, Strategy("tail_composite", params={"baseline_rate": 0.01}), FREE)
    # peak 2000 rps x 10 spans x 10 s = 200,000 spans in flight
    assert r["collector"]["spans_buffered"] == pytest.approx(200_000.0)
    # x 1 kB x 2.0 overhead = 400 MB, over 2 instances = 200 MB each
    assert r["collector"]["buffer_bytes_total"] == pytest.approx(400e6)
    assert r["collector"]["buffer_bytes_per_instance"] == pytest.approx(200e6)


def test_head_sampling_needs_no_decision_buffer():
    r = evaluate(ROUND, Strategy("head_probabilistic", params={"rate": 0.1}), FREE)
    assert r["collector"]["applies"] is False
    assert r["collector"]["buffer_bytes_total"] == 0.0


def test_cost_terms_add_up():
    cost = CostModel(
        name="t",
        per_gb_ingest=0.5,
        per_gb_stored_month=2.0,
        per_million_spans=1.0,
        fixed_monthly=100.0,
    )
    r = evaluate(ROUND, Strategy("head_probabilistic", params={"rate": 0.1}), cost)
    c = r["cost"]
    # 1000 spans/s retained x 1 kB = 1 MB/s ingest
    assert c["ingest_gb_per_month"] == pytest.approx(1e6 * SECONDS_PER_DAY * DAYS_PER_MONTH / 1e9)
    assert c["spans_per_month"] == pytest.approx(1000.0 * SECONDS_PER_DAY * DAYS_PER_MONTH)
    assert c["total_usd_per_month"] == pytest.approx(
        c["ingest_usd"] + c["storage_usd"] + c["span_usd"] + 100.0
    )


def test_pre_sampling_ingest_billing_only_affects_tail():
    cost = CostModel(name="t", per_gb_ingest=1.0)
    profile = Profile(**{**ROUND.to_dict(), "bill_ingest_pre_sampling": True})
    tail = evaluate(profile, Strategy("tail_errors", params={"baseline_rate": 0.01}), cost)
    head = evaluate(profile, Strategy("head_probabilistic", params={"rate": 0.0298}), cost)
    # Same retained volume, but the tail sampler is billed on the full firehose.
    assert tail["volume"]["spans_per_sec_retained"] == pytest.approx(
        head["volume"]["spans_per_sec_retained"]
    )
    assert tail["cost"]["ingest_usd"] > head["cost"]["ingest_usd"] * 30


def test_preset_lookup_rejects_unknown_names():
    with pytest.raises(ValueError, match="unknown cost preset"):
        get_preset("definitely-not-a-preset")


def test_profile_validation():
    with pytest.raises(ValueError):
        Profile(error_rate=1.5)
    with pytest.raises(ValueError):
        Profile(requests_per_sec=-1)
    with pytest.raises(ValueError):
        Profile(compression_ratio=0)
    with pytest.raises(ValueError):
        Profile(rare_event_one_in=0)


def test_unknown_strategy_kind():
    with pytest.raises(ValueError, match="unknown strategy kind"):
        Strategy("magic")


# -- edge cases ------------------------------------------------------------


def test_zero_percent_sampling():
    r = evaluate(ROUND, Strategy("head_probabilistic", params={"rate": 0.0}), FREE)
    assert r["volume"]["traces_per_sec_retained"] == 0.0
    assert r["storage"]["bytes_window"] == 0.0
    assert r["bandwidth"]["reduction_factor"] is None
    assert r["errors"]["errors_dropped_per_day"] == pytest.approx(r["errors"]["errors_per_day"])
    assert r["rare_event"]["p_capture_7d"] == 0.0
    assert r["rare_event"]["mean_seconds_to_first_capture"] is None


def test_hundred_percent_sampling_equals_no_sampling():
    a = evaluate(ROUND, Strategy("head_probabilistic", params={"rate": 1.0}), FREE)
    b = evaluate(ROUND, Strategy("none"), FREE)
    for section in ("volume", "bandwidth", "storage", "errors", "rare_event"):
        assert a[section] == b[section]


def test_zero_traffic():
    profile = Profile(requests_per_sec=0.0)
    for strategy in (
        Strategy("none"),
        Strategy("head_probabilistic", params={"rate": 0.5}),
        Strategy("head_rate_limit", params={"limit_per_service_per_sec": 5.0}),
        Strategy("adaptive", params={"target_traces_per_sec": 50.0}),
        Strategy("tail_composite", params={"baseline_rate": 0.01}),
    ):
        r = evaluate(profile, strategy, FREE)
        assert r["volume"]["spans_per_sec_retained"] == 0.0
        assert r["storage"]["gb_window"] == 0.0
        assert r["collector"]["buffer_bytes_total"] == 0.0
        assert r["rare_event"]["p_capture_24h"] == 0.0
        assert r["rare_event"]["mean_seconds_to_first_capture"] is None
        assert r["errors"]["errors_dropped_per_day"] == 0.0


def test_rates_are_clamped_into_range():
    high = decide(ROUND, Strategy("head_probabilistic", params={"rate": 5.0}))
    low = decide(ROUND, Strategy("head_probabilistic", params={"rate": -1.0}))
    assert high.keep_fraction == 1.0
    assert low.keep_fraction == 0.0


# -- rare-event probability ------------------------------------------------


def test_capture_probability_closed_form():
    # A fair coin flipped 3 times: P(at least one head) = 7/8.
    assert capture_probability(0.5, 3) == pytest.approx(0.875)
    assert capture_probability(0.0, 1e9) == 0.0
    assert capture_probability(1.0, 1.0) == 1.0
    assert capture_probability(0.1, 0.0) == 0.0


def test_capture_probability_matches_poisson_limit():
    # For small p, 1 - (1-p)^n -> 1 - e^(-np).
    p, n = 1e-7, 5e6
    assert capture_probability(p, n) == pytest.approx(1 - math.exp(-p * n), rel=1e-6)


def test_capture_probability_is_monotonic():
    values = [capture_probability(1e-6, n) for n in (1e3, 1e4, 1e5, 1e6, 1e7)]
    assert values == sorted(values)
    assert values[-1] < 1.0


def test_rare_event_capture_worked_example():
    # 1000 rps, 1-in-1,000,000 event, 10% head sampling.
    # per-request capture probability = 1e-6 x 0.1 = 1e-7
    # requests in 24 h = 86,400,000 -> expected captures = 8.64
    r = evaluate(ROUND, Strategy("head_probabilistic", params={"rate": 0.1}), FREE)
    rare = r["rare_event"]
    assert rare["per_request_capture_probability"] == pytest.approx(1e-7)
    assert rare["occurrences_per_day"] == pytest.approx(86.4)
    assert rare["captures_per_day"] == pytest.approx(8.64)
    assert rare["p_capture_24h"] == pytest.approx(1 - math.exp(-8.64), rel=1e-5)
    # Mean time to first capture = 1 / (1000 x 1e-7) = 10,000 s
    assert rare["mean_seconds_to_first_capture"] == pytest.approx(10_000.0)
    assert rare["median_seconds_to_first_capture"] == pytest.approx(10_000.0 * math.log(2))


def test_tail_error_policy_captures_rare_errors_with_certainty():
    r = evaluate(ROUND, Strategy("tail_errors", params={"baseline_rate": 0.0}), FREE)
    assert r["sampling"]["rare_keep_fraction"] == 1.0
    assert r["rare_event"]["captures_per_day"] == pytest.approx(
        r["rare_event"]["occurrences_per_day"]
    )


def test_tail_error_policy_misses_a_non_error_rare_event():
    profile = Profile(**{**ROUND.to_dict(), "rare_event_is_error": False})
    r = evaluate(profile, Strategy("tail_errors", params={"baseline_rate": 0.001}), FREE)
    assert r["sampling"]["rare_keep_fraction"] == pytest.approx(0.001)
