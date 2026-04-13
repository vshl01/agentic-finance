"""End-to-end tests against the FastAPI app with the heuristic provider.

No network needed — we rely on LLM_PROVIDER=heuristic (the default).
"""
from fastapi.testclient import TestClient

from main import app

client = TestClient(app)


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_respond_init_flow():
    r = client.post(
        "/ai/respond",
        json={
            "conversationId": "c1",
            "history": [{"role": "user", "message": "hi"}],
            "currentState": "INIT",
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["nextState"] in {"COLLECTING_REASON", "ESCALATED"}
    assert body["reply"]
    assert 0.0 <= body["confidence"] <= 1.0


def test_plan_endpoint():
    r = client.post(
        "/ai/plan",
        json={
            "conversationState": "OFFERING_PLAN",
            "userProfile": {"income": 20000, "outstanding": 50000, "reason": "REDUCED_INCOME"},
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["type"] in {"FULL", "PARTIAL", "DEFERRED", "INSTALLMENT"}
    assert body["amount"] >= 0


def test_evaluate_endpoint():
    r = client.post(
        "/ai/evaluate",
        json={
            "conversation": [
                {"role": "assistant", "message": "what's the reason?"},
                {"role": "user", "message": "lost my job"},
            ],
            "finalState": "COLLECTING_INCOME",
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert 0.0 <= body["score"] <= 1.0
    assert body["feedback"]
