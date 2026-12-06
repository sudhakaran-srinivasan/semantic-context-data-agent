# Semantic layer

`metrics.yaml` holds the certified business definitions the assistant must use. The shape follows the Apache Ossie spec (datasets, fields, relationships, metrics, `ai_context`); we call it "Ossie-shaped", not Ossie-compliant. Our own trust and behavior data lives in `nonportable_extensions`.

Each **metric** records: description, `ai_context.synonyms`, optional `ai_context.not_synonyms` (phrases the owner says are NOT this metric), `certified`, `owner`, `period_type` (`point_in_time` or `period`), `default_period`, `source_tables`, `required_filters`, and the certified `sql_template`. Each **dataset** records `certified` and `owner`; uncertified datasets also record a `reason`.

`required_filters` is descriptive: the filters are written into each `sql_template`, and the code does not enforce the list separately. `default_period` is checked when the file loads; the code always defaults to the last full calendar month.

Certified metrics: `gross_mrr`, `mrr_after_fees`, `subscriber_churn_rate`, `revenue_churn_rate`, `cancelled_subscribers`, `arr`. When two metrics share a word ("churn"), both stay and the gate asks which one is meant.

"Today" and freshness are not stored here; they are read from the database's `data_freshness` table at question time. The loader fails loudly on a metric without an owner, so mistakes show at load time, not mid-answer.
