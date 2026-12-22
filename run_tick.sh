#!/bin/zsh
set -euo pipefail
BASE_DIR="$(cd -- "$(dirname -- "$0")" && pwd)"
cd "$BASE_DIR"
python3 app.py --tick "${1:-all}"
