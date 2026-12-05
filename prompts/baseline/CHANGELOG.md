# Benchmark baseline prompts

These are the prompts for the three baseline setups in `evaluation/benchmark.py` (s1 to s3). They are kept in `prompts/` so every prompt in the project is in one place. Do not edit them casually: **changing a baseline prompt changes the baseline numbers, so the benchmark must be re-run.**

## v1 (current)
- **Date / Context:** Dec 5, 2026. Moved out of `evaluation/benchmark.py` unchanged (`SYSTEM_BASE`, `S2_EXTRA`, `S3_EXTRA`). No wording changed.
- **Files and use:**
  - `base_v1.md`: used by s1, s2 and s3. Tells the model to reply with one JSON object (`action`, `sql`, `message`), when to answer, clarify or decline, and today's date. The table definitions are appended in code.
  - `s2_context_v1.md`: appended for s2. Adds the whole certified metric file. The `{yaml}` placeholder is filled in code.
  - `s3_context_v1.md`: appended for s3. Adds the top-3 retrieved metrics and their SQL templates. The `{subset}` placeholder is filled in code.
- **Design note:** s1 to s3 deliberately ask the model to decide and write SQL itself, so we can measure what the semantic layer adds. The shipped path (s4) never does this.
