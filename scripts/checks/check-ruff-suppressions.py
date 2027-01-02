#!/usr/bin/env python3
"""Refuse added Ruff suppression comments and configuration entries."""

from __future__ import annotations

import argparse
import io
import re
import subprocess
import sys
import tokenize
import tomllib
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path

from git_inventory import repo_paths, untracked_paths

# Snapshot of RUFF.IGNORES per-file contract; non-catalogue additions remain forbidden.
CATALOGUE_PER_FILE = {
    "**/__init__.py": {"F401", "F403", "D104"},
    "__init__.py": {"F401", "F403", "D104"},
    "test_*.py": {"D", "S101", "PLR2004"},
    "**/tests/**": {"D", "S101", "PLR2004"},
    "conftest.py": {"D"},
    "setup.py": {"D"},
}
ROOT = Path(__file__).resolve().parents[2]
SUPPRESSION = re.compile(r"#\s*(?:ruff:\s*)?noqa\b", re.IGNORECASE)


def _tokens(source: str) -> Iterator[tokenize.TokenInfo]:
    try:
        yield from tokenize.generate_tokens(io.StringIO(source).readline)
    except (tokenize.TokenError, IndentationError):
        # Tokens already emitted retain their lexical identity even in incomplete files.
        return


def _comments(source: str) -> list[tuple[str, int]]:
    return [
        (token.string.strip(), token.start[0])
        for token in _tokens(source)
        if token.type == tokenize.COMMENT and SUPPRESSION.match(token.string)
    ]


def _per_file_entries(patterns: Mapping[str, Sequence[str]]) -> list[tuple[str, str]]:
    return [
        (f"per-file-ignores:{pattern}:{code}", code)
        for pattern, codes in patterns.items()
        for code in codes
    ]


def _config_rule_rows(source: str) -> list[tuple[str, str, int]]:
    rows: list[tuple[str, str, int]] = []
    section = ""
    setting = ""
    for row, line in enumerate(source.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("[") and not stripped.startswith("[["):
            section = stripped.split("]", 1)[0][1:]
            setting = ""
        if "=" in line:
            key = line.split("=", 1)[0].strip().strip("\"'")
            setting = "per-file-ignores" if section.endswith("per-file-ignores") else key
        if setting in {"extend-ignore", "per-file-ignores"}:
            code_part = line.split("#", 1)[0]
            rows.extend(
                (setting, match[1], row)
                for match in re.finditer(r"[\"']([A-Z]+[0-9]*)[\"']", code_part)
            )
    return rows


def _find_entry_row(rows: Sequence[tuple[str, str, int]], identity: str, code: str) -> int:
    setting = identity.split(":", 1)[0]
    for kind, value, row in rows:
        if kind == setting and value == code:
            return row
    return 1


def _config_entries(path: str, source: str) -> list[tuple[str, int]]:
    name = Path(path).name
    if name not in {"pyproject.toml", "ruff.toml", ".ruff.toml"}:
        return []
    document = tomllib.loads(source)
    config = document.get("tool", {}).get("ruff", {}) if name == "pyproject.toml" else document
    entries: list[tuple[str, str]] = []
    for section in (config, config.get("lint", {})):
        entries.extend((f"extend-ignore:{code}", code) for code in section.get("extend-ignore", []))
        entries.extend(_per_file_entries(section.get("per-file-ignores", {})))
    # TOML strings retain their spelling-independent identity in the parsed document.
    # Locate each rule in its setting, including multiline arrays and inline tables.
    rows = _config_rule_rows(source)
    return [(identity, _find_entry_row(rows, identity, code)) for identity, code in entries]


def _file_suppressions(path: str, source: str) -> list[tuple[str, int]]:
    return _comments(source) if path.endswith(".py") else _config_entries(path, source)


def _is_catalogue_per_file(identity: str) -> bool:
    if not identity.startswith("per-file-ignores:"):
        return False
    pattern = identity.split(":", 2)[1]
    code = identity.rsplit(":", 1)[1]
    return code in CATALOGUE_PER_FILE.get(pattern, set())


def added_suppression_findings(
    base: Mapping[str, str], head: Mapping[str, str], changed_paths: Sequence[str]
) -> list[str]:
    """Compare semantic suppression identities, allowing existing and moved entries."""
    findings = []
    for path in sorted(set(changed_paths)):
        if path not in head:
            continue
        previous = Counter(identity for identity, _ in _file_suppressions(path, base.get(path, "")))
        for identity, row in _file_suppressions(path, head[path]):
            if previous[identity]:
                previous[identity] -= 1
            elif not _is_catalogue_per_file(identity):
                findings.append(
                    f"{path}:{row}: RUFF.IGNORES added suppression; "
                    "remove the new suppression and fix the finding"
                )
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-ref", default="origin/main")
    args = parser.parse_args()
    try:
        changed = (
            subprocess.run(
                ["git", "diff", "--name-only", "-z", "--diff-filter=ACMR", args.base_ref, "--"],
                cwd=ROOT,
                capture_output=True,
                check=True,
            )
            .stdout.decode(errors="surrogateescape")
            .split("\0")
        )
        paths = sorted((set(changed) | set(untracked_paths(ROOT))) & set(repo_paths(ROOT)))
        base = {}
        head = {}
        for path in paths:
            if not path.endswith(".py") and Path(path).name not in {
                "pyproject.toml",
                "ruff.toml",
                ".ruff.toml",
            }:
                continue
            head[path] = (ROOT / path).read_text(encoding="utf-8")
            result = subprocess.run(
                ["git", "show", f"{args.base_ref}:{path}"],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            if result.returncode == 0:
                base[path] = result.stdout
        findings = added_suppression_findings(base, head, paths)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"ruff-suppressions: {error}", file=sys.stderr)
        return 2
    for finding in findings:
        print(finding, file=sys.stderr)
    return int(bool(findings))


if __name__ == "__main__":
    sys.exit(main())
