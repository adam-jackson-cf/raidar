"""Convert sustainability snapshot measurements into Observations, Evidence and Exclusions."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from raidar.scoring.framework.inventory import Inventory
from raidar.scoring.framework.observations import (
    Gap,
    ObservationBuffer,
    first_status,
    problem_mean,
)
from raidar.scoring.framework.result import (
    AssessResult,
    AssessStatus,
    Evidence,
    Exclusion,
    Provenance,
    Span,
)
from raidar.scoring.sustainability.manifest import (
    BURDEN_DENSITY,
    CHECKPOINT_METRIC_IDS,
    COMPLEX_BURDEN,
    CRAP_LOAD,
    CRAP_METRIC_IDS,
    CYCLE_MASS,
    DIAGNOSTIC_SUPPRESSION_COUNT,
    DUP_PCT,
    DYNAMIC_EXEC_CALLS,
    EXCESS_CC_SUM_10,
    EXCESS_CC_SUM_15,
    FORWARDING_WRAPPER_COUNT,
    HARD_SUPPRESSION_COUNT,
    HOTSPOT_COUNT_15,
    IMPORT_CYCLE_COUNT,
    MAX_CRAP,
    N_CRAP_OVER_THRESHOLD,
    PROBLEM_METRIC_MAP,
    PROD_MAX_CC,
    PROD_MAX_CRAP,
    SCRATCH_PY_FILES,
    TINY_FILES_BELOW_10_NCLOC,
    UNCOVERED_CC_MASS,
)
from raidar.scoring.sustainability.models import CrapSummary, SnapshotMeasurement


def gap_all_checkpoint_metrics(builder: ObservationBuffer, subject: str, gap: Gap) -> None:
    """Record ``gap`` for every checkpoint metric of ``sustainability@1``."""
    for metric in CHECKPOINT_METRIC_IDS:
        builder.gap(metric, subject, gap)


@dataclass(frozen=True)
class _EvidenceNote:
    metric: str
    subject: str
    path: str
    kind: str
    line: int
    end_line: int | None = None
    message: str = ""


def _add_evidence(
    builder: ObservationBuffer,
    measurement: SnapshotMeasurement,
    note: _EvidenceNote,
) -> None:
    line_count = measurement.file_line_counts.get(note.path, 0)
    sha256 = measurement.file_digests.get(note.path)
    if line_count < 1 or sha256 is None:
        return
    clamped_start = max(1, min(note.line, line_count))
    clamped_end = (
        None if note.end_line is None else max(clamped_start, min(note.end_line, line_count))
    )
    builder.evidence.append(
        Evidence(
            metric=note.metric,
            subject=note.subject,
            path=note.path,
            sha256=sha256,
            kind=note.kind,
            spans=(Span(line=clamped_start, end_line=clamped_end),),
            message=note.message,
        )
    )


def record_exclusions(
    builder: ObservationBuffer,
    subject: str,
    inventory: Inventory,
    extra: Sequence[tuple[str, str]],
    skipped: dict[str, str],
) -> None:
    """Record inventory exclusions, non-production exclusions and unparseable skipped files."""
    for item in inventory.exclusions:
        builder.exclusions.append(Exclusion(subject=subject, path=item.path, reason=item.reason))
    for path, reason in extra:
        builder.exclusions.append(Exclusion(subject=subject, path=path, reason=reason))
    for path, reason in sorted(skipped.items()):
        builder.exclusions.append(Exclusion(subject=subject, path=path, reason=reason))


def _emit_crap(
    builder: ObservationBuffer,
    subject: str,
    measurement: SnapshotMeasurement,
    crap_gap: Gap | None,
) -> None:
    if crap_gap is not None:
        for metric in CRAP_METRIC_IDS:
            builder.gap(metric, subject, crap_gap)
        return
    assert measurement.crap is not None
    _emit_crap_values(builder, subject, measurement, measurement.crap)


def _emit_crap_values(
    builder: ObservationBuffer,
    subject: str,
    measurement: SnapshotMeasurement,
    crap: CrapSummary,
) -> None:
    if crap.max_crap is None:
        builder.gap(
            MAX_CRAP,
            subject,
            Gap(AssessStatus.UNAVAILABLE, "no Python functions with coverage data"),
        )
    else:
        builder.ok(MAX_CRAP, subject, crap.max_crap)

    if crap.crap_load is None or crap.prod_max_crap is None or crap.n_crap_over_threshold is None:
        missing = Gap(AssessStatus.UNAVAILABLE, "no production Python functions with coverage data")
        for metric in (CRAP_LOAD, PROD_MAX_CRAP, N_CRAP_OVER_THRESHOLD, UNCOVERED_CC_MASS):
            builder.gap(metric, subject, missing)
        return

    builder.ok(CRAP_LOAD, subject, crap.crap_load)
    builder.ok(PROD_MAX_CRAP, subject, crap.prod_max_crap)
    builder.ok(N_CRAP_OVER_THRESHOLD, subject, crap.n_crap_over_threshold)
    assert crap.uncovered_cc_mass is not None
    builder.ok(
        UNCOVERED_CC_MASS,
        subject,
        crap.uncovered_cc_mass,
        numerator=crap.uncovered_cc,
        denominator=crap.total_cc,
    )
    for score in crap.hotspots:
        fn = score.function
        _add_evidence(
            builder,
            measurement,
            _EvidenceNote(
                metric=CRAP_LOAD,
                subject=subject,
                path=fn.file,
                kind="crap_hotspot",
                line=fn.start_line,
                end_line=fn.end_line,
                message=f"{fn.qualname}: CC={fn.cyclomatic_complexity}, cov={score.coverage:.2f}, "
                f"CRAP={score.crap:.2f}",
            ),
        )


def _emit_burden_and_duplication(
    builder: ObservationBuffer, subject: str, measurement: SnapshotMeasurement
) -> None:
    burden = measurement.burden
    if burden.eligible_file_count == 0:
        missing = Gap(
            AssessStatus.INSUFFICIENT_EVIDENCE,
            "no eligible production Python files with NLOC >= 10",
        )
        builder.gap(COMPLEX_BURDEN, subject, missing)
        builder.gap(BURDEN_DENSITY, subject, missing)
    else:
        if burden.complex_burden is None:
            builder.gap(
                COMPLEX_BURDEN,
                subject,
                Gap(AssessStatus.INSUFFICIENT_EVIDENCE, "eligible files hold no functions"),
            )
        else:
            builder.ok(
                COMPLEX_BURDEN,
                subject,
                burden.complex_burden,
                numerator=burden.high_weight,
                denominator=burden.total_weight,
            )
        assert burden.burden_density is not None
        builder.ok(
            BURDEN_DENSITY,
            subject,
            burden.burden_density,
            numerator=burden.high_weight,
            denominator=float(burden.eligible_nloc),
        )

    dup = measurement.duplication
    if dup.dup_pct is None:
        builder.gap(
            DUP_PCT,
            subject,
            Gap(
                AssessStatus.INSUFFICIENT_EVIDENCE,
                "no eligible production Python files with NLOC >= 10",
            ),
        )
    else:
        builder.ok(
            DUP_PCT,
            subject,
            dup.dup_pct,
            numerator=float(dup.duplicated_lines),
            denominator=float(dup.total_lines),
        )
        for span in dup.clone_spans:
            _add_evidence(
                builder,
                measurement,
                _EvidenceNote(
                    metric=DUP_PCT,
                    subject=subject,
                    path=span.path,
                    kind="clone",
                    line=span.start,
                    end_line=span.end,
                    message="duplicated statement block",
                ),
            )


def _emit_complexity_and_imports(
    builder: ObservationBuffer, subject: str, measurement: SnapshotMeasurement
) -> None:
    builder.ok(PROD_MAX_CC, subject, measurement.prod_max_cc)
    builder.ok(EXCESS_CC_SUM_15, subject, measurement.excess_cc_sum_15)
    builder.ok(EXCESS_CC_SUM_10, subject, measurement.excess_cc_sum_10)
    builder.ok(HOTSPOT_COUNT_15, subject, measurement.hotspot_count_15)
    for fn in measurement.hotspots_15:
        _add_evidence(
            builder,
            measurement,
            _EvidenceNote(
                metric=HOTSPOT_COUNT_15,
                subject=subject,
                path=fn.file,
                kind="complexity_hotspot",
                line=fn.start_line,
                end_line=fn.end_line,
                message=f"{fn.qualname}: CC={fn.cyclomatic_complexity}",
            ),
        )

    imports = measurement.imports
    builder.ok(IMPORT_CYCLE_COUNT, subject, len(imports.cycles))
    for path in imports.cycle_paths:
        _add_evidence(
            builder,
            measurement,
            _EvidenceNote(
                metric=IMPORT_CYCLE_COUNT,
                subject=subject,
                path=path,
                kind="import_cycle",
                line=1,
                message="module participates in a runtime import cycle",
            ),
        )
    if imports.cycle_mass is None:
        builder.gap(
            CYCLE_MASS,
            subject,
            Gap(
                AssessStatus.INSUFFICIENT_EVIDENCE,
                "no internal runtime import edges; cycle_mass ratio undefined",
            ),
        )
    else:
        builder.ok(
            CYCLE_MASS,
            subject,
            imports.cycle_mass,
            numerator=float(imports.cycle_edges),
            denominator=float(imports.internal_edges),
        )


def _emit_anti_gaming(
    builder: ObservationBuffer, subject: str, measurement: SnapshotMeasurement
) -> None:
    anti = measurement.anti_gaming
    builder.ok(TINY_FILES_BELOW_10_NCLOC, subject, len(anti.tiny_files))
    for path in anti.tiny_files:
        _add_evidence(
            builder,
            measurement,
            _EvidenceNote(
                metric=TINY_FILES_BELOW_10_NCLOC,
                subject=subject,
                path=path,
                kind="tiny_file",
                line=1,
                message=f"production file below 10 NCLOC ({measurement.file_nlocs.get(path, 0)})",
            ),
        )
    builder.ok(HARD_SUPPRESSION_COUNT, subject, len(anti.hard_suppressions))
    for hit in anti.hard_suppressions:
        _add_evidence(
            builder,
            measurement,
            _EvidenceNote(
                metric=HARD_SUPPRESSION_COUNT,
                subject=subject,
                path=hit.path,
                kind=hit.kind,
                line=hit.line,
                message="hard lint/coverage suppression comment",
            ),
        )
    builder.ok(DIAGNOSTIC_SUPPRESSION_COUNT, subject, len(anti.diagnostic_suppressions))
    for hit in anti.diagnostic_suppressions:
        _add_evidence(
            builder,
            measurement,
            _EvidenceNote(
                metric=DIAGNOSTIC_SUPPRESSION_COUNT,
                subject=subject,
                path=hit.path,
                kind=hit.kind,
                line=hit.line,
                message="type diagnostic suppression comment",
            ),
        )
    builder.ok(DYNAMIC_EXEC_CALLS, subject, len(anti.dynamic_calls))
    for call in anti.dynamic_calls:
        _add_evidence(
            builder,
            measurement,
            _EvidenceNote(
                metric=DYNAMIC_EXEC_CALLS,
                subject=subject,
                path=call.path,
                kind="dynamic_exec",
                line=call.line,
                message=f"dynamic execution call: {call.name}",
            ),
        )
    builder.ok(FORWARDING_WRAPPER_COUNT, subject, len(anti.forwarding_wrappers))
    for fn in anti.forwarding_wrappers:
        _add_evidence(
            builder,
            measurement,
            _EvidenceNote(
                metric=FORWARDING_WRAPPER_COUNT,
                subject=subject,
                path=fn.file,
                kind="forwarding_wrapper",
                line=fn.start_line,
                end_line=fn.end_line,
                message=f"forwarding wrapper: {fn.qualname}",
            ),
        )
    builder.ok(SCRATCH_PY_FILES, subject, len(anti.scratch_files))
    for path in anti.scratch_files:
        _add_evidence(
            builder,
            measurement,
            _EvidenceNote(
                metric=SCRATCH_PY_FILES,
                subject=subject,
                path=path,
                kind="scratch_file",
                line=1,
                message="scratch Python file outside test suite",
            ),
        )


def emit_checkpoint_observations(
    builder: ObservationBuffer,
    subject: str,
    measurement: SnapshotMeasurement,
    crap_gap: Gap | None,
) -> None:
    """Emit all 20 checkpoint observations and traceable evidence for one step."""
    _emit_crap(builder, subject, measurement, crap_gap)
    _emit_burden_and_duplication(builder, subject, measurement)
    _emit_complexity_and_imports(builder, subject, measurement)
    _emit_anti_gaming(builder, subject, measurement)


def finalize_result(builder: ObservationBuffer) -> AssessResult:
    """Emit trajectory ``problem_*`` means and assemble the final ``AssessResult``."""
    for problem_metric, checkpoint_metric in PROBLEM_METRIC_MAP.items():
        builder.observations.append(
            problem_mean(problem_metric, builder.by_metric(checkpoint_metric), builder.exact)
        )
    items = tuple(builder.observations)
    if any(item.status is AssessStatus.OK for item in items):
        return AssessResult(
            status=AssessStatus.OK,
            observations=items,
            evidence=tuple(builder.evidence),
            exclusions=tuple(builder.exclusions),
            provenance=Provenance(tool_versions={"ast": "python-stdlib"}),
        )
    status = first_status(item.status for item in items)
    reason = next(item.reason for item in items if item.status is status)
    return AssessResult(
        status=status,
        reason=reason,
        observations=items,
        exclusions=tuple(builder.exclusions),
        provenance=Provenance(tool_versions={"ast": "python-stdlib"}),
    )
