# IRA-OS

IRA-OS is the persistent brain for one owner's personal voice assistant. It runs on the owner's Windows laptop and serves Android phones/tablets and Windows device agents over the owner's private Tailscale network. Device agents handle microphone, speaker, wake word, and local command execution; the central service owns conversation and memory. Android and Windows are in scope.

## Architecture

`core/` is the frozen kernel: memory interfaces, planning, lifecycle, security, and the Android mock bridges. The `ira_os/` package adds SQLite persistence, a Gemini language provider, the conversational assistant, the device hub, and a small FastAPI service. Conversation currently sits beside `BrainManager`; it does not dispatch actions through the kernel yet.

**Devices.** Each device agent reports its capabilities and their exact argument formats. The model is told which device the owner is speaking on and what every connected device can do. The brain checks each returned action against the target device's capabilities and argument schema. Actions for the speaking device return in the reply. Actions for another connected device are sent to it, and its result comes back with the reply. Sensitive actions on another device must first be confirmed on the device the owner is speaking to. Device agents still validate everything they run. See [docs/DEVICE_PROTOCOL.md](docs/DEVICE_PROTOCOL.md).

**Memory.** One SQLite file (WAL mode) holds facts, the full conversation history shared by all devices, and paired devices. Each prompt gets the 10 most important facts plus the facts most related to the message (30 in total), and the last 20 conversation turns. Stored facts are attached as untrusted data. A backup copy of the database is written at startup and every 24 hours.

## Free setup: an old phone plus your laptop

No server needed. An old Android phone at home runs the main brain, and your laptop runs a standby brain that syncs with it every minute and takes over when the phone can't be reached. See [deploy/STANDBY.md](deploy/STANDBY.md). Sync uses `GET /v1/sync/changes` and `POST /v1/sync/apply` (admin token only). Set `IRA_SYNC_PEER` (the main brain's `http://` address) only on the standby.

## Run it on an always-on server

To keep the assistant running when your laptop is off, run the brain in Docker on a small VPS and reach it over Tailscale HTTPS. See [deploy/DEPLOY.md](deploy/DEPLOY.md). That covers server setup, moving your memory, encrypted cloud backups and the laptop backup copy.

Backup commands, which work anywhere `IRA_DB` points:

```powershell
python -m ira_os.backup now                    # write a backup into IRA_BACKUP_DIR
python -m ira_os.backup export my-copy.db      # one consistent file, safe while the brain runs
python -m ira_os.backup verify my-copy.db
python -m ira_os.backup restore my-copy.db --force   # stop the brain first; the old database is kept
```

`GET /v1/backup/latest` downloads the newest backup with the admin token (device tokens are refused).

## Run the service

Use Python 3.14 and install the allowed service dependencies (`fastapi`, `uvicorn`, `pydantic`, and `websockets`, which uvicorn needs to accept device WebSocket connections; `python -m pip install -r requirements.txt` installs them all). For tests, install `requirements-dev.txt` instead, which adds `pytest` and `httpx2`. Set the required secrets in the environment:

```powershell
$env:IRA_TOKEN = "use-a-random-secret-at-least-16-characters"
$env:GEMINI_API_KEY = "your-gemini-api-key"
python -m ira_os
```

Optional settings:

| Variable | Default | Purpose |
| --- | --- | --- |
| `IRA_DB` | `ira_memory.db` | SQLite database path |
| `IRA_HOST` | `127.0.0.1` | Listener address; set to the laptop's Tailscale IP for tailnet access |
| `IRA_PORT` | `8765` | Listener port |
| `GEMINI_MODEL` | `gemini-3.1-flash-lite` | Gemini model name |
| `IRA_BACKUP_DIR` | `backups` next to the database | Where daily database copies go; put this on another disk or synced folder |
| `IRA_BACKUP_KEEP` | `14` | Number of copies kept; `0` turns backups off |

`IRA_TOKEN` must contain at least 16 characters. The service refuses to start without it. `GET /health` is public. Every other endpoint requires `Authorization: Bearer <token>`. The token is either `IRA_TOKEN` (admin) or a device token. The HTTP body contains `text`, `device_id`, a list of `capabilities`, and optionally `platform` (`windows` or `android`).

## Pairing devices

Give each device its own token, so a lost phone can be cut off without changing the others:

```powershell
python -m ira_os.devices add "Rishu's phone" phone
python -m ira_os.devices list
python -m ira_os.devices revoke phone
```

`add` prints the token once; enter it in the device app. Only a hash of each token is stored.

For Tailscale, install and sign in on the laptop and each device, then configure `IRA_HOST` to the laptop's Tailscale IPv4 address and permit the selected port in the Windows firewall for the Tailscale network. Connect to `http://<laptop-tailscale-ip>:8765`; keep the bearer token private. Leave `IRA_HOST` at its loopback default when only using the laptop.

Example request from a paired device agent:

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8765/v1/chat" `
  -Headers @{ Authorization = "Bearer $env:IRA_TOKEN" } `
  -ContentType "application/json" `
  -Body '{"text":"my name is Rishu","device_id":"pc","capabilities":[]}'
```

## Local REPL

```powershell
$env:GEMINI_API_KEY = "your-gemini-api-key"
python -m ira_os.cli
```

Type `/quit` to leave. The REPL uses the same SQLite memory database as the server.

## Tests

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest
```
