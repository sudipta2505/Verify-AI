#!/bin/bash
# Run Verify AI in production mode on this Mac (used by the auto-start service, or by hand):
# builds the React site, then serves site + API from one backend on 127.0.0.1:8080.
# A tunnel (Tailscale Funnel) publishes it over HTTPS; nothing is opened on the router.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${VERIFY_PORT:-8080}"
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
PYTHON="${VERIFY_PYTHON:-/opt/homebrew/opt/python@3.11/bin/python3.11}"
mkdir -p "$ROOT/backend/logs"

echo "[$(date '+%F %T')] building the site"
(cd "$ROOT/frontend" && npm run build --silent)

export VERIFY_STATIC_DIR="$ROOT/frontend/dist"
export COOKIE_SECURE=1               # the public site is HTTPS-only
export GUEST_IP_DAILY="${GUEST_IP_DAILY:-60}"   # visitors may share an address behind the tunnel
cd "$ROOT/backend"

echo "[$(date '+%F %T')] starting Verify AI on http://127.0.0.1:$PORT"
# --proxy-headers: take the visitor's address from the tunnel (only trusted from this Mac).
exec "$PYTHON" -m uvicorn main:app --host 127.0.0.1 --port "$PORT" \
    --proxy-headers --forwarded-allow-ips 127.0.0.1 --timeout-keep-alive 30
