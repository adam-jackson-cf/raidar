#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
echo "Running online dependency audit."
exec make --no-print-directory dependency-audit-check
