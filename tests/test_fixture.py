"""The Python half of the cross-implementation contract.

``shared/fixtures.json`` is generated from this engine. If the engine changes
without the fixture being regenerated, this fails; if the fixture is
regenerated without ``web/js/engine.js`` being updated to match, the Node suite
fails. Both suites must pass for a change to be complete.
"""

from __future__ import annotations

import json
import math
import os

import pytest

from samplingsim.cost import CostModel
from samplingsim.engine import evaluate
from samplingsim.fixture import FIXTURE_PATH, FIXTURE_VERSION, dump
from samplingsim.profile import Profile
from samplingsim.strategy import Strategy


@pytest.fixture(scope="module")
def fixture_data():
    assert os.path.exists(FIXTURE_PATH), (
        "shared/fixtures.json is missing; regenerate with python -m samplingsim.fixture"
    )
    with open(FIXTURE_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def test_fixture_is_up_to_date(fixture_data):
    with open(FIXTURE_PATH, encoding="utf-8") as fh:
        on_disk = fh.read()
    assert on_disk == dump(), (
        "shared/fixtures.json is stale. Regenerate it with "
        "`python -m samplingsim.fixture`, then re-run BOTH test suites so the "
        "JavaScript engine is checked against the new numbers."
    )


def test_fixture_shape(fixture_data):
    assert fixture_data["version"] == FIXTURE_VERSION
    assert fixture_data["cases"], "fixture contains no cases"
    ids = [c["id"] for c in fixture_data["cases"]]
    assert len(ids) == len(set(ids)), "duplicate case ids"


def _walk(prefix, expected, actual, failures):
    if isinstance(expected, dict):
        assert set(expected) == set(actual), f"{prefix}: key mismatch"
        for key in expected:
            _walk(f"{prefix}.{key}", expected[key], actual[key], failures)
    elif isinstance(expected, list):
        assert len(expected) == len(actual), f"{prefix}: length mismatch"
        for i, item in enumerate(expected):
            _walk(f"{prefix}[{i}]", item, actual[i], failures)
    elif isinstance(expected, bool) or expected is None or isinstance(expected, str):
        if expected != actual:
            failures.append(f"{prefix}: {expected!r} != {actual!r}")
    elif isinstance(expected, (int, float)):
        if not math.isclose(expected, actual, rel_tol=1e-12, abs_tol=1e-15):
            failures.append(f"{prefix}: {expected!r} != {actual!r}")
    else:  # pragma: no cover - defensive
        raise AssertionError(f"{prefix}: unhandled type {type(expected)}")


def test_engine_reproduces_every_case(fixture_data):
    profiles = {k: Profile.from_dict(v) for k, v in fixture_data["profiles"].items()}
    costs = {k: CostModel.from_dict(v) for k, v in fixture_data["costs"].items()}
    failures: list[str] = []
    for case in fixture_data["cases"]:
        strategy = Strategy.from_dict(case["strategy"])
        actual = evaluate(profiles[case["profile"]], strategy, costs[case["cost"]])
        _walk(case["id"], case["expected"], actual, failures)
    assert not failures, "\n".join(failures[:20])


def test_fixture_covers_every_strategy_kind(fixture_data):
    from samplingsim.strategy import KINDS

    seen = {c["strategy"]["kind"] for c in fixture_data["cases"]}
    assert seen == set(KINDS)


def test_fixture_covers_edge_case_profiles(fixture_data):
    assert "zero-traffic" in fixture_data["profiles"]
    keeps = {c["expected"]["sampling"]["keep_fraction"] for c in fixture_data["cases"]}
    assert 0.0 in keeps and 1.0 in keeps


def test_fixture_json_has_no_non_finite_numbers(fixture_data):
    """Infinity is not valid JSON, so the engine must emit null instead."""
    with open(FIXTURE_PATH, encoding="utf-8") as fh:
        text = fh.read()
    for token in ("Infinity", "NaN"):
        assert token not in text
