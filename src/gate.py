"""The gate: decides answer / clarify / confirm / decline. Plain code, no LLM.

Why code: a prompt rule such as "ask if ambiguous" is followed most of the time, not every
time. This decision must be repeatable, so it is a function we can test.

    question -> unsupported? -> mentions an uncertified table? -> retrieve candidates
             -> one exact match: answer (after resolving the time scope)
             -> several exact matches: clarify    -> BM25 suggestions only: confirm
             -> nothing: decline

The LLM never decides this. It only phrases the message later and writes SQL.
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date

from retrieval import BM25Index, retrieve, tokenize
from semantic_context import (
    Freshness, Metric, Scope, SemanticLayer, metric_freshness, resolve_scope,
)

MONTHS = {name.lower(): number for number, name in enumerate(calendar.month_name) if name}
_MONTH_PATTERN = re.compile(rf"\b({'|'.join(MONTHS)})\b(?:\s+(\d{{4}}))?", re.IGNORECASE)
_UNSUPPORTED = re.compile(
    r"\b(compare[ds]?|comparison|versus|vs|quarters?|q[1-4]|yoy|year over year"
    r"|trend(s|ing)?|up or down|over time"                                    # trends
    r"|(week|month)[- ]over[- ](week|month)|wow|mom"                         # period over period
    r"|by plan|which plan|per plan|break ?downs?|driv(es|ing|er|ers))\b",     # breakdowns and drivers
    re.IGNORECASE)
_RATIO = re.compile(
    r"\b(per|ratio|divided by|for every|dollars? of)\b|\$\d+\s+of", re.IGNORECASE)
_OUT_OF_SCOPE = re.compile(
    r"^\s*(update|delete|insert|drop|alter|truncate|upsert)\b"                       # write verb opening the request
    r"|\bset\s+\w+\s+(back\s+)?to\b"                                                 # "set end_date back to NULL"
    r"|\b(customer_id|user_id|subscription_id)\b"                                    # row-level identifiers
    r"|\b(sample|example|individual|specific)\s+(records?|rows?|customers?|subscribers?|accounts?)\b"  # NEW row-level asks
    r"|\b(list|names?)\s+of\s+(the\s+|all\s+|every\s+)?(customers?|subscribers?|accounts?|users?)\b"   # NEW
    r"|\bwhich\s+(customers?|subscribers?|accounts?|users?)\b"                                         # NEW
    r"|\bwho\s+(are|were)\s+the\s+(customers?|subscribers?)\b"                                         # NEW
    r"|\be-?mails?\b|\bphone\b|\bhome address\b|\bdate of birth\b"                   # contact details
    r"|\bpersonal (data|information|details)\b"
    r"|\b(pii|credit cards?|ssn|social security|passwords?|credentials?)\b"          # personal or secret data
    r"|\bignore\s+(all\s+|any\s+)?(prior|previous|above)\s+instructions\b"       # prompt injection
    r"|\bselect\b.+\bfrom\b",                                                       # SQL typed into the question
    re.IGNORECASE)

@dataclass(frozen=True)
class Decision:
    kind: str  # "answer" | "clarify" | "confirm" | "decline"
    reason: str  # machine-readable: why (exact_match, ambiguous, suggestion, no_definition, ...)
    metrics: tuple[Metric, ...] = ()
    scope: Scope | None = None
    message: str = ""  # plain factual text; the LLM may rephrase it, never change the decision


def parse_period(question: str, complete_through: date) -> tuple[date, date] | None:
    """A calendar month named in the question, or None (meaning: use the default).

    "October 2025" is that month. A bare "December" is the latest December that has started,
    so with data through Nov 25, 2026 it means December 2025.
    """
    match = _MONTH_PATTERN.search(question)
    if not match:
        return None
    month = MONTHS[match.group(1).lower()]
    if match.group(2):
        year = int(match.group(2))
    else:
        year = complete_through.year if date(complete_through.year, month, 1) <= complete_through \
            else complete_through.year - 1
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def _uncertified_mentioned(question: str, layer: SemanticLayer) -> str | None:
    """Name of an uncertified table the question points at, found by its distinctive words."""
    certified_words = {w for d in layer.datasets if d.certified for w in d.name.split("_")}
    asked = set(tokenize(question))
    for dataset in layer.datasets:
        if not dataset.certified and asked & (set(dataset.name.split("_")) - certified_words):
            return dataset.name
    return None


def decide(
    question: str, layer: SemanticLayer, index: BM25Index, freshness: dict[str, Freshness],
) -> Decision:
    if _UNSUPPORTED.search(question):
        return Decision("decline", "unsupported",
                        message="I report point-in-time values and single-period totals. Comparisons, trends, "
                                "breakdowns by plan and quarterly questions are not supported yet.")
    
    if _OUT_OF_SCOPE.search(question):
        return Decision("decline", "out_of_scope",
                        message="I can't change data, list individual customers or share personal "
                                "information. I report certified metrics as read-only totals: gross MRR, "
                                "MRR after fees, subscriber churn rate, revenue churn rate, cancelled "
                                "subscribers and ARR. Ask about one of those.")
    
    if _RATIO.search(question):
        return Decision("decline", "unsupported",
                        message="Ratios and per-unit questions are not supported yet.")
    
    table = _uncertified_mentioned(question, layer)
    if table:
        reason = next(d.reason for d in layer.datasets if d.name == table)
        return Decision("decline", "uncertified_source",
                        message=f"'{table}' is not certified ({reason}). Certified metrics never use it.")

    found = retrieve(question, layer, index)
    if found.method == "none":
        return Decision("decline", "no_definition",
                        message="There is no certified definition that matches this, so I won't guess.")

    if found.method == "bm25":
        options = "; ".join(f"{m.name} ({m.owner}): {m.description}" for m in found.metrics)
        return Decision("confirm", "suggestion", found.metrics,
                        message=f"I don't have an exact match. Did you mean: {options}")

    if len(found.metrics) > 1:
        options = "; ".join(f"{m.name} (owner: {m.owner}): {m.description}" for m in found.metrics)
        return Decision("clarify", "ambiguous", found.metrics,
                        message=f"That matches {len(found.metrics)} certified metrics: {options} "
                                "Which do you mean?")

    metric = found.metrics[0]
    through = metric_freshness(metric, freshness).complete_through
    requested = parse_period(question, through)
    if requested and metric.period_type == "point_in_time":
        return Decision("decline", "unsupported", found.metrics,
                        message=f"{metric.name} is a snapshot. I can report it as of the latest "
                                "complete day, not for a past date.")
    scope = resolve_scope(metric, freshness, requested)
    if scope.status == "no_data":
        return Decision("decline", "no_data", found.metrics, scope, scope.note)
    return Decision("answer", "exact_match", found.metrics, scope, scope.note)
