"""HTTP layer: validates input, checks tokens, streams live updates."""

import asyncio
import hmac
import json
import logging
import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.concurrency import run_in_threadpool
from starlette.staticfiles import StaticFiles

from .config import load_policy
from .service import GateError, GateService
from .store import Action, Store

LOG_PREFIX = "[GateApi]"
MAX_ARGS_BYTES = 8_000
STATIC = Path(__file__).parent / "static"


class SubmitBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent: str = Field(min_length=1, max_length=80)
    tool: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_.\-]+$")
    args: dict[str, Any] = {}
    reason: str = Field(default="", max_length=500)

    @field_validator("args")
    @classmethod
    def _small(cls, v: dict[str, Any]) -> dict[str, Any]:
        if len(json.dumps(v)) > MAX_ARGS_BYTES:
            raise ValueError("args too large")
        return v


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approve: bool
    args_hash: str


def parse_reviewers(raw: str) -> dict[str, str]:
    """'siva:token1,asha:token2' -> {name: token}. Two people must never share a token."""
    pairs = [p.strip().partition(":") for p in raw.split(",") if p.strip()]
    out = {name: token for name, _, token in pairs}
    if not out or not all(n and t for n, t in out.items()) or len({*out.values()}) != len(pairs):
        raise ValueError("GATE_REVIEWERS must be name:token pairs with unique names and tokens")
    return out


def for_agent(a: Action) -> dict[str, Any]:
    return {"id": a.id, "status": a.status, "tool": a.tool, "args": a.args}


def for_reviewer(a: Action) -> dict[str, Any]:
    """Must never hint that a request is a planted test."""
    keys = ("id", "agent", "tool", "args", "args_hash", "reason", "risk", "status", "created")
    out = {k: getattr(a, k) for k in keys}
    out["created"] = a.created // 60 * 60  # to the minute: a test is planted right after a real request, which would show
    return out


def create_app(service: GateService, agent_token: str, reviewers: dict[str, str], logger: logging.Logger) -> FastAPI:
    if not agent_token or agent_token in reviewers.values():
        raise ValueError("GATE_AGENT_TOKEN must be set and differ from every reviewer token")
    app = FastAPI(title="Attention gate", docs_url=None, redoc_url=None)

    def bearer(authorization: Annotated[str, Header()] = "") -> bytes:
        return authorization.removeprefix("Bearer ").encode()

    def agent(token: Annotated[bytes, Depends(bearer)]) -> None:
        if not hmac.compare_digest(token, agent_token.encode()):
            raise HTTPException(401, "Bad agent token")

    def reviewer(token: Annotated[bytes, Depends(bearer)]) -> str:
        for name, expected in reviewers.items():
            if hmac.compare_digest(token, expected.encode()):
                return name
        raise HTTPException(401, "Bad reviewer token")

    Reviewer = Annotated[str, Depends(reviewer)]

    @app.exception_handler(GateError)
    async def _gate_error(request: Request, exc: GateError) -> JSONResponse:
        cid = request.headers.get("x-correlation-id") or uuid.uuid4().hex
        logger.warning("%s %s %s correlation_id=%s", LOG_PREFIX, exc.status, exc, cid)
        return JSONResponse({"detail": str(exc)}, exc.status, {"x-correlation-id": cid})

    @app.post("/v1/actions", dependencies=[Depends(agent)])
    def submit(body: SubmitBody) -> dict[str, Any]:
        return for_agent(service.submit(body.agent, body.tool, body.args, body.reason))

    @app.get("/v1/actions/{action_id}", dependencies=[Depends(agent)])
    def status(action_id: str) -> dict[str, Any]:
        return for_agent(service.get(action_id))

    @app.post("/v1/actions/{action_id}/claim", dependencies=[Depends(agent)])
    def claim(action_id: str) -> dict[str, Any]:
        return for_agent(service.claim(action_id))

    @app.post("/v1/actions/{action_id}/withdraw", dependencies=[Depends(agent)])
    def withdraw(action_id: str) -> dict[str, str]:
        service.withdraw(action_id)
        return {"status": "ok"}

    @app.post("/v1/actions/{action_id}/decision")
    def decide(action_id: str, body: DecisionBody, who: Reviewer) -> dict[str, Any]:
        return asdict(service.decide(who, action_id, body.approve, body.args_hash))

    @app.post("/v1/suggestions/{tool}/accept")
    def accept(tool: str, who: Reviewer) -> dict[str, str]:
        service.accept_suggestion(who, tool)
        return {"status": "ok"}

    def snapshot(who: str) -> str:
        v = service.view(who)
        return json.dumps({
            "reviewer": who, "solo": len(reviewers) == 1, "attention": asdict(v.attention), "tests": v.tests,
            "pace": [asdict(d) for d in v.pace], "fast_seconds": v.fast_seconds,
            "queue": [for_reviewer(a) for a in v.queue], "events": [asdict(e) for e in v.events],
            "suggestions": [{"tool": t, "count": n} for t, n in v.suggestions],
        })

    @app.get("/v1/stream")
    async def stream(who: Reviewer) -> StreamingResponse:
        async def feed() -> AsyncIterator[str]:
            seen, idle = -1, 0.0
            while True:
                if service.version != seen:
                    seen, idle = service.version, 0.0
                    yield f"data: {await run_in_threadpool(snapshot, who)}\n\n"
                elif idle >= 15:
                    idle = 0.0
                    yield ": keep-alive\n\n"
                await asyncio.sleep(0.2)
                idle += 0.2

        return StreamingResponse(feed(), media_type="text/event-stream", headers={"cache-control": "no-store"})

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/")
    def page() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    return app


def from_env() -> FastAPI:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
    logger = logging.getLogger("attention_gate")
    policy = load_policy(Path(os.environ.get("GATE_POLICY", "policy.toml")))
    reviewers = parse_reviewers(os.environ["GATE_REVIEWERS"])
    service = GateService(Store(os.environ.get("GATE_DB", "gate.db")), policy, logger, solo=len(reviewers) == 1)
    return create_app(service, os.environ["GATE_AGENT_TOKEN"], reviewers, logger)
