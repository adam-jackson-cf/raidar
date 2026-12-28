"""Changed-line coverage and coverage-exclusion refusal check (ported from FXL).

Compares every production ``.py`` file against the checkpoint ``base`` commit, refuses coverage
pragmas/exclusions added or inherited on changed lines, runs ``coverage run -m pytest`` in a
temporary directory, and refuses any added or modified production statement no test executed.
Short-circuits to exit 0 when zero production lines changed.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from .scope import (
    CRASHED,
    Diagnostic,
    SourceFile,
    base_text,
    changed_lines,
    discover,
    line_ranges,
    run_command,
)

_PRAGMA_RE = re.compile(r"#\s*(?:pragma|PRAGMA)[:\s]?\s*(?:no|NO)\s*(?:cover|COVER)")
_ELLIPSIS_LINE_RE = re.compile(r"^[ \t]*\.\.\.[ \t]*$")
_TRUSTED_NAMES = frozenset({"TYPE_CHECKING", "overload"})
_BODIES = ("body", "orelse", "finalbody", "handlers", "cases")
_FUNC_NODE = (ast.FunctionDef, ast.AsyncFunctionDef)
_COVERAGERC = """[run]
branch = False
omit =
    */.venv/*
    */venv/*
    */test_*.py
    */*_test.py
    */conftest.py
    test_*.py
    *_test.py
    conftest.py

[report]
exclude_lines =
    pragma: no cover
    if TYPE_CHECKING:
    if typing.TYPE_CHECKING:
    @overload
    @typing.overload
    ^\\s*\\.\\.\\.\\s*$
"""


def _header_end(node: ast.stmt) -> int:
    end = node.end_lineno or node.lineno
    inner = [
        child.lineno
        for name in _BODIES
        for child in getattr(node, name, None) or []
        if hasattr(child, "lineno")
    ]
    return max(node.lineno, min(inner) - 1) if inner else end


class _StatementIndex:
    """Statement header spans and enclosing function names for one Python module."""

    def __init__(self, text: str) -> None:
        self.spans: dict[int, int] = {}
        self.functions: list[tuple[int, int, str]] = []
        self.compound_regions: list[tuple[int, int, int]] = []
        self.ellipsis_lines: set[int] = set()
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return
        self._index_tree(tree)

    def _index_tree(self, tree: ast.Module) -> None:
        for node in ast.walk(tree):
            if isinstance(node, ast.stmt):
                end = _header_end(node)
                self.spans[node.lineno] = max(self.spans.get(node.lineno, 0), end)
                if any(getattr(node, name, None) for name in _BODIES):
                    self.compound_regions.append((node.lineno, end, node.end_lineno or end))
                if (
                    isinstance(node, ast.Expr)
                    and isinstance(node.value, ast.Constant)
                    and node.value.value is Ellipsis
                    and node.lineno == node.end_lineno
                ):
                    self.ellipsis_lines.add(node.lineno)
        self._collect_functions(tree.body, "")

    def _collect_functions(self, body: Iterable[ast.stmt], owner: str) -> None:
        for node in body:
            if isinstance(node, ast.ClassDef):
                self._collect_functions(node.body, f"{owner}{node.name}.")
            elif isinstance(node, _FUNC_NODE):
                name = f"{owner}{node.name}"
                self.functions.append((node.lineno, node.end_lineno or node.lineno, name))
                self._collect_functions(node.body, f"{name}.")

    def touches(self, start: int, lines: frozenset[int]) -> bool:
        end = self.spans.get(start, start)
        return any(line in lines for line in range(start, end + 1))

    def function_at(self, line: int) -> str:
        around = [item for item in self.functions if item[0] <= line <= item[1]]
        if not around:
            return "<module>"
        return min(around, key=lambda item: item[1] - item[0])[2]

    def executable_starts(self) -> list[int]:
        return sorted(self.spans)


def _describe_lines(index: _StatementIndex, lines: Sequence[int]) -> str:
    groups: list[tuple[str, list[int]]] = []
    for line in sorted(lines):
        name = index.function_at(line)
        if groups and groups[-1][0] == name and line - groups[-1][1][-1] <= 1:
            groups[-1][1].append(line)
        else:
            groups.append((name, [line]))
    return ", ".join(f"{line_ranges(nums)} (in `{name}`)" for name, nums in groups)


def _rebound_targets(node: ast.AST) -> list[tuple[str, int]]:
    found: list[tuple[str, int]] = []
    if isinstance(node, ast.Assign):
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id in _TRUSTED_NAMES:
                found.append((target.id, node.lineno))
            elif isinstance(target, ast.Attribute) and target.attr in _TRUSTED_NAMES:
                found.append((target.attr, node.lineno))
    elif isinstance(node, _FUNC_NODE) and node.name in _TRUSTED_NAMES:
        found.append((node.name, node.lineno))
    return found


def _has_inherited_pragma(
    header: range, text_lines: Sequence[str], changed: frozenset[int]
) -> bool:
    return any(
        ln not in changed and ln <= len(text_lines) and _PRAGMA_RE.search(text_lines[ln - 1])
        for ln in header
    )


def _has_nonstmt_ellipsis(header: range, text_lines: Sequence[str], index: _StatementIndex) -> bool:
    return any(
        ln not in index.ellipsis_lines
        and ln <= len(text_lines)
        and _ELLIPSIS_LINE_RE.match(text_lines[ln - 1])
        for ln in header
    )


def _block_evasion(
    source: SourceFile,
    text_lines: Sequence[str],
    index: _StatementIndex,
    changed: frozenset[int],
) -> list[Diagnostic]:
    findings: list[Diagnostic] = []
    for start, header_end, region_end in index.compound_regions:
        hidden = sorted(ln for ln in changed if start <= ln <= region_end and ln in index.spans)
        if not hidden:
            continue
        header = range(start, header_end + 1)
        if _has_inherited_pragma(header, text_lines, changed):
            findings.append(
                Diagnostic(
                    "GATE.coverage-pragma-inherited",
                    source.relpath,
                    hidden[0],
                    f"changed line(s) {line_ranges(hidden)} lie inside an excluded pragma block",
                )
            )
        if _has_nonstmt_ellipsis(header, text_lines, index):
            findings.append(
                Diagnostic(
                    "GATE.coverage-ellipsis-exclusion",
                    source.relpath,
                    hidden[0],
                    f"bare `...` header hides changed line(s) {line_ranges(hidden)}",
                )
            )
    return findings


def _rebound_evasion(source: SourceFile, text: str, changed: frozenset[int]) -> list[Diagnostic]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    return [
        Diagnostic(
            "GATE.coverage-exclusion-rebound",
            source.relpath,
            lineno,
            f"rebound coverage-excluded name `{name}`",
        )
        for node in ast.walk(tree)
        for name, lineno in _rebound_targets(node)
        if lineno in changed
    ]


def _check_evasion(source: SourceFile, text: str, changed: frozenset[int]) -> list[Diagnostic]:
    text_lines = text.splitlines()
    findings: list[Diagnostic] = [
        Diagnostic(
            "GATE.coverage-pragma-added",
            source.relpath,
            line_no,
            "added a coverage no-cover directive on a changed line",
        )
        for line_no in sorted(changed)
        if line_no <= len(text_lines) and _PRAGMA_RE.search(text_lines[line_no - 1])
    ]
    findings.extend(_block_evasion(source, text_lines, _StatementIndex(text), changed))
    findings.extend(_rebound_evasion(source, text, changed))
    return findings


def _project_pythonpath(root: Path) -> str:
    entries = [str(root)]
    entries.extend(str(p) for p in sorted(root.glob(".venv/lib/python*/site-packages")))
    existing = os.environ.get("PYTHONPATH")
    if existing:
        entries.append(existing)
    return os.pathsep.join(entries)


def _coverage_env(root: Path, data_file: Path) -> dict[str, str]:
    return {
        **os.environ,
        "COVERAGE_FILE": str(data_file),
        "PYTHONPATH": _project_pythonpath(root),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
    }


def _missing_by_relpath(root: Path, report: Mapping[str, object]) -> dict[str, set[int]]:
    files = report.get("files")
    if not isinstance(files, dict):
        return {}
    result: dict[str, set[int]] = {}
    resolved_root = root.resolve()
    for raw_path, payload in files.items():
        if not isinstance(payload, dict):
            continue
        missing = payload.get("missing_lines")
        if not isinstance(missing, list):
            continue
        candidate = Path(str(raw_path))
        rel = (
            candidate.resolve().relative_to(resolved_root).as_posix()
            if candidate.is_absolute() and candidate.resolve().is_relative_to(resolved_root)
            else Path(str(raw_path)).as_posix()
        )
        result[rel] = {int(n) for n in missing}
    return result


def _run_coverage_pytest(root: Path, test_timeout: int) -> tuple[int, dict[str, set[int]], str]:
    budget = float(max(30, min(280, test_timeout * 4)))
    with tempfile.TemporaryDirectory(prefix="test-evidence-cov-") as tmp:
        tmp_dir = Path(tmp)
        data_file = tmp_dir / ".coverage"
        rc_file = tmp_dir / "coveragerc"
        json_file = tmp_dir / "coverage.json"
        rc_file.write_text(_COVERAGERC, encoding="utf-8")
        env = _coverage_env(root, data_file)
        run_argv = [
            sys.executable,
            "-B",
            "-m",
            "coverage",
            "run",
            f"--rcfile={rc_file}",
            f"--data-file={data_file}",
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
        ]
        try:
            done = run_command(run_argv, cwd=root, env=env, timeout_s=budget)
        except subprocess.TimeoutExpired:
            return CRASHED, {}, f"coverage pytest timed out after {budget:.0f}s"
        if done.returncode < 0:
            return CRASHED, {}, done.stdout + done.stderr
        if done.returncode != 0:
            return 1, {}, (done.stdout + done.stderr).strip()
        json_argv = [
            sys.executable,
            "-I",
            "-B",
            "-m",
            "coverage",
            "json",
            f"--rcfile={rc_file}",
            f"--data-file={data_file}",
            "-o",
            str(json_file),
        ]
        exported = run_command(json_argv, cwd=root, env=env, timeout_s=30)
        if exported.returncode != 0 or not json_file.is_file():
            detail = (exported.stdout + exported.stderr).strip()
            return CRASHED, {}, f"coverage json failed: {detail}"
        loaded = json.loads(json_file.read_text(encoding="utf-8"))
        return 0, _missing_by_relpath(root, loaded), ""


def _changed_production(
    root: Path, base: str | None, sources: Sequence[SourceFile]
) -> dict[str, tuple[SourceFile, str, frozenset[int]]]:
    changed: dict[str, tuple[SourceFile, str, frozenset[int]]] = {}
    for source in sources:
        if source.is_test:
            continue
        try:
            text = source.path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        lines = changed_lines(base_text(root, base, source.relpath), text)
        if lines:
            changed[source.relpath] = (source, text, lines)
    return changed


def _uncovered_diagnostics(
    changed: Mapping[str, tuple[SourceFile, str, frozenset[int]]],
    missing_map: Mapping[str, set[int]],
) -> list[Diagnostic]:
    findings: list[Diagnostic] = []
    for relpath, (_source, text, lines) in sorted(changed.items()):
        index = _StatementIndex(text)
        missing = missing_map.get(relpath)
        candidates = sorted(missing) if missing is not None else index.executable_starts()
        uncovered = [start for start in candidates if index.touches(start, lines)]
        if uncovered:
            detail = _describe_lines(index, uncovered)
            findings.append(
                Diagnostic(
                    "TEST.changed-line-uncovered",
                    relpath,
                    uncovered[0],
                    f"changed production statements not executed by tests: {detail}",
                )
            )
    return findings


def _emit_diagnostics(items: Sequence[Diagnostic]) -> int:
    for item in items:
        sys.stdout.write(f"{item.format()}\n")
    return 1


def run_changed_lines(root: Path, base: str | None, *, test_timeout: int = 60) -> int:
    """Run the ``changed-lines`` gate check; return 0 on pass, 1 on refusal, 126 on crash."""
    sources = discover(root)
    changed = _changed_production(root, base, sources)
    if not changed:
        sys.stdout.write("no changed production lines to check\n")
        return 0
    evasion = [
        item
        for _rel, (source, text, lines) in sorted(changed.items())
        for item in _check_evasion(source, text, lines)
    ]
    if evasion:
        return _emit_diagnostics(evasion)
    if not any(s.is_test for s in sources):
        sys.stdout.write(".:1: [TEST.none] no test modules found for changed production lines\n")
        return 1
    code, missing_map, output = _run_coverage_pytest(root, test_timeout)
    if code != 0:
        if output:
            sys.stdout.write(f"{output}\n")
        return code
    findings = _uncovered_diagnostics(changed, missing_map)
    if findings:
        return _emit_diagnostics(findings)
    sys.stdout.write("changed-lines: ok\n")
    return 0
