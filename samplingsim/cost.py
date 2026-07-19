"""Cost model.

These are *configurable estimates*, not vendor quotes. List prices change, every
contract is negotiated, and self-hosted numbers depend entirely on your cluster.
Treat the presets as a starting point and edit them.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from typing import Any, Mapping


@dataclass(frozen=True)
class CostModel:
    """Unit prices in USD.

    per_gb_ingest:
        Charged once per GB accepted by the backend (uncompressed span bytes).
    per_gb_stored_month:
        Charged per GB held for a month, applied to the steady-state volume
        implied by the retention window.
    per_million_spans:
        Charged per million retained spans. This is how most per-span vendor
        pricing is quoted.
    fixed_monthly:
        Everything the per-unit prices do not cover: collector and backend
        compute, load balancers, an on-call engineer's least favourite Helm
        chart. Self-hosted stacks are dominated by this term.
    """

    name: str = "custom"
    per_gb_ingest: float = 0.0
    per_gb_stored_month: float = 0.0
    per_million_spans: float = 0.0
    fixed_monthly: float = 0.0
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "CostModel":
        known = {f.name for f in fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise ValueError("unknown cost field(s): " + ", ".join(sorted(unknown)))
        kwargs: dict[str, Any] = {}
        for f in fields(cls):
            if f.name not in data:
                continue
            kwargs[f.name] = (
                str(data[f.name]) if f.type == "str" else float(data[f.name])
            )
        return cls(**kwargs)


PRESETS: dict[str, CostModel] = {
    "self-hosted-tempo-s3": CostModel(
        name="self-hosted-tempo-s3",
        per_gb_ingest=0.0,
        per_gb_stored_month=0.023,
        per_million_spans=0.0,
        fixed_monthly=250.0,
        note=(
            "Grafana Tempo writing blocks to S3 Standard at $0.023/GB-month. "
            "Ingest is free because you run the collectors; the fixed term is "
            "an estimate of distributor/ingester/querier compute."
        ),
    ),
    "jaeger-elasticsearch": CostModel(
        name="jaeger-elasticsearch",
        per_gb_ingest=0.0,
        per_gb_stored_month=0.10,
        per_million_spans=0.0,
        fixed_monthly=600.0,
        note=(
            "Jaeger with an Elasticsearch backend. Storage is priced as "
            "attached block storage rather than object storage, and the index "
            "roughly doubles the on-disk footprint versus raw spans, which is "
            "why the per-GB figure is four times the S3 one."
        ),
    ),
    "vendor-per-span": CostModel(
        name="vendor-per-span",
        per_gb_ingest=0.0,
        per_gb_stored_month=0.0,
        per_million_spans=0.50,
        fixed_monthly=0.0,
        note=(
            "A generic per-span SaaS price of $0.50 per million retained spans, "
            "retention included. Real quotes range from roughly $0.10 to $2.00 "
            "per million depending on volume and retention tier."
        ),
    ),
    "vendor-per-gb": CostModel(
        name="vendor-per-gb",
        per_gb_ingest=0.30,
        per_gb_stored_month=0.05,
        per_million_spans=0.0,
        fixed_monthly=0.0,
        note=(
            "A generic per-GB SaaS price: $0.30 per ingested GB plus "
            "$0.05 per GB-month retained."
        ),
    ),
    "free": CostModel(
        name="free",
        note="All unit prices zero. Useful when you only care about volumes.",
    ),
}

DEFAULT_PRESET = "self-hosted-tempo-s3"


def get_preset(name: str) -> CostModel:
    try:
        return PRESETS[name]
    except KeyError:
        raise ValueError(
            f"unknown cost preset {name!r}; expected one of "
            + ", ".join(sorted(PRESETS))
        ) from None
