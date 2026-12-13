# Running IRA-OS on an always-on server

The brain runs in Docker on a small Linux VPS. It listens only on the server itself. Tailscale Serve publishes it to your own devices over HTTPS, and nothing is open to the public internet except SSH.

```
Phone ─┐
Laptop ─┼── Tailscale (private, encrypted) ──► server: Tailscale Serve (HTTPS/WSS :443) ──► IRA-OS on 127.0.0.1:8765
Others ─┘                                                                                 └─ /opt/ira-os/data: memory + backups
```

Memory is kept in three places: daily copies on the server, copies pulled to your laptop, and an encrypted copy in cloud storage.

## 1. Before you start (in your browsers)

1. **Tailscale:** at <https://login.tailscale.com/admin/dns> turn on **MagicDNS** and **HTTPS Certificates**. Your phone and laptop should already be in this tailnet.
2. **VPS:** create an Ubuntu 24.04 LTS server with 1 vCPU and 1 GB of memory or more, in a region near you. Add your SSH key while creating it.
3. **Cloud backup storage:** pick one of these.
   - A Backblaze B2 or Cloudflare R2 bucket, with an application key that can only access that bucket.
   - A Google Drive or OneDrive folder. You'll connect it with `rclone config` in step 4.
4. **Gemini API key:** have it ready.

## 2. Set up the server

SSH in as root, then:

```sh
curl -fsSLO https://raw.githubusercontent.com/rishu-o2/IRA-OS/main/deploy/setup-vps.sh
bash setup-vps.sh
```

The script installs updates, Docker, Tailscale, restic and a firewall. It then prints a Tailscale sign-in link; sign in with the same account as your phone and laptop. On the first run it also creates `/opt/ira-os/.env` with a random admin token and stops. Add your Gemini key:

```sh
nano /opt/ira-os/.env        # GEMINI_API_KEY=...
bash setup-vps.sh            # run again: builds and starts the brain, turns on HTTPS
```

At the end it prints the brain's address, for example `wss://ira-brain.your-tailnet.ts.net/v1/device`.

## 3. Move your existing memory from the laptop

On the laptop, stop the old brain if it's running. Then export a single-file copy and send it to the server:

```powershell
cd E:\IRA\IRA-OS
.venv\Scripts\python.exe -m ira_os.backup export ira_memory-export.db
scp ira_memory-export.db root@ira-brain:/opt/ira-os/data/restore-incoming.db
```

On the server:

```sh
cd /opt/ira-os
chown 10001:10001 data/restore-incoming.db
docker compose stop ira-os
docker compose run --rm --no-deps ira-os python -m ira_os.backup restore /data/restore-incoming.db --force
rm data/restore-incoming.db
docker compose start ira-os
```

Facts, conversation history and paired devices all move, so device tokens keep working.

## 4. Encrypted cloud backup

```sh
nano /etc/ira-os/restic.env            # RESTIC_PASSWORD and one RESTIC_REPOSITORY option
# Google Drive / OneDrive only:  rclone config   (create a remote named "drive")
systemctl enable --now ira-cloud-backup.timer
systemctl start ira-cloud-backup.service && journalctl -u ira-cloud-backup -n 30
```

Save `RESTIC_PASSWORD` in your password manager. Without it the cloud copies can't be decrypted. The service runs daily at about 03:30 and keeps 14 daily, 8 weekly and 12 monthly copies. To restore from the cloud: `bash /opt/ira-os/deploy/cloud-restore.sh`.

## 5. Laptop copy of the backups

On the laptop, in PowerShell, from this repository's `deploy\windows` folder:

```powershell
.\pull-backup.ps1 -BrainUrl https://ira-brain.your-tailnet.ts.net -SaveToken     # paste IRA_TOKEN once
.\install-backup-task.ps1 -BrainUrl https://ira-brain.your-tailnet.ts.net
```

The scheduled task runs at logon and every 6 hours, and catches up if the laptop was off. Copies go to `Documents\IRA Backups`; the newest 30 are kept. The token is stored encrypted for your Windows account only.

## 6. Point your devices at the server

- **Pair each device:** `docker compose exec ira-os python -m ira_os.devices add "Phone" phone`. Do the same for the laptop, for example `"Windows laptop" windows-laptop`.
- **Windows:** set `IRA_BRAIN_URL` to `wss://ira-brain.your-tailnet.ts.net/v1/device` and `IRA_TOKEN` to the laptop's device token. The laptop no longer runs the brain.
- **Android:** in Settings, set the Brain URL to the same `wss://` address and enter the phone's token.

## Day-to-day

| Task | Command (in `/opt/ira-os`) |
| --- | --- |
| Status and logs | `docker compose ps` · `docker compose logs -f` |
| Update to the latest code | `git pull && docker compose up -d --build` |
| Back up now | `docker compose exec ira-os python -m ira_os.backup now` |
| List / revoke devices | `docker compose exec ira-os python -m ira_os.devices list` · `... revoke <id>` |
| Check cloud backups | `set -a; . /etc/ira-os/restic.env; restic snapshots` |

Once you've confirmed `ssh root@ira-brain` works over Tailscale, you can close public SSH with `ufw delete allow OpenSSH`. Keep your VPS provider's web console as a way back in.
