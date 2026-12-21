#!/bin/bash
# Work on Verify AI without touching the live site or its users.
#
#   scripts/dev.sh
#
# Starts the backend (port 8000) and the website (http://localhost:5173), both reloading as
# you edit. They use their own test database (backend/dev.db), never the live verify.db, so
# test accounts and checks stay out of the real one. The live site on port 8080 keeps running.
# Press Ctrl+C to stop both. Publish finished work with scripts/publish.sh.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
PYTHON="${VERIFY_PYTHON:-/opt/homebrew/opt/python@3.11/bin/python3.11}"
API_PORT="${DEV_API_PORT:-8000}"

for port in "$API_PORT" 5173; do
  if lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "Port $port is already in use (a dev server may still be running). Stop it first." >&2
    exit 1
  fi
done

echo "Test database: backend/dev.db (the live site's verify.db is not used)"
echo "Note: this backend loads the AI models again (about 3 GB of memory)."

cd "$ROOT/backend"
DATABASE_URL="sqlite:///./dev.db" "$PYTHON" -m uvicorn main:app --reload --port "$API_PORT" &
BACKEND=$!
trap 'echo; echo "Stopping the dev servers"; kill "$BACKEND" 2>/dev/null; wait "$BACKEND" 2>/dev/null' EXIT INT TERM

cd "$ROOT/frontend"
API_PROXY_TARGET="http://127.0.0.1:$API_PORT" npm run dev
