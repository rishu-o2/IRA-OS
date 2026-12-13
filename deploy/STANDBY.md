# Free setup: old phone as the main brain, laptop as standby

No cloud server and no cost. An old Android phone at home, on charger and Wi-Fi, runs the **main brain** around the clock. Your laptop runs a **standby brain** that copies every change from the main one each minute. When the main brain can't be reached, your devices switch to the standby automatically, and switch back when it returns. Anything said to the standby meanwhile is copied back to the main brain.

```
           normal:   devices ──► main brain (old phone) ◄── sync every 60 s ── standby brain (laptop)
 main unreachable:   devices ──► standby brain (laptop) ── copies changes back when main returns
```

Everything travels over Tailscale (private and encrypted), so nothing is open to the internet.

**What syncs:** facts (the newest edit wins), every conversation turn, and paired devices, including revocations.

**Limits:**
- If the main brain stops suddenly, changes from up to the last minute reach the standby only once the main brain is back.
- While a device is switching over, one command may fail and need repeating.
- Deleting a fact isn't synced yet. The brain doesn't delete facts today.

## 1. Tailscale on every device

Install Tailscale on the old phone, your phone and the laptop, and sign in with the same account. In the Tailscale admin page, under **DNS**, turn on **MagicDNS**. Note each device's name, for example `old-phone.your-tailnet.ts.net`.

## 2. The old phone (main brain)

1. Install **Termux** and **Termux:Boot** from **F-Droid** (the Play Store version of Termux is outdated). Open Termux:Boot once.
2. In Android settings, set **Termux**, **Termux:Boot** and **Tailscale** to *Battery: Unrestricted*. Keep the phone on charger and Wi-Fi, and keep Tailscale switched on.
3. In Termux:

   ```sh
   pkg install -y curl
   curl -fsSLO https://raw.githubusercontent.com/rishu-o2/IRA-OS/main/deploy/termux/setup-termux.sh
   bash setup-termux.sh
   ```

   It asks for the **admin token**: paste the `IRA_TOKEN` your laptop brain already uses, so both brains share it. It also asks for your **Gemini API key**. If a package has no ready-made build for the phone, the script builds it, which can take 10–30 minutes.
4. If the script says so, close Termux completely, open it again, and run `sv-enable ira-brain`.

Check it from the laptop: open `http://old-phone.your-tailnet.ts.net:8765/health` in a browser. It should show `{"status":"ok"}`.

## 3. Move your memory to the old phone (once)

Your existing memory is on the laptop, so copy it to the phone before the first sync:

```powershell
cd E:\IRA\IRA-OS
.venv\Scripts\python.exe -m ira_os.backup export ira_memory-export.db
```

Copy `ira_memory-export.db` to the phone's Downloads folder (USB cable, or any file-sharing app). Then in Termux:

```sh
termux-setup-storage          # once, to let Termux read Downloads
cd ~/ira-os && sv down ira-brain
.venv/bin/python -m ira_os.backup restore ~/storage/downloads/ira_memory-export.db --force
sv up ira-brain
```

## 4. The laptop (standby brain)

In PowerShell, in `E:\IRA\IRA-OS`:

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt
.\deploy\windows\install-standby-brain.ps1 -MainBrainUrl http://old-phone.your-tailnet.ts.net:8765
```

It asks for the same admin token and your Gemini key. It then starts the standby brain at every logon and keeps it in sync. Run it from an **Administrator** PowerShell so it can also allow port 8765 from Tailscale addresses only; otherwise it prints the firewall command for you.

## 5. Point your devices at both brains (main first)

- **Pair devices once, on the main brain** (pairings sync to the standby). In Termux: `cd ~/ira-os && .venv/bin/python -m ira_os.devices add "Phone" phone`.
- **Windows app:** set `IRA_BRAIN_URL=ws://old-phone.your-tailnet.ts.net:8765/v1/device,ws://127.0.0.1:8765/v1/device`. That's the main brain, then the laptop's own standby.
- **Android app:** Settings → **Brain URL** `ws://old-phone.your-tailnet.ts.net:8765/v1/device`, and **Standby brain URL** `ws://your-laptop.your-tailnet.ts.net:8765/v1/device`.

These addresses use `ws://` because Tailscale already encrypts everything between your devices.

## 6. Backups (all free)

- **On the phone:** a daily copy in `~/ira-os/data/backups`, keeping 14.
- **On the laptop:** the standby brain itself is a full, always-current copy. For dated copies as well, schedule `deploy/windows/install-backup-task.ps1 -BrainUrl http://old-phone.your-tailnet.ts.net:8765` (see DEPLOY.md, step 5).
- **Off-site:** an encrypted copy to your free Google Drive can be added from the laptop later.

## Day-to-day

| Task | Where | Command |
| --- | --- | --- |
| Main brain status / log | Termux | `sv status ira-brain` · `tail -n 50 $PREFIX/var/log/sv/ira-brain/current` |
| Restart main brain | Termux | `sv restart ira-brain` |
| Update main brain | Termux | `cd ~/ira-os && git pull && sv restart ira-brain` |
| Standby status | PowerShell | `Get-ScheduledTask "IRA standby brain"` |
| Update standby | PowerShell | `cd E:\IRA\IRA-OS; git pull; Stop-ScheduledTask "IRA standby brain"; Start-ScheduledTask "IRA standby brain"` |
