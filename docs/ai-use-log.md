# AI-use log

Required for the final submission: which AI tools the team used, how they supported the work, and how suggestions were verified, modified, or rejected. Add an entry the same day you use a tool.

| Date | Tool | What it was used for | What we verified, changed, or rejected |
|---|---|---|---|
| 2026-11-29 | Claude | Drafted adversarial test cases I1-I8 and the ethics and risk notes | Ran each case through the current gate to confirm it reaches the stage it targets (reworded MRR cases that hit the snapshot decline first); reviewed expected behaviors and bullets |
| 2026-11 to 2026-12 | Claude (Anthropic) | Thinking partner for architecture: explained papers and blog posts we collected on data agents and text-to-SQL, compared trade-offs (workflow vs agent, certified templates, gate design) | We chose the design ourselves; every claim about a paper or tool was checked against the source before it went into the project |
| 2026-11 to 2026-12 | Claude (Anthropic) | Code and repository: structured the folders and code, built the Streamlit app from our specifications, drafted prompt wording, changelogs and test cases | Ran the test suite (246 passed, 2 expected failures); ran every adversarial case through the real gate; corrected claims that did not match the code (a retry loop and an "alert" that do not exist, changelog evidence we did not have); deferred larger refactors and the I5 fix |
| 2026-12 | Claude (Anthropic) | Presentation slides for the video, built from our content and outline | Read and edited the slides; checked every number against the committed results files |

> Entries dated "2026-11 to 2026-12" were written at submission from our records, not on the day of use. They describe how the team used Claude across the project.
