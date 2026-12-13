#!/data/data/com.termux/files/usr/bin/bash
# Run the IRA-OS main brain on an old Android phone, inside Termux.
#
# Needs, from F-Droid (not the Play Store version of Termux):  Termux and Termux:Boot.
# Needs, from the Play Store:  Tailscale, signed in to your tailnet and switched on.
# Then in Termux:
#   curl -fsSLO https://raw.githubusercontent.com/rishu-o2/IRA-OS/main/deploy/termux/setup-termux.sh && bash setup-termux.sh
# Safe to run again.
set -euo pipefail

APP_DIR="$HOME/ira-os"
BRANCH="${IRA_BRANCH:-main}"
SERVICE_DIR="$PREFIX/var/service/ira-brain"
say() { printf '\n==> %s\n' "$*"; }

say "Installing Termux packages"
pkg update -y
pkg install -y python git termux-services termux-api
termux-wake-lock || true

say "Getting IRA-OS into $APP_DIR"
if [[ -d "$APP_DIR/.git" ]]; then
  git -C "$APP_DIR" fetch --quiet origin
  git -C "$APP_DIR" checkout --quiet "$BRANCH"
  git -C "$APP_DIR" pull --quiet --ff-only origin "$BRANCH"
else
  git clone --quiet --branch "$BRANCH" https://github.com/rishu-o2/IRA-OS.git "$APP_DIR"
fi
cd "$APP_DIR"

say "Installing Python packages (this can take a while on a phone)"
[[ -d .venv ]] || python -m venv .venv
if ! .venv/bin/pip install --quiet -r requirements.txt; then
  echo "No ready-made build of a package for this phone; building it from source instead (10-30 minutes)."
  pkg install -y rust binutils
  ANDROID_API_LEVEL="$(getprop ro.build.version.sdk)" .venv/bin/pip install -r requirements.txt
fi

say "Settings"
mkdir -p data/backups
if [[ ! -f .env ]]; then
  # Listen only on the Tailscale address, so other devices on your home Wi-Fi cannot reach it.
  TS_IP="$(.venv/bin/python -c 'import socket; s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(("100.100.100.100", 53)); print(s.getsockname()[0])' 2>/dev/null || true)"
  if [[ "$TS_IP" != 100.* ]]; then
    echo "Tailscale does not look connected on this phone. Open the Tailscale app, switch it on, then run this again." >&2
    exit 1
  fi
  read -r -p "Admin token (the same IRA_TOKEN as your laptop brain; leave empty to make a new one): " TOKEN
  [[ -n "$TOKEN" ]] || TOKEN="$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(32))')"
  read -r -p "Gemini API key: " GEMINI
  umask 077
  cat > .env <<ENV
IRA_TOKEN=$TOKEN
GEMINI_API_KEY=$GEMINI
IRA_DB=$APP_DIR/data/ira_memory.db
IRA_BACKUP_DIR=$APP_DIR/data/backups
IRA_HOST=$TS_IP
IRA_PORT=8765
ENV
  echo "Saved $APP_DIR/.env (readable only by Termux)."
fi

say "Running the brain as a background service"
mkdir -p "$SERVICE_DIR/log"
cat > "$SERVICE_DIR/run" <<RUN
#!/data/data/com.termux/files/usr/bin/sh
cd "$APP_DIR"
exec .venv/bin/python -m ira_os 2>&1
RUN
chmod +x "$SERVICE_DIR/run"
ln -sf "$PREFIX/share/termux-services/svlogger" "$SERVICE_DIR/log/run"

say "Starting it when the phone boots (needs the Termux:Boot app opened once)"
mkdir -p "$HOME/.termux/boot"
cat > "$HOME/.termux/boot/start-ira-brain" <<BOOT
#!/data/data/com.termux/files/usr/bin/sh
termux-wake-lock
. "$PREFIX/etc/profile.d/start-services.sh"
BOOT
chmod +x "$HOME/.termux/boot/start-ira-brain"

if command -v sv-enable >/dev/null && [[ -n "${SVDIR:-}" ]]; then
  sv-enable ira-brain
  sv up ira-brain
  sleep 8
  if curl -fsS "http://$(grep ^IRA_HOST .env | cut -d= -f2):8765/health" >/dev/null; then
    say "Done. The brain is running."
  else
    echo "The service did not answer yet. See the log:  tail -n 50 $PREFIX/var/log/sv/ira-brain/current" >&2
  fi
else
  say "Almost done: close Termux completely (swipe it away), open it again, then run:"
  echo "  sv-enable ira-brain"
fi

HOSTNAME_HINT="$(grep ^IRA_HOST .env | cut -d= -f2)"
echo
echo "Main brain address for your other devices:  ws://<this phone's Tailscale name>.<your-tailnet>.ts.net:8765/v1/device"
echo "  (its Tailscale IP is $HOSTNAME_HINT; the name is shown in the Tailscale app)"
echo "Pair a device:  cd $APP_DIR && .venv/bin/python -m ira_os.devices add \"Phone\" phone"
echo
echo "Keep this phone on charger and Wi-Fi. In Android settings set Termux and Tailscale to"
echo "'Battery: Unrestricted' (no battery optimisation), or Android will stop them."
