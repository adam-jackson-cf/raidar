"""Case-level coverage parity for G: leave out the cases whose outcome flipped, not the step.

The SCB fork reads a step's G as
``ineligible`` (``coverage_parity_failed``) whenever the coverage run's outcomes
differ from the grading run's in any case. One timing-sensitive grader case
that passes in grading and fails under coverage therefore removes the step's
G, and through ``problem_regression`` the trial's headline score
(smoke-3b-4, rationale 17).

``reconcile`` narrows that rule. When the only parity failures are outcome
flips (reasons within ``CASE_LEVEL_REASONS``) and both runs are otherwise the
same run (environment, corpus, invocation, process ledger and the set of
collected cases all equal, each run's outcome list equal to its ledger), the
flipped cases, at most ``MAX_EXCLUDED_CASES``, are left out of both runs'
outcomes, ledgers, coverage contexts and process events, and G is computed on
the rest by the unchanged kernel. Anything else stays ``ineligible``.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from pydantic import ValidationError

from raidar.scoring.code_quality.lineage_models import RegressionRunEvidence
from raidar.scoring.framework.coverage import (
    CASE_LEVEL_REASONS,
    MAX_EXCLUDED_CASES,
    ParitySource,
    flipped_run_cases,
    parity_run_view,
    parity_source,
    reconcile_case_flips,
)

CASE_EXCLUDED = "coverage_parity_cases_excluded"


def flipped_cases(
    baseline: RegressionRunEvidence, produced: RegressionRunEvidence
) -> tuple[str, ...] | None:
    """The cases whose outcome differs between the runs, or None when more than that differs."""
    return flipped_run_cases(
        parity_run_view(baseline.model_dump(mode="json")),
        parity_run_view(produced.model_dump(mode="json")),
    )


def _without(run: RegressionRunEvidence, nodes: Iterable[str]) -> RegressionRunEvidence:
    drop = frozenset(nodes)
    return run.model_copy(
        update={
            "outcomes": tuple(item for item in run.outcomes if item.node_id not in drop),
            "ledger": tuple(item for item in run.ledger if item.node_id not in drop),
            "coverage": tuple(item for item in run.coverage if item.node_id not in drop),
            "process_events": tuple(
                item for item in run.process_events if item.node_id not in drop
            ),
        }
    )


def fork_runs(
    fork: dict[str, Any],
) -> tuple[RegressionRunEvidence, RegressionRunEvidence] | None:
    """The G input's two runs (baseline, produced), or None when it does not parse."""
    try:
        return (
            RegressionRunEvidence.model_validate(fork["baseline"]),
            RegressionRunEvidence.model_validate(fork["produced"]),
        )
    except (KeyError, TypeError, ValueError, ValidationError):
        return None


def reconcile(
    reasons: Iterable[str], baseline: RegressionRunEvidence, produced: RegressionRunEvidence
) -> tuple[RegressionRunEvidence, RegressionRunEvidence, tuple[str, ...]] | None:
    """Both runs without their flipped cases, and those cases; None when G stays ineligible."""
    flipped = reconcile_case_flips(
        reasons,
        parity_run_view(baseline.model_dump(mode="json")),
        parity_run_view(produced.model_dump(mode="json")),
    )
    if flipped is None:
        return None
    return _without(baseline, flipped), _without(produced, flipped), flipped


__all__ = [
    "CASE_EXCLUDED",
    "CASE_LEVEL_REASONS",
    "MAX_EXCLUDED_CASES",
    "ParitySource",
    "flipped_cases",
    "fork_runs",
    "parity_source",
    "reconcile",
]
