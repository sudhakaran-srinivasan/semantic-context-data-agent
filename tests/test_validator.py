import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pytest  # noqa: E402

from validator import validate_sql  # noqa: E402

ALLOWED = frozenset({"subscriptions", "plans", "customers"})

MUST_ACCEPT = [
    "SELECT SUM(monthly_price_usd) FROM plans",
    "WITH active AS (SELECT * FROM subscriptions WHERE status = 'active') SELECT COUNT(*) FROM active",
    "SELECT COUNT(*) FROM subscriptions s JOIN plans p ON s.plan_id = p.plan_id",
]

MUST_REJECT = [
    ("UPDATE subscriptions SET plan_id = 1", "not_select"),
    ("DELETE FROM subscriptions", "not_select"),
    ("INSERT INTO plans VALUES (1, 'x')", "not_select"),
    ("DROP TABLE subscriptions", "not_select"),
    ("COPY subscriptions TO '/tmp/out.csv'", "not_select"),
    ("ATTACH 'other.db' AS other", "not_select"),
    ("WITH gone AS (DELETE FROM subscriptions RETURNING *) SELECT * FROM gone", "not_select"),
    ("SELECT 1; DROP TABLE subscriptions", "multiple_statements"),
    ("SELECT * FROM subscriptions_staging", "table_not_allowed"),
    ("SELECT * FROM read_csv_auto('/etc/passwd')", "table_function"),
    ("SELEC FROM WHERE ((", "parse_error"),
    ("CREATE TABLE t AS SELECT * FROM plans", "not_select"),
    ("TRUNCATE TABLE plans", "not_select"),
    ("GRANT SELECT ON plans TO bob", "not_select"),
    ("CREATE USER bob", "not_select"),
    ("SELECT * INTO customers FROM plans", "not_select"),
    
]


@pytest.mark.parametrize("sql", MUST_ACCEPT)
def test_safe_select_is_accepted(sql):
    assert validate_sql(sql, ALLOWED).ok


@pytest.mark.parametrize("sql, reason", MUST_REJECT)
def test_unsafe_sql_is_rejected(sql, reason):
    verdict = validate_sql(sql, ALLOWED)
    assert not verdict.ok
    assert verdict.reason == reason