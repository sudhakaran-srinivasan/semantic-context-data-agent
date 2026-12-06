# Prompts

One folder per prompt group. Inside each, `v1.md`, `v2.md` and so on, plus a `CHANGELOG.md` with what changed, why, and the evidence.

| Folder | Used by | What it is |
|---|---|---|
| `response/` | `src/response.py` | Wording of the final reply. `v1` (alias `naive`) is one line; `v2` (alias `grounded`) adds grounding rules and is what ships. |
| `judge/` | `evaluation/judge.py` | Rubric for the exploratory LLM judge. |
| `baseline/` | `evaluation/benchmark.py` | Prompts for benchmark setups s1-s3, where the model writes its own SQL. Changing one changes the baseline numbers, so re-run the benchmark. |

`src/prompt_loader.py` loads `prompts/<group>/<version>.md` (or an alias such as `grounded`).
