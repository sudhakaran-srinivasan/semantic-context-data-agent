# Architecture

Three views of one system: (1) abstract, (2) the detailed runtime path we ship, (3) how we evaluate it. Sections 1 to 3 describe what is built; section 5 lists ideas we did not build.

**Legend** (tags repeat the colors, so nothing depends on color alone):

| Tag | Meaning |
|---|---|
| `[CODE]` blue | Deterministic Python. Same input, same output. Unit-tested. |
| `[LLM]` orange | A language model call. Output can vary, so we check it. |
| `[HUMAN]` green | A person: the user, or a reviewer scoring outputs. |
| gray cylinder | Stored data. |

**The rule:** every arrow is chosen by code. The LLM never decides what happens next.

**Design decision:** the shipped path runs the certified SQL template directly. The LLM only phrases the reply. LLM-written SQL exists only as an experimental condition, so we can measure what the semantic layer and the gate add.

## 1. Abstract view

```mermaid
flowchart LR
    Q([Question]):::human --> U["UNDERSTAND [CODE]<br/>find the certified metric,<br/>check trust and time"]:::code
    U --> D{"DECIDE [CODE]<br/>answer, clarify,<br/>confirm or decline"}:::code
    D -->|answerable| C["COMPUTE [CODE]<br/>fill the certified template,<br/>validate, run read-only"]:::code
    D -->|not answerable| S
    C --> S["SAY [LLM]<br/>phrase the reply from<br/>verified facts only"]:::llm
    S --> A([Reply]):::human

    classDef code fill:#dbeafe,stroke:#1d4ed8,color:#111;
    classDef llm fill:#ffedd5,stroke:#c2410c,color:#111;
    classDef human fill:#dcfce7,stroke:#15803d,color:#111;
```

Only the last stage uses an LLM. Everything that touches a number is code.

## 2. Detailed runtime path (what we ship)

```mermaid
flowchart TD
    Q([User question]):::human
    P1["1 PRE-CHECK [CODE]<br/>unsupported request?<br/>uncertified table named?"]:::code
    R["2 RETRIEVE [CODE]<br/>exact synonyms first,<br/>BM25 fallback,<br/>owner exclusions"]:::code
    G{"3 GATE [CODE]<br/>how many metrics matched,<br/>and how?"}:::code
    S["4 RESOLVE SCOPE [CODE]<br/>period from the question,<br/>data freshness,<br/>partial-period label"]:::code
    T["5 FILL TEMPLATE [CODE]<br/>the metric's certified SQL<br/>plus dates from the scope"]:::code
    V["6 VALIDATE [CODE]<br/>one read-only SELECT,<br/>certified tables only<br/>(defense in depth)"]:::code
    X["7 EXECUTE [CODE]<br/>DuckDB, read-only"]:::code
    F["8 BUILD FACTS [CODE]<br/>format numbers, attach<br/>owner and scope note"]:::code
    L2["9 PHRASE REPLY [LLM]<br/>uses only the facts"]:::llm
    A([Reply to user]):::human

    YAML[("Semantic layer<br/>metrics.yaml")]:::data
    DB[("DuckDB<br/>certified tables +<br/>data_freshness")]:::data

    Q --> P1
    P1 -->|unsupported or uncertified: decline| F
    P1 -->|ok| R
    R --> G
    G -->|no match: decline| F
    G -->|fuzzy match only: confirm| F
    G -->|several exact matches: clarify| F
    G -->|one exact match| S
    S -->|no data, or past date for a snapshot: decline| F
    S -->|ok or partial: answer| T
    T --> V
    V -->|rejected: decline| F
    V -->|passed| X
    X --> F
    F --> L2
    L2 --> A

    YAML -.-> R
    YAML -.-> T
    DB -.-> S
    DB -.-> X

    classDef code fill:#dbeafe,stroke:#1d4ed8,color:#111;
    classDef llm fill:#ffedd5,stroke:#c2410c,color:#111;
    classDef human fill:#dcfce7,stroke:#15803d,color:#111;
    classDef data fill:#e5e7eb,stroke:#4b5563,color:#111;
```

### Where each step lives

| Step | Type | Status | File |
|---|---|---|---|
| 1 Pre-check, 3 Gate | code | built | `src/gate.py` |
| 2 Retrieve | code | built | `src/retrieval.py` |
| 4 Resolve scope | code | built | `src/semantic_context.py`, `src/gate.py` (`parse_period`) |
| 5 Fill template, 7 Execute | code | built | `compute_metric` in `src/semantic_context.py`; read-only connection from `connect_readonly` |
| 6 Validate | code | built | `src/validator.py` (sqlglot): one `SELECT`, no write nodes, no table functions, certified tables only |
| 8 Build facts, 9 Phrase reply | code, LLM | built | `src/response.py` |
| All steps, end to end | code | built | `src/pipeline.py` (`ask()` returns a `PipelineResult`) |
| Screens | code | built | `app.py` (Streamlit chat), `src/cli.py` |

### Three safety layers

1. **Gate (English).** Declines writes, SQL typed into the question, row-level and personal-data requests, comparisons and trends, and uncertified tables. It is a denylist, so it can miss a new phrasing.
2. **Validator (SQL).** Even a certified template must pass: one `SELECT`, tables on the certified allowlist, no `INTO`, no table functions. A failure becomes a decline with the reason `invalid_sql`.
3. **Database.** A read-only DuckDB connection with external access off, so a write or a file read fails even if layers 1 and 2 are bypassed.

The guarantee does not depend on layer 1 being complete: only certified aggregate templates can ever run, so a request the gate misses gets a confirm or clarify, never a wrong or row-level answer.

### Turns, confirm and clarify

The gate has no memory. When it returns **confirm** or **clarify**, `app.py` shows one button per candidate metric (a confirm shows only the top suggestion). A click re-asks a fresh question that starts with the metric's full name, so the gate finds one exact match and still sees any month the user named. Chat history on screen is display only.

### The semantic layer file

`semantic_layer/metrics.yaml` is Ossie-shaped: datasets, fields, relationships, metrics and `ai_context` follow the Apache Ossie core spec (draft). It is not validated against Ossie's own tooling. Trust and behavior data lives in `nonportable_extensions`: `certified`, `owner`, `unit`, `period_type`, `default_period`, `source_tables`, `required_filters` and the certified `sql_template`. `required_filters` is descriptive: the filters themselves are written into the `sql_template`. `default_period` is only checked at load time; the code always defaults to the last full calendar month. The core expression is a simplified summary, because the spec does not define as-of-date or period logic. Today's date and data freshness are read from `data_freshness` at question time, never stored in the file. The loader checks every metric at startup and fails loudly.

## 3. Evaluation architecture (offline)

```mermaid
flowchart TB
    D["Dev set, 31 questions<br/>retrieval R1-R13, Ivan 8,<br/>Alvaro 10: used while tuning"]:::data
    H["Held-out set, 6 questions<br/>from a friend outside<br/>the team: frozen v1"]:::data
    G["Golden SQL, 3 queries<br/>written by hand,<br/>independent of the YAML"]:::data
    RUN["RUNNER [CODE]<br/>run_benchmark.py<br/>3 runs per question for s1-s3,<br/>s4 once (deterministic)"]:::code
    S1["s1 [LLM]<br/>schema only,<br/>LLM writes SQL"]:::llm
    S2["s2 [LLM]<br/>+ full YAML<br/>in the prompt"]:::llm
    S3["s3 [LLM]<br/>+ top 3 retrieved metrics<br/>of 116 (6 real, 110 look-alikes)"]:::llm
    S4["s4 [CODE]<br/>shipped path:<br/>gate + certified template"]:::code
    V["VALIDATOR [CODE]<br/>checks SQL from s1-s3 too;<br/>unsafe SQL is counted,<br/>never executed"]:::code
    OUT["ROWS<br/>one per setup x question x run:<br/>decision, SQL, value, tokens"]:::data
    SC["SCORING [CODE]<br/>outcome class, exact vs 3-class label,<br/>value vs golden, answered-when-should-decline,<br/>tokens, consistency"]:::code
    J["Reply quality<br/>rule-based grounding checks;<br/>human rubric; LLM judge only<br/>if it agrees with the humans"]:::human

    D --> RUN
    H --> RUN
    G --> SC
    RUN --> S1
    RUN --> S2
    RUN --> S3
    RUN --> S4
    S1 --> V
    S2 --> V
    S3 --> V
    V --> OUT
    S4 --> OUT
    OUT --> SC
    OUT --> J

    classDef code fill:#dbeafe,stroke:#1d4ed8,color:#111;
    classDef llm fill:#ffedd5,stroke:#c2410c,color:#111;
    classDef human fill:#dcfce7,stroke:#15803d,color:#111;
    classDef data fill:#e5e7eb,stroke:#4b5563,color:#111;
```

The same model runs in every setup, so only the help it gets changes. s1 to s3 answer "what does each kind of context add?". s4 is what we ship.

**Scoring rules** (details in [evaluation/README.md](../evaluation/README.md))

- **Hard failure:** the system answered when it should not have, or answered with a wrong number. This is the failure that matters most.
- **Soft failure:** it asked or declined when it should have done something else (including over-asking).
- **Exact vs 3-class label:** exact compares answer, clarify, confirm and decline. The baselines have no `confirm`, so a 3-class view (answer, ask, decline) compares all four setups fairly.
- **Value check:** where a golden value exists, the executed number must match it. The golden SQL is written by hand, independently of the templates, so it can catch template mistakes (otherwise the check would be circular).
- **Dev vs held-out** are reported separately. Held-out v1 is frozen before any gate fix; after we patched the gate on it, it became development data.
- **Rows are not independent samples** (6 held-out questions, 3 runs each), so we report counts, not significance.

**Reply quality** is scored separately from decisions: rule-based grounding checks (`score_response.py`, `run_response_eval.py`), a human rubric, and an LLM judge (`judge.py`, `run_judge_eval.py`) that stays only if it agrees with the human labels. The judge is exploratory: no judge results are reported yet.

## 4. Workflow or agent?

This is a **workflow**: the steps and branches are fixed in code, and the LLM has one bounded job in the shipped path (wording). It is **not an agent**, where the LLM decides its own next step or which tool to call. That is deliberate: for trusted business numbers, the choice between answering, asking and declining must be repeatable and testable.

Workflow patterns in this design:

- **Prompt chaining:** the runtime pipeline (retrieve, gate, fill, validate, execute, phrase).
- **Routing:** the gate sends each question to answer, clarify, confirm or decline, using code instead of an LLM classifier.
- **Evaluator-optimizer:** not implemented. The validator is a deterministic evaluator of LLM-written SQL in the baselines, but nothing feeds its error back to the model for another attempt, so there is no loop. It is listed under open questions as future work.

## 5. Open questions to brainstorm

1. **Where could agentic behavior add value without costing trust?** For example, a question needing two metrics ("is churn rising because of downgrades?") might need planning and several tool calls, with code still enforcing the rules.
2. **Memory and multi-turn.** Today the gate has no memory and the screen restates each pick as a fresh question. A real conversation would need follow-ups ("what about September?") and remembered choices, such as "churn means subscriber churn for this user".
3. **Retrieval fallback.** Embeddings (a local model) or an LLM-based retriever for paraphrases like R5, and how to keep the result as a suggestion that the user confirms.
4. **Questions with dimensions** ("churn by plan"). That needs parameterized templates, not just a metric and a date.
5. **Restricted data.** There is no access-control concept yet, so the "leaking restricted data" failure mode is untestable until we add one.
6. **Closed-set intent classifier.** Replace growing regexes with a classifier that only picks a route (answer, clarify, confirm, decline), fails closed, and runs only in the uncertain zone. It would never write SQL. Evaluate it on a new held-out set from an outside author.
7. **Self-reflection.** Should the response step check its own reply against the facts before sending (a check by code, or by a second LLM call)?
