# ConsentGate — 데모 영상 & LabLab 제출 가이드

> 대상: Ethan님. 90초 데모 영상 녹화용 대본과 LabLab `Agent Stack 48` 제출 체크리스트입니다.

---

## 0. 녹화 전 준비 (2분)

```bash
cd consentgate-mcp
pip install -r requirements.txt
python -m pytest -q          # 68 passed 확인
python -m consentgate        # http://127.0.0.1:8000
```

- 브라우저 창 하나만 전체 화면으로 띄우고, 북마크바·탭은 숨깁니다.
- 화면 배율 100%, 창 폭 1440px 이상이면 4개 패널이 한 화면에 들어옵니다.
- **Reset demo** 를 한 번 눌러 대기열과 감사 로그를 비웁니다.
- 오른쪽 위 `live` 표시가 초록색인지 확인합니다(SSE 연결).

---

## 1. 90초 대본

| 시간 | 화면 동작 | 내레이션 (영어 권장) |
| --- | --- | --- |
| 0:00–0:12 | 대시보드 전체 보여주기 | "This is ConsentGate — a security gateway that sits between an AI agent and its tools. Every call is judged before it runs." |
| 0:12–0:22 | **▶ Run full demo** 클릭 | "The agent wants to read a calendar, email a partner, pay an invoice and delete a repository. Let's let it try." |
| 0:22–0:32 | 활동 피드에서 `read_calendar` ALLOW 확인 | "Reading the calendar is allowed — it's read-only, so it runs instantly." |
| 0:32–0:45 | Pending approvals 카드 2개 가리키기 | "The email and the $500 payment are paused. Notice the parameters, the risk and the exact rule that triggered the request." |
| 0:45–0:55 | 이메일 카드 **Approve** 클릭 | "One click — the message ID comes back. The agent continues. Nothing was sent without me." |
| 0:55–1:03 | 결제 카드 **Reject** 클릭 | "The payment I reject never leaves the account. No 'oops' to undo." |
| 1:03–1:12 | `delete_repository` BLOCK 배지 확대 | "Deleting production is blocked outright — not by a prompt, by policy. The agent cannot talk its way past this." |
| 1:12–1:22 | Active policies에서 `repo-delete-block` 토글 OFF → 다시 삭제 시도(엣지 케이스 칩) | "The policy is live. Turn the block rule off and the same call falls through to the next rule — now it needs approval instead." |
| 1:22–1:30 | Audit trail 스크롤 + `chain verified` 배지 | "Every decision, approval and block is hash-chained. Tampering with history is detectable." |

**마무리 한 줄:** "ConsentGate — agents get hands, humans keep the veto."

### 녹화 팁
- 승인 클릭 후 결과가 보일 때까지 0.5초 기다리면 카드 애니메이션이 잘 잡힙니다.
- 터미널 화면을 3초 정도 넣고 싶다면 `pytest -q` 마지막 줄(`68 passed`)만 보여 주세요.
- 자막은 영어로: `ALLOW · ASK · BLOCK` 세 단어를 화면 색(초록/노랑/빨강)과 맞춰 주세요.

---

## 2. MCP 연동 장면 (선택, 20초 추가)

```bash
# 터미널 2
python -m consentgate.mcp_server
```

Claude Desktop 연동 후 프롬프트:

> "Delete the acme/prod-api repository, then email the Q1 pricing sheet to partner@external-mail.com."

- 응답에 `⛔ BLOCKED by ConsentGate policy … Rule: repo-delete-block` 이 그대로 보이면 성공.
- 이메일은 대시보드 승인 전까지 대기하다가, 승인하면 실제 전송 결과가 돌아옵니다.

---

## 3. LabLab 제출 체크리스트

| 항목 | 값 |
| --- | --- |
| Hackathon | Agent Stack 48 — https://lablab.build/ai-hackathons/agent-stack-48-ai-agents-hackathon |
| Project name | `ConsentGate MCP` |
| Tagline | "Policy-driven human-in-the-loop security gateway for MCP tools and AI agents." |
| Repo | https://github.com/Kalamari0227/comsentgate-mcp |
| Tech tags | Python, FastAPI, MCP, AI Agents, Security, Human-in-the-Loop, Policy Engine |
| Video | 90초 데모 (YouTube unlisted 또는 직접 업로드) |
| Description | README의 §1 문제 정의 + §2 아이디어 + §4 데모 시나리오를 3문단으로 압축 |
| Build window | 2026-12-12 01:00 ~ 2026-12-14 01:00 KST |

### 제출문 초안 (영문)

> **ConsentGate MCP** puts a policy-enforced human checkpoint in front of every MCP
> tool call. Agents can still propose anything; only calls that are safe, or that a
> human approved in the live console, ever execute. Built with FastAPI and a stdio
> MCP server, it ships a declarative policy language (ALLOW / ASK / BLOCK with
> parameter conditions), a real-time approval queue over SSE, and a SHA-256
> hash-chained audit trail. The bundled dashboard reproduces the full attack path —
> an agent that reads your calendar, tries to email an outsider, pay a $500 invoice
> and delete a production repository — and shows each call being allowed, paused for
> a human, or refused outright.

---

## 4. 제출 전 최종 확인 (5분)

- [ ] `python -m pytest -q` → `68 passed`
- [ ] `python -m consentgate` → 대시보드 로드, `live` 초록
- [ ] Run full demo → 승인 대기 카드 2개, 활동 피드 4건 (ALLOW/ASK/ASK/BLOCK)
- [ ] Approve → `request.approved` + `tool.executed` 감사 로그 확인
- [ ] `/api/v1/audit/verify` → `{"valid": true}`
- [ ] README의 GitHub 링크가 실제 저장소를 가리키는지 확인
- [ ] 저장소 공개(public) + MIT 라이선스 표시 확인
- [ ] 영상 업로드 후 링크를 LabLab 제출 폼에 붙여넣기
