"""Paired-statistics primitives: t quantiles, intervals, exact McNemar, power (WS-J)."""

from __future__ import annotations

import math
from fractions import Fraction

import pytest

from raidar.evaluation.analysis.curves import (
    CheckpointDiscrimination,
    ProblemDiscrimination,
    ProblemFlag,
    StepClass,
    problem_range_audit,
    render_range_audit_markdown,
)
from raidar.evaluation.analysis.stats import (
    BOOTSTRAP_MIN_PAIRS,
    IntervalMethod,
    mcnemar_exact,
    normal_quantile,
    pairs_for_power,
    sign_flip_exact,
    summarise,
    summarise_binary,
    t_cdf,
    t_quantile,
    wilson_interval,
)


@pytest.mark.parametrize(
    ("df", "expected"),
    [(1, 12.706205), (2, 4.302653), (4, 2.776445), (9, 2.262157), (30, 2.042272)],
)
def test_t_quantile_matches_published_two_sided_95_values(df: int, expected: float) -> None:
    assert t_quantile(0.975, df) == pytest.approx(expected, abs=1e-5)
    assert t_cdf(t_quantile(0.975, df), df) == pytest.approx(0.975, abs=1e-12)


def test_interval_method_switches_to_bootstrap_at_ten_pairs() -> None:
    below = summarise(
        [0.1 * i for i in range(BOOTSTRAP_MIN_PAIRS - 1)], seed=1, bootstrap_samples=500
    )
    at = summarise([0.1 * i for i in range(BOOTSTRAP_MIN_PAIRS)], seed=1, bootstrap_samples=500)
    assert below.interval is not None
    assert below.interval.method is IntervalMethod.PAIRED_T
    assert at.interval is not None
    assert at.interval.method is IntervalMethod.BOOTSTRAP
    assert at.mean is not None
    assert at.interval.low <= at.mean <= at.interval.high


def test_paired_t_interval_is_mean_plus_minus_t_times_se() -> None:
    summary = summarise([1.0, 2.0, 3.0, 4.0, 5.0], seed=0, bootstrap_samples=500)
    assert summary.mean == 3.0
    assert summary.sd == pytest.approx(1.5811388)
    half = 2.776445 * 1.5811388 / 5**0.5
    assert summary.interval is not None
    assert summary.interval.low == pytest.approx(3.0 - half, abs=1e-5)
    assert summary.interval.high == pytest.approx(3.0 + half, abs=1e-5)


def test_fewer_than_two_values_have_no_spread_or_interval() -> None:
    assert summarise([], seed=0, bootstrap_samples=500).mean is None
    single = summarise([0.4], seed=0, bootstrap_samples=500)
    assert (single.mean, single.sd, single.interval) == (0.4, None, None)


def test_exact_mcnemar_counts_only_discordant_pairs() -> None:
    assert mcnemar_exact(0, 0) == 1.0
    assert mcnemar_exact(0, 5) == pytest.approx(0.0625)
    assert mcnemar_exact(0, 6) == pytest.approx(0.03125)
    assert mcnemar_exact(1, 9) == mcnemar_exact(9, 1) == pytest.approx(0.021484375)
    assert mcnemar_exact(3, 3) == 1.0
    # Exact integer tails remain valid beyond the floating-point exponent range,
    # for balanced, imbalanced and all-one-direction tables alike.
    for left, right in ((512, 512), (500, 524), (1, 1023), (0, 1024), (2048, 2048)):
        probability = mcnemar_exact(left, right)
        assert math.isfinite(probability)
        assert 0.0 <= probability <= 1.0
        assert probability == mcnemar_exact(right, left)
    assert mcnemar_exact(512, 512) == mcnemar_exact(2048, 2048) == 1.0
    assert mcnemar_exact(0, 1024) == math.ldexp(1.0, -1023)
    assert mcnemar_exact(1, 1023) == math.ldexp(1025.0, -1023)


def test_exact_sign_flip_enumerates_every_sign_assignment() -> None:
    ones = [Fraction(1)]
    assert sign_flip_exact([]) == 1.0
    assert sign_flip_exact([Fraction(0), Fraction(0)]) == 1.0  # zeros carry no weight
    assert sign_flip_exact(ones * 5) == pytest.approx(0.0625)
    assert sign_flip_exact(ones * 6) == pytest.approx(0.03125)
    assert sign_flip_exact([-term for term in ones * 6]) == pytest.approx(0.03125)
    assert sign_flip_exact([*ones * 6, Fraction(0)]) == pytest.approx(0.03125)
    # {1, 2, 3} all positive: only +6 and -6 reach |sum| >= 6 of the eight assignments.
    assert sign_flip_exact([Fraction(1), Fraction(2), Fraction(3)]) == pytest.approx(0.25)
    # A balanced set cannot be extreme: |sum| >= 0 for every assignment.
    assert sign_flip_exact([Fraction(1), Fraction(-1)]) == 1.0
    # Weighted (equal-weight aggregate) terms are exact rationals.
    third = Fraction(1, 3)
    assert sign_flip_exact([third] * 3 + [Fraction(1, 2)] * 4) == pytest.approx(2 / 128)


def test_sign_flip_gives_up_rather_than_approximating() -> None:
    terms = [Fraction(2**index) for index in range(30)]  # every assignment is a distinct sum
    assert sign_flip_exact(terms) is None


@pytest.mark.parametrize(
    ("sd", "delta", "pairs"),
    [(1.0, 1.0, 8), (1.0, 0.5, 32), (1.0, 0.25, 126), (2.5, 1.0, 49), (0.1, 0.125, 6)],
)
def test_pairs_for_power_is_the_ceiling_of_7_84_sd_over_delta_squared(
    sd: float, delta: float, pairs: int
) -> None:
    assert pairs_for_power(sd, delta) == pairs


def test_pairs_for_power_rejects_a_non_positive_effect() -> None:
    with pytest.raises(ValueError, match="positive"):
        pairs_for_power(1.0, 0.0)


def test_wilson_interval_matches_published_bounds_and_stays_within_unit_interval() -> None:
    assert normal_quantile(0.975) == pytest.approx(1.959964, abs=1e-5)
    zero = wilson_interval(0, 5)
    assert zero.method is IntervalMethod.WILSON
    assert zero.low == 0.0
    assert zero.high == pytest.approx(0.4345, abs=1e-3)
    full = wilson_interval(5, 5)
    assert full.low == pytest.approx(0.5655, abs=1e-3)
    assert full.high == 1.0
    mid = wilson_interval(5, 10)
    assert mid.low == pytest.approx(0.2366, abs=1e-3)
    assert mid.high == pytest.approx(0.7634, abs=1e-3)

    assert summarise_binary([]).mean is None
    one = summarise_binary([1.0])
    assert (one.mean, one.sd, one.interval) == (1.0, None, None)
    two = summarise_binary([1.0, 0.0])
    assert two.mean == 0.5
    assert two.interval is not None
    assert two.interval.method is IntervalMethod.WILSON

    with pytest.raises(ValueError, match="probability"):
        normal_quantile(0.5)
    with pytest.raises(ValueError, match="invalid binomial"):
        wilson_interval(2, 1)
    with pytest.raises(ValueError, match="confidence"):
        wilson_interval(1, 2, confidence=1.0)


def _disc_row(
    arm: str,
    problem: str,
    classification: StepClass,
    rate: float | None,
    *,
    n: int = 5,
) -> dict[str, object]:
    step = CheckpointDiscrimination(
        step="checkpoint_1",
        n=n,
        solved=round((rate or 0.0) * n),
        rate=rate,
        classification=classification,
    )
    flags: dict[StepClass, ProblemFlag] = {
        "ceiling": "ceiling",
        "wall": "wall",
        "underpowered": "underpowered",
    }
    flag = flags.get(classification)
    row = ProblemDiscrimination(
        arm=arm,
        problem=problem,
        basis="solved_solvable",
        checkpoints=1,
        measured=1 if rate is not None else 0,
        discriminating=1 if classification == "discriminating" else 0,
        ceiling=1 if classification == "ceiling" else 0,
        wall=1 if classification == "wall" else 0,
        underpowered=1 if classification == "underpowered" else 0,
        share=(1.0 if classification == "discriminating" else 0.0)
        if classification not in ("underpowered", "unmeasured")
        else None,
        flag=flag,
        steps=(step,),
    )
    return row.model_dump(mode="json")


def test_problem_range_audit_aggregates_discrimination_statuses_and_renders_markdown() -> None:
    assert "No checkpoint discrimination rows" in render_range_audit_markdown(())
    reports = [
        {
            "discrimination": [
                _disc_row("baseline", "p-disc", "ceiling", 1.0),
                _disc_row("baseline", "p-ceil", "ceiling", 1.0),
                _disc_row("baseline", "p-wall", "wall", 0.0),
                _disc_row("baseline", "p-low", "underpowered", 0.5, n=3),
            ]
        },
        {
            "discrimination": [
                _disc_row("treatment", "p-disc", "discriminating", 0.6),
                _disc_row("treatment", "p-wall", "wall", 0.0),
            ]
        },
    ]
    rows = {row.problem: row for row in problem_range_audit(reports)}
    assert rows["p-disc"].status == "discriminating"
    assert (rows["p-disc"].observations, rows["p-disc"].min_rate, rows["p-disc"].max_rate) == (
        2,
        0.6,
        1.0,
    )
    assert rows["p-disc"].discriminating_share == pytest.approx(0.5)
    assert rows["p-ceil"].status == "ceiling"
    assert rows["p-wall"].status == "wall"
    assert rows["p-low"].status == "underpowered"
    assert (rows["p-low"].min_rate, rows["p-low"].discriminating_share) == (None, None)

    rendered = render_range_audit_markdown(tuple(rows.values()))
    assert "# Problem operating-range audit (10%–90%)" in rendered
    assert "| p-disc | 2 | 50% (1/2) | 60%–100% | 1 | 0 | 0 | **discriminating** |" in rendered
    assert "| p-low | 1 | — | — | 0 | 0 | 1 | **underpowered** |" in rendered
