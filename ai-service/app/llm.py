"""LLM provider adapter.

Tries to call the configured LLM. If it fails (network, bad JSON, no key)
we fall back to the heuristic brain so the service keeps serving. This is
what makes the Python AI service robust enough to be called from a
synchronous Node request handler.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from .config import Settings, get_settings
from .prompts import EVAL_SYSTEM_PROMPT, PLAN_SYSTEM_PROMPT, SYSTEM_PROMPT
from .schemas import (
    EvaluateRequest,
    EvaluateResponse,
    HistoryItem,
    PlanRequest,
    PlanResponse,
    RespondRequest,
    RespondResponse,
)
from . import heuristic

log = logging.getLogger("llm")


def _history_to_messages(history: list[HistoryItem]) -> list[dict[str, str]]:
    role_map = {"user": "user", "assistant": "assistant", "system": "system"}
    return [{"role": role_map[h.role], "content": h.message} for h in history]


def _parse_json(text: str) -> dict[str, Any] | None:
    """Salvage JSON even when the model wraps it in markdown fences."""
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.split("```", 2)[1]
        if stripped.startswith("json"):
            stripped = stripped[4:]
        stripped = stripped.rsplit("```", 1)[0].strip()
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        # Last-ditch: find the first { and matching } span.
        start = stripped.find("{")
        end = stripped.rfind("}")
        if start >= 0 and end > start:
            try:
                return json.loads(stripped[start : end + 1])
            except json.JSONDecodeError:
                return None
    return None


async def _openai_chat(
    settings: Settings, system: str, messages: list[dict[str, str]]
) -> str:
    from openai import AsyncOpenAI  # lazy import

    client = AsyncOpenAI(api_key=settings.openai_api_key)
    resp = await client.chat.completions.create(
        model=settings.openai_model,
        messages=[{"role": "system", "content": system}, *messages],
        temperature=0.3,
        response_format={"type": "json_object"},
        timeout=settings.request_timeout_s,
    )
    return resp.choices[0].message.content or ""


async def _anthropic_chat(
    settings: Settings, system: str, messages: list[dict[str, str]]
) -> str:
    from anthropic import AsyncAnthropic  # lazy import

    client = AsyncAnthropic(api_key=settings.anthropic_api_key)
    # Anthropic requires alternating user/assistant messages and a top-level
    # system prompt.
    msg = await client.messages.create(
        model=settings.anthropic_model,
        system=system,
        messages=[m for m in messages if m["role"] in ("user", "assistant")],
        max_tokens=1024,
        temperature=0.3,
        timeout=settings.request_timeout_s,
    )
    # The response is a list of content blocks; pull the first text block.
    for block in msg.content:
        if getattr(block, "type", None) == "text":
            return block.text
    return ""


async def _call(system: str, messages: list[dict[str, str]]) -> dict[str, Any] | None:
    settings = get_settings()
    provider = settings.effective_provider
    if provider == "heuristic":
        return None
    try:
        if provider == "openai":
            raw = await _openai_chat(settings, system, messages)
        else:
            raw = await _anthropic_chat(settings, system, messages)
    except Exception as err:  # noqa: BLE001 — we genuinely want to fall back on *any* LLM failure
        log.warning("LLM call failed (%s); falling back to heuristic: %s", provider, err)
        return None
    parsed = _parse_json(raw)
    if parsed is None:
        log.warning("LLM returned non-JSON; falling back. raw=%r", raw[:500])
    return parsed


# ---- public surface ------------------------------------------------------


async def respond(req: RespondRequest) -> RespondResponse:
    base = heuristic.respond(req)  # always compute as a safety net
    messages = _history_to_messages(req.history)
    messages.append(
        {
            "role": "system",
            "content": (
                f"Current state: {req.currentState}\n"
                f"Known entities: {json.dumps(req.knownEntities)}"
            ),
        }
    )
    parsed = await _call(SYSTEM_PROMPT, messages)
    if not parsed:
        return base
    try:
        # Merge: LLM reply + nextState win; entities merged (heuristic regex
        # pulls are usually more reliable than LLM field extraction).
        merged_entities = {**parsed.get("entities", {}), **base.entities}
        return RespondResponse(
            reply=str(parsed.get("reply") or base.reply),
            nextState=parsed.get("nextState") or base.nextState,
            entities=merged_entities,
            confidence=float(parsed.get("confidence", base.confidence)),
        )
    except Exception as err:  # noqa: BLE001
        log.warning("LLM respond JSON invalid; using heuristic. err=%s", err)
        return base


async def plan(req: PlanRequest) -> PlanResponse:
    base = heuristic.plan(req)
    messages = [
        {
            "role": "user",
            "content": (
                f"State: {req.conversationState}\n"
                f"Profile: {req.userProfile.model_dump_json()}\n"
                f"Recent history: {[h.model_dump() for h in req.history[-6:]]}"
            ),
        }
    ]
    parsed = await _call(PLAN_SYSTEM_PROMPT, messages)
    if not parsed:
        return base
    try:
        return PlanResponse.model_validate(parsed)
    except Exception as err:  # noqa: BLE001
        log.warning("LLM plan invalid; using heuristic. err=%s", err)
        return base


async def evaluate(req: EvaluateRequest) -> EvaluateResponse:
    base = heuristic.evaluate(req)
    messages = [
        {
            "role": "user",
            "content": (
                f"Final state: {req.finalState}\n"
                f"Expected outcome: {req.expectedOutcome}\n"
                f"Transcript:\n"
                + "\n".join(f"{h.role}: {h.message}" for h in req.conversation)
            ),
        }
    ]
    parsed = await _call(EVAL_SYSTEM_PROMPT, messages)
    if not parsed:
        return base
    try:
        return EvaluateResponse.model_validate(parsed)
    except Exception as err:  # noqa: BLE001
        log.warning("LLM evaluate invalid; using heuristic. err=%s", err)
        return base
