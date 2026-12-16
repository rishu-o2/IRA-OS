# IRA-OS

IRA-OS is the persistent brain for one owner's personal voice assistant. It runs on the owner's Windows laptop and serves Android phones/tablets and Windows device agents over the owner's private Tailscale network. Device agents handle microphone, speaker, wake word, and local command execution; the central service owns conversation and memory. Android and Windows are in scope.

## Architecture

`core/` is the frozen kernel: memory interfaces, planning, lifecycle, security, and the Android mock bridges. The `ira_os/` package adds SQLite persistence, a Gemini language provider, the conversational assistant, the device hub, and a small FastAPI service. Conversation currently sits beside `BrainManager`; it does not dispatch actions through the kernel yet.

**Devices.** Each device agent reports its capabilities and their exact argument formats. The model is told which device the owner is speaking on and what every connected device can do. The brain checks each returned action against the target device's capabilities and argument schema. Actions for the speaking device return in the reply. Actions for another connected device are sent to it, and its result comes back with the reply. Sensitive actions on another device must first be confirmed on the device the owner is speaking to. Device agents still validate everything they run. See [docs/DEVICE_PROTOCOL.md](docs/DEVICE_PROTOCOL.md).

**Live data and secrets.** Questions about the weather (Open-Meteo), people, places and things (Wikipedia), and news, prices and scores (Brave Search, with a key) get that data fetched first and handed to Gemini as untrusted data, so it doesn't answer from memory. Codes, passwords, card numbers, API keys and this machine's own secret values are replaced with `[hidden]` before anything reaches Gemini, the shared history or memory. Both are adapted from [OpenUltron](https://github.com/codeWithNitish01/OpenUltron) (Apache 2.0) and use only Python's standard library, so they also run in the Android brain.

**Reminders.** "Remind me at 6 to call mum" is saved in the shared memory (namespace `reminders`), so the main and standby brains sync it like a fact. Every 5 seconds the brain looks for due reminders and sends an `announce` action to a connected device that can speak (the Windows laptop first). If none is online it keeps trying for 24 hours and then says the reminder was missed. "What are my reminders?" and "cancel my reminder" work too.

**Gmail.** "Check my email" reads the newest unread messages read-only (nothing is marked as read), hides codes in them, and hands them to Gemini as untrusted data. "Email Ravi that Friday works" makes a draft that IRA reads back; it is sent only if your next message is a plain "yes" or "send it". A draft can only go to an address you gave: one you said, one in your stored facts, the sender of an email just read to you, or yourself ("email me"). An address that appears only inside an email, or that the model made up, is refused.

**Offline fallback.** When Gemini fails (no internet, quota used up, an outage), the brain asks a model in [Ollama](https://ollama.com) on the same machine instead, by default the laptop's screen-reading model, so nothing extra is downloaded. It is slower (about 5-15 s on a laptop CPU) and much weaker, so it can answer and act but never changes long-term memory. Without Ollama (on the phone, for example) the brain says it couldn't reach its language service, as before.

**IRA's voice for the phone.** `POST /v1/speak` with `{"text": ...}` and a device or admin token returns an MP3 of the text in IRA's voice (`IRA_VOICE`, default `en-IN-NeerjaExpressiveNeural`; `IRA_HINDI_VOICE` for Devanagari), made with edge-tts like the laptop's voice, so every device sounds the same. Without edge-tts (the IRA Brain Android app) or without internet it answers 503 and the device uses its own voice.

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
| `IRA_HOME_CITY` | none | City for weather questions that name no place, or say "outside" / "here" ("will it rain tomorrow?") |
| `IRA_HOME_COUNTRY` | none | Two-letter country code (e.g. `IN`): places with that exact name there win over same-named places elsewhere; in India, state names mean their capital |
| `IRA_PLACE_ALIASES` | none | The owner's own place names, `name=place` separated by `\|` (e.g. `LPU=Phagwara`) |
| `BRAVE_SEARCH_API_KEY` | none | Turns on web search for news, prices and scores (free tier at brave.com/search/api); without it IRA says it can't check live information |
| `GMAIL_ADDRESS` / `GMAIL_APP_PASSWORD` | none | Turns on Gmail: reading new mail and sending drafts you approve. Use an app password (Google Account → Security → 2-Step Verification → App passwords), never your real password |
| `IRA_FALLBACK_MODEL` | `qwen3-vl:2b-instruct` | Model in Ollama on this machine that answers when Gemini can't (offline, quota, outage); `off` turns the fallback off |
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
