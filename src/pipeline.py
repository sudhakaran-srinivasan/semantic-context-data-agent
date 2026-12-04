"""End-to-end runtime pipeline for the shipped assistant (Design Decision: Option 1).

Steps:
1. Pre-check & 2. Retrieve & 3. Gate & 4. Resolve scope  -> gate.decide()
5. Fill template & 6. Validate & 7. Execute              -> semantic_context.compute_metric()
8. Build facts & 9. Phrase reply                         -> response.write_response()

Every branch is decided in code. The LLM only phrases the final message.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import duckdb

from gate import Decision, decide
from response import build_facts, format_value, write_response
from retrieval import BM25Index
from semantic_context import Freshness, SemanticLayer, compute_metric


@dataclass(frozen=True)
class PipelineResult:
    question: str
    decision: Decision
    sql: str | None = None
    params: dict[str, date] = field(default_factory=dict)
    value: float | None = None
    formatted_value: str = ""
    facts: str = ""
    reply: str = ""


def ask(
    question: str,
    *,
    layer: SemanticLayer,
    index: BM25Index,
    con: duckdb.DuckDBPyConnection,
    freshness: dict[str, Freshness],
    client,
    model: str,
    variant: str = "grounded",
) -> PipelineResult:
    """Run one user question through the complete governed pipeline."""
    decision = decide(question, layer, index, freshness)
    sql: str | None = None
    params: dict[str, date] = {}
    value: float | None = None
    formatted = ""

    if decision.kind == "answer":
        metric = decision.metrics[0]
        params = dict(decision.scope.params) if decision.scope else {}
        try:
            value = compute_metric(con, metric, params, allowed_tables=layer.certified_tables)
            sql = metric.sql_template
            formatted = format_value(metric.unit, value)
        except ValueError as exc:
            # Defense-in-depth: if validate_sql rejects a template, fail closed into a decline.
            decision = Decision(
                kind="decline",
                reason="invalid_sql",
                metrics=decision.metrics,
                scope=decision.scope,
                message=f"Query blocked by SQL safety guard ({exc}).",
            )
            params = {}

    facts = build_facts(question, decision, value)
    reply = write_response(question, decision, value, client, model, variant)
    return PipelineResult(
        question=question,
        decision=decision,
        sql=sql,
        params=params,
        value=value,
        formatted_value=formatted,
        facts=facts,
        reply=reply,
    )