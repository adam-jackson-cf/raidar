"""Workspace discovery, sanitized base-commit reads, diff lines, and process seam."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path, PurePosixPath
from typing import Any, Literal

EXCLUDED_DIRS: frozenset[str] = frozenset(
    {
        ".venv",
        "venv",
        ".tox",
        ".nox",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        ".git",
        "node_modules",
        ".raidar",
        ".agents",
        ".claude",
    }
)
ROOT_EXCLUDED_DIRS: frozenset[str] = frozenset({"target", "dist", "build"})
TEST_ROOTS: frozenset[str] = frozenset({"test", "tests", "__tests__"})
VIRTUALENV_MARKER = "pyvenv.cfg"
CRASHED = 126


@dataclass(frozen=True)
class SourceFile:
    """One non-excluded regular Python file in the workspace."""

    path: Path
    relpath: str
    is_test: bool


def is_excluded(relpath: str) -> bool:
    """Whether ``relpath`` lies inside an excluded directory."""
    parts = PurePosixPath(relpath).parts
    if parts and parts[0] in ROOT_EXCLUDED_DIRS:
        return True
    return any(part in EXCLUDED_DIRS or part.endswith(".egg-info") for part in parts)


def is_test_relpath(relpath: str) -> bool:
    """Whether ``relpath`` is a test module or conftest."""
    parts = PurePosixPath(relpath).parts
    name = parts[-1]
    if name == "conftest.py" or name.startswith("test_") or name.endswith("_test.py"):
        return True
    return len(parts) > 1 and parts[0] in TEST_ROOTS


def _is_pruned_dir(path: Path, root: Path) -> bool:
    return (
        path.is_symlink()
        or is_excluded(path.relative_to(root).as_posix())
        or (path / VIRTUALENV_MARKER).is_file()
    )


def discover(root: Path) -> list[SourceFile]:
    """Return every non-excluded regular ``.py`` file under ``root``, sorted."""
    found: list[SourceFile] = []
    for current, dirnames, filenames in os.walk(root):
        base = Path(current)
        dirnames[:] = sorted(name for name in dirnames if not _is_pruned_dir(base / name, root))
        for name in sorted(filenames):
            path = base / name
            if not name.endswith(".py") or path.is_symlink():
                continue
            relpath = path.relative_to(root).as_posix()
            found.append(SourceFile(path, relpath, is_test_relpath(relpath)))
    return found


def read_context() -> dict[str, Any]:
    """Read the stage context JSON pointed to by ``RAIDAR_STAGE_CONTEXT``."""
    raw = os.environ.get("RAIDAR_STAGE_CONTEXT")
    if not raw:
        return {}
    try:
        loaded = json.loads(Path(raw).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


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


def _stage_invocation(
    action: Literal["git-show", "coverage-run", "coverage-json"],
    root: Path,
    ref_spec: str,
    cov_paths: tuple[Path, Path, Path] | None,
) -> tuple[list[str], dict[str, str]]:
    if action == "git-show":
        argv = [
            "git",
            "-c",
            "core.fsmonitor=",
            "-c",
            "core.hooksPath=/dev/null",
            "show",
            ref_spec,
        ]
        return argv, sanitized_git_env()
    assert cov_paths is not None
    rc_file, data_file, json_file = cov_paths
    env = _coverage_env(root, data_file)
    if action == "coverage-run":
        return [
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
        ], env
    return [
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
    ], env


def run_command(
    action: Literal["git-show", "coverage-run", "coverage-json"],
    root: Path,
    *,
    ref_spec: str = "",
    cov_paths: tuple[Path, Path, Path] | None = None,
    timeout_s: float = 30.0,
) -> tuple[int, str, str]:
    """Execute one test-evidence stage action (git show or coverage pytest/json)."""
    argv, env = _stage_invocation(action, root, ref_spec, cov_paths)
    try:
        done = subprocess.run(
            argv,
            cwd=root,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return CRASHED, "", f"{action} timed out after {timeout_s:.0f}s"
    except OSError as exc:
        return CRASHED, "", str(exc)
    if done.returncode < 0:
        return CRASHED, done.stdout, done.stderr
    return done.returncode, done.stdout, done.stderr


def sanitized_git_env() -> dict[str, str]:
    """Git environment ignoring system, global, and hook configuration."""
    names = ("HOME", "LANG", "LC_ALL", "PATH", "TMPDIR")
    kept = {key: os.environ[key] for key in names if key in os.environ}
    return {
        **kept,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_ATTR_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_PAGER": "cat",
        "GIT_EXTERNAL_DIFF": "",
    }


def base_text(root: Path, base: str | None, relpath: str) -> str | None:
    """Return ``relpath``'s UTF-8 content at ``base`` commit, or ``None`` if absent."""
    if not base or not (root / ".git").exists():
        return None
    code, stdout, _stderr = run_command("git-show", root, ref_spec=f"{base}:{relpath}")
    return stdout if code == 0 else None


def changed_lines(old_text: str | None, new_text: str) -> frozenset[int]:
    """Return 1-based line numbers in ``new_text`` added or modified against ``old_text``."""
    old_lines = old_text.splitlines() if old_text is not None else []
    new_lines = new_text.splitlines()
    found: set[int] = set()
    matcher = SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    for tag, _, _, start, end in matcher.get_opcodes():
        if tag in ("replace", "insert"):
            found.update(range(start + 1, end + 1))
    return frozenset(found)


def line_ranges(lines: Sequence[int]) -> str:
    """Format sorted line numbers as compact ranges such as ``12-14,30``."""
    if not lines:
        return ""
    ordered = sorted(set(lines))
    ranges: list[str] = []
    start = prev = ordered[0]
    for number in ordered[1:]:
        if number == prev + 1:
            prev = number
        else:
            ranges.append(f"{start}-{prev}" if start != prev else str(start))
            start = prev = number
    ranges.append(f"{start}-{prev}" if start != prev else str(start))
    return ",".join(ranges)
