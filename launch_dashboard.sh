#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if [ ! -x ".venv/bin/python" ]; then
    echo "Creating macOS virtual environment..."
    python3 -m venv .venv
fi

if ! .venv/bin/python -c "import flask, pandas, openpyxl, plotly" >/dev/null 2>&1; then
    echo "Installing dependencies from requirements.txt..."
    .venv/bin/pip install -r requirements.txt
fi

PORT="${PORT:-5050}"
echo "Starting Be My Own Boss Dashboard at http://127.0.0.1:${PORT}"
exec .venv/bin/python src/app.py
