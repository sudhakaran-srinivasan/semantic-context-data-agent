"""Tests for the synthetic data generator.

Definition of done for Step 1: every test here passes.
Run:  python -m pytest tests/test_generate_data.py -v
"""
from __future__ import annotations

import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "data"))
from generate_data import (  # noqa: E402
    DATA_COMPLETE_THROUGH, FRESHNESS_TABLES, REFRESHED_AT, TEST_ACCOUNT_ID_START, Config, build_database,
)

N = 1500


def _connect(tmp_path: Path, name: str, seed: int = 42) -> duckdb.DuckDBPyConnection:
    path = build_database(Config(seed=seed, n_customers=N, db_path=tmp_path / name))
    return duckdb.connect(str(path), read_only=True)


@pytest.fixture(scope="module")
def con(tmp_path_factory: pytest.TempPathFactory):
    connection = _connect(tmp_path_factory.mktemp("db"), "a.duckdb")
    yield connection
    connection.close()


def _fingerprint(con: duckdb.DuckDBPyConnection) -> list:
    return [
        con.execute("SELECT * FROM subscriptions ORDER BY subscription_id").fetchall(),
        con.execute("SELECT COUNT(*), SUM(prompts_sent) FROM usage_events").fetchone(),
    ]


def test_same_seed_gives_identical_data(con, tmp_path):
    other = _connect(tmp_path, "b.duckdb", seed=42)
    assert _fingerprint(con) == _fingerprint(other)


def test_different_seed_gives_different_data(con, tmp_path):
    other = _connect(tmp_path, "c.duckdb", seed=7)
    assert _fingerprint(con) != _fingerprint(other)


def test_row_counts_are_sane(con):
    assert con.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == N
    subs = con.execute("SELECT COUNT(*) FROM subscriptions").fetchone()[0]
    assert 0.2 * N < subs < 0.5 * N
    assert con.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0] > 0


def test_no_orphan_keys(con):
    orphan_customers = con.execute(
        "SELECT COUNT(*) FROM subscriptions s LEFT JOIN customers c USING (customer_id) "
        "WHERE c.customer_id IS NULL").fetchone()[0]
    orphan_plans = con.execute(
        "SELECT COUNT(*) FROM subscription_plan_history h LEFT JOIN plans p USING (plan_id) "
        "WHERE p.plan_id IS NULL").fetchone()[0]
    orphan_history = con.execute(
        "SELECT COUNT(*) FROM subscription_plan_history h LEFT JOIN subscriptions s "
        "USING (subscription_id) WHERE s.subscription_id IS NULL").fetchone()[0]
    assert orphan_customers == 0 and orphan_plans == 0 and orphan_history == 0


def test_dates_are_consistent(con):
    bad = con.execute(
        "SELECT COUNT(*) FROM subscriptions WHERE end_date <= start_date "
        "OR trial_end_date <= start_date OR end_date < trial_end_date "
        "OR end_date > ?", [DATA_COMPLETE_THROUGH]).fetchone()[0]
    assert bad == 0


def test_staging_table_has_deliberate_problems(con):
    test_accounts = con.execute(
        "SELECT COUNT(*) FROM subscriptions_staging WHERE customer_id >= ?",
        [TEST_ACCOUNT_ID_START]).fetchone()[0]
    duplicates = con.execute(
        "SELECT COUNT(*) FROM (SELECT subscription_id FROM subscriptions_staging "
        "GROUP BY 1 HAVING COUNT(*) > 1)").fetchone()[0]
    assert test_accounts > 0 and duplicates > 0


def test_naive_active_count_overstates_paying_count(con):
    """The trial trap: 'not cancelled' is not the same as 'paying'."""
    naive, paying = con.execute(
        """
        SELECT
            COUNT(*) FILTER (WHERE end_date IS NULL),
            COUNT(*) FILTER (WHERE end_date IS NULL
                             AND COALESCE(trial_end_date, start_date) <= ?)
        FROM subscriptions""", [DATA_COMPLETE_THROUGH]).fetchone()
    assert naive > paying > 0


def test_plan_history_is_one_unbroken_timeline_per_subscription(con):
    """Each subscription's plan periods must start at its start, touch end-to-end, finish at its end."""
    gaps = con.execute(
        """
        SELECT COUNT(*) FROM (
            SELECT effective_start,
                   LAG(effective_end) OVER (PARTITION BY subscription_id ORDER BY effective_start) AS prev_end,
                   ROW_NUMBER() OVER (PARTITION BY subscription_id ORDER BY effective_start) AS rn
            FROM subscription_plan_history)
        WHERE rn > 1 AND effective_start <> prev_end""").fetchone()[0]
    bad_first = con.execute(
        """
        SELECT COUNT(*) FROM subscriptions s
        JOIN (SELECT subscription_id, MIN(effective_start) AS first_start
              FROM subscription_plan_history GROUP BY 1) h USING (subscription_id)
        WHERE h.first_start <> s.start_date""").fetchone()[0]
    # ROW_NUMBER, not ARG_MAX: ARG_MAX skips NULLs, and an active subscription's last end is NULL.
    bad_last = con.execute(
        """
        WITH ranked AS (
            SELECT subscription_id, effective_end,
                   ROW_NUMBER() OVER (PARTITION BY subscription_id
                                      ORDER BY effective_start DESC) AS rn
            FROM subscription_plan_history)
        SELECT COUNT(*) FROM subscriptions s JOIN ranked r USING (subscription_id)
        WHERE r.rn = 1 AND r.effective_end IS DISTINCT FROM s.end_date""").fetchone()[0]
    assert gaps == 0 and bad_first == 0 and bad_last == 0


def test_every_subscription_has_history(con):
    missing = con.execute(
        "SELECT COUNT(*) FROM subscriptions s LEFT JOIN subscription_plan_history h "
        "USING (subscription_id) WHERE h.subscription_id IS NULL").fetchone()[0]
    assert missing == 0


def test_upgrades_and_downgrades_both_exist(con):
    """Downgrades are what make revenue churn differ from subscriber churn."""
    upgrades, downgrades = con.execute(
        """
        WITH h AS (
            SELECT p.monthly_price_usd AS price,
                   LAG(p.monthly_price_usd) OVER (
                       PARTITION BY subscription_id ORDER BY effective_start) AS prev_price
            FROM subscription_plan_history sh JOIN plans p USING (plan_id))
        SELECT COUNT(*) FILTER (WHERE price > prev_price),
               COUNT(*) FILTER (WHERE price < prev_price) FROM h""").fetchone()
    assert upgrades > 0 and downgrades > 0


def test_freshness_table_has_one_row_per_data_table(con):
    rows = con.execute("SELECT table_name, last_refreshed_at, complete_through FROM data_freshness").fetchall()
    assert {r[0] for r in rows} == set(FRESHNESS_TABLES)
    assert all(r[1] == REFRESHED_AT and r[2] == DATA_COMPLETE_THROUGH for r in rows)
    assert all(r[1].date() > r[2] for r in rows)  # refreshed after the day it covers


def test_no_data_exists_after_the_complete_through_date(con):
    latest = con.execute(
        """
        SELECT GREATEST(
            (SELECT MAX(signup_date) FROM customers),
            (SELECT MAX(start_date) FROM subscriptions),
            (SELECT MAX(usage_date) FROM usage_events))""").fetchone()[0]
    assert latest <= DATA_COMPLETE_THROUGH
