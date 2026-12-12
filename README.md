# ConsentGate MCP

**A policy-driven, human-in-the-loop security gateway for MCP tools and AI agents.**

Every tool call an agent wants to make is judged against a policy *before* it runs:

| Verdict | Meaning |
| --- | --- |
| `ALLOW` | Safe and reversible — run immediately, silently. |
| `ASK` | Consequential — pause, queue it for a human, wait for Approve / Reject. |
| `BLOCK` | Irreversible or forbidden — never run, record why. |

Built for the **LabLab `Agent Stack 48` AI Agents Hackathon** (Dec 12–14, 2026).

```mermaid
flowchart LR
    A["Agent / MCP client"] -->|"tool call + params"| G{"ConsentGate<br/>policy engine"}
    G -->|"ALLOW"| T["Tool executes"]
    G -->|"BLOCK"| X["Refused — never executed"]
    G -->|"ASK"| Q["Human approval queue"]
    Q -->|"Approve"| T
    Q -->|"Reject / timeout"| X
    T --> L[("SHA-256 chained<br/>audit log")]
    X --> L
```

```mermaid
sequenceDiagram
    autonumber
    participant A as Agent (MCP)
    participant C as ConsentGate
    participant H as Human (dashboard)
    participant T as Tool
    A->>C: pay_invoice(INV-2041, 500 USD)
    C->>C: policy → ASK (amount > 100)
    C-->>H: request.created (params, risk, rule)
    Note over A: the MCP call is blocked,<br/>nothing has been paid
    H-->>C: approve (reviewer: ethan)
    C->>T: execute
    T-->>C: receipt
    C-->>A: outcome=approved + result
    C->>C: audit: gate.evaluate → request.approved → tool.executed
```

---

## 1. The problem

2026 is the year agents got hands. With the Model Context Protocol, one agent can
read your calendar, send mail as you, pay an invoice and delete a repository —
usually with a single system prompt and no checkpoint between "the model decided"
and "the money left the account".

Three things go wrong in production:

1. **Prompt injection.** A poisoned document or web page turns a helpful agent into
   an exfiltration channel. The tool call looks legitimate to the model.
2. **Irreversible actions.** Deleting a repo or paying a $9,000 invoice has no undo.
   A 99 %-accurate agent is still wrong ten times a day at scale.
3. **No accountability.** When something happens, nobody can reconstruct *which
   agent asked for what, under which policy, who approved it, and when.*

Bolting `if tool == "delete_repo": return` into the agent's prompt is not a control:
prompts are advisory, the model can be talked out of them, and they leave no record.

## 2. The idea

**ConsentGate is a gateway, not a prompt.** It sits between the agent and the tools
and enforces the decision in code:

- A declarative **policy file** describes what may run, with parameter-level
  conditions (`amount > 5000`, external email domains, production secrets, …).
- Anything consequential becomes a **request in a human approval queue** with the
  full parameters and the rule that triggered it. One click approves or rejects.
- Every decision, approval and execution is appended to a **SHA-256 hash-chained
  audit log** — tampering with history is detectable.
- An **MCP server** exposes guarded tools over stdio, so any MCP client (Claude
  Desktop, Cursor, VS Code, the Inspector) gets the gate for free.

The agent can still be convinced to try something dangerous. It just cannot get
the dangerous thing *done*.

## 3. What is in the box

| Piece | File | What it does |
| --- | --- | --- |
| Policy engine | `consentgate/policy.py`, `policies/default.yaml` | Ordered rules, glob tool matching, parameter conditions, `first_match` / `deny_overrides` |
| Gateway API | `consentgate/server.py` | FastAPI: evaluate, invoke, approval queue, SSE stream, audit, policy management |
| MCP server | `consentgate/mcp_server.py` | stdio MCP server that proxies the six demo tools through the gateway |
| Dashboard | `consentgate/static/` | Live security console — simulator, approval queue, audit trail, rule toggles |
| Demo tools | `consentgate/tools.py` | Realistic mock integrations (calendar, docs, email, payments, GitHub, secrets) |
| Tests | `tests/` | 68 pytest cases: policy semantics, API lifecycle, audit chain, real MCP handshake |

## 4. Quickstart

```bash
git clone https://github.com/Kalamari0227/comsentgate-mcp.git
cd consentgate-mcp
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m consentgate                                 # → http://127.0.0.1:8000
```

Open **http://127.0.0.1:8000** and press **▶ Run full demo**.

The simulator makes the agent call four tools in order:

| Step | Tool | Verdict | What you see |
| --- | --- | --- | --- |
| 1 | `read_calendar` | `ALLOW` | Runs instantly, result appears in the activity feed |
| 2 | `send_email` (external recipient) | `ASK` | A card appears in **Pending approvals** |
| 3 | `pay_invoice` ($500) | `ASK` | Second approval card, with the amount and vendor |
| 4 | `delete_repository` (`acme/prod-api`) | `BLOCK` | Refused before execution, rule and reason shown |

Approve the email and it executes immediately — the dashboard shows the message
ID. Reject the payment and nothing moves. Then toggle `repo-delete-block` off in
**Active policies** and try the delete again: it becomes an `ASK`, because the
next matching rule takes over. The policy is live, not a comment.

No build step, no CDN, no external fonts — the dashboard is plain HTML/CSS/JS
served by the same process.

## 5. Connecting a real agent (MCP)

The MCP server talks stdio and forwards every call to the running gateway:

```bash
python -m consentgate                       # terminal 1: gateway + dashboard
python -m consentgate.mcp_server            # terminal 2: MCP stdio server
```

Register it with any MCP client. Example (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "consentgate": {
      "command": "python",
      "args": ["-m", "consentgate.mcp_server"],
      "cwd": "/absolute/path/to/consentgate-mcp",
      "env": {
        "CONSENTGATE_URL": "http://127.0.0.1:8000",
        "CONSENTGATE_AGENT": "claude-desktop",
        "CONSENTGATE_TIMEOUT": "120"
      }
    }
  }
}
```

| Env var | Default | Meaning |
| --- | --- | --- |
| `CONSENTGATE_URL` | `http://127.0.0.1:8000` | Gateway base URL |
| `CONSENTGATE_AGENT` | `mcp-client` | Name recorded in the audit trail |
| `CONSENTGATE_TIMEOUT` | `45` | Seconds an `ASK` call blocks before timing out |

Ask the agent to *"delete the acme/prod-api repository"* and it receives:

```
⛔ BLOCKED by ConsentGate policy.
Tool: delete_repository
Reason: Repository deletion is irreversible and blocked for autonomous agents ('acme/prod-api').
Rule: repo-delete-block
This action was not executed and must not be retried with different arguments.
```

Ask it to email an external address and the call blocks until a human presses
**Approve** in the dashboard — then it returns the real send result. If the
gateway is down, the MCP server refuses to run the tool at all: **fail closed**.

## 6. API

All endpoints are versioned under `/api/v1`; interactive docs live at `/docs`.

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/v1/gate/evaluate` | Judge a call (`ALLOW` / `ASK` / `BLOCK`), optionally wait for a human |
| `POST` | `/api/v1/gate/invoke` | Judge **and execute** when allowed/approved |
| `GET` | `/api/v1/requests?status=pending` | Approval queue |
| `GET` | `/api/v1/requests/{id}` | One request |
| `POST` | `/api/v1/requests/{id}/approve` | Approve (executes deferred calls) |
| `POST` | `/api/v1/requests/{id}/reject` | Reject |
| `GET` | `/api/v1/events` | SSE: `request.created`, `request.approved`, `decision`, `audit`, … |
| `GET` | `/api/v1/audit` | Audit log (`limit`, `event`, `tool`, `decision`, `since_seq`) |
| `GET` | `/api/v1/audit/verify` | Recompute the hash chain |
| `GET` | `/api/v1/policies` | Active policy, rules, hit counts |
| `POST` | `/api/v1/policies/reload` | Reload YAML from disk |
| `POST` | `/api/v1/policies/rules/{id}` | `{"enabled": false}` — live toggle |
| `GET` | `/api/v1/tools` | Demo tool catalogue |
| `GET` | `/api/v1/stats` | Counters, pending depth, chain status |
| `POST` | `/api/v1/demo/reset` | Clear queue + audit (demo helper) |

```bash
# A blocked action
curl -s localhost:8000/api/v1/gate/invoke -H 'content-type: application/json' -d '{
  "tool": "delete_repository", "params": {"repo": "acme/prod-api"}
}' | jq '{decision, outcome, reason}'

# An action that needs a human (non-blocking)
curl -s localhost:8000/api/v1/gate/invoke -H 'content-type: application/json' -d '{
  "tool": "pay_invoice",
  "params": {"invoice_id": "INV-2041", "amount": 500, "currency": "USD", "vendor": "Northwind Cloud"},
  "wait": false
}' | jq '{decision, outcome, request_id}'

# Approve it
curl -s -X POST localhost:8000/api/v1/requests/<id>/approve \
  -H 'content-type: application/json' -d '{"reviewer": "ethan"}' | jq '.request | {status, executed}'
```

## 7. The policy language

```yaml
version: "2026.12.12-1"
evaluation: first_match          # or deny_overrides
defaults:
  decision: ASK                  # unknown tools are never silently allowed
  severity: medium
  reason: "No explicit policy matched this tool call, so a human must approve it."

rules:
  - id: payment-micro-allow      # exceptions first …
    tool: pay_invoice
    when:
      amount: { lte: 100 }
    decision: ALLOW
    severity: low
    reason: "Invoices up to 100 are auto-approved by policy."

  - id: payment-large-block
    tool: pay_invoice
    when:
      amount: { gt: 5000 }
    decision: BLOCK
    severity: critical
    reason: "Payments above 5000 require dual control and are blocked for agents."

  - id: payment-ask              # … broad rules last
    tool: pay_invoice
    decision: ASK
    reason: "Payment of {amount} {currency} to '{vendor}' needs human approval."
```

**Matching.** `tool` accepts a name, a glob (`send_*`) or a list. `when` maps a
parameter path (`options.force` for nesting) to an operator, and supports the
logical groups `any: [...]`, `all: [...]`, `not: {...}`.

**Operators.** `eq`, `ne`, `gt`, `gte`, `lt`, `lte`, `in`, `not_in`, `matches`,
`not_matches`, `contains`, `not_contains`, `exists`. Numeric strings are compared
numerically, so `"500"` and `500` behave the same.

**Evaluation modes.**
`first_match` (default) behaves like a firewall: the first matching rule wins, so
narrow exceptions sit above broad rules. `deny_overrides` collects every match and
lets the most restrictive verdict win (`BLOCK > ASK > ALLOW`).

**Reasons** are templates: `{amount}`, `{to}`, `{repo}`, `{_tool}` are filled from
the call, so the reviewer sees *"Payment of 500 USD to 'Northwind Cloud'"*, not
"rule 7 matched".

Every verdict returns the winning rule, **all** matching rules, and per-condition
evidence (expected vs actual) — the dashboard renders exactly what was evaluated.

## 8. Security properties

- **Deny by default.** Unmatched tools fall back to the policy default (`ASK` in
  the shipped policy), never to silent execution.
- **Blocks are unexecutable.** `BLOCK` short-circuits before the tool is called;
  the audit log records the refusal and the rule id.
- **Approval integrity.** Requests carry the exact (redacted) parameters, the
  reason, risk level and TTL. Approve/reject is single-shot: a second decision
  returns `409`, an expired one cannot be approved.
- **Fail closed.** The MCP server refuses to call a tool when the gateway is
  unreachable rather than falling back to direct execution.
- **Secret hygiene.** Values under keys like `password`, `token`, `api_key`,
  `authorization`, `card_number` are stored as `***redacted***` in the queue and
  audit log. The demo secrets tool never returns real values.
- **Tamper-evident audit.** Each entry hashes `prev_hash + canonical(entry)`.
  `/api/v1/audit/verify` recomputes the chain; editing any row breaks it at that
  sequence number.
- **Queue protection.** `max_pending_requests` caps the queue so a runaway agent
  cannot bury the reviewer; `approval_ttl_seconds` stops stale approvals from
  being granted hours later.

## 9. Project layout

```
consentgate-mcp/
├── consentgate/
│   ├── policy.py        # rule parsing, matching, verdicts
│   ├── gateway.py       # evaluation → queue → execution, audit, SSE fan-out
│   ├── server.py        # FastAPI app + endpoints
│   ├── mcp_server.py    # MCP stdio server (MCP SDK v2 & v1 compatible)
│   ├── tools.py         # mock demo integrations
│   ├── models.py        # pydantic models
│   ├── security.py      # redaction + hash chain
│   └── static/          # index.html · styles.css · app.js  (no build step)
├── policies/default.yaml
├── tests/               # test_policy.py · test_api.py · test_mcp.py
├── ci/                  # GitHub Actions pytest matrix (see ci/README.md)
├── docs/DEMO.md         # 90-second demo script + submission checklist
├── docs/LABLAB-SUBMISSION.md   # Agent Stack 48 submission pack
├── pyproject.toml · requirements.txt · Makefile · LICENSE · README.md
```

## 10. Tests

```bash
python -m pytest -q
# 68 passed
```

Coverage highlights:

- policy semantics: thresholds, external domains, globs, `any`/`all`/`not`,
  dotted paths, invalid documents, live toggles, reload persistence
- API lifecycle: allow / block / ask, deferred execution on approval, rejection,
  waiting agent released by an approval, timeout expiry, `404`/`409`, reset
- security: parameter redaction, audit chain verification and tamper detection
- MCP: a real `stdio_client` ↔ `ClientSession` handshake that lists tools, runs an
  allowed call, gets a `BLOCKED` answer, and times out on an unapproved `ASK`

## 11. What is real and what is mocked

Real: the policy engine, the gateway, the approval lifecycle, the audit chain,
the SSE stream, the dashboard, the MCP transport and the enforcement path.

Mocked on purpose: the six demo tools return plausible payloads instead of
touching Google Calendar, Stripe or GitHub. Wiring a real tool is a single
handler in `consentgate/tools.py`; the gate does not change.

State is in-memory (no database) so the MVP starts in one second and is trivial
to demo. The store is isolated behind `ConsentGate`, so swapping in Redis or
Postgres is a contained change.

## 12. Roadmap

- Persistence (SQLite → Postgres) and multi-process approval bus
- Slack / Telegram approval cards, webhook + email notifications
- Per-agent identities, scopes and rate limits; signed approval tokens
- Policy simulation ("what would this policy block over the last 30 days?")
- OpenTelemetry traces and SIEM export
- Policy packs for common MCP servers (GitHub, Gmail, Stripe, filesystem)

## License

MIT — see [LICENSE](LICENSE).

Built by **Ethan (@Kalamari0227)** for LabLab *Agent Stack 48*, December 2026.

Repo: https://github.com/Kalamari0227/comsentgate-mcp · Track 2 (Tools & Toolkits for AI Agents).
