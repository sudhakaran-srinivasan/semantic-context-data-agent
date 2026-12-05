# Response Prompt Changelog

## v2 (`grounded` — Current)
- **Date / Context:** Extracted from `src/response.py` (`PROMPTS["grounded"]`)
- **Why it changed:** `v1` (`naive`) invented trends and comparisons not present in the facts block, omitted metric owner attribution, failed to warn when periods were partial, and offered substitute numbers on declines (caught by `tests/test_score_response.py` and the 12-question evaluation set).
- **What changed:**
  - Added strict grounding rule forbidding any numbers, trends, or comparisons outside the facts block.
  - Added explicit per-decision rules (`answer`, `clarify`, `confirm`, `decline`) requiring owner names, scope/partial-period notes, exact `"Did you mean ...?"` phrasing on `confirm`, and no substitute numbers on `decline`.
  - Capped reply length at three sentences.

## v1 (`naive` — Baseline)
- **Date / Context:** Extracted from `src/response.py` (`PROMPTS["naive"]`)
- **Summary:** Minimal single-sentence baseline prompt (`"You are a helpful data assistant. Answer the user's question using the facts below."`). Retained for side-by-side A/B comparison in `evaluation/run_response_eval.py`.
