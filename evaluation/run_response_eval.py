"""Run the response-step cases through the LLM and save the outputs.

Run this on YOUR machine (it needs your OpenRouter key and network access):

    python evaluation/run_response_eval.py                       # default model
    python evaluation/run_response_eval.py --model openai/gpt-4o-mini

The key is read from the OPENROUTER_API_KEY entry in your .env file. It is never printed or saved.
Output: evaluation/results/response_outputs.json (ignored by git).
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "data"))
sys.path.insert(0, str(ROOT / "evaluation"))

import semantic_context as sc  # noqa: E402
from distractors import make_distractors  # noqa: E402
from gate import decide  # noqa: E402
from pipeline import ask  # noqa: E402
from response import PROMPTS, build_facts, format_value, save_results, write_response  # noqa: E402
from retrieval import BM25Index  # noqa: E402
from semantic_context import connect_readonly  # noqa: E402

DEFAULT_MODEL = "openai/gpt-4o-mini"  # pinned so results are reproducible
DEFAULT_DB = ROOT / "data" / "saas.duckdb"
DEFAULT_OUT = ROOT / "evaluation" / "results" / "response_outputs.json"

CASES = [  # (id, question): the decision for each comes from the real gate
    ("C1", "What's our MRR?"),
    ("C2", "How many cancellations in November?"),
    ("C3", "What was our churn?"),
    ("C4", "How many people left last month?"),
    ("C5", "What's our annual revenue?"),
    ("C6", "What was MRR in October?"),
]


def run(client, model: str, db_path: Path) -> list[dict]:
    layer = sc.load_semantic_layer()
    index = BM25Index([*layer.metrics, *make_distractors()])
    rows: list[dict] = []
    with connect_readonly(db_path) as con:
        freshness = sc.load_freshness(con)
        for case_id, question in CASES:
            for variant in PROMPTS:
                res = ask(
                    question,
                    layer=layer, index=index, con=con, freshness=freshness,
                    client=client, model=model, variant=variant,
                )
                rows.append({
                    "id": case_id,
                    "question": question,
                    "variant": variant,
                    "decision_kind": res.decision.kind,
                    "decision_reason": res.decision.reason,
                    "value_text": res.formatted_value,
                    "facts": res.facts,
                    "output": res.reply,
                })
    return rows


def _openrouter_client():
    from dotenv import load_dotenv
    from openai import OpenAI

    load_dotenv(ROOT / ".env")
    key = os.getenv("OPENROUTER_API_KEY")
    if not key:
        sys.exit("OPENROUTER_API_KEY not found. Add it to the .env file in the repo root.")
    return OpenAI(base_url="https://openrouter.ai/api/v1", api_key=key)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    if not args.db.exists():
        sys.exit(f"{args.db} not found. Build it first: python data/generate_data.py")
    rows = run(_openrouter_client(), args.model, args.db)
    save_results(rows, args.out, args.model)
    print(f"Saved {len(rows)} outputs to {args.out}")


if __name__ == "__main__":
    main()
