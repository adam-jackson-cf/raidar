"""Savoia and Evans CRAP index matching Scout (``crap.go``) and CQT (``metrics.py``)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal

from raidar.scoring.sustainability.models import CrapFunctionScore, CrapSummary, FunctionMetric

DEFAULT_CRAP_THRESHOLD = 30.0


def compute_crap(cc: int, coverage: float) -> float:
    """Compute Savoia and Evans' change-risk score: ``CC^2 * (1 - cov)^3 + CC``."""
    clamped = max(0.0, min(1.0, coverage))
    complexity = Decimal(cc)
    uncovered = Decimal(1) - Decimal(str(clamped))
    return float(complexity * complexity * (uncovered**3) + complexity)


def _inside_any(line: int, spans: Sequence[tuple[int, int]]) -> bool:
    return any(start <= line <= end for start, end in spans)


def function_coverage(
    line_hits: Mapping[int, int],
    start_line: int,
    end_line: int,
    excluded_spans: Sequence[tuple[int, int]] = (),
) -> float | None:
    """Fraction of instrumented lines hit within ``[start_line, end_line]``.

    Returns ``None`` when no instrumented line lies in the span (never imputed as 0).
    """
    instrumented = 0
    covered = 0
    for line, hits in line_hits.items():
        if line < start_line or line > end_line or _inside_any(line, excluded_spans):
            continue
        instrumented += 1
        if hits > 0:
            covered += 1
    if instrumented == 0:
        return None
    return covered / instrumented


def _score_functions(
    functions: Sequence[FunctionMetric],
    line_hits: Mapping[str, Mapping[int, int]],
) -> tuple[list[CrapFunctionScore], int]:
    scored: list[CrapFunctionScore] = []
    without_data = 0
    for fn in functions:
        hits = line_hits.get(fn.file)
        if hits is None:
            without_data += 1
            continue
        cov = function_coverage(hits, fn.body_start, fn.end_line, fn.nested_spans)
        if cov is None:
            without_data += 1
            continue
        scored.append(CrapFunctionScore(fn, cov, compute_crap(fn.cyclomatic_complexity, cov)))
    return scored, without_data


def _empty_crap_summary(
    max_crap: float | None,
    with_coverage: int,
    without_data: int,
) -> CrapSummary:
    return CrapSummary(
        crap_load=None,
        max_crap=max_crap,
        prod_max_crap=None,
        n_crap_over_threshold=None,
        uncovered_cc=None,
        total_cc=None,
        uncovered_cc_mass=None,
        n_functions_with_coverage=with_coverage,
        n_functions_without_coverage_data=without_data,
        hotspots=(),
    )


def _prod_crap_summary(
    prod_scores: Sequence[CrapFunctionScore],
    max_crap: float | None,
    with_coverage: int,
    without_data: int,
    threshold: float,
) -> CrapSummary:
    hotspots = tuple(item for item in prod_scores if item.crap > threshold)
    total_cc = float(sum(item.function.cyclomatic_complexity for item in prod_scores))
    uncovered_cc = sum(
        item.function.cyclomatic_complexity * (1.0 - item.coverage) for item in prod_scores
    )
    return CrapSummary(
        crap_load=sum(item.crap for item in hotspots),
        max_crap=max_crap,
        prod_max_crap=max(item.crap for item in prod_scores),
        n_crap_over_threshold=len(hotspots),
        uncovered_cc=uncovered_cc,
        total_cc=total_cc,
        uncovered_cc_mass=uncovered_cc / total_cc,
        n_functions_with_coverage=with_coverage,
        n_functions_without_coverage_data=without_data,
        hotspots=hotspots,
    )


def summarize_crap(
    functions: Sequence[FunctionMetric],
    line_hits: Mapping[str, Mapping[int, int]],
    threshold: float = DEFAULT_CRAP_THRESHOLD,
) -> CrapSummary:
    """Summarize CRAP over functions that have coverage data (unmeasured never imputed as 0)."""
    all_scores, without_data = _score_functions(functions, line_hits)
    max_crap = max((item.crap for item in all_scores), default=None)
    prod_scores = [item for item in all_scores if not item.function.is_scratch]
    if not prod_scores:
        return _empty_crap_summary(max_crap, len(all_scores), without_data)
    return _prod_crap_summary(prod_scores, max_crap, len(all_scores), without_data, threshold)
