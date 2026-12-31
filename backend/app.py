"""Authenticated, single-process web adapter for the existing research engine."""

import asyncio
import os
import secrets
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from research.firecrawl import firecrawl
from research.planning import valid_edit
from research.providers import hf_model, model_targets, output_limits
from research.runtime import Limits

from .demo import SAMPLES, demo_providers
from .sessions import TERMINAL, Registry

DEFAULTS = Limits(
    initial_tasks=1,
    total_tasks=3,
    additional_rounds=1,
    agent_steps=4,
    model_calls=16,
    tool_calls=8,
    seconds=420,
    call_timeout=90,
)
MAXIMUM = Limits(
    initial_tasks=4,
    total_tasks=8,
    additional_rounds=3,
    agent_steps=8,
    model_calls=50,
    tool_calls=24,
    seconds=900,
    call_timeout=120,
)
SessionId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]


class Start(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    topic: str = Field(min_length=1, max_length=500)
    mode: Literal["demo", "live"]
    limits: Limits = DEFAULTS

    @model_validator(mode="after")
    def check_limits(self):
        limits = self.limits
        if any(v > getattr(MAXIMUM, k) for k, v in limits.model_dump().items()):
            raise ValueError("Server ceiling exceeded")
        if (
            limits.initial_tasks > limits.total_tasks
            or limits.model_calls < 5
            or limits.agent_steps < 2
        ):
            raise ValueError("Not enough capacity")
        return self


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["approve", "edit", "reject"]
    plan: str | None = Field(default=None, min_length=1, max_length=600)


def live_providers(env):
    if not all(
        env.get(key, "").strip() for key in ("HF_TOKEN", "HF_MODEL_ID", "FIRECRAWL_API_KEY")
    ):
        return None
    try:
        targets, caps = model_targets(env), output_limits(env)
        backups = model_targets(env, fallback=True)
    except ValueError:
        return None

    def build(topic, limits):
        return (
            hf_model(env["HF_TOKEN"].strip(), targets, limits.call_timeout, caps, backups),
            partial(firecrawl, env["FIRECRAWL_API_KEY"].strip(), limits.call_timeout),
        )

    return build


def create_app(*, env=None, local_demo=False, demo_factory=demo_providers):
    env = os.environ if env is None else env
    token = secrets.token_urlsafe(32) if local_demo else env.get("APP_ACCESS_TOKEN", "").strip()
    if len(token) < 24 or not token.isascii() or any(c.isspace() for c in token):
        raise RuntimeError(
            "Set APP_ACCESS_TOKEN to at least 24 random ASCII characters without spaces."
        )
    live_factory = None if local_demo else live_providers(env)
    keep = int(env.get("WEB_SESSION_RETENTION", "12"))
    if not 1 <= keep <= 50:
        raise RuntimeError("WEB_SESSION_RETENTION must be 1 to 50.")
    registry = Registry(Path(env.get("WEB_ARCHIVE_DIR") or "runs/web"), keep)

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            await registry.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.registry = registry

    @app.middleware("http")
    async def protect(request: Request, call_next):
        path = request.url.path
        if path.startswith("/api/"):
            if path != "/api/local-demo":
                auth = request.headers.get("authorization", "")
                if not secrets.compare_digest(auth.encode(), f"Bearer {token}".encode()):
                    return JSONResponse({"detail": "Application access required."}, status_code=401)
            if request.method == "POST":
                length = request.headers.get("content-length", "")
                if not length.isdecimal() or len(length) > 5 or int(length) > 16384:
                    return JSONResponse(
                        {"detail": "Request too large or missing length."}, status_code=413
                    )
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; base-uri 'none'; "
            "form-action 'self'; frame-ancestors 'none'"
        )
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse(
            {"detail": "Invalid request. Check fields and resource limits."}, status_code=422
        )

    @app.get("/health")
    async def health():
        return {"status": "ok", "local_demo": local_demo}

    @app.post("/api/local-demo")
    async def bootstrap(request: Request):
        # Only the explicit loopback launcher can issue its *ephemeral demo-only*
        # credential. Never return the configured access token or enable live work.
        local = {"127.0.0.1", "localhost", "::1"}
        if (
            not local_demo
            or not request.client
            or request.client.host not in local
            or request.url.hostname not in local
            or request.headers.get("x-local-demo") != "1"
            or request.headers.get("origin") != f"http://{request.headers.get('host')}"
        ):
            raise HTTPException(404, "Not found.")
        return {"token": token}

    @app.get("/api/config")
    async def config():
        return {
            "limits": DEFAULTS,
            "maximum": MAXIMUM,
            "models": model_targets(env) if live_factory else {},
            "fallbacks": model_targets(env, fallback=True) if live_factory else {},
            "live": live_factory is not None,
            "samples": list(SAMPLES),
        }

    @app.get("/api/sessions")
    async def sessions():
        return [job.view() for job in reversed(registry.jobs.values())]

    @app.post("/api/sessions", status_code=202)
    async def start(spec: Start):
        factory = demo_factory if spec.mode == "demo" else live_factory
        if not factory:
            raise HTTPException(503, "Live providers are not configured on this server.")
        return registry.start(spec, factory(spec.topic, spec.limits)).view()

    @app.get("/api/sessions/{sid}")
    async def status(sid: SessionId):
        return registry.get(sid).view()

    @app.get("/api/sessions/{sid}/events")
    async def events(sid: SessionId, after: int = 0):
        job = registry.get(sid)
        if not 0 <= after <= len(job.events):
            raise HTTPException(422, "Invalid event cursor.")
        return {"events": job.events[after:], "next": len(job.events)}

    @app.post("/api/sessions/{sid}/plan")
    async def review(sid: SessionId, decision: Review):
        job = registry.get(sid)
        if job.state != "awaiting_approval" or not job.review or job.review.done():
            raise HTTPException(409, "This plan is not waiting for review.")
        if decision.action == "edit" and not decision.plan:
            raise HTTPException(422, "Enter a revised plan.")
        if decision.action != "reject" and decision.plan and decision.plan != job.plan:
            if not valid_edit(decision.plan, job.limits):
                raise HTTPException(
                    422, "Use a shorter plan limited to web search and reading public pages."
                )
            job.plan = decision.plan
        if decision.action != "edit":
            job.review.set_result(None if decision.action == "reject" else job.plan)
            if decision.action == "approve":
                job.state = "researching"
            else:
                await asyncio.shield(job.task)
        return job.view()

    @app.post("/api/sessions/{sid}/cancel")
    async def cancel(sid: SessionId):
        job = registry.get(sid)
        if job.state not in TERMINAL:
            await job.cancel()
        return job.view()

    def markdown(sid):
        job = registry.get(sid)
        if (
            job.state not in ("completed", "partially_completed")
            or not job.result
            or not job.result.report
        ):
            raise HTTPException(409, "No report is available.")
        return job.result.report

    @app.get("/api/sessions/{sid}/report")
    async def report(sid: SessionId):
        return {"markdown": markdown(sid)}

    @app.get("/api/sessions/{sid}/download")
    async def download(sid: SessionId):
        return Response(
            markdown(sid),
            media_type="text/markdown",
            headers={"Content-Disposition": f'attachment; filename="research-{sid}.md"'},
        )

    # Mount last so static files can never shadow the protected API or health route.
    dist = Path(__file__).resolve().parents[1] / "frontend" / "dist"
    if (dist / "index.html").is_file():
        app.mount("/", StaticFiles(directory=dist, html=True), name="workspace")
    return app
