"""Traffic profile: the description of the system whose tracing you are sizing.

Every field is a plain number or bool so that the profile round-trips through
JSON unchanged and can be shared byte-for-byte with the JavaScript engine.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from typing import Any, Mapping

SECONDS_PER_DAY = 86400.0
# Billing months. Cloud providers bill per hour, so a "month" is the mean
# Gregorian month: 365.25 / 12 = 30.4375 days.
DAYS_PER_MONTH = 30.4375
# Decimal GB (10^9 bytes), which is what storage vendors bill in.
BYTES_PER_GB = 1e9


@dataclass(frozen=True)
class Profile:
    """A traffic profile.

    Attributes
    ----------
    requests_per_sec:
        Root requests entering the system per second. One root request == one trace.
    spans_per_trace:
        Mean number of spans in a complete trace, across all services.
    span_size_bytes:
        Mean serialised size of one span, uncompressed OTLP protobuf on the wire.
        500 B is a reasonable default for a span with a handful of attributes.
    error_rate:
        Fraction of traces that contain at least one error span. 0.0 - 1.0.
    slow_trace_rate:
        Fraction of traces that exceed the latency threshold used by a
        latency-based tail policy. If the threshold is "p99", this is 0.01.
    rare_event_one_in:
        The rare event you actually care about occurs once in this many requests.
    rare_event_is_error:
        Whether the rare event surfaces as an error span. If true, error-based
        tail policies capture it with certainty; if false they do not.
    retention_days:
        How long retained trace data is kept.
    num_services:
        Number of services participating in a trace. Used for per-service rate
        limits and for the consistency analysis of head sampling.
    peak_to_avg_ratio:
        Peak requests/sec divided by average requests/sec. Sizing buffers and
        rate limiters on the average is the classic way to get paged.
    compression_ratio:
        Ratio of uncompressed to compressed bytes. 8:1 is typical for
        zstd-compressed span batches with repetitive attribute keys.
    decision_wait_seconds:
        How long a tail sampler holds a trace in memory waiting for stragglers
        before deciding. The OpenTelemetry Collector's
        ``tail_sampling`` processor calls this ``decision_wait``.
    memory_overhead_factor:
        In-process memory per buffered span divided by its wire size. Decoded
        span objects, maps and pointers cost meaningfully more than the
        serialised bytes; 2.0 is a conservative-but-not-paranoid default.
    collector_instances:
        Number of tail-sampling collector instances the trace-aware load
        balancer spreads traffic over.
    bill_ingest_pre_sampling:
        True if your backend charges for bytes it receives *before* it applies
        tail sampling. Vendor-side tail sampling usually works this way.
    """

    requests_per_sec: float = 1000.0
    spans_per_trace: float = 20.0
    span_size_bytes: float = 500.0
    error_rate: float = 0.02
    slow_trace_rate: float = 0.01
    rare_event_one_in: float = 5000000.0
    rare_event_is_error: bool = True
    retention_days: float = 14.0
    num_services: float = 12.0
    peak_to_avg_ratio: float = 3.0
    compression_ratio: float = 8.0
    decision_wait_seconds: float = 10.0
    memory_overhead_factor: float = 2.0
    collector_instances: float = 3.0
    bill_ingest_pre_sampling: bool = False

    def __post_init__(self) -> None:
        nonneg = (
            "requests_per_sec",
            "spans_per_trace",
            "span_size_bytes",
            "retention_days",
            "decision_wait_seconds",
        )
        for name in nonneg:
            if getattr(self, name) < 0:
                raise ValueError(f"{name} must be >= 0")
        for name in ("error_rate", "slow_trace_rate"):
            value = getattr(self, name)
            if not 0.0 <= value <= 1.0:
                raise ValueError(f"{name} must be between 0 and 1")
        if self.rare_event_one_in <= 0:
            raise ValueError("rare_event_one_in must be > 0")
        for name in (
            "num_services",
            "peak_to_avg_ratio",
            "compression_ratio",
            "collector_instances",
            "memory_overhead_factor",
        ):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be > 0")

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Profile":
        known = {f.name for f in fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise ValueError(
                "unknown profile field(s): " + ", ".join(sorted(unknown))
            )
        kwargs: dict[str, Any] = {}
        for f in fields(cls):
            if f.name not in data:
                continue
            value = data[f.name]
            kwargs[f.name] = bool(value) if f.type == "bool" else float(value)
        return cls(**kwargs)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    # -- derived quantities -------------------------------------------------

    @property
    def rare_event_probability(self) -> float:
        """Probability that any single request exhibits the rare event."""
        return 1.0 / self.rare_event_one_in

    @property
    def peak_requests_per_sec(self) -> float:
        return self.requests_per_sec * self.peak_to_avg_ratio
