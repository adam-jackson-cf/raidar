"""Map a finished Harbor trial to ``StepResult`` records (plan D2).

Per planned checkpoint the state is decided from host-only evidence:

- **not_attempted**: the step was never meant to run: truncated away
  (``max_checkpoints``), or a halt-on-failure run stopped after an earlier
  step's graded verdict missed the halt gate.
- **infra_error**: a step that should have run did not start (the trial
  raised, environment start or step preparation failed, an earlier step
  aborted without a verdict), or the step started but has no trustworthy
  verdict: no oracle
  record (the verifier failed closed, e.g. no pre-agent leak check because the
  guard could not scan), a verifier infrastructure failure, a verifier leak, a
  step exception that is not the agent's own failure (setup.sh, healthcheck,
  API/auth/network errors, the leak guard raising at agent start), a failed lab
  check (the per-step context reset; every lab provision, such as the workspace
  seed, and at checkpoint 1 the seeded project's presence: F3, F5), or an agent-end
  reap that failed or left an agent process alive (F3).
- **solved** / **failed**: otherwise, from the verifier's strict all-cases verdict
  in ``raidar-oracle/steps/<step>/record.json``. Harbor's aggregated trial
  reward is never read.

Checkpoint 1's parent snapshot is the seeded workspace (``raidar.engine.trial.workspace``),
so "the agent changed ``/app``" is measured against what the lab put there.

The trial's execution-validity gate fails when any step is an infra
error, the trial raised, a halt run did not execute exactly what its gate
allows, or the agent CLI did not run at its pinned version.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from raidar.contract.harbor_result import read_result, span_s, step_results
from raidar.contract.trial import (
    NOT_STARTED,
    CheckpointState,
    ExecutionValidity,
    PlannedTrial,
    ProbeSummary,
    ProgressionRule,
    SnapshotInfo,
    StepResult,
    Usage,
    ValidityCheck,
)
from raidar.engine.health.base import (
    HEALTH_VALIDITY_GROUPS,
    LAB_CHECK,
    TRIAL_LOG as TRIAL_LOG,
    ExecutionTerms,
    execution_checks_from_evidence,
    gate_passes,
    harness_installs as harness_installs,
    installed_versions as installed_versions,
    step_provider_failure,
    validity_from_health,
)
from raidar.engine.health.liveness import idle_killed_steps
from raidar.engine.health.model import HealthReport
from raidar.engine.health.reaper import load_reap_report, reap_infra_reason
from raidar.engine.trial.lab_checks import lab_checks, seed_parent
from raidar.grading.records import RECORD_FILE, StepRecord, load_step_record, step_record_dir
from raidar.grading.solvable import EXCLUDED_REWARD_KEY
from raidar.grading.step import LEAK_REWARD_KEY

# Step exceptions that are the agent's own outcome: the step is still graded.
# AgentSafetyRefusalError is a model refusal, which Harbor documents as a real
# reward-0 outcome rather than an API fault.
AGENT_FAILURE_EXCEPTIONS = frozenset(
    {
        "AgentTimeoutError",
        "ContextWindowExceededError",
        "OutputTokenExceededError",
        "AgentSafetyRefusalError",
    }
)
_USAGE_FIELDS = ("n_input_tokens", "n_cache_tokens", "n_output_tokens", "cost_usd")


def _exception_type(item: Mapping[str, Any] | None) -> str | None:
    info = (item or {}).get("exception_info")
    return info.get("exception_type") if isinstance(info, dict) else None


@dataclass(frozen=True)
class TrialContext:
    """Everything classification needs besides the trial directory."""

    trial: PlannedTrial
    planned_steps: tuple[tuple[str, str], ...]  # (step, checkpoint) for every checkpoint
    task_dir: Path
    provisions: tuple[str, ...]  # slugs of the lab provisions every step must record
    pinned_harness_version: str | None  # None for a no-LLM agent override
    rule: ProgressionRule


@dataclass(frozen=True)
class _Progress:
    """Where the trial stands as one planned step is classified."""

    parent: str | None  # the snapshot digest the step started from
    halted: bool = False
    trial_error: str | None = None


@dataclass(frozen=True)
class ValidityTerms:
    """What the plan held a trial to: the harness pin, the progression rule and the runnable cap."""

    pinned: str | None
    rule: ProgressionRule
    runnable: int | None = None


@dataclass(frozen=True)
class StepEvidence:
    """What the trial directory holds for one step; the defaults are a step Harbor never ran."""

    instruction_sha256: str | None = None
    record: StepRecord | None = None
    record_path: str | None = None
    probes: ProbeSummary = field(default_factory=lambda: ProbeSummary(passed=True))
    reap: str | None = None
    idle_killed: bool = False
    provider_failure: dict[str, str] | None = None


@dataclass(frozen=True)
class TrialEvidence:
    """Everything classification reads from a trial directory, parsed."""

    result: Mapping[str, Any] | None
    steps: Mapping[str, StepEvidence]
    seed_parent: str | None


def _load_record(trial_dir: Path, step: str) -> StepRecord | None:
    record_dir = step_record_dir(trial_dir, step)
    return load_step_record(record_dir) if (record_dir / RECORD_FILE).is_file() else None


def _infra_reasons(
    record: StepRecord | None,
    exception: str | None,
    probes: ProbeSummary,
    reap: str | None = None,
    idle_killed: bool = False,
) -> list[str]:
    reasons = [reap] if reap else []
    if record is None:
        reasons.append("no_verifier_record" + (f":{exception}" if exception else ""))
    else:
        if record.grade.infra_failure is not None:
            reasons.append(f"verifier_infra:{record.grade.infra_failure.code}")
        if record.rewards.get(LEAK_REWARD_KEY, 0.0) > 0:
            reasons.append("verifier_leak")
    # An enforce-mode idle kill reaches Harbor as a non-zero agent exit recorded on the step
    # like AgentTimeoutError: the agent's own outcome, so the step is graded on what exists.
    if exception is not None and exception not in AGENT_FAILURE_EXCEPTIONS and not idle_killed:
        reasons.append(f"step_exception:{exception}")
    reasons.extend(f"{LAB_CHECK}:{failure}" for failure in probes.failures)
    return reasons


def _usage(item: Mapping[str, Any]) -> Usage | None:
    raw = item.get("agent_result")
    if not isinstance(raw, dict):
        return None
    return Usage(**{name: raw.get(name) for name in _USAGE_FIELDS})


def _instruction_sha(task_dir: Path, step: str) -> str | None:
    path = task_dir / "steps" / step / "instruction.md"
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def _lab_checks(ctx: TrialContext, trial_dir: Path, step: str, index: int) -> ProbeSummary:
    agent_dir = trial_dir / "steps" / step / "agent"
    return lab_checks(agent_dir, ctx.provisions, first_step=index == 0)


def _seed_parent(trial_dir: Path, ctx: TrialContext) -> str | None:
    if not ctx.planned_steps:
        return None
    return seed_parent(trial_dir / "steps" / ctx.planned_steps[0][0] / "agent", ctx.provisions)


def _not_run(ctx: TrialContext, base: Mapping[str, Any], progress: _Progress) -> StepResult:
    """A planned checkpoint Harbor never started: by design, or because infrastructure broke."""
    trial_error = progress.trial_error
    if base["step"] not in ctx.trial.steps:
        reason = "truncated"
    elif progress.halted:
        reason = "halted"
    else:
        cause = f"{NOT_STARTED}:{trial_error}" if trial_error else NOT_STARTED
        return StepResult(
            **base,
            checkpoint_state=CheckpointState.INFRA_ERROR,
            infra_reasons=(cause,),
            termination=NOT_STARTED,
        )
    return StepResult(**base, checkpoint_state=CheckpointState.NOT_ATTEMPTED, termination=reason)


def _step_result(
    ctx: TrialContext,
    index: int,
    item: Mapping[str, Any] | None,
    evidence: StepEvidence,
    progress: _Progress,
) -> StepResult:
    step, checkpoint = ctx.planned_steps[index]
    base: dict[str, Any] = {
        "trial_id": ctx.trial.trial_id,
        "arm": ctx.trial.arm,
        "attempt": ctx.trial.attempt,
        "problem": ctx.trial.problem,
        "index": index,
        "step": step,
        "checkpoint": checkpoint,
        "instruction_sha256": evidence.instruction_sha256,
    }
    if item is None:
        return _not_run(ctx, base, progress)
    record = evidence.record
    exception = _exception_type(item)
    reasons = _infra_reasons(
        record, exception, evidence.probes, evidence.reap, evidence.idle_killed
    )
    if evidence.provider_failure is not None:
        reasons.append(f"provider_failure:{evidence.provider_failure['kind']}")
    if reasons:
        state = CheckpointState.INFRA_ERROR
    else:
        assert record is not None  # no reasons implies a record
        if record.rewards.get(EXCLUDED_REWARD_KEY):
            state = CheckpointState.EXCLUDED
        else:
            state = CheckpointState.SOLVED if record.grade.solved else CheckpointState.FAILED
    return StepResult(
        **base,
        checkpoint_state=state,
        infra_reasons=tuple(reasons),
        strict_pass_rate=record.grade.pass_rate() if record else None,
        rewards=dict(record.rewards) if record else None,
        verifier_record=evidence.record_path,
        snapshot=SnapshotInfo(path=record.snapshot.stored_path, digest=record.snapshot.digest)
        if record
        else None,
        parent_snapshot_digest=progress.parent,
        trace_dir=f"steps/{step}/agent",
        usage=_usage(item),
        agent_execution_s=span_s(item.get("agent_execution")),
        termination=exception,
        probes=evidence.probes,
    )


def _halts(step_result: StepResult, rule: ProgressionRule) -> bool:
    """A graded verdict below the halt gate: later steps are legitimately not run."""
    graded = step_result.checkpoint_state in (
        CheckpointState.SOLVED,
        CheckpointState.FAILED,
        CheckpointState.EXCLUDED,
    )
    return rule.mode == "halt_on_failure" and graded and not gate_passes(step_result.rewards, rule)


def read_evidence(trial_dir: Path, ctx: TrialContext) -> TrialEvidence:
    """Read what the trial directory holds for every planned step (the file-reading seam)."""
    result = read_result(trial_dir)
    items = step_results(result)
    idle_killed = idle_killed_steps(trial_dir)
    steps: dict[str, StepEvidence] = {}
    for index, (step, _) in enumerate(ctx.planned_steps):
        sha = _instruction_sha(ctx.task_dir, step)
        if step not in items:
            steps[step] = StepEvidence(instruction_sha256=sha)
            continue
        record = _load_record(trial_dir, step)
        record_dir = step_record_dir(trial_dir, step)
        steps[step] = StepEvidence(
            instruction_sha256=sha,
            record=record,
            record_path=(record_dir.relative_to(trial_dir) / RECORD_FILE).as_posix()
            if record
            else None,
            probes=_lab_checks(ctx, trial_dir, step, index),
            reap=reap_infra_reason(load_reap_report(record_dir)),
            idle_killed=step in idle_killed,
            provider_failure=step_provider_failure(trial_dir, step),
        )
    return TrialEvidence(result, steps, _seed_parent(trial_dir, ctx))


def classify_evidence(ctx: TrialContext, evidence: TrialEvidence) -> tuple[StepResult, ...]:
    """Decide every planned step's state from the evidence alone (no I/O)."""
    items = step_results(evidence.result)
    trial_error = _exception_type(evidence.result) if evidence.result is not None else "no_result"
    results: list[StepResult] = []
    parent = evidence.seed_parent
    halted = False
    for index, (step, _) in enumerate(ctx.planned_steps):
        step_result = _step_result(
            ctx,
            index,
            items.get(step),
            evidence.steps.get(step) or StepEvidence(),
            _Progress(parent, halted, trial_error),
        )
        if step_result.snapshot is not None:
            parent = step_result.snapshot.digest
        halted = halted or _halts(step_result, ctx.rule)
        results.append(step_result)
    return tuple(results)


def classify_trial(trial_dir: Path, ctx: TrialContext) -> tuple[StepResult, ...]:
    return classify_evidence(ctx, read_evidence(trial_dir, ctx))


def validity_from_evidence(
    result: Mapping[str, Any] | None,
    installs: Sequence[str],
    step_results: Sequence[StepResult],
    terms: ValidityTerms,
) -> ExecutionValidity:
    """The execution-validity gate over parsed evidence (via ``engine.health.base``)."""
    checks = execution_checks_from_evidence(
        result,
        installs,
        step_results,
        ExecutionTerms(pinned=terms.pinned, rule=terms.rule, runnable=terms.runnable),
    )
    projected = validity_from_health(HealthReport(trial_id="", checks=checks))
    # Retain only the E1-E9 checks here; health_* groups come from the full audit in finish.py.
    return ExecutionValidity(checks=tuple(c for c in projected if not c.name.startswith("health_")))


def execution_validity(
    trial_dir: Path, step_results: Sequence[StepResult], terms: ValidityTerms
) -> ExecutionValidity:
    return validity_from_evidence(
        read_result(trial_dir),
        harness_installs(trial_dir) if terms.pinned is not None else (),
        step_results,
        terms,
    )


HEALTH_VALIDITY: Mapping[str, tuple[str, ...]] = HEALTH_VALIDITY_GROUPS


def health_validity(report: HealthReport) -> tuple[ValidityCheck, ...]:
    """Project a ``HealthReport`` onto ``ExecutionValidity`` checks (sole producer)."""
    return validity_from_health(report)


def trial_exception(trial_dir: Path) -> str | None:
    return _exception_type(read_result(trial_dir))
