"""``raidar analyze``: paired arm comparisons over executed jobs (plan WS-J).

Reads one or more job directories of a locked experiment and the Assessment
store, and writes ``analysis.json`` (the machine-readable report the review
surface projects) and ``analysis.md`` (the summary for the gate packet) to
``--output``. Jobs and the store are only read; the output directory must lie
outside both.

The verdict thresholds (``min_pairs``, ``max_exclusion_fraction``, ``alpha``,
``min_effects``) come from the lock's ``analysis`` section. A command-line option
overrides the pinned value and the report labels it as an override; a lock
that predates pinned thresholds falls back to the documented defaults and the
report says it is not pinned. The report also lists every value that differs
from its default. Jobs executed with ``max_checkpoints``
or ``agent_override`` are refused unless ``--allow-dev-jobs`` labels the
report as a development job.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, TypedDict, Unpack

import click

from raidar.contract.references import RegistryReferenceError
from raidar.evaluation.analysis.load import LoadRequest, load_inputs
from raidar.evaluation.analysis.markdown import render_markdown
from raidar.evaluation.analysis.report import (
    REPORT_KIND,
    AnalysisReport,
    analyse,
    problem_range_audit,
    render_range_audit_markdown,
)
from raidar.evaluation.analysis.sources import AnalysisInputError
from raidar.evaluation.analysis.thresholds import settings_from_lock
from raidar.scoring.catalog.builtin import default_scorer_registry
from raidar.scoring.catalog.outcomes import outcome_metric
from raidar_contract.canonical import pretty_canonical_json_bytes

REPORT_JSON = "analysis.json"
REPORT_MARKDOWN = "analysis.md"
RANGE_AUDIT_JSON = "range-audit.json"
RANGE_AUDIT_MARKDOWN = "range-audit.md"


def register(main: click.Group) -> None:
    main.add_command(analyze)
    main.add_command(range_audit)


def _min_effects(assignments: tuple[str, ...]) -> dict[str, float]:
    effects: dict[str, float] = {}
    for assignment in assignments:
        name, separator, raw = assignment.partition("=")
        if not separator:
            raise click.BadParameter(f"expected METRIC=DELTA, got {assignment!r}")
        try:
            outcome_metric(name)
            effects[name] = float(raw)
        except ValueError as exc:
            raise click.BadParameter(str(exc)) from exc
    return effects


def _check_output(output: Path, protected: list[Path]) -> None:
    resolved = output.resolve()
    for path in protected:
        if resolved.is_relative_to(path.resolve()):
            raise click.UsageError(f"--output must lie outside {path} (analysis never writes runs)")


def _echo_pooling(report: AnalysisReport) -> None:
    pooling = report.pooling
    if pooling is None:
        return
    if pooling.unmeasured:
        unmeasured = ", ".join(pooling.unmeasured)
        click.echo(
            f"warning: records integrity unmeasured (pre-epoch jobs): {unmeasured}", err=True
        )
    for finding in pooling.findings:
        click.echo(f"warning: pooling override {finding.field}: {finding.message}", err=True)


class _AnalyzeOptions(TypedDict):
    jobs: tuple[Path, ...]
    store: Path
    output: Path
    lock_path: Path | None
    assessment_config: Path | None
    min_pairs: int | None
    max_exclusion_fraction: float | None
    max_exclusion_difference: float | None
    alpha: float | None
    bootstrap_samples: int
    exact_state_limit: int | None
    min_effects: tuple[str, ...]
    equivalence_margins: tuple[str, ...]
    allow_dev_jobs: bool
    pool_overrides: tuple[str, ...]


@click.command()
@click.argument(
    "jobs", nargs=-1, required=True, type=click.Path(exists=True, file_okay=False, path_type=Path)
)
@click.option(
    "--store",
    required=True,
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    help="Assessment store the jobs were rescored into.",
)
@click.option(
    "--output",
    required=True,
    type=click.Path(file_okay=False, path_type=Path),
    help="Directory for analysis.json and analysis.md (outside the jobs and the store).",
)
@click.option(
    "--lock",
    "lock_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Experiment lock (default: the lock next to job.json's experiment_file).",
)
@click.option(
    "--assessment-config",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Rescore config used for the Assessments (default: the lock's assessment settings).",
)
@click.option(
    "--min-pairs",
    type=click.IntRange(min=2),
    help="Override the lock's minimum pairs (fewer gives 'insufficient'); labelled in "
    "the report as a post-hoc override.",
)
@click.option(
    "--max-exclusion-fraction",
    type=click.FloatRange(0.0, 1.0),
    help="Override the lock's excluded share of planned pairs above which a verdict is "
    "'insufficient'; labelled as an override.",
)
@click.option(
    "--max-exclusion-difference",
    type=click.FloatRange(0.0, 1.0),
    help="Override the lock's pre-registered largest difference between the arms' exclusion "
    "rates, above which a verdict is refused; labelled as an override.",
)
@click.option(
    "--alpha",
    type=click.FloatRange(0.0, 1.0, min_open=True, max_open=True),
    help="Override the lock's significance level for the exact verdict tests (McNemar for "
    "binary outcomes, sign-flip otherwise); labelled as an override.",
)
@click.option(
    "--bootstrap-samples",
    type=click.IntRange(min=100),
    default=10_000,
    show_default=True,
    help="Resamples for bootstrap CIs (used from 10 pairs on; seeded by analysis.seed).",
)
@click.option(
    "--exact-state-limit",
    type=click.IntRange(min=1),
    help="Execution safety limit on the exact sign-flip enumeration (distinct partial sums); "
    "above it a verdict is refused as not computable, never approximated.",
)
@click.option(
    "--min-effect",
    "min_effects",
    multiple=True,
    metavar="METRIC=DELTA",
    help="Override the lock's smallest effect of interest for one metric in the "
    "sample-size projection (repeatable); labelled as an override.",
)
@click.option(
    "--equivalence-margin",
    "equivalence_margins",
    multiple=True,
    metavar="METRIC=DELTA",
    help="Override the lock's TOST equivalence margin for one metric (repeatable); "
    "labelled as an override.",
)
@click.option(
    "--allow-dev-jobs",
    is_flag=True,
    help="Analyse jobs executed with max_checkpoints or agent_override, labelled as a "
    "development job (not arm evidence).",
)
@click.option(
    "--pool-override",
    "pool_overrides",
    multiple=True,
    metavar="FIELD",
    help="Lift one pooling refusal between jobs (repeatable; recorded in the report). "
    "A records-manifest violation is never overridable.",
)
def analyze(**options: Unpack[_AnalyzeOptions]) -> None:
    """Paired deltas, CIs, curves and verdicts for every arm against the baseline."""
    output = options["output"]
    _check_output(output, [*options["jobs"], options["store"]])
    effects = _min_effects(options["min_effects"])
    margins = _min_effects(options["equivalence_margins"])
    request = LoadRequest(
        job_dirs=options["jobs"],
        store_root=options["store"],
        registry=default_scorer_registry(),
        lock_path=options["lock_path"],
        assessment_config=options["assessment_config"],
        allow_dev_jobs=options["allow_dev_jobs"],
        pool_overrides=options["pool_overrides"],
    )
    try:
        inputs, lock = load_inputs(request)
        settings = settings_from_lock(
            {**lock["spec"]["analysis"], **lock.get("analysis", {})},
            overrides={
                "min_pairs": options["min_pairs"],
                "max_exclusion_fraction": options["max_exclusion_fraction"],
                "max_exclusion_difference": options["max_exclusion_difference"],
                "alpha": options["alpha"],
                "min_effects": effects,
                "equivalence_margins": margins,
            },
            bootstrap_samples=options["bootstrap_samples"],
            exact_state_limit=options["exact_state_limit"],
        )
        report = analyse(inputs, settings)
    except (AnalysisInputError, RegistryReferenceError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    output.mkdir(parents=True, exist_ok=True)
    payload = report.model_dump(mode="json")
    for optional in ("errata", "solvable"):
        # A lock without problem errata or solvable sets writes the report without the key.
        if payload.get(optional) is None:
            payload.pop(optional, None)
    (output / REPORT_JSON).write_bytes(pretty_canonical_json_bytes(payload))
    (output / REPORT_MARKDOWN).write_text(render_markdown(report))
    if report.dev_job is not None:
        click.echo(f"warning: development job, not arm evidence: {report.dev_job.note}", err=True)
    if not report.settings.pinned_by_lock:
        click.echo("warning: the lock does not pin verdict thresholds; defaults used", err=True)
    if report.settings.overridden:
        overridden = ", ".join(report.settings.overridden)
        click.echo(f"warning: lock-pinned thresholds overridden: {overridden}", err=True)
    if report.settings.changed_from_defaults:
        changed = ", ".join(report.settings.changed_from_defaults)
        click.echo(f"warning: verdict settings changed from defaults: {changed}", err=True)
    _echo_pooling(report)
    for comparison in report.comparisons:
        primary = comparison.primary
        click.echo(
            f"{comparison.treatment} vs {comparison.baseline}: primary {primary.metric} "
            f"{primary.verdict.value} ({primary.verdict_reason})"
        )
        raw = comparison.primary_raw
        if raw is not None:
            click.echo(f"  raw {raw.metric} beside it: {raw.verdict.value} ({raw.verdict_reason})")
    click.echo(f"wrote {output / REPORT_JSON} and {output / REPORT_MARKDOWN}")


def _read_analysis_report(path: Path) -> dict[str, Any]:
    target = path / REPORT_JSON if path.is_dir() else path
    if not target.is_file():
        raise click.ClickException(f"analysis report not found: {target}")
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise click.ClickException(f"cannot read analysis report {target}: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("kind") != REPORT_KIND:
        raise click.ClickException(f"{target} is not a {REPORT_KIND}")
    return payload


@click.command("range-audit")
@click.argument("reports", nargs=-1, required=True, type=click.Path(exists=True, path_type=Path))
@click.option(
    "--output",
    type=click.Path(file_okay=False, path_type=Path),
    help="Optional directory to write range-audit.json and range-audit.md.",
)
@click.option("--json", "as_json", is_flag=True, help="Print canonical JSON instead of Markdown.")
def range_audit(reports: tuple[Path, ...], output: Path | None, as_json: bool) -> None:
    """Audit which problems sit in the 10%–90% discriminating solve-rate band across reports."""
    loaded = [_read_analysis_report(path) for path in reports]
    rows = problem_range_audit(loaded)
    payload = {
        "kind": "raidar-range-audit",
        "reports": [str(path) for path in reports],
        "problems": [row.model_dump(mode="json") for row in rows],
    }
    markdown = render_range_audit_markdown(rows)
    if output is not None:
        output.mkdir(parents=True, exist_ok=True)
        (output / RANGE_AUDIT_JSON).write_bytes(pretty_canonical_json_bytes(payload))
        (output / RANGE_AUDIT_MARKDOWN).write_text(markdown, encoding="utf-8")
    if as_json:
        click.echo(pretty_canonical_json_bytes(payload).decode("utf-8"), nl=False)
    else:
        click.echo(markdown, nl=False)
