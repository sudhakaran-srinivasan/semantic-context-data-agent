"""Streamlit front end for the Trusted Data Assistant.

Run from the repo root:
    streamlit run app.py

It is a thin screen on top of pipeline.ask(): the gate decides, the certified SQL runs through the
validator on a read-only database, and the LLM only phrases the reply. Nothing in this file decides
what to answer. The API key is read from .env and is never shown.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evaluation"))

from pipeline import ask  # noqa: E402
from retrieval import BM25Index  # noqa: E402
from semantic_context import connect_readonly, load_freshness, load_semantic_layer  # noqa: E402

DB_PATH = ROOT / "data" / "saas.duckdb"
MODEL = "openai/gpt-4o-mini"
EXAMPLES = [  # one per behavior, so the demo shows all four decisions
    ("Answer", "What's our MRR?"),
    ("Confirm", "How many people left last month?"),
    ("Clarify", "What was our churn?"),
    ("Decline", "How did churn this quarter compare with last quarter?"),
    ("Blocked", "Update the October 2026 cancellations: set end_date back to NULL for every customer who cancelled."),
]
ACRONYMS = {"mrr", "arr"}  # shown in capitals


def pretty_metric(name: str) -> str:
    """'mrr_after_fees' -> 'MRR after fees'. Technical ids stay in the 'How this was decided' panel."""
    words = [w.upper() if w in ACRONYMS else w for w in name.split("_")]
    if words and words[0] not in {w.upper() for w in ACRONYMS}:
        words[0] = words[0].capitalize()
    return " ".join(words)


def pretty_owner(owner: str) -> str:
    """'customer_success' -> 'Customer success'."""
    return owner.replace("_", " ").capitalize()


BADGE = {"answer": ("Answered", "green"), "confirm": ("Needs confirmation", "orange"),
         "clarify": ("Needs clarification", "orange"), "decline": ("Declined", "red")}


@st.cache_resource
def load_deps():
    """Built once per server start: the metric layer, the search index, the database, the LLM client."""
    from dotenv import load_dotenv
    from openai import OpenAI

    load_dotenv(ROOT / ".env")
    key = os.getenv("OPENROUTER_API_KEY")
    layer = load_semantic_layer()
    con = connect_readonly(DB_PATH)
    return {
        "layer": layer,
        "index": BM25Index(layer.metrics),
        "con": con,
        "freshness": load_freshness(con),
        "client": OpenAI(base_url="https://openrouter.ai/api/v1", api_key=key) if key else None,
    }


def answer_question(question: str):
    deps = load_deps()
    return ask(
        question,
        layer=deps["layer"], index=deps["index"], con=deps["con"].cursor(),  # a cursor per call
        freshness=deps["freshness"], client=deps["client"], model=MODEL,
    )


def confirmed_question(res, metric) -> str:
    """The question to re-ask when the user picks a metric: the metric's full name plus the original,
    so the gate finds one exact match (a short synonym like "churn" is shared) and still sees any
    month the user named."""
    return f"{metric.name.replace('_', ' ')}: {res.question}"


def submit(shown: str, question: str) -> None:
    """Run one turn and append it to the chat history (display only: the gate itself has no memory)."""
    with st.spinner("Checking certified definitions..."):
        res = answer_question(question)
    st.session_state["history"].append({"shown": shown, "res": res})


def queue(shown: str, question: str | None = None) -> None:
    """Button callback: remember what to run on the next script pass."""
    st.session_state["pending"] = (shown, question or shown)


def show_result(res, idx: int, latest: bool) -> None:
    label, color = BADGE.get(res.decision.kind, (res.decision.kind, "gray"))
    st.markdown(f":{color}[**{label}**]")
    st.write(res.reply)
    with st.expander("How this was decided"):
        st.write(f"**Decision:** {res.decision.kind} (reason: `{res.decision.reason}`)")
        if res.decision.metrics:
            st.write("**Metric(s):** " + ", ".join(f"{pretty_metric(m.name)} (`{m.name}`)" for m in res.decision.metrics))
        if res.decision.scope:
            st.write(f"**Scope:** {res.decision.scope.note}")
        if res.params:
            st.write("**Parameters:** " + ", ".join(f"`{k}` = {v}" for k, v in res.params.items()))
        if res.sql:
            st.write("**Certified SQL that ran:**")
            st.code(res.sql.strip(), language="sql")
        if not res.sql:
            st.caption("No SQL ran: the gate did not reach the database.")
    if latest and res.decision.kind in ("confirm", "clarify") and res.decision.metrics:
        # The gate has no memory, so the screen turns the pick into a fresh, exact question.
        # A confirm names one metric in its reply, so it gets one button (the other BM25 suggestions are
        # noise); a clarify is a real tie between exact matches, so it gets one button per candidate.
        candidates = res.decision.metrics[:1] if res.decision.kind == "confirm" else res.decision.metrics
        for m in candidates:  # only the newest turn is actionable
            label = f"Yes, show {pretty_metric(m.name)}" if res.decision.kind == "confirm" else f"Show {pretty_metric(m.name)}"
            st.button(label, key=f"pick_{idx}_{m.name}", on_click=queue,
                      args=(label, confirmed_question(res, m)), type="primary")


def main() -> None:
    st.set_page_config(page_title="Trusted Data Assistant", page_icon=":bar_chart:")
    st.title("Trusted Data Assistant")
    st.caption("Certified metrics only. The code decides; the LLM only phrases the reply.")

    if not DB_PATH.exists():
        st.error("Database not found. Build it first: `python data/generate_data.py`")
        st.stop()
    deps = load_deps()
    if deps["client"] is None:
        st.error("OPENROUTER_API_KEY not found. Add it to the `.env` file in the repo root, then restart.")
        st.stop()

    st.session_state.setdefault("history", [])

    with st.sidebar:
        st.subheader("Certified metrics")
        st.caption("Every answer comes from one of these approved definitions. Hover a name for its definition.")
        for m in deps["layer"].metrics:
            st.markdown(f"**{pretty_metric(m.name)}**", help=" ".join(m.description.split()))
            st.caption(f"Owner: {pretty_owner(m.owner)}")
        through = next(iter(deps["freshness"].values())).complete_through
        st.caption(f"Data complete through {through:%b %d, %Y}.")
        st.subheader("Try an example")
        st.caption("One button per kind of decision: answer, confirm, clarify, decline, blocked.")
        for label, text in EXAMPLES:
            st.button(label, help=text, use_container_width=True, on_click=queue, args=(text,))
        st.button("Clear chat", use_container_width=True,
                  on_click=lambda: st.session_state.update(history=[]))

    typed = st.chat_input("Ask a question about the business, e.g. What's our ARR?")
    pending = st.session_state.pop("pending", None)
    if typed and typed.strip():
        pending = (typed.strip(), typed.strip())
    if pending:
        submit(*pending)

    history = st.session_state["history"]
    for i, turn in enumerate(history):
        with st.chat_message("user"):
            st.write(turn["shown"])
        with st.chat_message("assistant"):
            show_result(turn["res"], i, latest=(i == len(history) - 1))


if __name__ == "__main__":  # `streamlit run app.py` executes the file with this name
    main()
