"""Monte-carlo cross-validation of the analytic rare-event maths.

The closed forms in the engine are simple enough to be wrong in a way that
still looks plausible, so they are checked against a simulation that makes no
use of them. Everything here is seeded, and the tolerances are derived from the
standard error of the estimator rather than guessed.
"""

from __future__ import annotations

import math
import random

import pytest

from samplingsim.cost import get_preset
from samplingsim.engine import capture_probability, evaluate
from samplingsim.profile import Profile
from samplingsim.strategy import Strategy

FREE = get_preset("free")


def simulate_capture(p_event: float, keep: float, requests: int, trials: int, seed: int) -> float:
    """Fraction of trials in which at least one rare event was captured.

    Rather than looping over every request (billions of them), draw the number
    of rare events in the window from a binomial and then the number captured
    from a second binomial. Neither step uses 1 - (1 - p)^n.
    """
    rng = random.Random(seed)
    hits = 0
    for _ in range(trials):
        events = _binomial(rng, requests, p_event)
        if events and _binomial(rng, events, keep) > 0:
            hits += 1
    return hits / trials


def _binomial(rng: random.Random, n: int, p: float) -> int:
    """Exact binomial sampler via inverse transform on the CDF.

    O(np) in expectation, which is fine for the counts used here, and it is
    exact rather than a normal approximation.
    """
    if p <= 0.0 or n <= 0:
        return 0
    if p >= 1.0:
        return n
    # Successive-multiplication method: k ~ number of successes.
    log_q = math.log1p(-p)
    k = 0
    x = 0
    while True:
        # Geometric gaps between successes.
        gap = math.floor(math.log(rng.random()) / log_q)
        x += gap + 1
        if x > n:
            return k
        k += 1


def test_binomial_sampler_is_unbiased():
    rng = random.Random(20240607)
    n, p, trials = 200, 0.3, 4000
    mean = sum(_binomial(rng, n, p) for _ in range(trials)) / trials
    se = math.sqrt(n * p * (1 - p) / trials)
    assert mean == pytest.approx(n * p, abs=4 * se)


@pytest.mark.parametrize(
    "p_event,keep,requests",
    [
        (1e-4, 0.10, 20_000),
        (1e-4, 0.01, 200_000),
        (1e-3, 0.50, 2_000),
        (1e-5, 1.00, 100_000),
    ],
)
def test_monte_carlo_matches_capture_probability(p_event, keep, requests):
    trials = 8000
    analytic = capture_probability(p_event * keep, requests)
    empirical = simulate_capture(p_event, keep, requests, trials, seed=1234567)
    # Standard error of a proportion, with a 4-sigma band.
    se = math.sqrt(max(analytic * (1 - analytic), 1e-12) / trials)
    assert empirical == pytest.approx(analytic, abs=4 * se + 1e-3)


def test_monte_carlo_matches_engine_end_to_end():
    profile = Profile(
        requests_per_sec=500.0,
        rare_event_one_in=200_000.0,
        peak_to_avg_ratio=1.0,
    )
    strategy = Strategy("head_probabilistic", params={"rate": 0.2})
    r = evaluate(profile, strategy, FREE)

    requests_in_hour = int(profile.requests_per_sec * 3600)
    trials = 6000
    empirical = simulate_capture(
        profile.rare_event_probability, 0.2, requests_in_hour, trials, seed=987654321
    )
    analytic = r["rare_event"]["p_capture_1h"]
    se = math.sqrt(analytic * (1 - analytic) / trials)
    assert empirical == pytest.approx(analytic, abs=4 * se + 1e-3)


def test_monte_carlo_mean_time_to_first_capture():
    """Time to first capture is exponential with mean 1 / (rps x p)."""
    profile = Profile(requests_per_sec=1000.0, rare_event_one_in=50_000.0)
    strategy = Strategy("head_probabilistic", params={"rate": 0.05})
    r = evaluate(profile, strategy, FREE)
    analytic = r["rare_event"]["mean_seconds_to_first_capture"]

    rng = random.Random(555)
    p = profile.rare_event_probability * 0.05
    log_q = math.log1p(-p)
    trials = 5000
    total = 0.0
    for _ in range(trials):
        # Requests until the first captured rare event: geometric(p).
        requests = math.floor(math.log(rng.random()) / log_q) + 1
        total += requests / profile.requests_per_sec
    empirical = total / trials
    se = analytic / math.sqrt(trials)  # exponential: sd == mean
    assert empirical == pytest.approx(analytic, abs=4 * se)


def test_monte_carlo_error_capture_under_head_sampling():
    """Errors dropped per day is a plain binomial thinning; check it."""
    profile = Profile(requests_per_sec=100.0, error_rate=0.05)
    strategy = Strategy("head_probabilistic", params={"rate": 0.25})
    r = evaluate(profile, strategy, FREE)
    expected_captured = r["errors"]["errors_captured_per_day"]

    rng = random.Random(42)
    errors_per_day = int(profile.requests_per_sec * 86400 * profile.error_rate)
    trials = 200
    total = sum(_binomial(rng, errors_per_day, 0.25) for _ in range(trials))
    empirical = total / trials
    se = math.sqrt(errors_per_day * 0.25 * 0.75 / trials)
    assert empirical == pytest.approx(expected_captured, abs=4 * se)
