# Response Prompt Changelog

## v2 (`grounded`, current)
- **Date / Context:** Dec 5, 2026. Prompt text in `prompts/response/v2.md`; `grounded` is an alias for it in `src/prompt_loader.py`.
- **Why it changed:** v1 got the numbers right but dropped trust signals in the wording. On the 6 evaluation cases (C1-C6) it passed 2/6 and v2 passed 6/6. v1's failed checks: `owner_named` (C1, C2, C3), `scope_caveat` (C2), `asks_confirmation` (C4).
- **What changed:**
  - Added a strict grounding rule forbidding numbers, trends or comparisons outside the facts block.
  - Added per-decision rules (`answer`, `clarify`, `confirm`, `decline`) requiring owner names, scope and partial-period notes, exact "Did you mean ...?" phrasing on `confirm`, and no substitute numbers on `decline`.
  - Capped reply length at three sentences.
- **Not measured here:** the grounding and decline rules are design intent. v1 did not fail those checks on these 6 cases.
- **Limits:** 6 cases, one run each, temperature 0, `openai/gpt-4o-mini`. This is a sanity check, not a significance test. v2's rules map onto the checks, so 6/6 is partly by design. The checks test required content and phrasing, not quality of wording (the blind rubric sheet covers that).
- **Reproduce:** `python evaluation/run_response_eval.py` (needs an API key), then `python evaluation/score_response.py`.

## v1 (`naive`, baseline)
- **Date / Context:** Original prompt, kept for the A/B comparison in `evaluation/run_response_eval.py`. Text in `prompts/response/v1.md`; `naive` is an alias for it.
- **Summary:** Minimal single-sentence prompt ("You are a helpful data assistant. Answer the user's question using the facts below."). No grounding or per-decision rules.