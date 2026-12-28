"""Manipulation check: guided vs baseline verification-effort separation."""

from __future__ import annotations

from pathlib import Path

import pytest

from raidar.evaluation.analysis.manipulation import (
    Separation,
    load_arm_results,
    manipulation_check,
    permutation_p,
)
from raidar.scoring.catalog.builtin import default_scorer_registry
from raidar.scoring.catalog.checks import DEFAULT_CHECKS, GATE_CLEAN, VERIFICATION_EFFORT_REFS
from raidar.scoring.framework.manifest import Tier
from raidar.scoring.framework.result import AssessResult, AssessStatus, Observation
from raidar.scoring.framework.store import AssessmentStore
from raidar.scoring.verification_effort.manifest import VERIFICATION_EFFORT
from tests.scorer_support import assess_fixed, traced_memory_context
from tests.trace_trial_support import TracedStep, agent_step, trajectory


def _result(values: list[float | None]) -> AssessResult:
    """A trajectory's verification-effort result; None is an undecided checkpoint."""
    observations = tuple(
        Observation(
            metric=GATE_CLEAN,
            subject=f"checkpoint_{index}",
            status=AssessStatus.OK,
            value=value,
        )
        if value is not None
        else Observation(
            metric=GATE_CLEAN,
            subject=f"checkpoint_{index}",
            status=AssessStatus.NOT_APPLICABLE,
            reason="no gate in the step",
        )
        for index, value in enumerate(values, 1)
    )
    measured = any(item.status is AssessStatus.OK for item in observations)
    return AssessResult(
        status=AssessStatus.OK if measured else AssessStatus.NOT_APPLICABLE,
        reason=None if measured else "fixture has no decided check",
        observations=observations,
    )


def test_a_guided_arm_that_complies_is_separated_from_baseline() -> None:
    guided = [_result([1.0, 1.0]) for _ in range(5)]
    baseline = [_result([0.0, 1.0]) for _ in range(4)] + [_result([None, None])]
    report = manipulation_check(
        {"guided": guided, "baseline": baseline}, guided="guided", baseline="baseline"
    )

    assert report.verdict is Separation.SEPARATED
    (check,) = report.checks
    assert (check.check, check.verdict) == (GATE_CLEAN, Separation.SEPARATED)
    assert check.p_value == pytest.approx(1 / 126)
    assert check.method == "exact-permutation"
    # Trials without a decided checkpoint are not units.
    assert (check.guided.trials, check.baseline.trials) == (5, 4)


def test_arms_that_behave_alike_are_reported_not_separated() -> None:
    same = [_result([1.0, 0.0]) for _ in range(6)]
    reversed_arms = {
        "guided": [_result([0.0]) for _ in range(5)],
        "baseline": [_result([1.0]) for _ in range(5)],
    }
    alike = manipulation_check({"g": same, "b": same}, guided="g", baseline="b")
    assert alike.verdict is Separation.NOT_SEPARATED
    assert all(check.difference == 0 for check in alike.checks)
    wrong_way = manipulation_check(reversed_arms, guided="guided", baseline="baseline")
    assert wrong_way.verdict is Separation.NOT_SEPARATED


def test_too_little_data_is_reported_as_such() -> None:
    tiny = manipulation_check(
        {"g": [_result([1.0])], "b": [_result([0.0])]}, guided="g", baseline="b"
    )
    assert tiny.verdict is Separation.INSUFFICIENT_DATA
    assert tiny.checks[0].min_p_value == pytest.approx(0.5)
    tied = manipulation_check(
        {
            "g": [_result([1.0]) for _ in range(5)],
            "b": [_result([1.0]) for _ in range(2)] + [_result([0.0]) for _ in range(3)],
        },
        guided="g",
        baseline="b",
    )
    assert tied.checks[0].min_p_value == pytest.approx(21 / 252)
    assert tied.checks[0].verdict is Separation.NOT_SEPARATED
    assert "tied shares" in tied.checks[0].reason
    undecided = manipulation_check(
        {"g": [_result([None])], "b": [_result([0.0])]},
        guided="g",
        baseline="b",
        checks=[GATE_CLEAN],
    )
    assert undecided.checks[0].verdict is Separation.INSUFFICIENT_DATA
    with pytest.raises(ValueError, match="no verification-effort results"):
        manipulation_check({"g": []}, guided="g", baseline="b")
    with pytest.raises(ValueError, match="at least one check"):
        manipulation_check({"g": [], "b": []}, guided="g", baseline="b", checks=[])


def test_large_arms_use_a_deterministic_sampled_permutation() -> None:
    guided = [1.0] * 15 + [0.0] * 5
    baseline = [0.0] * 15 + [1.0] * 5
    first = permutation_p(guided, baseline)
    assert first == permutation_p(guided, baseline)
    p_value, min_p, method = first
    assert method == "sampled-permutation"
    assert p_value < 0.01
    assert min_p < p_value


def test_default_checks_are_deterministic_metrics_of_the_default_scorer() -> None:
    metrics = {metric.id: metric for metric in VERIFICATION_EFFORT.metrics}
    assert set(DEFAULT_CHECKS) <= set(metrics)
    assert {metrics[check].tier for check in DEFAULT_CHECKS} == {Tier.DETERMINISTIC}
    assert (VERIFICATION_EFFORT.ref,) == VERIFICATION_EFFORT_REFS


def test_arm_results_load_from_the_assessment_store(tmp_path: Path) -> None:
    registry = default_scorer_registry()
    store = AssessmentStore(tmp_path / "store")
    ref = VERIFICATION_EFFORT.ref
    keys: dict[str, list[str]] = {"guided": [], "baseline": []}
    for arm in ("guided", "baseline"):
        ctx = traced_memory_context(
            tmp_path / f"{arm}-0",
            [TracedStep("checkpoint_1", trace=trajectory(agent_step(1, message="done")))],
        )
        record = assess_fixed(store, registry.get(ref), ctx, trial=f"{arm}-0")
        keys[arm].append(record.key)
    results = load_arm_results(store.root, keys)
    assert len(results["guided"]) == 1
    assert len(results["baseline"]) == 1

    other = assess_fixed(
        store,
        registry.get("correctness@10"),
        traced_memory_context(
            tmp_path / "c",
            [TracedStep("checkpoint_1", trace=trajectory(agent_step(1, message="done")))],
        ),
        trial="c",
    )
    with pytest.raises(ValueError, match=ref):
        load_arm_results(store.root, {"guided": [other.key]})
    with pytest.raises(ValueError, match="no assessment"):
        load_arm_results(store.root, {"guided": ["0" * 64]})
