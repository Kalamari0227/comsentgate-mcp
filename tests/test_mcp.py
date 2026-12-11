"""Tests for the MCP stdio server, including a real MCP handshake."""

import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest

from consentgate.mcp_server import call_gateway, format_outcome

REPO_ROOT = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------ formatting
def test_format_blocked_names_the_rule():
    text = format_outcome({
        "tool": "delete_repository",
        "decision": "BLOCK",
        "outcome": "blocked",
        "reason": "Repository deletion is irreversible",
        "matched_rules": [{"id": "repo-delete-block", "selected": True}],
    })
    assert "BLOCKED" in text
    assert "repo-delete-block" in text
    assert "must not be retried" in text


def test_format_approved_includes_result():
    text = format_outcome({
        "tool": "pay_invoice",
        "outcome": "approved",
        "executed": True,
        "request_id": "req_1",
        "result": {"status": "settled", "amount": 500},
    })
    assert "executed (approved)" in text
    assert "req_1" in text
    assert '"settled"' in text


def test_format_pending():
    text = format_outcome({
        "tool": "send_email",
        "outcome": "pending",
        "reason": "External email requires approval",
        "request_id": "req_2",
    })
    assert "QUEUED" in text and "req_2" in text


def test_format_timeout():
    text = format_outcome({"tool": "send_email", "outcome": "expired", "reason": "External email"})
    assert "TIMED OUT" in text


def test_format_throttled():
    text = format_outcome({"tool": "x", "outcome": "throttled", "reason": "queue full"})
    assert "REJECTED BY GATEWAY" in text


# --------------------------------------------------------- gateway client
def test_call_gateway_payload_and_response():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(200, json={"tool": "read_calendar", "outcome": "allowed", "executed": True})

    async def run():
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await call_gateway("read_calendar", {"limit": 1}, timeout=3, client=client)

    data = asyncio.run(run())
    assert data["executed"] is True
    assert captured["tool"] == "read_calendar"
    assert captured["params"] == {"limit": 1}
    assert captured["wait"] is True and captured["execute"] is True
    assert captured["timeout_seconds"] == 3


# ------------------------------------------------------- real MCP handshake
def test_mcp_stdio_roundtrip(mcp_env):
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "consentgate.mcp_server"],
        env=mcp_env,
        cwd=str(REPO_ROOT),
    )

    async def run():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()

                listing = await session.list_tools()
                names = {tool.name for tool in listing.tools}
                assert {"read_calendar", "send_email", "pay_invoice", "delete_repository",
                        "read_env_secrets", "consentgate_status"} <= names

                allowed = await session.call_tool("read_calendar", {"limit": 2})
                assert "executed" in allowed.content[0].text

                blocked = await session.call_tool("delete_repository", {"repo": "acme/prod-api"})
                assert "BLOCKED" in blocked.content[0].text

                # ASK with a 2s window: the call must block, then time out, never execute.
                asked = await session.call_tool("send_email", {
                    "to": "outsider@external.com", "subject": "hi", "body": "hello",
                })
                assert "TIMED OUT" in asked.content[0].text

                status = await session.call_tool("consentgate_status", {})
                assert "policy_version" in status.content[0].text
        return True

    assert asyncio.run(run()) is True
