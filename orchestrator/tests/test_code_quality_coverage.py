"""code-quality's G reads the offline coverage run of a deferred step and leaves out flipped cases.

A trial graded with ``protocol.verifier_coverage: offline`` has no in-trial
coverage pass (``record.coverage.enabled`` false, no ``g-kernel-input.json``).
The scorer reads the same parity verdict and G input from the Assessment store's
offline run, so its observations equal those over the same trial graded with the
in-trial pass; a run not produced yet is ``unavailable`` and the Assessment
provisional; a failed offline parity check is ``ineligible``. A step whose trial
made the pass is read from the trial.

G leaves out at most three cases whose outcome flipped between the grading run
and the coverage run, when nothing else about the two runs differs, and computes
G on the rest; it reports how many cases it left out per transition. Every other
parity failure stays ``ineligible`` (smoke-3b-4 I1).
"""

from __future__ import annotations

import copy
import dataclasses
from pathlib import Path
from typing import Any

import pytest

from raidar.grading.models import CaseGroup, CaseResult, CaseStatus, ParityVerdict, VerifierGrade
from raidar.grading.records import (
    BundleRef,
    CoverageRef,
    GraderRef,
    SnapshotRef,
    StepRecord,
    stored_snapshot_path,
)
from raidar.scoring.code_quality.checkpoint import Gap
from raidar.scoring.code_quality.coverage_reader import OFFLINE_NOT_PRODUCED, CoverageReader
from raidar.scoring.code_quality.lineage_models import RegressionRunEvidence
from raidar.scoring.code_quality.parity import (
    MAX_EXCLUDED_CASES,
    flipped_cases,
    reconcile,
)
from raidar.scoring.framework.context import StepInputs
from raidar.scoring.framework.result import AssessStatus
from tests.code_quality_support import FLAKY, FLIPPED, flip_run, golden_case, memory_step
from tests.scorer_support import write_offline_coverage_entry


def _runs(case: dict[str, Any], step: str) -> tuple[RegressionRunEvidence, RegressionRunEvidence]:
    runs = case["runs"][step]
    return (
        RegressionRunEvidence.model_validate(runs["baseline"]),
        RegressionRunEvidence.model_validate(runs["produced"]),
    )


def test_flipped_cases_names_only_outcome_flips() -> None:
    case = golden_case("synthetic_shop")
    baseline, produced = _runs(case, "checkpoint_2")
    flipped = RegressionRunEvidence.model_validate(
        flip_run(case["runs"]["checkpoint_2"]["produced"], FLAKY)
    )

    assert flipped_cases(baseline, produced) == ()
    assert flipped_cases(baseline, flipped) == (FLAKY,)
    # A case collected by only one run, a changed invocation or an inconsistent ledger is not
    # an outcome flip.
    fewer = flipped.model_copy(
        update={
            "outcomes": flipped.outcomes[1:],
            "ledger": flipped.ledger[1:],
        }
    )
    assert flipped_cases(baseline, fewer) is None
    moved = flipped.model_copy(
        update={"invocation": baseline.invocation.model_copy(update={"cwd": "/elsewhere"})}
    )
    assert flipped_cases(baseline, moved) is None
    broken = flipped.model_copy(update={"ledger": flipped.ledger[::-1]})
    assert flipped_cases(baseline, broken) is None


def test_reconcile_caps_the_cases_it_leaves_out() -> None:
    case = golden_case("synthetic_shop")
    baseline, _ = _runs(case, "checkpoint_2")
    nodes = tuple(item.node_id for item in baseline.outcomes)
    assert len(nodes) <= MAX_EXCLUDED_CASES
    produced = case["runs"]["checkpoint_2"]["produced"]
    for node in nodes:
        produced = flip_run(produced, node, "error")
    every = RegressionRunEvidence.model_validate(produced)
    one = RegressionRunEvidence.model_validate(
        flip_run(case["runs"]["checkpoint_2"]["produced"], FLAKY)
    )

    settled = reconcile(FLIPPED.reasons, baseline, one)
    assert settled is not None
    left, right, flipped = settled
    assert flipped == (FLAKY,)
    assert FLAKY not in {item.node_id for run in (left, right) for item in run.outcomes}
    assert FLAKY not in {item.node_id for item in right.coverage}
    assert reconcile((), baseline, one) is None
    assert reconcile(("environment_mismatch",), baseline, one) is None
    assert reconcile(FLIPPED.reasons, baseline, baseline) is None
    # Every case flipped: within the cap here (3 cases), so it is still settled.
    assert reconcile(FLIPPED.reasons, baseline, every) is not None


def test_reconcile_refuses_more_flips_than_the_cap() -> None:
    case = golden_case("synthetic_shop")
    baseline, _ = _runs(case, "checkpoint_2")
    extra = [
        {**baseline.outcomes[1].model_dump(mode="json"), "node_id": f"tests/test_x.py::test_{i}"}
        for i in range(MAX_EXCLUDED_CASES + 1)
    ]
    grading = case["runs"]["checkpoint_2"]["baseline"]
    wide_base = {
        **grading,
        "outcomes": [*grading["outcomes"], *extra],
        "ledger": [
            *grading["ledger"],
            *({key: row[key] for key in ("node_id", "phase", "outcome")} for row in extra),
        ],
    }
    wide_produced = copy.deepcopy(wide_base)
    wide_produced["coverage"] = case["runs"]["checkpoint_2"]["produced"]["coverage"]
    for row in extra:
        wide_produced = flip_run(wide_produced, row["node_id"])
    left = RegressionRunEvidence.model_validate(wide_base)
    right = RegressionRunEvidence.model_validate(wide_produced)

    assert len(flipped_cases(left, right) or ()) == MAX_EXCLUDED_CASES + 1
    assert reconcile(FLIPPED.reasons, left, right) is None


_STEP = "checkpoint_2"
_BUNDLE_DIGEST = "b" * 64
_SNAPSHOT_DIGEST = "a" * 64


def _deferred_step(*, enabled: bool = False, parity: ParityVerdict | None = None) -> StepInputs:
    grade = VerifierGrade(
        step=_STEP,
        checkpoint=_STEP,
        cases=(
            CaseResult(
                id="tests/test_shop.py::test_ok",
                group=CaseGroup.CORE,
                checkpoint_origin=_STEP,
                status=CaseStatus.PASSED,
            ),
        ),
    )
    record = StepRecord(
        step=_STEP,
        checkpoint=_STEP,
        bundle=BundleRef(root="bundle", digest=_BUNDLE_DIGEST, problem="synthetic_shop"),
        snapshot=SnapshotRef(
            requested="artifact",
            used="artifact",
            digest=_SNAPSHOT_DIGEST,
            stored_path=stored_snapshot_path(_STEP),
        ),
        grader=GraderRef(
            image="grader:x", environment_id="sha256:e", image_built=False, timeout_s=60
        ),
        grade=grade,
        summary=grade.summary(),
        coverage=CoverageRef(enabled=enabled, parity=parity),
        rewards=grade.rewards(),
    )
    return dataclasses.replace(memory_step(_STEP, None), record=record)


def test_an_unproduced_offline_run_is_unavailable_and_awaited(tmp_path: Path) -> None:
    for root in (tmp_path / "store", None):
        reader = CoverageReader(root)

        gap = reader.run_evidence(_deferred_step())

        assert isinstance(gap, Gap)
        assert gap.status is AssessStatus.UNAVAILABLE
        assert gap.reason.startswith(OFFLINE_NOT_PRODUCED)
        assert reader.missing == [_STEP]
        assert reader.excluded == {}


def test_an_eligible_offline_run_is_read_whole(tmp_path: Path) -> None:
    case = golden_case("synthetic_shop")
    step = _deferred_step()
    write_offline_coverage_entry(tmp_path, step, ParityVerdict(eligible=True), case["runs"][_STEP])
    reader = CoverageReader(tmp_path)

    found = reader.run_evidence(step)

    assert found == _runs(case, _STEP)
    assert reader.excluded == {_STEP: ()}
    assert reader.missing == []


@pytest.mark.parametrize(
    ("fork", "reason"),
    [
        (None, "coverage_parity_unavailable"),
        ({}, "coverage_parity_unavailable"),
    ],
)
def test_an_eligible_offline_run_without_readable_g_input_is_ineligible(
    tmp_path: Path, fork: dict[str, Any] | None, reason: str
) -> None:
    step = _deferred_step()
    write_offline_coverage_entry(tmp_path, step, ParityVerdict(eligible=True), fork)

    gap = CoverageReader(tmp_path).run_evidence(step)

    assert isinstance(gap, Gap)
    assert gap.status is AssessStatus.INELIGIBLE
    assert gap.reason.startswith(reason)


def test_a_failed_offline_parity_check_is_ineligible_unless_only_a_few_outcomes_flipped(
    tmp_path: Path,
) -> None:
    case = golden_case("synthetic_shop")
    step = _deferred_step()
    flipped = {**case["runs"][_STEP], "produced": flip_run(case["runs"][_STEP]["produced"], FLAKY)}
    other = ParityVerdict(eligible=False, reasons=("environment_mismatch",))
    write_offline_coverage_entry(tmp_path, step, other, flipped)
    reader = CoverageReader(tmp_path)

    gap = reader.run_evidence(step)

    assert isinstance(gap, Gap)
    assert (gap.status, gap.reason.split(":")[0]) == (
        AssessStatus.INELIGIBLE,
        "coverage_parity_failed",
    )
    assert reader.excluded == {}

    write_offline_coverage_entry(tmp_path, step, FLIPPED, flipped)
    settled = reader.run_evidence(step)

    assert not isinstance(settled, Gap)
    assert reader.excluded == {_STEP: (FLAKY,)}
    assert FLAKY not in {item.node_id for run in settled for item in run.outcomes}

    write_offline_coverage_entry(tmp_path, step, FLIPPED, {"baseline": "not a run"})
    assert isinstance(CoverageReader(tmp_path).run_evidence(step), Gap)


def test_a_step_the_oracle_did_not_grade_has_no_run_evidence(tmp_path: Path) -> None:
    ungraded = dataclasses.replace(memory_step(_STEP, None), record=None)

    gap = CoverageReader(tmp_path).run_evidence(ungraded)

    assert isinstance(gap, Gap)
    assert gap.status is AssessStatus.UNAVAILABLE
    assert "did not grade" in gap.reason


def test_an_in_trial_pass_without_a_parity_verdict_or_g_input_is_ineligible() -> None:
    unjudged = CoverageReader(None).run_evidence(_deferred_step(enabled=True))
    unreadable = CoverageReader(None).run_evidence(
        _deferred_step(enabled=True, parity=ParityVerdict(eligible=True))
    )

    assert isinstance(unjudged, Gap)
    assert unjudged.status is AssessStatus.INELIGIBLE
    assert unjudged.reason.startswith("coverage_parity_failed")
    assert isinstance(unreadable, Gap)
    assert unreadable.status is AssessStatus.INELIGIBLE
    assert unreadable.reason.startswith("coverage_parity_unavailable")
