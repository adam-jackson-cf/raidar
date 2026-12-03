#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

require_cmd() {
    command -v "$1" >/dev/null 2>&1 || {
        echo "Missing required command: $1" >&2
        exit 1
    }
}

require_cmd git

cd "$ROOT_DIR"
if [[ $(git rev-parse --git-dir) != "$(git rev-parse --git-common-dir)" ]]; then
    git config --local extensions.worktreeConfig true
fi
git config --worktree core.hooksPath .githooks

echo "Pre-commit hook installed via .githooks."
