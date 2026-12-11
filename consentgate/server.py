"""ConsentGate HTTP gateway (FastAPI).

Endpoints are grouped in three layers:

* ``/api/v1/gate/*``      — the check an agent calls before acting
* ``/api/v1/requests/*``  — the human approval queue
* ``/api/v1/audit|policies|stats|events`` — operations & observability

The dashboard is served from ``/`` so a single process is a complete demo.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .gateway import ConsentGate, RequestNotFound, RequestStateError
from .models import GateRequest
from .tools import DEMO_TOOLS

STATIC_DIR = Path(__file__).resolve().parent / "static"
_EVENT_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")


# ---------------------------------------------------------------------------
# request bodies
# ---------------------------------------------------------------------------
class CallBody(BaseModel):
    tool: str = Field(min_length=1, max_length=128)
    params: dict[str, Any] = Field(default_factory=dict)
    agent: str = Field(default="demo-agent", max_length=128)
    session_id: str | None = Field(default=None, max_length=128)
    wait: bool = True
    timeout_seconds: float | None = Field(default=None, ge=0.05, le=300)
    metadata: dict[str, Any] = Field(default_factory=dict)


class InvokeBody(CallBody):
    execute: bool = True


class ApprovalBody(BaseModel):
    reviewer: str = Field(default="human-reviewer", max_length=128)
    note: str | None = Field(default=None, max_length=500)


class RuleToggleBody(BaseModel):
    enabled: bool


def _to_gate_request(body: CallBody) -> GateRequest:
    return GateRequest(
        tool=body.tool,
        params=body.params,
        agent=body.agent,
        session_id=body.session_id,
        wait=body.wait,
        timeout_seconds=body.timeout_seconds,
        metadata=body.metadata,
    )


# ---------------------------------------------------------------------------
# app factory
# ---------------------------------------------------------------------------
def create_app(policy_path: str | Path | None = None, settings: dict[str, Any] | None = None) -> FastAPI:
    policy = policy_path or os.environ.get("CONSENTGATE_POLICY")
    gateway = ConsentGate(policy, settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        sweeper = asyncio.create_task(gateway.expire_loop())
        try:
            yield
        finally:
            sweeper.cancel()
            try:
                await sweeper
            except asyncio.CancelledError:  # pragma: no cover
                pass

    app = FastAPI(
        title="ConsentGate MCP Gateway",
        version=__version__,
        description=(
            "Policy-driven human-in-the-loop security gateway for MCP and AI agents. "
            "Every tool call is judged ALLOW / ASK / BLOCK before it is executed."
        ),
        lifespan=lifespan,
    )
    app.state.gateway = gateway
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    def get_gateway() -> ConsentGate:
        return app.state.gateway

    # -- dashboard ------------------------------------------------------
    @app.get("/", include_in_schema=False)
    async def dashboard() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/healthz")
    async def healthz(gw: ConsentGate = Depends(get_gateway)) -> dict[str, Any]:
        return {"status": "ok", "version": __version__, **gw.stats_snapshot()}

    # -- catalogue ------------------------------------------------------
    @app.get("/api/v1/tools")
    async def list_tools() -> dict[str, Any]:
        return {"tools": [tool.to_dict() for tool in DEMO_TOOLS.values()]}

    # -- gate -----------------------------------------------------------
    @app.post("/api/v1/gate/evaluate")
    async def gate_evaluate(body: CallBody, gw: ConsentGate = Depends(get_gateway)) -> dict[str, Any]:
        """Judge a call. Returns ALLOW, BLOCK, or ASK (+ approval outcome when waiting)."""
        return await gw.evaluate(_to_gate_request(body))

    @app.post("/api/v1/gate/invoke")
    async def gate_invoke(body: InvokeBody, gw: ConsentGate = Depends(get_gateway)) -> dict[str, Any]:
        """Judge a call and execute the tool when policy permits it."""
        gate_request = _to_gate_request(body)
        gate_request.execute = body.execute
        return await gw.invoke(gate_request)

    # -- approval queue -------------------------------------------------
    @app.get("/api/v1/requests")
    async def list_requests(
        status: str = Query(default="all"),
        limit: int = Query(default=100, ge=1, le=500),
        gw: ConsentGate = Depends(get_gateway),
    ) -> dict[str, Any]:
        items = [gw.public_request(item) for item in gw.list_requests(status, limit)]
        return {"count": len(items), "requests": items}

    @app.get("/api/v1/requests/{request_id}")
    async def get_request(request_id: str, gw: ConsentGate = Depends(get_gateway)) -> dict[str, Any]:
        try:
            return gw.public_request(gw.get_request(request_id))
        except RequestNotFound as exc:
            raise HTTPException(status_code=404, detail=f"Request '{request_id}' not found") from exc

    @app.post("/api/v1/requests/{request_id}/approve")
    async def approve(
        request_id: str,
        body: ApprovalBody | None = None,
        gw: ConsentGate = Depends(get_gateway),
    ) -> dict[str, Any]:
        body = body or ApprovalBody()
        try:
            request = await gw.approve(request_id, body.reviewer, body.note)
        except RequestNotFound as exc:
            raise HTTPException(status_code=404, detail=f"Request '{request_id}' not found") from exc
        except RequestStateError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"ok": True, "request": gw.public_request(request)}

    @app.post("/api/v1/requests/{request_id}/reject")
    async def reject(
        request_id: str,
        body: ApprovalBody | None = None,
        gw: ConsentGate = Depends(get_gateway),
    ) -> dict[str, Any]:
        body = body or ApprovalBody()
        try:
            request = await gw.reject(request_id, body.reviewer, body.note)
        except RequestNotFound as exc:
            raise HTTPException(status_code=404, detail=f"Request '{request_id}' not found") from exc
        except RequestStateError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"ok": True, "request": gw.public_request(request)}

    # -- live events ----------------------------------------------------
    @app.get("/api/v1/events")
    async def events(request: Request, gw: ConsentGate = Depends(get_gateway)) -> StreamingResponse:
        queue = gw.subscribe()

        async def stream():
            try:
                yield _sse("hello", {"version": __version__, "stats": gw.stats_snapshot()})
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        event, payload = await asyncio.wait_for(queue.get(), timeout=15)
                    except asyncio.TimeoutError:
                        yield ": keep-alive\n\n"
                        continue
                    yield _sse(event, payload)
            finally:
                gw.unsubscribe(queue)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    # -- audit ----------------------------------------------------------
    @app.get("/api/v1/audit")
    async def audit(
        limit: int = Query(default=100, ge=1, le=1000),
        event: str | None = None,
        tool: str | None = None,
        decision: str | None = None,
        since_seq: int | None = None,
        gw: ConsentGate = Depends(get_gateway),
    ) -> dict[str, Any]:
        entries = gw.audit_list(limit=limit, event=event, tool=tool, decision=decision, since_seq=since_seq)
        return {
            "count": len(entries),
            "total": len(gw.audit),
            "entries": [entry.model_dump(mode="json") for entry in entries],
            "chain": gw.verify_audit(),
        }

    @app.get("/api/v1/audit/verify")
    async def verify_audit(gw: ConsentGate = Depends(get_gateway)) -> dict[str, Any]:
        return gw.verify_audit()

    # -- policies -------------------------------------------------------
    @app.get("/api/v1/policies")
    async def policies(gw: ConsentGate = Depends(get_gateway)) -> dict[str, Any]:
        return gw.engine.to_dict()

    @app.post("/api/v1/policies/reload")
    async def reload_policies(gw: ConsentGate = Depends(get_gateway)) -> dict[str, Any]:
        try:
            return gw.reload_policy()
        except Exception as exc:  # PolicyError or IO error
            raise HTTPException(status_code=400, detail=f"Policy reload failed: {exc}") from exc

    @app.post("/api/v1/policies/rules/{rule_id}")
    async def toggle_rule(
        rule_id: str,
        body: RuleToggleBody,
        gw: ConsentGate = Depends(get_gateway),
    ) -> dict[str, Any]:
        try:
            return gw.toggle_rule(rule_id, body.enabled)
        except RequestNotFound as exc:
            raise HTTPException(status_code=404, detail=f"Rule '{rule_id}' not found") from exc

    # -- stats & demo helpers -------------------------------------------
    @app.get("/api/v1/stats")
    async def stats(gw: ConsentGate = Depends(get_gateway)) -> dict[str, Any]:
        return gw.stats_snapshot()

    @app.post("/api/v1/demo/reset")
    async def reset_demo(gw: ConsentGate = Depends(get_gateway)) -> dict[str, Any]:
        gw.reset()
        return {"ok": True, "stats": gw.stats_snapshot()}

    return app


def _sse(event: str, payload: Any) -> str:
    name = event if _EVENT_NAME.match(event) else "message"
    data = json.dumps(payload, ensure_ascii=False, default=str)
    return f"event: {name}\ndata: {data}\n\n"


def main() -> None:  # pragma: no cover - process entry point
    host = os.environ.get("CONSENTGATE_HOST", "127.0.0.1")
    port = int(os.environ.get("CONSENTGATE_PORT", "8000"))
    uvicorn.run("consentgate.server:create_app", factory=True, host=host, port=port, log_level="info")


if __name__ == "__main__":  # pragma: no cover
    main()
