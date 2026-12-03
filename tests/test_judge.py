"""LLM-as-a-judge helpers: prompt building, reply parsing, one judged row."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evaluation"))

import pytest  # noqa: E402

from judge import CRITERIA, JUDGE_PROMPTS, build_messages, judge_row, parse_scores  # noqa: E402

ROW = {"id": "C1", "variant": "naive", "question": "What's our MRR?",
       "facts": "Decision: answer (exact_match)\nOwner: finance\nValue: $31,020",
       "output": "Your MRR is $31,020."}
GOOD = {"faithful": 3, "follows_decision": 2, "clarity": 4, "concision": 5, "justification": "ok"}


class FakeClient:
    def __init__(self, text):
        self.text = text
        self.seen = None
        self.chat = SimpleNamespace(completions=self)

    def create(self, model, temperature, messages, max_tokens=None):
        self.seen = {"model": model, "temperature": temperature, "messages": messages, "max_tokens": max_tokens}
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=self.text))])


def test_the_judge_sees_question_facts_and_reply_but_never_the_prompt_variant():
    text = json.dumps(build_messages(ROW, "v1"))
    assert "What's our MRR?" in text and "$31,020" in text and "Owner: finance" in text
    assert "naive" not in text.lower() and "grounded" not in text.lower()


def test_the_prompt_names_every_criterion_and_requires_a_justification():
    system = build_messages(ROW, "v1")[0]["content"]
    for name in CRITERIA:
        assert name in system
    assert "justification" in system and "JSON" in system


def test_v2_still_hides_the_variant_and_names_every_criterion():
    messages = build_messages(ROW, "v2")
    text = json.dumps(messages).lower()
    assert "naive" not in text and "grounded" not in text
    for name in CRITERIA:
        assert name in messages[0]["content"]
    assert "Did you mean" in messages[0]["content"]


def test_v2_adds_a_problems_list_without_breaking_the_parser():
    reply = json.dumps({**GOOD, "problems": ["no owner named"]})
    assert parse_scores(reply)["faithful"] == 3


def test_an_unknown_prompt_version_is_an_error():
    with pytest.raises(KeyError):
        build_messages(ROW, "v9")


def test_parse_plain_json():
    assert parse_scores(json.dumps(GOOD))["follows_decision"] == 2


def test_parse_json_inside_a_markdown_fence():
    assert parse_scores("```json\n" + json.dumps(GOOD) + "\n```")["clarity"] == 4


@pytest.mark.parametrize("bad", [
    {**GOOD, "faithful": 5},          # out of range
    {**GOOD, "clarity": 0},           # out of range
    {k: v for k, v in GOOD.items() if k != "concision"},  # missing
    {**GOOD, "faithful": "3"},        # not an int
])
def test_parse_rejects_invalid_scores(bad):
    with pytest.raises(ValueError):
        parse_scores(json.dumps(bad))


def test_parse_rejects_text_without_json():
    with pytest.raises(ValueError):
        parse_scores("I think it is a good reply.")


def test_judge_row_uses_temperature_zero_and_returns_scores():
    client = FakeClient(json.dumps(GOOD))
    out = judge_row(ROW, client, "judge-model", "v1")
    assert client.seen["temperature"] == 0 and client.seen["model"] == "judge-model"
    assert out["id"] == "C1" and out["variant"] == "naive" and out["scores"]["faithful"] == 3
    assert out["error"] is None


def test_the_judge_call_caps_the_reply_length_so_it_never_reserves_a_huge_budget():
    client = FakeClient(json.dumps(GOOD))
    judge_row(ROW, client, "judge-model", "v1")
    assert client.seen["max_tokens"] is not None and client.seen["max_tokens"] <= 1000


def test_judge_row_records_a_bad_reply_instead_of_crashing():
    out = judge_row(ROW, FakeClient("not json"), "judge-model", "v1")
    assert out["scores"] is None and "not json" in out["raw"] and out["error"]


# --- a judge that ignores "return only JSON" still has to be scored -----------------------------------

PROSE = """problems:
- The reply does not name the owner.

faithful: 3
The value is stated exactly.

follows_decision: 2
Misses the owner.

clarity: 4
Plain language.

concision: 4
Direct.

justification: Correct value, owner missing."""

BULLETS = """**Scoring:**

- **faithful (3)**: All claims match.
- **follows_decision (3)**: Value, owner and note present.
- **clarity (2)**: Internal terms.
- **concision (2)**: Repeats the scope.

```json
{ "problems": ["x"], "faithful": 3, "justification": "cut off mid sen"""


def test_prose_scores_are_read_when_there_is_no_json():
    scores = parse_scores(PROSE)
    assert (scores["faithful"], scores["follows_decision"], scores["clarity"], scores["concision"]) == (3, 2, 4, 4)
    assert "owner missing" in scores["justification"]


def test_bulleted_scores_are_read_even_when_the_json_is_cut_off():
    scores = parse_scores(BULLETS)
    assert (scores["faithful"], scores["follows_decision"], scores["clarity"], scores["concision"]) == (3, 3, 2, 2)


def test_prose_fallback_still_rejects_out_of_range_and_missing_scores():
    with pytest.raises(ValueError):
        parse_scores(PROSE.replace("faithful: 3", "faithful: 5"))
    with pytest.raises(ValueError):
        parse_scores(PROSE.replace("concision: 4", "concision is fine"))
