"""The audit's shared inputs: the check constructor and what one trial left behind."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import KW_ONLY, dataclass, field
from pathlib import Path
from typing import Any, cast

from raidar.contract.activity import PHASE_LIMITS as PHASE_LIMITS
from raidar.contract.file_io import load_text
from raidar.contract.harbor_result import RESULT_FILE, read_result, step_results
from raidar.contract.trial import (
    NOT_STARTED,
    CheckpointState,
    ProgressionRule,
    StepResult,
    TrialRecord,
    ValidityCheck,
)
from raidar.engine.health.model import (
    NOT_APPLICABLE,
    PASS,
    VIOLATION,
    HealthCheck,
    HealthFamily,
    HealthReport,
    HealthStatus,
)
from raidar.engine.health.reaper import REAP_REPORT
from raidar.engine.target.guard import REAP_FILE as TARGET_REAP_FILE
from raidar.grading.records import (
    PRE_AGENT_LEAK_FILE,
    RECORD_FILE,
    StepRecord,
    load_step_record,
    step_record_dir,
)


def make_check(check_id: str, status: HealthStatus, detail: str, **evidence: Any) -> HealthCheck:
    return HealthCheck(
        id=check_id,
        family=cast(HealthFamily, check_id[0]),
        status=status,
        detail=detail,
        evidence=evidence,
    )


def attempted_steps(record: TrialRecord) -> tuple[StepResult, ...]:
    """The steps that started: the ones a trial's audit holds to its record files."""
    return tuple(
        r
        for r in record.step_results
        if r.checkpoint_state is not CheckpointState.NOT_ATTEMPTED and r.termination != NOT_STARTED
    )


def read_ledger(trial_dir: Path, step: str) -> StepRecord | None:
    """A step's verifier ledger, or None when it is absent or unreadable."""
    record_dir = step_record_dir(trial_dir, step)
    if not (record_dir / RECORD_FILE).is_file():
        return None
    try:
        return load_step_record(record_dir)
    except ValueError:
        return None


def _turn_provider_failure(turn: Any) -> dict[str, str] | None:
    pf = turn.get("provider_failure") if isinstance(turn, dict) else None
    if not isinstance(pf, dict) or not isinstance(pf.get("kind"), str) or not pf["kind"]:
        return None
    return {
        "kind": pf["kind"],
        "detail": str(pf.get("detail") or pf["kind"]),
        "turn": str(turn.get("log_dir") or turn.get("turn") or ""),
    }


def step_provider_failure(trial_dir: Path, step: str) -> dict[str, str] | None:
    """The first structured provider failure recorded in ``step``'s ``workflow.json``, if any."""
    path = trial_dir / "steps" / step / "agent" / "workflow" / "workflow.json"
    if not path.is_file():
        return None
    try:
        record = json.loads(load_text(path, encoding="utf-8"))
    except (OSError, ValueError):
        return None
    turns = record.get("turns") if isinstance(record, dict) else None
    if not isinstance(turns, list):
        return None
    return next((found for turn in turns if (found := _turn_provider_failure(turn))), None)


@dataclass(eq=False)
class Audit:
    """What one trial left behind, read once.

    Holds the record, the job manifest, Harbor's result and the step ledgers (``None`` for a step
    the verifier never graded).
    """

    job_dir: Path
    trial_dir: Path
    record: TrialRecord
    job: Mapping[str, Any]
    _: KW_ONLY
    result: Mapping[str, Any] | None
    ledgers: Mapping[str, StepRecord | None]
    items: dict[str, Mapping[str, Any]] = field(init=False)
    attempted: tuple[StepResult, ...] = field(init=False)

    def __post_init__(self) -> None:
        self.items = step_results(self.result)
        self.attempted = attempted_steps(self.record)

    @classmethod
    def from_disk(
        cls, job_dir: Path, trial_dir: Path, record: TrialRecord, job: Mapping[str, Any]
    ) -> Audit:
        """Read the trial's ``result.json`` and every attempted step's ledger from ``trial_dir``."""
        return cls(
            job_dir,
            trial_dir,
            record,
            job,
            result=read_result(trial_dir),
            ledgers={r.step: read_ledger(trial_dir, r.step) for r in attempted_steps(record)},
        )

    def ledger(self, step: str) -> StepRecord | None:
        return self.ledgers.get(step)

    def graded(self) -> list[tuple[StepResult, StepRecord]]:
        pairs = ((r, self.ledger(r.step)) for r in self.attempted)
        return [(r, ledger) for r, ledger in pairs if ledger is not None]

    def expected_files(self) -> list[tuple[str, Path]]:
        """Every record file an executed trial must hold, as (label, path)."""
        expected = [(RESULT_FILE, self.trial_dir / RESULT_FILE)]
        for step in self.attempted:
            record_dir = step_record_dir(self.trial_dir, step.step)
            names = (RECORD_FILE, REAP_REPORT, PRE_AGENT_LEAK_FILE)
            expected += [(f"{step.step}/{name}", record_dir / name) for name in names]
        return expected

    @property
    def arm(self) -> str:
        return self.record.trial.arm

    @property
    def limits(self) -> Mapping[str, Any] | None:
        limits = self.job.get("effective_limits")
        return limits if isinstance(limits, Mapping) else None


LAB_CHECK = "lab_check"
TRIAL_LOG = "trial.log"
STRICT_THRESHOLD = 1.0

_HARNESS_INSTALL = (
    re.compile(r"npm install -g @openai/codex(?:@(\S+?))?[;\s]"),
    re.compile(r"npm install -g @anthropic-ai/claude-code(?:@(\S+?))?[;\s]"),
    re.compile(r"bootstrap\.sh \| bash -s --(?: (\S+?))?;"),
)

EXECUTION_CHECK_NAMES: Mapping[str, str] = {
    "E1": "trial_completed",
    "E2": "steps_started",
    "E3": "verifier_verdicts",
    "E4": "verifier_infra",
    "E5": "no_verifier_leak",
    "E6": "agent_infra",
    "E7": "lab_checks",
    "E8": "progression",
    "E9": "agent_version",
}

HEALTH_VALIDITY_GROUPS: Mapping[str, tuple[str, ...]] = {
    "health_verdicts": ("V1", "V2", "V3"),
    "health_budgets": ("H1", "H3", "H4", "H5", "H6"),
    "health_provider": ("H-provider",),
    "health_tamper": ("T1", "T2", "T3"),
    "health_isolation": ("P6", "P8"),
    "health_judge": ("J1", "J2", "J3"),
    "health_evidence": tuple(f"W{n}" for n in range(1, 12)),
}


def target_reap_detail(a: Audit) -> str | None:
    """Target-unreachable reason from ``raidar-target-reap.json`` when present."""
    path = a.trial_dir / TARGET_REAP_FILE
    if not path.is_file():
        return None
    try:
        reaped = json.loads(load_text(path, encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(reaped, dict):
        return None
    detail = reaped.get("detail")
    if isinstance(detail, str) and detail:
        return detail
    return f"target {reaped.get('docker_context')!r} was unreachable during the trial"


def gate_passes(rewards: Mapping[str, float] | None, rule: ProgressionRule) -> bool:
    """Harbor's ``min_reward`` semantics: a missing reward or key is -inf."""
    threshold = rule.threshold if rule.threshold is not None else STRICT_THRESHOLD
    value = (rewards or {}).get(rule.reward_key, float("-inf"))
    return value >= threshold


def derive_reached(
    rewards_by_step: Sequence[Mapping[str, float] | None],
    rule: ProgressionRule,
    *,
    runnable: int | None = None,
) -> tuple[bool, ...]:
    """Strict ``reached`` per planned checkpoint from a continue run's step rewards."""
    limit = len(rewards_by_step) if runnable is None else runnable
    reached: list[bool] = []
    open_ = True
    for index, rewards in enumerate(rewards_by_step):
        open_ = open_ and index < limit
        reached.append(open_)
        open_ = open_ and gate_passes(rewards, rule)
    return tuple(reached)


def installed_versions(lines: Iterable[str]) -> list[str]:
    """Versions Harbor installed the agent CLI at, from ``trial.log`` lines ("" = latest)."""
    installs: list[str] = []
    for line in lines:
        if "Running command:" not in line:
            continue
        for pattern in _HARNESS_INSTALL:
            match = pattern.search(line + " ")
            if match:
                installs.append(match.group(1) or "")
    return installs


def harness_installs(trial_dir: Path) -> list[str]:
    """Versions Harbor installed the agent CLI at during this trial ("" = unpinned/latest)."""
    path = trial_dir / TRIAL_LOG
    if not path.is_file():
        return []
    return installed_versions(load_text(path, errors="replace").splitlines())


def _exception_type(item: Mapping[str, Any] | None) -> str | None:
    info = (item or {}).get("exception_info")
    return info.get("exception_type") if isinstance(info, dict) else None


def _reason_health(
    check_id: str, step_results: Sequence[StepResult], prefix: str | tuple[str, ...]
) -> HealthCheck:
    hits = [
        (step_result.step, f"{step_result.step}: {reason}")
        for step_result in step_results
        for reason in step_result.infra_reasons
        if reason.startswith(prefix)
    ]
    if hits:
        steps = list(dict.fromkeys(step for step, _ in hits))
        return make_check(check_id, VIOLATION, "; ".join(msg for _, msg in hits), steps=steps)
    return make_check(check_id, PASS, "")


def _progression_health(
    step_results: Sequence[StepResult], rule: ProgressionRule, runnable: int | None
) -> HealthCheck:
    if rule.mode != "halt_on_failure":
        return make_check("E8", PASS, "continue")
    executed = tuple(
        a.checkpoint_state is not CheckpointState.NOT_ATTEMPTED and a.termination != NOT_STARTED
        for a in step_results
    )
    allowed = derive_reached([a.rewards for a in step_results], rule, runnable=runnable)
    if executed == allowed:
        return make_check("E8", PASS, "")
    return make_check("E8", VIOLATION, f"executed {executed}, gate allows {allowed}")


def agent_version_health_check(
    result: Mapping[str, Any] | None, pinned: str | None, installs: Sequence[str]
) -> HealthCheck:
    """``E9``: the installed agent CLI ran at the pack pin."""
    if pinned is None:
        return make_check("E9", NOT_APPLICABLE, "no-LLM agent override: no agent CLI")
    agent_info = (result or {}).get("agent_info") or {}
    off_pin = sorted({version or "latest" for version in installs if version != pinned})
    detail = (
        f"pinned {pinned!r}; agent {agent_info.get('name')!r} reports {agent_info.get('version')!r}"
    )
    if off_pin:
        detail += f"; installed off-pin {off_pin}"
        return make_check("E9", VIOLATION, detail, pinned=pinned, off_pin=off_pin)
    if installs:
        detail += "; reinstalled at the pin (pack pre-installed agent CLI missed)"
    return make_check("E9", PASS, detail, pinned=pinned)


@dataclass(frozen=True)
class ExecutionTerms:
    """What the plan held a trial to: harness pin, progression rule, and runnable cap."""

    pinned: str | None
    rule: ProgressionRule
    runnable: int | None = None


def execution_checks_from_evidence(
    result: Mapping[str, Any] | None,
    installs: Sequence[str],
    step_results: Sequence[StepResult],
    terms: ExecutionTerms,
) -> tuple[HealthCheck, ...]:
    """Derive ``E1``–``E9`` from already-parsed trial evidence (no I/O)."""
    trial_exception = _exception_type(result)
    started = any(a.checkpoint_state is not CheckpointState.NOT_ATTEMPTED for a in step_results)
    e1_ok = result is not None and trial_exception is None and started
    e1_detail = (
        "no result.json"
        if result is None
        else (trial_exception or ("" if started else "no step started"))
    )
    return (
        make_check("E1", PASS if e1_ok else VIOLATION, e1_detail),
        _reason_health("E2", step_results, NOT_STARTED),
        _reason_health("E3", step_results, "no_verifier_record"),
        _reason_health("E4", step_results, "verifier_infra"),
        _reason_health("E5", step_results, "verifier_leak"),
        _reason_health("E6", step_results, ("step_exception", "provider_failure")),
        _reason_health("E7", step_results, LAB_CHECK),
        _progression_health(step_results, terms.rule, terms.runnable),
        agent_version_health_check(result, terms.pinned, installs),
    )


def _version_from_agent(agent: Any) -> str | None:
    kwargs = agent.get("kwargs") if isinstance(agent, dict) else None
    if not isinstance(kwargs, dict):
        return None
    inner = kwargs.get("inner_agent")
    inner_kwargs = inner.get("kwargs") if isinstance(inner, dict) else None
    for source in (inner_kwargs, kwargs):
        ver = source.get("version") if isinstance(source, dict) else None
        if isinstance(ver, str) and ver:
            return ver
    return None


def _pinned_harness_version(a: Audit) -> str | None:
    if a.record.agent_override:
        return None
    config_path = a.trial_dir / "config.json"
    if not config_path.is_file():
        return None
    try:
        config = json.loads(load_text(config_path, encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return _version_from_agent(config.get("agent")) if isinstance(config, dict) else None


def execution_checks(a: Audit) -> tuple[HealthCheck, ...]:
    """``E1``–``E9`` execution-validity checks derived directly from one trial's evidence."""
    pinned = _pinned_harness_version(a)
    installs = harness_installs(a.trial_dir) if pinned is not None else ()
    terms = ExecutionTerms(pinned=pinned, rule=a.record.progression, runnable=a.record.truncated_to)
    return execution_checks_from_evidence(a.result, installs, a.record.step_results, terms)


def validity_from_health(report: HealthReport) -> tuple[ValidityCheck, ...]:
    """Project a ``HealthReport`` into ``ExecutionValidity`` checks (sole producer)."""
    by_id = {check.id: check for check in report.checks}
    checks: list[ValidityCheck] = [
        ValidityCheck(
            name=name,
            passed=by_id[check_id].status != VIOLATION,
            detail=by_id[check_id].detail,
        )
        for check_id, name in EXECUTION_CHECK_NAMES.items()
        if check_id in by_id
    ]
    for name, ids in HEALTH_VALIDITY_GROUPS.items():
        hits = [c for c in report.checks if c.id in ids and c.status == VIOLATION]
        detail = "; ".join(f"{c.id}: {c.detail}" for c in hits)
        checks.append(ValidityCheck(name=name, passed=not hits, detail=detail))
    return tuple(checks)
