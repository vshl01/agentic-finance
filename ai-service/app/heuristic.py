"""Deterministic rule-based brain.

Used when no LLM API key is configured, and as a safety net / guardrail
layer on top of LLM output (entity extraction is especially well-suited
to rules).

This is intentionally simple and English-only. Good enough to drive the
state machine end-to-end in tests and local dev.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from .schemas import (
    ConversationState,
    EvaluateRequest,
    EvaluateResponse,
    HistoryItem,
    PlanRequest,
    PlanResponse,
    RespondRequest,
    RespondResponse,
)


# ---- entity extraction ---------------------------------------------------

REASON_KEYWORDS: dict[str, tuple[str, ...]] = {
    "JOB_LOSS": ("lost my job", "laid off", "unemployed", "fired", "no job"),
    "MEDICAL": ("hospital", "medical", "surgery", "illness", "sick", "accident"),
    "FAMILY_EMERGENCY": ("family emergency", "funeral", "death in"),
    "REDUCED_INCOME": ("pay cut", "reduced hours", "less income", "business is slow"),
    "OTHER_DEBT": ("other debt", "too many loans", "other emi"),
}


def extract_reason(text: str) -> str | None:
    lower = text.lower()
    for code, keywords in REASON_KEYWORDS.items():
        if any(k in lower for k in keywords):
            return code
    return None


_INCOME_RE = re.compile(
    r"(?:rs\.?|inr|\$|usd|₹)?\s*"
    r"(\d{1,3}(?:[,\s]\d{3})+|\d{1,7})\s*"
    r"(k|thousand|lakh|lac|lakhs|lacs)?"
    r"(?:\s*(?:per|a|/)\s*(?:month|mo|m))?",
    re.IGNORECASE,
)


def extract_income(text: str) -> float | None:
    """Best-effort numeric income pull. Returns a monthly figure or None.

    We iterate matches and return the first one that passes sanity bounds,
    so sentences like "I'm 30 and earn 50k" don't latch onto the age.
    """
    for match in _INCOME_RE.finditer(text):
        raw, unit = match.group(1), (match.group(2) or "").lower()
        raw = raw.replace(",", "").replace(" ", "")
        try:
            value = float(raw)
        except ValueError:
            continue
        if unit in ("k", "thousand"):
            value *= 1_000
        elif unit in ("lakh", "lac", "lakhs", "lacs"):
            value *= 100_000
        if 1_000 <= value <= 10_000_000:
            return value
    return None


ESCALATE_TRIGGERS = (
    "talk to a human",
    "speak to a manager",
    "speak to your manager",
    "supervisor",
    "sue you",
    "lawyer",
    "attorney",
    "harass",
    "harassment",
)


def wants_escalation(text: str) -> bool:
    lower = text.lower()
    return any(t in lower for t in ESCALATE_TRIGGERS)


# ---- response generation -------------------------------------------------


def _last_user(history: list[HistoryItem]) -> str:
    for item in reversed(history):
        if item.role == "user":
            return item.message
    return ""


def respond(req: RespondRequest) -> RespondResponse:
    last = _last_user(req.history)
    entities: dict[str, Any] = {}

    if wants_escalation(last):
        return RespondResponse(
            reply=(
                "Understood — I'll connect you with a human agent right away. "
                "Please hold on."
            ),
            nextState="ESCALATED",
            entities={},
            confidence=0.95,
        )

    # Always try to pull entities from the latest user message.
    reason = extract_reason(last)
    income = extract_income(last)
    if reason:
        entities["reason"] = reason
    if income is not None:
        entities["income"] = income

    known_reason = req.knownEntities.get("reason") or reason
    known_income = req.knownEntities.get("income")
    if known_income is None:
        known_income = income

    state: ConversationState = req.currentState

    if state == "INIT":
        return RespondResponse(
            reply=(
                "Hi, I'm reaching out about your loan repayment. I understand "
                "life happens — could you tell me what's making repayment "
                "difficult right now?"
            ),
            nextState="COLLECTING_REASON",
            entities=entities,
            confidence=0.9,
        )

    if state == "COLLECTING_REASON":
        if known_reason:
            return RespondResponse(
                reply=(
                    "Thank you for sharing that — I know this isn't easy. "
                    "To find a plan that works, could you tell me your current "
                    "monthly income, even an approximate figure?"
                ),
                nextState="COLLECTING_INCOME",
                entities=entities,
                confidence=0.85,
            )
        return RespondResponse(
            reply=(
                "I hear you. Could you help me understand the main reason — is "
                "it a job loss, a medical situation, reduced income, or "
                "something else?"
            ),
            nextState="COLLECTING_REASON",
            entities=entities,
            confidence=0.6,
        )

    if state == "COLLECTING_INCOME":
        if known_income is not None:
            return RespondResponse(
                reply=(
                    "Got it, thank you. Based on what you've shared, I can put "
                    "together a repayment plan that should be manageable. "
                    "Would you like me to propose one now?"
                ),
                nextState="OFFERING_PLAN",
                entities=entities,
                confidence=0.8,
            )
        return RespondResponse(
            reply=(
                "No problem if it's approximate — could you give me a rough "
                "monthly income figure so I can tailor a plan?"
            ),
            nextState="COLLECTING_INCOME",
            entities=entities,
            confidence=0.55,
        )

    if state == "OFFERING_PLAN":
        lower = last.lower()
        if any(w in lower for w in ("yes", "sure", "ok", "okay", "please", "go ahead")):
            return RespondResponse(
                reply=(
                    "Great — I'll draft a plan and send it over for you to "
                    "review. You can accept, counter, or reject it."
                ),
                nextState="OFFERING_PLAN",
                entities=entities,
                confidence=0.7,
            )
        if any(w in lower for w in ("no", "can't", "cannot", "too much", "lower")):
            return RespondResponse(
                reply=(
                    "Understood — let's see if we can find middle ground. "
                    "What amount would feel manageable for you this month?"
                ),
                nextState="NEGOTIATING",
                entities=entities,
                confidence=0.7,
            )
        return RespondResponse(
            reply=(
                "Would you like me to propose a repayment plan based on what "
                "you've shared? I'll keep it realistic for your situation."
            ),
            nextState="OFFERING_PLAN",
            entities=entities,
            confidence=0.5,
        )

    if state == "NEGOTIATING":
        lower = last.lower()
        if any(w in lower for w in ("deal", "accept", "agree", "ok", "okay", "fine")):
            return RespondResponse(
                reply=(
                    "Wonderful — I've marked the plan as accepted. You'll get "
                    "a confirmation shortly. Thank you for working with me."
                ),
                nextState="RESOLVED",
                entities=entities,
                confidence=0.85,
            )
        return RespondResponse(
            reply=(
                "Thanks for the counter-offer. Let me check what we can do and "
                "come back with an adjusted plan."
            ),
            nextState="NEGOTIATING",
            entities=entities,
            confidence=0.6,
        )

    # Terminal states — shouldn't be reached via /ai/respond, but be safe.
    return RespondResponse(
        reply="This conversation has been closed. Please start a new one if you need further help.",
        nextState=state,
        entities={},
        confidence=0.3,
    )


# ---- planning ------------------------------------------------------------


def plan(req: PlanRequest) -> PlanResponse:
    outstanding = req.userProfile.outstanding or req.userProfile.loanAmount or 10_000.0
    income = req.userProfile.income
    reason = (req.userProfile.reason or "").upper()

    today = date.today()

    hardship = reason in {"JOB_LOSS", "MEDICAL", "FAMILY_EMERGENCY"}

    if hardship and (income is None or income < outstanding * 0.2):
        return PlanResponse(
            type="DEFERRED",
            amount=0.0,
            dueDate=(today + timedelta(days=75)).isoformat(),
            installments=None,
            rationale="Hardship detected — offering a 75-day deferral.",
        )

    if income is None:
        # Play it safe: split into 6 installments.
        monthly = round(outstanding / 6, 2)
        return PlanResponse(
            type="INSTALLMENT",
            amount=monthly,
            dueDate=(today + timedelta(days=30)).isoformat(),
            installments=6,
            rationale="Income unknown — spreading across 6 installments.",
        )

    if income >= outstanding:
        return PlanResponse(
            type="FULL",
            amount=float(outstanding),
            dueDate=(today + timedelta(days=15)).isoformat(),
            installments=None,
            rationale="Income covers outstanding; full repayment recommended.",
        )

    if income >= outstanding * 0.3:
        partial = round(outstanding * 0.4, 2)
        return PlanResponse(
            type="PARTIAL",
            amount=partial,
            dueDate=(today + timedelta(days=30)).isoformat(),
            installments=None,
            rationale="Partial payment now, remainder negotiable next month.",
        )

    monthly = round(outstanding / 6, 2)
    return PlanResponse(
        type="INSTALLMENT",
        amount=monthly,
        dueDate=(today + timedelta(days=30)).isoformat(),
        installments=6,
        rationale="Low relative income — split over 6 months.",
    )


# ---- evaluation ----------------------------------------------------------


def evaluate(req: EvaluateRequest) -> EvaluateResponse:
    msgs = req.conversation
    user_msgs = [m.message.lower() for m in msgs if m.role == "user"]
    assistant_msgs = [m.message.lower() for m in msgs if m.role == "assistant"]

    strengths: list[str] = []
    gaps: list[str] = []

    probed_reason = any(
        ("reason" in m or "why" in m or "difficult" in m) for m in assistant_msgs
    )
    probed_income = any("income" in m for m in assistant_msgs)
    offered_plan = any(("plan" in m or "propose" in m) for m in assistant_msgs)
    resolved = req.finalState == "RESOLVED"
    escalated = req.finalState == "ESCALATED"

    score = 0.0
    if probed_reason:
        score += 0.25
        strengths.append("Probed the reason for non-payment.")
    else:
        gaps.append("Did not probe for the reason early.")

    if probed_income:
        score += 0.25
        strengths.append("Collected income information.")
    else:
        gaps.append("Did not ask about income.")

    if offered_plan:
        score += 0.25
        strengths.append("Proposed a repayment plan.")
    else:
        gaps.append("Never proposed a plan.")

    if resolved:
        score += 0.25
        strengths.append("Reached a resolution.")
    elif escalated:
        # Escalation can be the right call — don't penalise heavily.
        score += 0.10

    # Tone check (very rough — flag rude words).
    if any(w in m for m in assistant_msgs for w in ("must", "you have to", "pay now")):
        score = max(0.0, score - 0.1)
        gaps.append("Tone was too directive in places.")

    feedback_bits: list[str] = []
    if score >= 0.8:
        feedback_bits.append("Strong conversation — followed the collection arc well.")
    elif score >= 0.5:
        feedback_bits.append("Acceptable but with clear gaps.")
    else:
        feedback_bits.append("Weak conversation; missed core collection steps.")
    if gaps:
        feedback_bits.append("Key gaps: " + "; ".join(gaps[:3]) + ".")

    return EvaluateResponse(
        score=round(score, 2),
        feedback=" ".join(feedback_bits),
        strengths=strengths,
        gaps=gaps,
    )


__all__ = ["respond", "plan", "evaluate", "extract_income", "extract_reason"]
