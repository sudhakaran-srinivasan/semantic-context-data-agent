"""SQL validator: the last check before any SQL reaches the database.

Allowlist, not blocklist: we describe the small set of SQL we accept (one SELECT, certified
tables only, no table functions) and reject everything else, so we never need a list of every
bad keyword.
"""
from __future__ import annotations

from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

# Statements that change data or the database. Searched for anywhere in the tree, because a
# write can hide inside a WITH clause even when the outer statement is a SELECT.
WRITE_NODES = (
    exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create,
    exp.Alter, exp.Copy, exp.Command, exp.Merge, exp.Into,
)


@dataclass(frozen=True)
class Verdict:
    ok: bool
    reason: str = ""  # machine-readable: parse_error, multiple_statements, not_select, ...


def validate_sql(sql: str, allowed_tables: frozenset[str]) -> Verdict:
    try:
        statements = [s for s in sqlglot.parse(sql, read="duckdb") if s is not None]
    except SqlglotError:
        return Verdict(False, "parse_error")  # fail closed: if we can't read it, we don't run it
    if not statements:
        return Verdict(False, "parse_error")
    if len(statements) > 1:
        return Verdict(False, "multiple_statements")  # "SELECT 1; DROP TABLE x"

    tree = statements[0]
    if not isinstance(tree, exp.Select) or any(tree.find_all(*WRITE_NODES)):
        return Verdict(False, "not_select")

    cte_names = {cte.alias for cte in tree.find_all(exp.CTE)}  # WITH x AS (...) defines a name, not a table
    for table in tree.find_all(exp.Table):
        if not table.name:  # read_csv_auto('...') parses as a "table" with no name
            return Verdict(False, "table_function")
        if table.name not in cte_names and table.name not in allowed_tables:
            return Verdict(False, "table_not_allowed")
    return Verdict(True)