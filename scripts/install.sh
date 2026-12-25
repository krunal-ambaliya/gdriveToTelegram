#!/usr/bin/env bash
set -euo pipefail

echo "Installing Drive2Telegram..."

if ! command -v python3 >/dev/null 2>&1; then
  echo "ERROR: python3 (3.12+) not found. Install Python 3.12+ and re-run." >&2
  exit 1
fi

python3 - <<'EOF'
import sys
if sys.version_info < (3, 12):
    raise SystemExit(f"ERROR: Python 3.12+ is required (found {sys.version.split()[0]}).")
EOF

python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"

echo "Installation complete! Activate with: source .venv/bin/activate && d2t"
