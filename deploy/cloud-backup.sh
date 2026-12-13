#!/usr/bin/env bash
# Daily encrypted off-server copy of the brain's memory, run by ira-cloud-backup.timer.
# Settings and secrets: /etc/ira-os/restic.env (see deploy/restic.env.example).
set -euo pipefail

APP_DIR="${IRA_APP_DIR:-/opt/ira-os}"
set -a
# shellcheck disable=SC1091
source /etc/ira-os/restic.env
set +a

cd "$APP_DIR"
# A fresh, consistent copy taken by the running brain itself.
docker compose exec -T ira-os python -m ira_os.backup now

# Create the encrypted repository on first use.
restic cat config >/dev/null 2>&1 || restic init

restic backup --tag ira --host ira-brain "$APP_DIR/data/backups"
restic forget --tag ira --keep-daily 14 --keep-weekly 8 --keep-monthly 12 --prune
restic check --read-data-subset=5%
