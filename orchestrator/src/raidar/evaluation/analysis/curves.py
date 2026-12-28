"""Per-checkpoint curves with ``1 - alpha`` bands, per arm and as paired deltas (F10).

Bands are 95% at the default alpha.

Eight checkpoints are not eight samples: each point's band is computed across
trials (attempts) at that checkpoint, never across checkpoints. Only
execution-valid trials contribute; a checkpoint whose value is a
statused gap (for example not reached, or ineligible) leaves that point's
``n`` and is counted in ``missing``.

Two views are drawn for correctness (memo §10.1): ``solved`` (continue view,
each checkpoint as graded) and ``strict_solved`` (strict view, solved only
inside the reached prefix).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Literal

from raidar.evaluation.analysis.effects import IntervalOut, Settings, Slot, interval_out
from raidar.evaluation.analysis.outcomes import AnalysisModel, TrialOutcome
from raidar.evaluation.analysis.stats import seed_for, summarise, summarise_binary
from raidar.scoring.catalog.outcomes import (
    CHECKPOINT_SERIES,
    SOLVED,
    SOLVED_SOLVABLE,
    STRICT_SOLVED,
    SeriesDef,
)
from raidar.scoring.framework.manifest import Direction

_BINARY_SERIES = frozenset({SOLVED, STRICT_SOLVED, SOLVED_SOLVABLE})


class Band(AnalysisModel):
    n: int
    missing: int
    mean: float | None
    ci: IntervalOut | None


class CurvePoint(AnalysisModel):
    index: int
    step: str
    baseline: Band
    treatment: Band
    delta: Band


class Curve(AnalysisModel):
    series: str
    label: str
    view: str
    direction: Direction
    problem: str
    points: tuple[CurvePoint, ...]


def _band(values: Sequence[float], missing: int, seed: int, settings: Settings) -> Band:
    summary = summarise(
        values,
        seed=seed,
        bootstrap_samples=settings.bootstrap_samples,
        confidence=1.0 - settings.alpha,
    )
    return Band(n=summary.n, missing=missing, mean=summary.mean, ci=interval_out(summary.interval))


def _arm_band(
    outcomes: Sequence[TrialOutcome], series: str, index: int, seed: int, settings: Settings
) -> Band:
    points = [outcome.point(series, index) for outcome in outcomes]
    values = [point.value for point in points if point.value is not None]
    missing = len(points) - len(values)
    if series in _BINARY_SERIES:
        summary = summarise_binary(values, confidence=1.0 - settings.alpha)
        return Band(
            n=summary.n, missing=missing, mean=summary.mean, ci=interval_out(summary.interval)
        )
    return _band(values, missing, seed, settings)


def _delta_band(
    paired: Sequence[tuple[TrialOutcome, TrialOutcome]],
    series: str,
    index: int,
    seed: int,
    settings: Settings,
) -> Band:
    deltas: list[float] = []
    for baseline, treatment in paired:
        left, right = baseline.point(series, index), treatment.point(series, index)
        if left.value is not None and right.value is not None:
            deltas.append(right.value - left.value)
    return _band(deltas, len(paired) - len(deltas), seed, settings)


def _valid(outcomes: Sequence[TrialOutcome | None]) -> list[TrialOutcome]:
    return [outcome for outcome in outcomes if outcome is not None and not outcome.infra_error]


def series_curve(
    definition: SeriesDef,
    problem: str,
    slots: Sequence[Slot],
    settings: Settings,
    *,
    label: str,
) -> Curve:
    baseline = _valid([slot.baseline for slot in slots])
    treatment = _valid([slot.treatment for slot in slots])
    paired = [
        (slot.baseline, slot.treatment)
        for slot in slots
        if slot.baseline is not None
        and slot.treatment is not None
        and not (slot.baseline.infra_error or slot.treatment.infra_error)
    ]
    steps = next((o.steps for o in (*baseline, *treatment)), ())
    points = []
    for index, step in enumerate(steps):
        key = f"{label}:{problem}:{definition.id}:{index}"
        points.append(
            CurvePoint(
                index=index,
                step=step,
                baseline=_arm_band(
                    baseline, definition.id, index, seed_for(settings.seed, key + ":b"), settings
                ),
                treatment=_arm_band(
                    treatment, definition.id, index, seed_for(settings.seed, key + ":t"), settings
                ),
                delta=_delta_band(
                    paired, definition.id, index, seed_for(settings.seed, key + ":d"), settings
                ),
            )
        )
    return Curve(
        series=definition.id,
        label=definition.label,
        view=definition.view.value,
        direction=definition.direction,
        problem=problem,
        points=tuple(points),
    )


def problem_curves(
    problem: str, slots: Sequence[Slot], settings: Settings, *, label: str
) -> tuple[Curve, ...]:
    return tuple(
        series_curve(definition, problem, slots, settings, label=label)
        for definition in CHECKPOINT_SERIES
    )


DISCRIMINATION_LOW = 0.10
DISCRIMINATION_HIGH = 0.90
DISCRIMINATION_MIN_TRIALS = 5

StepClass = Literal["discriminating", "ceiling", "wall", "underpowered", "unmeasured"]
ProblemFlag = Literal["ceiling", "wall", "underpowered"]


class CheckpointDiscrimination(AnalysisModel):
    step: str
    n: int
    solved: int
    rate: float | None
    classification: StepClass


class ProblemDiscrimination(AnalysisModel):
    arm: str
    problem: str
    basis: Literal["solved_solvable", "solved"]
    checkpoints: int
    measured: int
    discriminating: int
    ceiling: int
    wall: int
    underpowered: int
    share: float | None
    """Share of measured checkpoints strictly between 10% and 90% solve rate."""
    flag: ProblemFlag | None
    steps: tuple[CheckpointDiscrimination, ...]


def _classify_step(step: str, values: Sequence[float]) -> CheckpointDiscrimination:
    n = len(values)
    if n == 0:
        return CheckpointDiscrimination(
            step=step, n=0, solved=0, rate=None, classification="unmeasured"
        )
    solved = sum(1 for v in values if v >= 0.5)
    rate = solved / n
    if n < DISCRIMINATION_MIN_TRIALS:
        status: StepClass = "underpowered"
    elif rate >= DISCRIMINATION_HIGH:
        status = "ceiling"
    elif rate <= DISCRIMINATION_LOW:
        status = "wall"
    else:
        status = "discriminating"
    return CheckpointDiscrimination(step=step, n=n, solved=solved, rate=rate, classification=status)


def _basis(outcomes: Sequence[TrialOutcome]) -> Literal["solved_solvable", "solved"]:
    has_solvable = any(
        point.value is not None
        for outcome in outcomes
        for point in outcome.series.get(SOLVED_SOLVABLE, ())
    )
    return "solved_solvable" if has_solvable else "solved"


def _problem_flag(
    measured: int, discriminating: int, ceiling: int, wall: int, underpowered: int
) -> ProblemFlag | None:
    if measured == 0 or discriminating > 0:
        return None
    if underpowered == measured:
        return "underpowered"
    if ceiling > 0 and wall == 0:
        return "ceiling"
    if wall > 0 and ceiling == 0:
        return "wall"
    return "ceiling" if ceiling >= wall else "wall"


def _step_values(group: Sequence[TrialOutcome], series_id: str, index: int) -> list[float]:
    return [
        point.value
        for outcome in group
        if (point := outcome.point(series_id, index)).value is not None
    ]


def _group_discrimination(
    arm: str, problem: str, group: Sequence[TrialOutcome]
) -> ProblemDiscrimination:
    basis = _basis(group)
    series_id = SOLVED_SOLVABLE if basis == "solved_solvable" else SOLVED
    steps = group[0].steps
    step_rows = tuple(
        _classify_step(step, _step_values(group, series_id, index))
        for index, step in enumerate(steps)
    )
    counts = dict.fromkeys(("unmeasured", "discriminating", "ceiling", "wall", "underpowered"), 0)
    for row in step_rows:
        counts[row.classification] += 1
    measured = len(step_rows) - counts["unmeasured"]
    powered = measured - counts["underpowered"]
    share = counts["discriminating"] / powered if powered > 0 else None
    flag = _problem_flag(
        measured,
        counts["discriminating"],
        counts["ceiling"],
        counts["wall"],
        counts["underpowered"],
    )
    return ProblemDiscrimination(
        arm=arm,
        problem=problem,
        basis=basis,
        checkpoints=len(steps),
        measured=measured,
        discriminating=counts["discriminating"],
        ceiling=counts["ceiling"],
        wall=counts["wall"],
        underpowered=counts["underpowered"],
        share=share,
        flag=flag,
        steps=step_rows,
    )


def problem_discrimination(
    outcomes: Sequence[TrialOutcome],
) -> tuple[ProblemDiscrimination, ...]:
    """Per ``(arm, problem)`` checkpoint discrimination over valid trials."""
    grouped: dict[tuple[str, str], list[TrialOutcome]] = {}
    for outcome in outcomes:
        if outcome.infra_error or not outcome.steps:
            continue
        grouped.setdefault((outcome.arm, outcome.problem), []).append(outcome)
    return tuple(
        _group_discrimination(arm, problem, group)
        for (arm, problem), group in sorted(grouped.items())
    )


def render_discrimination_markdown(rows: Sequence[ProblemDiscrimination]) -> list[str]:
    """Markdown table of per-problem, per-arm checkpoint discrimination."""
    if not rows:
        return []
    header = (
        "Arm",
        "Problem",
        "Basis",
        "Checkpoints (10%–90%)",
        "Ceiling (≥90%)",
        "Wall (≤10%)",
        "Flag",
    )
    lines = [
        "## Checkpoint discrimination (10%–90%)",
        "",
        "Share of checkpoints with ≥5 valid trials whose solve rate sits strictly between 10% and "
        "90%; flags identify ceiling or wall problems (suppressed below 5 trials).",
        "",
        "| " + " | ".join(header) + " |",
        "|" + "---|" * len(header),
    ]
    for row in rows:
        powered = row.measured - row.underpowered
        share_text = (
            f"{row.share:.0%} ({row.discriminating}/{powered})"
            if row.share is not None
            else f"— ({row.underpowered} underpowered)"
        )
        lines.append(
            "| "
            + " | ".join(
                (
                    row.arm,
                    row.problem,
                    f"`{row.basis}`",
                    share_text,
                    str(row.ceiling),
                    str(row.wall),
                    f"**{row.flag}**" if row.flag else "—",
                )
            )
            + " |"
        )
    lines.append("")
    return lines


RangeAuditStatus = Literal["discriminating", "ceiling", "wall", "underpowered"]


class ProblemRangeAudit(AnalysisModel):
    problem: str
    observations: int
    discriminating_checkpoints: int
    ceiling_checkpoints: int
    wall_checkpoints: int
    underpowered_checkpoints: int
    min_rate: float | None
    max_rate: float | None
    discriminating_share: float | None
    status: RangeAuditStatus


def _range_status(discriminating: int, ceiling: int, wall: int) -> RangeAuditStatus:
    if discriminating > 0:
        return "discriminating"
    if ceiling == 0 and wall == 0:
        return "underpowered"
    return "ceiling" if ceiling >= wall else "wall"


def _powered_rates(group: Sequence[ProblemDiscrimination]) -> list[float]:
    return [
        step.rate
        for row in group
        for step in row.steps
        if step.rate is not None and step.classification != "underpowered"
    ]


def _audit_problem(problem: str, group: Sequence[ProblemDiscrimination]) -> ProblemRangeAudit:
    discriminating = sum(row.discriminating for row in group)
    ceiling = sum(row.ceiling for row in group)
    wall = sum(row.wall for row in group)
    underpowered = sum(row.underpowered for row in group)
    rates = _powered_rates(group)
    powered = discriminating + ceiling + wall
    return ProblemRangeAudit(
        problem=problem,
        observations=len(group),
        discriminating_checkpoints=discriminating,
        ceiling_checkpoints=ceiling,
        wall_checkpoints=wall,
        underpowered_checkpoints=underpowered,
        min_rate=min(rates) if rates else None,
        max_rate=max(rates) if rates else None,
        discriminating_share=discriminating / powered if powered > 0 else None,
        status=_range_status(discriminating, ceiling, wall),
    )


def problem_range_audit(reports: Sequence[Mapping[str, Any]]) -> tuple[ProblemRangeAudit, ...]:
    """Aggregate checkpoint discrimination across one or more analysis reports per problem."""
    grouped: dict[str, list[ProblemDiscrimination]] = {}
    for report in reports:
        raw_rows = report.get("discrimination") or ()
        for item in raw_rows:
            row = ProblemDiscrimination.model_validate(item)
            grouped.setdefault(row.problem, []).append(row)
    return tuple(_audit_problem(problem, group) for problem, group in sorted(grouped.items()))


def render_range_audit_markdown(rows: Sequence[ProblemRangeAudit]) -> str:
    """Markdown table summarising each problem's 10%–90% operating-range status."""
    lines = ["# Problem operating-range audit (10%–90%)", ""]
    if not rows:
        lines.append("No checkpoint discrimination rows found in the supplied reports.")
        return "\n".join(lines) + "\n"
    header = (
        "Problem",
        "Observations",
        "In range (10%–90%)",
        "Min–Max rate",
        "Ceiling",
        "Wall",
        "Underpowered",
        "Status",
    )
    lines.extend(["| " + " | ".join(header) + " |", "|" + "---|" * len(header)])
    for row in rows:
        powered = row.discriminating_checkpoints + row.ceiling_checkpoints + row.wall_checkpoints
        share_text = (
            f"{row.discriminating_share:.0%} ({row.discriminating_checkpoints}/{powered})"
            if row.discriminating_share is not None
            else "—"
        )
        rate_text = (
            f"{row.min_rate:.0%}–{row.max_rate:.0%}"
            if row.min_rate is not None and row.max_rate is not None
            else "—"
        )
        lines.append(
            "| "
            + " | ".join(
                (
                    row.problem,
                    str(row.observations),
                    share_text,
                    rate_text,
                    str(row.ceiling_checkpoints),
                    str(row.wall_checkpoints),
                    str(row.underpowered_checkpoints),
                    f"**{row.status}**",
                )
            )
            + " |"
        )
    return "\n".join(lines) + "\n"
