"""Paired statistics for arm comparisons (F10, design memo §2.3).

Everything here is deterministic and stdlib-only:

- a 95% interval for a mean: paired t below ``BOOTSTRAP_MIN_PAIRS`` pairs, a
  percentile bootstrap over whole pairs from that size on, drawn from a
  ``random.Random`` seeded per estimate so a report replays byte-identically;
- the exact two-sided McNemar test for a paired binary outcome and the exact sign-flip
  permutation test for any other paired delta (the verdict tests);
- the pairs needed for 80% power at alpha = 0.05, ``n = 7.84·(SD/δ)²``.

Student-t quantiles come from the regularized incomplete beta function
(continued fraction, as in Numerical Recipes ``betacf``) inverted by bisection.
"""

from __future__ import annotations

import hashlib
import math
import random
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from typing import Any

from raidar.evaluation.analysis.outcomes import AnalysisModel

CONFIDENCE = 0.95
BOOTSTRAP_MIN_PAIRS = 10
BOOTSTRAP_SAMPLES = 10_000
POWER_CONSTANT = 7.84  # (z_{0.975} + z_{0.80})^2: 80% power, two-sided alpha 0.05
_BETA_ITERATIONS = 300
_BETA_EPSILON = 3e-16
_TINY = 1e-300
_BISECTION_STEPS = 200


class IntervalMethod(StrEnum):
    PAIRED_T = "paired_t"
    BOOTSTRAP = "bootstrap_percentile"
    PROBLEM_EQUAL_WEIGHT_T = "problem_equal_weight_t"
    WILSON = "wilson"


@dataclass(frozen=True)
class Interval:
    low: float
    high: float
    method: IntervalMethod
    confidence: float = CONFIDENCE

    def contains_zero(self) -> bool:
        return self.low <= 0.0 <= self.high


@dataclass(frozen=True)
class Summary:
    """Mean, SD and interval of a sample (SD and interval need two values)."""

    n: int
    mean: float | None
    sd: float | None
    interval: Interval | None


def _beta_fraction(a: float, b: float, x: float) -> float:
    """Continued fraction for the incomplete beta function (modified Lentz)."""
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > _TINY else _TINY)
    result = d
    for m in range(1, _BETA_ITERATIONS + 1):
        m2 = 2 * m
        for numerator in (
            m * (b - m) * x / ((qam + m2) * (a + m2)),
            -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2)),
        ):
            d = 1.0 + numerator * d
            d = 1.0 / (d if abs(d) > _TINY else _TINY)
            c = 1.0 + numerator / c
            c = c if abs(c) > _TINY else _TINY
            result *= d * c
        if abs(d * c - 1.0) < _BETA_EPSILON:
            break
    return result


def regularized_beta(a: float, b: float, x: float) -> float:
    """I_x(a, b) for a, b > 0 and x in [0, 1]."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    log_front = (
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    )
    front = math.exp(log_front)
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _beta_fraction(a, b, x) / a
    return 1.0 - front * _beta_fraction(b, a, 1.0 - x) / b


def t_cdf(t: float, df: float) -> float:
    """Student-t cumulative distribution function."""
    if df <= 0:
        raise ValueError(f"degrees of freedom must be positive, got {df}")
    tail = 0.5 * regularized_beta(df / 2.0, 0.5, df / (df + t * t))
    return 1.0 - tail if t >= 0 else tail


def t_quantile(probability: float, df: float) -> float:
    """Inverse Student-t CDF for a probability in (0.5, 1), by bisection."""
    if not 0.5 < probability < 1.0:
        raise ValueError(f"probability must be in (0.5, 1), got {probability}")
    low, high = 0.0, 1.0
    while t_cdf(high, df) < probability:
        high *= 2.0
    for _ in range(_BISECTION_STEPS):
        middle = (low + high) / 2.0
        if t_cdf(middle, df) < probability:
            low = middle
        else:
            high = middle
    return (low + high) / 2.0


def normal_quantile(probability: float) -> float:
    """Inverse standard normal CDF for ``probability`` in ``(0.5, 1)``, by bisection."""
    if not 0.5 < probability < 1.0:
        raise ValueError(f"probability must be in (0.5, 1), got {probability}")
    low, high = 0.0, 1.0
    root2 = math.sqrt(2.0)
    while 0.5 * math.erfc(-high / root2) < probability:
        high *= 2.0
    for _ in range(_BISECTION_STEPS):
        middle = (low + high) / 2.0
        if 0.5 * math.erfc(-middle / root2) < probability:
            low = middle
        else:
            high = middle
    return (low + high) / 2.0


def wilson_interval(successes: int, total: int, *, confidence: float = CONFIDENCE) -> Interval:
    """Wilson score interval for an independent binomial proportion ``successes / total``."""
    if total < 1 or not 0 <= successes <= total:
        raise ValueError(f"invalid binomial counts: {successes}/{total}")
    if not 0.0 < confidence < 1.0:
        raise ValueError(f"confidence must be in (0, 1), got {confidence}")
    z = normal_quantile(1.0 - (1.0 - confidence) / 2.0)
    z2 = z * z
    rate = successes / total
    denom = 1.0 + z2 / total
    centre = (rate + z2 / (2.0 * total)) / denom
    half = (z / denom) * math.sqrt((rate * (1.0 - rate) / total) + (z2 / (4.0 * total * total)))
    return Interval(
        low=max(0.0, centre - half),
        high=min(1.0, centre + half),
        method=IntervalMethod.WILSON,
        confidence=confidence,
    )


def summarise_binary(values: Sequence[float], *, confidence: float = CONFIDENCE) -> Summary:
    """Mean, SD and Wilson score interval for independent per-trial binary observations."""
    n = len(values)
    if n == 0:
        return Summary(n=0, mean=None, sd=None, interval=None)
    successes = sum(1 for value in values if value >= 0.5)
    centre = successes / n
    if n < 2:
        return Summary(n=n, mean=centre, sd=None, interval=None)
    return Summary(
        n=n,
        mean=centre,
        sd=sample_sd(values),
        interval=wilson_interval(successes, n, confidence=confidence),
    )


def mean(values: Sequence[float]) -> float:
    return math.fsum(values) / len(values)


def sample_sd(values: Sequence[float]) -> float:
    centre = mean(values)
    return math.sqrt(math.fsum((value - centre) ** 2 for value in values) / (len(values) - 1))


def seed_for(base_seed: int, label: str) -> int:
    """A stable per-estimate seed, so each interval replays whatever else is computed."""
    digest = hashlib.sha256(f"{base_seed}:{label}".encode()).digest()
    return int.from_bytes(digest[:8], "big")


def t_interval(
    centre: float,
    standard_error: float,
    df: float,
    method: IntervalMethod,
    *,
    confidence: float = CONFIDENCE,
) -> Interval:
    half = t_quantile(1.0 - (1.0 - confidence) / 2.0, df) * standard_error
    return Interval(low=centre - half, high=centre + half, method=method, confidence=confidence)


def bootstrap_interval(
    values: Sequence[float], *, seed: int, samples: int, confidence: float = CONFIDENCE
) -> Interval:
    """Percentile bootstrap of the mean, resampling whole pairs."""
    rng = random.Random(seed)
    n = len(values)
    means = sorted(math.fsum(rng.choices(values, k=n)) / n for _ in range(samples))
    alpha = (1.0 - confidence) / 2.0
    low = means[max(0, math.floor(alpha * samples))]
    high = means[min(samples - 1, math.ceil((1.0 - alpha) * samples) - 1)]
    return Interval(low=low, high=high, method=IntervalMethod.BOOTSTRAP, confidence=confidence)


def confidence_label(confidence: float) -> str:
    """``95%``, ``90%``, ``97.5%``: the interval's level as reports print it."""
    return f"{round(confidence * 100, 4):g}%"


def summarise(
    values: Sequence[float],
    *,
    seed: int,
    bootstrap_samples: int,
    confidence: float = CONFIDENCE,
) -> Summary:
    """Mean, SD and interval at ``confidence`` (the pinned 1 - alpha in analysis).

    The interval is paired t below 10 values, bootstrap from 10 on.
    """
    n = len(values)
    if n == 0:
        return Summary(n=0, mean=None, sd=None, interval=None)
    centre = mean(values)
    if n < 2:
        return Summary(n=n, mean=centre, sd=None, interval=None)
    sd = sample_sd(values)
    if n >= BOOTSTRAP_MIN_PAIRS:
        interval = bootstrap_interval(
            values, seed=seed, samples=bootstrap_samples, confidence=confidence
        )
    else:
        interval = t_interval(
            centre, sd / math.sqrt(n), n - 1, IntervalMethod.PAIRED_T, confidence=confidence
        )
    return Summary(n=n, mean=centre, sd=sd, interval=interval)


def mcnemar_exact(baseline_only: int, treatment_only: int) -> float:
    """Exact two-sided McNemar p-value from the discordant pair counts."""
    if baseline_only < 0 or treatment_only < 0:
        raise ValueError("discordant counts must be non-negative")
    discordant = baseline_only + treatment_only
    if discordant == 0:
        return 1.0
    tail = sum(math.comb(discordant, k) for k in range(min(baseline_only, treatment_only) + 1))
    # Divide integers before converting their ratio to float. Neither the
    # binomial tail nor 2**discordant needs to fit in a floating-point value.
    return min(1.0, (2 * tail) / (1 << discordant))


SIGN_FLIP_STATE_LIMIT = 250_000
"""Most distinct partial sums the exact sign-flip enumeration keeps before it gives up."""


def _sign_flip_sums(whole: Sequence[int], state_limit: int) -> dict[int, int] | None:
    """Count of sign assignments per distinct partial sum; None past ``state_limit`` sums."""
    sums: dict[int, int] = {0: 1}
    for step in whole:
        grown: dict[int, int] = {}
        for total, count in sums.items():
            positive, negative = total + step, total - step
            grown[positive] = grown.get(positive, 0) + count
            grown[negative] = grown.get(negative, 0) + count
        if len(grown) > state_limit:
            return None
        sums = grown
    return sums


def sign_flip_exact(
    terms: Sequence[Fraction], state_limit: int = SIGN_FLIP_STATE_LIMIT
) -> float | None:
    """Exact two-sided sign-flip permutation p-value of ``sum(terms)``.

    Every sign assignment of the non-zero terms is equally likely under the null; the p-value is
    the share of assignments whose ``|sum|`` is at least the observed ``|sum|``. Terms are exact
    rationals, so the enumeration (a count per distinct partial sum) involves no rounding, and
    outcomes on a coarse grid (k/K rates, counts) stay small however many pairs there are. It
    returns ``None`` when more than ``state_limit`` distinct sums arise: the exact test is then
    not computable within that execution safety limit, and no approximation is substituted.
    No non-zero term gives 1.
    """
    magnitudes = [abs(term) for term in terms if term != 0]
    if not magnitudes:
        return 1.0
    scale = math.lcm(*(m.denominator for m in magnitudes))
    whole = [int(m * scale) for m in magnitudes]
    observed = abs(int(sum(terms) * scale))
    sums = _sign_flip_sums(whole, state_limit)
    if sums is None:
        return None
    tail = sum(count for total, count in sums.items() if abs(total) >= observed)
    return min(1.0, tail / (1 << len(whole)))


def pairs_for_power(sd: float, delta: float) -> int:
    """Pairs for 80% power at two-sided alpha 0.05: ``ceil(7.84·(SD/δ)²)``.

    Rounded to 9 places before the ceiling so float noise in an exact product
    (7.84·6.25 = 49) never adds a pair.
    """
    if delta <= 0:
        raise ValueError(f"the effect of interest must be positive, got {delta}")
    if sd < 0:
        raise ValueError(f"SD must be non-negative, got {sd}")
    return max(1, math.ceil(round(POWER_CONSTANT * (sd / delta) ** 2, 9)))


class EquivalenceMethod(StrEnum):
    PAIRED_T_TOST = "paired_t_tost"
    NEWCOMBE_WILSON_PAIRED = "newcombe_wilson_paired"
    PROBLEM_EQUAL_WEIGHT_TOST = "problem_equal_weight_tost"


class EquivalenceInterval(AnalysisModel):
    low: float
    high: float
    confidence: float


class EquivalenceTest(AnalysisModel):
    """Pre-registered TOST equivalence result for one paired effect."""

    margin: float
    method: EquivalenceMethod
    ci: EquivalenceInterval | None
    equivalent: bool
    note: str | None = None


@dataclass(frozen=True)
class PairedTable:
    """Paired 2x2 counts for binary equivalence testing."""

    both: int
    baseline_only: int
    treatment_only: int
    neither: int


@dataclass(frozen=True)
class PairedEstimate:
    """Point estimate, standard error, and degrees of freedom for continuous TOST."""

    centre: float | None
    standard_error: float | None
    df: float


def _paired_phi(table: PairedTable) -> float:
    """Newcombe (1998) Method 10 continuity-corrected paired correlation estimate."""
    both, b_only, t_only, neither = (
        table.both,
        table.baseline_only,
        table.treatment_only,
        table.neither,
    )
    total = both + b_only + t_only + neither
    denom = (both + b_only) * (t_only + neither) * (both + t_only) * (b_only + neither)
    if denom <= 0:
        return 0.0
    cross = both * neither - b_only * t_only
    if cross == 0:
        return 0.0
    magnitude = max(abs(cross) - total / 2.0, 0.0)
    return math.copysign(magnitude / math.sqrt(denom), cross)


def binary_equivalence(table: PairedTable, *, margin: float, alpha: float) -> EquivalenceTest:
    """TOST equivalence on a paired 2x2 table via Newcombe Method 10 at ``1 - 2 * alpha``."""
    total = table.both + table.baseline_only + table.treatment_only + table.neither
    if alpha >= 0.5:
        return EquivalenceTest(
            margin=margin,
            method=EquivalenceMethod.NEWCOMBE_WILSON_PAIRED,
            ci=None,
            equivalent=False,
            note="alpha must be below 0.5 for TOST",
        )
    if total < 2:
        return EquivalenceTest(
            margin=margin,
            method=EquivalenceMethod.NEWCOMBE_WILSON_PAIRED,
            ci=None,
            equivalent=False,
            note="fewer than 2 pairs",
        )
    confidence = 1.0 - 2.0 * alpha
    p_treat = (table.both + table.treatment_only) / total
    p_base = (table.both + table.baseline_only) / total
    diff = p_treat - p_base
    treat_ci = wilson_interval(table.both + table.treatment_only, total, confidence=confidence)
    base_ci = wilson_interval(table.both + table.baseline_only, total, confidence=confidence)
    phi = _paired_phi(table)
    d_low = math.sqrt(
        max(
            0.0,
            (p_treat - treat_ci.low) ** 2
            - 2.0 * phi * (p_treat - treat_ci.low) * (base_ci.high - p_base)
            + (base_ci.high - p_base) ** 2,
        )
    )
    d_high = math.sqrt(
        max(
            0.0,
            (treat_ci.high - p_treat) ** 2
            - 2.0 * phi * (treat_ci.high - p_treat) * (p_base - base_ci.low)
            + (p_base - base_ci.low) ** 2,
        )
    )
    low, high = max(-1.0, diff - d_low), min(1.0, diff + d_high)
    ci = EquivalenceInterval(low=low, high=high, confidence=confidence)
    return EquivalenceTest(
        margin=margin,
        method=EquivalenceMethod.NEWCOMBE_WILSON_PAIRED,
        ci=ci,
        equivalent=low > -margin and high < margin,
    )


def continuous_equivalence(
    estimate: PairedEstimate,
    *,
    margin: float,
    alpha: float,
    method: EquivalenceMethod = EquivalenceMethod.PAIRED_T_TOST,
) -> EquivalenceTest:
    """TOST equivalence via the ``1 - 2 * alpha`` Student-t interval, guarding ``SE == 0``."""
    if alpha >= 0.5:
        return EquivalenceTest(
            margin=margin,
            method=method,
            ci=None,
            equivalent=False,
            note="alpha must be below 0.5 for TOST",
        )
    if estimate.centre is None or estimate.standard_error is None or estimate.df <= 0:
        return EquivalenceTest(
            margin=margin, method=method, ci=None, equivalent=False, note="fewer than 2 pairs"
        )
    if estimate.standard_error == 0.0:
        return EquivalenceTest(
            margin=margin,
            method=method,
            ci=None,
            equivalent=False,
            note="zero observed variance across pairs (cannot prove equivalence without spread)",
        )
    imethod = (
        IntervalMethod.PROBLEM_EQUAL_WEIGHT_T
        if method is EquivalenceMethod.PROBLEM_EQUAL_WEIGHT_TOST
        else IntervalMethod.PAIRED_T
    )
    ci = t_interval(
        estimate.centre, estimate.standard_error, estimate.df, imethod, confidence=1.0 - 2.0 * alpha
    )
    out = EquivalenceInterval(low=ci.low, high=ci.high, confidence=ci.confidence)
    return EquivalenceTest(
        margin=margin, method=method, ci=out, equivalent=ci.low > -margin and ci.high < margin
    )


def equal_weight_se(effects: Sequence[tuple[int, float | None]]) -> tuple[int, float | None]:
    """``(min_n, SE)`` for an equal-weight aggregate of ``(n_pairs, sd_delta)`` per problem."""
    if not effects:
        return 0, None
    min_n = min(n for n, _ in effects)
    if min_n < 2 or any(sd is None for _, sd in effects):
        return min_n, None
    variances = [(sd or 0.0) ** 2 / n for n, sd in effects]
    return min_n, math.sqrt(math.fsum(variances)) / len(effects)


def format_tost_reason(tost: EquivalenceTest) -> str:
    """Human-readable TOST clause appended to a verdict reason."""
    if tost.ci is None:
        return f"TOST ±{tost.margin:g} unavailable ({tost.note})"
    pct = f"{round(tost.ci.confidence * 100, 4):g}%"
    bounds = f"[{tost.ci.low:.4g}, {tost.ci.high:.4g}]"
    relation = "within" if tost.equivalent else "not within"
    return f"TOST {pct} CI {bounds} {relation} ±{tost.margin:g}"


def problem_equivalence(
    summary: Summary,
    table: PairedTable | Any | None,
    *,
    margin: float | None,
    alpha: float,
    is_continuous: bool,
) -> EquivalenceTest | None:
    """Compute per-problem TOST when ``margin`` is declared and the outcome type is known."""
    if margin is None:
        return None
    if table is not None:
        counts = (
            table
            if isinstance(table, PairedTable)
            else PairedTable(
                table.both_solved, table.baseline_only, table.treatment_only, table.neither
            )
        )
        return binary_equivalence(counts, margin=margin, alpha=alpha)
    if is_continuous:
        se = None if summary.sd is None or summary.n < 2 else summary.sd / math.sqrt(summary.n)
        return continuous_equivalence(
            PairedEstimate(summary.mean, se, summary.n - 1), margin=margin, alpha=alpha
        )
    return None


def aggregate_equivalence(
    *,
    margin: float | None,
    alpha: float,
    mean_delta: float | None,
    problem_spreads: Sequence[tuple[int, float | None]],
    is_continuous: bool,
) -> EquivalenceTest | None:
    """Compute equal-weight aggregate TOST when ``margin`` is declared."""
    if margin is None or not is_continuous:
        return None
    min_n, agg_se = equal_weight_se(problem_spreads)
    return continuous_equivalence(
        PairedEstimate(mean_delta, agg_se, min_n - 1),
        margin=margin,
        alpha=alpha,
        method=EquivalenceMethod.PROBLEM_EQUAL_WEIGHT_TOST,
    )
