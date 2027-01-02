"""Host-only verifier records for a trial.

Records are written under ``<trial_dir>/raidar-oracle/steps/<step>/`` on the
host, which is never copied into the agent environment. Harbor downloads the
container's ``/logs/verifier`` into ``<trial_dir>/verifier``, so nothing about
verifier outcomes is written there: the agent (or a process it left running)
must never see verifier results (F4). Harbor receives only the reward.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field

from raidar.grading.errata import ErrataOutcome
from raidar.grading.leak import LeakReport
from raidar.grading.models import (
    CanaryRecord,
    ParityVerdict,
    VerifierGrade,
    VerifierModel,
)
from raidar.grading.submission_deps import SubmissionDependencies

VERIFIER_RECORD_DIR = "raidar-oracle"
RECORD_FILE = "record.json"
EVIDENCE_FILE = "evidence.json"
FORK_EVIDENCE_FILE = "g-kernel-input.json"
PRE_AGENT_LEAK_FILE = "pre-agent-leak.json"


def step_record_dir(trial_dir: Path, step: str) -> Path:
    return trial_dir / VERIFIER_RECORD_DIR / "steps" / step


def stored_snapshot_path(step: str | None) -> str:
    """Where Harbor archives the step's ``/app`` artifact, relative to the trial dir."""
    return f"steps/{step}/artifacts/app" if step else "artifacts/app"


class BundleRef(VerifierModel):
    root: str
    digest: str
    problem: str


class SnapshotRef(VerifierModel):
    requested: Literal["artifact", "download"]
    used: Literal["artifact", "download"]
    digest: str
    stored_path: str


class GraderRef(VerifierModel):
    image: str
    environment_id: str
    image_built: bool
    timeout_s: float = Field(gt=0)


class CoverageRef(VerifierModel):
    enabled: bool
    parity: ParityVerdict | None = None
    differences: tuple[str, ...] = ()


class StepRecord(VerifierModel):
    kind: Literal["raidar-oracle-step"] = "raidar-oracle-step"
    schema_version: Literal[1] = 1
    step: str
    checkpoint: str
    bundle: BundleRef
    snapshot: SnapshotRef
    grader: GraderRef
    grade: VerifierGrade
    summary: dict[str, object]
    timing_sensitive_cases: tuple[str, ...] = ()
    coverage: CoverageRef
    leak_check: LeakReport | None = None
    pre_agent_leak_check: LeakReport | None = None
    rewards: dict[str, float]
    timings: dict[str, float] = Field(default_factory=dict)
    errata: ErrataOutcome | None = None
    """The errata-applied verdict when the trial ran under a pinned errata; ``grade``
    and ``rewards`` stay the raw SCB verdict either way."""
    submission_dependencies: SubmissionDependencies | None = None
    canary: CanaryRecord = Field(default_factory=CanaryRecord)
    """The starter-grading canary: run when the submission's grading crashed or timed out."""


def write_step_record(record_dir: Path, record: StepRecord) -> None:
    record_dir.mkdir(parents=True, exist_ok=True)
    (record_dir / RECORD_FILE).write_text(record.model_dump_json(indent=2) + "\n")


def write_pre_agent_leak(record_dir: Path, report: LeakReport) -> None:
    record_dir.mkdir(parents=True, exist_ok=True)
    (record_dir / PRE_AGENT_LEAK_FILE).write_text(report.model_dump_json(indent=2) + "\n")


def load_pre_agent_leak(record_dir: Path) -> LeakReport | None:
    path = record_dir / PRE_AGENT_LEAK_FILE
    return LeakReport.model_validate_json(path.read_text()) if path.is_file() else None


def load_step_record(record_dir: Path) -> StepRecord:
    return StepRecord.model_validate_json((record_dir / RECORD_FILE).read_text())
