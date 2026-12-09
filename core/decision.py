"""AutoLearn Pro core — model-driven learning decisions (R6, group A).

Honest architecture note (do not remove): the executor is deterministic
Python; it cannot "understand" anything. The model that drives the loop
(the driving Muse turn, or any later model adapter) is the learner. This
module owns only the *seam* between the two:

  - build_decision_request(): at the end of a round, the executor writes a
    decision request (checkpoint summary, covered goals, uncovered gaps,
    practice failures, evidence conflicts, resource remainder). It contains
    no answers, no sealed material and no holdout paths.
  - validate_proposal(): a driver proposal (a task list, each item with a
    goal, a rationale and an expected benefit) is schema-checked here
    before anything is enqueued. A proposal that fails validation enqueues
    nothing.
  - append_decision(): every round's decision — model proposal, rule
    fallback, or refusal — is recorded as one machine-readable line in
    runs/<run-id>/decisions.jsonl plus a human-readable entry in
    runs/<run-id>/DECISIONS.md, with the decision, the expected benefit,
    the actual result, the feedback, and the next-round strategy.

Goal coverage (assess_goals): a contract may declare `learning_goals`
[{id, description, keywords:[...]}]. A goal is covered when a knowledge
unit committed by THIS run (checkpoint knowledge_committed) has a claim
containing any of its keywords (case-insensitive substring). Coverage is
deliberately keyword-mechanical so any reader can re-derive it from the
domain file; it is not a model judgement. Contracts without
learning_goals have no goal coverage (coverage == None) and the old
QUEUE_EMPTY behaviour is unchanged.

Five evidence levels (R7, group A) — assess_goal_levels. The ladder is
CUMULATIVE: a goal is at level L only when the evidence for L and for
every level below L holds. A higher-level evidence record on its own
never lifts the goal past a missing lower rung (e.g. a VALIDATED unit
from a fact_check alone leaves the goal at UNDERSTOOD, capped by the
missing applied practice; the cap is reported, not hidden):

  COVERED     a unit committed by THIS run matches a goal keyword
              (the claim is recorded, nothing more).
  UNDERSTOOD  COVERED + a PASSED practice step bound to the goal in
              this run (any task_type; a fact_check pass means the
              learner could reproduce the fact from the seed).
  PRACTICED   UNDERSTOOD + a PASSED *applied* practice step bound to
              the goal in this run: task_type other than fact_check
              (transposition, chord_spelling, voicing_range, ...), or
              a practice with no task_type — adapters without distinct
              applied task types (generic_research) count a passed
              corroboration practice as applied evidence, because it
              required gathering and checking >=2 independent sources.
  VALIDATED   PRACTICED + a covering unit committed by this run whose
              zone is VALIDATED in the domain file now (adapter-verified
              practice commit, or a unit promoted through the admission
              gate during the run).
  TRANSFERRED VALIDATED + a PASSED transfer-flagged practice bound to
              the goal in this run (item transfer=true with a
              transfer_context naming the unseen material / new context
              the knowledge was applied to).
              R8-B: the goal record also carries transfer_evidence_status
              (verified / self-asserted-only / invalid / none, see
              core/transfer.py). RC1-C decision (2026-12-08, group C):
              the verified-transfer gate is ON BY DEFAULT — only a
              transfer whose unseen-evidence record validates lifts the
              goal to TRANSFERRED; a self-asserted transfer leaves the
              goal at VALIDATED with capped_by TRANSFERRED and the
              status labelled self-asserted-only. A contract may
              explicitly opt OUT with require_verified_transfer=false,
              restoring the R7 semantics (self-asserted counts, still
              labelled). A missing flag no longer means opt-out.
              Basis: R8 left the gate opt-in and the R8-E runs then
              recorded TRANSFERRED goals whose filed evidence
              re-validated as invalid (domain-file self-reference) —
              the level was asserting more than the evidence supported.
              Default-on makes TRANSFERRED mean "verified transfer",
              and the explicit opt-out keeps legacy contracts runnable
              without silently re-labelling their self-asserted
              transfers as verified: old data is distinguished by
              transfer_evidence_status on every goal record, and
              historical finalize records are never rewritten.

A goal declares its bar in `required_level` (default COVERED, so
contracts that do not opt in behave exactly as in R6). A contract whose
goals require PRACTICED or above NEVER stops at GOAL_COVERED on
recorded claims alone: classify_stop reports GOAL_UNCOVERED while any
goal is below its required level, and the model-driven loop must keep
proposing practice instead of stopping. This is the R6 lesson
(LEARN-VELMORA-001-r1 stopped at 12/12 COVERED with its round-3
fact_check probes never executed) made structural.

Queue-drained vs goal-met (used by bin/autolearn.py classify_stop):
  - queue empty + any goal below its required_level -> GOAL_UNCOVERED
    (not TARGET_MET; "covered" alone does not count when the contract
    requires PRACTICED or above — R7)
  - queue empty + every goal at/above its required_level -> GOAL_COVERED
    (stop is allowed)
  - queue empty + no goals declared -> QUEUE_EMPTY (unchanged)
Only GOAL_COVERED (or TARGET_MET / budget exhaustion) allows stopping;
GOAL_UNCOVERED must trigger one model-proposal attempt, not silence.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

UTC = timezone.utc


def now_iso():
    return datetime.now(UTC).isoformat(timespec="seconds")


# ---------------------------------------------------------------- evidence levels (R7)
LEVELS = ("COVERED", "UNDERSTOOD", "PRACTICED", "VALIDATED", "TRANSFERRED")
LEVEL_INDEX = {name: i for i, name in enumerate(LEVELS)}
# "NONE" is the absence of any level (no covering unit yet); it sorts
# below COVERED and is not itself a level a contract may require.
LEVEL_NONE = "NONE"


def required_level_of(goal):
    """The bar a goal must reach. Unknown values are NOT silently
    accepted: they fall back to COVERED and are flagged on the
    assessment record (validate_contract_data also warns)."""
    raw = (goal or {}).get("required_level")
    if raw is None or raw == "":
        return "COVERED", False
    if raw in LEVEL_INDEX:
        return raw, False
    return "COVERED", True


def _covering_units(goal, committed_units):
    """Committed units whose claim contains any goal keyword."""
    kws = [k.lower() for k in (goal.get("keywords") or [])]
    out = []
    for u in committed_units:
        claim = (u.get("claim") or "").lower()
        for kw in kws:
            if kw and kw in claim:
                out.append({"unit": u, "keyword": kw})
                break
    return out


def _bound_passed_practices(goal, covering_ids, completed_steps):
    """PASSED practice steps bound to this goal. Binding (any of):
    the step's knowledge_id is a covering unit id; the step's committed
    unit derives from a covering unit (practice namespacing,
    core/naming.py); the step's committed unit id is a covering unit id;
    or the step's own claim contains a goal keyword. FAILed steps are
    returned separately as feedback — they are evidence of a gap, never
    of a level."""
    kws = [k.lower() for k in (goal.get("keywords") or [])]
    passed, failed = [], []
    for st in completed_steps or []:
        item = st.get("item") or {}
        if item.get("kind") != "practice":
            continue
        res = st.get("result") or {}
        ku = res.get("knowledge_unit") or {}
        kid = item.get("knowledge_id")
        claim = (item.get("claim") or "").lower()
        bound = (kid in covering_ids
                 or ku.get("derived_from") in covering_ids
                 or ku.get("knowledge_id") in covering_ids
                 or any(kw and kw in claim for kw in kws))
        if not bound:
            continue
        rec = {"step": st.get("step"),
               "task_type": item.get("task_type"),
               "knowledge_id": kid,
               "transfer": bool(item.get("transfer")),
               "transfer_context": item.get("transfer_context") or "",
               # R8-B: the checkable unseen-evidence record filed with
               # the transfer item (core/transfer.py). Absent for legacy
               # self-asserted transfers (transfer_context only).
               "transfer_evidence": item.get("transfer_evidence"),
               "summary": str(res.get("summary", ""))[:200]}
        (passed if res.get("outcome") == "PASS" else failed).append(rec)
    return passed, failed


def assess_goal_levels(contract, committed_units, completed_steps=None):
    """Per-goal evidence levels (R7). Returns a list of records, one per
    declared goal, each with level, required_level, met, the evidence
    flags, the practice feedback bound to the goal, and capped_by (the
    first missing rung when higher-level evidence exists but the level
    is capped below it — None when nothing is capped)."""
    goals = contract.get("learning_goals") or []
    records = []
    for g in goals:
        covering = _covering_units(g, committed_units)
        covering_ids = {c["unit"].get("knowledge_id") for c in covering}
        passed, failed = _bound_passed_practices(g, covering_ids,
                                                 completed_steps)
        understood = bool(passed)
        practiced = any((p.get("task_type") is None
                         or p.get("task_type") != "fact_check")
                        for p in passed)
        validated = any((c["unit"].get("zone") == "VALIDATED")
                        for c in covering)
        transferred = any(p.get("transfer") for p in passed)
        # R8-B: distinguish a transfer whose unseen-material claim is
        # independently checkable from a self-asserted one. A transfer
        # step's evidence status comes from core/transfer.py
        # (transfer_evidence_status): "verified" (a sealed / zero-hit /
        # generation record validates), "invalid" (a record was filed
        # but fails validation), "self-asserted-only" (transfer_context
        # string only — the R7 legacy shape), "none".
        # RC1-C: the verified-transfer gate is ON BY DEFAULT. A
        # contract that explicitly sets require_verified_transfer=false
        # opts out to the R7 semantics (a self-asserted transfer
        # counts, but the record labels it self-asserted-only instead
        # of silently equating it with a verified one). A missing flag
        # is NOT an opt-out. Under the gate, only a verified transfer
        # lifts the goal to TRANSFERRED; a self-asserted one leaves
        # the goal at VALIDATED with capped_by TRANSFERRED and the
        # shortfall named. Historical finalize records are not
        # rewritten by this change; re-assessment reports the capped
        # level for old self-asserted transfers.
        require_verified = bool((contract or {}).get(
            "require_verified_transfer", True))
        _tstatuses, _tproblems = [], []
        for p in passed:
            if not p.get("transfer"):
                continue
            try:
                from core import transfer as _transfer
                _st, _pr = _transfer.transfer_evidence_status(
                    {"transfer_context": p.get("transfer_context"),
                     "transfer_evidence": p.get("transfer_evidence")})
            except Exception as e:  # validator unavailable: fail closed
                _st, _pr = "invalid", [f"transfer validator error: {e}"]
            _tstatuses.append(_st)
            _tproblems += _pr
        transferred_verified = "verified" in _tstatuses
        if transferred and not _tstatuses:
            transfer_evidence_status = "none"
        elif transferred_verified:
            transfer_evidence_status = "verified"
        elif "invalid" in _tstatuses:
            transfer_evidence_status = "invalid"
        elif transferred:
            transfer_evidence_status = "self-asserted-only"
        else:
            transfer_evidence_status = "none"
        transferred_counts = (transferred_verified if require_verified
                              else transferred)
        evidence = {"covered": bool(covering), "understood": understood,
                    "practiced": practiced, "validated": validated,
                    "transferred": transferred_counts,
                    "transferred_self_asserted": transferred
                        and not transferred_verified,
                    "transferred_verified": transferred_verified}
        # Cumulative ladder: the level is the longest satisfied prefix.
        level = LEVEL_NONE
        capped_by = None
        for name in LEVELS:
            if evidence[name.lower()]:
                level = name
            else:
                break
        # A higher rung evidenced but not reached means the level is
        # capped by the first missing rung below it.
        if level != LEVEL_NONE:
            reached = LEVEL_INDEX[level]
            higher = [n for n in LEVELS[reached + 1:] if evidence[n.lower()]]
            if higher:
                capped_by = LEVELS[reached + 1]
        elif any(evidence[n.lower()] for n in LEVELS[1:]):
            capped_by = "COVERED"
        # R8-B: under the verified-transfer gate, a self-asserted
        # transfer is a named shortfall, not a silent non-event: the
        # goal is capped at VALIDATED by the unverified TRANSFERRED
        # rung, and the status says so.
        if require_verified and transferred and not transferred_verified \
                and level == "VALIDATED":
            capped_by = "TRANSFERRED"
        required, required_unknown = required_level_of(g)
        met = (LEVEL_INDEX.get(level, -1) >= LEVEL_INDEX[required])
        records.append({
            "goal_id": g.get("id"), "description": g.get("description"),
            "level": level, "required_level": required, "met": met,
            "required_level_unknown": required_unknown,
            "evidence": evidence, "capped_by": capped_by,
            "transfer_evidence_status": transfer_evidence_status,
            "require_verified_transfer": require_verified,
            "transfer_evidence_problems": _tproblems,
            "covered_by": [{"knowledge_id": c["unit"].get("knowledge_id"),
                            "keyword": c["keyword"],
                            "zone": c["unit"].get("zone")}
                           for c in covering],
            "practice_feedback": {"passed": passed, "failed": failed}})
    return records


# ---------------------------------------------------------------- goals
def assess_goals(contract, committed_units, completed_steps=None):
    """Return None when the contract declares no learning_goals, else a
    coverage report. committed_units: iterable of unit dicts committed by
    this run (looked up in the domain file by knowledge_id).
    completed_steps (optional): this run's checkpoint steps; without them
    only the COVERED rung can be assessed, so levels are reported as
    COVERED-or-NONE and practice evidence as unknown.
    A goal counts as covered/uncovered against its REQUIRED level
    (default COVERED): `uncovered` holds every goal whose attained level
    is below its required level, not merely goals with no unit at all."""
    goals = contract.get("learning_goals") or []
    if not goals:
        return None
    levels = assess_goal_levels(contract, committed_units, completed_steps)
    covered, uncovered = [], []
    for rec in levels:
        entry = {"goal_id": rec["goal_id"],
                 "description": rec["description"],
                 "level": rec["level"],
                 "required_level": rec["required_level"],
                 "met": rec["met"],
                 "evidence": rec["evidence"],
                 "capped_by": rec["capped_by"],
                 "covered_by": (rec["covered_by"][0] if rec["covered_by"]
                                else None)}
        (covered if rec["met"] else uncovered).append(entry)
    return {"goals_total": len(goals), "covered": covered,
            "uncovered": uncovered,
            "covered_count": len(covered), "uncovered_count": len(uncovered),
            "levels": levels,
            "below_required": [{"goal_id": r["goal_id"],
                                "level": r["level"],
                                "required_level": r["required_level"],
                                "next_level": (LEVELS[LEVEL_INDEX[r["level"]] + 1]
                                              if r["level"] in LEVEL_INDEX
                                              and LEVEL_INDEX[r["level"]] + 1 < len(LEVELS)
                                              else ("COVERED" if r["level"] == LEVEL_NONE else None)),
                                "missing_evidence": (
                                    "no covering unit committed by this run"
                                    if r["level"] == LEVEL_NONE else
                                    f"no passed {LEVELS[LEVEL_INDEX[r['level']] + 1].lower()} evidence"
                                    if r["level"] in LEVEL_INDEX
                                    and LEVEL_INDEX[r["level"]] + 1 < len(LEVELS) else None),
                                "capped_by": r["capped_by"]}
                               for r in levels if not r["met"]]}


def load_committed_units(domain_dir, knowledge_committed):
    """Look up the domain units whose ids this run committed."""
    kpath = Path(domain_dir) / "knowledge.jsonl"
    wanted = set(knowledge_committed or [])
    units = []
    if kpath.exists():
        for ln in kpath.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            u = json.loads(ln)
            if u.get("knowledge_id") in wanted:
                units.append(u)
    return units


# ---------------------------------------------------------------- decision request
def build_decision_request(run_dir, contract, ledger, ckpt, domain_dir,
                           round_no):
    """Assemble the per-round decision request the driver model answers.
    Pure summary of run state; never includes sealed/holdout content."""
    committed = load_committed_units(domain_dir, ckpt.get("knowledge_committed", []))
    coverage = assess_goals(contract, committed,
                            completed_steps=ckpt.get("completed_steps", []))
    failures = []
    for st in ckpt.get("completed_steps", []):
        res = st.get("result", {})
        if res.get("outcome") in ("FAIL", "TOOL_ERROR", "COST_GATE_REFUSED"):
            failures.append({"step": st.get("step"),
                             "kind": st.get("item", {}).get("kind"),
                             "task_type": st.get("item", {}).get("task_type"),
                             "knowledge_id": st.get("item", {}).get("knowledge_id"),
                             "summary": str(res.get("summary", ""))[:200]})
    gaps = [st.get("item", {}).get("gap", "")[:200]
            for st in ckpt.get("completed_steps", [])
            if st.get("item", {}).get("kind") == "gap"]
    conflicts = []
    for u in committed:
        for c in (u.get("conflicts") or []):
            conflicts.append({"knowledge_id": u.get("knowledge_id"), "conflict": str(c)[:200]})
    limits = ledger.get("limits", {})
    used = ledger.get("used", {})
    req = {
        "schema": "autolearn-decision-request/v1",
        "run_id": ckpt.get("run_id"),
        "contract_id": contract.get("contract_id"),
        "round": round_no,
        "at": now_iso(),
        "checkpoint_summary": {
            "state": ckpt.get("state"),
            "stop_reason": ckpt.get("stop_reason"),
            "step_index": ckpt.get("step_index", 0),
            "queue_depth": len(ckpt.get("queue", [])),
            "completed_steps": len(ckpt.get("completed_steps", [])),
            "knowledge_committed": list(ckpt.get("knowledge_committed", [])),
            "low_yield_streak": ckpt.get("low_yield_streak", 0),
        },
        "goal_coverage": coverage,
        "goal_levels": (coverage or {}).get("levels"),
        "evidence_shortfall": (coverage or {}).get("below_required"),
        "uncovered_gaps": gaps,
        "practice_failures": failures,
        "evidence_conflicts": conflicts,
        "resources": {
            "max_steps": limits.get("max_steps"),
            "steps_used": used.get("steps", 0),
            "steps_remaining": (None if limits.get("max_steps") is None
                                else limits["max_steps"] - used.get("steps", 0)),
            "wall_time_limit_s": limits.get("wall_time_limit_s"),
            "cost_limit_usd": limits.get("cost_limit_usd"),
            "cost_usd_known": used.get("cost_usd_known", 0.0),
            "cost_usd_unknown": True,
        },
        "driver_instruction": (
            "You are the driving model (the learner). Propose the next round "
            "of learning tasks as a proposal file (see validate_proposal for "
            "the schema): each task needs kind, goal, rationale and "
            "expected_benefit. Decide from (a) each goal's current evidence "
            "level vs its required_level in goal_levels — a goal that is only "
            "COVERED while PRACTICED or above is required still needs applied "
            "practice, and recording more claims does NOT close it; "
            "(b) practice_failures and each goal's practice_feedback — a "
            "failed practice needs remediation with a changed method, never "
            "a blind retry of the identical step; (c) resources — steps and "
            "wall time remaining, cost_limit_usd 0 means no metered call. "
            "Propose only tasks rule expand cannot generate (it only derives "
            "from this run's gaps, failures, eval GAPs and in-scope "
            "prerequisites); new seed content, new angles and new practice "
            "are the model's job. A transfer probe (item transfer=true) must "
            "name its unseen material in transfer_context and file "
            "checkable transfer_evidence (one of the three checkable "
            "forms in core/transfer.py: a time-bound file record, a "
            "retrieval-zero-hit against a pre-attempt corpus snapshot, "
            "or a generation record): since RC1 a self-asserted "
            "transfer_context alone does not lift a goal to TRANSFERRED "
            "unless the contract explicitly sets "
            "require_verified_transfer=false. If no high-value "
            "learning opportunity remains, say so explicitly with reasons "
            "instead of filling time."),
    }
    return req


# ---------------------------------------------------------------- proposal validation
ALLOWED_KINDS = ("seed_claim", "practice", "research", "review", "gap",
                 "model-call")


def validate_proposal(data):
    """Validate a driver proposal. Returns (tasks, errors): tasks is the
    list of cleaned queue items (each keeps goal/rationale/expected_benefit
    as driver metadata), errors is a list of rejection reasons. On any
    error the whole proposal is rejected — nothing is enqueued."""
    errors = []
    if not isinstance(data, dict):
        return [], ["proposal must be a JSON object"]
    tasks = data.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        return [], ["proposal.tasks must be a non-empty list"]
    if len(tasks) > 20:
        errors.append("proposal.tasks has more than 20 tasks; split it")
    cleaned = []
    for i, t in enumerate(tasks):
        tag = f"tasks[{i}]"
        if not isinstance(t, dict):
            errors.append(f"{tag} must be an object")
            continue
        kind = t.get("kind")
        if kind not in ALLOWED_KINDS:
            errors.append(f"{tag}.kind {kind!r} not in {ALLOWED_KINDS}")
            continue
        if not t.get("goal"):
            errors.append(f"{tag}.goal is required (which learning goal this serves)")
        if not t.get("rationale"):
            errors.append(f"{tag}.rationale is required (why this task, why now)")
        if not t.get("expected_benefit"):
            errors.append(f"{tag}.expected_benefit is required")
        if kind == "seed_claim":
            for f in ("knowledge_id", "claim", "locator"):
                if not t.get(f):
                    errors.append(f"{tag}.{f} is required for seed_claim")
            if not t.get("evidence_ids"):
                errors.append(f"{tag}.evidence_ids is required for seed_claim")
        if kind == "practice" and t.get("task_type") == "fact_check":
            for f in ("knowledge_id", "question", "answer", "claim"):
                if not t.get(f):
                    errors.append(f"{tag}.{f} is required for fact_check practice")
            if not t.get("expected_keywords"):
                errors.append(f"{tag}.expected_keywords is required for fact_check practice")
        if kind == "practice" and t.get("transfer"):
            # R7: a transfer probe claims the knowledge was applied to
            # unseen material — the new context must be named, or the
            # TRANSFERRED level could be asserted on an ordinary repeat.
            if not t.get("transfer_context"):
                errors.append(f"{tag}.transfer_context is required when transfer=true "
                              "(name the unseen material / new context)")
        if kind == "research" and not (t.get("topic") or t.get("query")):
            errors.append(f"{tag}.topic or .query is required for research")
        if kind == "gap" and not t.get("gap"):
            errors.append(f"{tag}.gap is required for gap")
        item = dict(t)
        item["source"] = "model-proposal"
        cleaned.append(item)
    if errors:
        return [], errors
    return cleaned, []


# ---------------------------------------------------------------- decision record
def append_decision(run_dir, record):
    """Append one decision record (machine-readable + human-readable).
    Record fields: round, source (model | rule-fallback | driver-refusal),
    decision, expected_benefit, actual_result, feedback, next_strategy,
    tasks_proposed, tasks_enqueued, tasks_rejected, proposal_path."""
    run_dir = Path(run_dir)
    rec = {"at": now_iso(), "schema": "autolearn-decision/v1"}
    rec.update(record)
    from core import ioutil as _io
    md = run_dir / "DECISIONS.md"
    jpath = run_dir / "decisions.jsonl"
    # Preflight both history files and the transaction journal before any write:
    # a linked or non-regular leaf is refused, never written through.
    _io.check_write_target(md, base=_io.BASE)
    _io.check_write_target(jpath, base=_io.BASE)
    _io.check_write_target(run_dir / ".txn.json", base=_io.BASE)
    # Journal both decisions.jsonl and DECISIONS.md together under the run
    # transaction lock so a mid-write crash rolls both forward atomically.
    with _io.domain_txn(run_dir, base=_io.BASE):
        existing_j = ""
        if jpath.exists():
            with _io._parent(jpath, base=_io.BASE) as (fd, leaf):
                existing_j = _io._read_regular(fd, leaf).decode("utf-8")
        new_j = existing_j + json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n"
        existing_md = ""
        if md.exists():
            with _io._parent(md, base=_io.BASE) as (fd, leaf):
                existing_md = _io._read_regular(fd, leaf).decode("utf-8")
        md_head = ""
        if not existing_md:
            md_head = ("# Decisions — model-driven learning loop (R6)\n\n"
                       "One entry per round: decision, expected benefit, "
                       "actual result, feedback, next-round strategy. "
                       "Machine-readable copy: decisions.jsonl.\n\n")
        lines = [f"## Round {rec.get('round')} — {rec.get('source')} "
                 f"({rec.get('at')})", "",
                 f"- decision: {rec.get('decision')}",
                 f"- expected_benefit: {rec.get('expected_benefit')}",
                 f"- actual_result: {rec.get('actual_result')}",
                 f"- feedback: {rec.get('feedback')}",
                 f"- next_strategy: {rec.get('next_strategy')}",
                 f"- tasks_proposed: {rec.get('tasks_proposed')} | "
                 f"tasks_enqueued: {rec.get('tasks_enqueued')} | "
                 f"tasks_rejected: {rec.get('tasks_rejected')}",
                 ""]
        new_md = existing_md + md_head + "\n".join(lines)
        _io.atomic_write_many(run_dir, {
            "decisions.jsonl": new_j,
            "DECISIONS.md": new_md,
        }, base=_io.BASE)
    return rec
