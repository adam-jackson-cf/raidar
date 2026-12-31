#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

usage() {
    echo "Usage: $0 --prepare-only | --tier commit | --tier ci [--skip-audit]" >&2
    exit 2
}

export UV_CACHE_DIR="${UV_CACHE_DIR:-$PWD/.cache/uv}"
export REPO_UV_CACHE_DIR="${REPO_UV_CACHE_DIR:-$UV_CACHE_DIR}"
skip_audit=0
case "${1:-}" in
    --prepare-only)
        [[ $# == 1 ]] || usage
        uv sync --project orchestrator --all-extras --locked
        npm ci --no-audit --no-fund
        if [[ -f review-surface/package-lock.json ]]; then
            npm ci --prefix review-surface --no-audit --no-fund
        fi
        make --no-print-directory pack-tool-provision TOOL=scb-python-quality

        # The native catalog slow test creates this evaluator project and locks it.
        # Warm the index metadata with the same pins and uv invocation.
        uv run --project orchestrator --no-sync python - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory

from raidar.design.problem.native import stage_catalog

with TemporaryDirectory(prefix="raidar-ci-evaluator-") as temp:
    root = Path(temp)
    problem = root / "adder"
    problem.mkdir()
    (problem / "config.yaml").write_text("test_dependencies: [pyyaml==6.0.2]\n")
    stage_catalog(problem, root / "catalog")
PY

        # Warm the wheel build backend and base-runtime PyPI metadata so the
        # offline wheel-packaging slow test can build and install without network.
        wheel_warm_dir=$(mktemp -d "${TMPDIR:-/tmp}/raidar-ci-wheel-warm.XXXXXX")
        trap 'rm -rf "$wheel_warm_dir"' EXIT
        uv build orchestrator --wheel --out-dir "$wheel_warm_dir/dist"
        uv venv "$wheel_warm_dir/venv" --python orchestrator/.venv/bin/python
        uv pip install --python "$wheel_warm_dir/venv/bin/python" "$wheel_warm_dir"/dist/raidar-*.whl
        rm -rf "$wheel_warm_dir"
        trap - EXIT
        exit
        ;;
    --tier)
        [[ $# -ge 2 ]] || usage
        tier=$2
        shift 2
        if [[ $tier == ci && ${1:-} == --skip-audit ]]; then
            skip_audit=1
            shift
        fi
        [[ $# == 0 && ($tier == commit || $tier == ci) ]] || usage
        ;;
    *) usage ;;
esac

if [[ $tier == commit ]]; then
    if ! git diff --quiet --ignore-submodules=none -- ||
        [[ -n $(git ls-files --others --exclude-standard) ]]; then
        echo "Stage all tracked edits and non-ignored files before running the commit gate." >&2
        exit 1
    fi
fi

# Git exports worktree-local variables to hooks. Child tests create their own
# repositories, so resolve Git context from the working directory after admission.
git_local_vars=$(git rev-parse --local-env-vars)
while IFS= read -r variable; do
    unset "$variable"
done <<<"$git_local_vars"

if [[ $tier == commit || ${CI_GATE_OFFLINE:-0} == 1 || ${UV_OFFLINE:-0} == 1 ]]; then
    export UV_OFFLINE=1 UV_NO_SYNC=1
fi

make_command=${RAIDAR_GATE_MAKE:-make}
repo_python=(uv run --project orchestrator --all-extras --locked python)

"${repo_python[@]}" scripts/checks/check-repository-paths.py

if [[ $tier == commit ]]; then
    budget=${RAIDAR_COMMIT_QUALITY_SECONDS:-300}
    if [[ ! $budget =~ ^[1-9][0-9]*$ ]]; then
        echo "RAIDAR_COMMIT_QUALITY_SECONDS must be a positive integer." >&2
        exit 2
    fi
    timer="timeout"
    if command -v gtimeout >/dev/null; then
        timer=gtimeout
    fi
    if "$timer" --kill-after=5s "${budget}s" "$make_command" --no-print-directory quality; then
        :
    else
        status=$?
        if [[ $status == 124 || $status == 137 ]]; then
            echo "Commit quality checks exceeded the ${budget}s wall-clock budget." >&2
        fi
        exit "$status"
    fi
else
    "$make_command" --no-print-directory quality
fi

# Only host scripts and hooks are standalone shell. step_reset.sh is an
# inlined template with unresolved placeholders and locked runtime bytes.
shell_inventory=$(git ls-files --cached --others --exclude-standard -- 'scripts/*.sh' '.githooks/*')
shell_scripts=()
while IFS= read -r script; do
    [[ ! -f $script ]] || shell_scripts+=("$script")
done <<<"$shell_inventory"
shellcheck "${shell_scripts[@]}"
shfmt -i 4 -ci -d "${shell_scripts[@]}"
(cd review-surface && node_modules/.bin/tsc --noEmit)

if [[ $tier == commit ]]; then
    "${repo_python[@]}" scripts/checks/run-affected-seams.py
else
    "$make_command" --no-print-directory test-slow
    "$make_command" --no-print-directory test-quality
    if [[ $skip_audit == 0 && ${UV_OFFLINE:-0} != 1 && ${CI_GATE_OFFLINE:-0} != 1 ]]; then
        bash scripts/audit-dependencies.sh
    fi
fi
