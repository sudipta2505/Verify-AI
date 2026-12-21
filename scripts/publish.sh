#!/bin/bash
# Put the current code on the live site, safely.
#
#   scripts/publish.sh
#
# 1. Warns if you are not on main or have uncommitted changes (the live site should run
#    what is on GitHub).
# 2. Checks the code first: the website must build and the backend must import. If either
#    fails, nothing is restarted and the live site keeps running the old version.
# 3. Restarts the live service (about 10-30 seconds offline) and waits until it is healthy,
#    then checks the public address.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
PYTHON="${VERIFY_PYTHON:-/opt/homebrew/opt/python@3.11/bin/python3.11}"
PORT="${VERIFY_PORT:-8080}"
LABEL="com.verifyai.server"
cd "$ROOT"

branch="$(git branch --show-current)"
if [[ "$branch" != "main" || -n "$(git status --porcelain --untracked-files=no)" ]]; then
  echo "Warning: you are on '$branch'$( [[ -n "$(git status --porcelain --untracked-files=no)" ]] && echo ' with uncommitted changes')."
  echo "The live site will run exactly what is in this folder now."
  if [[ -t 0 ]]; then
    read -r -p "Publish anyway? [y/N] " answer
    [[ "$answer" == "y" || "$answer" == "Y" ]] || { echo "Not published."; exit 1; }
  fi
fi

echo "1/3 Checking the website builds"
CHECK_DIR="$(mktemp -d)"
trap 'rm -rf "$CHECK_DIR"' EXIT
(cd frontend && npx vite build --logLevel error --outDir "$CHECK_DIR" --emptyOutDir) \
  || { echo "The website does not build. Nothing was published."; exit 1; }

echo "2/3 Checking the backend starts"
(cd backend && "$PYTHON" -c "import main" 2>"$CHECK_DIR/import.log") \
  || { tail -5 "$CHECK_DIR/import.log"; echo "The backend has an error. Nothing was published."; exit 1; }

echo "3/3 Restarting the live site"
if ! launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1; then
  echo "The live service is not installed. Run scripts/install-mac-service.sh first."; exit 1
fi
launchctl kickstart -k "gui/$(id -u)/$LABEL"
for _ in $(seq 1 60); do
  if curl -s -m 3 "http://127.0.0.1:$PORT/api/health" | grep -q '"models_loaded":true'; then
    echo "Live site is back and healthy ($(git log -1 --format='%h %s'))."
    host="$(tailscale status --json 2>/dev/null | python3 -c 'import sys,json; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))' 2>/dev/null || true)"
    public="${host:+https://$host}"
    if [[ -n "$public" ]]; then
      code="$(curl -s -o /dev/null -m 30 -w '%{http_code}' "$public/api/health" || true)"
      echo "Public address $public answers: $code"
    fi
    exit 0
  fi
  sleep 3
done
echo "The live site did not come back within 3 minutes. See backend/logs/server.log"
exit 1
