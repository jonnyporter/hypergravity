#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVER_DIR="$ROOT_DIR/server"

cd "$SERVER_DIR"

if [[ ! -d ".venv" ]]; then
  echo "Installing Python dependencies with uv..."
  uv sync
else
  uv sync --quiet || uv sync
fi

exec uv run python -m hypergravity_server.cli "$@"
