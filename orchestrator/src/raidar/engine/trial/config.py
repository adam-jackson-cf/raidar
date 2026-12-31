"""The Harbor ``TrialConfig`` of one planned trial (plan D2).

Wiring (ADR-001 Appendix A.1): the Raidar verifier is selected per trial
through ``TrialConfig.verifier`` (it is not a ``task.toml`` setting in Harbor
0.23), pointed at the problem's host-only verifier bundle, grading Harbor's host
copy of ``/app`` (accepted N1 decision ``snapshot_source=artifact``) with the
separate coverage pass on, unless the protocol defers it
(``verifier_coverage: offline``: assessment makes it from the stored snapshots,
``raidar.grading.coverage.offline``). A problem whose lock pins an errata passes it to the
verifier, which records the errata-applied verdict beside the raw grade. Its solvable sets go too,
so the verifier reports the separate ``halt_gate`` signal, including pinned exclusions.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from raidar.contract.harbor_backend import require_harbor
from raidar.contract.trial import PlannedTrial
from raidar.design.experiment.schema import ProtocolSpec
from raidar.design.problem.rewrite import VERIFIER_IMPORT_PATH
from raidar.engine.trial.cleanup import RUN_SCOPED_DOCKER_IMPORT_PATH, SCOPE_KWARG, run_scope
from raidar.engine.trial.host_auth import with_host_auth
from raidar.engine.trial.plan import ExperimentPlan

if TYPE_CHECKING:
    from harbor.models.trial.config import TrialConfig

# Harbor's verifier phase covers the grading run and the coverage run (each
# bounded by grader_timeout_s) plus a grader-image presence check or build.
VERIFIER_PHASE_MARGIN_S = 600


def verifier_timeout_s(protocol: ProtocolSpec) -> float:
    """Harbor's verifier phase: the grading run (and the coverage run) plus the margin."""
    runs = 2 if protocol.verifier_coverage == "trial" else 1
    return runs * float(protocol.verifier_timeout_sec) + VERIFIER_PHASE_MARGIN_S


def _pinned(plan: ExperimentPlan, trial: PlannedTrial) -> dict[str, Any]:
    """The problem-bound lock evidence the verifier is built with.

    That is the validated ``grader`` identity, and the pinned ``errata`` and ``solvable`` sets
    when the lock has them.
    """
    target = plan.problems[trial.problem_index]
    if target.grader is None:
        raise ValueError(f"problem {trial.problem_index} pins no validated grader identity")
    pinned: dict[str, Any] = {"grader": dict(target.grader)}
    if target.errata is not None:
        pinned["errata"] = dict(target.errata)
    if target.solvable is not None:
        pinned["solvable"] = dict(target.solvable)
    return pinned


@dataclass(frozen=True)
class TrialSite:
    """Where a trial runs: its trials directory, its oracle bundle and the grader's context."""

    trials_dir: Path
    bundle_root: Path
    docker_context: str


def harbor_trial_config(
    plan: ExperimentPlan, trial: PlannedTrial, task: Path, *, site: TrialSite
) -> TrialConfig:
    require_harbor("Harbor trial configuration")
    from harbor.models.environment_type import EnvironmentType
    from harbor.models.trial.config import (
        EnvironmentConfig,
        TaskConfig,
        TrialConfig,
        VerifierConfig,
    )

    trials_dir = site.trials_dir
    spec = plan.loaded.spec
    harness = plan.arms[trial.arm].arm.agent.harness
    grader_timeout = float(spec.protocol.verifier_timeout_sec)
    coverage = spec.protocol.verifier_coverage == "trial"
    return TrialConfig(
        task=TaskConfig(path=task),
        trial_name=trial.trial_id,
        trials_dir=trials_dir,
        agent=with_host_auth(plan.arms[trial.arm].agent_config, harness),
        environment=EnvironmentConfig(
            type=EnvironmentType.DOCKER,
            import_path=RUN_SCOPED_DOCKER_IMPORT_PATH,
            delete=True,
            kwargs={SCOPE_KWARG: run_scope(trials_dir)},
        ),
        verifier=VerifierConfig(
            import_path=VERIFIER_IMPORT_PATH,
            override_timeout_sec=verifier_timeout_s(spec.protocol),
            kwargs={
                "oracle_bundle": str(site.bundle_root),
                "docker_context": site.docker_context,
                "snapshot_source": spec.protocol.snapshot_source,
                "coverage": coverage,
                "grader_timeout_s": grader_timeout,
                "pinned": _pinned(plan, trial),
            },
        ),
    )
