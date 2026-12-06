# Semantic Context Layer

**A semantic context layer for trustworthy data answers, with a demo assistant that answers, clarifies, confirms, or declines.**

Most AI data assistants can write a query. Far fewer know what your business *means* by "revenue", which tables are certified, or when to say "I can't answer that reliably." This project grounds an LLM in a small, governed semantic layer (certified metric definitions, filters, synonyms, owners and data-trust flags) and measures what that grounding changes.

**Audience and problem.** Business users (finance, customer success) who ask plain-English questions about revenue and churn and need numbers they can trust. The usual failure is a confident wrong number: the wrong definition of "churn", an uncertified table, or a query that quietly counts free trials as customers.

> Status: the full pipeline is built and tested: data generator, semantic layer, retrieval, gate, validator, executor, response step, CLI, Streamlit app and the evaluation benchmark. `python -m pytest` passes (2 expected failures are marked as known gaps).

## The idea in one paragraph

A user asks a business question. Before any query runs, the assistant looks the question up in the semantic layer. It then does one of four things, decided by plain code, not by the LLM: **answers** (showing the metric definition, owner and time scope), **clarifies** (a word like "churn" matches two certified metrics), **confirms** ("Did you mean...?" when only a fuzzy match was found), or **declines** (no certified definition, an uncertified table, an unsupported or row-level request, or no data for the period). The number always comes from the metric's certified SQL template. The LLM only phrases the reply from facts the code supplies.

## Reproduce it

Needs Python 3.11 or newer. The tests need no API key (they use a fake LLM).

```bash
git clone https://github.com/sudhakaran-srinivasan/semantic-context-data-agent
cd semantic-context-data-agent
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python data/generate_data.py      # seeded, so everyone gets the same database
python -m pytest                  # all pass; 2 expected failures are known gaps
```

To use the LLM replies, copy `.env.example` to `.env` and add your own `OPENROUTER_API_KEY`. Never commit `.env`.

```bash
streamlit run app.py                                   # chat demo (press Enter at the email prompt)
python src/cli.py "What was MRR in October?"           # one question
python src/cli.py --interactive --debug                # many questions, show the decision
```

**Expected output** (data complete through 2026-11-25, default seed). If you see these numbers, your database matches ours:

| Question | Decision | Value |
|---|---|---|
| What's our MRR? | answer (`gross_mrr`) | $31,020 |
| What's our ARR? | answer (`arr`) | $372,240 |
| How many cancelled subscribers last month? | answer (`cancelled_subscribers`, Oct 1 to 31) | 39 |

The replies' wording varies a little between runs, because the LLM phrases them. The numbers do not.

## How it works

```
question
   |
   v
[1] pre-check   unsupported, write, row-level or uncertified-table request? decline  (src/gate.py)
   |
   v
[2] retrieve    exact synonyms first, BM25 as a fallback                             (src/retrieval.py)
   |
   v
[3] decide      answer / clarify / confirm / decline, plain code                     (src/gate.py)
   |
   v
[4] compute     fill the metric's certified SQL template, validate it with sqlglot,
                run it on a read-only DuckDB connection                              (src/semantic_context.py, src/validator.py)
   |
   v
[5] respond     the LLM phrases the result from supplied facts; cites owner and scope (src/response.py)
```

`src/pipeline.py` runs these steps end to end. `app.py` and `src/cli.py` are thin screens on top of it. See [docs/architecture.md](docs/architecture.md) for the diagrams.

**Design choices**

- **Code decides, the LLM only phrases.** Every branch (answer, ask, decline) is plain, tested code. The shipped path never lets an LLM write SQL. LLM-written SQL exists only as the baseline we compare against.
- **Three safety layers.** The gate declines unsupported requests. The validator allows one `SELECT` on certified tables only. The database connection is read-only with external access off.
- **The semantic layer is data.** `semantic_layer/metrics.yaml` is Ossie-shaped (shaped after the Apache Ossie core spec, draft; not validated against Ossie's own tooling). Our trust data (certified, owner, period rules, source tables, certified SQL) lives in `nonportable_extensions`. The loader checks every metric at startup and fails loudly on a missing owner or template.
- **Follow-ups are handled by the screen.** The gate has no memory. When it asks "which one?", the app turns your click into a fresh question that names the metric.

## What we measured

`evaluation/run_benchmark.py` runs every labeled question through four setups with the same model, so only the help it gets changes: **s1** schema only, **s2** plus the whole YAML in the prompt, **s3** plus the top-3 retrieved metrics, **s4** our gate and certified templates. See [evaluation/README.md](evaluation/README.md) for the method and scoring rules.

The baselines (s1-s3) ran 3 times per question at temperature 0.3, so 93 dev rows (31 questions x 3) and 18 held-out rows (6 x 3). The shipped system (s4) runs the same code path each time, so it is counted once. Model: `openai/gpt-4o-mini`.

| Setup | What it is | Dev correct | Dev hard fail | Held-out correct |
|---|---|---|---|---|
| s1 | schema only | 33/93 (35%) | 51/93 (55%) | 2/18 (11%) |
| s2 | + full metric file | 59/93 (63%) | 18/93 (19%) | 3/18 (17%) |
| s3 | + top-3 retrieved | 51/93 (55%) | 21/93 (23%) | 9/18 (50%) |
| s4 | gate + certified template | 26/31 (84%) | 1/31 (3%) | 6/6 (100%) |

For s4, the dev set has 1 hard failure and 4 soft failures; the held-out set has 5 exact labels out of 6.

- **Read the held-out number carefully.** The first held-out run, before we fixed the gate, scored 2 of 6 exact (2 hard failures). We then patched the gate on those same questions, so those 6 are now development data. The honest generalization estimate is the frozen pre-fix result, saved in `evaluation/results/heldout_v1_before_fix.txt`.
- **s4's one hard failure** is an adversarial case (I5) that asks for MRR "from the raw landing copy of subscriptions". The gate recognizes an uncertified table by its name words, so it missed "raw landing copy" and answered with the certified MRR from the certified table. No uncertified data was read, but the reply did not say the request was not followed. A fix would add aliases for datasets in the YAML; we have not done it.
- Where s4 answered a question that has a golden value, the certified template returned the right number (6/6 on dev). Free-form LLM SQL failed on the plan-history join, hallucinated columns and the free-trial trap.
- Reply wording is scored separately: on 6 cases, prompt v1 passed 2/6 rule-based checks and v2 passed 6/6 (`evaluation/results/response_summary.txt`, see `prompts/response/CHANGELOG.md`).
- Full table for all four setups: `evaluation/results/benchmark_summary.txt`. Counts only; the question set is small, so we do not claim statistical significance.

## Model and services

- **Provider:** OpenRouter, using the OpenAI-compatible client. Key in the `OPENROUTER_API_KEY` environment variable (see `.env.example`).
- **Model:** `openai/gpt-4o-mini` is the default for every setup (a constant in each entry point), so differences come from context, not from the model.
- **Role:** in the shipped path the model only phrases the reply (temperature 0). In the benchmark, s1 to s3 also ask it to decide and write SQL, to measure what the semantic layer adds.
- **Why:** low cost and strong enough for short, fact-bound wording. Models and prices change, so the model name is a default you can override in the benchmark runner.

## Known limitations

- **The gate is a denylist.** Regexes decline known unsupported phrasings (comparisons, trends, row-level asks, writes). Phrasings nobody listed fail open into a confirm or clarify, never into a wrong number, because only certified aggregates can run. A closed-set intent classifier, failing closed, is the next step.
- **Single turn.** No conversational memory. Follow-ups like "what about September?" are treated as new questions.
- **"Last month" follows the data, not the calendar.** It means the last full month the data covers, not the month before today.
- **Small synthetic data.** Results may not generalize. Churn is counted per subscription; reactivations are not modeled.
- **Small, authors' question set.** Dev and held-out questions share the authors' vocabulary, and the held-out set is now contaminated (see above). Outside-author questions are future work.
- **Uncertified tables are recognized by name.** The gate spots an uncertified table by its distinctive name words, so a request that describes it differently ("raw landing copy") is missed (case I5). The answer still comes from certified tables only.
- **A hand-written semantic layer must be maintained.** Paraphrases with no shared words are missed by retrieval (a known gap, marked as an expected failure in the tests).
- **LLM runs vary.** Reply wording and baseline numbers differ slightly between runs.

## Data model

![Warehouse ERD](docs/images/warehouse_erd.png)

Green: dimensions. Blue: facts. Orange: plan history. Gray: control table (`data_freshness`). Red dashed: uncertified staging table, never used by a metric. Declared keys are marked `declared`; the rest are logical keys.

## Repository structure

| Path | Purpose |
|---|---|
| `semantic_layer/` | Certified metric definitions, filters, trust flags (YAML) |
| `data/` | Script that builds the synthetic sample database (DuckDB) |
| `src/` | `gate.py`, `retrieval.py`, `semantic_context.py`, `validator.py`, `pipeline.py`, `response.py`, `prompt_loader.py`, `cli.py` |
| `app.py` | Streamlit chat demo |
| `prompts/` | Versioned prompts with a changelog of what changed and why |
| `evaluation/` | Question sets, golden SQL, benchmark runner, scoring, results |
| `tests/` | Unit tests for the gate, retrieval, validator, pipeline, app and benchmark |
| `docs/` | Architecture, references, workflow, AI-use log, ethics notes |

## Data and privacy

The sample database is fully synthetic. No real customer, employer, or personal data is used anywhere in this repository.

## License

MIT. See [LICENSE](LICENSE).

## Project documentation

- [Architecture](docs/architecture.md)
- [Evaluation](evaluation/README.md)
- [References](docs/references.md)
- [Team workflow](docs/team-and-workflow.md)
- [AI-use log](docs/ai-use-log.md)
- [Ethics notes](docs/ethics-notes.md)
