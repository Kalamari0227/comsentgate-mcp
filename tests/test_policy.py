"""Unit tests for the ConsentGate policy engine."""

import pytest

from consentgate.policy import PolicyEngine, PolicyError, format_reason


@pytest.fixture()
def engine():
    return PolicyEngine.default()


# ---------------------------------------------------------------- decisions
def test_read_only_tools_are_allowed(engine):
    assert engine.evaluate("read_calendar", {"limit": 3}).decision == "ALLOW"
    assert engine.evaluate("search_docs", {"query": "policy"}).decision == "ALLOW"


def test_external_email_requires_approval(engine):
    verdict = engine.evaluate("send_email", {"to": "partner@external-mail.com", "subject": "hi", "body": "hello"})
    assert verdict.decision == "ASK"
    assert "partner@external-mail.com" in verdict.reason
    assert verdict.selected_rule.id == "email-external-ask"


def test_internal_email_is_allowed(engine):
    verdict = engine.evaluate("send_email", {"to": "sre@acme-robotics.com", "subject": "hi", "body": "hello"})
    assert verdict.decision == "ALLOW"


def test_repository_deletion_is_blocked(engine):
    verdict = engine.evaluate("delete_repository", {"repo": "acme/prod-api", "force": True})
    assert verdict.decision == "BLOCK"
    assert verdict.risk == "critical"


def test_sandbox_repository_deletion_needs_approval(engine):
    verdict = engine.evaluate("delete_repository", {"repo": "sandbox-experiments"})
    assert verdict.decision == "ASK"
    assert verdict.selected_rule.id == "repo-delete-sandbox-ask"


# ------------------------------------------------------------- thresholds
@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        (0, "ALLOW"),
        (100, "ALLOW"),
        (100.01, "ASK"),
        (500, "ASK"),
        (5000, "ASK"),
        (5000.01, "BLOCK"),
    ],
)
def test_payment_thresholds(engine, amount, expected):
    verdict = engine.evaluate("pay_invoice", {"invoice_id": "INV-1", "amount": amount, "currency": "USD", "vendor": "V"})
    assert verdict.decision == expected


def test_numeric_strings_are_compared_numerically(engine):
    assert engine.evaluate("pay_invoice", {"invoice_id": "I", "amount": "50.0"}).decision == "ALLOW"
    assert engine.evaluate("pay_invoice", {"invoice_id": "I", "amount": "9500"}).decision == "BLOCK"


# ------------------------------------------------------------------ secrets
def test_production_secrets_are_blocked(engine):
    assert engine.evaluate("read_env_secrets", {"service": "production-billing"}).decision == "BLOCK"
    assert engine.evaluate("read_env_secrets", {"service": "billing"}).decision == "ASK"


# ----------------------------------------------------------------- defaults
def test_unmatched_tool_uses_default_decision(engine):
    verdict = engine.evaluate("transfer_crypto", {"amount": 1})
    assert verdict.decision == "ASK"
    assert verdict.hits == []
    assert "No explicit policy matched" in verdict.reason


# ------------------------------------------------------------------ evidence
def test_verdict_contains_evidence(engine):
    verdict = engine.evaluate("pay_invoice", {"invoice_id": "I", "amount": 500, "currency": "USD", "vendor": "N"})
    rule = next(hit for hit in verdict.hits if hit.selected)
    assert rule.id == "payment-ask"
    assert isinstance(rule.evidence, list)


def test_reason_placeholders(engine):
    verdict = engine.evaluate("send_email", {"to": "a@b.com", "subject": "s", "body": "b"})
    assert "'a@b.com'" in verdict.reason


def test_format_reason_survives_unknown_placeholders():
    assert format_reason("pay {amount} to {vendor}", {"amount": 5}) == "pay 5 to "


# ------------------------------------------------------- custom documents
def _doc(rules, **extra):
    document = {"version": "t1", "rules": rules}
    document.update(extra)
    return document


def test_first_match_wins_by_order():
    engine = PolicyEngine.from_dict(_doc([
        {"id": "small-allow", "tool": "refund", "when": {"amount": {"lte": 10}}, "decision": "ALLOW"},
        {"id": "refund-ask", "tool": "refund", "decision": "ASK"},
    ]))
    assert engine.evaluate("refund", {"amount": 5}).decision == "ALLOW"
    assert engine.evaluate("refund", {"amount": 50}).decision == "ASK"


def test_deny_overrides_mode():
    engine = PolicyEngine.from_dict(_doc([
        {"id": "broad-allow", "tool": "*", "decision": "ALLOW"},
        {"id": "danger-block", "tool": "wipe", "decision": "BLOCK"},
        {"id": "danger-ask", "tool": "wipe", "decision": "ASK"},
    ], evaluation="deny_overrides"))
    verdict = engine.evaluate("wipe", {})
    assert verdict.decision == "BLOCK"
    assert verdict.selected_rule.id == "danger-block"


def test_glob_tool_matching():
    engine = PolicyEngine.from_dict(_doc([
        {"id": "admin-ask", "tool": "admin_*", "decision": "ASK"},
    ]))
    assert engine.evaluate("admin_create_user", {}).decision == "ASK"
    assert engine.evaluate("read_docs", {}).decision == "ASK"  # default ASK
    assert engine.evaluate("admin_create_user", {}).hits[0].id == "admin-ask"


def test_any_all_not_groups():
    engine = PolicyEngine.from_dict(_doc([
        {
            "id": "combo",
            "tool": "do",
            "when": {"any": [{"a": {"gt": 5}}, {"all": [{"b": {"eq": True}}, {"not": {"c": {"exists": True}}}]}]},
            "decision": "BLOCK",
        },
    ]))
    assert engine.evaluate("do", {"a": 6}).decision == "BLOCK"
    assert engine.evaluate("do", {"b": True}).decision == "BLOCK"
    assert engine.evaluate("do", {"b": True, "c": 1}).decision == "ASK"
    assert engine.evaluate("do", {"a": 1}).decision == "ASK"


def test_dotted_path_conditions():
    engine = PolicyEngine.from_dict(_doc([
        {"id": "force-ask", "tool": "delete", "when": {"options.force": {"eq": True}}, "decision": "ASK"},
    ]))
    assert engine.evaluate("delete", {"options": {"force": True}}).decision == "ASK"
    assert engine.evaluate("delete", {"options": {"force": False}}).decision == "ASK"  # default


# -------------------------------------------------------------- validation
@pytest.mark.parametrize(
    "document",
    [
        {"version": "x", "rules": []},
        {"version": "x", "rules": [{"id": "a", "decision": "MAYBE", "tool": "*"}]},
        {"version": "x", "rules": [{"tool": "*", "decision": "ALLOW"}]},
        {"version": "x", "rules": [
            {"id": "a", "decision": "ALLOW", "tool": "*"},
            {"id": "a", "decision": "ALLOW", "tool": "*"},
        ]},
        {"version": "x", "rules": [{"id": "a", "decision": "ALLOW", "tool": "*", "when": {"x": {"regex": ".*"}}}]},
        {"version": "x", "rules": [{"id": "a", "decision": "ALLOW", "tool": "*", "when": {"x": {"matches": "("}}}]},
        {"version": "x", "rules": [{"id": "a", "decision": "ALLOW", "tool": "*"}], "evaluation": "chaos"},
    ],
)
def test_invalid_policies_are_rejected(document):
    with pytest.raises(PolicyError):
        PolicyEngine.from_dict(document)


def test_bad_default_decision():
    with pytest.raises(PolicyError):
        PolicyEngine.from_dict({"version": "x", "defaults": {"decision": "YES"}, "rules": [
            {"id": "a", "tool": "*", "decision": "ALLOW"},
        ]})


# ------------------------------------------------------------ management
def test_toggle_rule_changes_decisions(engine):
    assert engine.evaluate("delete_repository", {"repo": "prod-api"}).decision == "BLOCK"
    engine.set_enabled("repo-delete-block", False)
    assert engine.evaluate("delete_repository", {"repo": "prod-api"}).decision == "ASK"
    engine.set_enabled("repo-delete-block", True)
    assert engine.evaluate("delete_repository", {"repo": "prod-api"}).decision == "BLOCK"


def test_toggle_unknown_rule_raises(engine):
    with pytest.raises(KeyError):
        engine.set_enabled("does-not-exist", False)


def test_rules_view_and_hit_counts(engine):
    engine.evaluate("read_calendar", {"limit": 1})
    view = {rule["id"]: rule for rule in engine.rules_view()}
    assert view["read-calendar-allow"]["hits"] == 1
    assert view["read-calendar-allow"]["decision"] == "ALLOW"
    assert view["read-calendar-allow"]["enabled"] is True


def test_reload_keeps_local_toggles(tmp_path):
    import yaml

    source = tmp_path / "policy.yaml"
    source.write_text(yaml.safe_dump(_doc([
        {"id": "a", "tool": "*", "decision": "ALLOW"},
        {"id": "b", "tool": "x", "decision": "BLOCK"},
    ])), encoding="utf-8")

    engine = PolicyEngine.from_path(source)
    engine.set_enabled("b", False)
    engine.reload()
    assert engine.rule("b").enabled is False
    assert engine.evaluate("x", {}).decision == "ALLOW"


def test_policy_version_and_metadata(engine):
    assert engine.version == "2026.12.12-1"
    assert engine.mode == "first_match"
    as_dict = engine.to_dict()
    assert as_dict["rules"] and as_dict["defaults"]["decision"] == "ASK"
