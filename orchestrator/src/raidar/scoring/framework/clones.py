"""Shared deterministic Python AST clone-detection primitives.

Standard-library only (no Raidar imports) so both host scorers
(``sustainability@1``) and the isolated ``scb-python-quality`` tool
environment (``code_quality/snapshot_tool/evaluator.py``) execute the exact
same window indexing, maximal extension, overlap filtering, and vector
containment rules.
"""

from __future__ import annotations

import ast
import hashlib
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import TypeGuard

MIN_STATEMENTS = 6

Occurrence = tuple[str, int, int]
Span = tuple[str, int, int]
StatementBlock = tuple[tuple[str, ...], tuple[tuple[int, int], ...]]
BlockLookup = Callable[[str], Sequence[StatementBlock]]


def dump_node(node: ast.AST) -> str:
    """Canonical AST dump without source position attributes."""
    return ast.dump(node, annotate_fields=True, include_attributes=False)


def is_statement_list(value: object, *, min_length: int = 1) -> TypeGuard[list[ast.stmt]]:
    """Return True when ``value`` is a list of at least ``min_length`` AST statements."""
    return (
        isinstance(value, list)
        and len(value) >= min_length
        and all(isinstance(item, ast.stmt) for item in value)
    )


def statement_lists(node: ast.AST, *, min_length: int = 1) -> list[list[ast.stmt]]:
    """Collect every sibling statement list in ``node`` with length >= ``min_length``."""
    result: list[list[ast.stmt]] = []
    for parent in ast.walk(node):
        for _, value in ast.iter_fields(parent):
            if is_statement_list(value, min_length=min_length):
                result.append(value)
    return result


def statement_blocks(tree: ast.AST, *, min_length: int = 1) -> list[StatementBlock]:
    """Return dumped statement strings and ``(lineno, end_lineno)`` pairs for each block."""
    return [
        (
            tuple(dump_node(statement) for statement in statements),
            tuple(
                (statement.lineno, statement.end_lineno or statement.lineno)
                for statement in statements
            ),
        )
        for statements in statement_lists(tree, min_length=min_length)
    ]


def index_block(
    path: str,
    block_id: int,
    dumped: Sequence[str],
    index: dict[bytes, list[Occurrence]],
) -> None:
    """Hash every ``MIN_STATEMENTS`` sliding window of ``dumped`` into ``index``."""
    hashes = [hashlib.sha256(item.encode()).digest() for item in dumped]
    for start in range(len(hashes) - MIN_STATEMENTS + 1):
        key = hashlib.sha256(b"\0".join(hashes[start : start + MIN_STATEMENTS])).digest()
        index.setdefault(key, []).append((path, block_id, start))


def non_overlapping_spans(spans: Iterable[Span]) -> list[Span]:
    """Keep sorted non-overlapping ``(path, start, end)`` spans greedily."""
    chosen: list[Span] = []
    for span in sorted(spans):
        if all(span[0] != old[0] or span[2] < old[1] or old[2] < span[1] for old in chosen):
            chosen.append(span)
    return chosen


def vector_contained(other: tuple[str, ...], vector: tuple[str, ...]) -> bool:
    """Return True when ``vector`` is a strict contiguous subsequence of ``other``."""
    return len(other) > len(vector) and any(
        other[offset : offset + len(vector)] == vector
        for offset in range(len(other) - len(vector) + 1)
    )


class CloneSearch:
    """Extends every repeated six-statement window to its maximal shared AST vector."""

    def __init__(self, blocks_for: BlockLookup) -> None:
        self._blocks_for = blocks_for
        self.candidates: dict[tuple[str, ...], set[Span]] = {}

    def _data(self, path: str, block_id: int) -> StatementBlock:
        return self._blocks_for(path)[block_id]

    def add_window(self, occurrences: Sequence[Occurrence]) -> None:
        repeated: dict[tuple[str, ...], list[Occurrence]] = {}
        for path, block_id, start in occurrences:
            values, _ = self._data(path, block_id)
            repeated.setdefault(values[start : start + MIN_STATEMENTS], []).append(
                (path, block_id, start)
            )
        for records in repeated.values():
            self._extend_pairs(records)

    def _extend_pairs(self, records: Sequence[Occurrence]) -> None:
        """Extend every pair of occurrences of one window, in index order."""
        for first in range(len(records)):
            for second in range(first + 1, len(records)):
                self._extend(records[first], records[second])

    def _extend(self, left: Occurrence, right: Occurrence) -> None:
        left_path, left_block, left_start = left
        right_path, right_block, right_start = right
        left_values, left_spans = self._data(left_path, left_block)
        right_values, right_spans = self._data(right_path, right_block)
        prefix = 0
        while (
            left_start - prefix - 1 >= 0
            and right_start - prefix - 1 >= 0
            and left_values[left_start - prefix - 1] == right_values[right_start - prefix - 1]
        ):
            prefix += 1
        suffix = MIN_STATEMENTS
        while (
            left_start + suffix < len(left_values)
            and right_start + suffix < len(right_values)
            and left_values[left_start + suffix] == right_values[right_start + suffix]
        ):
            suffix += 1
        vector = left_values[left_start - prefix : left_start + suffix]
        left_span = (
            left_path,
            left_spans[left_start - prefix][0],
            left_spans[left_start + suffix - 1][1],
        )
        right_span = (
            right_path,
            right_spans[right_start - prefix][0],
            right_spans[right_start + suffix - 1][1],
        )
        self.candidates.setdefault(vector, set()).update((left_span, right_span))


def search_clone_candidates(
    blocks_for: BlockLookup, index: Mapping[bytes, Sequence[Occurrence]]
) -> dict[tuple[str, ...], set[Span]]:
    """Run ``CloneSearch`` over every indexed window with at least two occurrences."""
    search = CloneSearch(blocks_for)
    for windows in index.values():
        if len(windows) >= 2:
            search.add_window(windows)
    return search.candidates
