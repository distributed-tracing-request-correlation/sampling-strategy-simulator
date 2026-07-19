"""CLI behaviour: flags, formats, config files."""

from __future__ import annotations

import csv
import io
import json

import pytest

from samplingsim.cli import main
from samplingsim.format import human_bytes, human_count, human_duration, pct


def run(capsys, *args) -> str:
    assert main(list(args)) == 0
    return capsys.readouterr().out


def test_default_run_is_the_comparison_table(capsys):
    out = run(capsys)
    assert "Strategy" in out
    assert "No sampling" in out
    assert "Tail: all errors" in out


def test_json_format_is_parseable_and_complete(capsys):
    payload = json.loads(run(capsys, "--format", "json", "--compare"))
    assert set(payload) == {"profile", "cost_note", "results"}
    assert payload["profile"]["requests_per_sec"] == 1000.0
    assert len(payload["results"]) == 9
    first = payload["results"][0]
    for section in ("strategy", "sampling", "volume", "bandwidth", "storage", "collector", "cost", "errors", "rare_event"):
        assert section in first


def test_csv_format_round_trips(capsys):
    out = run(capsys, "--format", "csv", "--strategy", "head", "--strategy", "tail-errors")
    rows = list(csv.DictReader(io.StringIO(out)))
    assert len(rows) == 2
    assert {r["kind"] for r in rows} == {"head_probabilistic", "tail_errors"}
    assert float(rows[0]["keep_fraction"]) > 0


def test_markdown_format(capsys):
    out = run(capsys, "--format", "markdown", "--strategy", "none")
    lines = out.strip().splitlines()
    assert lines[0].startswith("| Strategy")
    assert set(lines[1]) <= set("| -:")
    assert lines[2].startswith("| No sampling")


def test_detail_format_mentions_the_buffer_for_tail_strategies(capsys):
    out = run(capsys, "--format", "detail", "--strategy", "tail-composite")
    assert "decision buffer" in out
    assert "memory_limiter" in out
    assert "distributed-tracing.com" in out


def test_profile_flags_change_the_answer(capsys):
    low = json.loads(run(capsys, "--format", "json", "--strategy", "none", "--rps", "10"))
    high = json.loads(run(capsys, "--format", "json", "--strategy", "none", "--rps", "1000"))
    assert (
        high["results"][0]["volume"]["spans_per_sec_retained"]
        == 100 * low["results"][0]["volume"]["spans_per_sec_retained"]
    )


def test_rate_flag_applies_to_head_strategy(capsys):
    out = json.loads(run(capsys, "--format", "json", "--strategy", "head", "--rate", "0.25"))
    assert out["results"][0]["sampling"]["keep_fraction"] == 0.25


def test_cost_preset_and_overrides(capsys):
    tempo = json.loads(run(capsys, "--format", "json", "--strategy", "none"))
    vendor = json.loads(
        run(capsys, "--format", "json", "--strategy", "none", "--cost-preset", "vendor-per-span")
    )
    assert tempo["results"][0]["cost"]["preset"] == "self-hosted-tempo-s3"
    assert vendor["results"][0]["cost"]["span_usd"] > 0
    assert tempo["results"][0]["cost"]["span_usd"] == 0

    overridden = json.loads(
        run(
            capsys,
            "--format",
            "json",
            "--strategy",
            "none",
            "--cost-preset",
            "free",
            "--cost-fixed-monthly",
            "1000",
        )
    )
    assert overridden["results"][0]["cost"]["total_usd_per_month"] == 1000.0
    assert overridden["results"][0]["cost"]["preset"] == "free+overrides"


def test_sort_order(capsys):
    out = json.loads(run(capsys, "--format", "json", "--compare", "--sort", "traces"))
    traces = [r["volume"]["traces_per_sec_retained"] for r in out["results"]]
    assert traces == sorted(traces)

    out = json.loads(run(capsys, "--format", "json", "--compare", "--sort", "rare-24h"))
    probs = [r["rare_event"]["p_capture_24h"] for r in out["results"]]
    assert probs == sorted(probs, reverse=True)


def test_list_presets(capsys):
    out = run(capsys, "--list-presets")
    assert "self-hosted-tempo-s3" in out
    assert "not vendor quotes" in out


def test_explain_adds_links(capsys):
    out = run(capsys, "--strategy", "tail-errors", "--explain")
    assert "when-to-use-tail-based-sampling-for-microservices" in out


def test_config_file(tmp_path, capsys):
    cfg = tmp_path / "sim.toml"
    cfg.write_text(
        """
[profile]
requests_per_sec = 4000
spans_per_trace = 30
error_rate = 0.01

[cost]
name = "acme"
per_gb_ingest = 0.25
fixed_monthly = 0

[[strategies]]
kind = "head_probabilistic"
params = { rate = 0.05 }

[[strategies]]
kind = "tail_composite"
params = { baseline_rate = 0.02 }
""",
        encoding="utf-8",
    )
    out = json.loads(run(capsys, "--config", str(cfg), "--format", "json"))
    assert out["profile"]["requests_per_sec"] == 4000.0
    assert out["profile"]["spans_per_trace"] == 30.0
    assert len(out["results"]) == 2
    kinds = {r["strategy"]["kind"] for r in out["results"]}
    assert kinds == {"head_probabilistic", "tail_composite"}
    assert out["results"][0]["cost"]["preset"] == "acme"


def test_config_file_flags_win(tmp_path, capsys):
    cfg = tmp_path / "sim.toml"
    cfg.write_text("[profile]\nrequests_per_sec = 10\n", encoding="utf-8")
    out = json.loads(
        run(capsys, "--config", str(cfg), "--rps", "99", "--format", "json", "--strategy", "none")
    )
    assert out["profile"]["requests_per_sec"] == 99.0


def test_config_file_rejects_unknown_fields(tmp_path):
    cfg = tmp_path / "sim.toml"
    cfg.write_text("[profile]\nnope = 1\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="unknown profile field"):
        main(["--config", str(cfg)])


def test_invalid_profile_is_rejected():
    with pytest.raises(SystemExit, match="invalid profile"):
        main(["--error-rate", "2"])


def test_examples_config_runs(capsys):
    import os

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(root, "examples", "ecommerce.toml")
    out = json.loads(run(capsys, "--config", path, "--format", "json"))
    assert out["results"]


# -- formatting helpers ----------------------------------------------------


@pytest.mark.parametrize(
    "value,expected",
    [(0, "0 B"), (512, "512 B"), (2000, "2.00 kB"), (5e6, "5.00 MB"), (3e9, "3.00 GB"), (1.5e12, "1.50 TB")],
)
def test_human_bytes(value, expected):
    assert human_bytes(value) == expected


@pytest.mark.parametrize(
    "value,expected",
    [(None, "never"), (0.5, "500 ms"), (30, "30.0 s"), (600, "10.0 min"), (7200, "2.0 h")],
)
def test_human_duration(value, expected):
    assert human_duration(value) == expected


def test_pct_and_count():
    assert pct(0.5) == "50%"
    assert pct(0) == "0%"
    assert "e-" in pct(1e-9)
    assert human_count(1234567) == "1,234,567"
    assert human_count(0) == "0"
