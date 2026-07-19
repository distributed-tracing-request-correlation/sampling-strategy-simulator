"""Command line interface: ``python -m samplingsim``."""

from __future__ import annotations

import argparse
import sys
import tomllib
from dataclasses import replace
from typing import Any, Sequence

from . import format as fmt
from .cost import DEFAULT_PRESET, PRESETS, CostModel, get_preset
from .engine import SORT_KEYS, evaluate, sort_results
from .profile import Profile
from .strategy import Strategy, default_strategies

PROFILE_FLAGS: list[tuple[str, str, str]] = [
    ("--rps", "requests_per_sec", "root requests per second (one trace each)"),
    ("--spans-per-trace", "spans_per_trace", "mean spans in a complete trace"),
    ("--span-size", "span_size_bytes", "mean uncompressed span size in bytes"),
    ("--error-rate", "error_rate", "fraction of traces containing an error (0-1)"),
    (
        "--slow-rate",
        "slow_trace_rate",
        "fraction of traces over the latency threshold (0.01 for a p99 threshold)",
    ),
    ("--rare-one-in", "rare_event_one_in", "the rare event occurs once in this many requests"),
    ("--retention-days", "retention_days", "days retained data is kept"),
    ("--services", "num_services", "services participating in a trace"),
    ("--peak-ratio", "peak_to_avg_ratio", "peak rps divided by average rps"),
    ("--compression", "compression_ratio", "uncompressed:compressed byte ratio"),
    ("--decision-wait", "decision_wait_seconds", "tail sampler decision_wait in seconds"),
    (
        "--memory-overhead",
        "memory_overhead_factor",
        "in-memory bytes per buffered span divided by wire bytes",
    ),
    ("--collectors", "collector_instances", "tail-sampling collector instances"),
]

STRATEGY_CHOICES = [
    "none",
    "head",
    "head-inconsistent",
    "rate-limit",
    "adaptive",
    "tail-errors",
    "tail-latency",
    "tail-composite",
]


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m samplingsim",
        description=(
            "Model distributed-tracing sampling strategies against a traffic "
            "profile: trace volume, storage, cost, collector memory, and the "
            "probability of catching a rare event."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Cost presets are configurable estimates, not vendor quotes.\n"
            "Run with --list-presets to see them, or override with --cost-* flags."
        ),
    )

    g = p.add_argument_group("traffic profile")
    for flag, dest, helptext in PROFILE_FLAGS:
        g.add_argument(flag, dest=dest, type=float, default=None, help=helptext)
    g.add_argument(
        "--rare-event-is-error",
        dest="rare_event_is_error",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="whether the rare event surfaces as an error span (default: yes)",
    )
    g.add_argument(
        "--bill-ingest-pre-sampling",
        dest="bill_ingest_pre_sampling",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="bill ingest on bytes received before tail sampling (vendor-side tail)",
    )

    g = p.add_argument_group("strategy selection")
    g.add_argument(
        "--strategy",
        action="append",
        choices=STRATEGY_CHOICES,
        help="strategy to evaluate; repeatable. Default: --compare",
    )
    g.add_argument(
        "--rate",
        type=float,
        default=0.1,
        help="head sampling rate for --strategy head/head-inconsistent (default 0.1)",
    )
    g.add_argument(
        "--limit",
        type=float,
        default=5.0,
        help="traces/sec/service for --strategy rate-limit (default 5)",
    )
    g.add_argument(
        "--target",
        type=float,
        default=50.0,
        help="trace budget in traces/sec for --strategy adaptive (default 50)",
    )
    g.add_argument(
        "--baseline",
        type=float,
        default=0.01,
        help="baseline probabilistic rate inside tail policies (default 0.01)",
    )
    g.add_argument(
        "--compare",
        action="store_true",
        help="evaluate the full default strategy set",
    )

    g = p.add_argument_group("cost model")
    g.add_argument(
        "--cost-preset",
        default=DEFAULT_PRESET,
        choices=sorted(PRESETS),
        help=f"pricing preset (default {DEFAULT_PRESET})",
    )
    g.add_argument("--cost-per-gb-ingest", type=float, default=None)
    g.add_argument("--cost-per-gb-stored-month", type=float, default=None)
    g.add_argument("--cost-per-million-spans", type=float, default=None)
    g.add_argument("--cost-fixed-monthly", type=float, default=None)
    g.add_argument(
        "--list-presets", action="store_true", help="print the cost presets and exit"
    )

    g = p.add_argument_group("output")
    g.add_argument(
        "--format",
        choices=("table", "json", "csv", "markdown", "detail"),
        default="table",
    )
    g.add_argument(
        "--sort", choices=SORT_KEYS, default="cost", help="comparison sort key"
    )
    g.add_argument(
        "--config",
        metavar="FILE",
        help="TOML file with [profile], [cost] and [[strategies]] sections",
    )
    g.add_argument(
        "--explain",
        action="store_true",
        help="append a short explainer and a link per strategy (table/markdown only)",
    )
    return p


def load_config(path: str) -> tuple[dict[str, Any], dict[str, Any], list[Strategy]]:
    with open(path, "rb") as fh:
        data = tomllib.load(fh)
    unknown = set(data) - {"profile", "cost", "strategies"}
    if unknown:
        raise SystemExit(
            f"{path}: unknown top-level table(s): " + ", ".join(sorted(unknown))
        )
    profile = dict(data.get("profile", {}))
    cost = dict(data.get("cost", {}))
    strategies = [Strategy.from_dict(s) for s in data.get("strategies", [])]
    return profile, cost, strategies


def strategy_from_choice(choice: str, args: argparse.Namespace) -> Strategy:
    match choice:
        case "none":
            return Strategy("none")
        case "head":
            return Strategy("head_probabilistic", params={"rate": args.rate})
        case "head-inconsistent":
            return Strategy(
                "head_probabilistic",
                params={"rate": args.rate, "consistent": False},
            )
        case "rate-limit":
            return Strategy(
                "head_rate_limit",
                params={"limit_per_service_per_sec": args.limit},
            )
        case "adaptive":
            return Strategy("adaptive", params={"target_traces_per_sec": args.target})
        case "tail-errors":
            return Strategy("tail_errors", params={"baseline_rate": args.baseline})
        case "tail-latency":
            return Strategy("tail_latency", params={"baseline_rate": args.baseline})
        case "tail-composite":
            return Strategy("tail_composite", params={"baseline_rate": args.baseline})
    raise SystemExit(f"unknown strategy {choice}")


def list_presets() -> str:
    lines = ["Cost presets (USD; configurable estimates, not vendor quotes)", ""]
    for name in sorted(PRESETS):
        m = PRESETS[name]
        lines.append(name)
        lines.append(f"  per GB ingested        ${m.per_gb_ingest:.4f}")
        lines.append(f"  per GB stored / month  ${m.per_gb_stored_month:.4f}")
        lines.append(f"  per million spans      ${m.per_million_spans:.4f}")
        lines.append(f"  fixed / month          ${m.fixed_monthly:,.2f}")
        if m.note:
            for line in _wrap(m.note, 72):
                lines.append(f"  {line}")
        lines.append("")
    return "\n".join(lines).rstrip()


def _wrap(text: str, width: int) -> list[str]:
    out: list[str] = []
    line = ""
    for word in text.split():
        if line and len(line) + 1 + len(word) > width:
            out.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    if line:
        out.append(line)
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.list_presets:
        print(list_presets())
        return 0

    cfg_profile: dict[str, Any] = {}
    cfg_cost: dict[str, Any] = {}
    cfg_strategies: list[Strategy] = []
    if args.config:
        cfg_profile, cfg_cost, cfg_strategies = load_config(args.config)

    try:
        profile = Profile.from_dict(cfg_profile)
    except ValueError as exc:
        raise SystemExit(f"{args.config}: {exc}") from None

    overrides: dict[str, Any] = {}
    for _, dest, _ in PROFILE_FLAGS:
        value = getattr(args, dest)
        if value is not None:
            overrides[dest] = value
    for dest in ("rare_event_is_error", "bill_ingest_pre_sampling"):
        value = getattr(args, dest)
        if value is not None:
            overrides[dest] = value
    try:
        profile = replace(profile, **overrides)
    except ValueError as exc:
        raise SystemExit(f"invalid profile: {exc}") from None

    # Cost: preset, then TOML [cost] table, then explicit flags.
    cost = get_preset(args.cost_preset)
    if cfg_cost:
        merged = cost.to_dict() | cfg_cost
        try:
            cost = CostModel.from_dict(merged)
        except ValueError as exc:
            raise SystemExit(f"{args.config}: {exc}") from None
    flag_map = {
        "per_gb_ingest": args.cost_per_gb_ingest,
        "per_gb_stored_month": args.cost_per_gb_stored_month,
        "per_million_spans": args.cost_per_million_spans,
        "fixed_monthly": args.cost_fixed_monthly,
    }
    flag_overrides = {k: v for k, v in flag_map.items() if v is not None}
    if flag_overrides:
        cost = replace(cost, name=f"{cost.name}+overrides", **flag_overrides)

    if args.strategy:
        strategies = [strategy_from_choice(c, args) for c in args.strategy]
    elif cfg_strategies:
        strategies = cfg_strategies
    else:
        strategies = default_strategies()

    results = [evaluate(profile, s, cost) for s in strategies]
    results = sort_results(results, args.sort)

    match args.format:
        case "json":
            print(fmt.render_json(profile, results, cost.note))
        case "csv":
            print(fmt.render_csv(results))
        case "markdown":
            print(fmt.render_markdown(results))
            if args.explain:
                print()
                print(_explainers(results, markdown=True))
        case "detail":
            print("\n\n".join(fmt.render_detail(profile, r) for r in results))
        case _:
            print(fmt.render_table(results))
            if args.explain:
                print()
                print(_explainers(results, markdown=False))
    return 0


def _explainers(results: list[dict[str, Any]], markdown: bool) -> str:
    seen: set[str] = set()
    lines: list[str] = []
    for r in results:
        kind = r["strategy"]["kind"]
        if kind in seen:
            continue
        seen.add(kind)
        title, url = fmt.ARTICLES[fmt.STRATEGY_ARTICLE[kind]]
        text = fmt.STRATEGY_EXPLAINER[kind]
        if markdown:
            lines.append(f"- **{r['strategy']['name']}** — {text} [{title}]({url})")
        else:
            lines.append(r["strategy"]["name"])
            for line in _wrap(text, 76):
                lines.append(f"  {line}")
            lines.append(f"  {title}: {url}")
            lines.append("")
    return "\n".join(lines).rstrip()


if __name__ == "__main__":
    sys.exit(main())
