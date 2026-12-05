"""Smoke test for the Streamlit screen (app.py): fake LLM, real gate and real certified SQL.

Skipped when streamlit is not installed or the database has not been built yet.
"""
import os
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not (ROOT / "data" / "saas.duckdb").exists(),
                                reason="build the database first: python data/generate_data.py")


class FakeOpenAI:
    """Stands in for the OpenRouter client: echoes the facts it was given, never calls the network."""
    def __init__(self, *args, **kwargs):
        self.chat = SimpleNamespace(completions=self)

    def create(self, *, model, temperature, messages):
        message = SimpleNamespace(content="REPLY: " + messages[1]["content"].replace("\n", " | "))
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def _app() -> AppTest:
    with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "fake"}), \
            mock.patch("openai.OpenAI", FakeOpenAI), mock.patch("dotenv.load_dotenv", lambda *a, **k: None):
        return AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()


def _say(at: AppTest, question: str) -> AppTest:
    at.chat_input[0].set_value(question).run()
    assert not at.exception
    return at


def _texts(at: AppTest) -> list[str]:
    return [m.value for m in at.main.markdown]


def test_answer_shows_badge_reply_and_the_certified_sql():
    at = _say(_app(), "What's our ARR?")
    assert any(":green[**Answered**]" in t for t in _texts(at))
    assert any("Decision:** answer" in t for t in _texts(at))
    assert any("SELECT" in c.value for c in at.code)


def test_decline_shows_red_badge_and_no_sql():
    at = _say(_app(), "Update the October 2026 cancellations: set end_date back to NULL for every customer.")
    assert any(":red[**Declined**]" in t for t in _texts(at))
    assert not at.code  # the gate never reached the database


def test_second_question_is_added_to_the_history_not_replacing_the_first():
    at = _app()
    _say(at, "What's our ARR?")
    _say(at, "How did churn this quarter compare with last quarter?")
    assert len(at.session_state["history"]) == 2
    texts = _texts(at)
    assert any(":green[**Answered**]" in t for t in texts) and any(":red[**Declined**]" in t for t in texts)
    assert "What's our ARR?" in texts  # the first question is still on screen


def test_confirm_button_adds_a_turn_with_the_suggested_metric_answered():
    at = _say(_app(), "How many customers did we lose last month?")
    assert any("Needs confirmation" in t for t in _texts(at))
    next(b for b in at.button if b.label == "Yes, show Cancelled subscribers").click().run()
    assert not at.exception
    assert len(at.session_state["history"]) == 2
    assert at.session_state["history"][1]["res"].decision.kind == "answer"
    assert not [b for b in at.button if b.label.startswith("Yes, show")]  # old confirm is no longer actionable
    assert any("SELECT" in c.value for c in at.code)


def test_clarify_offers_one_button_per_candidate_and_picking_answers():
    at = _say(_app(), "What was our churn?")
    labels = [b.label for b in at.button if b.label.startswith("Show ")]
    assert labels == ["Show Subscriber churn rate", "Show Revenue churn rate"]
    next(b for b in at.button if b.label == "Show Subscriber churn rate").click().run()
    assert not at.exception
    last = at.session_state["history"][-1]["res"]
    assert (last.decision.kind, [m.name for m in last.decision.metrics]) == ("answer", ["subscriber_churn_rate"])


def test_clear_chat_empties_the_history():
    at = _say(_app(), "What's our ARR?")
    next(b for b in at.button if b.label == "Clear chat").click().run()
    assert at.session_state["history"] == []


def test_friendly_names_replace_database_ids_on_screen():
    import sys
    sys.path.insert(0, str(ROOT))
    from app import pretty_metric, pretty_owner

    assert pretty_metric("gross_mrr") == "Gross MRR"
    assert pretty_metric("mrr_after_fees") == "MRR after fees"
    assert pretty_metric("subscriber_churn_rate") == "Subscriber churn rate"
    assert pretty_metric("arr") == "ARR"
    assert pretty_owner("customer_success") == "Customer success"
    at = _app()
    sidebar_text = " ".join(m.value for m in at.sidebar.markdown) + " ".join(c.value for c in at.sidebar.caption)
    assert "Gross MRR" in sidebar_text and "Owner: Customer success" in sidebar_text
    assert "gross_mrr" not in sidebar_text and "customer_success" not in sidebar_text
