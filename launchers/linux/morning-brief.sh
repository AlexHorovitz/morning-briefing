#!/bin/bash
# Double-click or run this launcher on Linux. Opens the local setup wizard.
set -euo pipefail
cd "$(dirname "$0")/../.."
if command -v brief >/dev/null 2>&1; then
  exec brief setup
fi
if [[ -x .venv/bin/brief ]]; then
  exec .venv/bin/brief setup
fi
exec python3 -m morning_brief setup
