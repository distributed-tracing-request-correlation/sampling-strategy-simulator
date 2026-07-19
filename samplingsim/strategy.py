"""Sampling strategies and the decision maths that distinguishes them.

A strategy answers four questions about a traffic profile:

  * what fraction of traces survive on average          -> keep_fraction
  * what fraction survive at peak load                  -> keep_fraction_peak
  * what fraction of *error* traces survive             -> error_keep_fraction
  * what fraction of *rare event* traces survive        -> rare_keep_fraction

plus two structural facts:

  * is_tail      -- whether every span must reach the collector before the
                    decision is made (this drives ingest bandwidth and the
                    decision-wait buffer)
  * complete_trace_fraction -- of the traces we keep, what fraction are whole.
                    Only inconsistent head sampling produces fragments.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from .profile import Profile

KINDS = (
    "none",
    "head_probabilistic",
    "head_rate_limit",
    "tail_errors",
    "tail_latency",
    "tail_composite",
    "adaptive",
)


@dataclass(frozen=True)
class Strategy:
    kind: str
    name: str = ""
    params: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(
                f"unknown strategy kind {self.kind!r}; expected one of "
                + ", ".join(KINDS)
            )
        if not self.name:
            object.__setattr__(self, "name", default_name(self.kind, self.params))

    def param(self, key: str, default: Any) -> Any:
        return self.params.get(key, default)

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "name": self.name, "params": dict(self.params)}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Strategy":
        return cls(
            kind=data["kind"],
            name=data.get("name", ""),
            params=dict(data.get("params", {})),
        )


def _pct(value: float) -> str:
    text = f"{value * 100:.6f}".rstrip("0").rstrip(".")
    return f"{text}%"


def default_name(kind: str, params: Mapping[str, Any]) -> str:
    if kind == "none":
        return "No sampling"
    if kind == "head_probabilistic":
        rate = float(params.get("rate", 0.1))
        suffix = "" if params.get("consistent", True) else ", inconsistent"
        return f"Head probabilistic {_pct(rate)}{suffix}"
    if kind == "head_rate_limit":
        limit = float(params.get("limit_per_service_per_sec", 5.0))
        return f"Head rate limit {limit:g}/s/service"
    if kind == "tail_errors":
        base = float(params.get("baseline_rate", 0.01))
        return f"Tail: all errors + {_pct(base)} baseline"
    if kind == "tail_latency":
        base = float(params.get("baseline_rate", 0.01))
        return f"Tail: slow traces + {_pct(base)} baseline"
    if kind == "tail_composite":
        base = float(params.get("baseline_rate", 0.01))
        return f"Tail: errors OR slow + {_pct(base)} baseline"
    if kind == "adaptive":
        target = float(params.get("target_traces_per_sec", 50.0))
        return f"Adaptive budget {target:g} traces/s"
    return kind


@dataclass(frozen=True)
class Decision:
    keep_fraction: float
    keep_fraction_peak: float
    error_keep_fraction: float
    rare_keep_fraction: float
    is_tail: bool
    complete_trace_fraction: float
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "keep_fraction": self.keep_fraction,
            "keep_fraction_peak": self.keep_fraction_peak,
            "error_keep_fraction": self.error_keep_fraction,
            "rare_keep_fraction": self.rare_keep_fraction,
            "is_tail": self.is_tail,
            "complete_trace_fraction": self.complete_trace_fraction,
        }


def _union(a: float, b: float) -> float:
    """P(A or B) for independent A and B."""
    return a + b - a * b


def decide(profile: Profile, strategy: Strategy) -> Decision:
    kind = strategy.kind
    rps = profile.requests_per_sec
    peak_rps = profile.peak_requests_per_sec

    if kind == "none":
        return Decision(1.0, 1.0, 1.0, 1.0, False, 1.0)

    if kind == "head_probabilistic":
        rate = _clamp01(float(strategy.param("rate", 0.1)))
        consistent = bool(strategy.param("consistent", True))
        complete = 1.0 if consistent else rate ** (profile.num_services - 1.0)
        notes = ()
        if not consistent:
            notes = (
                "Each service samples independently, so only "
                f"{complete * 100:.2f}% of the traces you keep are complete.",
            )
        return Decision(rate, rate, rate, rate, False, complete, notes)

    if kind == "head_rate_limit":
        limit = float(strategy.param("limit_per_service_per_sec", 5.0))
        budget = limit * profile.num_services
        keep = 1.0 if rps <= 0.0 else min(1.0, budget / rps)
        keep_peak = 1.0 if peak_rps <= 0.0 else min(1.0, budget / peak_rps)
        return Decision(
            keep,
            keep_peak,
            keep,
            keep,
            False,
            1.0,
            (
                "A rate limiter is blind to content: at peak it drops the same "
                "share of errors as of successes.",
            ),
        )

    if kind == "adaptive":
        target = float(strategy.param("target_traces_per_sec", 50.0))
        keep = 1.0 if rps <= 0.0 else min(1.0, target / rps)
        keep_peak = 1.0 if peak_rps <= 0.0 else min(1.0, target / peak_rps)
        return Decision(
            keep,
            keep_peak,
            keep,
            keep,
            False,
            1.0,
            (
                "Holding a fixed trace budget means the sampling rate falls "
                "exactly when traffic — and usually incident volume — rises.",
            ),
        )

    baseline = _clamp01(float(strategy.param("baseline_rate", 0.01)))

    if kind == "tail_errors":
        keep = _union(profile.error_rate, baseline)
        rare = 1.0 if profile.rare_event_is_error else baseline
        return Decision(keep, keep, 1.0, rare, True, 1.0)

    if kind == "tail_latency":
        keep = _union(profile.slow_trace_rate, baseline)
        # Under the independence assumption an error trace is slow with
        # probability slow_trace_rate, so errors are kept at the base rate.
        return Decision(keep, keep, keep, keep, True, 1.0)

    if kind == "tail_composite":
        interesting = _union(profile.error_rate, profile.slow_trace_rate)
        keep = _union(interesting, baseline)
        rare = (
            1.0
            if profile.rare_event_is_error
            else _union(profile.slow_trace_rate, baseline)
        )
        return Decision(
            keep,
            keep,
            1.0,
            rare,
            True,
            1.0,
            (
                "Error and latency policies are OR-ed and assumed independent; "
                "in practice errors correlate with latency, so the real union "
                "is a little smaller than modelled.",
            ),
        )

    raise AssertionError(f"unhandled kind {kind}")


def _clamp01(value: float) -> float:
    return 0.0 if value < 0.0 else (1.0 if value > 1.0 else value)


def default_strategies() -> list[Strategy]:
    """The comparison set used by ``--compare`` and by the web app."""
    return [
        Strategy("none"),
        Strategy("head_probabilistic", params={"rate": 0.1}),
        Strategy("head_probabilistic", params={"rate": 0.01}),
        Strategy(
            "head_probabilistic",
            params={"rate": 0.1, "consistent": False},
        ),
        Strategy("head_rate_limit", params={"limit_per_service_per_sec": 5.0}),
        Strategy("adaptive", params={"target_traces_per_sec": 50.0}),
        Strategy("tail_errors", params={"baseline_rate": 0.01}),
        Strategy("tail_latency", params={"baseline_rate": 0.01}),
        Strategy("tail_composite", params={"baseline_rate": 0.01}),
    ]
