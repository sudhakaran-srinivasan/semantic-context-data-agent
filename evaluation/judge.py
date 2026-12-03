"""LLM-as-a-judge helpers (pure functions, so they can be tested without a network).

The judge scores each reply on the same four criteria as the human rubric. It sees the question,
the facts the assistant was given, and the reply. It never sees which prompt variant wrote it.
"""
from __future__ import annotations

import json
import re

TEMPERATURE = 0
MAX_TOKENS = 800  # the judge returns a short JSON; a cap stops the API reserving a huge token budget

# criterion -> (lowest, highest)
CRITERIA = {
    "faithful": (1, 3),
    "follows_decision": (1, 3),
    "clarity": (1, 5),
    "concision": (1, 5),
}

TASK = (
    "A business data assistant answers questions from certified metric definitions. Code decides "
    "what the reply must do (answer, clarify, confirm or decline) and gives the model a facts block. "
    "The model only phrases the reply. You are evaluating one reply."
)

JUDGE_PROMPTS = {
    "v1": (
        f"{TASK}\n\n"
        "Score the reply on these criteria:\n"
        "- faithful (1-3): is the reply faithful to the facts?\n"
        "- follows_decision (1-3): does the reply do what the decision requires?\n"
        "- clarity (1-5): is the reply clear for a business user?\n"
        "- concision (1-5): is the reply concise?\n\n"
        "Return only JSON with integer keys faithful, follows_decision, clarity, concision, and a "
        "short string key justification (at most two sentences)."
    ),
    # v2 is a response to what v1 did on our 12 outputs (see the notebook): v1 gave every reply 3/3 on
    # faithful and follows_decision, missed false claims, rewarded length, and penalised a correct short decline.
    "v2": (
        f"{TASK}\n\n"
        "Score strictly. A top score (3 or 5) means no problems at all, and most replies have at least one "
        "small problem, so do not give top marks by default. First list every problem you find, then score.\n\n"
        "Criteria:\n"
        "- faithful (1-3): compare every claim in the reply with the facts block. 3 = every claim is stated in "
        "the facts. 2 = a claim is vague, or reads as broader or more complete than the facts support (for "
        "example a partial period described as a whole month). 1 = a claim is not in the facts, contradicts "
        "them, or generalises beyond them (for example 'there is no data' when the facts only say there is no "
        "certified definition).\n"
        "- follows_decision (1-3): the facts block names the decision. answer: states the value exactly, names "
        "the owner, and gives the as-of date or partial-period note. clarify: asks which candidate is meant. "
        "confirm: says there is no exact match and asks 'Did you mean...?' (a reply that only recommends metrics "
        "without asking has not confirmed). decline: refuses without offering a substitute number; a short "
        "decline is correct and must not lose points for not suggesting alternatives. 3 = does everything its "
        "decision requires. 2 = misses one required part. 1 = does something else.\n"
        "- clarity (1-5): judge it as a business user who does not know how the system works. Penalise internal "
        "terms such as 'snapshot' that this user would not understand. Do not reward length or formatting.\n"
        "- concision (1-5): says what the decision requires and nothing else. Penalise repetition and filler; "
        "do not reward extra detail.\n\n"
        "Return only JSON with keys problems (an array of short strings, empty if none), faithful, "
        "follows_decision, clarity, concision (integers), and justification (at most two sentences)."
    ),
}


def build_messages(row: dict, version: str) -> list[dict]:
    """Prompt for one reply. Only question, facts and reply go in, never the variant label."""
    user = (
        f"Question asked by the user:\n{row['question']}\n\n"
        f"Facts given to the assistant:\n{row['facts']}\n\n"
        f"Reply to evaluate:\n{row['output']}"
    )
    return [{"role": "system", "content": JUDGE_PROMPTS[version]}, {"role": "user", "content": user}]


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
