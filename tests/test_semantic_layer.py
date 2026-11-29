"""Tests for the semantic layer file and loader.

Definition of done for Step 2: every test here passes.
Run:  python -m pytest tests/test_semantic_layer.py -v
"""
from __future__ import annotations

import sys
from datetime import date, datetime
from pathlib import Path

import duckdb
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "data"))
import semantic_context as sc  # noqa: E402
from generate_data import BILLING_CHANNELS, DDL, PLANS, Config, build_database  # noqa: E402


@pytest.fixture(scope="module")
def layer() -> sc.SemanticLayer:
    return sc.load_semantic_layer()


# --- 1. The file is complete and trustworthy -------------------------------------------

def test_every_metric_has_owner_and_certified_flag(layer):
    assert {m.name for m in layer.metrics} >= {
        "gross_mrr", "mrr_after_fees", "subscriber_churn_rate", "revenue_churn_rate",
        "cancelled_subscribers", "arr"}
    assert all(m.owner and m.certified for m in layer.metrics)


def test_staging_table_is_uncertified(layer):
    assert "subscriptions_staging" not in layer.certified_tables
    assert "subscriptions" in layer.certified_tables


def test_metric_sql_never_touches_uncertified_tables(layer):
    uncertified = {d.name for d in layer.datasets if not d.certified}
    for metric in layer.metrics:
        assert not any(table in metric.sql_template for table in uncertified), metric.name


def test_dataset_sources_exist_in_the_generated_database(layer, tmp_path):
    path = build_database(Config(n_customers=300, db_path=tmp_path / "x.duckdb"))
    con = duckdb.connect(str(path), read_only=True)
    tables = {row[0] for row in con.execute("SHOW TABLES").fetchall()}
    declared = {d["source"] for d in yaml.safe_load(sc.DEFAULT_PATH.read_text())["datasets"]}
    assert declared <= tables


def test_loader_fails_loudly_on_a_metric_without_owner(tmp_path):
    raw = yaml.safe_load(sc.DEFAULT_PATH.read_text())
    del raw["metrics"][0]["nonportable_extensions"][0]["data"]["owner"]
    bad = tmp_path / "bad.yaml"
    bad.write_text(yaml.safe_dump(raw))
    with pytest.raises(ValueError, match="missing owner"):
        sc.load_semantic_layer(bad)


def test_loader_rejects_a_term_that_is_both_a_synonym_and_excluded(tmp_path):
    raw = yaml.safe_load(sc.DEFAULT_PATH.read_text())
    raw["metrics"][0]["ai_context"]["not_synonyms"] = [raw["metrics"][0]["ai_context"]["synonyms"][0]]
    bad = tmp_path / "bad.yaml"
    bad.write_text(yaml.safe_dump(raw))
    with pytest.raises(ValueError, match="both a synonym and a not_synonym"):
        sc.load_semantic_layer(bad)


# --- 2. Matching words to metrics: the answer / clarify behaviour -------------------------

@pytest.mark.parametrize("text, expected", [
    ("What was our churn?", {"subscriber_churn_rate", "revenue_churn_rate"}),   # ambiguous
    ("What was our churn rate last month?", {"subscriber_churn_rate", "revenue_churn_rate"}),
    ("What was our revenue churn?", {"revenue_churn_rate"}),                     # specific
    ("Show the cancellation rate", {"subscriber_churn_rate"}),
    ("What's our MRR?", {"gross_mrr"}),                                          # clean answer
    ("What is MRR after fees?", {"mrr_after_fees"}),
    ("How many cancellations last month?", {"cancelled_subscribers"}),           # a count, not a rate
    ("What was the count of cancellations?", {"cancelled_subscribers"}),
    ("What's our ARR?", {"arr"}),                                                # not gross_mrr
    ("What is our annual recurring revenue?", {"arr"}),                         # longer term beats "recurring revenue"
    ("What's our annual revenue?", set()),                                       # billed revenue is NOT ARR: no match
    ("Tell me about the weather", set()),                                        # no match
])
def test_which_metrics_match_a_question(layer, text, expected):
    assert {m.name for m in layer.find_metrics(text)} == expected


@pytest.mark.xfail(strict=True, reason="paraphrase shares no words with any synonym; needs retrieval")
def test_known_gap_a_paraphrase_with_no_shared_words(layer):
    assert {m.name for m in layer.find_metrics("How many people left last month?")} == {"cancelled_subscribers"}


# --- 3. Time scope: defaults, partial periods, freshness ---------------------------------------

def _fresh(**complete_through: date) -> dict[str, sc.Freshness]:
    """Freshness for every table: complete through Nov 25 unless overridden."""
    refreshed = datetime(2026, 11, 26, 6, 0)
    tables = ["customers", "plans", "billing_channels", "subscriptions",
              "subscription_plan_history", "usage_events", "subscriptions_staging"]
    return {t: sc.Freshness(refreshed, complete_through.get(t, date(2026, 11, 25))) for t in tables}


def test_default_period_is_the_last_complete_month(layer):
    scope = sc.resolve_scope(layer.get_metric("subscriber_churn_rate"), _fresh())
    assert scope.status == "ok"
    assert scope.params == {"period_start": date(2026, 10, 1), "period_end": date(2026, 10, 31)}


def test_a_month_is_complete_once_data_reaches_its_last_day(layer):
    fresh = _fresh(subscriptions=date(2026, 10, 31))
    scope = sc.resolve_scope(layer.get_metric("subscriber_churn_rate"), fresh)
    assert scope.params == {"period_start": date(2026, 10, 1), "period_end": date(2026, 10, 31)}


def test_default_period_crosses_a_year_boundary(layer):
    fresh = _fresh(subscriptions=date(2027, 1, 15))
    scope = sc.resolve_scope(layer.get_metric("subscriber_churn_rate"), fresh)
    assert scope.params == {"period_start": date(2026, 12, 1), "period_end": date(2026, 12, 31)}


def test_a_requested_period_inside_the_data_is_ok(layer):
    scope = sc.resolve_scope(layer.get_metric("revenue_churn_rate"), _fresh(),
                             requested=(date(2026, 9, 1), date(2026, 9, 30)))
    assert scope.status == "ok" and scope.days_covered == scope.days_requested == 30


def test_a_period_running_past_the_data_is_cut_short_and_marked_partial(layer):
    scope = sc.resolve_scope(layer.get_metric("revenue_churn_rate"), _fresh(),
                             requested=(date(2026, 11, 1), date(2026, 11, 30)))
    assert scope.status == "partial"
    assert scope.params == {"period_start": date(2026, 11, 1), "period_end": date(2026, 11, 25)}
    assert (scope.days_covered, scope.days_requested) == (25, 30)
    assert "Partial period: Nov 1 to Nov 25 (25 of 30 days)" in scope.note
    assert "complete through Nov 25" in scope.note and "Not comparable" in scope.note


def test_a_period_after_the_data_is_no_data(layer):
    scope = sc.resolve_scope(layer.get_metric("revenue_churn_rate"), _fresh(),
                             requested=(date(2026, 12, 1), date(2026, 12, 31)))
    assert scope.status == "no_data" and scope.params == {}


def test_point_in_time_metrics_use_the_latest_complete_day(layer):
    scope = sc.resolve_scope(layer.get_metric("gross_mrr"), _fresh())
    assert scope.params == {"as_of": date(2026, 11, 25)}
    assert scope.note.startswith("As of Nov 25.")


def test_a_metric_is_only_as_fresh_as_its_stalest_source_table(layer):
    fresh = _fresh(subscription_plan_history=date(2026, 11, 23))
    assert sc.metric_freshness(layer.get_metric("gross_mrr"), fresh).complete_through == date(2026, 11, 23)
    # subscriber churn does not read the plan history, so the lag does not affect it
    assert sc.metric_freshness(layer.get_metric("subscriber_churn_rate"), fresh).complete_through == date(2026, 11, 25)


def test_source_tables_are_declared_and_really_used_by_the_sql(layer):
    for metric in layer.metrics:
        assert set(metric.source_tables) <= layer.certified_tables, metric.name
        assert all(table in metric.sql_template for table in metric.source_tables), metric.name


# --- 4. The certified SQL gives the right numbers (answers worked out by hand) -------------

@pytest.fixture()
def tiny_db() -> duckdb.DuckDBPyConnection:
    """Four subscribers whose metrics we can calculate on paper.

    1: Plus $20, web, active all along.
    2: Pro $100, web, cancels Sep 15.
    3: Pro $100, app_store, downgrades to Plus on Sep 10, still active.
    4: Plus, web, started Sep 25 with a trial ending Oct 2 (never counts as paying in Sep).
    """
    con = duckdb.connect(":memory:")
    con.execute(DDL)
    con.executemany("INSERT INTO plans VALUES (?, ?, ?)", PLANS)
    con.executemany("INSERT INTO billing_channels VALUES (?, ?)", BILLING_CHANNELS)
    d = date.fromisoformat
    con.executemany("INSERT INTO subscriptions VALUES (?, ?, ?, ?, ?, ?)", [
        (1, 1, d("2026-01-01"), None, None, "web"),
        (2, 2, d("2026-01-01"), None, d("2026-09-15"), "web"),
        (3, 3, d("2026-06-01"), None, None, "app_store"),
        (4, 4, d("2026-09-25"), d("2026-10-02"), None, "web"),
    ])
    con.executemany("INSERT INTO subscription_plan_history VALUES (?, ?, ?, ?)", [
        (1, 2, d("2026-01-01"), None),
        (2, 3, d("2026-01-01"), d("2026-09-15")),
        (3, 3, d("2026-06-01"), d("2026-09-10")),
        (3, 2, d("2026-09-10"), None),
        (4, 2, d("2026-09-25"), None),
    ])
    return con


def _value(layer, con, name: str, params: dict) -> float | None:
    return sc.compute_metric(con, layer.get_metric(name), params)


def test_gross_mrr_excludes_cancelled_and_trial_subscribers(layer, tiny_db):
    # Sep 30: sub1 $20 + sub3 $20 (after downgrade). Sub2 cancelled, sub4 still in trial.
    assert _value(layer, tiny_db, "gross_mrr", {"as_of": date(2026, 9, 30)}) == pytest.approx(40.0)


def test_arr_is_twelve_times_mrr_at_the_same_date(layer, tiny_db):
    as_of = {"as_of": date(2026, 9, 30)}
    assert _value(layer, tiny_db, "arr", as_of) == pytest.approx(12 * 40.0)
    assert _value(layer, tiny_db, "arr", as_of) == pytest.approx(12 * _value(layer, tiny_db, "gross_mrr", as_of))


def test_mrr_after_fees_subtracts_channel_fees(layer, tiny_db):
    # sub1 web 3%: 19.40; sub3 app_store 15%: 17.00
    assert _value(layer, tiny_db, "mrr_after_fees", {"as_of": date(2026, 9, 30)}) == pytest.approx(36.4)


PERIOD = {"period_start": date(2026, 9, 1), "period_end": date(2026, 9, 30)}


def test_subscriber_churn_counts_people_not_dollars(layer, tiny_db):
    # Paying on Sep 1: subs 1, 2, 3 (sub4 not started). One cancelled (sub2): 1/3.
    assert _value(layer, tiny_db, "subscriber_churn_rate", PERIOD) == pytest.approx(1 / 3)


def test_revenue_churn_counts_cancellations_and_downgrades(layer, tiny_db):
    # Start MRR 20 + 100 + 100 = 220. Lost: sub2 cancelled 100 + sub3 downgrade 80 = 180.
    assert _value(layer, tiny_db, "revenue_churn_rate", PERIOD) == pytest.approx(180 / 220)


def test_cancelled_subscribers_is_a_count(layer, tiny_db):
    # Paying on Sep 1: subs 1, 2, 3. Only sub2 cancelled in September.
    assert _value(layer, tiny_db, "cancelled_subscribers", PERIOD) == 1


def test_a_trial_that_ends_unconverted_is_not_a_cancelled_subscriber(layer, tiny_db):
    # Sub5 starts a trial Sep 3 and leaves Sep 10. It never paid, so it is not churn.
    d = date.fromisoformat
    tiny_db.execute("INSERT INTO subscriptions VALUES (5, 5, ?, ?, ?, 'web')",
                    [d("2026-09-03"), d("2026-09-10"), d("2026-09-10")])
    assert _value(layer, tiny_db, "cancelled_subscribers", PERIOD) == 1


def test_the_count_ignores_the_size_of_the_base_but_the_rate_does_not(layer, tiny_db):
    # Add 3 more subscribers who were paying on Sep 1 and never leave.
    d = date.fromisoformat
    for sid in (6, 7, 8):
        tiny_db.execute("INSERT INTO subscriptions VALUES (?, ?, ?, NULL, NULL, 'web')",
                        [sid, sid, d("2026-01-01")])
    assert _value(layer, tiny_db, "cancelled_subscribers", PERIOD) == 1       # still one leaver
    assert _value(layer, tiny_db, "subscriber_churn_rate", PERIOD) == pytest.approx(1 / 6)  # was 1/3


def test_the_two_churns_give_different_answers(layer, tiny_db):
    sub = _value(layer, tiny_db, "subscriber_churn_rate", PERIOD)
    rev = _value(layer, tiny_db, "revenue_churn_rate", PERIOD)
    assert sub != pytest.approx(rev)


def test_churn_is_none_when_nobody_was_paying(layer, tiny_db):
    empty = {"period_start": date(2020, 1, 1), "period_end": date(2020, 1, 31)}
    assert _value(layer, tiny_db, "subscriber_churn_rate", empty) is None


# --- 5. On the full generated data, the real freshness table gives plausible numbers ---------

def test_default_scopes_run_on_generated_data(layer, tmp_path):
    path = build_database(Config(n_customers=1500, db_path=tmp_path / "full.duckdb"))
    con = duckdb.connect(str(path), read_only=True)
    freshness = sc.load_freshness(con)
    values = {m.name: sc.compute_metric(con, m, sc.resolve_scope(m, freshness).params)
              for m in layer.metrics}
    assert values["gross_mrr"] > values["mrr_after_fees"] > 0
    assert 0 < values["subscriber_churn_rate"] < 0.3
    assert 0 < values["revenue_churn_rate"] < 0.3
