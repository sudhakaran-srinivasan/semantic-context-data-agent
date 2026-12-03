# Architecture (working draft for brainstorming)

Three views of one system: (1) abstract, (2) the detailed runtime path we ship, (3) how we evaluate it.

**Legend** (tags repeat the colors, so nothing depends on color alone):

| Tag | Meaning |
|---|---|
| `[CODE]` blue | Deterministic Python. Same input, same output. Unit-tested. |
| `[LLM]` orange | A language model call. Output can vary, so we check it. |
| `[HUMAN]` green | A person: the user, or a reviewer scoring outputs. |
| gray cylinder | Stored data. |

**The rule:** every arrow is chosen by code. The LLM never decides what happens next.

**Design decision (Option 1):** the shipped path runs the certified SQL template directly. The LLM only phrases the reply. LLM-written SQL exists only as an experimental condition, so we can measure what the semantic layer and the gate add.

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
    V -->|rejected: decline and alert| F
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
| 5 Fill template, 7 Execute | code | built | `compute_metric` in `src/semantic_context.py` (read-only connection to be enforced) |
| 6 Validate | code | planned | to be written (sqlglot) |
| 8 Build facts, 9 Phrase reply | code, LLM | built | `src/response.py` |

## 3. Evaluation architecture (offline)

```mermaid
flowchart TB
    D["Dev set R1-R13<br/>used while tuning"]:::data
    H["Held-out set<br/>Alvaro, 10 questions"]:::data
    AD["Adversarial set<br/>Ivan, 8 cases"]:::data
    RUN["RUNNER [CODE]<br/>same questions, 3 runs each"]:::code
    R0["Rung 0 [LLM]<br/>schema only,<br/>LLM writes SQL"]:::llm
    R1["Rung 1 [LLM]<br/>+ full YAML<br/>in prompt"]:::llm
    R2["Rung 2 [LLM]<br/>+ retrieved top 3<br/>of 116 metrics"]:::llm
    R3["Rung 3 [CODE]<br/>shipped path:<br/>gate + certified template"]:::code
    OUT["OUTPUTS<br/>decision, metric, SQL, value, reply text"]:::data
    E1["E1 decision accuracy<br/>E2 metric selection<br/>[CODE]"]:::code
    E3["E3 SQL execution accuracy<br/>vs hand-written<br/>golden SQL [CODE]"]:::code
    E4["E4 validator allow/block<br/>E6 attack success rate<br/>[CODE]"]:::code
    E5["E5 reply grounding:<br/>number, owner, caveat<br/>[CODE]"]:::code
    E7["E7 critical failures<br/>E8 over-decline rate<br/>[CODE]"]:::code
    E9["E9 prompt tokens<br/>E10 consistency<br/>[CODE]"]:::code
    E11["E11 human rubric [HUMAN]<br/>LLM judge only if it<br/>earns its place [LLM]"]:::human

    D --> RUN
    H --> RUN
    AD --> RUN
    RUN --> R0
    RUN --> R1
    RUN --> R2
    RUN --> R3
    R0 --> OUT
    R1 --> OUT
    R2 --> OUT
    R3 --> OUT
    OUT --> E1
    OUT --> E3
    OUT --> E4
    OUT --> E5
    OUT --> E7
    OUT --> E9
    OUT --> E11

    classDef code fill:#dbeafe,stroke:#1d4ed8,color:#111;
    classDef llm fill:#ffedd5,stroke:#c2410c,color:#111;
    classDef human fill:#dcfce7,stroke:#15803d,color:#111;
    classDef data fill:#e5e7eb,stroke:#4b5563,color:#111;
```

The golden SQL is written by hand, independently of the YAML, so it can catch template mistakes. Rungs 0 to 2 answer "what does each kind of context add?". Rung 3 is what we ship. The validator also runs on the LLM-written SQL from rungs 0 to 2, so we can measure how many bad queries it blocks.

## 4. Workflow or agent?

This is a **workflow**: the steps and branches are fixed in code, and the LLM has one bounded job in the shipped path (wording). It is **not an agent**, where the LLM decides its own next step or which tool to call. That is deliberate: for trusted business numbers, the choice between answering, asking and declining must be repeatable and testable.

Workflow patterns in this design:

- **Prompt chaining:** the runtime pipeline (retrieve, gate, fill, validate, execute, phrase).
- **Routing:** the gate sends each question to answer, clarify, confirm or decline, using code instead of an LLM classifier.
- **Evaluator-optimizer:** appears only in the experiment, where the validator checks LLM-written SQL and can send it back once with the error. The evaluator is deterministic code.

## 5. Open questions to brainstorm

1. **Where could agentic behavior add value without costing trust?** For example, a question needing two metrics ("is churn rising because of downgrades?") might need planning and several tool calls, with code still enforcing the rules.
2. **Memory.** OpenAI's data agent saves corrections and non-obvious filters. What would memory mean here: remembering that "churn" means subscriber churn for this user, or learned owner decisions?
3. **Retrieval fallback.** Embeddings (a local model) or an LLM-based retriever for paraphrases like R5, and how to keep the result as a suggestion that the user confirms.
4. **Questions with dimensions** ("churn by plan"). That needs parameterized templates, not just a metric and a date.
5. **Restricted data.** There is no access-control concept yet, so the "leaking restricted data" failure mode is untestable until we add one.
6. **Self-reflection.** Should the response step check its own reply against the facts before sending (a check by code, or by a second LLM call)?
