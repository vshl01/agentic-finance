from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

ConversationState = Literal[
    "INIT",
    "COLLECTING_REASON",
    "COLLECTING_INCOME",
    "OFFERING_PLAN",
    "NEGOTIATING",
    "RESOLVED",
    "ESCALATED",
]

PlanType = Literal["FULL", "PARTIAL", "DEFERRED", "INSTALLMENT"]

Role = Literal["user", "assistant", "system"]


class HistoryItem(BaseModel):
    role: Role
    message: str


# ---------- /ai/respond ----------


class RespondRequest(BaseModel):
    conversationId: str
    history: list[HistoryItem]
    currentState: ConversationState
    knownEntities: dict[str, Any] = Field(default_factory=dict)


class RespondResponse(BaseModel):
    reply: str
    nextState: ConversationState
    entities: dict[str, Any] = Field(default_factory=dict)
    confidence: float = Field(ge=0.0, le=1.0)


# ---------- /ai/plan ----------


class UserProfile(BaseModel):
    income: float | None = None
    loanAmount: float | None = None
    outstanding: float | None = None
    reason: str | None = None


class PlanRequest(BaseModel):
    conversationState: ConversationState
    userProfile: UserProfile
    history: list[HistoryItem] = Field(default_factory=list)


class PlanResponse(BaseModel):
    type: PlanType
    amount: float
    dueDate: str | None = None
    installments: int | None = None
    rationale: str | None = None


# ---------- /ai/evaluate ----------


class EvaluateRequest(BaseModel):
    conversation: list[HistoryItem]
    expectedOutcome: str | None = None
    finalState: ConversationState | None = None


class EvaluateResponse(BaseModel):
    score: float = Field(ge=0.0, le=1.0)
    feedback: str
    strengths: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
