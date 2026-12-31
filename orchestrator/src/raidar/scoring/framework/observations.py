"""Shared observation accumulation, gap handling, and trajectory means for scorers."""

from __future__ import annotations

import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from pathlib import Path

from raidar.scoring.framework.context import StepInputs
from raidar.scoring.framework.inventory import FileRole, Inventory
from raidar.scoring.framework.result import (
    TRAJECTORY_SUBJECT,
    AssessStatus,
    Evidence,
    Exclusion,
    Observation,
)

INVALID_EVIDENCE = "score_evidence_invalid"
UNSUPPORTED_LANGUAGE = "production_language_unsupported"

STATUS_PRECEDENCE = (
    AssessStatus.ERROR,
    AssessStatus.INELIGIBLE,
    AssessStatus.UNAVAILABLE,
    AssessStatus.INSUFFICIENT_EVIDENCE,
    AssessStatus.UNSUPPORTED,
    AssessStatus.NOT_APPLICABLE,
)


@dataclass(frozen=True)
class Gap:
    """Why a value is missing: its status and a reason starting with a code."""

    status: AssessStatus
    reason: str


def first_status(statuses: Iterable[AssessStatus]) -> AssessStatus:
    """Return the most severe ``AssessStatus`` present."""
    present = set(statuses)
    return next(status for status in STATUS_PRECEDENCE if status in present)


@dataclass
class ObservationBuffer:
    """Accumulates observations, evidence, exclusions, and exact Decimal values."""

    observations: list[Observation] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)
    exclusions: list[Exclusion] = field(default_factory=list)
    exact: dict[tuple[str, str], Decimal] = field(default_factory=dict)

    def ok(
        self,
        metric: str,
        subject: str,
        value: Decimal | float | int,
        *,
        numerator: float | None = None,
        denominator: float | None = None,
    ) -> None:
        self.observations.append(
            Observation(
                metric=metric,
                subject=subject,
                status=AssessStatus.OK,
                value=float(value),
                numerator=numerator,
                denominator=denominator,
            )
        )
        self.exact[(metric, subject)] = (
            value if isinstance(value, Decimal) else Decimal(str(float(value)))
        )

    def gap(self, metric: str, subject: str, gap: Gap) -> None:
        self.observations.append(
            Observation(metric=metric, subject=subject, status=gap.status, reason=gap.reason)
        )

    def by_metric(self, metric: str) -> list[Observation]:
        return [item for item in self.observations if item.metric == metric]


def problem_mean(
    metric: str, component: Sequence[Observation], exact: Mapping[tuple[str, str], Decimal]
) -> Observation:
    """Trajectory mean over every subject at precision 50, or the severest missing status."""
    missing = [item for item in component if item.status is not AssessStatus.OK]
    if not component:
        return Observation(
            metric=metric,
            subject=TRAJECTORY_SUBJECT,
            status=AssessStatus.NOT_APPLICABLE,
            reason="a single-checkpoint problem has no transitions",
        )
    if missing:
        status = first_status(item.status for item in missing)
        return Observation(
            metric=metric,
            subject=TRAJECTORY_SUBJECT,
            status=AssessStatus.UNAVAILABLE if status is AssessStatus.NOT_APPLICABLE else status,
            reason="no value for "
            + "; ".join(f"{item.subject} ({item.status.value})" for item in missing),
        )
    with localcontext() as context:
        context.prec = 50
        context.rounding = ROUND_HALF_EVEN
        value = statistics.mean(exact[(item.metric, item.subject)] for item in component)
    return Observation(
        metric=metric, subject=TRAJECTORY_SUBJECT, status=AssessStatus.OK, value=float(value)
    )


def _non_python_production_gap(inventory: Inventory, require_all_python: bool) -> Gap | None:
    non_python = [
        item.path
        for item in inventory.files
        if item.role is FileRole.PRODUCTION and item.extension != ".py"
    ]
    if not non_python:
        return None
    if require_all_python or not any(item.extension == ".py" for item in inventory.files):
        return Gap(
            AssessStatus.INELIGIBLE,
            f"{UNSUPPORTED_LANGUAGE}: non-Python production files {', '.join(non_python)}",
        )
    return None


def step_snapshot_gap(
    step: StepInputs, inventory: Inventory | None, *, require_all_python: bool = True
) -> Gap | None:
    """Return a typed ``Gap`` when ``step`` lacks a valid Python snapshot, else None."""
    if not step.reached:
        return Gap(AssessStatus.NOT_APPLICABLE, "checkpoint not reached")
    if step.snapshot is None or inventory is None:
        return Gap(AssessStatus.UNAVAILABLE, "no stored snapshot for this step")
    if not inventory.eligible:
        details = "; ".join(f"{issue.path}: {issue.detail}" for issue in inventory.invalid)
        return Gap(AssessStatus.INELIGIBLE, f"{INVALID_EVIDENCE}: {details}")
    return _non_python_production_gap(inventory, require_all_python)


@dataclass
class StoreAwaitingScorer:
    """Base mixin for scorers that await deferred store artifacts (offline coverage or grades)."""

    store_root: Path | None = None
    _missing: list[str] = field(default_factory=list, init=False, repr=False)

    def awaiting_answers(self) -> bool:
        """True when a deferred store artifact has not been produced yet."""
        return bool(self._missing)
