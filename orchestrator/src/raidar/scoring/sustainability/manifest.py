"""Manifest of ``sustainability@1``: deterministic Scout and CQT sustainability metrics."""

from __future__ import annotations

from raidar.scoring.framework.manifest import (
    Direction,
    EvidenceInput,
    MetricLevel,
    MetricSpec,
    MetricType,
    NativeMetricBuilder,
    ScorerManifest,
)
from raidar.subject.environment.python.pack_definition import ToolExecution

_SNAPSHOT_ONLY = (EvidenceInput.SNAPSHOT_CURRENT,)
_SNAPSHOT_AND_ORACLE = (EvidenceInput.SNAPSHOT_CURRENT, EvidenceInput.ORACLE_CASES)

CRAP_LOAD = "crap_load"
MAX_CRAP = "max_crap"
PROD_MAX_CRAP = "prod_max_crap"
N_CRAP_OVER_THRESHOLD = "n_crap_over_threshold"
UNCOVERED_CC_MASS = "uncovered_cc_mass"

COMPLEX_BURDEN = "complex_burden"
BURDEN_DENSITY = "burden_density"
PROD_MAX_CC = "prod_max_cc"
EXCESS_CC_SUM_15 = "excess_cc_sum_15"
EXCESS_CC_SUM_10 = "excess_cc_sum_10"
HOTSPOT_COUNT_15 = "hotspot_count_15"
DUP_PCT = "dup_pct"
IMPORT_CYCLE_COUNT = "import_cycle_count"
CYCLE_MASS = "cycle_mass"

TINY_FILES_BELOW_10_NCLOC = "tiny_files_below_10_ncloc"
HARD_SUPPRESSION_COUNT = "hard_suppression_count"
DIAGNOSTIC_SUPPRESSION_COUNT = "diagnostic_suppression_count"
DYNAMIC_EXEC_CALLS = "dynamic_exec_calls"
FORWARDING_WRAPPER_COUNT = "forwarding_wrapper_count"
SCRATCH_PY_FILES = "scratch_py_files"

CRAP_METRIC_IDS = (
    CRAP_LOAD,
    MAX_CRAP,
    PROD_MAX_CRAP,
    N_CRAP_OVER_THRESHOLD,
    UNCOVERED_CC_MASS,
)

_RATIO_METRICS = frozenset({UNCOVERED_CC_MASS, COMPLEX_BURDEN, DUP_PCT, CYCLE_MASS})


_CP_ORACLE = NativeMetricBuilder(
    MetricLevel.CHECKPOINT, Direction.LOWER_BETTER, _SNAPSHOT_AND_ORACLE
)
_CP_SNAP = NativeMetricBuilder(MetricLevel.CHECKPOINT, Direction.LOWER_BETTER, _SNAPSHOT_ONLY)

CHECKPOINT_METRICS: tuple[MetricSpec, ...] = (
    _CP_ORACLE.metric(
        CRAP_LOAD,
        "Sum of CRAP (CC^2 * (1 - cov)^3 + CC) over production functions with CRAP > 30.0.",
        MetricType.REAL,
        unit="crap",
    ),
    _CP_ORACLE.metric(
        MAX_CRAP,
        "Maximum CRAP across all scanned Python functions with trusted verifier coverage.",
        MetricType.REAL,
        unit="crap",
    ),
    _CP_ORACLE.metric(
        PROD_MAX_CRAP,
        "Maximum CRAP across production Python functions with trusted verifier coverage.",
        MetricType.REAL,
        unit="crap",
    ),
    _CP_ORACLE.metric(
        N_CRAP_OVER_THRESHOLD,
        "Count of production Python functions with CRAP > 30.0.",
        MetricType.COUNT,
        unit="functions",
    ),
    _CP_ORACLE.metric(
        UNCOVERED_CC_MASS,
        "Share of cyclomatic complexity left uncovered: sum(CC * (1 - cov)) / sum(CC).",
        MetricType.RATIO,
    ),
    _CP_SNAP.metric(
        COMPLEX_BURDEN,
        "Scout complexity burden: high-CC (CC > 10) CC*sqrt(NLOC) share over eligible files.",
        MetricType.RATIO,
    ),
    _CP_SNAP.metric(
        BURDEN_DENSITY,
        "Scout burden density: high-CC (CC > 10) CC*sqrt(NLOC) sum per eligible file NLOC.",
        MetricType.REAL,
    ),
    _CP_SNAP.metric(
        PROD_MAX_CC,
        "Maximum cyclomatic complexity among production Python functions.",
        MetricType.COUNT,
    ),
    _CP_SNAP.metric(
        EXCESS_CC_SUM_15,
        "Sum of max(0, CC - 15) across production Python functions.",
        MetricType.COUNT,
    ),
    _CP_SNAP.metric(
        EXCESS_CC_SUM_10,
        "Sum of max(0, CC - 10) across production Python functions.",
        MetricType.COUNT,
    ),
    _CP_SNAP.metric(
        HOTSPOT_COUNT_15,
        "Count of production Python functions with cyclomatic complexity > 15.",
        MetricType.COUNT,
        unit="functions",
    ),
    _CP_SNAP.metric(
        DUP_PCT,
        "Duplicated line share (union of clone spans / total lines) over eligible files.",
        MetricType.RATIO,
    ),
    _CP_SNAP.metric(
        IMPORT_CYCLE_COUNT,
        "Count of canonical elementary runtime import cycles among production Python modules.",
        MetricType.COUNT,
        unit="cycles",
    ),
    _CP_SNAP.metric(
        CYCLE_MASS,
        "Scout import cycle mass: internal runtime import edges in multi-node SCCs / total edges.",
        MetricType.RATIO,
    ),
    _CP_SNAP.metric(
        TINY_FILES_BELOW_10_NCLOC,
        "Production Python files (excluding __init__.py and scratch files) with NLOC < 10.",
        MetricType.COUNT,
        unit="files",
    ),
    _CP_SNAP.metric(
        HARD_SUPPRESSION_COUNT,
        "Comment tokens suppressing lint or coverage checks (noqa, pylint disable, pragma).",
        MetricType.COUNT,
        unit="comments",
    ),
    _CP_SNAP.metric(
        DIAGNOSTIC_SUPPRESSION_COUNT,
        "Comment tokens suppressing type diagnostics (# type: ignore).",
        MetricType.COUNT,
        unit="comments",
    ),
    _CP_SNAP.metric(
        DYNAMIC_EXEC_CALLS,
        "AST calls to eval, exec, compile, or __import__ in scanned Python files.",
        MetricType.COUNT,
        unit="calls",
    ),
    _CP_SNAP.metric(
        FORWARDING_WRAPPER_COUNT,
        "Trivial CC=1 pass-through wrapper functions forwarding all parameters directly.",
        MetricType.COUNT,
        unit="functions",
    ),
    _CP_SNAP.metric(
        SCRATCH_PY_FILES,
        "Root/non-suite scratch Python files matching CQT scratch filename patterns.",
        MetricType.COUNT,
        unit="files",
    ),
)

CHECKPOINT_METRIC_IDS: tuple[str, ...] = tuple(spec.id for spec in CHECKPOINT_METRICS)
PROBLEM_METRIC_MAP: dict[str, str] = {f"problem_{spec.id}": spec.id for spec in CHECKPOINT_METRICS}

PROBLEM_METRICS: tuple[MetricSpec, ...] = tuple(
    NativeMetricBuilder(MetricLevel.TRAJECTORY, Direction.LOWER_BETTER, spec.inputs).metric(
        f"problem_{spec.id}",
        f"Problem-level mean of {spec.id} over planned checkpoints.",
        MetricType.RATIO if spec.id in _RATIO_METRICS else MetricType.REAL,
        unit=spec.unit,
    )
    for spec in CHECKPOINT_METRICS
)

SUSTAINABILITY = ScorerManifest(
    id="sustainability",
    version="1",
    description=(
        "Deterministic Scout and CQT sustainability metrics per checkpoint and trajectory: "
        "verifier-coverage CRAP (unmeasured when coverage is absent, never imputed as zero), "
        "complexity burden and density, AST duplication share, runtime import cycles and "
        "anti-gaming signals."
    ),
    runtimes=("python",),
    evidence_required=_SNAPSHOT_AND_ORACLE,
    tools=(),
    execution=ToolExecution.HOST_PARSE,
    metrics=(*CHECKPOINT_METRICS, *PROBLEM_METRICS),
)

__all__ = [
    "BURDEN_DENSITY",
    "CHECKPOINT_METRICS",
    "CHECKPOINT_METRIC_IDS",
    "COMPLEX_BURDEN",
    "CRAP_LOAD",
    "CRAP_METRIC_IDS",
    "CYCLE_MASS",
    "DIAGNOSTIC_SUPPRESSION_COUNT",
    "DUP_PCT",
    "DYNAMIC_EXEC_CALLS",
    "EXCESS_CC_SUM_10",
    "EXCESS_CC_SUM_15",
    "FORWARDING_WRAPPER_COUNT",
    "HARD_SUPPRESSION_COUNT",
    "HOTSPOT_COUNT_15",
    "IMPORT_CYCLE_COUNT",
    "MAX_CRAP",
    "N_CRAP_OVER_THRESHOLD",
    "PROBLEM_METRICS",
    "PROBLEM_METRIC_MAP",
    "PROD_MAX_CC",
    "PROD_MAX_CRAP",
    "SCRATCH_PY_FILES",
    "SUSTAINABILITY",
    "TINY_FILES_BELOW_10_NCLOC",
    "UNCOVERED_CC_MASS",
]
