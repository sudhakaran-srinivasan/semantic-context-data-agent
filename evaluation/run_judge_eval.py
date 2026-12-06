"""Run the LLM judge over the response outputs. Run this on YOUR machine (needs your key).

    python evaluation/run_judge_eval.py --version v1
    python evaluation/run_judge_eval.py --version v2

Input:  evaluation/results/response_scored.json (written by score_response.py)
Output: evaluation/results/judge_<version>.json
The judge model is a different family from the model that wrote the replies on purpose: a model
tends to rate its own style generously. The key is read from .env and never printed or saved.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evaluation"))

from judge import JUDGE_PROMPTS, TEMPERATURE, judge_row  # noqa: E402
from run_response_eval import _openrouter_client  # noqa: E402

DEFAULT_MODEL = "anthropic/claude-3.5-haiku"  # different family from the gpt-4o-mini writer


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--version", required=True, choices=sorted(JUDGE_PROMPTS))
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--inp", type=Path, default=ROOT / "evaluation" / "results" / "response_scored.json")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    out = args.out or ROOT / "evaluation" / "results" / f"judge_{args.version}.json"
    if not args.inp.exists():
        sys.exit(f"{args.inp} not found. Run: python evaluation/score_response.py")

    rows = json.loads(args.inp.read_text())["rows"]
    client = _openrouter_client()
    results = [judge_row(r, client, args.model, args.version) for r in rows]
    failed = [r["id"] for r in results if r["error"]]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "judge_model": args.model, "prompt_version": args.version, "temperature": TEMPERATURE,
        "prompt": JUDGE_PROMPTS[args.version],
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "rows": results}, indent=2))
    print(f"Saved {len(results)} judgements to {out}" + (f" ({len(failed)} unparseable: {failed})" if failed else ""))


if __name__ == "__main__":
    main()
