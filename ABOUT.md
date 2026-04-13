# About This Project

A plain-English explanation of what this codebase is, the problem it solves,
who would use it, and how they would integrate with it.

For architecture, endpoints, and run instructions see [README.md](README.md).

---

## The problem

Lenders — banks, fintech lending apps, microfinance companies, credit-card
issuers, BNPL (Buy Now Pay Later) platforms — have a universal headache:
**borrowers who miss payments.**

Traditionally, recovering those payments looks like this:

1. A **call center** of human agents cold-calls delinquent borrowers.
2. Each agent manually asks why the borrower can't pay, negotiates a
   repayment plan, and records the outcome in a CRM.
3. The whole thing is **expensive, slow, inconsistent, and frequently
   aggressive** — which damages the lender's brand and, in many
   jurisdictions, creates regulatory risk.

You can't realistically scale humans to handle tens of thousands of
delinquent accounts with care. And you can't just hand an off-the-shelf
LLM a phone line, because:

- It will wander off-script.
- It can't be audited.
- It might make up a repayment plan the lender can't honour.
- It has no memory of the borrower's loan, income, or prior conversation.
- Regulators require structured, logged, compliant interactions — not free
  chat.

This project is the backend for a system that **automates that collection
conversation properly** — with an LLM where an LLM helps, and strict
business logic everywhere else.

---

## What this project is

It's the **backend brain for an automated loan-collection agent**. A
lender's system plugs into it. The agent:

- Opens a conversation with a delinquent borrower.
- Asks, empathetically, why they can't pay.
- Extracts structured facts from their free-text answers (reason, income).
- Proposes a repayment plan matched to the borrower's real ability to pay.
- Negotiates if they push back.
- Escalates to a human when the conversation warrants it.
- Logs every message, state, entity, and plan for audit and analytics.
- Scores its own performance so managers can improve it.

It is deliberately **not a chatbot**. It's a chatbot *wrapped in a
structured business workflow*. The LLM is one component inside a larger
system — not the system.

### What's "AI" about it vs. what's just software

Of the ~15 things the system does, only ~3 actually need an LLM:

**Needs AI:**

- Natural-language reply generation that sounds human and empathetic.
- Entity extraction from creative phrasing ("I bring home twenty grand").
- Free-text evaluation of conversations for quality assurance.

**Does NOT need AI:**

- The state machine (reason → income → plan → resolved).
- Plan tier selection (rules: income vs. outstanding).
- Persistence, authentication, rate limiting.
- Escalation on trigger words.
- Plan lifecycle (propose → accept / reject / counter).

The architecture **separates** these deliberately. You can swap the LLM —
Claude, GPT, a local model, or the bundled heuristic fallback — and the
business logic is untouched. That separation is the whole point.

### Architecture at a glance

```
[Client / Channel]
       │
       ▼
[Node.js API Layer]     ← control plane: auth, DB, state machine,
       │                  orchestration, rate limiting
       ▼
[Python FastAPI]        ← AI brain: stateless, swappable, fails safe
       │
       ▼
[LLM provider]          ← OpenAI / Anthropic / heuristic fallback
```

- **Node owns state.** The AI *suggests* the next conversation state; Node
  validates it against the state machine. An LLM hallucination can never
  break the workflow.
- **Python is stateless.** No database. History is passed in on every
  request. This makes horizontal scaling and model swaps trivial.
- **Heuristic fallback.** With no API key set, the Python service runs a
  deterministic rule-based brain. The full system works offline for
  development, testing, and demos.

---

## Who can use it

Anyone whose business involves recurring payments that sometimes go bad.
Concrete examples:

### Digital lending apps

A user takes a ₹50,000 personal loan, misses the EMI for two months. The
agent reaches out, learns they lost their job and now earn ₹15,000/month,
offers a 6-month installment plan. The borrower accepts. The plan feeds
into the loan servicing system, the EMI schedule is rewritten, no human
agent ever touched it.

### Credit card collections

A cardholder is 90 days past due on $3,200. The agent probes the reason
(medical emergency), collects income ($4,000/mo), proposes a partial
payment of $1,200 now with the balance negotiable. If the cardholder
counters, the conversation transitions to NEGOTIATING and a human
reviews before accepting.

### Buy Now Pay Later (BNPL)

A young customer defaults on a $500 purchase. The agent detects aggressive
language and escalates immediately — it recognises its limits rather than
escalating a human interaction further.

### Microfinance and rural lending

High-volume, low-value loans where human agents are economically
impossible. The agent can handle thousands of simultaneous conversations
in local languages (given an LLM that supports them).

### Other verticals (same architecture)

The *shape* of this system — stateful workflow + LLM inside strict
guardrails — applies beyond collections. Swap the state machine, prompts,
and business rules and you get:

- Insurance claims intake
- Healthcare appointment scheduling
- Customer support escalation
- Onboarding flows for regulated products
- Utility disconnection prevention

These are all examples of what the industry calls **vertical AI agents**:
an LLM constrained by business rules to do one specific high-stakes job
well.

---

## How they use it

### The key mental model: you built the engine, not the car

The backend does not know about WhatsApp, SMS, email, or web chat. It
exposes an HTTP API. The messaging channel is a separate concern that
sits in front of it.

```
┌─────────────────────────────────┐
│ Borrower on their phone         │
│ (WhatsApp / SMS / app / web)    │
└────────────┬────────────────────┘
             │
             ▼
┌─────────────────────────────────┐
│ Messaging channel               │
│ (Meta WhatsApp API, Twilio SMS, │
│  custom web widget, IVR, ...)   │
└────────────┬────────────────────┘
             │
             ▼
┌─────────────────────────────────┐
│ Adapter (thin, channel-specific)│
│ - maps phone/user id            │
│ - translates payloads           │
└────────────┬────────────────────┘
             │
             │ POST /api/conversations/:id/message
             ▼
┌─────────────────────────────────┐
│ THIS backend                    │
│   Node (3000) ↔ Python (8000)   │
│   Postgres + Redis              │
└────────────┬────────────────────┘
             │
             │ returns reply + state
             ▼
       (back up the chain → borrower sees the message)
```

**One brain, many mouths.** Add a channel by writing a small adapter; the
core stays unchanged.

### The two integration patterns

#### Pattern A: Lender owns the channel (lightweight integration)

The lender already has WhatsApp/SMS set up. They use this backend as a
**reasoning service** — the same way they might call Stripe for payments.

```
Borrower's phone
      │
      ▼
Lender's WhatsApp integration
      │
      ▼
Lender's backend ─── POST /api/conversations/:id/message ──▶ THIS backend
                ◀───────────── reply + state ──────────────
      │
      ▼
Sends reply back over WhatsApp
```

The lender keeps owning the customer and the phone numbers. This backend
is a black-box reasoning layer they call into.

#### Pattern B: Turn-key collections product

This backend is paired with a messaging adapter (WhatsApp/SMS integration
on top) and the lender just feeds it borrower data. That is what companies
like **Credgenics, TrueAccord, Spinwheel, Skit.ai** sell.

### Triggering conversations

Messages can start in two ways:

- **Inbound:** borrower messages first. The adapter forwards it to
  `/api/conversations/:id/message`. Current backend handles this.
- **Outbound:** a scheduler scans overdue loans, sends the opening message
  through the channel, and from that point on it's a two-way conversation
  flowing through this API. The scheduler is a small service *above* the
  API (cron or a queue-worker, ~50 lines); it is not part of the core
  system.

### What a lender signing up with this would actually do

1. **Get API credentials** (JWT or service keys).
2. **Feed borrower/loan context** via `POST /api/loans` so the plan
   generator has real data to reason about.
3. **Wire up a webhook** on their messaging platform that forwards
   incoming messages to `POST /api/conversations/:id/message`.
4. **Send replies** from this backend's response back out over their
   channel.
5. **Read outcomes** via `GET /api/conversations/:id` and
   `/api/conversations/:id/plans`, and update their loan servicing system
   when plans are ACCEPTED (e.g., rewrite the EMI schedule).

A week of integration work on their side in exchange for an entire
automated collections agent.

### The Stripe analogy

Stripe doesn't sell things. It doesn't own customers. It's a backend
service that *other* companies' backends call when they need payments
processed.

```
Customer → Shopify store → Shopify backend → Stripe API → bank
                                          ← receipt ←
```

This service follows the same pattern for collections conversations:

```
Borrower → lender's channel → lender's backend → THIS API → reply
                                               ← reply ←
```

- Stripe does not ring customers' doorbells. It processes charges when
  asked.
- This service does not text borrowers. It generates structured, compliant
  replies and state transitions when asked.

The lender is the customer of this service. The borrower is the customer
of the lender. This service never talks to the borrower directly — it
talks to the system that talks to the borrower.

---

## Why the design choices matter

| Choice | Why it matters |
| --- | --- |
| Node enforces the state machine, not the LLM | An LLM hallucination can't corrupt the workflow. Transitions are validated on every turn. |
| Python is stateless | Scales horizontally. Model swaps are a config change. No session-affinity headaches. |
| Heuristic fallback lives alongside the LLM | System works with no API key. Runs offline. Easy dev, cheap tests, safe production fallback. |
| Persistence lives only in Node | Single source of truth. Compliance auditors look at one database. |
| Channel-agnostic HTTP interface | Same agent reachable from WhatsApp, SMS, web, mobile, IVR, email. Adapters are small. |
| Plan lifecycle is server-side | Accept / reject / counter are backend operations, not LLM opinions. Real financial decisions get real workflow treatment. |
| Rate limiting per conversation | Prevents the agent from harassing users. Compliance-grade. |

---

## In one sentence

This project is **infrastructure that other financial products pay to
use** — the reasoning layer that turns their borrower-facing messaging
channel into a scalable, compliant, audited, automated collections agent.
