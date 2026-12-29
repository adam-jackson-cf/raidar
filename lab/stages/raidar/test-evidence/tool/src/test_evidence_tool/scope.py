"""Workspace discovery, sanitized base-commit reads, diff lines, and process seam."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path, PurePosixPath
from typing import Any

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


def finding_line(code: str, relpath: str, line: int, message: str) -> str:
    """Format one blocking finding reported by a test-evidence check."""
    return f"{relpath}:{line}: [{code}] {message}"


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


def run_command(
    argv: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    timeout_s: float,
) -> tuple[int, str, str]:
    """Run one stage-tool subprocess and map timeouts, OSErrors, or signals to ``CRASHED``."""
    try:
        done = subprocess.run(
            list(argv),
            cwd=cwd,
            env=dict(env),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return CRASHED, "", f"command timed out after {timeout_s:.0f}s"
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
    argv = [
        "git",
        "-c",
        "core.fsmonitor=",
        "-c",
        "core.hooksPath=/dev/null",
        "show",
        f"{base}:{relpath}",
    ]
    code, stdout, _stderr = run_command(argv, cwd=root, env=sanitized_git_env(), timeout_s=30)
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
