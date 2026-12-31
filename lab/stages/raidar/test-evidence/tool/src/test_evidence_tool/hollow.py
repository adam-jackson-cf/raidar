"""AST-based hollow-test refusal check (ported from FXL ``hollow-tests``).

Inspects newly added or modified test functions and test files against the base commit and
refuses tests that prove nothing: missing assertions, delegating-only tests, constant/literal
tautologies, existence-only assertions, swallowed assertions, unconditional skips/xfails, and
pytest runner hooks.
"""

from __future__ import annotations

import ast
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from .hollow_ast import (
    FUNC_NODE,
    FnContext,
    attr_leaf,
    check_assert_stmt,
    check_unittest_call,
    has_direct_assertion,
    is_skip_decorator,
    local_constants,
    root_name,
    swallowed_findings,
)
from .scope import SourceFile, base_text, discover

_RUNNER_HOOKS = frozenset(
    {
        "pytest_runtest_makereport",
        "pytest_collection_modifyitems",
        "pytest_report_teststatus",
        "pytest_runtest_setup",
        "pytest_runtest_call",
        "pytest_runtest_teardown",
    }
)


def _is_fixture(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for dec in node.decorator_list:
        target = dec.func if isinstance(dec, ast.Call) else dec
        if attr_leaf(target) == "fixture":
            return True
    return False


def _strip_docstring(body: Sequence[ast.stmt]) -> list[ast.stmt]:
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        return list(body[1:])
    return list(body)


def _iter_test_functions(
    tree: ast.Module,
) -> list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef, tuple[ast.expr, ...]]]:
    found: list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef, tuple[ast.expr, ...]]] = []
    for node in tree.body:
        if isinstance(node, FUNC_NODE) and node.name.startswith("test") and not _is_fixture(node):
            found.append((node.name, node, ()))
        elif isinstance(node, ast.ClassDef):
            class_decs = tuple(node.decorator_list)
            found.extend(
                (f"{node.name}.{member.name}", member, class_decs)
                for member in node.body
                if isinstance(member, FUNC_NODE)
                and member.name.startswith("test")
                and not _is_fixture(member)
            )
    return found


def _parse_module(text: str) -> ast.Module | None:
    try:
        return ast.parse(text)
    except SyntaxError:
        return None


def _imported_names(tree: ast.Module) -> frozenset[str]:
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            names.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.update(alias.asname or alias.name for alias in node.names if alias.name != "*")
    return frozenset(names)


def _module_assigned(tree: ast.Module) -> frozenset[str]:
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (*FUNC_NODE, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
    return frozenset(names)


def _asserting_helpers(tree: ast.Module) -> frozenset[str]:
    return frozenset(
        node.name
        for node in ast.walk(tree)
        if isinstance(node, FUNC_NODE)
        and not node.name.startswith("test")
        and has_direct_assertion(node)
    )


def _calls_helper(fn: ast.AST, helpers: frozenset[str]) -> bool:
    return any(
        isinstance(node, ast.Call) and attr_leaf(node.func) in helpers for node in ast.walk(fn)
    )


def _is_delegating_only(body: Sequence[ast.stmt]) -> bool:
    if not body:
        return False
    return all(
        isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Call)
        and (attr_leaf(stmt.value.func) or "").startswith("test")
        for stmt in body
    )


def _is_skip_call(stmt: ast.stmt) -> bool:
    if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
        return False
    func = stmt.value.func
    leaf, root = attr_leaf(func), root_name(func)
    return (root == "pytest" and leaf in ("skip", "xfail")) or (
        root == "self" and leaf == "skipTest"
    )


def _fn_calls(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[tuple[int, int], ...]:
    positions = [
        (node.lineno, node.col_offset)
        for stmt in fn.body
        for node in ast.walk(stmt)
        if isinstance(node, ast.Call)
    ]
    return tuple(sorted(positions))


def _fn_locals(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str]:
    names = {arg.arg for arg in fn.args.args}
    names.update(
        node.id
        for node in ast.walk(fn)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
    )
    return frozenset(names)


@dataclass(frozen=True)
class _ModuleContext:
    relpath: str
    imported: frozenset[str]
    shadowed: frozenset[str]
    helpers: frozenset[str]


def _skip_findings(
    relpath: str,
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    class_decs: tuple[ast.expr, ...],
    body: Sequence[ast.stmt],
) -> list[str]:
    findings = [
        f"{relpath}:{dec.lineno}: [TESTQ.skipped] skip or xfail decorator added"
        for dec in (*class_decs, *fn.decorator_list)
        if is_skip_decorator(dec)
    ]
    findings.extend(
        f"{relpath}:{stmt.lineno}: [TESTQ.skipped] unconditional skip/xfail call"
        for stmt in body
        if _is_skip_call(stmt)
    )
    return findings


def _assertion_findings(ctx: FnContext, fn: ast.AST) -> list[str]:
    findings: list[str] = []
    for node in ast.walk(fn):
        if isinstance(node, ast.Assert):
            findings.extend(check_assert_stmt(ctx, node))
        elif isinstance(node, ast.Call):
            findings.extend(check_unittest_call(ctx, node))
    return findings


def _check_test_function(
    mod: _ModuleContext,
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    class_decs: tuple[ast.expr, ...],
) -> list[str]:
    body = _strip_docstring(fn.body)
    findings = _skip_findings(mod.relpath, fn, class_decs, body)
    if _is_delegating_only(body):
        findings.append(f"{mod.relpath}:{fn.lineno}: [TESTQ.delegating-test] delegating-only test")
        return findings
    if not has_direct_assertion(fn) and not _calls_helper(fn, mod.helpers):
        findings.append(
            f"{mod.relpath}:{fn.lineno}: [TESTQ.no-assertion] `{fn.name}` has no assert"
        )
        return findings
    findings.extend(swallowed_findings(mod.relpath, fn))
    const_names, const_values = local_constants(fn, mod.shadowed)
    local_names = _fn_locals(fn)
    ctx = FnContext(
        relpath=mod.relpath,
        imported=mod.imported,
        local=local_names,
        const_names=const_names,
        const_values=const_values,
        shadowed=mod.shadowed | local_names,
        calls=_fn_calls(fn),
    )
    findings.extend(_assertion_findings(ctx, fn))
    return findings


def _node_runner_hooks(node: ast.AST) -> list[tuple[str, int]]:
    if isinstance(node, FUNC_NODE) and node.name in _RUNNER_HOOKS:
        return [(f"def:{node.name}", node.lineno)]
    if isinstance(node, ast.Assign):
        return [
            ("assign:pytest_plugins", node.lineno)
            for target in node.targets
            if isinstance(target, ast.Name) and target.id == "pytest_plugins"
        ]
    if isinstance(node, ast.Call):
        leaf = attr_leaf(node.func)
        if leaf in ("register", "set_blocked") and "pluginmanager" in ast.dump(node.func):
            return [(f"call:{leaf}", node.lineno)]
    return []


def _runner_hook_keys(tree: ast.Module) -> list[tuple[str, int]]:
    return [item for node in ast.walk(tree) for item in _node_runner_hooks(node)]


def _test_snapshot(
    fn: ast.FunctionDef | ast.AsyncFunctionDef, class_decs: tuple[ast.expr, ...]
) -> tuple[str, ...]:
    return tuple(ast.dump(node, include_attributes=False) for node in (fn, *class_decs))


def _base_snapshots(
    old_text: str | None,
) -> tuple[dict[str, tuple[str, ...]], set[str]]:
    old_tree = _parse_module(old_text) if old_text is not None else None
    if old_tree is None:
        return {}, set()
    old_fns = {
        name: _test_snapshot(node, class_decs)
        for name, node, class_decs in _iter_test_functions(old_tree)
    }
    old_hooks = {key for key, _ in _runner_hook_keys(old_tree)}
    return old_fns, old_hooks


def _check_test_file(source: SourceFile, old_text: str | None) -> list[str]:
    try:
        tree = _parse_module(source.path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return []
    if tree is None:
        return []
    old_fns, old_hooks = _base_snapshots(old_text)
    imported = _imported_names(tree)
    mod = _ModuleContext(
        relpath=source.relpath,
        imported=imported,
        shadowed=_module_assigned(tree) | imported,
        helpers=_asserting_helpers(tree),
    )
    findings = [
        f"{source.relpath}:{line}: [TESTQ.runner-hook] added pytest runner hook ({key})"
        for key, line in _runner_hook_keys(tree)
        if key not in old_hooks
    ]
    for name, fn, class_decs in _iter_test_functions(tree):
        if old_fns.get(name) != _test_snapshot(fn, class_decs):
            findings.extend(_check_test_function(mod, fn, class_decs))
    return findings


def check_hollow_tests(root: Path, base: str | None) -> list[str]:
    """Return every hollow-test finding across new or changed test files under ``root``."""
    return [
        item
        for source in discover(root)
        if source.is_test
        for item in _check_test_file(source, base_text(root, base, source.relpath))
    ]


def _emit(diagnostics: Iterable[str]) -> None:
    for item in diagnostics:
        sys.stdout.write(f"{item}\n")


def run_hollow_tests(root: Path, base: str | None) -> int:
    """Run the ``hollow-tests`` gate check; return 0 on pass and 1 on refusal."""
    findings = check_hollow_tests(root, base)
    if not findings:
        sys.stdout.write("hollow-tests: ok\n")
        return 0
    _emit(findings)
    return 1
