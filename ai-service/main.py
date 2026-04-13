"""FastAPI entrypoint for the AI brain."""
from __future__ import annotations

import logging

from fastapi import FastAPI

from app.config import get_settings
from app.llm import evaluate as llm_evaluate
from app.llm import plan as llm_plan
from app.llm import respond as llm_respond
from app.schemas import (
    EvaluateRequest,
    EvaluateResponse,
    PlanRequest,
    PlanResponse,
    RespondRequest,
    RespondResponse,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

app = FastAPI(title="Finai AI Service", version="1.0.0")


@app.get("/health")
async def health() -> dict[str, str]:
    settings = get_settings()
    return {"status": "ok", "provider": settings.effective_provider}


@app.post("/ai/respond", response_model=RespondResponse)
async def respond(req: RespondRequest) -> RespondResponse:
    return await llm_respond(req)


@app.post("/ai/plan", response_model=PlanResponse)
async def plan(req: PlanRequest) -> PlanResponse:
    return await llm_plan(req)


@app.post("/ai/evaluate", response_model=EvaluateResponse)
async def evaluate(req: EvaluateRequest) -> EvaluateResponse:
    return await llm_evaluate(req)
