"""Trusted verifier coverage reader for ``sustainability@1``.

Reads either the trial's own verifier coverage pass (``g-kernel-input.json`` and
``record.coverage.parity``) or the Assessment store's offline coverage run
(``raidar.scoring.framework.coverage``), reconciling up to three case-level
outcome flips between grading and coverage runs. Missing or unusable coverage
always becomes a typed ``Gap`` (never imputed as zero).
"""

from __future__ import annotations

import ast
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from raidar.grading.models import ParityVerdict
from raidar.scoring.framework.context import StepInputs
from raidar.scoring.framework.coverage import (
    OFFLINE_NOT_PRODUCED,
    PARITY_FAILED,
    PARITY_UNAVAILABLE,
    load_in_trial_fork,
    parity_run_view,
    read_step_offline_coverage,
    reconcile_case_flips,
    verifier_record_dir,
)
from raidar.scoring.framework.observations import Gap
from raidar.scoring.framework.result import AssessStatus
from raidar.scoring.sustainability.snapshot import executable_lines

_REQUIRED_RUN_KEYS = ("environment", "corpus", "invocation", "outcomes", "ledger", "coverage")


def _valid_run(run: object) -> dict[str, Any] | None:
    if not isinstance(run, dict):
        return None
    if any(key not in run for key in _REQUIRED_RUN_KEYS):
        return None
    if not isinstance(run["outcomes"], list) or not isinstance(run["ledger"], list):
        return None
    if not isinstance(run["coverage"], list):
        return None
    return run


def _extract_runs(fork: object) -> tuple[dict[str, Any], dict[str, Any]] | None:
    if not isinstance(fork, dict):
        return None
    baseline = _valid_run(fork.get("baseline"))
    produced = _valid_run(fork.get("produced"))
    if baseline is None or produced is None:
        return None
    return baseline, produced


def _valid_line_numbers(executed: list[Any]) -> bool:
    return all(not isinstance(ln, bool) and isinstance(ln, int) and ln >= 1 for ln in executed)


def _parse_coverage_row(item: object) -> tuple[str, str, list[int]] | None:
    if not isinstance(item, dict):
        return None
    node_id = item.get("node_id")
    path = item.get("path")
    executed = item.get("executed_lines")
    if not isinstance(node_id, str) or not isinstance(path, str) or not isinstance(executed, list):
        return None
    if not _valid_line_numbers(executed):
        return None
    return node_id, path, executed


def _executed_lines_by_path(
    coverage_rows: list[Any], excluded_nodes: frozenset[str]
) -> dict[str, frozenset[int]] | None:
    lines_by_path: dict[str, set[int]] = defaultdict(set)
    for item in coverage_rows:
        parsed = _parse_coverage_row(item)
        if parsed is None:
            return None
        node_id, path, executed = parsed
        if node_id not in excluded_nodes:
            lines_by_path[path].update(executed)
    return {path: frozenset(lines) for path, lines in lines_by_path.items()}


def _extract_executed(
    parity: ParityVerdict | None, fork: object
) -> dict[str, frozenset[int]] | Gap:
    if parity is None:
        return Gap(AssessStatus.INELIGIBLE, f"{PARITY_FAILED}: no parity verdict")
    runs = _extract_runs(fork)
    if runs is None:
        if not parity.eligible:
            return Gap(AssessStatus.INELIGIBLE, f"{PARITY_FAILED}: {', '.join(parity.reasons)}")
        return Gap(
            AssessStatus.INELIGIBLE,
            f"{PARITY_UNAVAILABLE}: verifier coverage evidence missing",
        )
    baseline, produced = runs
    excluded: frozenset[str] = frozenset()
    if not parity.eligible:
        reconciled = reconcile_case_flips(
            parity.reasons, parity_run_view(baseline), parity_run_view(produced)
        )
        if reconciled is None:
            return Gap(AssessStatus.INELIGIBLE, f"{PARITY_FAILED}: {', '.join(parity.reasons)}")
        excluded = frozenset(reconciled)
    executed = _executed_lines_by_path(produced["coverage"], excluded)
    if executed is None:
        return Gap(AssessStatus.INELIGIBLE, f"{PARITY_UNAVAILABLE}: malformed coverage contexts")
    return executed


def build_line_hits(
    trees_by_path: Mapping[str, ast.Module],
    executed_by_path: Mapping[str, frozenset[int]],
) -> dict[str, dict[int, int]] | Gap:
    """Combine verifier executed lines with AST executable lines into Scout line-hit maps."""
    if not any(path in executed_by_path for path in trees_by_path):
        return Gap(
            AssessStatus.UNAVAILABLE,
            "verifier coverage recorded no executed lines for snapshot Python files",
        )
    line_hits: dict[str, dict[int, int]] = {}
    for path, tree in trees_by_path.items():
        covered = executed_by_path.get(path, frozenset())
        instrumented = executable_lines(tree) | covered
        line_hits[path] = {ln: (1 if ln in covered else 0) for ln in sorted(instrumented)}
    return line_hits


@dataclass
class SustainabilityCoverageReader:
    """Read trusted verifier coverage per step and track deferred offline runs."""

    store_root: Path | None
    missing: list[str] = field(default_factory=list)

    def _stored_coverage(self, step: StepInputs) -> dict[str, frozenset[int]] | Gap:
        stored = read_step_offline_coverage(step, self.store_root)
        if stored is None:
            self.missing.append(step.step)
            return Gap(
                AssessStatus.UNAVAILABLE,
                f"{OFFLINE_NOT_PRODUCED}: the trial deferred {step.step}'s coverage run and "
                "the Assessment store has no offline run for it yet",
            )
        return _extract_executed(stored.parity, stored.fork)

    def read_step_coverage(self, step: StepInputs) -> dict[str, frozenset[int]] | Gap:
        """Return executed lines by snapshot path, or a typed gap (never zero)."""
        record = step.record
        if record is None:
            return Gap(
                AssessStatus.UNAVAILABLE,
                f"{step.step}: the oracle did not grade this step; verifier coverage unavailable",
            )
        if record.coverage.enabled:
            return _extract_executed(record.coverage.parity, load_in_trial_fork(step))
        return self._stored_coverage(step)


__all__ = [
    "OFFLINE_NOT_PRODUCED",
    "PARITY_FAILED",
    "PARITY_UNAVAILABLE",
    "SustainabilityCoverageReader",
    "build_line_hits",
    "verifier_record_dir",
]
