"""Step-record assembly, grading/coverage identity hashing, and step-evidence writers."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from raidar.grading.errata import ErrataOutcome, ErrataRef, errata_outcome
from raidar.grading.identity import grading_execution_digest as grading_execution_digest
from raidar.grading.leak import LeakReport
from raidar.grading.models import CaseResult, VerifierGrade
from raidar.grading.outcomes import RunOutcome, StepGrade
from raidar.grading.parity import fork_regression_run_evidence
from raidar.grading.records import (
    EVIDENCE_FILE as EVIDENCE_FILE,
    FORK_EVIDENCE_FILE as FORK_EVIDENCE_FILE,
    RECORD_FILE as RECORD_FILE,
    VERIFIER_RECORD_DIR as VERIFIER_RECORD_DIR,
    BundleRef as BundleRef,
    CoverageRef,
    GraderRef as GraderRef,
    SnapshotRef as SnapshotRef,
    StepRecord as StepRecord,
    load_pre_agent_leak as load_pre_agent_leak,
    load_step_record as load_step_record,
    step_record_dir as step_record_dir,
    stored_snapshot_path as stored_snapshot_path,
    write_step_record as write_step_record,
)
from raidar.grading.solvable import SolvableRef


def grading_identity(grader: GraderRef) -> str:
    """Identity of execution settings and implementation that may change an offline grade."""
    payload = (
        grader.environment_id,
        grader.timeout_s,
        grading_execution_digest(),
    )
    return hashlib.sha256(json.dumps(payload).encode()).hexdigest()


def coverage_identity(record: StepRecord, record_dir: Path | None) -> str:
    """Bind a parity decision to this trial's retained grading evidence."""
    evidence = record_dir / EVIDENCE_FILE if record_dir is not None else None
    payload = {
        "execution": grading_identity(record.grader),
        "grade": record.grade.model_dump(mode="json"),
        "evidence": hashlib.sha256(evidence.read_bytes()).hexdigest()
        if evidence is not None and evidence.is_file()
        else None,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _run_payload(run: RunOutcome | None) -> dict[str, object] | None:
    if run is None:
        return None
    return {
        "role": run.role,
        "infra_failure": run.infra_failure.model_dump() if run.infra_failure else None,
        "cases": [case.model_dump() for case in run.cases],
        "evidence": run.evidence.model_dump(mode="json") if run.evidence else None,
    }


def fork_payload(result: StepGrade) -> dict[str, object] | None:
    grading, coverage = result.grading, result.coverage
    if grading.evidence is None or coverage is None or coverage.evidence is None:
        return None
    cases: tuple[CaseResult, ...] = grading.cases
    return {
        "transition_step": result.grade.step,
        "baseline": fork_regression_run_evidence(grading.evidence, cases),
        "produced": fork_regression_run_evidence(coverage.evidence, coverage.cases),
    }


def parse_errata(errata: Mapping[str, Any] | None) -> ErrataRef | None:
    """The verifier's ``errata`` argument (the lock's pinned errata), validated."""
    return ErrataRef.model_validate(dict(errata)) if errata is not None else None


def parse_solvable(solvable: Mapping[str, Any] | None) -> SolvableRef | None:
    """The verifier's lock-pinned solvable sets, validated at the record boundary."""
    return SolvableRef.model_validate(dict(solvable)) if solvable is not None else None


def errata_for(grade: VerifierGrade, errata: ErrataRef | None) -> ErrataOutcome | None:
    """The record's errata section: the errata-applied verdict, when an errata is pinned."""
    return errata_outcome(grade, errata) if errata is not None else None


@dataclass(frozen=True)
class StepSetting:
    """What a step was graded from and with: bundle, snapshot, grader, coverage and errata."""

    bundle: BundleRef
    snapshot: SnapshotRef
    grader: GraderRef
    coverage_enabled: bool
    errata: ErrataRef | None


def build_step_record(
    result: StepGrade,
    setting: StepSetting,
    *,
    leaks: tuple[LeakReport, LeakReport | None],
    rewards: dict[str, float],
    timings: dict[str, float],
) -> StepRecord:
    """The host-only record of one graded step (``leaks``: final, then pre-agent scan)."""
    return StepRecord(
        step=result.grade.step,
        checkpoint=result.grade.checkpoint,
        bundle=setting.bundle,
        snapshot=setting.snapshot,
        grader=setting.grader,
        grade=result.grade,
        summary=result.grade.summary(),
        timing_sensitive_cases=result.grading.timing_sensitive,
        coverage=CoverageRef(
            enabled=setting.coverage_enabled,
            parity=result.parity,
            differences=result.parity_differences,
        ),
        leak_check=leaks[0],
        pre_agent_leak_check=leaks[1],
        rewards=rewards,
        timings=dict(timings),
        errata=errata_for(result.grade, setting.errata),
        canary=result.canary,
        submission_dependencies=result.grading.dependencies,
    )


def write_step_evidence(record_dir: Path, result: StepGrade) -> None:
    record_dir.mkdir(parents=True, exist_ok=True)
    evidence = {"grading": _run_payload(result.grading), "coverage": _run_payload(result.coverage)}
    (record_dir / EVIDENCE_FILE).write_text(json.dumps(evidence, sort_keys=True) + "\n")
    fork = fork_payload(result)
    if fork is not None:
        (record_dir / FORK_EVIDENCE_FILE).write_text(json.dumps(fork, sort_keys=True) + "\n")
