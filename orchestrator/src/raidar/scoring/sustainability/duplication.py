"""Deterministic AST clone detection and Scout union-of-spans duplication percentage."""

from __future__ import annotations

import ast
from collections.abc import Mapping, Sequence

from raidar.scoring.framework.clones import (
    MIN_STATEMENTS,
    Occurrence,
    Span,
    StatementBlock,
    index_block,
    non_overlapping_spans,
    search_clone_candidates,
    statement_blocks,
    vector_contained,
)
from raidar.scoring.sustainability.models import ClonePair, CloneSpan, DuplicationSummary


def union_length(intervals: Sequence[tuple[int, int]]) -> int:
    """Count distinct integer line positions covered by inclusive ``(start, end)`` spans."""
    if not intervals:
        return 0
    ordered = sorted(intervals)
    total = 0
    start, end = ordered[0]
    for next_start, next_end in ordered[1:]:
        if next_start > end + 1:
            total += end - start + 1
            start, end = next_start, next_end
        elif next_end > end:
            end = next_end
    return total + end - start + 1


def _add_clipped_span(
    spans_by_path: dict[str, list[tuple[int, int]]],
    population_lines: Mapping[str, int],
    span: CloneSpan,
) -> None:
    limit = population_lines.get(span.path)
    if limit is None:
        return
    start = max(1, span.start)
    end = min(span.end, limit)
    if end >= start:
        spans_by_path.setdefault(span.path, []).append((start, end))


def duplicated_lines(
    population_lines: Mapping[str, int], clones: Sequence[ClonePair]
) -> DuplicationSummary:
    """Compute Scout's ``dup_pct``: union of clipped clone spans divided by total lines."""
    total_lines = sum(population_lines.values())
    if total_lines <= 0:
        return DuplicationSummary(0, 0, None, ())
    spans_by_path: dict[str, list[tuple[int, int]]] = {}
    for pair in clones:
        _add_clipped_span(spans_by_path, population_lines, pair.left)
        _add_clipped_span(spans_by_path, population_lines, pair.right)
    duplicated = 0
    merged_spans: list[CloneSpan] = []
    for path in sorted(spans_by_path):
        intervals = spans_by_path[path]
        duplicated += union_length(intervals)
        merged_spans.extend(_merged_clone_spans(path, intervals))
    return DuplicationSummary(
        duplicated_lines=duplicated,
        total_lines=total_lines,
        dup_pct=duplicated / total_lines,
        clone_spans=tuple(merged_spans),
    )


def _merged_clone_spans(path: str, intervals: Sequence[tuple[int, int]]) -> list[CloneSpan]:
    ordered = sorted(intervals)
    merged: list[CloneSpan] = []
    start, end = ordered[0]
    for next_start, next_end in ordered[1:]:
        if next_start > end + 1:
            merged.append(CloneSpan(path, start, end))
            start, end = next_start, next_end
        elif next_end > end:
            end = next_end
    merged.append(CloneSpan(path, start, end))
    return merged


def _pairs_from_group(spans: Sequence[CloneSpan]) -> list[ClonePair]:
    anchor = spans[0]
    return [ClonePair(anchor, other) for other in spans[1:]]


def _span_covered(span: CloneSpan, covering: Sequence[CloneSpan]) -> bool:
    return any(
        other.path == span.path and other.start <= span.start and other.end >= span.end
        for other in covering
    )


def _is_subsumed(
    vector: tuple[str, ...],
    spans: Sequence[CloneSpan],
    accepted: Sequence[tuple[tuple[str, ...], list[CloneSpan]]],
) -> bool:
    covering = [
        other_span
        for other_vector, other_spans in accepted
        if vector_contained(other_vector, vector)
        for other_span in other_spans
    ]
    return bool(covering) and all(_span_covered(span, covering) for span in spans)


def _maximal_groups(
    candidates: Mapping[tuple[str, ...], set[Span]],
) -> list[tuple[tuple[str, ...], list[CloneSpan]]]:
    accepted = [
        (vector, [CloneSpan(*item) for item in chosen])
        for vector, raw_spans in candidates.items()
        if len(chosen := non_overlapping_spans(raw_spans)) >= 2
    ]
    maximal = [
        (vector, spans) for vector, spans in accepted if not _is_subsumed(vector, spans, accepted)
    ]
    maximal.sort(key=lambda item: (item[0], [(s.path, s.start, s.end) for s in item[1]]))
    return maximal


def detect_clones(trees_by_path: Mapping[str, ast.Module]) -> tuple[ClonePair, ...]:
    """Find maximal repeated sibling sequences of at least six Python AST statements."""
    blocks_by_path: dict[str, list[StatementBlock]] = {}
    index: dict[bytes, list[Occurrence]] = {}
    for path in sorted(trees_by_path):
        blocks = statement_blocks(trees_by_path[path], min_length=MIN_STATEMENTS)
        blocks_by_path[path] = blocks
        for block_id, (dumped, _) in enumerate(blocks):
            index_block(path, block_id, dumped, index)
    candidates = search_clone_candidates(blocks_by_path.__getitem__, index)
    pairs: list[ClonePair] = []
    for _, spans in _maximal_groups(candidates):
        pairs.extend(_pairs_from_group(spans))
    return tuple(pairs)
