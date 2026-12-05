"""Run the benchmark: every labeled question through up to four setups, then print a summary.

Run this on YOUR machine from the repo root. s4 needs no API key (it is the gate, the certified
templates and the validator). s1-s3 call the LLM and need OPENROUTER_API_KEY in your .env.

    python evaluation/run_benchmark.py --setups s4                 # free, deterministic
    python evaluation/run_benchmark.py --setups s1 s2 s3 s4 --runs 3
    python evaluation/run_benchmark.py --setups s1 --limit 3 --runs 1   # tiny smoke test first

The key is read from .env and is never printed or saved.
Output: evaluation/results/benchmark_rows.jsonl (one row per setup x question x run) plus a
summary table on screen and in evaluation/results/benchmark_summary.txt.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evaluation"))

import benchmark as bm  # noqa: E402

DEFAULT_DB = ROOT / "data" / "saas.duckdb"
DEFAULT_OUT = ROOT / "evaluation" / "results" / "benchmark_rows.jsonl"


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
    parser.add_argument("--setups", nargs="+", choices=bm.SETUPS, default=["s4"])
    parser.add_argument("--runs", type=int, default=3, help="runs per question for s1-s3 (s4 always 1)")
    parser.add_argument("--model", default=bm.DEFAULT_MODEL)
    parser.add_argument("--temperature", type=float, default=0.3)
    parser.add_argument("--resume", action="store_true",
                        help="keep the rows already saved in --out and only run what is missing")
    parser.add_argument("--limit", type=int, default=None, help="only the first N questions (smoke test)")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    if not args.db.exists():
        sys.exit(f"{args.db} not found. Build it first: python data/generate_data.py")

    con = duckdb.connect(str(args.db), read_only=True)
    ctx = bm.build_context(con)
    questions = bm.attach_golden(bm.load_questions(), bm.golden_values(con))
    if args.limit:
        questions = questions[: args.limit]
    needs_llm = any(s in bm.BASELINES for s in args.setups)
    client = _openrouter_client() if needs_llm else None

    def progress(setup: str, qid: str, run: int) -> None:
        print(f"  {setup} {qid} run {run}", flush=True)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    previous: list[dict] = []
    if args.resume and args.out.exists():
        previous = [json.loads(line) for line in args.out.read_text(encoding="utf-8").splitlines() if line]
    else:
        args.out.write_text("", encoding="utf-8")
    done = frozenset((r["setup"], r["question_id"], r["run"]) for r in previous)

    def save(row: dict) -> None:  # one line per finished row, so a crash loses nothing
        with args.out.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")

    new_rows = bm.run_benchmark(questions, ctx, args.setups, args.runs, client, args.model,
                                args.temperature, progress, done=done, on_row=save)
    rows = previous + new_rows
    summary = bm.format_summary(bm.summarize(rows))
    (args.out.parent / "benchmark_summary.txt").write_text(
        f"model={args.model} temperature={args.temperature} runs={args.runs}\n{summary}\n", encoding="utf-8")
    print(f"\nSaved {len(rows)} rows to {args.out}\n")
    print(summary)


if __name__ == "__main__":
    main()
