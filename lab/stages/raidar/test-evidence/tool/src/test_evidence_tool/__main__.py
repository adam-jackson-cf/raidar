"""CLI entry: ``python -I -B -m test_evidence_tool hollow-tests|changed-lines``."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from .changed_lines import run_changed_lines
from .hollow import run_hollow_tests
from .scope import read_context


def main(argv: Sequence[str] | None = None) -> int:
    """Run the requested test-evidence gate check in the current workspace."""
    parser = argparse.ArgumentParser(prog="test-evidence")
    parser.add_argument("check", choices=("changed-lines", "hollow-tests"))
    args = parser.parse_args(argv)
    context = read_context()
    base = context.get("base")
    base_ref = base if isinstance(base, str) and base else None
    root = Path.cwd()
    if args.check == "hollow-tests":
        return run_hollow_tests(root, base_ref)
    params = context.get("params")
    timeout_val = params.get("test_timeout", 60) if isinstance(params, dict) else 60
    timeout_s = int(timeout_val) if isinstance(timeout_val, int) and timeout_val > 0 else 60
    return run_changed_lines(root, base_ref, test_timeout=timeout_s)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
