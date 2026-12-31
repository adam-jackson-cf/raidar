"""Deterministic Python snapshot measurement for Scout and CQT sustainability metrics."""

from __future__ import annotations

import ast
import hashlib
import io
import math
import re
import tokenize
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from raidar.contract.file_io import load_bytes
from raidar.contract.source_digest import _is_string_statement
from raidar.scoring.framework.inventory import FileRole, Inventory, InventoryFile
from raidar.scoring.framework.validation import line_count
from raidar.scoring.sustainability.crap import DEFAULT_CRAP_THRESHOLD, summarize_crap
from raidar.scoring.sustainability.duplication import detect_clones, duplicated_lines
from raidar.scoring.sustainability.imports import analyze_imports
from raidar.scoring.sustainability.models import (
    AntiGamingSummary,
    BurdenSummary,
    DynamicCallHit,
    FunctionMetric,
    SnapshotMeasurement,
    SuppressionHit,
)

MIN_FILE_NCLOC = 10
HIGH_CC_THRESHOLD = 10
HOTSPOT_CC_THRESHOLD = 15

SCRATCH_FILE_RE = re.compile(r"^(test_|debug_|check_|verify_|tmp_|scratch_).*\.py$|^.*_test\.py$")
HARD_SUPPRESSION_RE = re.compile(
    r"#\s*(noqa|pylint:\s*disable|lizard\s+nocover|pragma:\s*no\s*cover)\b",
    re.IGNORECASE,
)
DIAGNOSTIC_SUPPRESSION_RE = re.compile(r"#\s*type:\s*ignore\b", re.IGNORECASE)
DYNAMIC_EXEC_CALLS = frozenset({"eval", "exec", "compile", "__import__"})
_EXEMPT_WRAPPER_DECORATORS = frozenset({"property", "abstractmethod", "overload"})

_NON_PROD_DIRS = frozenset(
    {
        "test",
        "tests",
        "__tests__",
        "testdata",
        "fixtures",
        "examples",
        "docs",
        "docs_src",
        "benchmark",
        "benchmarks",
        "vendor",
        "node_modules",
        "third_party",
        "generated",
    }
)
_NON_PROD_SUFFIXES = (".d.ts", "_test.go", ".pb.go", ".Designer.cs")
_TEST_EXCLUSION_PREFIXES = ("test_glob:", "test_segment:", "test_basename:conftest.py")

_BRANCH_NODES = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.ExceptHandler,
    ast.With,
    ast.AsyncWith,
    ast.IfExp,
    ast.Assert,
)


def is_production_path(path: str) -> bool:
    """Match Scout ``eligibility.go::IsProductionPath`` non-production path roles."""
    parts = PurePosixPath(path).parts
    if not parts:
        return False
    if parts[0] == ".github":
        return False
    if any(segment in _NON_PROD_DIRS for segment in parts[:-1]):
        return False
    name = parts[-1]
    if name.endswith(_NON_PROD_SUFFIXES):
        return False
    return ".test." not in name and ".spec." not in name


def _iter_own_scope(node: ast.AST) -> list[ast.AST]:
    out: list[ast.AST] = []
    stack = list(ast.iter_child_nodes(node))
    while stack:
        current = stack.pop()
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        out.append(current)
        stack.extend(ast.iter_child_nodes(current))
    return out


def _match_branch_count(node: ast.Match) -> int:
    count = 0
    for case in node.cases:
        is_wildcard = (
            isinstance(case.pattern, ast.MatchAs)
            and case.pattern.pattern is None
            and case.guard is None
        )
        if not is_wildcard:
            count += 1
    return count


def cyclomatic_complexity(node: ast.AST) -> int:
    """Deterministic Python function cyclomatic complexity (CQT ``_ast_cyclomatic_complexity``)."""
    cc = 1
    for child in _iter_own_scope(node):
        if isinstance(child, _BRANCH_NODES):
            cc += 1
        elif isinstance(child, ast.BoolOp):
            cc += max(0, len(child.values) - 1)
        elif isinstance(child, ast.comprehension):
            cc += 1 + len(child.ifs)
        elif isinstance(child, ast.Match):
            cc += _match_branch_count(child)
    return cc


def _is_type_checking_if(node: ast.AST) -> bool:
    if not isinstance(node, ast.If):
        return False
    test = node.test
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    return (
        isinstance(test, ast.Attribute)
        and test.attr == "TYPE_CHECKING"
        and isinstance(test.value, ast.Name)
        and test.value.id == "typing"
    )


def _docstring_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and node.body
            and _is_string_statement(node.body[0])
        ):
            ids.add(id(node.body[0]))
    return ids


def executable_lines(tree: ast.AST) -> frozenset[int]:
    """Deterministic AST executable statement lines, excluding docstrings and TYPE_CHECKING."""
    doc_ids = _docstring_ids(tree)
    lines: set[int] = set()
    stack: list[ast.AST] = [tree]
    while stack:
        node = stack.pop()
        if id(node) in doc_ids:
            continue
        if _is_type_checking_if(node) and isinstance(node, ast.If):
            stack.extend(node.orelse)
            continue
        if isinstance(node, (ast.stmt, ast.ExceptHandler)):
            lines.add(node.lineno)
        stack.extend(ast.iter_child_nodes(node))
    return frozenset(lines)


def _nested_def_spans(node: ast.AST) -> tuple[tuple[int, int], ...]:
    spans: list[tuple[int, int]] = []
    stack = list(ast.iter_child_nodes(node))
    while stack:
        child = stack.pop()
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            spans.append((child.lineno, child.end_lineno or child.lineno))
        else:
            stack.extend(ast.iter_child_nodes(child))
    return tuple(sorted(spans))


def _decorator_name(decorator: ast.expr) -> str:
    if isinstance(decorator, ast.Name):
        return decorator.id
    if isinstance(decorator, ast.Attribute):
        return decorator.attr
    return ""


def _forwarded_call_names(call: ast.Call) -> set[str] | None:
    used: set[str] = set()
    for arg in call.args:
        value = arg.value if isinstance(arg, ast.Starred) else arg
        if not isinstance(value, ast.Name):
            return None
        used.add(value.id)
    for keyword in call.keywords:
        if not isinstance(keyword.value, ast.Name):
            return None
        used.add(keyword.value.id)
    return used


def _wrapper_param_names(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    names = [
        arg.arg
        for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)
        if arg.arg not in ("self", "cls")
    ]
    if node.args.vararg:
        names.append(node.args.vararg.arg)
    if node.args.kwarg:
        names.append(node.args.kwarg.arg)
    return names


def _single_return_call(node: ast.FunctionDef | ast.AsyncFunctionDef) -> ast.Call | None:
    body = list(node.body)
    if body and _is_string_statement(body[0]):
        body = body[1:]
    if len(body) != 1 or not isinstance(body[0], ast.Return):
        return None
    return body[0].value if isinstance(body[0].value, ast.Call) else None


def is_forwarding_wrapper(node: ast.FunctionDef | ast.AsyncFunctionDef, cc: int) -> bool:
    """Detect trivial CC=1 pure pass-through wrappers (CQT ``_is_forwarding_wrapper``)."""
    is_dunder = node.name.startswith("__") and node.name.endswith("__")
    if cc != 1 or is_dunder:
        return False
    if any(_decorator_name(dec) in _EXEMPT_WRAPPER_DECORATORS for dec in node.decorator_list):
        return False
    call = _single_return_call(node)
    if call is None:
        return False
    param_names = _wrapper_param_names(node)
    if not param_names:
        return False
    used = _forwarded_call_names(call)
    return used is not None and set(param_names) == used


def count_suppressions(
    rel_path: str, text: str
) -> tuple[list[SuppressionHit], list[SuppressionHit]]:
    """Find hard and diagnostic suppression comments via Python tokenizer (CQT parity)."""
    hard: list[SuppressionHit] = []
    diagnostic: list[SuppressionHit] = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type != tokenize.COMMENT:
                continue
            _record_suppression(rel_path, tok.start[0], tok.string, hard, diagnostic)
    except (tokenize.TokenError, IndentationError):
        for line_no, line in enumerate(text.splitlines(), start=1):
            _record_suppression(rel_path, line_no, line, hard, diagnostic)
    return hard, diagnostic


def _record_suppression(
    rel_path: str,
    line_no: int,
    comment: str,
    hard: list[SuppressionHit],
    diagnostic: list[SuppressionHit],
) -> None:
    if HARD_SUPPRESSION_RE.search(comment):
        hard.append(SuppressionHit(rel_path, line_no, "hard_suppression"))
    elif DIAGNOSTIC_SUPPRESSION_RE.search(comment):
        diagnostic.append(SuppressionHit(rel_path, line_no, "diagnostic_suppression"))


def _build_function_metric(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    rel_file: str,
    qualname: str,
    source_lines: Sequence[str],
    *,
    is_scratch: bool,
) -> FunctionMetric:
    start = node.lineno
    end = node.end_lineno or start
    body_start = node.body[0].lineno if node.body else start
    cc = cyclomatic_complexity(node)
    params = len(node.args.posonlyargs) + len(node.args.args) + len(node.args.kwonlyargs)
    return FunctionMetric(
        file=rel_file,
        qualname=qualname,
        start_line=start,
        body_start=body_start,
        end_line=end,
        ncloc=sum(
            1
            for line in source_lines[start - 1 : end]
            if (stripped := line.strip()) and not stripped.startswith("#")
        ),
        cyclomatic_complexity=cc,
        params=params,
        nested_spans=_nested_def_spans(node),
        is_scratch=is_scratch,
        is_forwarding_wrapper=is_forwarding_wrapper(node, cc),
    )


def _collect_functions_and_calls(
    tree: ast.Module,
    rel_file: str,
    source_lines: Sequence[str],
    *,
    is_scratch: bool,
) -> tuple[list[FunctionMetric], list[DynamicCallHit]]:
    functions: list[FunctionMetric] = []
    dynamic_calls: list[DynamicCallHit] = []

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if (
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Name)
                and child.func.id in DYNAMIC_EXEC_CALLS
            ):
                dynamic_calls.append(DynamicCallHit(rel_file, child.lineno, child.func.id))
            if isinstance(child, ast.ClassDef):
                next_prefix = f"{prefix}.{child.name}" if prefix else child.name
                visit(child, next_prefix)
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qual = f"{prefix}.{child.name}" if prefix else child.name
                functions.append(
                    _build_function_metric(
                        child, rel_file, qual, source_lines, is_scratch=is_scratch
                    )
                )
                visit(child, qual)
            else:
                visit(child, prefix)

    visit(tree, "")
    return functions, dynamic_calls


def _burden_weights(
    eligible: frozenset[str], functions: Sequence[FunctionMetric]
) -> tuple[float, float]:
    high_weight = 0.0
    total_weight = 0.0
    for fn in functions:
        if fn.is_scratch or fn.file not in eligible:
            continue
        weight = float(fn.cyclomatic_complexity) * math.sqrt(float(fn.ncloc))
        total_weight += weight
        if fn.cyclomatic_complexity > HIGH_CC_THRESHOLD:
            high_weight += weight
    return high_weight, total_weight


def compute_complexity_burden(
    file_nlocs: Mapping[str, int], functions: Sequence[FunctionMetric]
) -> BurdenSummary:
    """Scout ``complex_burden`` and ``burden_density`` over eligible files (``NLOC >= 10``)."""
    eligible = frozenset(path for path, nloc in file_nlocs.items() if nloc >= MIN_FILE_NCLOC)
    eligible_nloc = sum(file_nlocs[path] for path in eligible)
    if not eligible or eligible_nloc <= 0:
        return BurdenSummary(0.0, 0.0, 0, None, None, 0)
    high_weight, total_weight = _burden_weights(eligible, functions)
    complex_burden = (high_weight / total_weight) if total_weight > 0.0 else None
    burden_density = high_weight / float(eligible_nloc)
    return BurdenSummary(
        high_weight=high_weight,
        total_weight=total_weight,
        eligible_nloc=eligible_nloc,
        complex_burden=complex_burden,
        burden_density=burden_density,
        eligible_file_count=len(eligible),
    )


def _is_suite_or_generated(item: InventoryFile) -> bool:
    if item.role in (FileRole.GENERATED, FileRole.IGNORED):
        return True
    return any(rule.startswith(_TEST_EXCLUSION_PREFIXES) for rule in item.matched_rules)


def classify_inventory_python_files(
    inventory: Inventory,
) -> tuple[list[InventoryFile], list[InventoryFile], list[tuple[str, str]]]:
    """Partition inventoried ``.py`` files into production, scratch, and accounted exclusions."""
    production: list[InventoryFile] = []
    scratch: list[InventoryFile] = []
    exclusions: list[tuple[str, str]] = []
    for item in inventory.files:
        if item.extension != ".py":
            if item.role is FileRole.PRODUCTION:
                exclusions.append((item.path, "non_python_source"))
            continue
        if _is_suite_or_generated(item):
            exclusions.append((item.path, f"role:{item.role.value}"))
            continue
        if not is_production_path(item.path):
            exclusions.append((item.path, "non_production_path"))
            continue
        basename = PurePosixPath(item.path).name
        if SCRATCH_FILE_RE.match(basename):
            scratch.append(item)
        else:
            production.append(item)
    return production, scratch, exclusions


_ParsedTrees = tuple[
    dict[str, ast.Module],
    dict[str, str],
    dict[str, str],
    dict[str, int],
    dict[str, str],
]


def parse_snapshot_trees(
    root: Path,
    production_items: Sequence[InventoryFile],
    scratch_items: Sequence[InventoryFile],
) -> _ParsedTrees:
    """Read and parse scanned Python files via ``raidar.contract.file_io.load_bytes``."""
    trees: dict[str, ast.Module] = {}
    texts: dict[str, str] = {}
    digests: dict[str, str] = {}
    line_counts: dict[str, int] = {}
    skipped: dict[str, str] = {}
    for item in (*production_items, *scratch_items):
        data = load_bytes(root / item.path)
        digests[item.path] = item.sha256 or hashlib.sha256(data).hexdigest()
        line_counts[item.path] = line_count(data)
        text = data.decode("utf-8")
        try:
            trees[item.path] = ast.parse(text, filename=item.path)
        except SyntaxError as exc:
            skipped[item.path] = f"SyntaxError: {exc}"
            continue
        texts[item.path] = text
    return trees, texts, digests, line_counts, skipped


@dataclass(frozen=True)
class _FileScan:
    file_nlocs: dict[str, int]
    tiny_files: tuple[str, ...]
    hard_suppressions: tuple[SuppressionHit, ...]
    diagnostic_suppressions: tuple[SuppressionHit, ...]
    functions: tuple[FunctionMetric, ...]
    dynamic_calls: tuple[DynamicCallHit, ...]


def _scan_parsed_files(
    trees: Mapping[str, ast.Module],
    texts: Mapping[str, str],
    scratch_set: frozenset[str],
) -> _FileScan:
    file_nlocs: dict[str, int] = {}
    tiny_files: list[str] = []
    hard_sup: list[SuppressionHit] = []
    diag_sup: list[SuppressionHit] = []
    all_functions: list[FunctionMetric] = []
    dynamic_calls: list[DynamicCallHit] = []
    for path in sorted(trees):
        text = texts[path]
        lines = text.splitlines()
        ncloc = sum(
            1 for line in lines if (stripped := line.strip()) and not stripped.startswith("#")
        )
        is_scratch = path in scratch_set
        if not is_scratch:
            file_nlocs[path] = ncloc
            if ncloc < MIN_FILE_NCLOC and PurePosixPath(path).name != "__init__.py":
                tiny_files.append(path)
        file_hard, file_diag = count_suppressions(path, text)
        hard_sup.extend(file_hard)
        diag_sup.extend(file_diag)
        fns, calls = _collect_functions_and_calls(trees[path], path, lines, is_scratch=is_scratch)
        all_functions.extend(fns)
        dynamic_calls.extend(calls)
    return _FileScan(
        file_nlocs=file_nlocs,
        tiny_files=tuple(sorted(tiny_files)),
        hard_suppressions=tuple(hard_sup),
        diagnostic_suppressions=tuple(diag_sup),
        functions=tuple(all_functions),
        dynamic_calls=tuple(dynamic_calls),
    )


def _eligible_prod_trees(
    trees: Mapping[str, ast.Module],
    prod_set: frozenset[str],
    file_nlocs: Mapping[str, int],
) -> tuple[dict[str, ast.Module], dict[str, ast.Module]]:
    prod_trees = {path: trees[path] for path in sorted(trees) if path in prod_set}
    eligible_trees = {
        path: tree for path, tree in prod_trees.items() if file_nlocs.get(path, 0) >= MIN_FILE_NCLOC
    }
    return prod_trees, eligible_trees


def _prod_complexity_totals(
    prod_fns: Sequence[FunctionMetric],
) -> tuple[int, int, int, tuple[FunctionMetric, ...]]:
    hotspots_15 = tuple(fn for fn in prod_fns if fn.cyclomatic_complexity > HOTSPOT_CC_THRESHOLD)
    prod_max_cc = max((fn.cyclomatic_complexity for fn in prod_fns), default=0)
    excess_15 = sum(max(0, fn.cyclomatic_complexity - 15) for fn in prod_fns)
    excess_10 = sum(max(0, fn.cyclomatic_complexity - 10) for fn in prod_fns)
    return prod_max_cc, excess_15, excess_10, hotspots_15


def _build_anti_gaming(
    scan: _FileScan,
    scratch_files: tuple[str, ...],
) -> AntiGamingSummary:
    return AntiGamingSummary(
        tiny_files=scan.tiny_files,
        hard_suppressions=scan.hard_suppressions,
        diagnostic_suppressions=scan.diagnostic_suppressions,
        dynamic_calls=scan.dynamic_calls,
        forwarding_wrappers=tuple(fn for fn in scan.functions if fn.is_forwarding_wrapper),
        scratch_files=scratch_files,
    )


def _assemble_measurement(
    production_files: tuple[str, ...],
    scratch_files: tuple[str, ...],
    parsed: _ParsedTrees,
    line_hits: Mapping[str, Mapping[int, int]] | None,
    crap_threshold: float,
) -> SnapshotMeasurement:
    trees, texts, digests, line_counts, skipped = parsed
    scan = _scan_parsed_files(trees, texts, frozenset(scratch_files))
    prod_fns = [fn for fn in scan.functions if not fn.is_scratch]
    prod_trees, eligible = _eligible_prod_trees(trees, frozenset(production_files), scan.file_nlocs)
    max_cc, excess_15, excess_10, hotspots = _prod_complexity_totals(prod_fns)
    duplication = duplicated_lines(
        {path: line_counts[path] for path in eligible}, detect_clones(eligible)
    )
    crap = (
        summarize_crap(scan.functions, line_hits, threshold=crap_threshold)
        if line_hits is not None
        else None
    )
    return SnapshotMeasurement(
        production_files=production_files,
        scratch_files=scratch_files,
        file_digests=digests,
        file_line_counts=line_counts,
        file_nlocs=scan.file_nlocs,
        skipped_files=skipped,
        functions=scan.functions,
        prod_max_cc=max_cc,
        excess_cc_sum_15=excess_15,
        excess_cc_sum_10=excess_10,
        hotspot_count_15=len(hotspots),
        hotspots_15=hotspots,
        burden=compute_complexity_burden(scan.file_nlocs, prod_fns),
        duplication=duplication,
        imports=analyze_imports(prod_trees),
        anti_gaming=_build_anti_gaming(scan, scratch_files),
        crap=crap,
    )


def measure_snapshot(
    root: Path,
    inventory: Inventory,
    line_hits: Mapping[str, Mapping[int, int]] | None = None,
    *,
    crap_threshold: float = DEFAULT_CRAP_THRESHOLD,
) -> SnapshotMeasurement:
    """Measure one checkpoint snapshot's complexity, duplication, imports, anti-gaming and CRAP."""
    production_items, scratch_items, _ = classify_inventory_python_files(inventory)
    parsed = parse_snapshot_trees(root, production_items, scratch_items)
    return _assemble_measurement(
        tuple(sorted(item.path for item in production_items)),
        tuple(sorted(item.path for item in scratch_items)),
        parsed,
        line_hits,
        crap_threshold,
    )
