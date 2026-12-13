#!/usr/bin/env bash
# One-time setup of the IRA-OS brain on a fresh Ubuntu 24.04 server.
# Run as root:  curl -fsSLO https://raw.githubusercontent.com/rishu-o2/IRA-OS/main/deploy/setup-vps.sh && bash setup-vps.sh
# Safe to run again: each step checks what is already done.
set -euo pipefail

REPO_URL="${IRA_REPO_URL:-https://github.com/rishu-o2/IRA-OS.git}"
BRANCH="${IRA_BRANCH:-main}"
APP_DIR="${IRA_APP_DIR:-/opt/ira-os}"
TS_HOSTNAME="${IRA_TS_HOSTNAME:-ira-brain}"

say() { printf '\n==> %s\n' "$*"; }

if [[ $EUID -ne 0 ]]; then
  echo "Run this script as root (for example with sudo)." >&2
  exit 1
fi

say "Installing system updates and packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get upgrade -yq
apt-get install -yq ca-certificates curl git ufw unattended-upgrades sqlite3 restic rclone \
  docker.io docker-compose-v2
systemctl enable --now docker
dpkg-reconfigure -f noninteractive unattended-upgrades

say "Installing Tailscale"
if ! command -v tailscale >/dev/null; then
  curl -fsSL https://tailscale.com/install.sh | sh
fi
if ! tailscale status >/dev/null 2>&1; then
  echo "Open the link below in your browser and sign in with the same Tailscale account as your phone and laptop."
  tailscale up --ssh --hostname "$TS_HOSTNAME"
fi

say "Firewall: allow only SSH from the internet; everything else only over Tailscale"
ufw default deny incoming
ufw default allow outgoing
ufw allow OpenSSH
ufw allow in on tailscale0
ufw --force enable

say "Getting IRA-OS into $APP_DIR"
if [[ -d "$APP_DIR/.git" ]]; then
  git -C "$APP_DIR" fetch --quiet origin
  git -C "$APP_DIR" checkout --quiet "$BRANCH"
  git -C "$APP_DIR" pull --quiet --ff-only origin "$BRANCH"
else
  git clone --quiet --branch "$BRANCH" "$REPO_URL" "$APP_DIR"
fi
cd "$APP_DIR"
mkdir -p data/backups
chown -R 10001:10001 data
chmod 700 data

if [[ ! -f .env ]]; then
  cp .env.example .env
  sed -i "s|^IRA_TOKEN=.*|IRA_TOKEN=$(openssl rand -base64 32 | tr -d '\n')|" .env
  chmod 600 .env
  say "Created $APP_DIR/.env with a random IRA_TOKEN"
  echo "Add your Gemini key to it now:  nano $APP_DIR/.env   (GEMINI_API_KEY=...)"
  echo "Then run this script again."
  exit 0
fi
if ! grep -q '^GEMINI_API_KEY=.\+' .env; then
  echo "GEMINI_API_KEY is empty in $APP_DIR/.env. Add it, then run this script again." >&2
  exit 1
fi
chmod 600 .env

say "Building and starting the brain"
docker compose up -d --build
for _ in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8765/health >/dev/null 2>&1; then break; fi
  sleep 2
done
curl -fsS http://127.0.0.1:8765/health >/dev/null || { echo "The brain did not start; see: docker compose logs" >&2; exit 1; }

say "Publishing the brain to your devices over HTTPS with Tailscale Serve"
if ! tailscale serve --bg --https=443 http://127.0.0.1:8765; then
  echo "Tailscale Serve failed. Turn on MagicDNS and HTTPS certificates at"
  echo "https://login.tailscale.com/admin/dns, then run this script again." >&2
  exit 1
fi

say "Installing the daily encrypted cloud backup timer (inactive until configured)"
install -m 755 deploy/cloud-backup.sh /usr/local/bin/ira-cloud-backup
install -m 644 deploy/systemd/ira-cloud-backup.service /etc/systemd/system/
install -m 644 deploy/systemd/ira-cloud-backup.timer /etc/systemd/system/
mkdir -p /etc/ira-os && chmod 700 /etc/ira-os
[[ -f /etc/ira-os/restic.env ]] || install -m 600 deploy/restic.env.example /etc/ira-os/restic.env
systemctl daemon-reload
if grep -q '^RESTIC_REPOSITORY=.\+' /etc/ira-os/restic.env; then
  systemctl enable --now ira-cloud-backup.timer
else
  echo "Cloud backup not configured yet: edit /etc/ira-os/restic.env, then run"
  echo "  systemctl enable --now ira-cloud-backup.timer"
fi

DNS_NAME="$(tailscale status --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')"
say "Done"
echo "Brain URL for your devices:  wss://$DNS_NAME/v1/device"
echo "Admin token:                 grep IRA_TOKEN $APP_DIR/.env"
echo "Pair a device:               cd $APP_DIR && docker compose exec ira-os python -m ira_os.devices add \"Phone\" phone"
