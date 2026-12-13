# Device protocol

Device agents talk to IRA-OS over one WebSocket at `/v1/device` (or HTTP `POST /v1/chat`).
Every connection sends `Authorization: Bearer <token>`. The token is either:

- a **device token** from `python -m ira_os.devices add "<name>"`. The brain then uses the paired device id, whatever the agent reports, or
- the owner's **admin token** (`IRA_TOKEN`), for which the agent's reported `device_id` is used. This keeps older agents working.

## Version 2: stay connected (needed to be controlled from other devices)

All frames are JSON objects with a `type`.

**1. Device → brain, once after connecting**

```json
{"type": "hello", "device_id": "laptop", "name": "Rishu's laptop", "platform": "windows",
 "capabilities": [
   {"name": "set_volume", "args": {"level": {"type": "int", "min": 0, "max": 100}}, "description": "Master volume"},
   {"name": "lock_screen", "args": {}}
 ]}
```

Argument types are `string`, `int`, `number` and `bool`; `min`/`max` are optional. A capability may also be
a bare name (`"mute"`). For the capabilities today's Windows and Android agents implement, the brain then
fills in their argument formats from `platform`. Reply: `{"type": "welcome", "device_id": "...", "devices": [...]}`.

**2. Device → brain: the owner said something**

```json
{"type": "request", "id": "r1", "text": "turn the laptop volume down to 20"}
```

Reply:

```json
{"type": "reply", "id": "r1", "reply": "On it.",
 "actions": [ ...actions for this device to run itself, same shape as version 1... ],
 "remembered": ["..."],
 "dispatched": [{"device": "laptop", "capability": "set_volume", "status": "done", "message": "Volume set."}],
 "confirmations": [{"id": "c1", "device": "laptop", "capability": "shutdown", "args": {}}]}
```

`status` is `done`, `failed`, `offline` or `timeout`. Anything that went wrong is also added to `reply`, so speaking
`reply` is enough.

**3. Brain → device: run an action requested from another device**

```json
{"type": "action", "id": "a1", "capability": "set_volume", "args": {"level": 20},
 "requires_confirmation": false, "confirmed": false, "from_device": "phone"}
```

The device validates and runs it as it would a local action, then answers within 15 seconds:

```json
{"type": "action_result", "id": "a1", "ok": true, "message": "Volume set to 20."}
```

**4. Sensitive actions on another device**

Actions listed in `SENSITIVE` (`ira_os/assistant.py`) are not sent straight away when they target another device.
They come back in `confirmations`; the device the owner is talking to asks "Are you sure?" and answers:

```json
{"type": "confirm", "id": "c1", "approve": true}
```

Only that device can answer, once, within two minutes. The result arrives as
`{"type": "confirm_result", "id": "c1", "status": "done", ...}`. Over HTTP, use `POST /v1/confirm` with the same body.

Sensitive actions for the speaking device itself come back in `actions` with `requires_confirmation: true`, as before.

**Other frames:** `{"type": "ping"}` → `{"type": "pong"}`. Errors look like `{"type": "error", "id": ..., "error": "..."}`
and do not close the connection.

## Version 1: one request per connection (current agents)

A frame without `type`, `{"text", "device_id", "capabilities", "platform"?}`, gets
`{"reply", "actions", "remembered", "dispatched", "confirmations"}`. Version 1 agents can control other connected
devices, but other devices cannot reach them, because they are not connected between requests.

## Listing devices

`GET /v1/devices` returns the connected devices with their capabilities, and the paired devices with an
`online` flag.
