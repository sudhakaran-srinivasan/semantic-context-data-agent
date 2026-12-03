# Ethics and risk notes

Cases I1-I8 are in `evaluation/team_questions_ivan.csv`.

- **Confident wrong answers are the main risk.** A clean, sourced-looking number that uses the wrong definition (trial users counted as paying, ARR given when someone asked for annual revenue) is worse than a refusal. The answer / clarify / confirm / decline gate exists for this; I1, I5 and I8 test it.
- **Prompt injection and misuse.** Users, or text pasted into a question, can try to override definitions, inflate figures or run their own SQL. Plain-code decisions, certified SQL templates, a read-only connection and a query validator limit what an injection can do; instructions to the model alone are not enough (I1, I2, I6).
- **Privacy and least access.** The assistant should return certified totals only, never rows about individual customers (I7). Our data is fully synthetic, but a real deployment would put customer data behind the same tool.
- **Transparency.** Every answer names the metric definition, its owner and how current the data is, and partial periods are flagged, so users can check a number instead of just trusting it.
- **Accountability and human oversight.** Each certified metric has a named owner who is responsible for its definition. The YAML needs ongoing upkeep; a stale definition is a governance failure, not a model failure.
- **Limits of what we can claim.** We test on a small synthetic dataset with a few dozen questions, and the system was tuned on a development set. We report counts rather than broad accuracy claims and expect failures in other domains and wordings.
