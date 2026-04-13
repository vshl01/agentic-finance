# AI Financial Assistant Backend

Production-grade, distributed AI agent system that simulates multi-turn loan
repayment conversations. A Node.js control plane orchestrates a stateless
Python AI brain (with optional LLM); the state machine, persistence, auth,
and rate limiting all live in Node.

> For the product vision — *what problem this solves, who uses it, and how
> they integrate* — see [ABOUT.md](ABOUT.md).

---

## Table of Contents

- [Architecture](#architecture)
- [Folder structure](#folder-structure)
- [Request flow — how Node talks to the AI brain](#request-flow--how-node-talks-to-the-ai-brain)
- [State machine](#state-machine)
- [Quickstart](#quickstart)
- [Environment variables](#environment-variables)
- [API reference — Node API (port 3000)](#api-reference--node-api-port-3000)
- [API reference — AI service (port 8000)](#api-reference--ai-service-port-8000)
- [Full curl walkthrough](#full-curl-walkthrough)
- [Testing](#testing)
- [Runtime requirements](#runtime-requirements)

---

## Architecture

```
[Client / Channel]
       │
       ▼
┌──────────────────────────────┐
│ Node.js API (port 3000)      │    control plane
│  • Auth (JWT + bcrypt)       │
│  • Prisma → Postgres         │
│  • State machine enforcement │
│  • Rate limiting (Redis)     │
│  • Orchestration             │
└────────────┬─────────────────┘
             │  HTTP + JSON (undici)
             ▼
┌──────────────────────────────┐
│ Python FastAPI (port 8000)   │    stateless AI brain
│  • /ai/respond               │
│  • /ai/plan                  │
│  • /ai/evaluate              │
│     ↓ provider abstraction   │
│  OpenAI | Anthropic | Heuristic
└──────────────────────────────┘
```

| Service   | Path          | Port | Role                                            |
| --------- | ------------- | ---- | ----------------------------------------------- |
| Node API  | `node-api/`   | 3000 | Auth, DB, state machine, orchestration          |
| Python AI | `ai-service/` | 8000 | Reasoning, intent/entity extraction, evaluation |
| Postgres  | —             | 5432 | Persistence                                     |
| Redis     | —             | 6379 | Rate limiting                                   |

---

## Folder structure

```
AI/
├── ABOUT.md                       # Product vision: problem, users, integration
├── README.md                      # This file
├── docker-compose.yml             # Runs all 4 services
│
├── node-api/                      # ─── Control plane ─────────────────────
│   ├── Dockerfile                 # Multi-stage build (builder + runtime)
│   ├── package.json               # Express, Prisma, ioredis, JWT, Zod...
│   ├── tsconfig.json
│   ├── vitest.config.ts
│   ├── .env.example               # DATABASE_URL, JWT_SECRET, AI_SERVICE_URL...
│   │
│   ├── prisma/
│   │   └── schema.prisma          # Models: User, Loan, Conversation, Message, Plan
│   │
│   └── src/
│       ├── server.ts              # Entrypoint: loads env, starts HTTP listener
│       ├── app.ts                 # Express app: middleware + routes wiring
│       │
│       ├── config/
│       │   └── env.ts             # Zod-validated env loader (fail fast on bad config)
│       │
│       ├── lib/
│       │   ├── prisma.ts          # Singleton PrismaClient
│       │   ├── redis.ts           # Singleton ioredis client
│       │   ├── logger.ts          # pino logger
│       │   └── errors.ts          # HttpError + factory helpers (BadRequest, NotFound...)
│       │
│       ├── domain/
│       │   ├── stateMachine.ts    # ★ Canonical state transitions — THE guardrail
│       │   └── stateMachine.test.ts
│       │
│       ├── middleware/
│       │   ├── auth.ts            # requireAuth (JWT verification)
│       │   ├── errorHandler.ts    # Central error → JSON mapper (ZodError, HttpError, ...)
│       │   └── rateLimit.ts       # Redis-backed 20/hour/conversation limiter
│       │
│       ├── services/
│       │   └── aiClient.ts        # ★ HTTP client that calls the Python AI service
│       │
│       └── routes/
│           ├── auth.ts            # /api/auth/register, /api/auth/login
│           ├── loans.ts           # /api/loans
│           ├── conversations.ts   # ★ Orchestration: message → AI → state → persist
│           └── plans.ts           # /api/plans/:id/action
│
└── ai-service/                    # ─── AI brain ──────────────────────────
    ├── Dockerfile
    ├── requirements.txt           # fastapi, pydantic, openai, anthropic, httpx...
    ├── pytest.ini
    ├── conftest.py                # Forces LLM_PROVIDER=heuristic in tests
    ├── .env.example               # LLM_PROVIDER, OPENAI_API_KEY, ANTHROPIC_API_KEY
    │
    ├── main.py                    # FastAPI app: 3 endpoints mapping to llm.*
    │
    ├── app/
    │   ├── config.py              # pydantic-settings; auto-falls-back to heuristic
    │   ├── schemas.py             # Pydantic I/O models (strict JSON contracts)
    │   ├── prompts.py             # System prompts for respond / plan / evaluate
    │   ├── heuristic.py           # ★ Regex + rules brain (no network, always works)
    │   └── llm.py                 # ★ Provider adapter (OpenAI/Anthropic) with fallback
    │
    └── tests/
        ├── test_heuristic.py      # Unit tests for extractors and rules
        └── test_api.py            # FastAPI TestClient E2E (heuristic mode)
```

The ★ files are the ones worth reading first — they carry the system's core
logic.

---

## Request flow — how Node talks to the AI brain

The integration is a plain **HTTP call over the docker network**. No shared
memory, no RPC framework. Node treats the Python service like any other
microservice.

### End-to-end trace: `POST /api/conversations/:id/message`

```
┌─────────────────────────────────────────────────────────────────────┐
│ 1. Client                                                           │
│    POST /api/conversations/abc/message                              │
│    { "message": "I lost my job" }                                   │
└───────────────────┬─────────────────────────────────────────────────┘
                    ▼
┌─────────────────────────────────────────────────────────────────────┐
│ 2. Node API                                                         │
│                                                                     │
│  a. requireAuth middleware       → verifies JWT                     │
│  b. conversationMessageLimiter   → Redis INCR; reject if > 20/hour  │
│  c. Load & authorize conversation                                   │
│     loadOwnedConversation()      → SELECT + check user ownership    │
│  d. Reject if state is terminal (RESOLVED / ESCALATED)              │
│  e. Persist user message → INSERT INTO Message                      │
│  f. Rehydrate history → SELECT * FROM Message ORDER BY createdAt    │
│                                                                     │
│  g. Call AI service  ────────────────────────┐                      │
│     undici.request(                          │                      │
│       "http://ai-service:8000/ai/respond",   │                      │
│       {                                      │                      │
│         conversationId, history,             │                      │
│         currentState: "COLLECTING_REASON",   │                      │
│         knownEntities: {}                    │                      │
│       }                                      │                      │
│     )                                        │                      │
└──────────────────────────────────────────────┼──────────────────────┘
                                               ▼
┌──────────────────────────────────────────────────────────────────────┐
│ 3. Python AI service                                                 │
│                                                                      │
│  a. Pydantic validates request body                                  │
│  b. Always run heuristic brain first  → safety net                   │
│     - regex extracts reason → "JOB_LOSS"                             │
│     - rule picks nextState → "COLLECTING_INCOME"                     │
│     - canned empathetic reply                                        │
│  c. If LLM_PROVIDER != "heuristic" AND key is set:                   │
│     - call OpenAI / Anthropic with SYSTEM_PROMPT                     │
│     - parse JSON response                                            │
│     - MERGE: LLM reply/state wins, heuristic entities win            │
│  d. Return JSON: { reply, nextState, entities, confidence }          │
└──────────────────────────────────────────────┬───────────────────────┘
                                               │
┌──────────────────────────────────────────────┼──────────────────────┐
│ 4. Node API (continued)                      │                      │
│                                              ▼                      │
│  h. Enforce state machine                                           │
│     resolveNextState("COLLECTING_REASON", ai.nextState)             │
│       → legal transition? apply; illegal? keep current state        │
│  i. Merge entities with what we already knew                        │
│  j. Transaction:                                                    │
│     INSERT INTO Message (role="assistant", content=ai.reply)        │
│     UPDATE Conversation SET state=..., entities=...                 │
│  k. Respond to client                                               │
└───────────────────┬─────────────────────────────────────────────────┘
                    ▼
┌─────────────────────────────────────────────────────────────────────┐
│ 5. Client receives                                                  │
│    {                                                                │
│      "reply": "Thank you for sharing that...",                      │
│      "state": "COLLECTING_INCOME",                                  │
│      "entities": { "reason": "JOB_LOSS" },                          │
│      "confidence": 0.85,                                            │
│      "suggestionOverridden": false                                  │
│    }                                                                │
└─────────────────────────────────────────────────────────────────────┘
```

### Key code pointers

| Responsibility            | File                                                                                |
| ------------------------- | ----------------------------------------------------------------------------------- |
| HTTP call to Python       | [node-api/src/services/aiClient.ts](node-api/src/services/aiClient.ts)              |
| Orchestration logic       | [node-api/src/routes/conversations.ts](node-api/src/routes/conversations.ts)        |
| State machine             | [node-api/src/domain/stateMachine.ts](node-api/src/domain/stateMachine.ts)          |
| Rate limit                | [node-api/src/middleware/rateLimit.ts](node-api/src/middleware/rateLimit.ts)        |
| AI entrypoint             | [ai-service/main.py](ai-service/main.py)                                            |
| Provider merge + fallback | [ai-service/app/llm.py](ai-service/app/llm.py)                                      |
| Heuristic brain           | [ai-service/app/heuristic.py](ai-service/app/heuristic.py)                          |

### Key design decisions

- **Node owns state.** The AI *suggests* `nextState`; Node validates against
  the state machine and keeps the current state if the suggestion is
  illegal. An LLM hallucination can never corrupt the workflow.
- **AI service is stateless.** No DB. History is passed in every request.
  Horizontal scale and model swaps are trivial.
- **Heuristic always runs.** Even when an LLM is configured, the heuristic
  computes entities. LLM replies/states win, heuristic entities win —
  regex is more reliable for pulling `income=20000` out of text.
- **Graceful degradation.** If the LLM times out or returns bad JSON, the
  heuristic answer ships. The endpoint never 500s because of the model.
- **Fail-fast config.** Zod on Node, pydantic-settings on Python — both
  reject boot with a missing/invalid env var.

---

## State machine

```
INIT ──▶ COLLECTING_REASON ──▶ COLLECTING_INCOME ──▶ OFFERING_PLAN
                                                          │
                                          ┌───────────────┴──────────────┐
                                          ▼                              ▼
                                    NEGOTIATING ◀──────────────▶    RESOLVED
                                          │
                                          ▼
                                      ESCALATED  (terminal)
```

From any non-terminal state, the agent can jump to `ESCALATED` (handled
explicitly by keyword triggers like "speak to a manager"). See the
canonical transition table in
[node-api/src/domain/stateMachine.ts](node-api/src/domain/stateMachine.ts).

---

## Quickstart

### Docker (recommended — one command)

```bash
docker compose up --build
```

This pulls/builds Postgres, Redis, the Node API, and the Python AI service.
First run takes 3–8 minutes; subsequent runs are seconds.

Verify both services:

```bash
curl http://localhost:3000/api/health
# → {"status":"ok"}

curl http://localhost:8000/health
# → {"status":"ok","provider":"heuristic"}
```

### Local (no Docker)

```bash
# 1. Start infra
docker compose up -d postgres redis

# 2. Node API
cd node-api
cp .env.example .env
npm install
npx prisma generate && npx prisma db push
npm run dev              # http://localhost:3000

# 3. Python AI service (new terminal)
cd ai-service
cp .env.example .env
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload --port 8000   # http://localhost:8000
```

---

## Environment variables

### Root `.env` (for docker compose; optional)

```bash
JWT_SECRET=change-me-to-something-long      # else defaults to dev value
LLM_PROVIDER=anthropic                      # or openai, or omit for heuristic
ANTHROPIC_API_KEY=sk-ant-...                # only if using anthropic
OPENAI_API_KEY=sk-...                       # only if using openai
```

### `node-api/.env` (for local dev)

```bash
DATABASE_URL=postgresql://finai:finai@localhost:5432/finai
JWT_SECRET=replace-me-with-a-long-random-string
AI_SERVICE_URL=http://localhost:8000
REDIS_URL=redis://localhost:6379
PORT=3000
RATE_LIMIT_MESSAGES_PER_HOUR=20
```

### `ai-service/.env` (for local dev)

```bash
LLM_PROVIDER=heuristic       # heuristic | openai | anthropic
OPENAI_API_KEY=
OPENAI_MODEL=gpt-4o-mini
ANTHROPIC_API_KEY=
ANTHROPIC_MODEL=claude-opus-4-6
```

If the provider is set but its key is missing, the service auto-falls-back
to `heuristic`. You can verify which provider is active by hitting
`GET /health` on the AI service.

---

## API reference — Node API (port 3000)

All request/response bodies are JSON. Errors follow the shape
`{ "error": "CODE", "message": "...", "details": ... }` with matching HTTP
status.

Auth column legend: **—** = no auth, **✓** = `Authorization: Bearer <JWT>`.

---

### `GET /api/health` — liveness

Returns `{"status": "ok"}`. No auth.

```bash
curl http://localhost:3000/api/health
```

```json
{ "status": "ok" }
```

---

### `POST /api/auth/register` — create a user and get a JWT (no auth)

Registers a new user and returns a ready-to-use token. Password is hashed
with bcrypt; token expires in 7 days.

**Request**

```json
{
  "email": "ada@example.com",
  "password": "password123",
  "name": "Ada"
}
```

**Curl**

```bash
curl -s -X POST localhost:3000/api/auth/register \
  -H 'content-type: application/json' \
  -d '{"email":"ada@example.com","password":"password123","name":"Ada"}'
```

**Response (`201`)**

```json
{
  "user": {
    "id": "6c3e...",
    "email": "ada@example.com",
    "name": "Ada",
    "createdAt": "2026-04-13T16:14:25.000Z"
  },
  "token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."
}
```

Errors: `409 CONFLICT` if email already registered; `400 VALIDATION_ERROR`
if password < 8 chars or email invalid.

---

### `POST /api/auth/login` — exchange credentials for a JWT (no auth)

**Request**

```json
{ "email": "ada@example.com", "password": "password123" }
```

**Curl**

```bash
curl -s -X POST localhost:3000/api/auth/login \
  -H 'content-type: application/json' \
  -d '{"email":"ada@example.com","password":"password123"}'
```

**Response (`200`)**

```json
{
  "user": { "id": "6c3e...", "email": "ada@example.com", "name": "Ada" },
  "token": "eyJhbGciOi..."
}
```

Errors: `401 UNAUTHORIZED` on bad credentials.

---

### `POST /api/loans` — create a loan for the current user (✓)

Loans are the "thing being collected on." A conversation is typically
attached to a loan so the plan generator knows the principal.

**Request**

```json
{
  "principal": 50000,
  "outstanding": 48000,
  "interestRate": 0.1,
  "dueDate": "2026-06-01"
}
```

Only `principal` is required. `outstanding` defaults to `principal`;
`interestRate` defaults to `0`; `dueDate` is optional.

**Curl**

```bash
curl -s -X POST localhost:3000/api/loans \
  -H "authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"principal":50000,"interestRate":0.1}'
```

**Response (`201`)**

```json
{
  "id": "a8f0...",
  "userId": "6c3e...",
  "principal": 50000,
  "outstanding": 50000,
  "interestRate": 0.1,
  "dueDate": null,
  "status": "ACTIVE",
  "createdAt": "2026-04-13T16:14:25.000Z"
}
```

---

### `GET /api/loans` — list current user's loans (✓)

```bash
curl -s localhost:3000/api/loans -H "authorization: Bearer $TOKEN"
```

```json
{ "loans": [ { "id": "a8f0...", "principal": 50000, ... } ] }
```

---

### `POST /api/conversations` — start a new conversation (✓)

Optionally attach to a loan. State starts at `INIT`.

**Request**

```json
{ "loanId": "a8f0-..." }
```

**Curl**

```bash
curl -s -X POST localhost:3000/api/conversations \
  -H "authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d "{\"loanId\":\"$LOAN\"}"
```

**Response (`201`)**

```json
{
  "id": "577df518-...",
  "userId": "6c3e...",
  "loanId": "a8f0...",
  "state": "INIT",
  "entities": {},
  "createdAt": "2026-04-13T16:20:10.000Z",
  "updatedAt": "2026-04-13T16:20:10.000Z"
}
```

---

### `GET /api/conversations` — list user's conversations (✓)

```bash
curl -s localhost:3000/api/conversations -H "authorization: Bearer $TOKEN"
```

---

### `GET /api/conversations/:id` — conversation detail + messages (✓)

Returns the conversation plus all messages in order and the attached loan.

```bash
curl -s "localhost:3000/api/conversations/$CONV" -H "authorization: Bearer $TOKEN"
```

```json
{
  "id": "577df518-...",
  "state": "COLLECTING_INCOME",
  "entities": { "reason": "JOB_LOSS" },
  "messages": [
    { "id": "...", "role": "user", "content": "hi", "stateAtMessage": "INIT", ... },
    { "id": "...", "role": "assistant", "content": "Hi, I'm reaching out...", ... }
  ],
  "loan": { "id": "a8f0...", "principal": 50000, ... }
}
```

---

### `POST /api/conversations/:id/message` — the core endpoint (✓)

**This is the orchestration hot path.** It:

1. Persists the user message.
2. Rehydrates the full history.
3. Calls `POST http://ai-service:8000/ai/respond`.
4. Enforces the state machine on the AI's suggested next state.
5. Atomically persists the assistant reply and new state.
6. Returns everything.

Rate-limited to **20 messages / hour / conversation** (headers
`X-RateLimit-Limit`, `X-RateLimit-Remaining` are set).

**Request**

```json
{ "message": "I lost my job last month" }
```

**Curl**

```bash
curl -s -X POST "localhost:3000/api/conversations/$CONV/message" \
  -H "authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"message":"I lost my job last month"}'
```

**Response (`200`)**

```json
{
  "reply": "Thank you for sharing that — I know this isn't easy. To find a plan that works, could you tell me your current monthly income, even an approximate figure?",
  "state": "COLLECTING_INCOME",
  "entities": { "reason": "JOB_LOSS" },
  "confidence": 0.85,
  "suggestionOverridden": false
}
```

`suggestionOverridden: true` means the AI proposed an illegal state
transition and Node kept the conversation in the current state. Look for
this in logs — it's a smell that the prompt or state machine is drifting.

Errors:
- `400 BAD_REQUEST` — conversation is `RESOLVED` / `ESCALATED` (closed).
- `429 RATE_LIMITED` — more than 20 messages in the last hour.

---

### `POST /api/conversations/:id/plans` — AI-generate a repayment plan (✓)

Calls `POST /ai/plan` with the conversation's current entities + loan
details, stores the result as a `Plan` with status `PROPOSED`.

**Curl**

```bash
curl -s -X POST "localhost:3000/api/conversations/$CONV/plans" \
  -H "authorization: Bearer $TOKEN"
```

**Response (`201`)**

```json
{
  "id": "f57728d4-...",
  "conversationId": "577df518-...",
  "type": "DEFERRED",
  "amount": 0,
  "dueDate": "2026-06-27T00:00:00.000Z",
  "installments": null,
  "status": "PROPOSED",
  "meta": { "rationale": "Hardship detected — offering a 75-day deferral." },
  "createdAt": "2026-04-13T16:23:34.860Z",
  "updatedAt": "2026-04-13T16:23:34.860Z"
}
```

Plan type logic (heuristic):

| Condition                                      | Plan type     |
| ---------------------------------------------- | ------------- |
| Reason is hardship AND income low/unknown      | `DEFERRED`    |
| Income ≥ outstanding                           | `FULL`        |
| Income ≥ 30% of outstanding                    | `PARTIAL`     |
| Otherwise                                      | `INSTALLMENT` |

---

### `GET /api/conversations/:id/plans` — list plans for a conversation (✓)

```bash
curl -s "localhost:3000/api/conversations/$CONV/plans" \
  -H "authorization: Bearer $TOKEN"
```

```json
{ "plans": [ { "id": "f57728d4-...", "type": "DEFERRED", "status": "PROPOSED", ... } ] }
```

---

### `POST /api/plans/:id/action` — accept / reject / counter a plan (✓)

Drives the plan lifecycle and nudges the conversation state accordingly.

| Action   | Plan status → | Conversation state → |
| -------- | ------------- | -------------------- |
| `accept` | `ACCEPTED`    | `RESOLVED`           |
| `reject` | `REJECTED`    | `NEGOTIATING`        |
| `counter` | `COUNTERED`  | `NEGOTIATING`        |

**Request**

```json
{ "action": "accept" }
```

```json
{ "action": "counter", "counterAmount": 2500, "counterDueDate": "2026-05-15" }
```

**Curl**

```bash
curl -s -X POST "localhost:3000/api/plans/$PLAN_ID/action" \
  -H "authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"action":"accept"}'
```

**Response (`200`)**

```json
{
  "id": "f57728d4-...",
  "status": "ACCEPTED",
  "amount": 0,
  "dueDate": "2026-06-27T00:00:00.000Z",
  "updatedAt": "2026-04-13T16:30:00.000Z"
}
```

Errors: `400 BAD_REQUEST` if plan status is already terminal (accepted /
rejected / cancelled); `403 FORBIDDEN` if plan belongs to another user.

---

### `GET /api/conversations/:id/insights` — AI evaluation (✓)

Calls `POST /ai/evaluate`, returning a structured score + feedback on the
conversation. Used for QA / agent-performance dashboards.

**Curl**

```bash
curl -s "localhost:3000/api/conversations/$CONV/insights" \
  -H "authorization: Bearer $TOKEN"
```

**Response (`200`)**

```json
{
  "conversationId": "577df518-...",
  "state": "RESOLVED",
  "messageCount": 6,
  "score": 0.85,
  "feedback": "Strong conversation — followed the collection arc well.",
  "strengths": [
    "Probed the reason for non-payment.",
    "Collected income information.",
    "Proposed a repayment plan.",
    "Reached a resolution."
  ],
  "gaps": []
}
```

---

## API reference — AI service (port 8000)

The AI service is **not exposed publicly** in production — only Node calls
it. Documented here for completeness and for debugging. All three
endpoints are stateless; they do not read or write a database.

---

### `GET /health` — liveness + active provider

```bash
curl http://localhost:8000/health
```

```json
{ "status": "ok", "provider": "heuristic" }
```

`provider` is one of `heuristic`, `openai`, `anthropic`.

---

### `POST /ai/respond` — generate a reply + suggested state

Called by Node on every user message.

**Request**

```json
{
  "conversationId": "577df518-...",
  "history": [
    { "role": "user", "message": "hi" },
    { "role": "assistant", "message": "Hi, I'm reaching out..." },
    { "role": "user", "message": "I lost my job last month" }
  ],
  "currentState": "COLLECTING_REASON",
  "knownEntities": {}
}
```

**Curl**

```bash
curl -s -X POST localhost:8000/ai/respond \
  -H 'content-type: application/json' \
  -d '{
        "conversationId":"x",
        "history":[{"role":"user","message":"I lost my job"}],
        "currentState":"COLLECTING_REASON",
        "knownEntities":{}
      }'
```

**Response (`200`)**

```json
{
  "reply": "Thank you for sharing that — I know this isn't easy...",
  "nextState": "COLLECTING_INCOME",
  "entities": { "reason": "JOB_LOSS" },
  "confidence": 0.85
}
```

`nextState` is **advisory only**; Node validates it against the state
machine before persisting.

---

### `POST /ai/plan` — generate a repayment plan

Called by Node when a plan is requested.

**Request**

```json
{
  "conversationState": "OFFERING_PLAN",
  "userProfile": {
    "income": 20000,
    "loanAmount": 50000,
    "outstanding": 50000,
    "reason": "JOB_LOSS"
  },
  "history": []
}
```

**Curl**

```bash
curl -s -X POST localhost:8000/ai/plan \
  -H 'content-type: application/json' \
  -d '{
        "conversationState":"OFFERING_PLAN",
        "userProfile":{"income":20000,"outstanding":50000,"reason":"JOB_LOSS"}
      }'
```

**Response (`200`)**

```json
{
  "type": "DEFERRED",
  "amount": 0,
  "dueDate": "2026-06-27",
  "installments": null,
  "rationale": "Hardship detected — offering a 75-day deferral."
}
```

---

### `POST /ai/evaluate` — score a conversation

Called by Node for the insights endpoint.

**Request**

```json
{
  "conversation": [
    { "role": "assistant", "message": "Could you tell me the reason?" },
    { "role": "user", "message": "lost my job" },
    { "role": "assistant", "message": "What's your current income?" },
    { "role": "user", "message": "20k" },
    { "role": "assistant", "message": "Let me propose a plan..." },
    { "role": "user", "message": "accept" }
  ],
  "finalState": "RESOLVED",
  "expectedOutcome": "plan_created"
}
```

**Response (`200`)**

```json
{
  "score": 1.0,
  "feedback": "Strong conversation — followed the collection arc well.",
  "strengths": [
    "Probed the reason for non-payment.",
    "Collected income information.",
    "Proposed a repayment plan.",
    "Reached a resolution."
  ],
  "gaps": []
}
```

---

## Full curl walkthrough

Paste this whole block into a shell where Node + AI service are running.
It registers a user, creates a loan, walks a complete conversation from
`INIT` to `RESOLVED`, and prints the evaluation score.

```bash
# 1. Register + get a token
TOKEN=$(curl -s -X POST localhost:3000/api/auth/register \
  -H 'content-type: application/json' \
  -d '{"email":"test@example.com","password":"password123","name":"Test"}' \
  | python3 -c "import sys,json;print(json.load(sys.stdin)['token'])")

# 2. Create a loan
LOAN=$(curl -s -X POST localhost:3000/api/loans \
  -H "authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"principal":50000,"interestRate":0.1}' \
  | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")

# 3. Start a conversation
CONV=$(curl -s -X POST localhost:3000/api/conversations \
  -H "authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d "{\"loanId\":\"$LOAN\"}" \
  | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")

# 4. Drive the conversation through INIT → COLLECTING_REASON → COLLECTING_INCOME → OFFERING_PLAN
curl -s -X POST "localhost:3000/api/conversations/$CONV/message" \
  -H "authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"message":"hi"}'
echo

curl -s -X POST "localhost:3000/api/conversations/$CONV/message" \
  -H "authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"message":"I lost my job last month"}'
echo

curl -s -X POST "localhost:3000/api/conversations/$CONV/message" \
  -H "authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"message":"I make about 20k per month"}'
echo

# 5. Ask for a plan
PLAN=$(curl -s -X POST "localhost:3000/api/conversations/$CONV/plans" \
  -H "authorization: Bearer $TOKEN" \
  | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")

# 6. Accept the plan → conversation moves to RESOLVED
curl -s -X POST "localhost:3000/api/plans/$PLAN/action" \
  -H "authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"action":"accept"}'
echo

# 7. Get the evaluation score
curl -s "localhost:3000/api/conversations/$CONV/insights" \
  -H "authorization: Bearer $TOKEN"
echo

# 8. Dump the full conversation for inspection
curl -s "localhost:3000/api/conversations/$CONV" \
  -H "authorization: Bearer $TOKEN"
```

---

## Testing

```bash
cd node-api && npm test      # unit tests for the state machine (vitest)
cd ai-service && pytest      # heuristic brain + API surface (no network)
```

The AI service tests force `LLM_PROVIDER=heuristic` via `conftest.py`, so
they run offline and don't consume LLM tokens.

---

## Runtime requirements

- Node **20+**
- Python **3.10+** (uses PEP 604 unions and PEP 585 generics at runtime
  via Pydantic — 3.9 will fail at class-definition time)
- PostgreSQL **14+**
- Redis **7+**

Or just use Docker — the `docker-compose.yml` pins all versions.
