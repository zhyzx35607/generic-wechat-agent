from __future__ import annotations

import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
from datetime import time as time_of_day
from hmac import compare_digest
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from ..channels.adapters import CLIChannel, WebChatChannel, WebhookChannel, WeixinChannelAdapter
from ..channels.base import ChannelRegistry, InboundMessage
from ..channels.runtime import BINDING, PersonalRuntime, configured_responder
from ..core.config import Config
from ..core.scheduler import QuietHours

ASSETS = Path(__file__).resolve().parents[1] / "assets" / "console"


class ChatInput(BaseModel):
    text: str = Field(min_length=1, max_length=16_000)
    message_id: str | None = Field(default=None, min_length=1, max_length=128)

    def message(self) -> InboundMessage:
        if self.message_id is None:
            return InboundMessage(self.text)
        return InboundMessage(self.text, self.message_id)


class WebhookInput(ChatInput):
    message_id: str = Field(min_length=1, max_length=128)


class FactInput(BaseModel):
    subject: str = Field(min_length=1, max_length=1_000)
    predicate: str = Field(min_length=1, max_length=1_000)
    object: str = Field(min_length=1, max_length=1_000)
    confidence: float = Field(default=1, ge=0, le=1)


class ReminderInput(BaseModel):
    content: str = Field(min_length=1, max_length=1_000)
    due_at: str | float
    recurrence_seconds: int = Field(default=0, ge=0, le=31_536_000)


class DocumentInput(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=500_000)


class ResearchInput(BaseModel):
    query: str = Field(min_length=1, max_length=1_000)
    follow_up: str | float | None = None


class ErasureInput(BaseModel):
    topic: str = Field(min_length=1, max_length=1_000)


class ApprovalInput(BaseModel):
    confirm: bool = Field(strict=True)


def quiet_hours_from_env() -> QuietHours | None:
    window = os.environ.get("G4W_QUIET_HOURS", "")
    if not window:
        return None
    start, end = window.split("-", 1)
    zone = ZoneInfo(os.environ.get("G4W_QUIET_TIMEZONE", "UTC"))
    return QuietHours(time_of_day.fromisoformat(start), time_of_day.fromisoformat(end), zone)


def create_app(
    *, config: Config | None = None, access_token: str | None = None,
    webhook_token: str | None = None, use_model: bool = False, runtime: PersonalRuntime | None = None,
) -> FastAPI:
    config = config or Config.load()
    access_token = os.environ.get("G4W_WEB_TOKEN", "") if access_token is None else access_token
    webhook_token = os.environ.get("G4W_WEBHOOK_TOKEN", "") if webhook_token is None else webhook_token
    runtime = runtime or PersonalRuntime(
        config.state_dir, timeline_dir=config.timeline_dir, quiet_hours=quiet_hours_from_env(),
        responder=configured_responder(config.conductor_model) if use_model else None,
    )
    registry = ChannelRegistry()
    web = WebChatChannel(runtime)
    webhook = WebhookChannel(runtime, webhook_token)
    registry.register(web)
    registry.register(webhook)
    registry.register(CLIChannel(runtime))
    registry.register(WeixinChannelAdapter(runtime))

    @asynccontextmanager
    async def lifespan(_):
        runtime.start()
        try:
            yield
        finally:
            await runtime.stop()

    app = FastAPI(title="G4W Local Console", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.runtime = runtime
    app.state.channels = registry
    if not access_token:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])

    @app.middleware("http")
    async def protect_browser(request: Request, call_next):
        origin = request.headers.get("origin")
        if origin and origin != f"{request.url.scheme}://{request.headers.get('host', '')}":
            return JSONResponse({"detail": "Cross-origin requests are disabled."}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        return response

    @app.exception_handler(ValueError)
    async def invalid_request(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_, exc):
        detail = [{key: issue[key] for key in ("loc", "msg", "type")} for issue in exc.errors()]
        return JSONResponse({"detail": detail}, status_code=422)

    @app.exception_handler(KeyError)
    async def not_found(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=404)

    async def require_web(request: Request):
        if not access_token:
            return
        scheme, _, candidate = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not compare_digest(candidate.encode(), access_token.encode()):
            raise HTTPException(401, detail="A valid console access token is required.", headers={"WWW-Authenticate": "Bearer"})

    async def require_webhook(request: Request):
        if not webhook.enabled:
            raise HTTPException(404, detail="Webhook integration is disabled.")
        if not webhook.authenticated(request.headers.get("authorization", "")):
            raise HTTPException(401, detail="A valid webhook token is required.", headers={"WWW-Authenticate": "Bearer"})

    web_access = [Depends(require_web)]
    webhook_access = [Depends(require_webhook)]

    @app.get("/")
    async def index():
        return FileResponse(ASSETS / "index.html")

    @app.get("/assets/{name}")
    async def asset(name: str):
        if name not in {"console.css", "console.js", "icon.svg"}:
            raise HTTPException(404)
        return FileResponse(ASSETS / name)

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.get("/api/info")
    async def info():
        return {"token_required": bool(access_token), "mode": "model" if runtime.responder else "offline"}

    @app.get("/api/state", dependencies=web_access)
    async def state():
        return runtime.snapshot()

    @app.post("/api/chat", dependencies=web_access)
    async def chat(body: ChatInput):
        return await registry.get("web").receive(body.message())

    @app.get("/api/events", dependencies=web_access)
    async def events(
        after: int = Query(default=0, ge=0, le=2**63 - 1), limit: int = Query(default=100, ge=1, le=100),
        recent: bool = False,
    ):
        return {"events": runtime.journal.events(after, limit, recent=recent)}

    @app.get("/api/stream", dependencies=web_access)
    async def stream(
        request: Request, after: int = Query(default=0, ge=0, le=2**63 - 1),
        once: bool = False,
    ):
        last_event = request.headers.get("last-event-id", "")
        if last_event.isascii() and last_event.isdecimal() and len(last_event) <= 19:
            after = max(after, min(int(last_event), 2**63 - 1))

        async def generate():
            cursor = after
            deadline = time.monotonic() + 30
            heartbeat = time.monotonic()
            while not await request.is_disconnected():
                batch = web.events(cursor)
                for event in batch:
                    cursor = event["id"]
                    yield f"id: {cursor}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
                if once or time.monotonic() >= deadline:
                    return
                if time.monotonic() - heartbeat >= 10:
                    yield ": keepalive\n\n"
                    heartbeat = time.monotonic()
                if len(batch) < 100:
                    await asyncio.sleep(0.5)
        return StreamingResponse(generate(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

    @app.post("/api/memory", status_code=201, dependencies=web_access)
    async def remember(body: FactInput):
        return runtime.remember(body.subject, body.predicate, body.object, confidence=body.confidence)

    @app.post("/api/memory/erase", status_code=202, dependencies=web_access)
    async def erase(body: ErasureInput):
        return {"run_id": runtime.request_erasure(body.topic)}

    @app.post("/api/reminders", status_code=201, dependencies=web_access)
    async def schedule(body: ReminderInput):
        return runtime.schedule(body.content, body.due_at, body.recurrence_seconds)

    @app.delete("/api/reminders/{job_id}", dependencies=web_access)
    async def cancel_reminder(job_id: str):
        return runtime.schedules.cancel(BINDING, job_id)

    @app.post("/api/documents", status_code=201, dependencies=web_access)
    async def ingest(body: DocumentInput):
        return runtime.knowledge.upsert(body.name, body.text)

    @app.get("/api/search", dependencies=web_access)
    async def search(q: str = Query(min_length=1, max_length=512), limit: int = Query(default=8, ge=1, le=25)):
        return {"hits": runtime.knowledge.search(q, limit)}

    @app.post("/api/workflows", status_code=202, dependencies=web_access)
    async def research(body: ResearchInput):
        return {"run_id": runtime.research(body.query, body.follow_up)}

    @app.get("/api/workflows/{run_id}", dependencies=web_access)
    async def workflow(run_id: str):
        return runtime.dag.snapshot(run_id)

    @app.post("/api/workflows/{run_id}/approve", status_code=202, dependencies=web_access)
    async def approve(run_id: str, body: ApprovalInput):
        if not body.confirm:
            raise HTTPException(400, detail="Explicit confirmation is required.")
        runtime.approve_erasure(run_id)
        return {"run_id": run_id}

    @app.post("/api/workflows/{run_id}/cancel", dependencies=web_access)
    async def cancel(run_id: str):
        runtime.dag.cancel(run_id)
        return runtime.dag.snapshot(run_id)

    @app.post("/webhook/messages", dependencies=webhook_access)
    async def webhook_chat(body: WebhookInput):
        return await registry.get("webhook").receive(body.message())

    @app.get("/webhook/events", dependencies=webhook_access)
    async def webhook_events(after: int = Query(default=0, ge=0, le=2**63 - 1)):
        return {"events": webhook.events(after)}

    return app
