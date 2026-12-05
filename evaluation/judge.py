"""LLM-as-a-judge helpers (pure functions, so they can be tested without a network).

The judge scores each reply on the same four criteria as the human rubric. It sees the question,
the facts the assistant was given, and the reply. It never sees which prompt variant wrote it.
Prompt versions live under prompts/judge/.
"""
from __future__ import annotations

import json
import re

from prompt_loader import load_prompt

TEMPERATURE = 0
MAX_TOKENS = 800  # the judge returns a short JSON; a cap stops the API reserving a huge token budget

# criterion -> (lowest, highest)
CRITERIA = {
    "faithful": (1, 3),
    "follows_decision": (1, 3),
    "clarity": (1, 5),
    "concision": (1, 5),
}

JUDGE_PROMPTS = {
    "v1": load_prompt("judge", "v1"),
    "v2": load_prompt("judge", "v2"),
}


def build_messages(row: dict, version: str) -> list[dict]:
    """Prompt for one reply. Only question, facts and reply go in, never the variant label."""
    system_prompt = JUDGE_PROMPTS[version] if version in JUDGE_PROMPTS else load_prompt("judge", version)
    user = (
        f"Question asked by the user:\n{row['question']}\n\n"
        f"Facts given to the assistant:\n{row['facts']}\n\n"
        f"Reply to evaluate:\n{row['output']}"
    )
    return [{"role": "system", "content": system_prompt}, {"role": "user", "content": user}]


def _from_json(text: str) -> dict | None:
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return None
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError:
        return None


def _from_prose(text: str) -> dict:
    """Fallback for a judge that ignored 'return only JSON' (it wrote 'faithful: 3' or '**faithful (3)**')."""
    data: dict = {}
    for name in CRITERIA:
        found = re.search(rf"{name}\W{{0,6}}(\d+)", text)
        if found:
            data[name] = int(found.group(1))
    why = re.search(r"justification\W+(.+)", text, re.IGNORECASE)
    data["justification"] = why.group(1).strip() if why else ""
    return data


def parse_scores(text: str) -> dict:
    """Read the judge's scores (JSON first, prose as a fallback) and check each is in range."""
    data = _from_json(text)
    if data is None:
        data = _from_prose(text)
    for name, (low, high) in CRITERIA.items():
        value = data.get(name)
        if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
            raise ValueError(f"{name} must be an integer {low}-{high}, got {value!r}")
    if not isinstance(data.get("justification"), str):
        raise ValueError("justification must be a string")
    return data


def judge_row(row: dict, client, model: str, version: str) -> dict:
    """Judge one reply. A bad judge reply is recorded, not raised, so one failure never loses a run."""
    reply = client.chat.completions.create(
        model=model, temperature=TEMPERATURE, max_tokens=MAX_TOKENS, messages=build_messages(row, version))
    raw = reply.choices[0].message.content.strip()
    result = {"id": row["id"], "variant": row["variant"], "scores": None, "raw": raw, "error": None}
    try:
        result["scores"] = parse_scores(raw)
    except ValueError as exc:
        result["error"] = str(exc)
    return result
