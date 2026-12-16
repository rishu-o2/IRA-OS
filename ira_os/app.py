from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
from pathlib import Path
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from fastapi import FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from .assistant import IraAssistant
from .crosstalk import Crosstalk
from .devices import DeviceInfo, DeviceRegistry, parse_capabilities, valid_device_id
from .hub import Connection, DeviceHub

logger = logging.getLogger(__name__)


class ChatRequest(BaseModel):
    text: str = Field(max_length=4000)
    device_id: str = Field(max_length=64)
    # At most MAX_CAPABILITIES, checked in code: pydantic 1 (used on Android) can't limit list length.
    capabilities: list[Any] = Field(default_factory=list)
    platform: str = Field(default="", max_length=32)
    # The phone's approximate location, if the owner shares it: {"lat": 31.22, "lon": 75.77}.
    location: Any = None


def parse_location(value: Any) -> tuple[float, float] | None:
    """A shared location as (lat, lon) rounded to about 1 km, or None when absent or invalid."""
    if not isinstance(value, dict):
        return None
    lat, lon = value.get("lat"), value.get("lon")
    if isinstance(lat, bool) or isinstance(lon, bool) or not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return (round(float(lat), 2), round(float(lon), 2))


class SpeakRequest(BaseModel):
    text: str = Field(max_length=1000)


class ConfirmRequest(BaseModel):
    id: str = Field(max_length=64)
    approve: bool
    device_id: str = Field(default="", max_length=64)


@dataclass(frozen=True)
class Caller:
    """Who is calling: a paired device (fixed id) or the owner's admin token."""

    device_id: str | None
    name: str = ""


MAX_CAPABILITIES = 100


def _validate(model: type[BaseModel], data: Any) -> Any:
    value = model.model_validate(data) if hasattr(model, "model_validate") else model.parse_obj(data)
    if isinstance(value, ChatRequest) and len(value.capabilities) > MAX_CAPABILITIES:
        raise ValueError("Too many capabilities")
    return value


def create_app(assistant: IraAssistant | None = None, token: str | None = None,
               registry: DeviceRegistry | None = None, hub: DeviceHub | None = None,
               db_path: str | None = None, backup_dir: str | None = None, sync: Any = None) -> FastAPI:
    secret = token if token is not None else os.getenv("IRA_TOKEN", "")
    if len(secret) < 16:
        raise ValueError("IRA_TOKEN must be set to at least 16 characters.")
    selected, devices = assistant, registry
    backups: dict[str, Any] = {"db": db_path, "dir": backup_dir, "keep": 14}
    engine: dict[str, Any] = {"sync": sync}
    hub = hub or DeviceHub()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        nonlocal selected, devices
        closers: list[Any] = []
        tasks: list[asyncio.Task] = []
        if selected is None:
            from .backup import backup_loop
            from .runtime import create_runtime
            runtime = create_runtime()
            selected = runtime.assistant
            devices = devices or runtime.registry
            backups.update(db=runtime.db_path, dir=runtime.backup_dir or None, keep=runtime.backup_keep)
            engine["sync"] = engine["sync"] or runtime.sync
            if runtime.sync is not None and runtime.sync_peer:
                from .sync import sync_loop
                tasks.append(asyncio.create_task(sync_loop(runtime.sync, runtime.sync_peer, secret, runtime.sync_interval)))
                logger.info("Standby brain: syncing with %s every %.0fs", runtime.sync_peer, runtime.sync_interval)
            closers = runtime.closers
            # Due reminders are said out loud on a connected device that can announce them.
            from .reminders import Reminders, reminder_loop
            tasks.append(asyncio.create_task(reminder_loop(
                Reminders(selected.memory), hub.online, lambda action: hub.dispatch(action, from_device="ira"))))
            if runtime.backup_dir:
                tasks.append(asyncio.create_task(backup_loop(runtime.db_path, runtime.backup_dir, runtime.backup_keep)))
        yield
        for task in tasks:
            task.cancel()
        for close in closers:
            close()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    def authenticate(header: str | None) -> Caller | None:
        if not header or not header.startswith("Bearer "):
            return None
        value = header[7:]
        if hmac.compare_digest(value.encode(), secret.encode()):
            return Caller(None)
        paired = devices.authenticate(value) if devices is not None else None
        return Caller(paired.id, paired.name) if paired else None

    def require(header: str | None) -> Caller:
        caller = authenticate(header)
        if caller is None:
            raise HTTPException(status_code=401, detail="Unauthorized")
        if selected is None:
            raise HTTPException(status_code=503, detail="Assistant is starting")
        return caller

    crosstalk = Crosstalk()
    quiet_reply: dict[str, Any] = {"reply": "", "actions": [], "remembered": [], "dispatched": [], "confirmations": []}

    async def answer(text: str, speaker: DeviceInfo, reported_id: str, supports_confirm: bool,
                     location: tuple[float, float] | None = None) -> dict[str, Any]:
        """Run one request and route its actions; returns the reply frame body."""
        assert selected is not None
        # The devices' "Test connection": answer it, but it isn't part of the conversation.
        if text.strip().lower().rstrip(".!?") == "ping":
            return {**quiet_reply, "reply": "pong"}
        why = crosstalk.check(text, speaker.id)
        if why:
            logger.info("Ignored a request from %s (%s): %r", speaker.id, why, text[:80])
            return {**quiet_reply, "ignored": why}
        started = asyncio.get_running_loop().time()
        others = [d for d in hub.online() if d.id != speaker.id]
        result = await selected.handle(text, selected.owner_id, speaker.id, list(speaker.capabilities),
                                       devices=[speaker, *others], platform=speaker.platform,
                                       **({"location": location} if location is not None else {}))
        local, remote, confirmations = [], [], []
        for action in result.actions:
            if action["device"] == speaker.id:
                # Older agents compare against the id they sent, so echo it back.
                local.append({**action, "device": reported_id})
            elif action.get("requires_confirmation"):
                if supports_confirm:
                    confirmations.append({"id": hub.ask_confirmation(action, speaker.id), "device": action["device"],
                                          "capability": action["capability"], "args": action["args"]})
            else:
                remote.append(action)
        dispatched = list(await asyncio.gather(*(hub.dispatch(a, from_device=speaker.id) for a in remote)))
        reply = result.reply
        problems = [d["message"] for d in dispatched if d["status"] != "done" and d["message"]]
        if problems:
            reply = f"{reply} ({' '.join(problems)})".strip()
        crosstalk.replied(reply)
        logger.info("Answered %s in %.1f s", speaker.id, asyncio.get_running_loop().time() - started)
        return {"reply": reply, "actions": local, "remembered": result.remembered,
                "dispatched": dispatched, "confirmations": confirmations}

    def speaker_for(caller: Caller, body: ChatRequest) -> DeviceInfo:
        device_id = caller.device_id or body.device_id
        live = next((d for d in hub.online() if d.id == device_id), None)
        if live is not None and not body.capabilities:
            return live
        return DeviceInfo(device_id, caller.name or device_id, body.platform,
                          parse_capabilities(body.capabilities, body.platform))

    async def confirm(caller_id: str, body: ConfirmRequest) -> dict[str, Any]:
        action = hub.take_confirmation(body.id, caller_id)
        if action is None:
            return {"id": body.id, "status": "expired", "message": "That request expired or was already answered."}
        if not body.approve:
            return {"id": body.id, "status": "cancelled", "message": "Cancelled."}
        outcome = await hub.dispatch(action, from_device=caller_id, confirmed=True)
        return {"id": body.id, **outcome}

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/chat")
    async def chat(body: ChatRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        caller = require(authorization)
        if len(body.capabilities) > MAX_CAPABILITIES:
            raise HTTPException(status_code=422, detail="Too many capabilities")
        return await answer(body.text, speaker_for(caller, body), body.device_id, supports_confirm=True,
                            location=parse_location(body.location))

    @app.post("/v1/speak")
    async def speak(body: SpeakRequest, authorization: str | None = Header(default=None)) -> Response:
        """The text in IRA's voice as MP3, for devices that can't make the voice themselves."""
        require(authorization)
        from . import speech
        try:
            audio = await speech.synthesize(body.text)
        except speech.SpeechUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc))
        return Response(content=audio, media_type="audio/mpeg", headers={"Cache-Control": "no-store"})

    @app.post("/v1/confirm")
    async def confirm_http(body: ConfirmRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        caller = require(authorization)
        return await confirm(caller.device_id or body.device_id, body)

    def require_admin(header: str | None) -> None:
        if require(header).device_id is not None:
            raise HTTPException(status_code=403, detail="Admin token required")
        if engine["sync"] is None:
            raise HTTPException(status_code=404, detail="Sync is not available")

    @app.get("/v1/sync/changes")
    async def sync_changes(since: int = 0, limit: int = 500, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        """Memory changes after ``since``, for the standby brain. Admin token only."""
        require_admin(authorization)
        return await asyncio.to_thread(engine["sync"].changes, since, limit)

    @app.post("/v1/sync/apply")
    async def sync_apply(body: dict[str, Any], authorization: str | None = Header(default=None)) -> dict[str, Any]:
        """Merge the standby brain's changes into this one. Admin token only."""
        require_admin(authorization)
        return {"applied": await asyncio.to_thread(engine["sync"].apply, body)}

    @app.get("/v1/backup/latest")
    async def latest_backup_file(authorization: str | None = Header(default=None)) -> FileResponse:
        """Download the newest memory backup. Admin token only; used to keep a copy on the laptop."""
        caller = require(authorization)
        if caller.device_id is not None:
            raise HTTPException(status_code=403, detail="Admin token required")
        if not backups["db"] or not backups["dir"]:
            raise HTTPException(status_code=404, detail="Backups are turned off")
        from .backup import backup_database, latest_backup
        newest = latest_backup(backups["dir"], Path(backups["db"]).stem)
        if newest is None:
            newest = await asyncio.to_thread(backup_database, backups["db"], backups["dir"], backups["keep"])
        return FileResponse(newest, media_type="application/vnd.sqlite3", filename=newest.name)

    @app.get("/v1/devices")
    async def list_devices(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        require(authorization)
        online = {d.id: d for d in hub.online()}
        paired = [{"id": d.id, "name": d.name, "online": d.id in online}
                  for d in (devices.list() if devices is not None else []) if not d.revoked]
        return {"online": [d.describe() for d in online.values()], "paired": paired}

    @app.websocket("/v1/device")
    async def device_socket(socket: WebSocket) -> None:
        caller = authenticate(socket.headers.get("authorization"))
        if caller is None:
            await socket.close(code=1008)
            return
        await socket.accept()
        if selected is None:
            await socket.close(code=1011)
            return
        send_lock = asyncio.Lock()
        conn: Connection | None = None
        reported_id = ""
        tasks: set[asyncio.Task] = set()

        async def send(frame: dict[str, Any]) -> None:
            async with send_lock:
                await socket.send_json(frame)

        async def run_request(request_id: Any, text: str, location: tuple[float, float] | None = None) -> None:
            assert conn is not None
            try:
                body = await answer(text, conn.info, reported_id, supports_confirm=True, location=location)
                await send({"type": "reply", "id": request_id, **body})
            except Exception:
                logger.exception("Request failed")
                await send({"type": "error", "id": request_id, "error": "Internal error"})

        async def run_confirm(frame: dict[str, Any]) -> None:
            assert conn is not None
            try:
                body = _validate(ConfirmRequest, frame)
                await send({"type": "confirm_result", **await confirm(conn.info.id, body)})
            except Exception:
                await send({"type": "error", "id": frame.get("id"), "error": "Invalid confirmation"})

        def spawn(coro: Any) -> None:
            task = asyncio.create_task(coro)
            tasks.add(task)
            task.add_done_callback(tasks.discard)

        try:
            while True:
                try:
                    data = json.loads(await socket.receive_text())
                except ValueError:
                    await send({"type": "error", "error": "Frames must be JSON"})
                    continue
                kind = data.get("type") if isinstance(data, dict) else None
                if kind is None:
                    # Version 1: one request frame, one reply frame, no "type".
                    try:
                        body = _validate(ChatRequest, data)
                    except Exception:
                        await send({"error": "Invalid request"})
                        continue
                    try:
                        await send(await answer(body.text, speaker_for(caller, body), body.device_id, supports_confirm=True,
                                                location=parse_location(body.location)))
                    except Exception:
                        logger.exception("Request failed")
                        await send({"error": "Internal error"})
                elif kind == "hello":
                    device_id = caller.device_id or data.get("device_id")
                    if not valid_device_id(device_id):
                        await send({"type": "error", "error": "Invalid device_id"})
                        continue
                    platform = data.get("platform") if isinstance(data.get("platform"), str) else ""
                    name = data.get("name") if isinstance(data.get("name"), str) else ""
                    info = DeviceInfo(device_id, (name or caller.name or device_id)[:80], platform[:32],
                                      parse_capabilities(data["capabilities"][:MAX_CAPABILITIES] if isinstance(data.get("capabilities"), list) else [], platform))
                    if conn is not None:
                        hub.disconnect(conn)
                    conn = hub.connect(info, send)
                    reported_id = data.get("device_id") if isinstance(data.get("device_id"), str) else device_id
                    await send({"type": "welcome", "device_id": device_id,
                                "devices": [d.describe() for d in hub.online()]})
                elif conn is None:
                    await send({"type": "error", "id": data.get("id"), "error": "Send hello first"})
                elif kind == "request":
                    text = data.get("text")
                    if not isinstance(text, str) or not text.strip() or len(text) > 4000:
                        await send({"type": "error", "id": data.get("id"), "error": "Invalid request"})
                        continue
                    spawn(run_request(data.get("id"), text, parse_location(data.get("location"))))
                elif kind == "action_result":
                    hub.resolve(conn, data)
                elif kind == "confirm":
                    spawn(run_confirm(data))
                elif kind == "ping":
                    await send({"type": "pong"})
                else:
                    await send({"type": "error", "id": data.get("id"), "error": "Unknown frame type"})
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            if conn is not None:
                hub.disconnect(conn)
            for task in tasks:
                task.cancel()

    return app


def main() -> None:
    import uvicorn
    # IRA's own notes (answer times, ignored crosstalk) go to the log next to uvicorn's.
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("httpx", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    host = os.getenv("IRA_HOST", "127.0.0.1")
    port = int(os.getenv("IRA_PORT", "8765"))
    uvicorn.run(create_app(), host=host, port=port)
