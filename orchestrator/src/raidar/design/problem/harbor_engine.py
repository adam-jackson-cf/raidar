"""Harbor validation engine: the imported task run as a real Harbor trial.

Each repeat of each variant is one Harbor trial of the imported agent-visible
task with Harbor's ``oracle`` agent, which runs a per-step ``solve.sh`` that
installs the variant's payload into ``/app``. Verification is the Raidar verifier
(``VERIFIER_IMPORT_PATH``) with the pre-agent leak guard
installed, exactly as an experiment trial is wired. Grades are read from the
host-only ``raidar-oracle/steps/<step>/record.json`` records, never from
Harbor's aggregated trial reward.

The solutions exist only in this engine's scratch copy of the task; the
imported task itself never carries them.
"""

from __future__ import annotations

import asyncio
import shutil
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from raidar.contract.harbor_backend import (
    HARBOR_BACKEND_NAME,
    get_execution_backend,
    harbor_version as harbor_version,
    require_harbor,
)
from raidar.design.problem.materialised import ImportedProblem
from raidar.design.problem.rewrite import VERIFIER_IMPORT_PATH
from raidar.design.problem.validation import Grade, StepGrades
from raidar.grading.guard import install_leak_guard
from raidar.grading.records import load_step_record, step_record_dir

if TYPE_CHECKING:
    from harbor.models.trial.config import TrialConfig

SOLVE_SH = """#!/bin/bash
# Raidar validation: install this step's payload as the whole /app state.
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
find /app -mindepth 1 -delete
cp -a "$DIR/payload/." /app/
cd /app
if [ -f requirements.txt ] && grep -qv '^\\s*\\(#\\|$\\)' requirements.txt; then
  python3 -m venv .venv
  .venv/bin/python -m pip install -r requirements.txt
fi
"""


def variant_task(problem: ImportedProblem, payloads: Mapping[str, Path], dest: Path) -> Path:
    """Copy the imported task and give each step a solution installing its payload."""
    shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(problem.task_dir, dest, symlinks=True)
    for step, payload in payloads.items():
        solution = dest / "steps" / step / "solution"
        shutil.copytree(payload, solution / "payload", symlinks=True)
        solve = solution / "solve.sh"
        solve.write_text(SOLVE_SH)
        solve.chmod(solve.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return dest


@dataclass(frozen=True)
class HarborRuns:
    """How a variant's validation trials run.

    ``grader`` is the identity under validation (it pins itself).
    """

    repeats: int
    concurrency: int
    docker_context: str
    grader: Mapping[str, str]


def require_harbor_engine() -> None:
    """Require the optional Harbor execution backend for ``--engine harbor`` validation."""
    get_execution_backend(HARBOR_BACKEND_NAME).require_available(
        "problem validation with --engine harbor"
    )


def trial_config(
    task: Path, trials_dir: Path, name: str, bundle_root: Path, runs: HarborRuns
) -> TrialConfig:
    """The validation trial, verified by the grader identity ``runs`` pins."""
    require_harbor("problem validation with --engine harbor")
    from harbor.models.environment_type import EnvironmentType
    from harbor.models.trial.config import (
        AgentConfig,
        EnvironmentConfig,
        TaskConfig,
        TrialConfig,
        VerifierConfig,
    )

    return TrialConfig(
        task=TaskConfig(path=task),
        trial_name=name,
        trials_dir=trials_dir,
        agent=AgentConfig(name="oracle"),
        environment=EnvironmentConfig(type=EnvironmentType.DOCKER, delete=True),
        verifier=VerifierConfig(
            import_path=VERIFIER_IMPORT_PATH,
            kwargs={
                "oracle_bundle": str(bundle_root),
                "docker_context": runs.docker_context,
                # Validation tasks collect no /app artifact; the snapshot is downloaded.
                "snapshot_source": "download",
                "coverage": False,
                "pinned": {"grader": dict(runs.grader)},
            },
        ),
    )


def read_grades(
    trial_dir: Path, steps: list[str], trial_exception: str | None = None
) -> dict[str, Grade]:
    """Per-step grades; a step without a verifier record is an infrastructure failure.

    Harbor's ``Trial.run`` records exceptions instead of raising, so an
    environment outage surfaces here as missing records; its exception type is
    kept in the infra reason.
    """
    missing = "no_verifier_record" + (f":{trial_exception}" if trial_exception else "")
    grades: dict[str, Grade] = {}
    for step in steps:
        record_dir = step_record_dir(trial_dir, step)
        if not (record_dir / "record.json").is_file():
            grades[step] = Grade("oracle", step, {}, {}, missing)
            continue
        grades[step] = Grade.from_verifier(load_step_record(record_dir).grade)
    return grades


async def _run_trial(config: TrialConfig, bundle_root: Path) -> tuple[Path, str | None]:
    require_harbor("problem validation with --engine harbor")
    from harbor.trial.trial import Trial

    trial = await Trial.create(config)
    install_leak_guard(trial, bundle_root)
    result = await trial.run()
    error = result.exception_info.exception_type if result.exception_info else None
    return trial.paths.trial_dir, error


async def run_variant(
    problem: ImportedProblem,
    variant: str,
    payloads: Mapping[str, Path],
    work: Path,
    runs: HarborRuns,
) -> list[StepGrades]:
    """Run one variant's repeats within the selected target's concurrency limit."""
    if runs.concurrency < 1:
        raise ValueError("concurrency must be >= 1")
    task = variant_task(problem, payloads, work / "tasks" / variant)
    bundle_root = problem.bundle.root
    configs = [
        trial_config(task, work / "trials", f"{variant}-{index}", bundle_root, runs)
        for index in range(runs.repeats)
    ]
    gate = asyncio.Semaphore(runs.concurrency)

    async def run_trial(config: TrialConfig) -> tuple[Path, str | None]:
        async with gate:
            return await _run_trial(config, bundle_root)

    outcomes = await asyncio.gather(*(run_trial(config) for config in configs))
    steps = list(payloads)
    return [read_grades(trial_dir, steps, error) for trial_dir, error in outcomes]
