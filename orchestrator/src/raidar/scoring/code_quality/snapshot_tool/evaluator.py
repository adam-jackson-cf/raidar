"""Evaluator-interpreter token and AST semantics for V/E (runs in the pinned tool env).

Port of the program the SCB fork passes to its evaluator interpreter with
``python -c`` (``metrics/scoring/production_quality.py::_verified_payload`` at
``25069ba``), restructured into functions with identical behaviour:

- the interpreter identity and ``parser_tokenizer_schema_id`` (a digest of
  the implementation, version, cache tag, ``ast``/``tokenize`` sources and the
  probe's tokens and AST), so evidence from a different parser is detectable;
- per-file source lines: every line a non-layout, non-comment token spans;
- clone groups: maximal repeated vectors of at least six sibling statements
  (compared by ``ast.dump`` without positions), with non-overlapping
  occurrences per path.

Only the standard library is used, and nothing from Raidar is imported.
"""

from __future__ import annotations

import ast
import hashlib
import sys
import tokenize
from io import BytesIO
from pathlib import Path
from typing import Any

from raidar.scoring.framework.clones import (
    Occurrence,
    Span,
    StatementBlock,
    dump_node,
    index_block,
    non_overlapping_spans,
    search_clone_candidates,
    statement_blocks,
    vector_contained,
)

from .reader import SourceReader

PROBE = b"x = 1\nif x:\n    y = 'z'\n"
_LAYOUT_TOKENS = frozenset(
    {"ENCODING", "ENDMARKER", "NEWLINE", "NL", "INDENT", "DEDENT", "COMMENT"}
)

StatementData = list[StatementBlock]


class EvaluatorInputError(ValueError):
    """A source file cannot be tokenized or parsed by the evaluator interpreter."""


def digest(path: str, reader: SourceReader) -> str:
    return hashlib.sha256(reader.load_bytes(Path(path))).hexdigest()


def parser_tokenizer_schema_id(reader: SourceReader) -> str:
    tokens = repr(
        [
            (token.type, token.string, token.start, token.end)
            for token in tokenize.tokenize(BytesIO(PROBE).readline)
        ]
    )
    parts = (
        sys.implementation.name,
        sys.version,
        sys.implementation.cache_tag or "",
        digest(ast.__file__, reader),
        digest(tokenize.__file__, reader),
        PROBE.hex(),
        tokens,
        dump_node(ast.parse(PROBE)),
    )
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def interpreter_identity(reader: SourceReader) -> dict[str, str]:
    return {
        "executable": sys.executable,
        "implementation": sys.implementation.name,
        "version": sys.version,
        "cache_tag": sys.implementation.cache_tag or "",
        "executable_sha256": digest(sys.executable, reader),
        "ast_sha256": digest(ast.__file__, reader),
        "tokenize_sha256": digest(tokenize.__file__, reader),
    }


def loc(data: bytes) -> list[int]:
    lines: set[int] = set()
    for token in tokenize.tokenize(BytesIO(data).readline):
        if tokenize.tok_name[token.type] not in _LAYOUT_TOKENS:
            lines.update(range(token.start[0], token.end[0] + 1))
    return sorted(line for line in lines if line > 0)


def index_candidates(path: str, data: bytes, index: dict[bytes, list[Occurrence]]) -> None:
    for list_id, (dumped, _) in enumerate(statement_blocks(ast.parse(data))):
        index_block(path, list_id, dumped, index)


def statement_data(path: str, data: bytes, cache: dict[str, StatementData]) -> StatementData:
    if path not in cache:
        cache[path] = statement_blocks(ast.parse(data))
    return cache[path]


def clone_groups(
    sources: dict[str, bytes], index: dict[bytes, list[Occurrence]]
) -> list[dict[str, Any]]:
    cache: dict[str, StatementData] = {}
    candidates = search_clone_candidates(
        lambda path: statement_data(path, sources[path], cache), index
    )
    accepted: list[tuple[tuple[str, ...], tuple[Span, ...]]] = []
    for vector, spans in candidates.items():
        chosen = non_overlapping_spans(spans)
        if len(chosen) >= 2:
            accepted.append((vector, tuple(chosen)))
    maximal = [
        (vector, occurrences)
        for vector, occurrences in accepted
        if not any(vector_contained(other, vector) for other, _ in accepted)
    ]
    return [
        {"vector": list(vector), "occurrences": [list(item) for item in occurrences]}
        for vector, occurrences in sorted(maximal, key=lambda pair: (pair[0], pair[1]))
    ]


def evaluate(files: list[dict[str, str]], reader: SourceReader) -> dict[str, Any]:
    """The fork's evaluator payload for ``files`` (``{path, bytes}`` with hex bytes)."""
    schema = parser_tokenizer_schema_id(reader)
    rows = []
    sources: dict[str, bytes] = {}
    index: dict[bytes, list[tuple[str, int, int]]] = {}
    for item in files:
        data = bytes.fromhex(item["bytes"])
        try:
            source_lines = loc(data)
            index_candidates(item["path"], data, index)
        except Exception as error:  # any tokenizer or parser failure invalidates evidence
            raise EvaluatorInputError(str(error)) from error
        sources[item["path"]] = data
        rows.append(
            {
                "path": item["path"],
                "hash": hashlib.sha256(data).hexdigest(),
                "source_lines": source_lines,
            }
        )
    return {
        "interpreter": interpreter_identity(reader),
        "parser_tokenizer_probe": PROBE.hex(),
        "parser_tokenizer_schema_id": schema,
        "files": rows,
        "clone_groups": clone_groups(sources, index),
    }
