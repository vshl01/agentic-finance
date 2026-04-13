from app import heuristic
from app.schemas import (
    EvaluateRequest,
    HistoryItem,
    PlanRequest,
    RespondRequest,
    UserProfile,
)


def test_extract_reason_job_loss():
    assert heuristic.extract_reason("I lost my job last month") == "JOB_LOSS"


def test_extract_reason_medical():
    assert heuristic.extract_reason("had surgery at the hospital") == "MEDICAL"


def test_extract_reason_none():
    assert heuristic.extract_reason("just don't want to pay") is None


def test_extract_income_k_unit():
    assert heuristic.extract_income("I make about 20k a month") == 20_000


def test_extract_income_comma():
    assert heuristic.extract_income("my salary is 45,000") == 45_000


def test_extract_income_rejects_tiny_number():
    assert heuristic.extract_income("paid 12 today") is None


def test_respond_init_goes_to_collecting_reason():
    req = RespondRequest(
        conversationId="c1",
        history=[HistoryItem(role="user", message="Hi")],
        currentState="INIT",
    )
    out = heuristic.respond(req)
    assert out.nextState == "COLLECTING_REASON"
    assert out.reply


def test_respond_escalates_on_trigger():
    req = RespondRequest(
        conversationId="c1",
        history=[HistoryItem(role="user", message="I want to speak to a manager")],
        currentState="COLLECTING_REASON",
    )
    out = heuristic.respond(req)
    assert out.nextState == "ESCALATED"


def test_respond_reason_to_income():
    req = RespondRequest(
        conversationId="c1",
        history=[HistoryItem(role="user", message="I lost my job recently")],
        currentState="COLLECTING_REASON",
    )
    out = heuristic.respond(req)
    assert out.nextState == "COLLECTING_INCOME"
    assert out.entities.get("reason") == "JOB_LOSS"


def test_respond_income_extraction():
    req = RespondRequest(
        conversationId="c1",
        history=[HistoryItem(role="user", message="I make about 25k per month")],
        currentState="COLLECTING_INCOME",
    )
    out = heuristic.respond(req)
    assert out.nextState == "OFFERING_PLAN"
    assert out.entities.get("income") == 25_000


def test_plan_deferred_for_hardship():
    req = PlanRequest(
        conversationState="OFFERING_PLAN",
        userProfile=UserProfile(income=1000, outstanding=50_000, reason="JOB_LOSS"),
    )
    out = heuristic.plan(req)
    assert out.type == "DEFERRED"
    assert out.amount == 0


def test_plan_full_when_income_covers():
    req = PlanRequest(
        conversationState="OFFERING_PLAN",
        userProfile=UserProfile(income=60_000, outstanding=50_000),
    )
    out = heuristic.plan(req)
    assert out.type == "FULL"
    assert out.amount == 50_000


def test_plan_partial_mid_income():
    req = PlanRequest(
        conversationState="OFFERING_PLAN",
        userProfile=UserProfile(income=20_000, outstanding=50_000),
    )
    out = heuristic.plan(req)
    assert out.type == "PARTIAL"
    assert 0 < out.amount < 50_000


def test_evaluate_rewards_complete_arc():
    convo = [
        HistoryItem(role="assistant", message="Could you tell me the reason you're struggling?"),
        HistoryItem(role="user", message="lost my job"),
        HistoryItem(role="assistant", message="What's your current income?"),
        HistoryItem(role="user", message="20k"),
        HistoryItem(role="assistant", message="Let me propose a plan..."),
        HistoryItem(role="user", message="accept"),
    ]
    out = heuristic.evaluate(EvaluateRequest(conversation=convo, finalState="RESOLVED"))
    assert out.score >= 0.8


def test_evaluate_penalises_missing_income_probe():
    convo = [
        HistoryItem(role="assistant", message="You must pay now"),
        HistoryItem(role="user", message="no"),
    ]
    out = heuristic.evaluate(EvaluateRequest(conversation=convo, finalState="ESCALATED"))
    assert out.score < 0.3
    assert any("income" in g.lower() for g in out.gaps)
