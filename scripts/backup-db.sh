#!/bin/bash
# Back up the user database (backend/verify.db): accounts, history, guest counts.
#
#   scripts/backup-db.sh             make one backup now
#   scripts/backup-db.sh --install   back up every day at 03:00 (and at the next wake if the Mac slept)
#   scripts/backup-db.sh --remove    stop the daily backups
#
# Backups are consistent copies taken with SQLite's online backup, so the site can
# keep running. Each copy is integrity-checked, gzipped and kept for KEEP days.
# Settings: VERIFY_DB (database file), BACKUP_DIR (default ~/Backups/Verify-AI), KEEP (default 14).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DB="${VERIFY_DB:-$ROOT/backend/verify.db}"
BACKUP_DIR="${BACKUP_DIR:-$HOME/Backups/Verify-AI}"
KEEP="${KEEP:-14}"
LABEL="com.verifyai.backup"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

if [[ "${1:-}" == "--install" ]]; then
  mkdir -p "$BACKUP_DIR" "$HOME/Library/LaunchAgents"
  cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array><string>/bin/bash</string><string>$ROOT/scripts/backup-db.sh</string></array>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>3</integer><key>Minute</key><integer>0</integer></dict>
  <key>StandardOutPath</key><string>$BACKUP_DIR/backup.log</string>
  <key>StandardErrorPath</key><string>$BACKUP_DIR/backup.log</string>
</dict>
</plist>
EOF
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$PLIST"
  echo "Daily backup installed: 03:00 every day -> $BACKUP_DIR (keeps $KEEP days)"
  exit 0
fi

if [[ "${1:-}" == "--remove" ]]; then
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "Daily backup removed (existing backups in $BACKUP_DIR are kept)."
  exit 0
fi

[[ -f "$DB" ]] || { echo "$(date '+%F %T') no database at $DB" >&2; exit 1; }
mkdir -p "$BACKUP_DIR"
STAMP="$(date +%Y-%m-%d_%H%M%S)"
TMP="$BACKUP_DIR/.verify-$STAMP.db"
trap 'rm -f "$TMP"' EXIT

sqlite3 "$DB" ".timeout 10000" ".backup '$TMP'"
CHECK="$(sqlite3 "$TMP" "PRAGMA integrity_check;")"
[[ "$CHECK" == "ok" ]] || { echo "$(date '+%F %T') integrity check failed: $CHECK" >&2; exit 1; }
gzip -9 -c "$TMP" > "$BACKUP_DIR/verify-$STAMP.db.gz"

find "$BACKUP_DIR" -name 'verify-*.db.gz' -mtime "+$KEEP" -delete
echo "$(date '+%F %T') backup ok: verify-$STAMP.db.gz ($(du -h "$BACKUP_DIR/verify-$STAMP.db.gz" | cut -f1)), $(ls "$BACKUP_DIR"/verify-*.db.gz | wc -l | tr -d ' ') kept"
