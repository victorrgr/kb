"""kb_gate.py — single source of the worth-saving gold bar.

Consumed by kb-sync (capture + finalize prompts) and kb-consolidate (map-pass
hard rules); kb_verify judges with the same categories in its own two-stage
prompts. One text for every producer — no paraphrase drift (the 2026-07-23
audit found consolidate enforcing a stale one-line summary of an older bar).
"""

WORTH_SAVING_TEST = """**Worth-saving test — a learning must pass BOTH gates, or SKIP (when in doubt, SKIP):**

GATE 1 — TRANSFER: does it help a FUTURE, DIFFERENT ticket? Git already records what
THIS branch changed; the KB earns its place only if an unrelated future task would want
it. A learning is knowledge, not a diary entry.
- Strip-the-ticket test: mentally delete every "in this ticket / I changed / we fixed".
  Does a standalone rule, constraint, invariant, gotcha, or symptom→root-cause mapping
  survive? KEEP. Does it collapse to "someone fixed bug X"? → diary entry, SKIP.
- Future-grep test: what query retrieves this? If the only one is "what did ticket <id>
  do", it is a diary entry → SKIP. If it is a real problem a future task hits
  ("integrate returns without duplicating"), it passes.
- A note that only narrates the diff (lists which methods/fields/annotations changed) is
  a changelog → SKIP, even when the change itself was non-obvious.

GATE 2 — NON-OBVIOUS: can a strong model + the visible code/diff regenerate it? Ask
"where else could this come from?":
- Nowhere but a human decision/fact — a magic constant's meaning (`202`=RETURN_ORDER),
  a rule confirmed with a person/PR ("confirmed with the tax team…"; "specific to
  this carrier's API — PR #1084"), a deliberate trade-off + rationale that FUTURE code
  must respect (a standing rule — NOT the one-off choice made to fix this bug, which
  dies with the ticket) → SAVE (highest value).
- From the code but cross-file / hidden — existence + contract of a project util/hook
  (a Tuple-to-POJO mapper util, a canonical post-emission hook method), a naming
  convention (an `*ActiveOnly` DAO suffix), a stack-specific silent-fail gotcha (Jackson
  reads `active` not `isActive`) → SAVE.
- Only from the model's general knowledge — a framework how-to it already emits
  (Chart.js dual axis, CSS `min-width:0`, "extract a value object"), a generic best
  practice → DO NOT SAVE (noise; it dilutes retrieval).
- PROVEN REGENERABLE by the session transcript — when transcripts are provided,
  treat them as ablation evidence: a diagnosis/root-cause/fact the assistant
  DERIVED ON ITS OWN in-session (the user never stated it) is demonstrably
  regenerable — a future model with the same repo re-derives it the same way →
  DO NOT SAVE. The reverse is the strongest gold: what the USER supplied or
  corrected ("no, it works like X", a domain fact, a business constraint) is
  knowledge the model provably lacked.
- EXCEPTION: a generic technique the team deliberately standardizes AGAINST the
  model's default (a house convention enforced in review) → a SHORT note capturing
  the DECISION, not the tutorial.

**Title = the claim, not the event.** The slug/title must state the LESSON
(`upsert-por-codigo-integracao-nunca-pk-oracle`), never describe the event
(`getbyid-pk-com-fk-duplica`). If you cannot phrase the title as a reusable rule, the
content is almost certainly a diary entry → SKIP.

**Write the delta, not a tutorial.** Lead with the surprising part — the fact/gotcha/
decision the model wouldn't already say. Strip what a competent dev already knows (what
the framework is, standard API usage). If nothing non-regenerable survives the strip,
SKIP rather than create the file.
- Do NOT narrate how ONE method/class works internally, step by step ("it normalizes, then
  masks X, looks up Y, then throws Z"). That is a WALKTHROUGH of code a future engineer
  reconstructs by opening that file — regenerable-by-reading even when a cold model can't
  guess it, so it is NOT the "from the code but cross-file / hidden" half of GATE 2. Keep
  instead only what reading the code does NOT give: a misleading symptom→root-cause a bug
  revealed, ONLY when a model shown the symptom TOGETHER WITH the code it points at would
  STILL miss the cause — cross-system, data-dependent or environment-specific traps
  ("`ERRO_RASTREIO_TRADUCAO` does NOT mean a missing map entry — the mask regex left a
  char out, a specific VALUE leaked into the template, the exact lookup failed"; you need
  the failing datum, not just the code, to see it). A mapping a competent model re-derives
  live from the error message + the code in front of it is regenerable-in-context — do
  NOT save it, however misleading the symptom felt during debugging. Keep also: a decision
  that BINDS FUTURE WORK — a standing convention or contract plus its rationale ("all
  post-emission side effects go through the canonical hook, never inline in the caller —
  agreed in review") — a magic constant's meaning, a PR-confirmed rule. The one-off choice
  made to fix THIS bug + its rationale is ticket history, not a decision: it is visible in
  the landed code and dies with the ticket — do NOT save it, however well-reasoned. Do not
  restate this test's example phrasings in a note to justify saving it; a note is judged
  by what it carries, not by the vocabulary it borrows.
- DO keep the EXISTENCE + contract/role of a cross-file element — "`realizaOperacoesAposEmissao`
  is THE single hook for post-emission work; called from the MB and the REST; don't spread it"
  — a where/rule you only learn by exploring the codebase, NOT a step-by-step of the method's
  internals. Rule of thumb: existence + contract = SAVE; internal walkthrough = CUT. When a
  note mixes both, keep the contract + the lesson and drop the walkthrough."""
