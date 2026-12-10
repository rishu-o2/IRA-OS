# IRA-OS

IRA-OS is the persistent brain for one owner's personal voice assistant. It runs on the owner's Windows laptop and serves Android phones/tablets and Windows device agents over the owner's private Tailscale network. Device agents handle microphone, speaker, wake word, and local command execution; the central service owns conversation and memory. Android and Windows are in scope.

## Architecture

`core/` is the frozen kernel: memory interfaces, planning, lifecycle, security, and the Android mock bridges. The `ira_os/` package adds SQLite persistence, a Gemini language provider, the conversational assistant, and a small FastAPI service. Conversation currently sits beside `BrainManager`; it does not dispatch actions through the kernel yet. Returned device actions are proposals. Device agents must enforce `requires_confirmation` before running sensitive actions.

SQLite stores all memory record fields and uses WAL mode. Stored facts are attached to prompts as untrusted data, while recent conversation turns live in process memory.

## Run the service

Use Python 3.14 and install the allowed service dependencies (`fastapi`, `uvicorn`, `pydantic`) plus the project's test dependency (`pytest`). Set the required secrets in the environment:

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

`IRA_TOKEN` must contain at least 16 characters. The service refuses to start without it. `GET /health` is public; `/v1/chat` and `/v1/device` require `Authorization: Bearer <IRA_TOKEN>`. The HTTP body contains `text`, `device_id`, and a list of `capabilities`.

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
python -m pytest
```
