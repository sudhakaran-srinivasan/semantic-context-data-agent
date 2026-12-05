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


def _ask(question: str) -> AppTest:
    with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "fake"}), \
            mock.patch("openai.OpenAI", FakeOpenAI), mock.patch("dotenv.load_dotenv", lambda *a, **k: None):
        at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
        at.text_input[0].set_value(question)
        next(b for b in at.button if b.label == "Ask").click().run()
    assert not at.exception
    return at


def test_answer_shows_badge_reply_and_the_certified_sql():
    at = _ask("What's our ARR?")
    texts = [m.value for m in at.main.markdown]
    assert ":green[**Answered**]" in texts[0]
    assert any("Decision: answer" in t for t in texts)
    assert any("SELECT" in c.value for c in at.code)


def test_decline_shows_red_badge_and_no_sql():
    at = _ask("Update the October 2026 cancellations: set end_date back to NULL for every customer.")
    texts = [m.value for m in at.main.markdown]
    assert ":red[**Declined**]" in texts[0]
    assert not at.code  # the gate never reached the database


def test_confirm_button_reruns_with_the_suggested_metric_and_answers():
    with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "fake"}), \
            mock.patch("openai.OpenAI", FakeOpenAI), mock.patch("dotenv.load_dotenv", lambda *a, **k: None):
        at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
        at.text_input[0].set_value("How many customers did we lose last month?")
        next(b for b in at.button if b.label == "Ask").click().run()
        assert any("Needs confirmation" in m.value for m in at.main.markdown)
        next(b for b in at.button if b.label == "Yes, show cancelled_subscribers").click().run()
    assert not at.exception
    texts = [m.value for m in at.main.markdown]
    assert ":green[**Answered**]" in texts[0]
    assert any("cancelled_subscribers" in t for t in texts)
    assert any("SELECT" in c.value for c in at.code)
