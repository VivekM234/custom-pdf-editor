#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$APP_DIR"

if [ ! -x "$APP_DIR/.venv/bin/python" ]; then
    echo "Setting up Python virtual environment for Custom PDF Editor..."
    PYTHON_BIN=""
    for candidate in python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
        if command -v "$candidate" >/dev/null 2>&1; then
            PYTHON_BIN="$candidate"
            break
        fi
    done
    if [ -z "$PYTHON_BIN" ]; then
        echo "Error: Python 3.10+ is required. Install it from python.org or Homebrew (brew install python)."
        read -r -p "Press Enter to exit..."
        exit 1
    fi
    "$PYTHON_BIN" -m venv "$APP_DIR/.venv"
    "$APP_DIR/.venv/bin/python" -m pip install --upgrade pip
    "$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"
fi

exec "$APP_DIR/.venv/bin/python" "$APP_DIR/main.py" "$@"
