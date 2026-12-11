"""Small security helpers: parameter redaction and a tamper-evident hash chain."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any

GENESIS_HASH = "0" * 64

# Keys whose values must never reach an audit log or a dashboard.
SENSITIVE_KEY_PATTERN = re.compile(
    r"(pass(word|wd)?|secret|token|api[_-]?key|apikey|authorization|auth|credential|cookie|private[_-]?key|ssn|card[_-]?number|cvc)",
    re.IGNORECASE,
)
REDACTED = "***redacted***"


def redact_params(params: Any, *, max_depth: int = 6) -> Any:
    """Return a copy of ``params`` with sensitive values masked."""
    if max_depth <= 0:
        return "…"
    if isinstance(params, dict):
        return {
            str(key): (REDACTED if SENSITIVE_KEY_PATTERN.search(str(key)) else redact_params(value, max_depth=max_depth - 1))
            for key, value in params.items()
        }
    if isinstance(params, list):
        return [redact_params(item, max_depth=max_depth - 1) for item in params]
    return params


def canonical_json(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str, ensure_ascii=False)


def iso_utc(value: datetime) -> str:
    """Stable ISO-8601 representation used inside the hash chain."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def chain_hash(prev_hash: str, body: dict[str, Any]) -> str:
    """SHA-256 over (previous hash + canonical entry body)."""
    return hashlib.sha256((prev_hash + canonical_json(body)).encode("utf-8")).hexdigest()
