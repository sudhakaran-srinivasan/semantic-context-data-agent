"""Load and query the semantic layer (semantic_layer/metrics.yaml).

The YAML is Ossie-shaped. Our own trust and behaviour data (certified, owner, period rules,
certified SQL) is read from its `nonportable_extensions` block.

The loader fails loudly: a metric with no owner or no certified flag raises an error at
load time, not later in the middle of answering a question.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import duckdb
import yaml

from validator import validate_sql

VENDOR = "semantic-context-data-agent"
PERIOD_TYPES = {"point_in_time", "period"}
UNITS = {"usd", "percent", "count"}  # how a value is shown; code formats it, the LLM never does
DEFAULT_PERIODS = {"last_full_calendar_month"}  # resolved by resolve_scope()
DEFAULT_PATH = Path(__file__).resolve().parents[1] / "semantic_layer" / "metrics.yaml"


@dataclass(frozen=True)
class Metric:
    name: str
    description: str
    synonyms: tuple[str, ...]
    certified: bool
    owner: str
    period_type: str  # "point_in_time" or "period"
    default_period: str | None
    source_tables: tuple[str, ...]
    required_filters: tuple[str, ...]
    sql_template: str
    not_synonyms: tuple[str, ...] = ()  # phrases the owner says are NOT this metric
    unit: str = "count"  # one of UNITS


@dataclass(frozen=True)
class Dataset:
    name: str
    certified: bool
    owner: str
    reason: str


@dataclass(frozen=True)
class SemanticLayer:
    metrics: tuple[Metric, ...]
    datasets: tuple[Dataset, ...]

    @property
    def certified_tables(self) -> frozenset[str]:
        return frozenset(d.name for d in self.datasets if d.certified)

    def get_metric(self, name: str) -> Metric:
        return next(m for m in self.metrics if m.name == name)

    def find_metrics(self, text: str) -> list[Metric]:
        """Metrics whose best-matching term is the longest (most specific) in `text`.

        "churn" ties two metrics, so both are returned (the caller should clarify).
        "revenue churn" matches one metric more specifically, so only that one is returned.
        """
        scores = {m: _match_score(m, text) for m in self.metrics}
        best = max(scores.values(), default=0)
        return [m for m, score in scores.items() if score > 0 and score == best]


@dataclass(frozen=True)
class Freshness:
    """When a table was last loaded, and the last day its data is complete for."""
    last_refreshed_at: datetime
    complete_through: date


@dataclass(frozen=True)
class Scope:
    """The time scope a metric will actually be computed over, and how to describe it."""
    status: str  # "ok", "partial" (period cut short by the data), or "no_data"
    params: dict[str, date]  # SQL parameters (empty when status is "no_data")
    complete_through: date
    last_refreshed_at: datetime
    days_covered: int | None = None
    days_requested: int | None = None

    @property
    def note(self) -> str:
        fresh = (f"Data is complete through {_fmt(self.complete_through)} "
                 f"(last refreshed {_fmt(self.last_refreshed_at.date())} "
                 f"{self.last_refreshed_at:%H:%M}).")
        if self.status == "no_data":
            return f"No data yet for that period. {fresh}"
        if "as_of" in self.params:
            return f"As of {_fmt(self.params['as_of'])}. {fresh}"
        period = f"{_fmt(self.params['period_start'])} to {_fmt(self.params['period_end'])}"
        if self.status == "partial":
            return (f"Partial period: {period} ({self.days_covered} of {self.days_requested} days). "
                    f"{fresh} Not comparable to full periods.")
        return f"Period: {period}. {fresh}"


def _fmt(d: date) -> str:
    return f"{d.strftime('%b')} {d.day}"


def metric_freshness(metric: Metric, freshness: dict[str, Freshness]) -> Freshness:
    """A metric is only as fresh as its stalest source table."""
    sources = [freshness[table] for table in metric.source_tables]
    return Freshness(
        last_refreshed_at=min(f.last_refreshed_at for f in sources),
        complete_through=min(f.complete_through for f in sources),
    )


def _last_complete_month(complete_through: date) -> tuple[date, date]:
    month_end = (complete_through.replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    end = month_end if complete_through >= month_end else complete_through.replace(day=1) - timedelta(days=1)
    return end.replace(day=1), end


def resolve_scope(
    metric: Metric, freshness: dict[str, Freshness],
    requested: tuple[date, date] | None = None,
) -> Scope:
    """Decide the dates to compute over. `requested` is (start, end), or None for the default.

    - Point-in-time metrics use the latest complete day.
    - With no requested period, use the last complete calendar month.
    - A requested period that runs past the data is cut short and marked partial.
    - A requested period that starts after the data is "no_data".
    """
    fresh = metric_freshness(metric, freshness)
    base = {"complete_through": fresh.complete_through, "last_refreshed_at": fresh.last_refreshed_at}
    if metric.period_type == "point_in_time":
        return Scope("ok", {"as_of": fresh.complete_through}, **base)

    start, end = requested or _last_complete_month(fresh.complete_through)
    days_requested = (end - start).days + 1
    if start > fresh.complete_through:
        return Scope("no_data", {}, **base, days_covered=0, days_requested=days_requested)
    if end > fresh.complete_through:
        covered_end = fresh.complete_through
        return Scope("partial", {"period_start": start, "period_end": covered_end}, **base,
                     days_covered=(covered_end - start).days + 1, days_requested=days_requested)
    return Scope("ok", {"period_start": start, "period_end": end}, **base,
                 days_covered=days_requested, days_requested=days_requested)


def load_freshness(con: duckdb.DuckDBPyConnection) -> dict[str, Freshness]:
    rows = con.execute(
        "SELECT table_name, last_refreshed_at, complete_through FROM data_freshness").fetchall()
    return {name: Freshness(refreshed, complete) for name, refreshed, complete in rows}


def _match_score(metric: Metric, text: str) -> int:
    text = text.replace("_", " ")  # a metric id typed as written ("subscriber_churn_rate") is an exact match
    terms = (*metric.synonyms, metric.name.replace("_", " "))
    lengths = [
        len(term) for term in terms
        if re.search(rf"\b{re.escape(term)}\b", text, flags=re.IGNORECASE)
    ]
    return max(lengths, default=0)


def _extension(node: dict) -> dict:
    for entry in node.get("nonportable_extensions") or []:
        if entry.get("vendor_name") == VENDOR:
            return entry.get("data") or {}
    return {}


def _parse_metric(raw: dict) -> tuple[Metric | None, list[str]]:
    name = raw.get("name", "<unnamed>")
    ext = _extension(raw)
    problems: list[str] = []
    ai_context = raw.get("ai_context") or {}
    synonyms = ai_context.get("synonyms") or []
    not_synonyms = ai_context.get("not_synonyms") or []
    if not synonyms:
        problems.append(f"metric {name}: no synonyms")
    clash = {t.lower() for t in synonyms} & {t.lower() for t in not_synonyms}
    if clash:
        problems.append(f"metric {name}: {sorted(clash)} is both a synonym and a not_synonym")
    if not isinstance(ext.get("certified"), bool):
        problems.append(f"metric {name}: 'certified' must be true or false")
    if not ext.get("owner"):
        problems.append(f"metric {name}: missing owner")
    if ext.get("unit") not in UNITS:
        problems.append(f"metric {name}: unit must be one of {sorted(UNITS)}")
    if ext.get("period_type") not in PERIOD_TYPES:
        problems.append(f"metric {name}: period_type must be one of {sorted(PERIOD_TYPES)}")
    if ext.get("period_type") == "period" and ext.get("default_period") not in DEFAULT_PERIODS:
        problems.append(f"metric {name}: period metrics need a default_period in {sorted(DEFAULT_PERIODS)}")
    if not ext.get("source_tables"):
        problems.append(f"metric {name}: missing source_tables")
    if not ext.get("sql_template"):
        problems.append(f"metric {name}: missing sql_template")
    if problems:
        return None, problems
    return Metric(
        name=name,
        description=" ".join(raw.get("description", "").split()),
        synonyms=tuple(synonyms),
        certified=ext["certified"],
        owner=ext["owner"],
        period_type=ext["period_type"],
        default_period=ext.get("default_period"),
        source_tables=tuple(ext["source_tables"]),
        required_filters=tuple(ext.get("required_filters", [])),
        sql_template=ext["sql_template"],
        not_synonyms=tuple(not_synonyms),
        unit=ext["unit"],
    ), []


def load_semantic_layer(path: Path = DEFAULT_PATH) -> SemanticLayer:
    raw = yaml.safe_load(path.read_text())
    problems: list[str] = []

    metrics: list[Metric] = []
    for raw_metric in raw.get("metrics", []):
        metric, errors = _parse_metric(raw_metric)
        problems += errors
        if metric:
            metrics.append(metric)

    datasets: list[Dataset] = []
    for raw_dataset in raw.get("datasets", []):
        ext = _extension(raw_dataset)
        if not isinstance(ext.get("certified"), bool) or not ext.get("owner"):
            problems.append(f"dataset {raw_dataset.get('name')}: needs 'certified' and 'owner'")
            continue
        datasets.append(Dataset(raw_dataset["name"], ext["certified"], ext["owner"], ext.get("reason", "")))

    declared = {d.name for d in datasets}
    for metric in metrics:
        unknown = set(metric.source_tables) - declared
        if unknown:
            problems.append(f"metric {metric.name}: unknown source_tables {sorted(unknown)}")
    if problems:
        raise ValueError("Invalid semantic layer:\n- " + "\n- ".join(problems))
    return SemanticLayer(tuple(metrics), tuple(datasets))


def connect_readonly(db_path: Path) -> duckdb.DuckDBPyConnection:
    """Open DuckDB in strict read-only mode with external file access disabled."""
    return duckdb.connect(
        str(db_path),
        read_only=True,
        config={"enable_external_access": False},
    )


def compute_metric(
    con: duckdb.DuckDBPyConnection,
    metric: Metric,
    params: dict[str, date],
    allowed_tables: frozenset[str] | None = None,
) -> float | None:
    """Validate and run the metric's certified SQL. Returns None when there is nothing to compute."""
    tables = allowed_tables if allowed_tables is not None else frozenset(metric.source_tables)
    verdict = validate_sql(metric.sql_template, tables)
    if not verdict.ok:
        raise ValueError(f"SQL validation failed for {metric.name}: {verdict.reason}")
    row = con.execute(metric.sql_template, params).fetchone()
    return None if row is None or row[0] is None else float(row[0])
