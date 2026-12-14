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

## 2. The old phone (main brain): the IRA Brain app

The **IRA Brain** app runs the brain inside a normal Android app, with no Termux needed. It needs a 64-bit phone (Android 9 or newer; almost every phone from 2017 on).

1. Get `brain-debug.apk`. Either download the **ira-brain-debug-apk** artifact from the latest CI run of IRA-Android (GitHub → Actions → CI), or build it yourself (see the IRA-Android README). Copy it to the old phone and install it. Android asks you to allow installs from your file manager or browser the first time.
2. Open **IRA Brain**:
   - **Admin token:** paste the `IRA_TOKEN` your laptop brain uses, so both brains share it. If you have no token yet, tap **Make a new token**, and later use **Copy token** to put it on the laptop.
   - **Gemini API key:** paste it.
   - Tap **Save settings**, then **Start**. Allow notifications if asked.
   - Tap **Allow background running** and allow it, so Android doesn't stop the brain.
3. Keep the phone on charger and Wi-Fi, and keep Tailscale switched on. The app waits for Tailscale, listens only on the phone's Tailscale address, and starts again after a reboot.

When it shows **Running**, check it from the laptop: open `http://old-phone.your-tailnet.ts.net:8765/health` in a browser. It should show `{"status":"ok"}`.

<details><summary>Alternative: Termux instead of the app</summary>

Install **Termux** and **Termux:Boot** from F-Droid, set them and Tailscale to *Battery: Unrestricted*, then in Termux:

```sh
pkg install -y curl
curl -fsSLO https://raw.githubusercontent.com/rishu-o2/IRA-OS/main/deploy/termux/setup-termux.sh
bash setup-termux.sh
```

The script asks for the admin token and Gemini key. If a package has no ready-made build for the phone, it builds it, which takes 10–30 minutes.
</details>

## 3. Move your memory to the old phone (once)

Your existing memory is on the laptop, so copy it to the phone before the first sync:

```powershell
cd E:\IRA\IRA-OS
.venv\Scripts\python.exe -m ira_os.backup export ira_memory-export.db
```

Copy `ira_memory-export.db` to the old phone (USB cable, or any file-sharing app). In **IRA Brain**, tap **Import memory**, pick the file, and confirm. The app stops the brain, replaces its memory (keeping the old one as a copy), and starts it again. Your paired devices move with the memory.

With Termux instead: `termux-setup-storage`, then `cd ~/ira-os && sv down ira-brain && .venv/bin/python -m ira_os.backup restore ~/storage/downloads/ira_memory-export.db --force && sv up ira-brain`.

## 4. The laptop (standby brain)

In PowerShell, in `E:\IRA\IRA-OS`:

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt
.\deploy\windows\install-standby-brain.ps1 -MainBrainUrl http://old-phone.your-tailnet.ts.net:8765
```

It asks for the same admin token and your Gemini key. It then starts the standby brain at every logon and keeps it in sync. Run it from an **Administrator** PowerShell so it can also allow port 8765 from Tailscale addresses only; otherwise it prints the firewall command for you.

## 5. Point your devices at both brains (main first)

- **Pair devices once, on the main brain** (pairings sync to the standby). In IRA Brain: **Paired devices** → enter a name → **Pair device**, then copy the token it shows once. With Termux: `cd ~/ira-os && .venv/bin/python -m ira_os.devices add "Phone" phone`.
- **Windows app:** set `IRA_BRAIN_URL=ws://old-phone.your-tailnet.ts.net:8765/v1/device,ws://127.0.0.1:8765/v1/device`. That's the main brain, then the laptop's own standby.
- **Android app:** Settings → **Brain URL** `ws://old-phone.your-tailnet.ts.net:8765/v1/device`, and **Standby brain URL** `ws://your-laptop.your-tailnet.ts.net:8765/v1/device`.

These addresses use `ws://` because Tailscale already encrypts everything between your devices.

## 6. Backups (all free)

- **On the phone:** a daily copy inside the app (or `~/ira-os/data/backups` with Termux), keeping 14. **Export memory** in the app saves a copy anywhere you like.
- **On the laptop:** the standby brain itself is a full, always-current copy. For dated copies as well, schedule `deploy/windows/install-backup-task.ps1 -BrainUrl http://old-phone.your-tailnet.ts.net:8765` (see DEPLOY.md, step 5).
- **Off-site:** an encrypted copy to your free Google Drive can be added from the laptop later.

## Day-to-day

| Task | Where | Command |
| --- | --- | --- |
| Main brain status / log | IRA Brain app | The status card, and the **Log** button |
| Restart main brain | IRA Brain app | **Stop**, then **Start** |
| Update main brain | IRA Brain app | Install the newer `brain-debug.apk` over it (memory and settings stay) |
| Main brain with Termux | Termux | `sv status ira-brain` · `sv restart ira-brain` · `cd ~/ira-os && git pull && sv restart ira-brain` |
| Standby status | PowerShell | `Get-ScheduledTask "IRA standby brain"` |
| Update standby | PowerShell | `cd E:\IRA\IRA-OS; git pull; Stop-ScheduledTask "IRA standby brain"; Start-ScheduledTask "IRA standby brain"` |
