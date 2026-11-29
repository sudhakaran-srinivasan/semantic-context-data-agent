"""The response step: turn a gate decision into a message for the user.

Division of labour: CODE decides what to say and formats every number; the LLM only phrases
it. The model never computes a figure, so a wrong figure in the output is a copying error we
can detect with a simple check.

Two prompt variants exist so we can compare them: "grounded" (explicit rules) and "naive"
(a realistic first-draft prompt). The LLM client is passed in, so tests use a fake one.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from gate import Decision

TEMPERATURE = 0  # reduce randomness so differences between prompts are not luck

PROMPTS = {
    "grounded": (
        "You write replies for a trusted data assistant. Use ONLY the facts given; never invent "
        "numbers, trends or comparisons.\n"
        "- Decision answer: state the value exactly as given, name the metric and its owner, and "
        "include the scope note (dates, and whether the period is partial).\n"
        "- Decision clarify: ask which candidate the user means; name each with its owner and say "
        "in a few words how they differ.\n"
        "- Decision confirm: say there is no exact match and ask 'Did you mean ...?', giving the "
        "definition.\n"
        "- Decision decline: say plainly why, using the given reason; do not offer a substitute number.\n"
        "Reply in at most three sentences."
    ),
    "naive": "You are a helpful data assistant. Answer the user's question using the facts below.",
}


def format_value(unit: str, value: float | None) -> str:
    if value is None:
        return "n/a"
    if unit == "usd":
        return f"${value:,.0f}"
    if unit == "percent":
        return f"{value * 100:.1f}%"
    return f"{value:,.0f}"


def build_facts(question: str, decision: Decision, value: float | None) -> str:
    """The only information the model gets. Numbers arrive already formatted."""
    lines = [f"Question: {question}", f"Decision: {decision.kind} ({decision.reason})"]
    if decision.kind == "answer":
        metric = decision.metrics[0]
        lines += [
            f"Metric: {metric.name}: {metric.description}",
            f"Owner: {metric.owner}",
            f"Value: {format_value(metric.unit, value)}",
            f"Scope: {decision.scope.note}",
        ]
    elif decision.kind in ("clarify", "confirm"):
        label = "Candidates" if decision.kind == "clarify" else "Suggestion"
        lines.append(f"{label}:")
        lines += [f"- {m.name} (owner: {m.owner}): {m.description}" for m in decision.metrics]
    else:
        lines.append(f"Explanation: {decision.message}")
    return "\n".join(lines)


def write_response(
    question: str, decision: Decision, value: float | None, client, model: str, variant: str,
) -> str:
    """Ask the model to phrase the reply. `client` is anything shaped like the OpenAI SDK."""
    reply = client.chat.completions.create(
        model=model,
        temperature=TEMPERATURE,
        messages=[
            {"role": "system", "content": PROMPTS[variant]},
            {"role": "user", "content": build_facts(question, decision, value)},
        ],
    )
    return reply.choices[0].message.content.strip()


def save_results(rows: list[dict], path: Path, model: str) -> None:
    """Write outputs with what is needed to reproduce the run. Never writes any secret."""
    payload = {
        "model": model,
        "temperature": TEMPERATURE,
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "rows": rows,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2))
