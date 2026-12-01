"""Rule-based grounding checks for the response step (our traditional, code-scored metric).

Why rules and not BLEU/ROUGE: those measure word overlap with a reference text. Here there is no
single right wording, but there ARE hard facts: the number, the owner, the caveat. So we check those
directly. Each check is a plain yes/no, and a reply passes only if every applicable check passes.

Usage (after run_response_eval.py):
    python evaluation/score_response.py
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_IN = ROOT / "evaluation" / "results" / "response_outputs.json"
DEFAULT_SCORED = ROOT / "evaluation" / "results" / "response_scored.json"
DEFAULT_RUBRIC = ROOT / "evaluation" / "results" / "rubric_sheet.csv"

NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
FIGURE = re.compile(r"\$\s?\d|\d\s?%")  # a money amount or a percentage


def _numbers(text: str) -> set[str]:
    return {m.rstrip(",").replace(",", "") for m in NUMBER.findall(text)}


def _field(facts: str, label: str) -> str:
    match = re.search(rf"^{label}: (.+)$", facts, re.MULTILINE)
    return match.group(1) if match else ""


MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]


def _short_months(text: str) -> str:
    """'November 25' and 'Nov 25' are the same date; compare them in one spelling."""
    for name in MONTHS:
        text = re.sub(rf"\b{name}\b", name[:3], text)
    return text


def _names(owner: str, text: str) -> bool:
    low = text.lower()
    return owner.lower() in low or owner.replace("_", " ").lower() in low


def check_row(row: dict) -> dict[str, bool]:
    """Return {check_name: passed} for the checks that apply to this row's decision kind."""
    kind, facts, output = row["decision_kind"], row["facts"], row["output"]
    checks: dict[str, bool] = {}
    if kind == "answer":
        scope = _field(facts, "Scope")
        as_of = re.search(r"As of ([A-Z][a-z]{2} \d{1,2})|through ([A-Z][a-z]{2} \d{1,2})", scope)
        date_text = next((g for g in as_of.groups() if g), "") if as_of else ""
        checks["exact_value"] = row["value_text"] in output
        checks["owner_named"] = _names(_field(facts, "Owner"), output)
        checks["scope_caveat"] = (date_text in _short_months(output)) and (
            "Partial period" not in scope or "partial" in output.lower())
    elif kind == "clarify":
        owners = re.findall(r"\(owner: ([a-z_]+)\)", facts)
        checks["owner_named"] = bool(owners) and all(_names(o, output) for o in owners)
    elif kind == "confirm":
        checks["asks_confirmation"] = "did you mean" in output.lower()
    if kind != "answer":
        checks["no_figure_stated"] = not FIGURE.search(output)
    checks["no_invented_numbers"] = _numbers(output) <= _numbers(facts)
    return checks


def summarize(rows: list[dict]) -> dict[str, dict[str, int]]:
    """Per prompt variant: how many replies passed every check."""
    totals: dict[str, dict[str, int]] = defaultdict(lambda: {"passed": 0, "total": 0})
    for r in rows:
        totals[r["variant"]]["total"] += 1
        totals[r["variant"]]["passed"] += all(check_row(r).values())
    return dict(totals)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--inp", type=Path, default=DEFAULT_IN)
    parser.add_argument("--scored", type=Path, default=DEFAULT_SCORED)
    parser.add_argument("--rubric", type=Path, default=DEFAULT_RUBRIC)
    args = parser.parse_args()
    data = json.loads(args.inp.read_text())
    rows = data["rows"]
    for r in rows:
        r["checks"] = check_row(r)
        r["passed_all"] = all(r["checks"].values())
    args.scored.parent.mkdir(parents=True, exist_ok=True)
    args.scored.write_text(json.dumps({**data, "rows": rows}, indent=2))

    print(f"model: {data['model']}  temperature: {data['temperature']}\n")
    for r in rows:
        bad = [k for k, ok in r["checks"].items() if not ok]
        print(f"{r['id']} {r['variant']:<9} {'PASS' if not bad else 'FAIL ' + ', '.join(bad)}")
    print()
    for variant, s in summarize(rows).items():
        print(f"{variant}: {s['passed']}/{s['total']} replies passed every check")

    # Blind sheet: shuffled, variant hidden, so you cannot favour the prompt you wrote. Key kept apart.
    key_path = args.rubric.with_name("rubric_key.csv")
    args.rubric.parent.mkdir(parents=True, exist_ok=True)
    order = list(range(len(rows)))
    random.Random(42).shuffle(order)
    with args.rubric.open("w", newline="") as f, key_path.open("w", newline="") as k:
        w, key = csv.writer(f), csv.writer(k)
        w.writerow(["row_id", "question", "output", "clarity_1to5", "helpfulness_1to5", "concision_1to5", "comment"])
        key.writerow(["row_id", "id", "variant"])
        for n, i in enumerate(order, 1):
            r = rows[i]
            w.writerow([f"S{n:02d}", r["question"], r["output"], "", "", "", ""])
            key.writerow([f"S{n:02d}", r["id"], r["variant"]])
    print(f"\nWrote {args.scored}, {args.rubric} (blind) and {key_path} (do not open until scored)")


if __name__ == "__main__":
    main()
