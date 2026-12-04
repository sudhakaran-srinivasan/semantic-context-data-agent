"""CLI entrypoint for the Semantic Context Data Agent.

Usage:
    python src/cli.py "What was MRR in October?"
    python src/cli.py --interactive --debug
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evaluation"))

from distractors import make_distractors  # noqa: E402
from pipeline import ask  # noqa: E402
from retrieval import BM25Index  # noqa: E402
from semantic_context import connect_readonly, load_freshness, load_semantic_layer  # noqa: E402

DEFAULT_DB = ROOT / "data" / "saas.duckdb"
DEFAULT_MODEL = "openai/gpt-4o-mini"


def _openrouter_client():
    from dotenv import load_dotenv
    from openai import OpenAI

    load_dotenv(ROOT / ".env")
    key = os.getenv("OPENROUTER_API_KEY")
    if not key:
        sys.exit("OPENROUTER_API_KEY not found. Add it to .env in the repository root.")
    return OpenAI(base_url="https://openrouter.ai/api/v1", api_key=key)


def _print_result(res, debug: bool) -> None:
    print(f"\nAssistant: {res.reply}\n")
    if debug:
        print(f"[debug] decision={res.decision.kind} ({res.decision.reason})")
        if res.decision.metrics:
            print(f"[debug] metrics={[m.name for m in res.decision.metrics]}")
        if res.params:
            print(f"[debug] params={res.params}")
        if res.sql:
            print(f"[debug] sql:\n{res.sql.strip()}")
        print("-" * 60)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("question", nargs="?", help="Business question to ask")
    parser.add_argument("--interactive", "-i", action="store_true", help="Run in interactive REPL mode")
    parser.add_argument("--debug", action="store_true", help="Show gate decision, params, and SQL")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--variant", default="grounded", choices=["grounded", "naive"])
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    args = parser.parse_args()

    if not args.question and not args.interactive:
        parser.error("Provide a question or pass --interactive.")
    if not args.db.exists():
        sys.exit(f"{args.db} not found. Build it first: python data/generate_data.py")

    layer = load_semantic_layer()
    index = BM25Index([*layer.metrics, *make_distractors()])
    client = _openrouter_client()

    with connect_readonly(args.db) as con:
        freshness = load_freshness(con)
        if args.question:
            res = ask(
                args.question,
                layer=layer, index=index, con=con, freshness=freshness,
                client=client, model=args.model, variant=args.variant,
            )
            _print_result(res, args.debug)
            return

        print("Semantic Context Data Agent (type 'exit' or 'quit' to stop)")
        while True:
            try:
                q = input("\nYou: ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not q or q.lower() in {"exit", "quit"}:
                break
            res = ask(
                q,
                layer=layer, index=index, con=con, freshness=freshness,
                client=client, model=args.model, variant=args.variant,
            )
            _print_result(res, args.debug)


if __name__ == "__main__":
    main()