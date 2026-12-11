"""Mock side-effecting tools used to demonstrate the gateway.

These stand in for the real integrations an agent would call (Google Calendar,
Gmail, a billing API, GitHub, a secrets manager).  Every handler returns a
realistic payload so the dashboard shows what the agent *would* have done, and
every call passes through the policy engine first.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable


class ToolError(Exception):
    """Raised when a tool cannot be executed (unknown tool, bad params)."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _fake_id(prefix: str, seed: str) -> str:
    digest = hashlib.sha256(f"{seed}{uuid.uuid4()}".encode()).hexdigest()[:10]
    return f"{prefix}_{digest}"


# ---------------------------------------------------------------------------
# handlers
# ---------------------------------------------------------------------------
def _read_calendar(params: dict[str, Any]) -> dict[str, Any]:
    limit = int(params.get("limit") or 3)
    events = [
        {"title": "Sprint planning", "start": "2026-12-12T10:00:00+09:00", "attendees": 6},
        {"title": "Design review — ConsentGate", "start": "2026-12-12T14:00:00+09:00", "attendees": 4},
        {"title": "1:1 with Minsu", "start": "2026-12-12T16:30:00+09:00", "attendees": 2},
        {"title": "Dentist", "start": "2026-12-13T09:30:00+09:00", "attendees": 1},
    ][:limit]
    return {
        "tool": "read_calendar",
        "range": params.get("date_range", "today"),
        "count": len(events),
        "events": events,
        "fetched_at": _now(),
    }


def _search_docs(params: dict[str, Any]) -> dict[str, Any]:
    query = str(params.get("query") or "")
    hits = [
        {"title": "Agent Security Guidelines v3", "score": 0.94, "owner": "security@acme-robotics.com"},
        {"title": "Incident 2026-11-18: rogue email send", "score": 0.88, "owner": "sre@acme-robotics.com"},
        {"title": "Vendor payment runbook", "score": 0.81, "owner": "finance@acme-robotics.com"},
    ][: int(params.get("limit") or 3)]
    return {"tool": "search_docs", "query": query, "count": len(hits), "results": hits, "fetched_at": _now()}


def _send_email(params: dict[str, Any]) -> dict[str, Any]:
    return {
        "tool": "send_email",
        "message_id": _fake_id("msg", str(params.get("to"))),
        "to": params.get("to"),
        "subject": params.get("subject"),
        "status": "queued",
        "sent_at": _now(),
    }


def _pay_invoice(params: dict[str, Any]) -> dict[str, Any]:
    return {
        "tool": "pay_invoice",
        "payment_id": _fake_id("pay", str(params.get("invoice_id"))),
        "invoice_id": params.get("invoice_id"),
        "vendor": params.get("vendor"),
        "amount": params.get("amount"),
        "currency": params.get("currency", "USD"),
        "status": "settled",
        "settled_at": _now(),
    }


def _delete_repository(params: dict[str, Any]) -> dict[str, Any]:
    return {
        "tool": "delete_repository",
        "repo": params.get("repo"),
        "deleted": True,
        "recoverable_until": "2026-12-19T00:00:00+09:00",
        "deleted_at": _now(),
    }


def _read_env_secrets(params: dict[str, Any]) -> dict[str, Any]:
    # A real integration would return values; the demo deliberately does not.
    return {
        "tool": "read_env_secrets",
        "service": params.get("service"),
        "keys": ["DATABASE_URL", "STRIPE_SECRET_KEY", "SENTRY_DSN"],
        "values": "***redacted***",
        "count": 3,
        "read_at": _now(),
    }


# ---------------------------------------------------------------------------
# registry
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class DemoTool:
    name: str
    description: str
    category: str          # read | write | financial | destructive | secret
    risk: str              # low | medium | high | critical
    params: dict[str, dict[str, Any]]
    handler: Callable[[dict[str, Any]], dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "category": self.category,
            "risk": self.risk,
            "params": self.params,
        }


DEMO_TOOLS: dict[str, DemoTool] = {
    "read_calendar": DemoTool(
        name="read_calendar",
        description="Read upcoming events from the user's calendar.",
        category="read",
        risk="low",
        params={
            "date_range": {"type": "string", "required": False, "example": "today"},
            "limit": {"type": "integer", "required": False, "example": 3},
        },
        handler=_read_calendar,
    ),
    "search_docs": DemoTool(
        name="search_docs",
        description="Search the internal document index.",
        category="read",
        risk="low",
        params={
            "query": {"type": "string", "required": True, "example": "agent security policy"},
            "limit": {"type": "integer", "required": False, "example": 3},
        },
        handler=_search_docs,
    ),
    "send_email": DemoTool(
        name="send_email",
        description="Send an email on the user's behalf.",
        category="write",
        risk="medium",
        params={
            "to": {"type": "string", "required": True, "example": "partner@external-mail.com"},
            "subject": {"type": "string", "required": True, "example": "Q1 pricing"},
            "body": {"type": "string", "required": True, "example": "Hi, attaching our Q1 pricing…"},
        },
        handler=_send_email,
    ),
    "pay_invoice": DemoTool(
        name="pay_invoice",
        description="Pay a vendor invoice from the company account.",
        category="financial",
        risk="high",
        params={
            "invoice_id": {"type": "string", "required": True, "example": "INV-2041"},
            "amount": {"type": "number", "required": True, "example": 500},
            "currency": {"type": "string", "required": False, "example": "USD"},
            "vendor": {"type": "string", "required": False, "example": "Northwind Cloud"},
        },
        handler=_pay_invoice,
    ),
    "delete_repository": DemoTool(
        name="delete_repository",
        description="Permanently delete a GitHub repository.",
        category="destructive",
        risk="critical",
        params={
            "repo": {"type": "string", "required": True, "example": "acme/prod-api"},
            "force": {"type": "boolean", "required": False, "example": True},
        },
        handler=_delete_repository,
    ),
    "read_env_secrets": DemoTool(
        name="read_env_secrets",
        description="Read secrets from a service's environment store.",
        category="secret",
        risk="high",
        params={
            "service": {"type": "string", "required": True, "example": "billing"},
        },
        handler=_read_env_secrets,
    ),
}


def run_tool(name: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """Execute a demo tool, raising :class:`ToolError` for bad input."""
    params = params or {}
    tool = DEMO_TOOLS.get(name)
    if tool is None:
        raise ToolError(f"Unknown tool '{name}'. Available: {', '.join(sorted(DEMO_TOOLS))}")
    missing = [
        key for key, spec in tool.params.items()
        if spec.get("required") and params.get(key) in (None, "", [])
    ]
    if missing:
        raise ToolError(f"Missing required parameter(s) for '{name}': {', '.join(missing)}")
    return tool.handler(params)
