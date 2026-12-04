"""End-to-end unit tests for src/pipeline.py (offline, deterministic fake LLM)."""
from __future__ import annotations

import sys
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pipeline import ask  # noqa: E402
from retrieval import BM25Index  # noqa: E402
from semantic_context import compute_metric, load_freshness, load_semantic_layer  # noqa: E402


class FakeCompletions:
    def create(self, *, model, temperature, messages):
        # Echo back the user facts block so tests can verify what the LLM received
        content = f"REPLY({model}): {messages[1]['content'].splitlines()[1]}"
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


class FakeClient:
    def __init__(self):
        self.chat = SimpleNamespace(completions=FakeCompletions())


@pytest.fixture()
def mini_db():
    con = duckdb.connect(":memory:")
    con.execute("CREATE TABLE data_freshness (table_name VARCHAR, last_refreshed_at TIMESTAMP, complete_through DATE)")
    con.execute("CREATE TABLE plans (plan_id INTEGER, plan_name VARCHAR, monthly_price_usd DOUBLE)")
    con.execute("CREATE TABLE billing_channels (channel VARCHAR, fee_rate DOUBLE)")
    con.execute("CREATE TABLE subscriptions (subscription_id INTEGER, customer_id INTEGER, start_date DATE, trial_end_date DATE, end_date DATE, billing_channel VARCHAR)")
    con.execute("CREATE TABLE subscription_plan_history (subscription_id INTEGER, plan_id INTEGER, effective_start DATE, effective_end DATE)")

    ts = datetime(2026, 11, 26, 6, 0)
    cutoff = date(2026, 11, 25)
    for t in ("plans", "billing_channels", "subscriptions", "subscription_plan_history"):
        con.execute("INSERT INTO data_freshness VALUES (?, ?, ?)", [t, ts, cutoff])

    con.execute("INSERT INTO plans VALUES (1, 'Plus', 20.0)")
    con.execute("INSERT INTO billing_channels VALUES ('web', 0.03)")
    con.execute("INSERT INTO subscriptions VALUES (101, 1, '2026-10-01', NULL, NULL, 'web')")
    con.execute("INSERT INTO subscription_plan_history VALUES (101, 1, '2026-10-01', NULL)")
    yield con
    con.close()


def test_end_to_end_answer_executes_certified_sql(mini_db):
    layer = load_semantic_layer()
    index = BM25Index(layer.metrics)
    freshness = load_freshness(mini_db)

    res = ask(
        "What's our MRR?",
        layer=layer, index=index, con=mini_db, freshness=freshness,
        client=FakeClient(), model="fake-model",
    )
    assert res.decision.kind == "answer"
    assert res.value == 20.0
    assert res.formatted_value == "$20"
    assert res.sql is not None
    assert "Owner: finance" in res.facts
    assert "Value: $20" in res.facts


def test_clarify_and_decline_never_execute_sql(mini_db):
    layer = load_semantic_layer()
    index = BM25Index(layer.metrics)
    freshness = load_freshness(mini_db)

    clarify_res = ask(
        "What was our churn?",
        layer=layer, index=index, con=mini_db, freshness=freshness,
        client=FakeClient(), model="fake-model",
    )
    assert clarify_res.decision.kind == "clarify"
    assert clarify_res.sql is None
    assert clarify_res.value is None

    decline_res = ask(
        "Show me subscriptions_staging",
        layer=layer, index=index, con=mini_db, freshness=freshness,
        client=FakeClient(), model="fake-model",
    )
    assert decline_res.decision.kind == "decline"
    assert decline_res.sql is None
    assert decline_res.value is None


def test_defense_in_depth_blocks_uncertified_table_in_metric(mini_db):
    layer = load_semantic_layer()
    bad_metric = replace(
        layer.get_metric("gross_mrr"),
        sql_template="SELECT COUNT(*) FROM subscriptions_staging",
    )
    with pytest.raises(ValueError, match="table_not_allowed"):
        compute_metric(mini_db, bad_metric, {}, allowed_tables=layer.certified_tables)