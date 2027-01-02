#!/usr/bin/env python3
"""Check maintained Python inventory and fail on any finding of the complete strict mypy scan."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

from git_inventory import is_fixture_program, python_paths

ROOT = Path(__file__).resolve().parents[2]


def maintained(path: PurePosixPath) -> bool:
    """Whether a path belongs to the maintained Python inventory."""
    parts = path.parts
    if is_fixture_program(path.as_posix()) or parts[:1] in (("docs",), ("var",)):
        return False
    return any(
        path == root or root in path.parents
        for root in map(
            PurePosixPath,
            ("orchestrator/src", "orchestrator/tests", "contract/src", "scripts"),
        )
    ) or (len(parts) >= 6 and parts[:2] == ("lab", "stages") and parts[4:6] == ("tool", "src"))


def coverage_findings(discovered: Sequence[str], targets: Sequence[str]) -> list[str]:
    """Report each omitted maintained root or package without filesystem access."""
    selected = tuple(map(PurePosixPath, targets))
    return [
        f"{path}: MYPY.package-coverage: maintained root or package is omitted; "
        "add it or an ancestor to tool.mypy.files"
        for path in sorted(set(discovered))
        if maintained(PurePosixPath(path))
        and not any(
            target == PurePosixPath(path) or target in PurePosixPath(path).parents
            for target in selected
        )
    ]


def inventory(root: Path) -> list[str]:
    """Discover maintained roots independently from the configured target list."""
    roots = ("orchestrator/src", "orchestrator/tests", "contract/src", "scripts")
    discovered: set[str] = set()
    for path in python_paths(root):
        parts = PurePosixPath(path).parts
        source = next((prefix for prefix in roots if path.startswith(f"{prefix}/")), None)
        if len(parts) >= 7 and parts[:2] == ("lab", "stages") and parts[4:6] == ("tool", "src"):
            source = "/".join(parts[:6])
        if source is not None:
            discovered.add(source)
            if parts[-1] == "__init__.py":
                discovered.add(PurePosixPath(path).parent.as_posix())
    return sorted(discovered)


def _validated_root(raw: Path) -> Path:
    if "\x00" in str(raw):
        raise ValueError("root path must not contain NUL bytes")
    root = raw.resolve(strict=True)
    if not root.is_dir():
        raise ValueError(f"root is not a directory: {root}")
    return root


def _validated_config(raw: Path | None, root: Path) -> Path:
    candidate = raw if raw is not None else root / "orchestrator/pyproject.toml"
    if "\x00" in str(candidate):
        raise ValueError("config path must not contain NUL bytes")
    config = candidate.resolve(strict=True)
    if not config.is_file() or config.suffix != ".toml" or config.name.startswith("-"):
        raise ValueError(f"invalid mypy config file: {config}")
    return config


def _validated_targets(root: Path, config: Path, raw_files: object) -> list[str]:
    if not isinstance(raw_files, list) or not all(isinstance(p, str) and p for p in raw_files):
        raise ValueError("tool.mypy.files must be a list of non-empty strings")
    targets: list[str] = []
    for entry in raw_files:
        if "\x00" in entry:
            raise ValueError(f"mypy target contains NUL byte: {entry!r}")
        relative = Path(os.path.abspath(config.parent / entry)).relative_to(root)
        posix = relative.as_posix()
        if ".." in relative.parts or posix.startswith("-"):
            raise ValueError(f"invalid mypy target path: {posix!r}")
        targets.append(posix)
    return targets


def _resolve_scan_inputs(argv: Sequence[str] | None = None) -> tuple[Path, Path, list[str]]:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--no-incremental", action="store_true")
    args = parser.parse_args(argv)
    root = _validated_root(args.root)
    config = _validated_config(args.config, root)
    settings = tomllib.loads(config.read_text())["tool"]["mypy"]
    targets = _validated_targets(root, config, settings["files"])
    return root, config, targets


def main() -> int:
    try:
        root, config, targets = _resolve_scan_inputs()
        no_incremental = bool(os.environ.get("CI")) or "--no-incremental" in sys.argv[1:]
        findings = coverage_findings(inventory(root), targets)
        if findings:
            print("\n".join(findings), file=sys.stderr)
            return 1
        # A declared root can be absent; independently discovered roots must still be covered.
        existing_targets = [path for path in targets if (root / path).exists()]
        mypy_args = [
            sys.executable,
            "-m",
            "mypy",
            "--config-file",
            str(config),
            "--no-pretty",
            "--no-color-output",
        ]
        if no_incremental:
            mypy_args.append("--no-incremental")
        mypy_args.extend(["--", *existing_targets])
        scan = subprocess.run(
            mypy_args,
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        if scan.stderr:
            print(scan.stderr, file=sys.stderr, end="")
        if scan.returncode not in (0, 1):
            raise ValueError(f"mypy scan failed ({scan.returncode}): {scan.stderr or scan.stdout}")
        if scan.returncode:
            print(scan.stdout, end="")
        return scan.returncode
    except (OSError, ValueError, KeyError) as exc:
        print(f"mypy-check: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
