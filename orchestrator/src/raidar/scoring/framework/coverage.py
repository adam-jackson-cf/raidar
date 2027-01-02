"""Shared trusted verifier coverage and parity helpers for built-in scorers."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from raidar.contract.file_io import load_text
from raidar.grading.coverage.store import OfflineCoverage, read_offline_coverage
from raidar.grading.models import ParityVerdict
from raidar.grading.record_assembly import coverage_identity
from raidar.grading.records import (
    FORK_EVIDENCE_FILE as FORK_EVIDENCE_FILE,
    step_record_dir,
)
from raidar.scoring.framework.context import StepInputs

CASE_LEVEL_REASONS = frozenset({"ledger_mismatch", "outcome_mismatch"})
MAX_EXCLUDED_CASES = 3
OFFLINE_NOT_PRODUCED = "offline_coverage_not_produced"
PARITY_FAILED = "coverage_parity_failed"
PARITY_UNAVAILABLE = "coverage_parity_unavailable"

NodeRow = tuple[str, ...]
ParitySource = tuple[ParityVerdict | None, dict[str, Any] | None]


def verifier_record_dir(step: StepInputs) -> Path | None:
    """Locate the step's host-side verifier record directory from its stored snapshot."""
    if step.snapshot is None or step.record is None:
        return None
    depth = len(PurePosixPath(step.record.snapshot.stored_path).parts)
    if depth < 1 or depth > len(step.snapshot.parents):
        return None
    return step_record_dir(step.snapshot.parents[depth - 1], step.step)


def load_in_trial_fork(step: StepInputs) -> dict[str, Any] | None:
    """Load the step's in-trial ``g-kernel-input.json`` payload, or None if unavailable."""
    directory = verifier_record_dir(step)
    path = directory / FORK_EVIDENCE_FILE if directory is not None else None
    if path is None or not path.is_file():
        return None
    try:
        payload = json.loads(load_text(path))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def read_step_offline_coverage(step: StepInputs, store_root: Path | None) -> OfflineCoverage | None:
    """Read a deferred step's offline coverage run from ``store_root``, if present."""
    record = step.record
    if record is None or store_root is None:
        return None
    return read_offline_coverage(
        store_root,
        record.bundle.digest,
        record.step,
        record.snapshot.digest,
        identity=coverage_identity(record, verifier_record_dir(step)),
    )


def parity_source(step: StepInputs, store_root: Path | None) -> ParitySource | None:
    """Return ``(parity_verdict, fork_payload)`` for ``step``, or None when absent."""
    record = step.record
    if record is None:
        return None
    if record.coverage.enabled:
        return record.coverage.parity, load_in_trial_fork(step)
    stored = read_step_offline_coverage(step, store_root)
    return (stored.parity, stored.fork) if stored is not None else None


def node_outcome_rows(
    ledger: Iterable[tuple[str, str, str]],
    outcomes: Iterable[tuple[str, str, str, str]],
) -> dict[str, set[NodeRow]]:
    """Group per-node ledger ``(node, phase, outcome)`` and outcome rows by node id."""
    rows: dict[str, set[NodeRow]] = defaultdict(set)
    for node_id, phase, outcome in ledger:
        rows[node_id].add(("ledger", phase, outcome))
    for node_id, group_type, phase, outcome in outcomes:
        rows[node_id].add(("outcome", group_type, phase, outcome))
    return rows


def flipped_nodes(
    left: Mapping[str, set[NodeRow]], right: Mapping[str, set[NodeRow]]
) -> tuple[str, ...] | None:
    """Return sorted node ids whose rows differ, or None if the node sets differ."""
    if left.keys() != right.keys():
        return None
    return tuple(sorted(node for node in left if left[node] != right[node]))


@dataclass(frozen=True)
class ParityRunView:
    """Normalized run view for parity comparison and case-level flip reconciliation."""

    context: tuple[object, object, object, object]
    ledger: tuple[tuple[str, str, str], ...]
    outcomes: tuple[tuple[str, str, str, str], ...]


def parity_run_view(run: Mapping[str, Any]) -> ParityRunView | None:
    """Build a ``ParityRunView`` from a serialized fork run mapping, or None if malformed."""
    try:
        ledger = tuple(
            (str(row["node_id"]), str(row["phase"]), str(row["outcome"])) for row in run["ledger"]
        )
        outcomes = tuple(
            (
                str(row["node_id"]),
                str(row.get("group_type", "")),
                str(row["phase"]),
                str(row["outcome"]),
            )
            for row in run["outcomes"]
        )
    except (KeyError, TypeError):
        return None
    return ParityRunView(
        context=(
            run.get("environment"),
            run.get("corpus"),
            run.get("invocation"),
            run.get("process_events"),
        ),
        ledger=ledger,
        outcomes=outcomes,
    )


def flipped_run_cases(
    baseline: ParityRunView | None, produced: ParityRunView | None
) -> tuple[str, ...] | None:
    """Return sorted node ids whose outcomes flipped, or None when more than outcomes differ."""
    if baseline is None or produced is None or baseline.context != produced.context:
        return None
    for run in (baseline, produced):
        if [(node, phase, out) for node, _, phase, out in run.outcomes] != list(run.ledger):
            return None
    return flipped_nodes(
        node_outcome_rows(baseline.ledger, baseline.outcomes),
        node_outcome_rows(produced.ledger, produced.outcomes),
    )


def reconcile_case_flips(
    reasons: Iterable[str], baseline: ParityRunView | None, produced: ParityRunView | None
) -> tuple[str, ...] | None:
    """Return flipped node ids when ``reasons`` are case-level and <= ``MAX_EXCLUDED_CASES``."""
    found = frozenset(reasons)
    if not found or not found <= CASE_LEVEL_REASONS:
        return None
    flipped = flipped_run_cases(baseline, produced)
    if not flipped or len(flipped) > MAX_EXCLUDED_CASES:
        return None
    return flipped
