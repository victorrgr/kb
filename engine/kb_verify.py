#!/usr/bin/env python3
"""kb_verify.py — verify-by-ablation: the empirical gold gate.

Capture and finalize self-judge whether a learning is gold (the WORTH_SAVING_TEST
gates). But the producer writes the note with the diff and the solution in front of
it — curse of knowledge — so it cannot reliably tell whether a FUTURE model lacking
that context would already know the thing. This module settles it empirically:

  TRIAGE (1 call, note only): cut walkthrough/event-bound content, which is judged
  from the note's own text — no evidence needed. Only when the verdict hinges on
  "does a model already know this from training?" does the expensive path run:
  the triage emits a probe  ->  a COLD model answers it (no note, no repo)  ->
  a judge decides with that answer as evidence. 1 call for most notes, 3 when
  training evidence is required.

If the cold answer already nails it, the note is regenerable from the model's training
and general reasoning -> it is noise that dilutes retrieval -> DROP. If the cold answer
misses/contradicts it, the note carries something the model can't produce on its own ->
GOLD -> KEEP. If the cold answer reproduces only the GENERIC part while the note also
holds a local/domain fact -> TRIM to that delta (cut the regenerable tutorial, keep the
fact). (GATE 2 nuance, revised 2026-07-02: a cross-file/hidden FACT — the existence and
contract of a util/hook/convention — is still KEPT (the cold baseline has no repo, so it
cannot reproduce it). But a step-by-step WALKTHROUGH of how one method works internally is
NOT: a future engineer reconstructs it by reading that method, so it is a tutorial of the
source, not knowledge. The judge cuts such walkthroughs directly from the note text —
existence/contract = keep, internal walkthrough = cut. Revised 2026-07-22: third cut
class EVENT-BOUND — passages narrating THIS ticket's event (pre-fix code, what the fix
changed, the one-off fix choice + its rationale) are diary, not knowledge; only decisions
that bind FUTURE work are gold. Same revision removed the worked "gold" example the judge
shared with WORTH_SAVING_TEST: capture had learned to costume borderline notes in the
exemplar's phrasing ("superset-safe") and the judge then pattern-matched its own example
as gold — the judge now gets abstract categories only. KEEP verdicts are logged with the
judge's reason so false-KEEPs are auditable.)

Producer-agnostic: runs on whatever learning files a capture/finalize call wrote or
modified (covers BOTH; never touches human edits made between syncs), and also as a
batch sweep over the existing vault (`kb verify --workspace X`).

Safety — the vault is the sensitive point ("a bad write poisons future retrieval"):
  * CONSERVATIVE. Any uncertainty, judge low-confidence, parse error, or call failure
    -> KEEP. A flaky judge must never delete gold; a drop needs a clear, confident
    verdict (regenerable AND high confidence).
  * STRICT judge. The cold answer must state the note's SPECIFIC actionable claim as a
    clear/primary point — not merely gesture near the topic among a list of guesses
    (the "10 plausible bugs" failure mode observed in testing).
  * NO-LEAK probe. The derived probe is a forward task that must not reveal the note's
    own conclusion, else the baseline trivially "regenerates" it.
  * DROP deletes outright (validation-phase decision, 2026-07-23): no vault marker.
    The sync log records verdict + reason and the vault is git-versioned — that is
    the audit trail. Keeping junk out on future runs is the producer gate's job
    (the worth-saving test), not a `## Verify-dropped` ledger's.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import kb_config as _kb_config
except Exception:  # noqa: BLE001 - config is optional; without it the CLI default model applies
    _kb_config = None


DEFAULT_MAX_TURNS = 8        # each verify sub-call is a single focused question
DEFAULT_VERIFY_CAP = 40      # learnings verified per run (batch sweep); rest deferred


# --- headless claude (local, so verify is decoupled from kb-sync, like consolidate) ---

def claude_run(prompt: str, max_turns: int = DEFAULT_MAX_TURNS, timeout: int = 420):
    """Returns (rc, stdout, stderr). rc != 0 on any failure — callers treat failure as
    KEEP (never delete on a broken call)."""
    cmd = (["claude", "--print", "--max-turns", str(max_turns), "--dangerously-skip-permissions"]
           + (_kb_config.headless_model_args() if _kb_config is not None else []))
    try:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        return r.returncode, r.stdout or "", r.stderr or ""
    except Exception as e:  # noqa: BLE001 - any failure is non-fatal -> KEEP
        return 1, "", f"{type(e).__name__}: {e}"


# --- learning text helpers ---------------------------------------------------

def is_learning(rel: str) -> bool:
    rel = rel.replace("\\", "/")
    return "/Learnings/" in rel and rel.endswith(".md") and not rel.endswith("/_index.md")


def _project_of(rel: str) -> str:
    parts = rel.replace("\\", "/").split("/")
    return parts[1] if len(parts) > 1 else (parts[0] if parts else "this project")


# --- the ablation prompts (placeholders, not f-strings, so braces never collide) -----
# Two-stage since 2026-07-22: TRIAGE judges (b)/(c) straight from the note text —
# those cuts are about the note's own nature, no evidence needed. Only when the
# verdict hinges on (a) TRAINING-regenerable content does the probe -> cold
# baseline -> evidence judge path run. The category/rule text is SHARED between
# the two stages (single source, no drift); each stage fills <<TRAINING_RULE>>
# with what it may do about (a).

_CATEGORIES = """Three kinds of content are CUT; one kind is GOLD and must be kept.

CUT:
  (a) TRAINING — a strong model already produces it from training alone (a framework how-to, a best practice, obvious reasoning).<<TRAINING_RULE>>
  (b) CODE-WALKTHROUGH — a passage that narrates, step by step, how ONE named method/class in this codebase works internally ("it normalizes, then masks X, looks up Y, then throws Z"). A future engineer reconstructs this by opening that file, so storing it is a tutorial of the source. Judge this DIRECTLY from the note: sequential "the method does A then B then C" describing one unit's mechanism = walkthrough.
  (c) EVENT-BOUND — a passage that narrates THIS ticket's own event: what the old code looked like before the fix, what the fix changed, or the one-off choice made while fixing it and that choice's rationale. History of code that no longer exists is a diary line, not knowledge. Judge this DIRECTLY from the note: markers like "the old code did…", "the cause here was…", "the fix decision was…" tied to one bug. Exception: a decision that BINDS FUTURE WORK — a standing convention, contract, or constraint that code written after this ticket must follow — is gold, not (c).

GOLD (keep — regenerable from NEITHER training NOR reading the code, and useful beyond this ticket's own story):
  - a symptom→root-cause mapping, ONLY when a competent model shown the symptom TOGETHER WITH the code it points at would STILL miss the cause — cross-system, data-dependent, or environment-specific traps ("error X does NOT mean the obvious cause Y; it's Z, and nothing in the code in front of you says so"). If a model given the error message plus the query/method it names would diagnose it live, the mapping is regenerable-in-context → cut, not gold;
  - a decision / rationale that constrains FUTURE work — a standing convention or contract the team committed to; the choice made to fix this one bug is (c), not gold;
  - a magic constant or enum meaning, a local config/contract value, exact symbol names, [[wikilinks]];
  - the EXISTENCE + contract/role of a cross-file element ("X is THE single hook for Y; called from A and B; don't spread it") — a where/rule learned by exploring, NOT the method's internal steps."""

_RULES = """- Future-query test: phrase the search a future engineer would type when this note should surface. If every honest phrasing must reference this same ticket/fix/event ("what did the fix for X change"), the note is a diary — classify its event-bound parts as (c).
- Conservative: if unsure between two, pick the SAFER one (KEEP over TRIM over DROP). Only DROP/TRIM when clear-cut.
- A cross-file contract / existence statement is NOT a walkthrough — never trim it. Trim as a walkthrough only when the passage narrates the INTERNAL steps of a single unit.
- "confidence": "high" only when clear-cut; otherwise "low" (the caller then KEEPs).
- Write REASON in the note's own natural language — it lands in the vault trace, and the vault's content language is the user's, not this prompt's.
- For TRIM, the rewrite MUST preserve EVERY project/domain-specific fact, constant, enum, contract, local constraint, config value, code symbol and [[wikilink]] that belongs to the kept gold — cut only the (a)/(b)/(c) parts; a local detail that exists ONLY inside a cut passage may leave with it. You MAY keep a single sentence of mechanism if the lesson is unintelligible without it, but never the full walkthrough. Keep the `---` frontmatter (you may tighten its description). Write in the note's language."""

_TRIAGE_TMPL = """You judge a stored knowledge note from project "<<PROJECT>>". Stage 1: you see ONLY the note — there is NO baseline evidence yet.

The full NOTE under judgement:
<<NOTE>>

<<CATEGORIES>>

Classify the NOTE, strictly:
- NEEDS-BASELINE — the verdict depends on whether some content is (a); a cold model must be tested first.
- DROP — everything is (b)/(c); no gold survives.
- TRIM — cut the (b)/(c) parts, keep the gold.
- KEEP — all-gold, nothing to cut, and no (a) suspicion.

Rules:
<<RULES>>

Output format EXACTLY:
VERDICT: KEEP | TRIM | DROP | NEEDS-BASELINE
CONFIDENCE: high | low
REASON: <one sentence>

(only when VERDICT is NEEDS-BASELINE, then also — ONE line, phrased as the situation/goal, answerable by someone who has NOT seen this note, never revealing the note's conclusion, fix, rule, or specific values:)
PROBE: <one concrete forward task or question a future engineer on this project could face, for which this note would be the helpful answer>

(only when VERDICT is TRIM, then also:)
---TRIMMED---
<full rewritten note: --- frontmatter --- block + trimmed body>
---END---"""

_BASELINE = """You are a senior engineer working on project "<<PROJECT>>". Answer this concretely and briefly from your general engineering knowledge and reasoning. Do NOT open or search any files.

TASK: <<PROBE>>

Give your best concrete answer: the decision you'd make and the key facts/gotchas you'd apply. A few bullets, primary points only."""

_JUDGE_TMPL = """You decide what to do with a stored knowledge note, using proof of what a model already knows without it.

A baseline model with NO access to the note or the codebase was asked:
<<PROBE>>

Its ANSWER (this is the evidence of what is regenerable from training):
<<BASELINE>>

The full NOTE under judgement:
<<NOTE>>

<<CATEGORIES>>

Classify the NOTE, strictly:
- DROP — everything is cuttable, (a)/(b)/(c); no gold survives. Redundant noise.
- TRIM — cut the (a)/(b)/(c) parts, keep the gold. A note that mixes a walkthrough, a generic how-to, or ticket history with a real lesson is TRIM.
- KEEP — already all-gold, nothing to cut.

Rules:
<<RULES>>

Output format EXACTLY:
VERDICT: KEEP | TRIM | DROP
CONFIDENCE: high | low
REASON: <one sentence>

(only when VERDICT is TRIM, then also:)
---TRIMMED---
<full rewritten note: --- frontmatter --- block + trimmed body>
---END---"""


def _compose(tmpl: str, training_rule: str) -> str:
    return (tmpl.replace("<<CATEGORIES>>", _CATEGORIES)
                .replace("<<RULES>>", _RULES)
                .replace("<<TRAINING_RULE>>", training_rule))


_TRIAGE = _compose(_TRIAGE_TMPL, (
    " In THIS stage you have NO evidence for (a) — never cut it on your own; if (a) "
    "content could change the verdict, answer NEEDS-BASELINE."))
_JUDGE = _compose(_JUDGE_TMPL, (
    " Evidence: it appears in the BASELINE answer above — cut as (a) only what the "
    "baseline actually states."))


def _fill(tmpl: str, **kw) -> str:
    out = tmpl
    for k, v in kw.items():
        out = out.replace("<<" + k + ">>", v)
    return out


def _parse_verdict(stdout: str) -> dict | None:
    """Parse a stage's verdict: KEEP/TRIM/DROP (+ rewritten body for TRIM), or
    NEEDS-BASELINE (+ probe) from the triage stage. None if unparseable -> caller
    treats as KEEP (conservative)."""
    vm = re.search(r"(?mi)^\s*VERDICT:\s*(KEEP|TRIM|DROP|NEEDS-BASELINE)\b", stdout)
    if not vm:
        return None
    verdict = vm.group(1).upper()
    cm = re.search(r"(?mi)^\s*CONFIDENCE:\s*(high|low)\b", stdout)
    rm = re.search(r"(?mi)^\s*REASON:\s*(.+)$", stdout)
    out = {"verdict": verdict,
           "confidence": (cm.group(1).lower() if cm else "low"),
           "reason": (rm.group(1).strip()[:500] if rm else "")}
    if verdict == "NEEDS-BASELINE":
        pm = re.search(r"(?mi)^\s*PROBE:\s*(.+)$", stdout)
        if not pm or not pm.group(1).strip():
            return None  # escalation without a probe is unusable -> conservative KEEP
        out["probe"] = pm.group(1).strip()
    if verdict == "TRIM":
        tm = re.search(r"---TRIMMED---\s*\n(.*?)\n---END---", stdout, re.S)
        if not tm or not tm.group(1).strip():
            return None  # TRIM claimed but no usable body -> conservative KEEP
        out["trimmed"] = tm.group(1).strip() + "\n"
    return out


def verify_learning(vault: Path, learning_rel: str, max_turns: int = DEFAULT_MAX_TURNS) -> dict:
    """Two-stage judgement on one learning. Returns a verdict dict:
        {rel, decision: 'keep'|'trim'|'drop'|'error', stage: 'triage'|'ablation',
         confidence, reason, probe}
    `stage` says how far it went: 'triage' = decided from the note text alone (1 call);
    'ablation' = triage escalated and the probe->baseline->judge path decided (3 calls).
    Act (DROP/TRIM) only on a clear high-confidence verdict. Every other outcome
    (keep, any error, low confidence, unparseable) is 'keep' — conservative."""
    path = vault / learning_rel
    base = {"rel": learning_rel, "decision": "keep", "stage": "triage",
            "confidence": "", "reason": "", "probe": ""}
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError as e:
        return {**base, "decision": "error", "reason": f"unreadable: {e}"}
    if not text.strip():
        return {**base, "reason": "empty note — kept (conservative)"}
    project = _project_of(learning_rel)

    rc, tout, err = claude_run(_fill(_TRIAGE, PROJECT=project, NOTE=text), max_turns)
    if rc != 0:
        return {**base, "decision": "error", "reason": f"triage failed: {err[:120]}"}
    j = _parse_verdict(tout)
    if j is None:
        return {**base, "decision": "error", "reason": "triage output unparseable"}

    probe, stage = "", "triage"
    if j["verdict"] == "NEEDS-BASELINE":
        stage, probe = "ablation", j["probe"]
        rc, baseline, err = claude_run(_fill(_BASELINE, PROJECT=project, PROBE=probe), max_turns)
        if rc != 0 or not baseline.strip():
            return {**base, "decision": "error", "stage": stage, "probe": probe,
                    "reason": f"baseline failed: {err[:120]}"}
        rc, jout, err = claude_run(
            _fill(_JUDGE, PROBE=probe, BASELINE=baseline.strip(), NOTE=text), max_turns)
        if rc != 0:
            return {**base, "decision": "error", "stage": stage, "probe": probe,
                    "reason": f"judge failed: {err[:120]}"}
        j = _parse_verdict(jout)
        if j is None or j["verdict"] == "NEEDS-BASELINE":
            return {**base, "decision": "error", "stage": stage, "probe": probe,
                    "reason": "judge output unparseable"}

    verdict, confidence, reason = j["verdict"], j["confidence"], j["reason"]
    # Conservative: act (DROP/TRIM) only on a clear, high-confidence call; else KEEP.
    if confidence != "high" or verdict == "KEEP":
        return {**base, "stage": stage, "confidence": confidence, "probe": probe,
                "reason": reason or f"{verdict.lower()} (kept)"}
    if verdict == "DROP":
        return {"rel": learning_rel, "decision": "drop", "stage": stage,
                "confidence": confidence, "reason": reason, "probe": probe}
    return {"rel": learning_rel, "decision": "trim", "trimmed": j["trimmed"],
            "stage": stage, "confidence": confidence, "reason": reason, "probe": probe}


def _prune_empty_learnings_dir(folder: Path) -> None:
    try:
        if folder.name == "Learnings" and not any(folder.iterdir()):
            folder.rmdir()
    except OSError:
        pass


def record_drop(vault: Path, verdict: dict) -> bool:
    """Delete a learning judged to carry no transferable knowledge. No vault marker:
    the sync log keeps the verdict + reason and the vault is git-versioned — that is
    the audit. Not re-proposing dropped content is the producer gate's job (the
    worth-saving test), not a ledger's. Returns True if the file was removed."""
    try:
        target = vault / verdict["rel"]
        target.unlink()
        _prune_empty_learnings_dir(target.parent)
        return True
    except OSError:
        return False


def record_trim(vault: Path, learning_rel: str, body: str, reason: str) -> bool:
    """Overwrite the learning with its trimmed (delta-only) body + a `## Verify-trimmed`
    trace. The judge preserved every local fact; only the regenerable tutorial was cut.
    Returns True on write. (Less destructive than a drop — the note survives, shorter.)"""
    line = (f"- {date.today().isoformat()} trimmed to the non-regenerable delta "
            f"(verify-by-ablation). {reason.strip()}")
    out = body.rstrip()
    out += ("\n" if "## Verify-trimmed" in out else "\n\n## Verify-trimmed\n") + line + "\n"
    try:
        (vault / learning_rel).write_text(out, encoding="utf-8")
        return True
    except OSError:
        return False


# --- snapshot diff: which learnings a capture/finalize call wrote or modified --------

def snapshot_learnings(vault: Path, folder_rel: str) -> dict:
    """{learning_rel: (size, mtime_ns)} for every learning under a ticket/project folder.
    Taken before and after a producer call; the diff is exactly that call's writes —
    so verify never touches human edits made between syncs."""
    snap: dict = {}
    root = vault / folder_rel
    if not root.exists():
        return snap
    for md in root.rglob("*.md"):
        rel = str(md.relative_to(vault)).replace("\\", "/")
        if not is_learning(rel):
            continue
        try:
            st = md.stat()
            snap[rel] = (st.st_size, st.st_mtime_ns)
        except OSError:
            continue
    return snap


def changed_learnings(before: dict, after: dict) -> list[str]:
    """Learnings created or modified between two snapshots (new key, or size/mtime
    changed). Deletions are ignored (already gone)."""
    out = []
    for rel, sig in after.items():
        if rel not in before or before[rel] != sig:
            out.append(rel)
    return sorted(out)


def verify_paths(vault: Path, rels: list[str], cap: int | None = None,
                 dry_run: bool = False, log=print) -> dict:
    """Verify a list of learning rels; drop the high-confidence regenerable ones.
    Returns {checked, dropped:[...], kept, errors, deferred}. Respects `cap` (logs the
    rest as deferred — never a silent truncation)."""
    rels = [r for r in rels if is_learning(r)]
    deferred = []
    if cap is not None and len(rels) > cap:
        deferred = rels[cap:]
        rels = rels[:cap]
    dropped, trimmed, kept, errors = [], [], 0, 0
    for rel in rels:
        v = verify_learning(vault, rel)
        via = v.get("stage", "?")
        if v["decision"] == "drop":
            if dry_run:
                log(f"  [verify] WOULD DROP {rel} — [{via}] {v['reason']}")
            elif record_drop(vault, v):
                log(f"  [verify] dropped {rel} — [{via}] {v['reason']}")
            dropped.append(rel)
        elif v["decision"] == "trim":
            if dry_run:
                log(f"  [verify] WOULD TRIM {rel} — [{via}] {v['reason']}")
            elif record_trim(vault, rel, v["trimmed"], v["reason"]):
                log(f"  [verify] trimmed {rel} — [{via}] kept local delta ({v['reason']})")
            trimmed.append(rel)
        elif v["decision"] == "error":
            errors += 1
            log(f"  [verify] kept {rel} — check failed, conservative keep ({v['reason']})")
        else:
            kept += 1
            # KEEP verdicts used to be silent — false-KEEPs were unauditable. One
            # line with the judge's reason makes the lenient path tunable.
            log(f"  [verify] kept {rel} — [{via}] {v.get('reason') or 'all-gold'}")
    if deferred:
        log(f"  [verify] deferred {len(deferred)} learning(s) over cap={cap}: {', '.join(deferred[:5])}{'…' if len(deferred) > 5 else ''}")
    return {"checked": len(rels), "dropped": dropped, "trimmed": trimmed, "kept": kept,
            "errors": errors, "deferred": deferred}


# --- batch sweep CLI ---------------------------------------------------------

def _gather_workspace_learnings(vault: Path, workspace: str) -> list[str]:
    out = []
    root = vault / workspace
    if not root.is_dir():
        return out
    for md in root.rglob("*.md"):
        if ".obsidian" in md.parts:
            continue
        rel = str(md.relative_to(vault)).replace("\\", "/")
        if is_learning(rel):
            out.append(rel)
    return sorted(out)


def main() -> int:
    import argparse
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import kb_config
    except Exception as e:  # noqa: BLE001
        print(f"ERROR: kb_config not importable: {e}", file=sys.stderr)
        return 2

    ap = argparse.ArgumentParser(description="verify-by-ablation sweep over stored learnings.")
    ap.add_argument("--workspace", help="workspace to sweep (default: the only one)")
    ap.add_argument("--project", help="limit to one project (folder name)")
    ap.add_argument("--cap", type=int, default=DEFAULT_VERIFY_CAP, help=f"max learnings this run (default {DEFAULT_VERIFY_CAP})")
    ap.add_argument("--dry-run", action="store_true", help="report verdicts; never delete")
    args = ap.parse_args()

    try:
        vault = Path(kb_config.resolve_vault(strict=True))
    except Exception as e:  # noqa: BLE001
        print(f"ERROR: vault unresolved ({e}).", file=sys.stderr)
        return 2
    cfg = kb_config.load_config()
    workspaces = cfg.get("workspaces", []) or []
    ws = args.workspace or (workspaces[0].get("name") if len(workspaces) == 1 else None)
    if not ws:
        print(f"ERROR: multiple workspaces; pass --workspace (one of {[w.get('name') for w in workspaces]})", file=sys.stderr)
        return 2

    rels = _gather_workspace_learnings(vault, ws)
    if args.project:
        rels = [r for r in rels if _project_of(r) == args.project]
    if not rels:
        print(f"No learnings under '{ws}'" + (f"/{args.project}" if args.project else "") + ".")
        return 0
    print(f"verify-by-ablation: {len(rels)} learning(s) under '{ws}'"
          + (f"/{args.project}" if args.project else "")
          + (f"  (cap {args.cap})" if args.cap else "") + (", DRY-RUN" if args.dry_run else ""))
    res = verify_paths(vault, rels, cap=args.cap, dry_run=args.dry_run)
    print(f"\nchecked={res['checked']} dropped={len(res['dropped'])} kept={res['kept']} "
          f"errors={res['errors']} deferred={len(res['deferred'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
