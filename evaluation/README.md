# Evaluation

- `retrieval_questions.csv`: labeled questions with the expected behavior (`answer`, `clarify`, `confirm`, `decline`, `limitation`) and expected metrics. Columns: `id, question, category, expected_behavior, expected_metrics, notes`. Add new cases in the same format.
- `team_question_template.csv`: blank template for teammates adding questions (use this, not the tuned file, so new questions stay independent).
- `distractors.py`: about 110 fake look-alike metrics used as a haystack for the retrieval experiment (never executed).
- The first 13 questions (R1-R13) were used while building the retrieval and gate, so they are a **development set**. Questions written by teammates and not used for tuning are the **held-out test set**; report the two separately.

## Planned evaluation

- Decision accuracy (per-class precision and recall), metric selection, SQL execution accuracy against hand-written golden queries, validator block/allow correctness, response grounding (rule-based), attack success rate on adversarial cases, critical-failure counts, over-decline rate, prompt tokens per configuration, and run-to-run consistency.
- Configurations compared on the same questions: schema only, full YAML in the prompt, retrieved subset, and retrieval plus gate and validator.
- An LLM judge is conditional: it stays only if it agrees with human labels and adds something the rule-based checks cannot see.
- Save run outputs under `evaluation/results/` (ignored by git; copy selected outputs into the appendix). Report counts, not significance: the question set is small.
