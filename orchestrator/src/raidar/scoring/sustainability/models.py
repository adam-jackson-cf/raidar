"""Typed measurement carriers for the deterministic ``sustainability@1`` scorer."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FunctionMetric:
    """Static complexity and span facts for one Python function or method."""

    file: str
    qualname: str
    start_line: int
    body_start: int
    end_line: int
    ncloc: int
    cyclomatic_complexity: int
    params: int
    nested_spans: tuple[tuple[int, int], ...] = ()
    is_scratch: bool = False
    is_forwarding_wrapper: bool = False


@dataclass(frozen=True)
class CrapFunctionScore:
    """One function's line coverage fraction and Savoia CRAP index."""

    function: FunctionMetric
    coverage: float
    crap: float


@dataclass(frozen=True)
class CrapSummary:
    """Aggregated CRAP metrics over functions with trusted coverage data."""

    crap_load: float | None
    max_crap: float | None
    prod_max_crap: float | None
    n_crap_over_threshold: int | None
    uncovered_cc: float | None
    total_cc: float | None
    uncovered_cc_mass: float | None
    n_functions_with_coverage: int
    n_functions_without_coverage_data: int
    hotspots: tuple[CrapFunctionScore, ...]


@dataclass(frozen=True)
class BurdenSummary:
    """Scout complexity burden and burden density over eligible production files."""

    high_weight: float
    total_weight: float
    eligible_nloc: int
    complex_burden: float | None
    burden_density: float | None
    eligible_file_count: int


@dataclass(frozen=True)
class CloneSpan:
    """An inclusive 1-based line interval in a repository-relative file."""

    path: str
    start: int
    end: int


@dataclass(frozen=True)
class ClonePair:
    """Two matching code blocks reported as a clone pair."""

    left: CloneSpan
    right: CloneSpan


@dataclass(frozen=True)
class DuplicationSummary:
    """Scout union-of-spans duplication metrics over eligible production files."""

    duplicated_lines: int
    total_lines: int
    dup_pct: float | None
    clone_spans: tuple[CloneSpan, ...]


@dataclass(frozen=True)
class ImportGraphSummary:
    """Internal Python module import graph, canonical cycles and Scout cycle mass."""

    edges: tuple[tuple[str, str], ...]
    cycles: tuple[tuple[str, ...], ...]
    cycle_edges: int
    internal_edges: int
    cycle_mass: float | None
    cycle_paths: tuple[str, ...]


@dataclass(frozen=True)
class SuppressionHit:
    """One hard or diagnostic lint/type suppression comment at a file line."""

    path: str
    line: int
    kind: str


@dataclass(frozen=True)
class DynamicCallHit:
    """One call to an opaque dynamic execution builtin (eval/exec/compile/__import__)."""

    path: str
    line: int
    name: str


@dataclass(frozen=True)
class AntiGamingSummary:
    """CQT anti-gaming telemetry for one snapshot."""

    tiny_files: tuple[str, ...]
    hard_suppressions: tuple[SuppressionHit, ...]
    diagnostic_suppressions: tuple[SuppressionHit, ...]
    dynamic_calls: tuple[DynamicCallHit, ...]
    forwarding_wrappers: tuple[FunctionMetric, ...]
    scratch_files: tuple[str, ...]


@dataclass(frozen=True)
class SnapshotMeasurement:
    """Complete deterministic sustainability measurement of one checkpoint snapshot."""

    production_files: tuple[str, ...]
    scratch_files: tuple[str, ...]
    file_digests: dict[str, str]
    file_line_counts: dict[str, int]
    file_nlocs: dict[str, int]
    skipped_files: dict[str, str]
    functions: tuple[FunctionMetric, ...]
    prod_max_cc: int
    excess_cc_sum_15: int
    excess_cc_sum_10: int
    hotspot_count_15: int
    hotspots_15: tuple[FunctionMetric, ...]
    burden: BurdenSummary
    duplication: DuplicationSummary
    imports: ImportGraphSummary
    anti_gaming: AntiGamingSummary
    crap: CrapSummary | None
