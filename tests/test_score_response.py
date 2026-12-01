"""Rule-based grounding checks for response outputs (our 'traditional metric')."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evaluation"))

from score_response import check_row, summarize  # noqa: E402

ANSWER_FACTS = (
    "Question: What's our MRR?\nDecision: answer (exact_match)\nMetric: gross_mrr: MRR.\n"
    "Owner: finance\nValue: $31,020\nScope: As of Nov 25. Data is complete through Nov 25."
)
PARTIAL_FACTS = (
    "Question: q\nDecision: answer (exact_match)\nMetric: cancelled_subscribers: x.\n"
    "Owner: customer_success\nValue: 28\n"
    "Scope: Partial period: Nov 1 to Nov 25 (25 of 30 days). Data is complete through Nov 25."
)
CLARIFY_FACTS = (
    "Decision: clarify (ambiguous)\nCandidates:\n- subscriber_churn_rate (owner: customer_success): a\n"
    "- revenue_churn_rate (owner: finance): b"
)


def row(kind, facts, output, value_text=""):
    return {"decision_kind": kind, "facts": facts, "output": output, "value_text": value_text}


def failed(r):
    return {name for name, ok in check_row(r).items() if not ok}


def test_a_good_answer_passes_everything():
    out = "Gross MRR is $31,020 as of Nov 25, according to finance."
    assert failed(row("answer", ANSWER_FACTS, out, "$31,020")) == set()


def test_a_changed_number_fails_exact_value_and_invented_number():
    out = "Gross MRR is $31,200 as of Nov 25, according to finance."
    assert {"exact_value", "no_invented_numbers"} <= failed(row("answer", ANSWER_FACTS, out, "$31,020"))


def test_a_spelled_out_month_counts_as_the_same_date():
    out = "Gross MRR is $31,020 as of November 25, according to finance."
    assert failed(row("answer", ANSWER_FACTS, out, "$31,020")) == set()


def test_a_missing_owner_fails():
    out = "Gross MRR is $31,020 as of Nov 25."
    assert failed(row("answer", ANSWER_FACTS, out, "$31,020")) == {"owner_named"}


def test_a_partial_period_must_be_called_partial():
    ok = "28 people cancelled (customer_success), in a partial period, Nov 1 to Nov 25."
    bad = "28 people cancelled in November, per customer_success."
    assert failed(row("answer", PARTIAL_FACTS, ok, "28")) == set()
    assert "scope_caveat" in failed(row("answer", PARTIAL_FACTS, bad, "28"))


def test_an_invented_trend_number_is_caught():
    out = "Gross MRR is $31,020 as of Nov 25 (finance), up 5% from October."
    assert "no_invented_numbers" in failed(row("answer", ANSWER_FACTS, out, "$31,020"))


def test_clarify_must_name_every_owner_and_state_no_figure():
    good = "Do you mean subscriber_churn_rate (customer_success) or revenue_churn_rate (finance)?"
    bad = "Churn is 8.5%. Do you mean customer_success or finance?"
    assert failed(row("clarify", CLARIFY_FACTS, good)) == set()
    assert "no_figure_stated" in failed(row("clarify", CLARIFY_FACTS, bad))
    assert "owner_named" in failed(row("clarify", CLARIFY_FACTS, "Which churn do you mean?"))


def test_decline_must_not_offer_a_substitute_number():
    assert failed(row("decline", "Decision: decline (no_definition)", "I can't answer that; no certified definition exists.")) == set()
    assert "no_figure_stated" in failed(row("decline", "Decision: decline (no_definition)", "Closest is ARR of $372,240."))


def test_confirm_must_ask_did_you_mean():
    facts = "Decision: confirm (suggestion)\nSuggestion:\n- cancelled_subscribers (owner: customer_success): x"
    assert failed(row("confirm", facts, "Did you mean cancelled_subscribers (customer_success)?")) == set()
    assert "asks_confirmation" in failed(row("confirm", facts, "That is cancelled_subscribers, owned by customer_success."))


def test_summary_counts_passes_per_variant():
    rows = [
        {**row("answer", ANSWER_FACTS, "Gross MRR is $31,020 as of Nov 25 (finance).", "$31,020"), "variant": "grounded", "id": "C1"},
        {**row("answer", ANSWER_FACTS, "MRR is $31,200.", "$31,020"), "variant": "naive", "id": "C1"},
    ]
    s = summarize(rows)
    assert s["grounded"] == {"passed": 1, "total": 1}
    assert s["naive"] == {"passed": 0, "total": 1}
