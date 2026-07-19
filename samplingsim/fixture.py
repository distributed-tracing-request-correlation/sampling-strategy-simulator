"""Generate ``shared/fixtures.json``, the contract between the two engines.

The Python engine is the source of truth. This module renders a set of
(profile, cost model, strategy) cases together with the full result each one
produces. ``tests/test_fixture.py`` asserts Python still reproduces the file,
and ``tests/js/engine.test.mjs`` asserts the JavaScript engine reproduces it
too. If either implementation is edited without the other, one of those two
suites fails.

Regenerate deliberately:

    python -m samplingsim.fixture

and re-run both test suites afterwards.
"""

from __future__ import annotations

import json
import os
from typing import Any

from .cost import PRESETS, CostModel
from .engine import evaluate
from .profile import Profile
from .strategy import Strategy, default_strategies

FIXTURE_VERSION = 1

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURE_PATH = os.path.join(ROOT, "shared", "fixtures.json")


def _profiles() -> dict[str, Profile]:
    return {
        # The documented worked example in the README.
        "baseline": Profile(),
        "high-volume": Profile(
            requests_per_sec=25000.0,
            spans_per_trace=45.0,
            span_size_bytes=620.0,
            error_rate=0.005,
            slow_trace_rate=0.02,
            rare_event_one_in=2_000_000.0,
            retention_days=30.0,
            num_services=60.0,
            peak_to_avg_ratio=4.5,
            compression_ratio=10.0,
            decision_wait_seconds=15.0,
            memory_overhead_factor=2.5,
            collector_instances=9.0,
            bill_ingest_pre_sampling=True,
        ),
        "small-shop": Profile(
            requests_per_sec=35.0,
            spans_per_trace=8.0,
            span_size_bytes=380.0,
            error_rate=0.08,
            slow_trace_rate=0.05,
            rare_event_one_in=5000.0,
            rare_event_is_error=False,
            retention_days=7.0,
            num_services=3.0,
            peak_to_avg_ratio=2.0,
            compression_ratio=6.0,
            decision_wait_seconds=5.0,
            memory_overhead_factor=2.0,
            collector_instances=1.0,
        ),
        # Degenerate inputs, to pin the edge-case behaviour in both engines.
        "zero-traffic": Profile(requests_per_sec=0.0, error_rate=0.0, slow_trace_rate=0.0),
        "no-errors": Profile(error_rate=0.0, slow_trace_rate=0.0, rare_event_one_in=10.0),
    }


def _extra_strategies() -> list[Strategy]:
    return [
        Strategy("head_probabilistic", params={"rate": 1.0}),
        Strategy("head_probabilistic", params={"rate": 0.0}),
        Strategy("head_probabilistic", params={"rate": 0.001, "consistent": False}),
        # A limit far above the offered load, to pin the min(1, ...) clamp.
        Strategy("head_rate_limit", params={"limit_per_service_per_sec": 100000.0}),
        Strategy("adaptive", params={"target_traces_per_sec": 0.0}),
        Strategy("tail_errors", params={"baseline_rate": 0.0}),
        Strategy("tail_composite", params={"baseline_rate": 1.0}),
    ]


def build() -> dict[str, Any]:
    profiles = _profiles()
    strategies = default_strategies() + _extra_strategies()
    cost_names = ["self-hosted-tempo-s3", "jaeger-elasticsearch", "vendor-per-span", "free"]

    cases: list[dict[str, Any]] = []
    for pname, profile in profiles.items():
        for cname in cost_names:
            cost: CostModel = PRESETS[cname]
            for strategy in strategies:
                cases.append(
                    {
                        "id": f"{pname}|{cname}|{strategy.name}",
                        "profile": pname,
                        "cost": cname,
                        "strategy": strategy.to_dict(),
                        "expected": evaluate(profile, strategy, cost),
                    }
                )

    return {
        "version": FIXTURE_VERSION,
        "generated_by": "python -m samplingsim.fixture",
        "note": (
            "Source of truth: samplingsim/engine.py. Both test suites assert "
            "against this file so the Python and JavaScript engines cannot drift."
        ),
        "profiles": {k: v.to_dict() for k, v in profiles.items()},
        "costs": {k: PRESETS[k].to_dict() for k in cost_names},
        "cases": cases,
    }


def dump() -> str:
    return json.dumps(build(), indent=2, allow_nan=False, sort_keys=True) + "\n"


def write(path: str = FIXTURE_PATH) -> str:
    text = dump()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


if __name__ == "__main__":
    print(f"wrote {write()}")
