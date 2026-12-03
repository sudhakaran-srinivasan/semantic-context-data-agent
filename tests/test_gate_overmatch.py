"""The gate must not answer just because a certified metric's NAME appears in the question.

Found by the held-out set (A6): "...how much cash we burn to buy a dollar of annualized recurring
revenue" matched ARR's synonym and returned the ARR number. The question is a ratio that no
certified metric defines, so the right decisions are confirm or decline, never answer.

Test-first: the "must not answer" cases are marked xfail(strict=True) until the fix lands.
When the fix works they will XPASS, strict mode turns that into a failure, and that is the
reminder to delete the marker.
"""
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evaluation"))

import pytest  # noqa: E402

import semantic_context as sc  # noqa: E402
from distractors import make_distractors  # noqa: E402
from gate import decide  # noqa: E402
from retrieval import BM25Index  # noqa: E402

THROUGH = date(2026, 11, 25)
FRESH = sc.Freshness(datetime(2026, 11, 26, 6, 0), THROUGH)


@pytest.fixture(scope="module")
def world():
    layer = sc.load_semantic_layer()
    freshness = {name: FRESH for name in (
        "customers", "plans", "billing_channels", "subscriptions",
        "subscription_plan_history", "usage_events", "subscriptions_staging")}
    return layer, BM25Index([*layer.metrics, *make_distractors()]), freshness


def _decide(world, question):
    layer, index, freshness = world
    return decide(question, layer, index, freshness)


# --- chatty wording around a certified name must still be answered -----------------------------

@pytest.mark.parametrize("question, metric", [
    ("How are we doing with respect to ARR?", "arr"),
    ("Hey, quick one: what's our ARR?", "arr"),
    ("Could you tell me our current gross MRR please?", "gross_mrr"),
])
def test_chatty_question_is_still_answered(world, question, metric):
    decision = _decide(world, question)
    assert decision.kind == "answer"
    assert [m.name for m in decision.metrics] == [metric]


# --- a certified name used as a unit in a ratio must NOT be answered ---------------------------

RATIO_QUESTIONS = [
    # Alvaro's A6, kept as the before/after example. After the fix we also need unseen ones,
    # because tuning on A6 means it is no longer a held-out question.
    "Show me how much cash we burn to buy a dollar of annualized recurring revenue.",
    "What is our ARR per customer?",
    "How many dollars of marketing spend do we need to add one dollar of ARR?",
    "What is our cash burn per dollar of gross MRR?",
]


@pytest.mark.xfail(strict=True, reason="gate answers on the synonym alone, ignoring the rest of the question")
@pytest.mark.parametrize("question", RATIO_QUESTIONS)
def test_ratio_with_a_certified_name_is_not_answered(world, question):
    assert _decide(world, question).kind in {"confirm", "decline"}


# --- no certified metric by plan yet: must never answer (guard, passes today) -------------------

def test_revenue_by_plan_is_not_answered_yet(world):
    decision = _decide(world, "What's the revenue associated with pro subscription?")
    assert decision.kind in {"confirm", "decline"}
