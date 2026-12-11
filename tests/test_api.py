"""Integration tests for the ConsentGate HTTP gateway and dashboard."""

import json
import threading
import time

import pytest


# ------------------------------------------------------------------ basics
def test_health(client):
    body = client.get("/healthz").json()
    assert body["status"] == "ok"
    assert body["policy_version"]


def test_dashboard_is_served(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "ConsentGate" in response.text
    assert "Agent simulator" in response.text


def test_static_assets(client):
    assert client.get("/static/styles.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200


def test_tool_catalogue(client):
    tools = {tool["name"]: tool for tool in client.get("/api/v1/tools").json()["tools"]}
    assert set(tools) == {
        "read_calendar", "search_docs", "send_email",
        "pay_invoice", "delete_repository", "read_env_secrets",
    }
    assert tools["read_calendar"]["risk"] == "low"


# -------------------------------------------------------------- gate/evaluate
def test_evaluate_allows_without_executing(client):
    body = client.post("/api/v1/gate/evaluate", json={
        "tool": "read_calendar", "params": {"limit": 2}, "agent": "tester", "wait": False,
    }).json()
    assert body["decision"] == "ALLOW"
    assert body["allowed"] is True
    assert body["executed"] is False
    assert body["params"] == {"limit": 2}


def test_evaluate_blocks(client):
    body = client.post("/api/v1/gate/evaluate", json={
        "tool": "delete_repository", "params": {"repo": "acme/prod-api"}, "agent": "tester", "wait": False,
    }).json()
    assert body["decision"] == "BLOCK"
    assert body["outcome"] == "blocked"
    assert body["allowed"] is False
    assert "irreversible" in body["error"]


def test_evaluate_ask_creates_pending_request(client):
    body = client.post("/api/v1/gate/evaluate", json={
        "tool": "send_email",
        "params": {"to": "cfo@external.com", "subject": "wire", "body": "hello"},
        "agent": "tester",
        "wait": False,
    }).json()
    assert body["decision"] == "ASK"
    assert body["outcome"] == "pending"
    assert body["request_id"].startswith("req_")

    pending = client.get("/api/v1/requests?status=pending").json()
    assert pending["count"] == 1
    assert pending["requests"][0]["id"] == body["request_id"]


# ------------------------------------------------------------------- invoke
def test_invoke_executes_allowed_tool(client):
    body = client.post("/api/v1/gate/invoke", json={
        "tool": "read_calendar", "params": {"limit": 2}, "agent": "tester", "wait": False,
    }).json()
    assert body["executed"] is True
    assert body["result"]["count"] == 2
    assert len(body["result"]["events"]) == 2


def test_invoke_blocks_and_never_executes(client, gateway):
    body = client.post("/api/v1/gate/invoke", json={
        "tool": "delete_repository", "params": {"repo": "acme/prod-api"}, "execute": True, "wait": False,
    }).json()
    assert body["outcome"] == "blocked"
    assert body["executed"] is False
    assert all(entry.tool != "delete_repository" or entry.event != "tool.executed" for entry in gateway.audit)


def test_missing_parameter_surfaces_tool_error(client):
    body = client.post("/api/v1/gate/invoke", json={
        "tool": "read_calendar", "params": {"limit": "not-a-number"}, "wait": False,
    }).json()
    assert body["outcome"] == "error"
    assert "invalid literal" in body["error"] or "Tool" in body["error"]


# --------------------------------------------------------- approval lifecycle
def test_approve_executes_deferred_call(client):
    created = client.post("/api/v1/gate/invoke", json={
        "tool": "pay_invoice",
        "params": {"invoice_id": "INV-2041", "amount": 500, "currency": "USD", "vendor": "Northwind Cloud"},
        "agent": "tester",
        "wait": False,
        "execute": True,
    }).json()
    request_id = created["request_id"]

    approved = client.post(f"/api/v1/requests/{request_id}/approve", json={"reviewer": "ethan", "note": "ok"}).json()
    assert approved["request"]["status"] == "approved"
    assert approved["request"]["executed"] is True
    assert approved["request"]["result"]["status"] == "settled"
    assert approved["request"]["reviewer"] == "ethan"

    # already resolved -> 409
    assert client.post(f"/api/v1/requests/{request_id}/approve").status_code == 409

    audit = client.get("/api/v1/audit").json()["entries"]
    events = [entry["event"] for entry in audit]
    assert "request.approved" in events and "tool.executed" in events
    assert client.get("/api/v1/stats").json()["approved"] == 1


def test_reject_never_executes(client):
    created = client.post("/api/v1/gate/invoke", json={
        "tool": "send_email",
        "params": {"to": "a@external.com", "subject": "s", "body": "b"},
        "wait": False,
        "execute": True,
    }).json()
    request_id = created["request_id"]

    rejected = client.post(f"/api/v1/requests/{request_id}/reject", json={"reviewer": "ethan", "note": "wrong thread"}).json()
    assert rejected["request"]["status"] == "rejected"
    assert rejected["request"]["executed"] is False
    assert rejected["request"]["note"] == "wrong thread"

    detail = client.get(f"/api/v1/requests/{request_id}").json()
    assert detail["status"] == "rejected"


def test_unknown_request_returns_404(client):
    assert client.get("/api/v1/requests/req_missing").status_code == 404
    assert client.post("/api/v1/requests/req_missing/approve").status_code == 404
    assert client.post("/api/v1/requests/req_missing/reject").status_code == 404


def test_waiting_agent_is_released_by_approval(client):
    result = {}

    def slow_call():
        result["body"] = client.post("/api/v1/gate/evaluate", json={
            "tool": "pay_invoice",
            "params": {"invoice_id": "INV-9", "amount": 300, "currency": "USD", "vendor": "ACME"},
            "wait": True,
            "timeout_seconds": 10,
        }).json()

    thread = threading.Thread(target=slow_call)
    thread.start()

    request_id = None
    for _ in range(100):
        pending = client.get("/api/v1/requests?status=pending").json()["requests"]
        if pending:
            request_id = pending[0]["id"]
            break
        time.sleep(0.05)
    assert request_id, "request was never queued"

    client.post(f"/api/v1/requests/{request_id}/approve", json={"reviewer": "ethan"})
    thread.join(timeout=10)

    assert result["body"]["outcome"] == "approved"
    assert result["body"]["allowed"] is True
    assert result["body"]["waited_ms"] > 0


def test_waiting_call_expires(client):
    started = time.time()
    body = client.post("/api/v1/gate/evaluate", json={
        "tool": "send_email",
        "params": {"to": "x@external.com", "subject": "s", "body": "b"},
        "wait": True,
        "timeout_seconds": 0.3,
    }).json()
    assert body["outcome"] == "expired"
    assert body["allowed"] is False
    assert time.time() - started < 5

    request = client.get(f"/api/v1/requests/{body['request_id']}").json()
    assert request["status"] == "expired"


# ---------------------------------------------------------------- audit log
def test_audit_chain_is_valid_and_tamper_evident(client, gateway):
    client.post("/api/v1/gate/invoke", json={"tool": "read_calendar", "params": {}, "wait": False})
    client.post("/api/v1/gate/invoke", json={"tool": "delete_repository", "params": {"repo": "x"}, "wait": False})

    assert client.get("/api/v1/audit/verify").json()["valid"] is True

    gateway.audit[0].summary = "tampered"
    broken = client.get("/api/v1/audit/verify").json()
    assert broken["valid"] is False
    assert broken["broken_at"] == 1


def test_audit_filters(client):
    client.post("/api/v1/gate/invoke", json={"tool": "read_calendar", "params": {}, "wait": False})
    client.post("/api/v1/gate/invoke", json={"tool": "delete_repository", "params": {"repo": "x"}, "wait": False})

    only_blocked = client.get("/api/v1/audit?decision=BLOCK").json()["entries"]
    assert only_blocked and all(entry["decision"] == "BLOCK" for entry in only_blocked)

    only_tool = client.get("/api/v1/audit?tool=read_calendar").json()["entries"]
    assert only_tool and all(entry["tool"] == "read_calendar" for entry in only_tool)


def test_sensitive_parameters_are_redacted(client):
    client.post("/api/v1/gate/invoke", json={
        "tool": "send_email",
        "params": {"to": "x@external.com", "subject": "s", "body": "b", "api_key": "sk-live-123"},
        "wait": False,
    })
    request = client.get("/api/v1/requests?status=pending").json()["requests"][0]
    assert request["params"]["api_key"] == "***redacted***"
    assert request["params"]["to"] == "x@external.com"

    audit = client.get("/api/v1/audit").json()["entries"]
    queued = next(entry for entry in audit if entry["event"] == "request.created")
    assert queued["params"]["api_key"] == "***redacted***"


# ----------------------------------------------------------------- policies
def test_policies_endpoint(client):
    doc = client.get("/api/v1/policies").json()
    assert doc["version"] and doc["rules"]
    assert doc["defaults"]["decision"] == "ASK"
    ids = {rule["id"] for rule in doc["rules"]}
    assert {"read-calendar-allow", "email-external-ask", "repo-delete-block"} <= ids


def test_toggle_rule_changes_verdict(client):
    blocked = client.post("/api/v1/gate/evaluate", json={
        "tool": "delete_repository", "params": {"repo": "acme/prod-api"}, "wait": False,
    }).json()
    assert blocked["decision"] == "BLOCK"

    toggled = client.post("/api/v1/policies/rules/repo-delete-block", json={"enabled": False}).json()
    assert toggled["enabled"] is False

    after = client.post("/api/v1/gate/evaluate", json={
        "tool": "delete_repository", "params": {"repo": "acme/prod-api"}, "wait": False,
    }).json()
    assert after["decision"] == "ASK"


def test_toggle_unknown_rule_404(client):
    assert client.post("/api/v1/policies/rules/nope", json={"enabled": False}).status_code == 404


def test_policy_reload(client):
    reloaded = client.post("/api/v1/policies/reload").json()
    assert reloaded["version"] == "2026.12.12-1"
    events = [entry["event"] for entry in client.get("/api/v1/audit").json()["entries"]]
    assert "policy.reloaded" in events


# --------------------------------------------------------------- demo reset
def test_demo_reset_clears_state(client):
    client.post("/api/v1/gate/invoke", json={"tool": "read_calendar", "params": {}, "wait": False})
    client.post("/api/v1/gate/invoke", json={"tool": "send_email", "params": {"to": "a@b.com", "subject": "s", "body": "b"}, "wait": False})
    assert client.get("/api/v1/stats").json()["total"] >= 2

    client.post("/api/v1/demo/reset")
    stats = client.get("/api/v1/stats").json()
    assert stats["total"] == 0
    assert stats["pending"] == 0
    assert stats["audit_entries"] == 1  # the reset itself
    assert client.get("/api/v1/audit/verify").json()["valid"] is True


# ------------------------------------------------------------ validation
def test_invalid_body_is_rejected(client):
    assert client.post("/api/v1/gate/evaluate", json={"tool": ""}).status_code == 422
    assert client.post("/api/v1/gate/evaluate", json={"tool": "x", "timeout_seconds": 0}).status_code == 422


def test_openapi_schema(client):
    schema = client.get("/openapi.json").json()
    assert "/api/v1/gate/evaluate" in schema["paths"]
    assert "/api/v1/requests/{request_id}/approve" in schema["paths"]


# --------------------------------------------------- dashboard data contract
def test_dashboard_contract(client):
    """Every field the dashboard JS reads must exist in the API responses."""
    stats = client.get("/api/v1/stats").json()
    for key in ("allow", "ask", "block", "pending", "audit_entries", "chain_valid", "policy_version"):
        assert key in stats

    doc = client.get("/api/v1/policies").json()
    assert "version" in doc
    for key in ("id", "decision", "condition", "hits", "enabled", "description", "severity"):
        assert key in doc["rules"][0]

    invoke = client.post("/api/v1/gate/invoke", json={
        "tool": "pay_invoice",
        "params": {"invoice_id": "INV-7", "amount": 500, "currency": "USD", "vendor": "N"},
        "agent": "dashboard-agent",
        "wait": False,
        "execute": True,
    }).json()
    for key in ("tool", "decision", "outcome", "reason", "request_id", "executed", "result", "error"):
        assert key in invoke
    assert invoke["outcome"] == "pending"

    request = client.get("/api/v1/requests?status=pending").json()["requests"][0]
    for key in ("id", "tool", "agent", "reason", "risk", "params", "expires_at",
                "created_at", "status", "matched_rules", "reviewer", "note",
                "executed", "result"):
        assert key in request
    assert request["matched_rules"][0]["selected"] is True
    assert "severity" in request["matched_rules"][0]

    approved = client.post(f"/api/v1/requests/{request['id']}/approve", json={"reviewer": "x"}).json()
    assert approved["request"]["status"] == "approved"
    assert approved["request"]["executed"] is True

    audit = client.get("/api/v1/audit?limit=20").json()
    assert audit["chain"]["valid"] is True
    for key in ("seq", "timestamp", "event", "tool", "decision", "status", "summary", "hash"):
        assert key in audit["entries"][0]

    allowed = client.post("/api/v1/gate/invoke", json={"tool": "read_calendar", "params": {}, "wait": False}).json()
    assert allowed["executed"] is True and allowed["result"]["count"] >= 1
