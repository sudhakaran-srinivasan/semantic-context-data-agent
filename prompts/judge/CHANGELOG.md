# Judge Prompt Changelog

## v2 (Current)
- **Date / Context:** Extracted from `evaluation/judge.py` (`JUDGE_PROMPTS["v2"]`)
- **Why it changed:** On the 12 evaluation outputs, `v1` gave every reply `3/3` on `faithful` and `follows_decision`, missed false or over-broad claims (such as describing a partial period as a full month), rewarded verbose replies, and unfairly penalised concise declines.
- **What changed:**
  - Added a required `problems` JSON array so the judge lists specific issues before assigning numeric scores.
  - Defined explicit 1–3 rubric anchors for `faithful` and `follows_decision` (including checking owner attribution, partial-period notes, `"Did you mean...?"` on `confirm`, and protecting short `decline` replies).
  - Instructed `clarity` and `concision` to penalise internal jargon (e.g., `"snapshot"`), repetition, and filler rather than rewarding length.

## v1 (Baseline)
- **Date / Context:** Extracted from `evaluation/judge.py` (`JUDGE_PROMPTS["v1"]`)
- **Summary:** Initial 4-criterion rubric (`faithful`, `follows_decision`, `clarity`, `concision`) returning scores and a 2-sentence `justification` without explicit anchor definitions or a `problems` list.
