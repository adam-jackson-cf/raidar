"""Read jobs, their lock and the Assessment store into ``AnalysisInputs``.

Everything is read-only: job directories and the Assessment store are never
written. ``raidar.evaluation.analysis.sources`` reads and checks the jobs and the lock;
``raidar.evaluation.analysis.lookup`` finds each trial's Assessments.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

from raidar.design.problem.store import ProblemStore, open_store
from raidar.engine.job.assessment import lock_errata, lock_solvable
from raidar.evaluation.analysis.assessed import (
    ANALYSED_SCORERS,
    build_outcome,
    correctness_result,
    verification_effort_ref,
)
from raidar.evaluation.analysis.dependencies import dependency_steps
from raidar.evaluation.analysis.lookup import AssessmentLookup, assessment_config
from raidar.evaluation.analysis.report import AnalysisInputs, DevRun
from raidar.evaluation.analysis.sources import (
    AnalysisInputError,
    DevOptions,
    check_jobs,
    default_lock,
    job_options,
    planned_trials,
    read_job,
    read_lock,
    select_records,
    stored_bundle,
)
from raidar.scoring.framework.metrics import DEFAULT_METRIC_REGISTRY, Metric
from raidar.scoring.framework.registry import ScorerRegistry
from raidar.scoring.framework.store import AssessmentStore


def headline(lock: Mapping[str, Any]) -> tuple[Metric, dict[str, object]]:
    declared = lock["assessment"].get("metric")
    if not isinstance(declared, dict) or "ref" not in declared:
        raise AnalysisInputError("the lock names no headline metric")
    return DEFAULT_METRIC_REGISTRY.get(str(declared["ref"])), dict(declared)


def _dev_job(options: DevOptions) -> DevRun | None:
    if not options.active:
        return None
    return DevRun(
        max_checkpoints=options.max_checkpoints,
        agent_override=options.agent_override,
        note=options.describe(),
    )


@dataclass(frozen=True)
class LoadRequest:
    job_dirs: tuple[Path, ...]
    store_root: Path
    registry: ScorerRegistry
    lock_path: Path | None = None
    assessment_config: Path | None = None
    allow_dev_jobs: bool = False
    problems: ProblemStore | None = None
    pool_overrides: tuple[str, ...] = ()


def _scorer_refs(declared: tuple[str, ...]) -> tuple[str, ...]:
    gate_ref = verification_effort_ref(declared)
    wanted = (*ANALYSED_SCORERS, *((gate_ref,) if gate_ref else ()))
    return tuple(dict.fromkeys(ref for ref in wanted if ref in declared))


# Per trial id: one scorer's result (AssessResult) or None.
_TrialResults = dict[str, Any]


@dataclass(frozen=True)
class _ReadPlan:
    """The headline policy and the declared verification-effort ref."""

    policy: Metric
    gate_ref: str


def _read_trials(
    chosen: Mapping[str, tuple[Any, Any]],
    lookup: AssessmentLookup,
    request: LoadRequest,
    lock: Mapping[str, Any],
    plan: _ReadPlan,
) -> tuple[list[Any], _TrialResults]:
    """Every chosen trial's outcome, with its verification-effort result."""
    outcomes: list[Any] = []
    gate: _TrialResults = {}
    config = assessment_config(request.assessment_config, lock)
    for trial_id, (job, record) in sorted(chosen.items()):
        results = lookup.valid_results(
            job.trial_dir(record),
            config,
            trial_id=record.trial.trial_id,
            valid=record.valid,
            problem=record.trial.problem,
        )
        trial_dir = job.trial_dir(record)
        outcome = build_outcome(record, results, policy=plan.policy)
        outcomes.append(
            outcome.model_copy(
                update={
                    "dependency_steps": dependency_steps(
                        record.trial.steps, trial_dir, correctness_result(results)
                    )
                }
            )
        )
        gate[trial_id] = results.get(plan.gate_ref)
    return outcomes, gate


def _lookup(request: LoadRequest, scorer_refs: tuple[str, ...]) -> AssessmentLookup:
    return AssessmentLookup(
        store=AssessmentStore(request.store_root),
        registry=request.registry,
        scorer_refs=scorer_refs,
        stored_bundle=partial(stored_bundle, request.problems or open_store()),
    )


def _planned_by_problem(chosen: Mapping[str, tuple[Any, Any]]) -> dict[str, set[str]]:
    """Per problem ref, the steps its chosen trials recorded as planned (the bound prefix)."""
    planned: dict[str, set[str]] = {}
    for _job, record in chosen.values():
        planned.setdefault(record.trial.problem, set()).update(record.planned_steps)
    return planned


def _solvable_summary(lock: Mapping[str, Any], planned: Mapping[str, set[str]]) -> dict[str, Any]:
    """The pinned solvable sets restricted to the chosen trials' recorded bound plans."""
    summary: dict[str, Any] = {}
    for ref, pinned in lock_solvable(lock).items():
        if ref not in planned:
            continue
        steps = planned[ref]
        cases = {step: len(found) for step, found in pinned.steps.items() if step in steps}
        summary[ref] = {"sha256": pinned.sha256, "cases": cases}
    return summary


def _determinacy_summary(lock: Mapping[str, Any]) -> dict[str, dict[str, object]]:
    problems = lock.get("execution", {}).get("references", {}).get("problem", {})
    return {
        ref: dict(entry.get("metadata", {}).get("validation", {}).get("spec_determinacy", {}))
        for ref, entry in problems.items()
    }


def _scorer_lookup(
    request: LoadRequest, declared: tuple[str, ...]
) -> tuple[AssessmentLookup, str | None]:
    """The lookup over the analysed scorers, with the verification-effort ref."""
    lookup = _lookup(request, _scorer_refs(declared))
    return lookup, verification_effort_ref(declared)


def load_inputs(request: LoadRequest) -> tuple[AnalysisInputs, Mapping[str, Any]]:
    """The analysis inputs and the lock they were checked against."""
    if not request.job_dirs:
        raise AnalysisInputError("choose at least one job directory")
    jobs = [read_job(path) for path in request.job_dirs]
    lock = read_lock(request.lock_path or default_lock(jobs[0]))
    pooling = check_jobs(jobs, lock, request.pool_overrides)
    options = job_options(jobs, allow_dev_jobs=request.allow_dev_jobs)
    policy, policy_facts = headline(lock)
    spec = lock["spec"]
    lookup, gate_ref = _scorer_lookup(request, tuple(spec["assessment"]["scorers"]))
    chosen, replaced = select_records(jobs)
    outcomes, gate = _read_trials(chosen, lookup, request, lock, _ReadPlan(policy, gate_ref or ""))
    return AnalysisInputs(
        experiment=str(lock["experiment"]["id"]),
        lock_sha256=str(lock["lock_sha256"]),
        errata={ref: errata.model_dump(mode="json") for ref, errata in lock_errata(lock).items()},
        solvable=_solvable_summary(lock, _planned_by_problem(chosen)),
        spec_determinacy=_determinacy_summary(lock),
        jobs=tuple(job.job_id for job in jobs),
        kind=str(spec.get("kind", "ab-test")),
        rank_by=spec["analysis"].get("rank_by"),
        primary_outcome=spec["analysis"].get("primary_outcome"),
        attempts=int(spec["analysis"]["attempts"]),
        metric=policy_facts,
        baseline_arm=str(spec["analysis"]["baseline_arm"]),
        progression=str(spec["protocol"]["progression"]),
        planned=planned_trials(jobs[0].plan),
        outcomes=tuple(outcomes),
        replaced=replaced,
        gate_results=gate if gate_ref else None,
        gate_scorer=gate_ref,
        dev_job=_dev_job(options),
        pooling=pooling,
    ), lock
