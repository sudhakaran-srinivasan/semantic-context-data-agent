"""Generate the synthetic consumer-AI subscription database (DuckDB).

Fully synthetic and deterministic: the same seed always produces the same data.
No real customer, employer or company data is involved.

Usage:
    python data/generate_data.py                # writes data/saas.duckdb
    python data/generate_data.py --seed 7 --customers 2000
"""
from __future__ import annotations

import argparse
import math
import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import duckdb
import pandas as pd

# --- The fake company's world ------------------------------------------------
TODAY = date(2026, 11, 26)  # "today" inside the fake company
DATA_COMPLETE_THROUGH = TODAY - timedelta(days=1)  # the nightly load finishes with yesterday
REFRESHED_AT = datetime(2026, 11, 26, 6, 0)  # when this morning's load finished
START_DATE = date(2025, 1, 1)  # first possible signup
TRIAL_DAYS = 7
TEST_ACCOUNT_ID_START = 900_001  # staging-only fake accounts

PLANS = [  # (plan_id, plan_name, monthly_price_usd)
    (1, "free", 0.0),
    (2, "plus", 20.0),
    (3, "pro", 100.0),
]
BILLING_CHANNELS = [("web", 0.03), ("app_store", 0.15)]  # (channel, fee_rate)
COUNTRIES = ["US", "IN", "GB", "DE", "BR", "JP"]
COUNTRY_WEIGHTS = [40, 20, 10, 10, 10, 10]
ACQUISITION_CHANNELS = ["organic", "paid_search", "social", "referral"]

# Behaviour knobs (kept as named constants, not magic numbers in the code)
SUBSCRIBE_RATE = 0.35  # share of customers who ever subscribe
TRIAL_RATE = 0.60  # share of subscriptions that begin with a free trial
TRIAL_CONVERSION_RATE = 0.55  # share of trials that become paid
MONTHLY_CHURN_RATE = 0.06  # chance a paying subscriber cancels each month
PRO_SHARE = 0.20
UPGRADE_RATE = 0.03  # monthly chance a Plus subscriber moves to Pro
DOWNGRADE_RATE = 0.02  # monthly chance a Pro subscriber moves to Plus
PLAN_PLUS, PLAN_PRO = 2, 3
APP_STORE_SHARE = 0.35
ACTIVE_DAY_RATE_FREE = 0.06  # share of days a free user is active
ACTIVE_DAY_RATE_PAID = 0.25


FRESHNESS_TABLES = [
    "customers", "plans", "billing_channels", "subscriptions",
    "subscription_plan_history", "usage_events", "subscriptions_staging",
]


@dataclass(frozen=True)
class Config:
    seed: int = 42
    n_customers: int = 5000
    db_path: Path = Path("data/saas.duckdb")


DDL = """
CREATE TABLE plans (
    plan_id INTEGER PRIMARY KEY, plan_name VARCHAR, monthly_price_usd DOUBLE);
CREATE TABLE billing_channels (
    channel VARCHAR PRIMARY KEY, fee_rate DOUBLE);
CREATE TABLE customers (
    customer_id INTEGER PRIMARY KEY, signup_date DATE,
    country VARCHAR, acquisition_channel VARCHAR);
CREATE TABLE subscriptions (
    subscription_id INTEGER PRIMARY KEY, customer_id INTEGER,
    start_date DATE, trial_end_date DATE, end_date DATE, billing_channel VARCHAR);
CREATE TABLE subscription_plan_history (
    subscription_id INTEGER, plan_id INTEGER,
    effective_start DATE, effective_end DATE);
CREATE TABLE usage_events (
    customer_id INTEGER, usage_date DATE, prompts_sent INTEGER);
CREATE TABLE data_freshness (
    table_name VARCHAR PRIMARY KEY, last_refreshed_at TIMESTAMP, complete_through DATE);
CREATE TABLE subscriptions_staging (
    subscription_id INTEGER, customer_id INTEGER, plan_id INTEGER,
    start_date DATE, trial_end_date DATE, end_date DATE, billing_channel VARCHAR);
"""


def _random_date(rng: random.Random, low: date, high: date) -> date:
    return low + timedelta(days=rng.randint(0, (high - low).days))


def make_customers(rng: random.Random, n: int) -> list[tuple]:
    return [
        (
            customer_id,
            _random_date(rng, START_DATE, DATA_COMPLETE_THROUGH),
            rng.choices(COUNTRIES, COUNTRY_WEIGHTS)[0],
            rng.choice(ACQUISITION_CHANNELS),
        )
        for customer_id in range(1, n + 1)
    ]


def _plan_history(
    rng: random.Random, subscription_id: int, first_plan: int,
    start: date, paid_start: date, end: date | None,
) -> list[tuple]:
    """Plan timeline for one subscription: contiguous periods, last one ends at `end`.

    Every 30 days after paying begins, the subscriber may switch plan
    (Plus -> Pro is an upgrade, Pro -> Plus is a downgrade).
    """
    horizon = end or DATA_COMPLETE_THROUGH
    rows: list[tuple] = []
    plan, segment_start = first_plan, start
    checkpoint = paid_start + timedelta(days=30)
    while checkpoint < horizon:
        switch_rate = UPGRADE_RATE if plan == PLAN_PLUS else DOWNGRADE_RATE
        if rng.random() < switch_rate:
            rows.append((subscription_id, plan, segment_start, checkpoint))
            plan = PLAN_PRO if plan == PLAN_PLUS else PLAN_PLUS
            segment_start = checkpoint
        checkpoint += timedelta(days=30)
    rows.append((subscription_id, plan, segment_start, end))
    return rows


def _build_subscription(
    rng: random.Random, subscription_id: int, customer_id: int, start: date,
    force_trial_in_progress: bool = False,
) -> tuple[tuple, list[tuple]]:
    """One subscription row plus its plan history. end_date None means still active."""
    first_plan = PLAN_PRO if rng.random() < PRO_SHARE else PLAN_PLUS
    channel = "app_store" if rng.random() < APP_STORE_SHARE else "web"
    has_trial = force_trial_in_progress or rng.random() < TRIAL_RATE
    trial_end = start + timedelta(days=TRIAL_DAYS) if has_trial else None
    paid_start = trial_end or start

    if has_trial and not force_trial_in_progress and rng.random() > TRIAL_CONVERSION_RATE:
        end = trial_end  # trial never converted
    else:
        # months until cancel ~ geometric distribution
        months = 1 + int(math.log(1 - rng.random()) / math.log(1 - MONTHLY_CHURN_RATE))
        end = paid_start + timedelta(days=30 * months)
    if end is not None and end > DATA_COMPLETE_THROUGH:
        end = None  # still active as of "today"
    subscription = (subscription_id, customer_id, start, trial_end, end, channel)
    return subscription, _plan_history(rng, subscription_id, first_plan, start, paid_start, end)


def make_subscriptions(
    rng: random.Random, customers: list[tuple]
) -> tuple[list[tuple], list[tuple]]:
    """Returns (subscriptions, plan_history)."""
    subs: list[tuple] = []
    history: list[tuple] = []
    subscribed: set[int] = set()
    for customer_id, signup, *_ in customers:
        if rng.random() >= SUBSCRIBE_RATE:
            continue
        start = signup + timedelta(days=rng.randint(0, 45))
        if start > DATA_COMPLETE_THROUGH:
            continue
        sub, plan_rows = _build_subscription(rng, len(subs) + 1, customer_id, start)
        subs.append(sub)
        history += plan_rows
        subscribed.add(customer_id)

    # Plant trials that are in progress "today", so the trial trap always exists.
    recent = [
        c for c in customers
        if c[0] not in subscribed and c[1] >= DATA_COMPLETE_THROUGH - timedelta(days=60)
    ]
    n_planted = min(len(recent), max(10, len(customers) // 100))
    for customer_id, *_ in rng.sample(recent, n_planted):
        start = DATA_COMPLETE_THROUGH - timedelta(days=rng.randint(0, TRIAL_DAYS - 1))
        sub, plan_rows = _build_subscription(rng, len(subs) + 1, customer_id, start, True)
        subs.append(sub)
        history += plan_rows
    return subs, history


def make_usage(
    rng: random.Random, customers: list[tuple], subscriptions: list[tuple]
) -> list[tuple]:
    paying_ids = {s[1] for s in subscriptions}
    rows: list[tuple] = []
    for customer_id, signup, *_ in customers:
        rate = ACTIVE_DAY_RATE_PAID if customer_id in paying_ids else ACTIVE_DAY_RATE_FREE
        n_days = (DATA_COMPLETE_THROUGH - signup).days + 1
        for offset in sorted(rng.sample(range(n_days), int(n_days * rate))):
            top = 60 if customer_id in paying_ids else 15
            rows.append((customer_id, signup + timedelta(days=offset), rng.randint(1, top)))
    return rows


def make_staging(
    rng: random.Random, subscriptions: list[tuple], history: list[tuple]
) -> list[tuple]:
    """Uncertified, flat landing table with deliberate problems: duplicates and test accounts.

    It keeps one plan_id per row (the first plan) the way a raw export would, with no history.
    """
    first_plan: dict[int, int] = {}
    for subscription_id, plan_id, *_ in history:
        first_plan.setdefault(subscription_id, plan_id)
    flat = [
        (sid, cid, first_plan[sid], start, trial_end, end, channel)
        for sid, cid, start, trial_end, end, channel in subscriptions
    ]
    staging = list(flat)
    staging += rng.sample(flat, max(1, len(flat) // 30))  # duplicates
    for i in range(40):  # fake test accounts on the priciest plan
        start = _random_date(rng, START_DATE, DATA_COMPLETE_THROUGH)
        staging.append(
            (len(subscriptions) + 1000 + i, TEST_ACCOUNT_ID_START + i, PLAN_PRO, start, None, None, "web")
        )
    return staging


def _bulk_insert(con: duckdb.DuckDBPyConnection, table: str, rows: list[tuple]) -> None:
    """Insert all rows in one vectorised statement (executemany is ~100x slower)."""
    frame = pd.DataFrame(rows)  # noqa: F841  (DuckDB reads it by variable name)
    con.execute(f"INSERT INTO {table} SELECT * FROM frame")


def build_database(config: Config) -> Path:
    """Build the whole database from scratch. Same seed -> identical data."""
    rng = random.Random(config.seed)  # own generator: no shared global state
    customers = make_customers(rng, config.n_customers)
    subscriptions, history = make_subscriptions(rng, customers)
    usage = make_usage(rng, customers, subscriptions)
    staging = make_staging(rng, subscriptions, history)

    config.db_path.parent.mkdir(parents=True, exist_ok=True)
    config.db_path.unlink(missing_ok=True)  # idempotent rebuild
    con = duckdb.connect(str(config.db_path))
    try:
        con.execute(DDL)
        _bulk_insert(con, "plans", PLANS)
        _bulk_insert(con, "billing_channels", BILLING_CHANNELS)
        _bulk_insert(con, "customers", customers)
        _bulk_insert(con, "subscriptions", subscriptions)
        _bulk_insert(con, "subscription_plan_history", history)
        _bulk_insert(con, "usage_events", usage)
        _bulk_insert(con, "subscriptions_staging", staging)
        _bulk_insert(con, "data_freshness",
                     [(t, REFRESHED_AT, DATA_COMPLETE_THROUGH) for t in FRESHNESS_TABLES])
    finally:
        con.close()
    return config.db_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=int, default=Config.seed)
    parser.add_argument("--customers", type=int, default=Config.n_customers)
    parser.add_argument("--out", type=Path, default=Config.db_path)
    args = parser.parse_args()
    path = build_database(Config(args.seed, args.customers, args.out))
    con = duckdb.connect(str(path), read_only=True)
    for (table,) in con.execute("SHOW TABLES").fetchall():
        print(f"{table:24s}{con.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]:>10,}")
    con.close()


if __name__ == "__main__":
    main()
