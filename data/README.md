# Sample data

A fully synthetic DuckDB database for a fictional consumer AI subscription company (free, Plus and Pro plans). It is built by a seeded script, so everyone gets identical data and expected answers stay stable. The generated `.duckdb` file is not committed.

```
python data/generate_data.py                    # writes data/saas.duckdb (seed 42, 5,000 customers)
python data/generate_data.py --seed 7 --customers 2000
```

## Tables

| Table | One row per | Notes |
|---|---|---|
| `customers` | person who signed up | free or paid |
| `plans`, `billing_channels` | plan / payment channel | list price; fee rate (web 3%, app store 15%) |
| `subscriptions` | subscription | unique on `subscription_id`; no plan column (see history) |
| `subscription_plan_history` | plan period | tracks upgrades and downgrades over time |
| `usage_events` | customer per active day | prompts sent |
| `data_freshness` | table | `last_refreshed_at` and `complete_through`, read at question time |
| `subscriptions_staging` | raw landing row | **uncertified**: deliberate duplicates and fake test accounts |

## Deliberate traps

- **Trial trap:** a customer in a free trial has a NULL `end_date` but is not paying. Paying starts at `COALESCE(trial_end_date, start_date)`.
- **Staging table:** duplicates and test accounts; metrics must never use it.
- **Gross vs after-fees MRR:** two different numbers, kept as separate metrics.
- **Two "churn" metrics:** subscriber churn (people) and revenue churn (dollars) share the word "churn".
- **Freshness:** "today" is Nov 26, 2026 and data is complete through Nov 25, so a request for November is a partial period.
