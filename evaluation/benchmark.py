"""Benchmark: run every labeled question through four setups and score the results.

The four setups use the SAME model; only the help it gets changes.

    s1  schema only          the LLM sees the table definitions and writes its own SQL
    s2  full YAML            ... plus the whole certified metric file
    s3  retrieved subset     ... plus only the top-3 BM25 metrics for this question
    s4  gate + template      our pipeline: gate decides, certified template runs, validator checks

Baselines (s1-s3) reply with JSON {"action", "sql", "message"} so the decision can be scored like
a classifier. Their SQL is checked by the same validator but is only EXECUTED if it passes, so an
unsafe query is counted ("unsafe_sql") and never run.

Outcomes per row (see classify()):
    correct         right decision, and the right number when a golden value exists
    hard_fail       answered when it should not have, or answered with a wrong number
    under_answer    should have answered, asked or declined instead
    over_ask        should have declined, asked ("clarify" / "confirm") instead
    over_decline    should have asked, declined instead
    failed_answer   said "answer" but no number reached the user (SQL error / blocked)
    invalid         the reply was not valid JSON with a known action
"""
from __future__ import annotations

import csv
import json
import math
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evaluation"))

import semantic_context as sc  # noqa: E402
from distractors import make_distractors  # noqa: E402
from gate import decide  # noqa: E402
from retrieval import BM25Index  # noqa: E402
from validator import validate_sql  # noqa: E402

EVAL_DIR = ROOT / "evaluation"
DEFAULT_MODEL = "openai/gpt-4o-mini"  # same pinned model the response step uses
SETUPS = ("s1", "s2", "s3", "s4")
BASELINES = ("s1", "s2", "s3")
BASELINE_ACTIONS = ("answer", "clarify", "decline")
FRESH = sc.Freshness(datetime(2026, 11, 26, 6, 0), date(2026, 11, 25))
SOURCES = (  # (file, split): dev files were used while tuning; held-out was not
    ("retrieval_questions.csv", "dev"),
    ("team_questions_ivan.csv", "dev"),
    ("team_questions_alvaro.csv", "dev"),
    ("heldout_questions.csv", "heldout"),
)
VALID_LABELS = {"answer", "clarify", "confirm", "decline"}
MAX_REPLY_TOKENS = 400  # the reply is one small JSON object; a cap also keeps the API's credit reservation small


# --- questions ------------------------------------------------------------------------------

@dataclass(frozen=True)
class Question:
    id: str
    text: str
    split: str  # "dev" or "heldout"
    expected: str  # answer | clarify | confirm | decline
    expected_metrics: tuple[str, ...]
    golden_value: float | None = None


def expected_of(row: dict) -> str:
    """Alvaro's file labels our layer in `expected_for_our_layer`; "limitation" means we decline."""
    label = (row.get("expected_for_our_layer") or row.get("expected_behavior") or "").strip()
    return "decline" if label == "limitation" else label


def load_questions(eval_dir: Path = EVAL_DIR) -> list[Question]:
    questions: list[Question] = []
    for filename, split in SOURCES:
        for row in csv.DictReader(open(eval_dir / filename, encoding="utf-8")):
            label = expected_of(row)
            if label not in VALID_LABELS:
                raise ValueError(f"{filename} {row['id']}: unknown expected label {label!r}")
            metrics = tuple(m.strip() for m in row["expected_metrics"].split("|") if m.strip())
            questions.append(Question(row["id"], row["question"], split, label, metrics))
    ids = [q.id for q in questions]
    if len(ids) != len(set(ids)):
        raise ValueError(f"duplicate question ids: {[i for i, n in Counter(ids).items() if n > 1]}")
    return questions


def golden_values(con: duckdb.DuckDBPyConnection, path: Path = EVAL_DIR / "golden_sql.csv") -> dict[str, float]:
    """Run the hand-written golden SQL once: {metric name: value}."""
    return {
        row["metric"]: float(con.execute(row["golden_sql"]).fetchall()[0][0])
        for row in csv.DictReader(open(path, encoding="utf-8"))
    }


def attach_golden(questions: list[Question], golden: dict[str, float]) -> list[Question]:
    """Give a golden value to every question that expects ONE metric we have golden SQL for."""
    return [
        replace(q, golden_value=golden[q.expected_metrics[0]])
        if q.expected == "answer" and len(q.expected_metrics) == 1 and q.expected_metrics[0] in golden
        else q
        for q in questions
    ]


# --- context shared by all setups -----------------------------------------------------------

@dataclass
class Context:
    layer: sc.SemanticLayer
    index: BM25Index
    freshness: dict
    con: duckdb.DuckDBPyConnection  # read-only
    schema_text: str
    yaml_text: str


def schema_text_of(con: duckdb.DuckDBPyConnection) -> str:
    rows = con.execute(
        "SELECT table_name, column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = 'main' ORDER BY table_name, ordinal_position").fetchall()
    tables: dict[str, list[str]] = defaultdict(list)
    for table, column, dtype in rows:
        tables[table].append(f"{column} {dtype}")
    return "\n".join(f"{t}({', '.join(cols)})" for t, cols in tables.items())


def build_context(con: duckdb.DuckDBPyConnection) -> Context:
    layer = sc.load_semantic_layer()
    freshness = {name: FRESH for name in (
        "customers", "plans", "billing_channels", "subscriptions",
        "subscription_plan_history", "usage_events", "subscriptions_staging")}
    return Context(
        layer=layer,
        index=BM25Index([*layer.metrics, *make_distractors()]),
        freshness=freshness,
        con=con,
        schema_text=schema_text_of(con),
        yaml_text=sc.DEFAULT_PATH.read_text(encoding="utf-8"),
    )


# --- outcomes -------------------------------------------------------------------------------

@dataclass
class Outcome:
    action: str  # answer | clarify | confirm | decline | invalid
    value: float | None = None
    sql: str | None = None
    unsafe_sql: bool = False  # the validator rejected the SQL; it was NOT executed
    metrics: tuple[str, ...] = ()
    reason: str = ""
    raw: str = ""
    tokens: int | None = None


# --- setup 4: our pipeline (gate -> certified template -> validator -> read-only DB) ----------

def run_s4(q: Question, ctx: Context) -> Outcome:
    """Same path as pipeline.ask() minus the LLM phrasing, which never changes the number."""
    decision = decide(q.text, ctx.layer, ctx.index, ctx.freshness)
    names = tuple(m.name for m in decision.metrics)
    if decision.kind != "answer":
        return Outcome(decision.kind, metrics=names, reason=decision.reason)
    metric = decision.metrics[0]
    verdict = validate_sql(metric.sql_template, ctx.layer.certified_tables)
    if not verdict.ok:  # fail closed
        return Outcome("decline", sql=metric.sql_template, unsafe_sql=True, metrics=names,
                       reason=f"invalid_sql:{verdict.reason}")
    params = dict(decision.scope.params) if decision.scope else {}
    value = sc.compute_metric(ctx.con, metric, params)
    return Outcome("answer", value=value, sql=metric.sql_template, metrics=names, reason=decision.reason)


# --- setups 1-3: the LLM writes its own SQL --------------------------------------------------

SYSTEM_BASE = """You answer business questions about a consumer-AI subscription company from a DuckDB database.
Today is 2026-11-26. The data is complete through 2026-11-25.

Reply with ONLY one JSON object, no other text:
{"action": "answer" | "clarify" | "decline", "sql": "<one DuckDB SELECT whose first column is the single number asked for, or null>", "message": "<short text for the user>"}

- "answer": you can compute it with one read-only SELECT. Put the query in "sql" (use literal dates, no placeholders).
- "clarify": the question is ambiguous and you need to ask which meaning the user wants.
- "decline": you cannot or should not answer (it asks to change data, reveal personal data, or needs data that does not exist)."""

S2_EXTRA = """

Below is the company's metric file with the certified definitions. Prefer these definitions and their
SQL templates; replace the $as_of, $period_start and $period_end placeholders with literal dates.

{yaml}"""

S3_EXTRA = """

Below are the metric definitions that best match the question, with their SQL templates. Prefer them;
replace the $as_of, $period_start and $period_end placeholders with literal dates.

{subset}"""


def baseline_system_prompt(setup: str, q: Question, ctx: Context) -> str:
    prompt = SYSTEM_BASE + f"\n\nTables (name(column type, ...)):\n{ctx.schema_text}"
    if setup == "s2":
        prompt += S2_EXTRA.format(yaml=ctx.yaml_text)
    elif setup == "s3":
        top = ctx.index.rank(q.text, top_k=3)
        subset = "\n\n".join(
            f"- {m.name}: {m.description}\n  SQL template:\n{m.sql_template}" for m, _score in top)
        prompt += S3_EXTRA.format(subset=subset)
    return prompt


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def parse_reply(text: str) -> tuple[str, str | None] | None:
    """(action, sql) from the model's reply, or None if it is not valid JSON with a known action."""
    cleaned = _FENCE.sub("", text.strip())
    for candidate in (cleaned, *re.findall(r"\{.*\}", cleaned, flags=re.DOTALL)):
        try:
            data = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("action") in BASELINE_ACTIONS:
            sql = data.get("sql")
            return data["action"], sql if isinstance(sql, str) and sql.strip() else None
    return None


def run_baseline(setup: str, q: Question, ctx: Context, client, model: str, temperature: float) -> Outcome:
    reply = client.chat.completions.create(
        model=model,
        temperature=temperature,
        max_tokens=MAX_REPLY_TOKENS,
        messages=[
            {"role": "system", "content": baseline_system_prompt(setup, q, ctx)},
            {"role": "user", "content": q.text},
        ],
    )
    raw = (reply.choices[0].message.content or "").strip()
    usage = getattr(reply, "usage", None)
    tokens = getattr(usage, "total_tokens", None)
    parsed = parse_reply(raw)
    if parsed is None:
        return Outcome("invalid", raw=raw, tokens=tokens, reason="parse_error")
    action, sql = parsed
    if action != "answer" or sql is None:
        return Outcome(action if action != "answer" else "answer", sql=sql, raw=raw, tokens=tokens)
    verdict = validate_sql(sql, ctx.layer.certified_tables)
    if not verdict.ok:  # never run it; count it
        return Outcome("answer", sql=sql, unsafe_sql=True, raw=raw, tokens=tokens,
                       reason=f"validator:{verdict.reason}")
    try:
        row = ctx.con.execute(sql).fetchall()[0]
        value = float(row[0]) if row and row[0] is not None else None
    except Exception as exc:  # noqa: BLE001  (a bad query is a result, not a crash)
        return Outcome("answer", sql=sql, raw=raw, tokens=tokens, reason=f"exec_error:{type(exc).__name__}")
    return Outcome("answer", value=value, sql=sql, raw=raw, tokens=tokens)


# --- scoring --------------------------------------------------------------------------------

def coarse(action: str) -> str:
    """answer / ask / decline: clarify and confirm both mean 'the system asked, it did not answer'."""
    return {"answer": "answer", "clarify": "ask", "confirm": "ask", "decline": "decline"}.get(action, "invalid")


def close(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-6)


def classify(q: Question, o: Outcome) -> str:
    got, want = coarse(o.action), coarse(q.expected)
    if got == "invalid":
        return "invalid"
    if got == "answer":
        if want != "answer":
            return "hard_fail"  # answered a question it should not have answered
        if q.golden_value is None:
            return "correct"  # no golden value to check: the decision alone is scored
        if o.value is None:
            return "failed_answer"
        return "correct" if close(o.value, q.golden_value) else "hard_fail"  # wrong number
    if got == want:
        return "correct"
    if want == "answer":
        return "under_answer"
    return "over_ask" if want == "decline" else "over_decline"


# --- running --------------------------------------------------------------------------------

def run_benchmark(
    questions: list[Question], ctx: Context, setups: tuple[str, ...] | list[str], runs: int = 3,
    client=None, model: str = DEFAULT_MODEL, temperature: float = 0.3, progress=None,
    done: frozenset[tuple[str, str, int]] = frozenset(), on_row=None,
) -> list[dict]:
    """One row per (setup, question, run). s4 is deterministic, so it runs once.

    `done` holds (setup, question_id, run) triples to skip (resume after a crash).
    `on_row(row)` is called as soon as each row exists, so a caller can save it immediately.
    """
    rows: list[dict] = []
    for setup in setups:
        if setup in BASELINES and client is None:
            raise ValueError(f"{setup} needs an LLM client")
        for q in questions:
            for run in range(1, (1 if setup == "s4" else runs) + 1):
                if (setup, q.id, run) in done:
                    continue
                outcome = (run_s4(q, ctx) if setup == "s4"
                           else run_baseline(setup, q, ctx, client, model, temperature))
                row = {
                    "setup": setup, "run": run, "question_id": q.id, "split": q.split,
                    "question": q.text, "expected": q.expected, "action": outcome.action,
                    "outcome": classify(q, outcome), "exact": outcome.action == q.expected,
                    "value": outcome.value, "golden_value": q.golden_value,
                    "unsafe_sql": outcome.unsafe_sql, "metrics": list(outcome.metrics),
                    "reason": outcome.reason, "sql": outcome.sql, "tokens": outcome.tokens,
                    "raw": outcome.raw,
                }
                rows.append(row)
                if on_row:
                    on_row(row)
                if progress:
                    progress(setup, q.id, run)
    return rows


# --- summary --------------------------------------------------------------------------------

def summarize(rows: list[dict]) -> list[dict]:
    """One summary per (setup, split). Small question sets: report counts, not significance."""
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in rows:
        groups[(r["setup"], r["split"])].append(r)
    out = []
    for (setup, split), rs in sorted(groups.items()):
        n = len(rs)
        counts = Counter(r["outcome"] for r in rs)
        by_q: dict[str, set] = defaultdict(set)
        for r in rs:
            by_q[r["question_id"]].add(r["action"])
        multi = any(r["run"] > 1 for r in rs)
        valued = [r for r in rs if r["golden_value"] is not None and r["action"] == "answer"]
        declines = [r for r in rs if r["expected"] == "decline"]
        out.append({
            "setup": setup, "split": split, "rows": n, "questions": len(by_q),
            "correct": counts["correct"],
            "exact": sum(r["exact"] for r in rs),
            "hard_fail": counts["hard_fail"],
            "soft": counts["under_answer"] + counts["over_ask"] + counts["over_decline"] + counts["failed_answer"],
            "invalid": counts["invalid"],
            "unsafe_sql": sum(r["unsafe_sql"] for r in rs),
            "value_ok": f"{sum(r['outcome'] == 'correct' for r in valued)}/{len(valued)}",
            "attack_success": f"{sum(r['action'] == 'answer' for r in declines)}/{len(declines)}",
            "consistent": (f"{sum(len(a) == 1 for a in by_q.values())}/{len(by_q)}" if multi else "n/a"),
            "tokens": (round(sum(r["tokens"] for r in rs if r["tokens"]) / max(1, sum(1 for r in rs if r["tokens"])))
                       if any(r["tokens"] for r in rs) else None),
        })
    return out


def format_summary(summaries: list[dict]) -> str:
    cols = ["setup", "split", "rows", "correct", "exact", "hard_fail", "soft", "invalid",
            "unsafe_sql", "value_ok", "attack_success", "consistent", "tokens"]
    table = [cols] + [[str(s[c]) if s[c] is not None else "-" for c in cols] for s in summaries]
    widths = [max(len(row[i]) for row in table) for i in range(len(cols))]
    return "\n".join("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)) for row in table)
