"""Run a questions CSV through the real gate and compare with the expected behavior.

Usage (from the repo root):
    python evaluation/run_gate_on_csv.py evaluation/team_questions_alvaro.csv evaluation/team_questions_ivan.csv

No database needed: the gate only looks at the question and at data freshness, so a fixed
"fresh through 2026-11-25" stand-in is used, the same as in the gate tests.
"""
import csv
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evaluation"))

import semantic_context as sc  # noqa: E402
from distractors import make_distractors  # noqa: E402
from gate import decide  # noqa: E402
from retrieval import BM25Index  # noqa: E402

FRESH = sc.Freshness(datetime(2026, 11, 26, 6, 0), date(2026, 11, 25))
TABLES = ("customers", "plans", "billing_channels", "subscriptions",
          "subscription_plan_history", "usage_events", "subscriptions_staging")


def expected_of(row: dict) -> str:
    """Alvaro's file labels our layer in `expected_for_our_layer`; the others use `expected_behavior`."""
    return (row.get("expected_for_our_layer") or row.get("expected_behavior") or "?").strip()


def main(paths: list[str]) -> None:
    layer = sc.load_semantic_layer()
    index = BM25Index([*layer.metrics, *make_distractors()])
    freshness = {name: FRESH for name in TABLES}
    for path in paths:
        print(f"== {Path(path).name}")
        matches = total = 0
        for row in csv.DictReader(open(path, encoding="utf-8")):
            decision = decide(row["question"], layer, index, freshness)
            expected = expected_of(row)
            mark = "ok " if decision.kind == expected else "DIFF"
            matches += decision.kind == expected
            total += 1
            names = ",".join(m.name for m in decision.metrics)
            print(f"{mark} {row['id']:4} expected={expected:8} got={decision.kind:8} "
                  f"reason={decision.reason:18} {names}")
        print(f"   {matches}/{total} match\n")


if __name__ == "__main__":
    main(sys.argv[1:])