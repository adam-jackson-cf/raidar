"""``sustainability@1``: deterministic Scout and CQT sustainability scorer."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from raidar.scoring.framework.context import AssessContext, StepInputs, statused_result
from raidar.scoring.framework.manifest import ScorerManifest
from raidar.scoring.framework.observations import (
    Gap,
    ObservationBuffer,
    StoreAwaitingScorer,
    step_snapshot_gap,
)
from raidar.scoring.framework.result import AssessResult, AssessStatus
from raidar.scoring.sustainability.coverage_reader import (
    SustainabilityCoverageReader,
    build_line_hits,
)
from raidar.scoring.sustainability.manifest import SUSTAINABILITY
from raidar.scoring.sustainability.observations import (
    emit_checkpoint_observations,
    finalize_result,
    gap_all_checkpoint_metrics,
    record_exclusions,
)
from raidar.scoring.sustainability.snapshot import (
    classify_inventory_python_files,
    measure_snapshot,
    parse_snapshot_trees,
)


@dataclass
class SustainabilityScorer(StoreAwaitingScorer):
    """Deterministic Scout/CQT scorer over per-step snapshots and trusted verifier coverage."""

    @property
    def manifest(self) -> ScorerManifest:
        return SUSTAINABILITY

    def _assess_step(
        self,
        ctx: AssessContext,
        step: StepInputs,
        reader: SustainabilityCoverageReader,
        builder: ObservationBuffer,
    ) -> None:
        inventory = ctx.inventory(step.step) if step.reached else None
        gap = step_snapshot_gap(step, inventory, require_all_python=False)
        if gap is not None or step.snapshot is None or inventory is None:
            resolved = gap or Gap(AssessStatus.UNAVAILABLE, "no stored snapshot")
            gap_all_checkpoint_metrics(builder, step.step, resolved)
            return
        prod_items, scratch_items, extra_exclusions = classify_inventory_python_files(inventory)
        trees, _, _, _, _ = parse_snapshot_trees(step.snapshot, prod_items, scratch_items)
        coverage_result = reader.read_step_coverage(step)
        line_hits: dict[str, dict[int, int]] | None = None
        crap_gap: Gap | None = None
        if isinstance(coverage_result, Gap):
            crap_gap = coverage_result
        else:
            built = build_line_hits(trees, coverage_result)
            if isinstance(built, Gap):
                crap_gap = built
            else:
                line_hits = built
        measurement = measure_snapshot(step.snapshot, inventory, line_hits=line_hits)
        record_exclusions(
            builder, step.step, inventory, extra_exclusions, measurement.skipped_files
        )
        emit_checkpoint_observations(builder, step.step, measurement, crap_gap)

    def assess(self, ctx: AssessContext) -> AssessResult:
        self._missing = []
        if not any(step.reached and step.snapshot is not None for step in ctx.steps):
            return statused_result(
                SUSTAINABILITY, ctx, AssessStatus.UNAVAILABLE, "no stored snapshot to measure"
            )
        reader = SustainabilityCoverageReader(self.store_root)
        builder = ObservationBuffer()
        for step in ctx.steps:
            self._assess_step(ctx, step, reader, builder)
        self._missing = reader.missing
        return finalize_result(builder)


def sustainability_scorer() -> SustainabilityScorer:
    """Registry factory for ``sustainability@1`` without a store."""
    return SustainabilityScorer()


def sustainability_scorer_for_store(store_root: Path) -> SustainabilityScorer:
    """Store-bound factory: reads deferred steps' offline coverage runs from the store."""
    return SustainabilityScorer(store_root=store_root)
