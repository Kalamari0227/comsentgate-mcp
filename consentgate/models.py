"""Pydantic models shared by the gateway, the API and the MCP server."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Decision(str, Enum):
    ALLOW = "ALLOW"
    ASK = "ASK"
    BLOCK = "BLOCK"


class RequestStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


class RuleHit(BaseModel):
    id: str
    decision: str
    severity: str = "medium"
    description: str = ""
    reason: str = ""
    selected: bool = False
    evidence: list[dict[str, Any]] = Field(default_factory=list)


class GateRequest(BaseModel):
    """A tool call an agent wants to make."""

    tool: str = Field(min_length=1, max_length=128)
    params: dict[str, Any] = Field(default_factory=dict)
    agent: str = Field(default="demo-agent", max_length=128)
    session_id: str | None = Field(default=None, max_length=128)
    wait: bool = True
    timeout_seconds: float | None = Field(default=None, ge=0.05, le=300)
    execute: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class ApprovalRequest(BaseModel):
    id: str
    tool: str
    params: dict[str, Any] = Field(default_factory=dict)
    agent: str = "demo-agent"
    session_id: str | None = None
    status: RequestStatus = RequestStatus.PENDING
    risk: str = "medium"
    reason: str = ""
    matched_rules: list[RuleHit] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime = Field(default_factory=utcnow)
    resolved_at: datetime | None = None
    reviewer: str | None = None
    note: str | None = None
    execute_on_approval: bool = False
    executed: bool = False
    result: dict[str, Any] | None = None
    error: str | None = None


class AuditEntry(BaseModel):
    seq: int
    id: str
    timestamp: datetime
    event: str
    summary: str = ""
    tool: str | None = None
    decision: str | None = None
    status: str | None = None
    agent: str | None = None
    request_id: str | None = None
    params: dict[str, Any] | None = None
    prev_hash: str = ""
    hash: str = ""
