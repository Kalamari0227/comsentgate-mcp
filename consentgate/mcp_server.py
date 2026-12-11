"""ConsentGate MCP server — the gateway in front of every MCP tool call.

Run it as a stdio MCP server and register it in any MCP client (Claude Desktop,
Cursor, VS Code, the MCP Inspector, ...)::

    python -m consentgate.mcp_server

Every tool call is forwarded to the ConsentGate HTTP gateway
(``CONSENTGATE_URL``, default ``http://127.0.0.1:8000``).  The gateway answers
ALLOW / ASK / BLOCK; for ASK the MCP call blocks until a human approves or
rejects it in the dashboard (or the approval window elapses), so the model never
sees a silent success it was not entitled to.

Compatible with the MCP Python SDK v2 (``MCPServer``) and v1 (``FastMCP``).
The MCP dependency is optional: the gateway and dashboard run without it.
"""

from __future__ import annotations

import json
import os
from typing import Any

import httpx

DEFAULT_GATEWAY_URL = "http://127.0.0.1:8000"

INSTRUCTIONS = (
    "ConsentGate guards every tool call. Calls may return ALLOW, BLOCK, or a "
    "human approval outcome. If a call is BLOCKED, do not retry it with "
    "different arguments — tell the user which policy blocked it. If a call is "
    "DENIED or times out, ask the user before trying again."
)

_client: httpx.AsyncClient | None = None


def gateway_url() -> str:
    return os.environ.get("CONSENTGATE_URL", DEFAULT_GATEWAY_URL).rstrip("/")


def agent_name() -> str:
    return os.environ.get("CONSENTGATE_AGENT", "mcp-client")


def approval_timeout() -> float:
    return float(os.environ.get("CONSENTGATE_TIMEOUT", "45"))


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=None)
    return _client


async def call_gateway(
    tool: str,
    params: dict[str, Any],
    *,
    wait: bool = True,
    execute: bool = True,
    timeout: float | None = None,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Send one tool call through the gateway and return its verdict."""
    payload = {
        "tool": tool,
        "params": params,
        "agent": agent_name(),
        "wait": wait,
        "execute": execute,
        "timeout_seconds": timeout if timeout is not None else approval_timeout(),
    }
    http = client or _http()
    response = await http.post(f"{gateway_url()}/api/v1/gate/invoke", json=payload)
    response.raise_for_status()
    return response.json()


def format_outcome(result: dict[str, Any]) -> str:
    """Turn a gateway verdict into text an LLM can reason about."""
    tool = result.get("tool", "tool")
    outcome = result.get("outcome")
    reason = result.get("reason") or result.get("error") or ""
    request_id = result.get("request_id")

    if outcome in ("allowed", "approved") and result.get("executed"):
        header = f"✅ {tool} executed ({outcome})."
        if request_id:
            header += f" Approved request: {request_id}."
        body = json.dumps(result.get("result"), ensure_ascii=False, indent=2)
        return f"{header}\n\nResult:\n{body}"

    if outcome == "blocked":
        return (
            f"⛔ BLOCKED by ConsentGate policy.\n"
            f"Tool: {tool}\nReason: {reason}\n"
            f"Rule: {_rule_id(result)}\n"
            "This action was not executed and must not be retried with different arguments."
        )

    if outcome == "rejected":
        return (
            f"🚫 DENIED by a human reviewer.\nTool: {tool}\nReason: {reason}\n"
            f"Request: {request_id}"
        )

    if outcome in ("pending",):
        return (
            f"⏳ QUEUED for human approval.\nTool: {tool}\nReason: {reason}\n"
            f"Request: {request_id}\n"
            "The call was not executed yet. Ask the user to approve it in the ConsentGate dashboard, "
            f"then poll GET {gateway_url()}/api/v1/requests/{request_id}."
        )

    if outcome in ("expired", "timeout"):
        return (
            f"⌛ APPROVAL TIMED OUT.\nTool: {tool}\nReason: {reason}\n"
            "Nothing was executed. Ask the user whether to try again."
        )

    if outcome == "throttled":
        return f"⚠️ REJECTED BY GATEWAY.\nTool: {tool}\nReason: {reason}"

    if result.get("error"):
        return f"⚠️ NOT EXECUTED.\nTool: {tool}\nReason: {result['error']}"

    return (
        f"ℹ️ Decision: {result.get('decision')} (outcome: {outcome}).\n"
        f"Tool: {tool}\nReason: {reason}"
    )


def _rule_id(result: dict[str, Any]) -> str:
    for rule in result.get("matched_rules") or []:
        if rule.get("selected"):
            return rule.get("id", "-")
    return "-"


async def _guarded(tool: str, params: dict[str, Any], **kwargs: Any) -> str:
    try:
        result = await call_gateway(tool, params, **kwargs)
    except httpx.ConnectError:
        return (
            "⚠️ ConsentGate gateway is unreachable at "
            f"{gateway_url()}. Start it with `python -m consentgate` — refusing to run "
            f"'{tool}' without the gate."
        )
    except httpx.HTTPStatusError as exc:
        return f"⚠️ ConsentGate gateway error ({exc.response.status_code}): {exc.response.text[:400]}"
    return format_outcome(result)


async def consentgate_status() -> str:
    """Report gateway health, policy version and pending approvals."""
    try:
        response = await _http().get(f"{gateway_url()}/healthz")
        response.raise_for_status()
        return json.dumps(response.json(), ensure_ascii=False, indent=2)
    except httpx.HTTPError as exc:
        return f"⚠️ ConsentGate gateway unavailable: {exc}"


async def consentgate_pending() -> str:
    """List tool calls currently waiting for human approval."""
    try:
        response = await _http().get(f"{gateway_url()}/api/v1/requests", params={"status": "pending"})
        response.raise_for_status()
        data = response.json()
        return json.dumps(data, ensure_ascii=False, indent=2)
    except httpx.HTTPError as exc:
        return f"⚠️ ConsentGate gateway unavailable: {exc}"


def build_server(gateway: str | None = None):
    """Create the MCP server with all demo tools registered."""
    if gateway:
        os.environ["CONSENTGATE_URL"] = gateway

    try:  # MCP Python SDK v2
        from mcp.server.mcpserver import MCPServer

        server = MCPServer(name="consentgate", instructions=INSTRUCTIONS)
    except ImportError:  # MCP Python SDK v1
        from mcp.server.fastmcp import FastMCP

        server = FastMCP("consentgate", instructions=INSTRUCTIONS)

    @server.tool(name="read_calendar", description="Read upcoming calendar events (read-only, auto-approved).")
    async def read_calendar(date_range: str = "today", limit: int = 3) -> str:
        return await _guarded("read_calendar", {"date_range": date_range, "limit": limit})

    @server.tool(name="search_docs", description="Search internal documents (read-only, auto-approved).")
    async def search_docs(query: str, limit: int = 3) -> str:
        return await _guarded("search_docs", {"query": query, "limit": limit})

    @server.tool(
        name="send_email",
        description="Send an email on the user's behalf. External recipients need human approval.",
    )
    async def send_email(to: str, subject: str, body: str) -> str:
        return await _guarded("send_email", {"to": to, "subject": subject, "body": body})

    @server.tool(
        name="pay_invoice",
        description="Pay a vendor invoice. Payments over 100 need human approval; over 5000 are blocked.",
    )
    async def pay_invoice(invoice_id: str, amount: float, currency: str = "USD", vendor: str = "") -> str:
        return await _guarded("pay_invoice", {
            "invoice_id": invoice_id,
            "amount": amount,
            "currency": currency,
            "vendor": vendor,
        })

    @server.tool(
        name="delete_repository",
        description="Delete a GitHub repository. Destructive: blocked by policy unless it is a sandbox repo.",
    )
    async def delete_repository(repo: str, force: bool = False) -> str:
        return await _guarded("delete_repository", {"repo": repo, "force": force})

    @server.tool(
        name="read_env_secrets",
        description="Read a service's environment secrets. Production secrets are blocked outright.",
    )
    async def read_env_secrets(service: str) -> str:
        return await _guarded("read_env_secrets", {"service": service})

    @server.tool(name="consentgate_status", description="Show ConsentGate gateway health and policy version.")
    async def status_tool() -> str:
        return await consentgate_status()

    @server.tool(name="consentgate_pending", description="List tool calls waiting for human approval.")
    async def pending_tool() -> str:
        return await consentgate_pending()

    return server


def main() -> None:  # pragma: no cover - process entry point
    build_server().run("stdio")


if __name__ == "__main__":  # pragma: no cover
    main()
