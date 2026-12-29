#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if [ -x "/opt/homebrew/bin/python3.13" ]; then
    PYTHON_BIN="/opt/homebrew/bin/python3.13"
elif [ -x "/opt/homebrew/bin/python3" ]; then
    PYTHON_BIN="/opt/homebrew/bin/python3"
elif [ -x "/usr/local/bin/python3" ]; then
    PYTHON_BIN="/usr/local/bin/python3"
else
    PYTHON_BIN="python3"
fi

if [ ! -x ".venv/bin/python" ]; then
    echo "First-time setup: creating Python virtual environment with ${PYTHON_BIN}..."
    "${PYTHON_BIN}" -m venv .venv
fi

if ! .venv/bin/python -c "import flask, pandas, openpyxl, plotly, PIL, pillow_heif, pypdf, rapidocr_onnxruntime, google.genai" >/dev/null 2>&1; then
    echo "Installing required packages (this only happens once and may take a minute)..."
    .venv/bin/pip install -r requirements.txt
fi

PORT="${PORT:-5050}"
URL="http://127.0.0.1:${PORT}"
echo ""
echo "Starting Be My Own Boss Dashboard at ${URL}"
echo "Keep this window open while using the dashboard. Press Ctrl+C (or close the window) when done."
echo ""

if command -v open >/dev/null 2>&1; then
    (sleep 2 && open "${URL}") >/dev/null 2>&1 &
elif command -v xdg-open >/dev/null 2>&1; then
    (sleep 2 && xdg-open "${URL}") >/dev/null 2>&1 &
fi

exec .venv/bin/python src/app.py
