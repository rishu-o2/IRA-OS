from __future__ import annotations

import hmac
import os
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from .assistant import IraAssistant
from .runtime import create_assistant


class ChatRequest(BaseModel):
    text: str = Field(max_length=4000)
    device_id: str
    capabilities: list[str] = Field(default_factory=list, max_length=100)


def create_app(assistant: IraAssistant | None = None, token: str | None = None) -> FastAPI:
    secret = token if token is not None else os.getenv("IRA_TOKEN", "")
    if len(secret) < 16:
        raise ValueError("IRA_TOKEN must be set to at least 16 characters.")
    selected = assistant

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        nonlocal selected
        if selected is None:
            selected = create_assistant()
        yield
        if selected is not None:
            close = getattr(getattr(selected.memory, "_store", None), "close", None)
            if close:
                close()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    def authorized(value: str | None) -> bool:
        return bool(value and value.startswith("Bearer ") and hmac.compare_digest(value[7:], secret))

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/chat")
    async def chat(body: ChatRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        if not authorized(authorization):
            raise HTTPException(status_code=401, detail="Unauthorized")
        if selected is None:
            raise HTTPException(status_code=503, detail="Assistant is starting")
        reply = await selected.handle(body.text, selected.owner_id, body.device_id, body.capabilities)
        return {"reply": reply.reply, "actions": reply.actions, "remembered": reply.remembered}

    @app.websocket("/v1/device")
    async def device_socket(socket: WebSocket) -> None:
        if not authorized(socket.headers.get("authorization")):
            await socket.close(code=1008)
            return
        await socket.accept()
        if selected is None:
            await socket.close(code=1011)
            return
        try:
            while True:
                data = await socket.receive_json()
                try:
                    body = ChatRequest.model_validate(data) if hasattr(ChatRequest, "model_validate") else ChatRequest.parse_obj(data)
                except Exception:
                    await socket.send_json({"error": "Invalid request"})
                    continue
                reply = await selected.handle(body.text, selected.owner_id, body.device_id, body.capabilities)
                await socket.send_json({"reply": reply.reply, "actions": reply.actions, "remembered": reply.remembered})
        except WebSocketDisconnect:
            return

    return app


def main() -> None:
    import uvicorn
    host = os.getenv("IRA_HOST", "127.0.0.1")
    port = int(os.getenv("IRA_PORT", "8765"))
    uvicorn.run(create_app(), host=host, port=port)
