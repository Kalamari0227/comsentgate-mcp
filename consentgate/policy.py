"""ConsentGate policy engine.

A small, deterministic, dependency-light policy language for tool calls made by
AI agents.  A policy document (YAML or dict) is a list of ordered rules; each
rule matches a tool name (glob supported) and optional parameter conditions and
carries a decision: ``ALLOW``, ``ASK`` or ``BLOCK``.

Evaluation strategies
---------------------
``first_match`` (default)
    Rules are evaluated top to bottom and the first matching rule wins.  Put
    narrow exceptions above broad rules, exactly like a firewall.
``deny_overrides``
    Every matching rule is collected and the most restrictive decision wins
    (BLOCK > ASK > ALLOW).  The first matching rule of the winning severity
    supplies the human-readable reason.

The engine never executes anything; it only answers "may this call proceed
without a human?" together with the evidence that produced the answer.
"""

from __future__ import annotations

import fnmatch
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

SEVERITY_ORDER = {"low": 0, "medium": 1, "high": 2, "critical": 3}
DECISION_ORDER = {"ALLOW": 0, "ASK": 1, "BLOCK": 2}
DECISIONS = ("ALLOW", "ASK", "BLOCK")
EVALUATION_MODES = ("first_match", "deny_overrides")

_OPERATORS = {
    "eq", "ne", "gt", "gte", "lt", "lte",
    "in", "not_in", "matches", "not_matches",
    "contains", "not_contains", "exists",
}
_OP_SYMBOLS = {
    "eq": "==", "ne": "!=", "gt": ">", "gte": ">=", "lt": "<", "lte": "<=",
    "in": "in", "not_in": "not in", "matches": "matches",
    "not_matches": "does not match", "contains": "contains",
    "not_contains": "does not contain", "exists": "exists",
}
_LOGICAL = {"any", "all", "not"}

DEFAULT_POLICY_PATH = Path(__file__).resolve().parent.parent / "policies" / "default.yaml"


class PolicyError(ValueError):
    """Raised when a policy document is malformed."""


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _num(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def _resolve(params: dict[str, Any], path: str) -> tuple[bool, Any]:
    """Resolve a dotted path such as ``options.force`` inside params."""
    current: Any = params
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return False, None
    return True, current


def _compare(op: str, actual: Any, expected: Any, found: bool) -> bool:
    if op == "exists":
        return bool(expected) is (found and actual is not None)
    if op == "eq":
        if actual == expected:
            return True
        a, b = _num(actual), _num(expected)
        return a is not None and b is not None and a == b
    if op == "ne":
        return not _compare("eq", actual, expected, found)
    if op in ("gt", "gte", "lt", "lte"):
        a, b = _num(actual), _num(expected)
        if a is None or b is None:
            return False
        return {"gt": a > b, "gte": a >= b, "lt": a < b, "lte": a <= b}[op]
    if op in ("in", "not_in"):
        options = expected if isinstance(expected, (list, tuple, set)) else [expected]
        hit = any(_compare("eq", actual, option, found) for option in options)
        return hit if op == "in" else not hit
    if op in ("matches", "not_matches"):
        if actual is None:
            return op == "not_matches"
        hit = re.search(str(expected), str(actual)) is not None
        return hit if op == "matches" else not hit
    if op in ("contains", "not_contains"):
        if actual is None:
            return op == "not_contains"
        if isinstance(actual, (list, tuple, set)):
            hit = any(_compare("eq", item, expected, True) for item in actual)
        else:
            hit = str(expected) in str(actual)
        return hit if op == "contains" else not hit
    raise PolicyError(f"Unknown operator '{op}'")


def _pretty(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (list, tuple)):
        return ", ".join(_pretty(v) for v in value)
    return str(value)


class _SafeDict(dict):
    def __missing__(self, key: str) -> str:  # noqa: D105
        return ""


def format_reason(template: str, params: dict[str, Any]) -> str:
    """Fill ``{placeholders}`` in a rule reason with call parameters."""
    try:
        return template.format_map(_SafeDict({k: _pretty(v) for k, v in params.items()}))
    except (ValueError, IndexError):
        return template


# ---------------------------------------------------------------------------
# rule model
# ---------------------------------------------------------------------------
@dataclass
class Rule:
    id: str
    decision: str
    severity: str = "medium"
    description: str = ""
    reason: str = ""
    tool: str | list[str] | None = None
    when: dict[str, Any] | None = None
    enabled: bool = True
    tags: list[str] = field(default_factory=list)

    def tool_matches(self, tool: str) -> bool:
        if self.tool in (None, "*", ["*"]):
            return True
        patterns = self.tool if isinstance(self.tool, list) else [self.tool]
        return any(fnmatch.fnmatchcase(tool, pattern) for pattern in patterns)

    def matches(self, params: dict[str, Any]) -> tuple[bool, list[dict[str, Any]]]:
        if not self.when:
            return True, []
        return _eval_when(self.when, params)

    def summary(self) -> str:
        tool = ", ".join(self.tool) if isinstance(self.tool, list) else (self.tool or "*")
        condition = _summarize_when(self.when)
        return f"{tool} {condition}".strip()


def _eval_when(when: dict[str, Any], params: dict[str, Any]) -> tuple[bool, list[dict[str, Any]]]:
    if not when:
        return True, []

    if "any" in when:
        results = [_eval_when(part, params) for part in when["any"]]
        evidence: list[dict[str, Any]] = [{
            "expr": f"ANY of {len(results)} conditions",
            "actual": None,
            "matched": any(ok for ok, _ in results),
            "group": True,
        }]
        for ok, child in results:
            evidence.extend(child)
        return any(ok for ok, _ in results), evidence

    if "all" in when:
        results = [_eval_when(part, params) for part in when["all"]]
        evidence = [{
            "expr": f"ALL of {len(results)} conditions",
            "actual": None,
            "matched": all(ok for ok, _ in results),
            "group": True,
        }]
        for ok, child in results:
            evidence.extend(child)
        return all(ok for ok, _ in results), evidence

    if "not" in when:
        ok, child = _eval_when(when["not"], params)
        evidence = [{"expr": "NOT", "actual": None, "matched": not ok, "group": True}]
        evidence.extend(child)
        return not ok, evidence

    matched = True
    evidence = []
    for path, condition in when.items():
        found, actual = _resolve(params, path)
        if isinstance(condition, dict):
            for op, expected in condition.items():
                if op not in _OPERATORS:
                    raise PolicyError(f"Unknown operator '{op}' for field '{path}'")
                ok = _compare(op, actual, expected, found)
                evidence.append({
                    "expr": f"{path} {_OP_SYMBOLS[op]} {_pretty(expected)}",
                    "actual": None if actual is None else _pretty(actual),
                    "matched": ok,
                })
                matched = matched and ok
        else:
            ok = _compare("eq", actual, condition, found)
            evidence.append({
                "expr": f"{path} == {_pretty(condition)}",
                "actual": None if actual is None else _pretty(actual),
                "matched": ok,
            })
            matched = matched and ok
    return matched, evidence


def _summarize_when(when: dict[str, Any] | None) -> str:
    if not when:
        return ""
    if "any" in when:
        return "(" + " OR ".join(_summarize_when(part) for part in when["any"]) + ")"
    if "all" in when:
        return "(" + " AND ".join(_summarize_when(part) for part in when["all"]) + ")"
    if "not" in when:
        return "NOT " + _summarize_when(when["not"])
    parts = []
    for path, condition in when.items():
        if isinstance(condition, dict):
            for op, expected in condition.items():
                parts.append(f"{path} {_OP_SYMBOLS.get(op, op)} {_pretty(expected)}")
        else:
            parts.append(f"{path} == {_pretty(condition)}")
    return " AND ".join(parts)


# ---------------------------------------------------------------------------
# verdict
# ---------------------------------------------------------------------------
@dataclass
class RuleHit:
    id: str
    decision: str
    severity: str
    description: str
    reason: str
    selected: bool = False
    evidence: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "decision": self.decision,
            "severity": self.severity,
            "description": self.description,
            "reason": self.reason,
            "selected": self.selected,
            "evidence": self.evidence,
        }


@dataclass
class Verdict:
    decision: str
    reason: str
    risk: str
    hits: list[RuleHit]
    policy_version: str
    evaluation_ms: float

    @property
    def selected_rule(self) -> RuleHit | None:
        return next((hit for hit in self.hits if hit.selected), None)

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "reason": self.reason,
            "risk": self.risk,
            "matched_rules": [hit.to_dict() for hit in self.hits],
            "policy_version": self.policy_version,
            "evaluation_ms": self.evaluation_ms,
        }


# ---------------------------------------------------------------------------
# engine
# ---------------------------------------------------------------------------
class PolicyEngine:
    """Loads a policy document and evaluates tool calls against it."""

    def __init__(self, document: dict[str, Any], source: str = "<memory>"):
        self.source = source
        self.disabled_ids: set[str] = set()
        self.hit_counts: dict[str, int] = {}
        self.loaded_at = datetime.now(timezone.utc)
        self._load(document)

    # -- construction -------------------------------------------------------
    @classmethod
    def from_path(cls, path: str | Path | None = None) -> "PolicyEngine":
        target = Path(path) if path else DEFAULT_POLICY_PATH
        if not target.exists():
            raise PolicyError(f"Policy file not found: {target}")
        with target.open("r", encoding="utf-8") as handle:
            document = yaml.safe_load(handle) or {}
        if not isinstance(document, dict):
            raise PolicyError("Policy document must be a mapping at the top level")
        return cls(document, source=str(target))

    @classmethod
    def from_dict(cls, document: dict[str, Any]) -> "PolicyEngine":
        return cls(document, source="<memory>")

    @classmethod
    def default(cls) -> "PolicyEngine":
        return cls.from_path(DEFAULT_POLICY_PATH)

    # -- loading ------------------------------------------------------------
    def _load(self, document: dict[str, Any]) -> None:
        self.document = document
        self.version = str(document.get("version") or "1")
        metadata = document.get("metadata") or {}
        self.name = metadata.get("name") or "ConsentGate Policy"
        self.description = metadata.get("description") or ""
        self.settings = dict(document.get("settings") or {})

        defaults = document.get("defaults") or {}
        self.default_decision = str(defaults.get("decision") or "ASK").upper()
        if self.default_decision not in DECISIONS:
            raise PolicyError(f"Invalid default decision: {self.default_decision}")
        self.default_severity = str(defaults.get("severity") or "medium").lower()
        self.default_reason = defaults.get("reason") or (
            "No policy rule matched this tool call; a human must decide."
        )

        self.mode = str(document.get("evaluation") or "first_match").lower()
        if self.mode not in EVALUATION_MODES:
            raise PolicyError(f"Unknown evaluation mode: {self.mode}")

        rules_doc = document.get("rules")
        if not isinstance(rules_doc, list) or not rules_doc:
            raise PolicyError("Policy must contain a non-empty 'rules' list")

        self.rules: list[Rule] = []
        seen: set[str] = set()
        for raw in rules_doc:
            rule = self._parse_rule(raw)
            if rule.id in seen:
                raise PolicyError(f"Duplicate rule id: {rule.id}")
            seen.add(rule.id)
            rule.enabled = rule.id not in self.disabled_ids
            self.rules.append(rule)

    def _parse_rule(self, raw: dict[str, Any]) -> Rule:
        if not isinstance(raw, dict):
            raise PolicyError("Each rule must be a mapping")
        rule_id = raw.get("id")
        if not rule_id:
            raise PolicyError("Every rule needs an 'id'")
        decision = str(raw.get("decision") or "ASK").upper()
        if decision not in DECISIONS:
            raise PolicyError(f"Rule '{rule_id}' has invalid decision '{decision}'")
        severity = str(raw.get("severity") or "medium").lower()
        if severity not in SEVERITY_ORDER:
            raise PolicyError(f"Rule '{rule_id}' has invalid severity '{severity}'")
        tool = raw.get("tool", "*")
        if isinstance(tool, list):
            if not all(isinstance(item, str) for item in tool):
                raise PolicyError(f"Rule '{rule_id}' tool list must contain strings")
        elif not isinstance(tool, str):
            raise PolicyError(f"Rule '{rule_id}' tool must be a string or list")
        when = raw.get("when")
        if when is not None and not isinstance(when, dict):
            raise PolicyError(f"Rule '{rule_id}' when must be a mapping")
        if when:
            self._validate_when(rule_id, when)
        return Rule(
            id=str(rule_id),
            decision=decision,
            severity=severity,
            description=str(raw.get("description") or ""),
            reason=str(raw.get("reason") or ""),
            tool=tool,
            when=when,
            tags=list(raw.get("tags") or []),
        )

    def _validate_when(self, rule_id: str, when: dict[str, Any]) -> None:
        if "any" in when or "all" in when:
            children = when.get("any") or when.get("all")
            if not isinstance(children, list) or not children:
                raise PolicyError(f"Rule '{rule_id}': '{'any' if 'any' in when else 'all'}' needs a list")
            for child in children:
                if not isinstance(child, dict):
                    raise PolicyError(f"Rule '{rule_id}': nested conditions must be mappings")
                self._validate_when(rule_id, child)
            return
        if "not" in when:
            child = when["not"]
            if not isinstance(child, dict):
                raise PolicyError(f"Rule '{rule_id}': 'not' needs a mapping")
            self._validate_when(rule_id, child)
            return
        for path, condition in when.items():
            if isinstance(condition, dict):
                for op, value in condition.items():
                    if op not in _OPERATORS:
                        raise PolicyError(f"Rule '{rule_id}': unknown operator '{op}'")
                    if op in ("matches", "not_matches"):
                        try:
                            re.compile(str(value))
                        except re.error as exc:
                            raise PolicyError(
                                f"Rule '{rule_id}': invalid regex {value!r} ({exc})"
                            ) from exc
            elif isinstance(condition, (dict, list)):
                raise PolicyError(f"Rule '{rule_id}': unsupported condition for '{path}'")

    # -- evaluation ---------------------------------------------------------
    def evaluate(self, tool: str, params: dict[str, Any] | None = None) -> Verdict:
        params = params or {}
        started = time.perf_counter()
        hits: list[RuleHit] = []

        for rule in self.rules:
            if not rule.enabled or not rule.tool_matches(tool):
                continue
            ok, evidence = rule.matches(params)
            if not ok:
                continue
            self.hit_counts[rule.id] = self.hit_counts.get(rule.id, 0) + 1
            hits.append(RuleHit(
                id=rule.id,
                decision=rule.decision,
                severity=rule.severity,
                description=rule.description,
                reason=format_reason(rule.reason, {**params, "_tool": tool}),
                evidence=evidence,
            ))

        if not hits:
            verdict = Verdict(
                decision=self.default_decision,
                reason=format_reason(self.default_reason, params),
                risk=self.default_severity,
                hits=[],
                policy_version=self.version,
                evaluation_ms=0.0,
            )
        else:
            if self.mode == "deny_overrides":
                winner = max(hits, key=lambda hit: DECISION_ORDER[hit.decision])
            else:
                winner = hits[0]
            winner.selected = True
            verdict = Verdict(
                decision=winner.decision,
                reason=winner.reason or f"Matched rule '{winner.id}'",
                risk=winner.severity,
                hits=hits,
                policy_version=self.version,
                evaluation_ms=0.0,
            )

        verdict.evaluation_ms = round((time.perf_counter() - started) * 1000, 3)
        return verdict

    # -- management ---------------------------------------------------------
    def reload(self, path: str | Path | None = None) -> "PolicyEngine":
        target = Path(path) if path else Path(self.source)
        with target.open("r", encoding="utf-8") as handle:
            document = yaml.safe_load(handle) or {}
        self.disabled_ids = {rule.id for rule in self.rules if not rule.enabled}
        self.source = str(target)
        self.loaded_at = datetime.now(timezone.utc)
        self.hit_counts = {}
        self._load(document)
        return self

    def set_enabled(self, rule_id: str, enabled: bool) -> Rule:
        rule = next((item for item in self.rules if item.id == rule_id), None)
        if rule is None:
            raise KeyError(rule_id)
        rule.enabled = enabled
        if enabled:
            self.disabled_ids.discard(rule_id)
        else:
            self.disabled_ids.add(rule_id)
        return rule

    def rule(self, rule_id: str) -> Rule | None:
        return next((item for item in self.rules if item.id == rule_id), None)

    def rules_view(self) -> list[dict[str, Any]]:
        return [{
            "id": rule.id,
            "description": rule.description,
            "tool": rule.tool,
            "decision": rule.decision,
            "severity": rule.severity,
            "enabled": rule.enabled,
            "reason": rule.reason,
            "tags": rule.tags,
            "condition": _summarize_when(rule.when),
            "hits": self.hit_counts.get(rule.id, 0),
        } for rule in self.rules]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "source": self.source,
            "loaded_at": self.loaded_at.isoformat(),
            "mode": self.mode,
            "defaults": {
                "decision": self.default_decision,
                "severity": self.default_severity,
                "reason": self.default_reason,
            },
            "settings": self.settings,
            "rules": self.rules_view(),
        }
