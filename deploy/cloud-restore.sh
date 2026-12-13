#!/usr/bin/env bash
# Restore the brain's memory from the encrypted cloud backup.
# Usage (as root on the server):  bash deploy/cloud-restore.sh [snapshot-id, default: latest]
set -euo pipefail

APP_DIR="${IRA_APP_DIR:-/opt/ira-os}"
SNAPSHOT="${1:-latest}"
set -a
# shellcheck disable=SC1091
source /etc/ira-os/restic.env
set +a

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
restic restore "$SNAPSHOT" --tag ira --target "$WORK"
NEWEST="$(find "$WORK" -name 'ira_memory-*.db' | sort | tail -n 1)"
if [[ -z "$NEWEST" ]]; then
  echo "No memory backup found in snapshot $SNAPSHOT." >&2
  exit 1
fi
echo "Restoring $(basename "$NEWEST")"

cd "$APP_DIR"
install -o 10001 -g 10001 -m 600 "$NEWEST" data/restore-incoming.db
docker compose stop ira-os
docker compose run --rm --no-deps ira-os python -m ira_os.backup restore /data/restore-incoming.db --force
rm -f data/restore-incoming.db
docker compose start ira-os
echo "Restored. The previous database was kept in $APP_DIR/data as ira_memory.before-restore-*.db"
