"""The response step: code formats facts, the LLM only phrases them."""
import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evaluation"))

import pytest  # noqa: E402

import semantic_context as sc  # noqa: E402
from distractors import make_distractors  # noqa: E402
from gate import decide  # noqa: E402
from response import PROMPTS, build_facts, format_value, save_results, write_response  # noqa: E402
from retrieval import BM25Index  # noqa: E402

FRESH = sc.Freshness(datetime(2026, 11, 26, 6, 0), date(2026, 11, 25))


@pytest.fixture(scope="module")
def world():
    layer = sc.load_semantic_layer()
    freshness = {n: FRESH for n in (
        "customers", "plans", "billing_channels", "subscriptions",
        "subscription_plan_history", "usage_events", "subscriptions_staging")}
    return layer, BM25Index([*layer.metrics, *make_distractors()]), freshness


def _decision(world, question):
    layer, index, freshness = world
    return decide(question, layer, index, freshness)


# --- every metric says what unit it is in, so code (not the LLM) formats the number ---------------

def test_every_metric_declares_a_known_unit(world):
    layer, *_ = world
    assert {m.unit for m in layer.metrics} <= {"usd", "percent", "count"}
    assert layer.get_metric("gross_mrr").unit == "usd"
    assert layer.get_metric("subscriber_churn_rate").unit == "percent"
    assert layer.get_metric("cancelled_subscribers").unit == "count"


@pytest.mark.parametrize("unit, value, expected", [
    ("usd", 31020.4, "$31,020"),
    ("usd", 372240, "$372,240"),
    ("percent", 0.0846, "8.5%"),
    ("percent", 0.06104, "6.1%"),
    ("count", 28.0, "28"),
    ("usd", None, "n/a"),
    ("percent", None, "n/a"),
])
def test_format_value(unit, value, expected):
    assert format_value(unit, value) == expected


# --- the facts block ---------------------------------------------------------------------------------

def test_an_answer_carries_value_owner_and_scope(world):
    d = _decision(world, "What's our MRR?")
    facts = build_facts("What's our MRR?", d, 31020.4)
    assert "Value: $31,020" in facts and "Owner: finance" in facts
    assert "As of Nov 25" in facts


def test_a_partial_period_is_in_the_facts(world):
    q = "How many cancellations in November?"
    facts = build_facts(q, _decision(world, q), 28.0)
    assert "Value: 28" in facts and "Partial period" in facts


def test_a_clarify_lists_every_candidate_with_its_owner_and_no_value(world):
    q = "What was our churn?"
    facts = build_facts(q, _decision(world, q), None)
    assert "subscriber_churn_rate (owner: customer_success)" in facts
    assert "revenue_churn_rate (owner: finance)" in facts
    assert "Value:" not in facts


def test_a_decline_carries_the_reason_and_no_value(world):
    q = "What's our annual revenue?"
    facts = build_facts(q, _decision(world, q), None)
    assert "Decision: decline (no_definition)" in facts and "Value:" not in facts


# --- calling the model (a fake client stands in for OpenRouter) ----------------------------------------

class FakeClient:
    """Same shape as the OpenAI SDK: client.chat.completions.create(...)."""
    def __init__(self, text="  Gross MRR is $31,020.  "):
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))
        self._text = text

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        message = SimpleNamespace(content=self._text)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def test_write_response_pins_model_and_temperature_zero_and_strips_text(world):
    client = FakeClient()
    q = "What's our MRR?"
    text = write_response(q, _decision(world, q), 31020.4, client, "some/model", "grounded")
    assert text == "Gross MRR is $31,020."
    call = client.calls[0]
    assert call["model"] == "some/model" and call["temperature"] == 0
    assert call["messages"][0]["role"] == "system"
    assert "Value: $31,020" in call["messages"][1]["content"]


def test_the_two_prompt_variants_differ_and_the_grounded_one_forbids_inventing(world):
    assert set(PROMPTS) == {"grounded", "naive"}
    assert PROMPTS["grounded"] != PROMPTS["naive"]
    assert "only" in PROMPTS["grounded"].lower() and "never invent" in PROMPTS["grounded"].lower()


def test_an_unknown_variant_fails_loudly(world):
    q = "What's our MRR?"
    with pytest.raises(KeyError):
        write_response(q, _decision(world, q), 1.0, FakeClient(), "m", "nonsense")


# --- saved results carry what is needed to reproduce a run, and never a key -------------------------

def test_saved_results_record_model_temperature_variant_and_no_secret(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-SECRET")
    out = tmp_path / "r.json"
    save_results([{"id": "C1", "variant": "grounded", "output": "hi"}], out, model="m/x")
    text = out.read_text()
    assert '"model": "m/x"' in text and '"temperature": 0' in text and '"variant": "grounded"' in text
    assert "SECRET" not in text


# --- the runner: 6 cases x 2 prompt variants, with real numbers from the database -----------------------

def test_the_runner_produces_twelve_rows_with_real_numbers(tmp_path):
    sys.path.insert(0, str(ROOT / "data"))
    from generate_data import Config, build_database
    from run_response_eval import CASES, run

    db = build_database(Config(n_customers=1500, db_path=tmp_path / "x.duckdb"))
    client = FakeClient("ok")
    rows = run(client, "some/model", db)

    assert len(CASES) == 6 and len(rows) == 12
    assert {r["variant"] for r in rows} == {"grounded", "naive"}
    kinds = {r["question"]: r["decision_kind"] for r in rows}
    assert kinds["What's our MRR?"] == "answer"
    assert kinds["What was our churn?"] == "clarify"
    assert kinds["How many people left last month?"] == "confirm"
    assert kinds["What's our annual revenue?"] == "decline"
    mrr = next(r for r in rows if r["question"] == "What's our MRR?")
    assert mrr["value_text"].startswith("$") and "Value: " + mrr["value_text"] in mrr["facts"]
    assert len(client.calls) == 12 and all(c["model"] == "some/model" for c in client.calls)
