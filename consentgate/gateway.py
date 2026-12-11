"""ConsentGate core: policy evaluation, approval queue, audit trail, events.

The gateway is the single place where an agent's intended tool call is judged.
It answers one question for every call — *may this run without a human?* — and
records the answer in a hash-chained audit log.

Everything is in-memory on purpose: the MVP has no database, no background
workers and no external services, so it starts instantly and is trivial to
reason about during a demo.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .models import ApprovalRequest, AuditEntry, Decision, GateRequest, RequestStatus, RuleHit, utcnow
from .policy import PolicyEngine, PolicyError
from .security import GENESIS_HASH, chain_hash, iso_utc, redact_params
from .tools import DEMO_TOOLS, ToolError, run_tool

PENDING = RequestStatus.PENDING
APPROVED = RequestStatus.APPROVED
REJECTED = RequestStatus.REJECTED
EXPIRED = RequestStatus.EXPIRED


class RequestNotFound(KeyError):
    pass


class RequestStateError(RuntimeError):
    pass


class ConsentGate:
    """In-memory policy gateway with a human approval queue."""

    def __init__(self, policy_path: str | Path | None = None, settings: dict[str, Any] | None = None):
        self.engine = PolicyEngine.from_path(policy_path)
        self.settings: dict[str, Any] = {
            "approval_timeout_seconds": 30.0,
            "approval_ttl_seconds": 900.0,
            "max_pending_requests": 200,
            "max_resolved_requests": 500,
            "max_audit_entries": 5000,
        }
        self.settings.update(self.engine.settings or {})
        if settings:
            self.settings.update(settings)

        self.requests: dict[str, ApprovalRequest] = {}
        self.audit: list[AuditEntry] = []
        self.subscribers: set[asyncio.Queue[str]] = set()
        self._waiters: dict[str, asyncio.Future[str]] = {}
        self.stats: Counter[str] = Counter()
        self.started_at = utcnow()

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------
    async def evaluate(self, gate: GateRequest) -> dict[str, Any]:
        """Judge a call without executing it (may still block on a human)."""
        return await self._handle(gate, execute=False)

    async def invoke(self, gate: GateRequest) -> dict[str, Any]:
        """Judge a call and execute the tool when policy allows it."""
        return await self._handle(gate, execute=True)

    async def approve(self, request_id: str, reviewer: str = "human-reviewer", note: str | None = None) -> ApprovalRequest:
        request = self._get_request(request_id)
        if request.status is not PENDING:
            raise RequestStateError(f"Request {request_id} is already {request.status.value}")
        request.status = APPROVED
        request.resolved_at = utcnow()
        request.reviewer = reviewer
        request.note = note
        self.stats["approved"] += 1
        self._audit(
            "request.approved",
            tool=request.tool,
            decision=Decision.ASK.value,
            status=APPROVED.value,
            agent=request.agent,
            request_id=request.id,
            summary=f"Approved by {reviewer}" + (f" — {note}" if note else ""),
            params=request.params,
        )
        if request.execute_on_approval:
            self._execute_deferred(request)
        self._publish("request.approved", self.public_request(request))
        self._resolve_waiter(request.id, APPROVED.value)
        return request

    async def reject(self, request_id: str, reviewer: str = "human-reviewer", note: str | None = None) -> ApprovalRequest:
        request = self._get_request(request_id)
        if request.status is not PENDING:
            raise RequestStateError(f"Request {request_id} is already {request.status.value}")
        request.status = REJECTED
        request.resolved_at = utcnow()
        request.reviewer = reviewer
        request.note = note
        self.stats["rejected"] += 1
        self._audit(
            "request.rejected",
            tool=request.tool,
            decision=Decision.ASK.value,
            status=REJECTED.value,
            agent=request.agent,
            request_id=request.id,
            summary=f"Rejected by {reviewer}" + (f" — {note}" if note else ""),
            params=request.params,
        )
        self._publish("request.rejected", self.public_request(request))
        self._resolve_waiter(request.id, REJECTED.value)
        return request

    def get_request(self, request_id: str) -> ApprovalRequest:
        return self._get_request(request_id)

    def list_requests(self, status: str | None = None, limit: int = 100) -> list[ApprovalRequest]:
        items = list(self.requests.values())
        if status and status != "all":
            wanted = [part.strip().lower() for part in status.split(",")]
            items = [item for item in items if item.status.value in wanted]
        items.sort(key=lambda item: item.created_at, reverse=True)
        return items[:limit]

    def audit_list(
        self,
        limit: int = 100,
        event: str | None = None,
        tool: str | None = None,
        decision: str | None = None,
        since_seq: int | None = None,
    ) -> list[AuditEntry]:
        items = self.audit
        if event:
            items = [item for item in items if item.event.startswith(event)]
        if tool:
            items = [item for item in items if item.tool == tool]
        if decision:
            items = [item for item in items if (item.decision or "").upper() == decision.upper()]
        if since_seq is not None:
            items = [item for item in items if item.seq > since_seq]
        return list(reversed(items))[:limit]

    def verify_audit(self) -> dict[str, Any]:
        prev = GENESIS_HASH
        for expected_seq, entry in enumerate(self.audit, start=1):
            body = _entry_body(entry)
            if entry.seq != expected_seq or entry.prev_hash != prev or chain_hash(prev, body) != entry.hash:
                return {"valid": False, "entries": len(self.audit), "broken_at": entry.seq}
            prev = entry.hash
        return {"valid": True, "entries": len(self.audit), "head": prev, "broken_at": None}

    def stats_snapshot(self) -> dict[str, Any]:
        pending = sum(1 for item in self.requests.values() if item.status is PENDING)
        return {
            "total": self.stats.get("total", 0),
            "allow": self.stats.get("allow", 0),
            "ask": self.stats.get("ask", 0),
            "block": self.stats.get("block", 0),
            "pending": pending,
            "approved": self.stats.get("approved", 0),
            "rejected": self.stats.get("rejected", 0),
            "expired": self.stats.get("expired", 0),
            "executed": self.stats.get("executed", 0),
            "audit_entries": len(self.audit),
            "chain_valid": self.verify_audit()["valid"],
            "policy_version": self.engine.version,
            "uptime_seconds": round((utcnow() - self.started_at).total_seconds(), 1),
        }

    def reload_policy(self, path: str | Path | None = None) -> dict[str, Any]:
        self.engine.reload(path)
        self._audit(
            "policy.reloaded",
            summary=f"Policy reloaded from {self.engine.source} (version {self.engine.version})",
        )
        self._publish("policy.reloaded", self.engine.to_dict())
        return self.engine.to_dict()

    def toggle_rule(self, rule_id: str, enabled: bool) -> dict[str, Any]:
        try:
            rule = self.engine.set_enabled(rule_id, enabled)
        except KeyError as exc:
            raise RequestNotFound(rule_id) from exc
        self._audit(
            "policy.rule_toggled",
            decision=rule.decision,
            summary=f"Rule '{rule_id}' {'enabled' if enabled else 'disabled'}",
        )
        view = next(item for item in self.engine.rules_view() if item["id"] == rule_id)
        self._publish("policy.updated", self.engine.to_dict())
        return view

    def reset(self) -> None:
        """Clear the queue and audit trail (demo helper)."""
        for waiter in self._waiters.values():
            if not waiter.done():
                waiter.set_result(EXPIRED.value)
        self._waiters.clear()
        self.requests.clear()
        self.stats.clear()
        self.audit = []
        self.engine.hit_counts = {}
        self._audit("demo.reset", summary="Demo state reset")
        self._publish("demo.reset", {"ok": True})

    # ------------------------------------------------------------------
    # events (SSE fan-out)
    # ------------------------------------------------------------------
    def subscribe(self) -> asyncio.Queue[str]:
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=512)
        self.subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[str]) -> None:
        self.subscribers.discard(queue)

    def _publish(self, event: str, payload: Any) -> None:
        for queue in list(self.subscribers):
            try:
                queue.put_nowait((event, payload))
            except asyncio.QueueFull:
                self.subscribers.discard(queue)

    def drain_events(self, queue: asyncio.Queue) -> list[tuple[str, Any]]:
        """Pop everything queued for this subscriber (used by tests)."""
        events = []
        while not queue.empty():
            events.append(queue.get_nowait())
        return events

    def public_request(self, request: ApprovalRequest) -> dict[str, Any]:
        """Serialise a request for the API/SSE, masking sensitive parameters."""
        payload = request.model_dump(mode="json")
        payload["params"] = redact_params(request.params)
        return payload

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------
    async def _handle(self, gate: GateRequest, execute: bool) -> dict[str, Any]:
        started = time.perf_counter()
        verdict = self.engine.evaluate(gate.tool, gate.params)
        evaluation_ms = round((time.perf_counter() - started) * 1000, 3)

        self.stats["total"] += 1
        self.stats[verdict.decision.lower()] += 1
        hits = [RuleHit(**hit.to_dict()) for hit in verdict.hits]

        base: dict[str, Any] = {
            "tool": gate.tool,
            "agent": gate.agent,
            "params": redact_params(gate.params),
            "decision": verdict.decision,
            "risk": verdict.risk,
            "reason": verdict.reason,
            "matched_rules": [hit.model_dump() for hit in hits],
            "policy_version": verdict.policy_version,
            "evaluation_ms": evaluation_ms,
            "request_id": None,
            "outcome": None,
            "allowed": False,
            "requires_approval": verdict.decision == Decision.ASK.value,
            "executed": False,
            "result": None,
            "error": None,
            "waited_ms": 0.0,
            "created_at": utcnow().isoformat(),
        }

        self._audit(
            "gate.evaluate",
            tool=gate.tool,
            decision=verdict.decision,
            status=verdict.decision.lower(),
            agent=gate.agent,
            summary=verdict.reason,
            params=gate.params,
        )
        self._publish("decision", {
            "tool": gate.tool,
            "decision": verdict.decision,
            "risk": verdict.risk,
            "reason": verdict.reason,
            "rule": (hits[0].id if hits else None),
            "agent": gate.agent,
            "evaluation_ms": evaluation_ms,
            "at": base["created_at"],
        })

        # ---- BLOCK: stop here -----------------------------------------
        if verdict.decision == Decision.BLOCK.value:
            base["outcome"] = "blocked"
            base["error"] = verdict.reason
            self._publish("gate.blocked", base)
            return base

        # ---- ALLOW: run the tool if asked ------------------------------
        if verdict.decision == Decision.ALLOW.value:
            base["allowed"] = True
            base["outcome"] = "allowed"
            if execute:
                self._execute(base, gate.tool, gate.params, gate.agent, request_id=None)
            self._publish("gate.allowed", base)
            return base

        # ---- ASK: enqueue for a human ---------------------------------
        pending = sum(1 for item in self.requests.values() if item.status is PENDING)
        if pending >= int(self.settings["max_pending_requests"]):
            base["outcome"] = "throttled"
            base["error"] = (
                f"Approval queue is full ({pending} pending); request rejected to protect the reviewer."
            )
            self._audit(
                "gate.throttled",
                tool=gate.tool,
                decision=verdict.decision,
                status="throttled",
                agent=gate.agent,
                summary=base["error"],
                params=gate.params,
            )
            self._publish("gate.throttled", base)
            return base

        request = self._create_request(gate, verdict)
        base["request_id"] = request.id
        self._publish("request.created", self.public_request(request))

        if not gate.wait:
            if execute:
                request.execute_on_approval = True
            base["outcome"] = "pending"
            base["error"] = None
            return base

        timeout = float(gate.timeout_seconds or self.settings["approval_timeout_seconds"])
        wait_started = time.perf_counter()
        outcome = await self._wait_for_decision(request, timeout)
        base["waited_ms"] = round((time.perf_counter() - wait_started) * 1000, 1)
        request = self._get_request(request.id)
        base["outcome"] = outcome

        if outcome == APPROVED.value:
            base["allowed"] = True
            if execute and not request.execute_on_approval:
                self._execute(base, gate.tool, gate.params, gate.agent, request_id=request.id)
            elif request.executed:
                base["executed"] = True
                base["result"] = request.result
        else:
            base["allowed"] = False
            base["error"] = (
                "Rejected by human reviewer" if outcome == REJECTED.value
                else "Approval timed out — the call was not executed"
            )
        return base

    def _create_request(self, gate: GateRequest, verdict) -> ApprovalRequest:
        ttl = float(self.settings["approval_ttl_seconds"])
        now = utcnow()
        request = ApprovalRequest(
            id=f"req_{uuid.uuid4().hex[:10]}",
            tool=gate.tool,
            params=dict(gate.params),
            agent=gate.agent,
            session_id=gate.session_id,
            risk=verdict.risk,
            reason=verdict.reason,
            matched_rules=[RuleHit(**hit.to_dict()) for hit in verdict.hits],
            created_at=now,
            expires_at=now + timedelta(seconds=ttl),
        )
        self.requests[request.id] = request
        self._audit(
            "request.created",
            tool=gate.tool,
            decision=verdict.decision,
            status=PENDING.value,
            agent=gate.agent,
            request_id=request.id,
            summary=f"Awaiting human approval — {verdict.reason}",
            params=gate.params,
        )
        self._prune_requests()
        return request

    async def _wait_for_decision(self, request: ApprovalRequest, timeout: float) -> str:
        if request.status is not PENDING:
            return request.status.value
        loop = asyncio.get_running_loop()
        waiter: asyncio.Future[str] = loop.create_future()
        self._waiters[request.id] = waiter
        try:
            return await asyncio.wait_for(asyncio.shield(waiter), timeout=timeout)
        except asyncio.TimeoutError:
            await self._expire(request)
            return self._get_request(request.id).status.value
        finally:
            self._waiters.pop(request.id, None)

    def _resolve_waiter(self, request_id: str, status: str) -> None:
        waiter = self._waiters.get(request_id)
        if waiter and not waiter.done():
            waiter.set_result(status)

    async def _expire(self, request: ApprovalRequest) -> None:
        if request.status is not PENDING:
            return
        request.status = EXPIRED
        request.resolved_at = utcnow()
        self.stats["expired"] += 1
        self._audit(
            "request.expired",
            tool=request.tool,
            decision=Decision.ASK.value,
            status=EXPIRED.value,
            agent=request.agent,
            request_id=request.id,
            summary="Approval window elapsed; the call was not executed",
            params=request.params,
        )
        self._publish("request.expired", self.public_request(request))

    async def expire_loop(self, interval: float = 5.0) -> None:
        """Background sweeper that expires stale approval requests."""
        while True:
            try:
                await asyncio.sleep(interval)
                now = utcnow()
                for request in list(self.requests.values()):
                    if request.status is PENDING and request.expires_at <= now:
                        await self._expire(request)
            except asyncio.CancelledError:  # pragma: no cover - shutdown path
                raise
            except Exception:  # pragma: no cover - never kill the sweeper
                continue

    def _execute(self, base: dict[str, Any], tool: str, params: dict[str, Any], agent: str, request_id: str | None) -> None:
        try:
            result = run_tool(tool, params)
        except Exception as exc:  # ToolError or a handler bug: never 500 the agent
            message = str(exc) or exc.__class__.__name__
            base["error"] = message
            base["outcome"] = "error"
            self._audit("tool.error", tool=tool, agent=agent, request_id=request_id, summary=message, params=params)
            return
        base["executed"] = True
        base["result"] = result
        base["outcome"] = base.get("outcome") or "allowed"
        self.stats["executed"] += 1
        self._audit("tool.executed", tool=tool, agent=agent, request_id=request_id,
                    summary=f"Executed {tool} successfully", params=params)
        self._publish("tool.executed", {"tool": tool, "result": result, "request_id": request_id})

    def _execute_deferred(self, request: ApprovalRequest) -> None:
        holder: dict[str, Any] = {}
        self._execute(holder, request.tool, request.params, request.agent, request.id)
        request.executed = bool(holder.get("executed"))
        request.result = holder.get("result")
        request.error = holder.get("error")

    def _get_request(self, request_id: str) -> ApprovalRequest:
        request = self.requests.get(request_id)
        if request is None:
            raise RequestNotFound(request_id)
        return request

    def _prune_requests(self) -> None:
        cap = int(self.settings["max_resolved_requests"])
        resolved = [item for item in self.requests.values() if item.status is not PENDING]
        if len(resolved) <= cap:
            return
        resolved.sort(key=lambda item: item.resolved_at or item.created_at)
        for item in resolved[: len(resolved) - cap]:
            self.requests.pop(item.id, None)

    # ------------------------------------------------------------------
    # audit
    # ------------------------------------------------------------------
    def _audit(
        self,
        event: str,
        *,
        tool: str | None = None,
        decision: str | None = None,
        status: str | None = None,
        agent: str | None = None,
        request_id: str | None = None,
        summary: str = "",
        params: dict[str, Any] | None = None,
    ) -> AuditEntry:
        seq = len(self.audit) + 1
        prev_hash = self.audit[-1].hash if self.audit else GENESIS_HASH
        now = utcnow()
        body = {
            "seq": seq,
            "id": f"aud_{uuid.uuid4().hex[:12]}",
            "timestamp": iso_utc(now),
            "event": event,
            "summary": summary,
            "tool": tool,
            "decision": decision,
            "status": status,
            "agent": agent,
            "request_id": request_id,
            "params": redact_params(params) if params is not None else None,
        }
        entry_kwargs = dict(body)
        entry_kwargs["timestamp"] = now
        entry = AuditEntry(**entry_kwargs, prev_hash=prev_hash, hash=chain_hash(prev_hash, body))
        self.audit.append(entry)
        if len(self.audit) > int(self.settings["max_audit_entries"]):
            self.audit = self.audit[-int(self.settings["max_audit_entries"]):]
            # Re-chain the retained window so verification still holds.
            self._rechain()
        self._publish("audit", entry.model_dump(mode="json"))
        return entry

    def _rechain(self) -> None:
        prev = GENESIS_HASH
        for seq, entry in enumerate(self.audit, start=1):
            entry.seq = seq
            body = _entry_body(entry)
            entry.prev_hash = prev
            entry.hash = chain_hash(prev, body)
            prev = entry.hash


def _entry_body(entry: AuditEntry) -> dict[str, Any]:
    """Canonical body of an audit entry, exactly as it was hashed."""
    return {
        "seq": entry.seq,
        "id": entry.id,
        "timestamp": iso_utc(entry.timestamp),
        "event": entry.event,
        "summary": entry.summary,
        "tool": entry.tool,
        "decision": entry.decision,
        "status": entry.status,
        "agent": entry.agent,
        "request_id": entry.request_id,
        "params": entry.params,
    }


__all__ = [
    "ConsentGate",
    "PolicyError",
    "RequestNotFound",
    "RequestStateError",
    "DEMO_TOOLS",
]
