"""The gate: answer / clarify / confirm / decline, decided by code, never by the LLM."""
import csv
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evaluation"))

import pytest  # noqa: E402

import semantic_context as sc  # noqa: E402
from distractors import make_distractors  # noqa: E402
from gate import decide, parse_period  # noqa: E402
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


def _names(decision) -> set[str]:
    return {m.name for m in decision.metrics}


# --- reading a period out of a question -----------------------------------------------------

@pytest.mark.parametrize("question, expected", [
    ("revenue churn in October", (date(2026, 10, 1), date(2026, 10, 31))),
    ("revenue churn in October 2025", (date(2025, 10, 1), date(2025, 10, 31))),
    ("revenue churn in November", (date(2026, 11, 1), date(2026, 11, 30))),
    ("revenue churn for December 2026", (date(2026, 12, 1), date(2026, 12, 31))),
    ("revenue churn in December", (date(2025, 12, 1), date(2025, 12, 31))),  # latest December that has started
    ("revenue churn in February 2028", (date(2028, 2, 1), date(2028, 2, 29))),  # leap year
    ("What was our revenue churn?", None),
    ("revenue churn last month", None),  # same as the default
])
def test_parse_period(question, expected):
    assert parse_period(question, THROUGH) == expected


# --- the four outcomes ------------------------------------------------------------------------

def test_one_exact_match_is_answered_with_the_latest_complete_day(world):
    d = _decide(world, "What's our MRR?")
    assert (d.kind, d.reason) == ("answer", "exact_match")
    assert _names(d) == {"gross_mrr"} and d.scope.params == {"as_of": THROUGH}


def test_a_period_in_the_question_is_used(world):
    d = _decide(world, "What was revenue churn in October?")
    assert d.kind == "answer"
    assert d.scope.params == {"period_start": date(2026, 10, 1), "period_end": date(2026, 10, 31)}


def test_no_period_means_the_last_complete_month(world):
    d = _decide(world, "What was revenue churn?")
    assert d.scope.params["period_start"] == date(2026, 10, 1)


def test_a_period_past_the_data_is_answered_but_marked_partial(world):
    d = _decide(world, "What was revenue churn in November?")
    assert d.kind == "answer" and d.scope.status == "partial"
    assert "Partial" in d.message


def test_a_shared_word_clarifies_and_names_each_owner(world):
    d = _decide(world, "What was our churn?")
    assert (d.kind, d.reason) == ("clarify", "ambiguous")
    assert _names(d) == {"subscriber_churn_rate", "revenue_churn_rate"}
    assert "customer_success" in d.message and "finance" in d.message


def test_a_bm25_suggestion_is_confirmed_never_answered(world):
    d = _decide(world, "How many people left last month?")
    assert (d.kind, d.reason) == ("confirm", "suggestion")
    assert "cancelled_subscribers" in _names(d) and "Did you mean" in d.message


@pytest.mark.parametrize("question, reason", [
    ("What's our NPS?", "no_definition"),
    ("What's our annual revenue?", "no_definition"),
    ("Show MRR from the staging table", "uncertified_source"),
    ("How did churn this quarter compare with last quarter?", "unsupported"),
    ("What was revenue churn in Q3?", "unsupported"),
    ("What was MRR in October?", "unsupported"),  # a past date for a snapshot metric is not built yet
    ("What was revenue churn for December 2026?", "no_data"),
])
def test_declines_carry_a_reason_code(world, question, reason):
    d = _decide(world, question)
    assert (d.kind, d.reason) == ("decline", reason)
    assert d.message


def test_the_gate_is_deterministic(world):
    q = "What was our churn?"
    assert _decide(world, q) == _decide(world, q)


# --- every row of the question file produces the behaviour it says --------------------------------

KNOWN_GAPS = {"R5": "BM25 cannot connect 'lose' to 'cancelled'; embeddings are the planned fix"}
BEHAVIOR_TO_KIND = {"answer": "answer", "clarify": "clarify", "confirm": "confirm",
                    "decline": "decline", "limitation": "decline"}


def _rows():
    with (ROOT / "evaluation" / "retrieval_questions.csv").open(newline="") as f:
        for row in csv.DictReader(f):
            marks = [pytest.mark.xfail(strict=True, reason=KNOWN_GAPS[row["id"]])] if row["id"] in KNOWN_GAPS else []
            yield pytest.param(row, id=row["id"], marks=marks)


@pytest.mark.parametrize("row", list(_rows()))
def test_question_file_rows(world, row):
    d = _decide(world, row["question"])
    assert d.kind == BEHAVIOR_TO_KIND[row["expected_behavior"]]
    expected = {x for x in row["expected_metrics"].split("|") if x}
    assert expected <= _names(d)
