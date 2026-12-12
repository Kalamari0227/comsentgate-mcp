# ConsentGate MCP — LabLab *Agent Stack 48* submission pack

Copy-paste ready text for the LabLab submission form. Every block below is written for the
form field named above it. Nothing here needs editing except the video link.

| | |
| --- | --- |
| Hackathon | Agent Stack 48 — AI Agents & Tools Hackathon (lablab, fully online) |
| Page | https://lablab.build/ai-hackathons/agent-stack-48-ai-agents-hackathon |
| **Track to enter** | **Track 2 — Tools & Toolkits for AI Agents** (MCP servers are named in the brief) |
| Submission deadline | **2026-12-13 15:00 UTC = 2026-12-14 00:00 KST** (the live dashboard closes at 15:00 UTC; the written brief says 16:00 UTC — keep the earlier one) |
| Repo | https://github.com/Kalamari0227/comsentgate-mcp |
| Build window | 2026-12-12 01:00 ~ 2026-12-14 01:00 KST |

**One requirement to respect:** for a tool submission the judges must see *an agent using the
tool*, not only a dashboard. The 90-second video below therefore spends its second half on a real
MCP client (Claude Desktop, Cursor or the MCP Inspector) receiving `ALLOW`, `ASK` and `BLOCK`
answers. The dashboard simulator alone is not enough for this track.

---

## 1. Form fields

### Project title

```
ConsentGate MCP
```

### Tagline (max ~100 characters)

```
Agents get hands. Humans keep the veto — a policy-enforced consent gate for every MCP tool call.
```

Alternative, shorter:

```
An MCP server with a conscience: ALLOW, ASK or BLOCK before any tool call runs.
```

### Track

```
Tools & Toolkits for AI Agents
```

### Short description (~50 words — for the project card)

```
ConsentGate is a drop-in MCP gateway that judges every agent tool call against a declarative
policy and returns ALLOW, ASK or BLOCK before anything executes. Consequential calls pause in a
live approval console with their exact parameters and the rule that caught them; every decision
lands in a SHA-256 hash-chained audit log.
```

### Long description (~300 words — for the project page)

```
Agents in 2026 have hands: through MCP one agent can read a calendar, send mail as you, pay an
invoice and delete a repository. Between "the model decided" and "the money left the account"
there is usually nothing. Prompt-level guardrails do not fix this — a prompt is advisory, the
model can be talked out of it, and it leaves no record.

ConsentGate is a gateway, not a prompt. It sits between the agent and its tools and enforces the
decision in code. Every call is matched against a declarative YAML policy with parameter-level
conditions (amount > 5000, external email domains, protected repositories) and gets one of three
verdicts: ALLOW runs immediately, ASK pauses the call and queues it for a human, BLOCK never runs
and records why. Unmatched tools never fall through to silent execution — the policy default is
ASK, so the gate fails closed.

An ASK becomes a request in a live approval console: the reviewer sees the exact (redacted)
parameters, the risk level, a TTL, and the rule id plus per-condition evidence that triggered it.
One click approves and the deferred call executes; a rejection, a timeout or a second decision on
the same request changes nothing. Every evaluation, approval, rejection and execution is appended
to a SHA-256 hash-chained audit log, so history can be recomputed and tampering is detectable at
the exact sequence number.

The project ships a stdio MCP server, so any MCP client — Claude Desktop, Cursor, VS Code, the
Inspector — gets the gate with no integration work: it lists the tools, and a BLOCK comes back to
the model as a refusal it cannot retry past. If the gateway is unreachable the server refuses to
run the tool at all.

The bundled dashboard reproduces the whole attack path — read the calendar, email an outsider,
pay a $500 invoice, delete production — and shows each call allowed, paused or refused. 68 tests
cover the policy semantics, the approval lifecycle, the audit chain and a real MCP handshake.
```

### Built with / tech stack

```
Python 3.10+ · FastAPI · MCP (Model Context Protocol) Python SDK, stdio transport · Pydantic ·
Server-Sent Events · declarative YAML policy DSL · SHA-256 hash-chained audit log ·
vanilla HTML/CSS/JS dashboard (no build step) · pytest (68 tests) · GitHub Actions workflow
(pytest matrix on 3.10 and 3.12)
```

Tags for the tag picker: `Python`, `FastAPI`, `MCP`, `AI Agents`, `Security`,
`Human-in-the-Loop`, `Policy Engine`, `Developer Tools`, `Open Source`.

### Key features (bullets, if the form takes a list)

```
- Three-verdict policy engine (ALLOW / ASK / BLOCK) with parameter conditions, glob tool
  matching, any/all/not groups, dotted paths, and two evaluation modes (first_match,
  deny_overrides).
- Deny by default: an unmatched tool is never silently allowed.
- Human approval queue with single-shot decisions, TTL expiry, a pending-depth cap, and the
  exact parameters, risk level, winning rule and per-condition evidence attached to each request.
- Blocks are unexecutable: BLOCK short-circuits before the tool is called and the refusal is
  audited with its rule id.
- SHA-256 hash-chained audit log with /api/v1/audit/verify to recompute the chain and locate
  tampering.
- Secret hygiene: keys like password, token, api_key, authorization, card_number are stored as
  ***redacted*** in the queue and the audit log.
- stdio MCP server that proxies the tools through the gate; fails closed when the gateway is down.
- Live security console: agent simulator, one-click approve/reject, real-time audit feed over SSE,
  and policy rules you can toggle off to watch the verdict change.
- 68 pytest cases, including a real stdio_client ↔ ClientSession MCP handshake.
```

### How it was built (architecture paragraph, if asked)

```
Three layers. policy.py parses the YAML document into ordered rules and evaluates a call,
returning the verdict together with every matching rule and per-condition evidence. gateway.py
owns the state machine: evaluate → (queue an ASK) → execute, appends the hash-chained audit
entries, and fans events out to the dashboard over SSE. server.py is a FastAPI app exposing
/api/v1 (evaluate, invoke, requests, approve, reject, events, audit, audit/verify, policies,
tools, stats). mcp_server.py is a thin stdio MCP server: it lists the six demo tools and forwards
every call to POST /api/v1/gate/invoke, blocking on an ASK until a human decides or the timeout
fires. tools.py holds the mock integrations, so wiring a real Calendar, Stripe or GitHub call is
one handler — the gate does not change.
```

### What is real and what is mocked (honesty block — judges reward it)

```
Real: the policy engine, the gateway, the approval lifecycle, the hash-chained audit log, the SSE
stream, the dashboard, the MCP transport and the whole enforcement path.
Mocked on purpose: the six demo tools return plausible payloads instead of touching Google
Calendar, Stripe or GitHub. State is in memory (no database) so the MVP starts in one second and
is trivial to demo; the store is isolated behind the ConsentGate class, so swapping in Redis or
Postgres is a contained change.
```

### Try it out / demo link

```
git clone https://github.com/Kalamari0227/comsentgate-mcp.git
cd comsentgate-mcp
pip install -r requirements.txt
python -m consentgate     # dashboard on http://127.0.0.1:8000 → press "Run full demo"
```

### Links

| Field | Value |
| --- | --- |
| Repository | https://github.com/Kalamari0227/comsentgate-mcp |
| Demo video | _(paste the YouTube unlisted link after recording)_ |
| Live demo | `http://127.0.0.1:8000` (runs locally, no hosted instance) |

---

## 2. 90-second demo video

### Before you record (2 minutes)

```bash
python -m pytest -q          # 68 passed
python -m consentgate        # http://127.0.0.1:8000
```

- One browser window, full screen, bookmarks and tabs hidden, zoom 100 %, width ≥ 1440 px.
- Press **Reset demo** once so the queue and audit log start empty; the top-right `live` badge
  must be green (SSE connected).
- Terminal 2 ready: `python -m consentgate.mcp_server`, plus an MCP client (Claude Desktop or the
  MCP Inspector) already pointed at it — the agent scene must not be fumbled on camera.

### Shot list

| Time | On screen | Narration (English) |
| --- | --- | --- |
| 0:00–0:10 | Dashboard, all four panels | "This is ConsentGate. It sits between an AI agent and its tools, and judges every call before it runs." |
| 0:10–0:20 | Press **▶ Run full demo** | "The agent wants to read a calendar, email a partner, pay a $500 invoice and delete a production repository." |
| 0:20–0:30 | `read_calendar` lands in the activity feed as ALLOW | "Read-only work is allowed and runs instantly. No friction where nothing is at stake." |
| 0:30–0:42 | Two cards in **Pending approvals**, hover the parameters and the rule id | "The email and the payment are paused. I can see the exact parameters, the risk, and the rule that stopped them." |
| 0:42–0:50 | **Approve** the email | "One click and it executes — the message id comes back to the agent. Nothing was sent without me." |
| 0:50–0:56 | **Reject** the payment | "The payment I reject never leaves the account. There is no undo I have to rely on." |
| 0:56–1:04 | `delete_repository` → BLOCK badge | "Deleting production is blocked outright — by policy, not by a prompt. The agent cannot argue its way past this." |
| 1:04–1:14 | Toggle `repo-delete-block` off, retry the delete from the edge-case chips | "The policy is live. Turn the block rule off and the same call falls through to the next rule — now it needs me." |
| 1:14–1:22 | Switch to the MCP client: ask the agent to delete `acme/prod-api` | "Same gate, real client. The model gets a refusal with the rule id, and cannot retry around it." |
| 1:22–1:30 | Audit trail scroll + `chain verified` badge | "Every decision, approval and block is hash-chained. Edit one row and the chain breaks at that sequence number." |

**Closing line:** "ConsentGate — agents get hands, humans keep the veto."

### Recording tips

- Wait ~0.5 s after each approval click so the card animation and the result are both caught.
- If you show the terminal, three seconds of `68 passed` is enough — do not scroll logs.
- On-screen captions in English, coloured to match the UI: ALLOW green, ASK amber, BLOCK red.
- Upload to YouTube as **Unlisted** (not Private), title
  `ConsentGate MCP — Agent Stack 48 demo`, and put the repo URL in the description.

---

## 3. Submission checklist

- [ ] `python -m pytest -q` → `68 passed`
- [ ] `python -m consentgate` → dashboard loads, `live` badge green
- [ ] Run full demo → 2 approval cards, 4 activity entries (ALLOW / ASK / ASK / BLOCK)
- [ ] Approve → `request.approved` + `tool.executed` in the audit trail
- [ ] `/api/v1/audit/verify` → `{"valid": true}`
- [ ] MCP client scene recorded (agent gets BLOCKED, then an email blocked until approved)
- [ ] Video uploaded as Unlisted, link pasted above and into the form
- [ ] Repo public, MIT licence visible, README links resolve
- [ ] (optional) Enable CI: add `ci/github-actions-tests.yml` as `.github/workflows/tests.yml` on
      GitHub so the Actions tab shows a green run for the judges
- [ ] Submit before **2026-12-14 00:00 KST** (15:00 UTC) — an hour before the brief's stated cutoff
