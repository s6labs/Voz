#!/bin/bash
# One-time setup: Python environment, voice models, and the Desktop app.
set -euo pipefail
cd "$(dirname "$0")/.."
command -v uv >/dev/null || { echo "Needs uv: https://docs.astral.sh/uv/" >&2; exit 1; }
command -v ffmpeg >/dev/null || { echo "Needs ffmpeg: brew install ffmpeg" >&2; exit 1; }
[ -d .venv ] || uv venv -p 3.12 .venv
uv pip install -p .venv/bin/python -r requirements-dev.txt
uv pip install -p .venv/bin/python --no-deps mlx-audio==0.6.13
scripts/fetch_models.sh
scripts/make_app.sh
echo "Done. Double-click 'Voz' on your Desktop."
