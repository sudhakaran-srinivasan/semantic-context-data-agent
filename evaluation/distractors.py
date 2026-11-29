"""Distractor metrics for the retrieval experiment.

Retrieval looks easy with 6 metrics and hard with 100+. These fake metrics are the haystack.
They are never computed (their SQL is a stub); they only need names, descriptions and
synonyms to be searchable. Two kinds:

* NEAR_MISSES: hand-written look-alikes that share words with real metrics, so retrieval
  must pick the right one, not just any one that mentions subscribers or revenue.
* generated: segment x measure combinations (e.g. "pro_active_users"), deterministic.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from semantic_context import Metric  # noqa: E402

# (name, description, synonyms, owner)
NEAR_MISSES: list[tuple[str, str, tuple[str, ...], str]] = [
    ("trial_cancellations", "Free-trial users who left during the trial, before ever paying.",
     ("trial dropouts", "trial cancels"), "growth"),
    ("revenue_per_subscriber", "Average monthly price paid per paying subscriber.",
     ("ARPU", "average revenue per subscriber"), "finance"),
    ("app_store_refunds", "Refunds issued to subscribers through the app store.",
     ("app store refunds", "refund volume"), "finance"),
    ("app_store_fees_paid", "Total fees paid to the app store in the period.",
     ("app store fees", "store commission"), "finance"),
    ("mrr_forecast", "Forecast of next month's MRR from current subscribers and trends.",
     ("MRR forecast", "projected MRR"), "finance"),
    ("paying_subscribers", "Number of subscribers paying on a given date.",
     ("paying subscribers", "subscriber count", "number of subscribers"), "customer_success"),
    ("new_mrr", "MRR added by subscribers who started paying during the period.",
     ("new MRR", "new recurring revenue"), "finance"),
    ("expansion_mrr", "MRR added by existing subscribers who upgraded plans.",
     ("expansion MRR", "upgrade revenue"), "finance"),
    ("reactivated_subscribers", "Previously cancelled subscribers who resubscribed.",
     ("resubscriptions", "win-backs"), "customer_success"),
    ("subscriber_retention_rate", "Share of subscribers paying at period start still paying at its end.",
     ("retention", "retention rate"), "customer_success"),
    ("downgrade_count", "Subscribers who moved to a cheaper plan during the period.",
     ("downgrades", "plan downgrades"), "customer_success"),
]

SEGMENTS = {  # name part -> label used in text
    "plus": "Plus", "pro": "Pro", "free": "free-plan", "web": "web-billed",
    "app_store": "app-store-billed", "us": "US", "india": "India", "uk": "UK",
    "germany": "German", "brazil": "Brazilian", "japan": "Japanese",
}
MEASURES = {  # name part -> (description template, synonym template)
    "active_users": ("Distinct {s} users who sent at least one prompt in the period.", "{s} active users"),
    "new_signups": ("New {s} accounts created in the period.", "{s} signups"),
    "prompts_sent": ("Total prompts sent by {s} users in the period.", "{s} prompt volume"),
    "avg_prompts_per_user": ("Average prompts per active {s} user.", "{s} prompts per user"),
    "trial_starts": ("Free trials started by {s} customers.", "{s} trial starts"),
    "refund_count": ("Refunds issued to {s} customers.", "{s} refunds"),
    "support_tickets": ("Support tickets opened by {s} customers.", "{s} support tickets"),
    "paid_conversion_rate": ("Share of {s} trials that became paying.", "{s} trial conversion"),
    "referral_signups": ("{s} accounts that signed up through a referral.", "{s} referral signups"),
}


def _stub(name: str, description: str, synonyms: tuple[str, ...], owner: str) -> Metric:
    return Metric(
        name=name, description=description, synonyms=synonyms, certified=True, owner=owner,
        period_type="period", default_period="last_full_calendar_month",
        source_tables=(), required_filters=(), sql_template="SELECT NULL AS value  -- stub",
    )


def make_distractors() -> list[Metric]:
    near = [_stub(*row) for row in NEAR_MISSES]
    generated = [
        _stub(f"{seg}_{measure}", desc.format(s=label), (syn.format(s=label),), "product_analytics")
        for seg, label in SEGMENTS.items()
        for measure, (desc, syn) in MEASURES.items()
    ]
    return near + generated
