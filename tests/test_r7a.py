"""Round 7 group A tests: five evidence levels + segmented runs (tasks 1, 6).

All real runs through the CLI subprocess (run_cli) + in-process checks of
core/decision. Fixtures live in scratch domain `test-r7a` (manifest
adapter_from_domain=jrpg-orchestration, so the jrpg adapter's mechanical
fact_check / transposition / chord_spelling checks are the practice
evidence) and scratch runs TEST-R7A-*; temp item/proposal files live
under r7-work/group-a/test-items-r7a/ (NOT shared /tmp — R5
cross-contamination lesson). Cleanup deletes ONLY those scratch assets.
The real domain is never written: its ids are snapshotted before and
compared after.
Run: python3 tests/test_r7a.py
Exit 0 = all pass.
"""
import json, shutil, subprocess, sys
from pathlib import Path

BASE = Path.home() / "workspace/autolearn"
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "bin"))
from core import decision as D

FAILURES = []
DOMAIN = "test-r7a"
RUNS_CREATED = []
CONTRACTS_CREATED = []
ITEM_DIR = BASE / "r7-work" / "group-a" / "test-items-r7a"
ITEM_DIR.mkdir(parents=True, exist_ok=True)


def _real_domain_ids():
    p = BASE / "domains/jrpg-orchestration/knowledge.jsonl"
    return {json.loads(l).get("knowledge_id") for l in p.read_text(encoding="utf-8").splitlines() if l.strip()}
REAL_BEFORE_IDS = _real_domain_ids()


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f" | {detail}" if detail else ""))
    if not cond:
        FAILURES.append(name)


def run_cli(*argv, timeout=180):
    r = subprocess.run(["python3", str(BASE / "bin/autolearn.py"), *argv],
                       capture_output=True, text=True, timeout=timeout)
    try:
        return r.returncode, json.loads(r.stdout)
    except Exception:
        return r.returncode, {"raw": r.stdout[-500:], "stderr": r.stderr[-300:]}


def _ensure_gate_init():
    """RC1-GATE: locked CLI commands need an initialized workspace.
    This test runs against the REAL workspace, so transiently
    initialize it (answer yes) ONLY when no state file exists. A
    state file created here is removed again at exit (atexit) and in
    the cleanup section below. A pre-existing user state is never
    touched, never removed, and never overwritten."""
    import atexit
    state = BASE / ".autolearn" / "first-run.json"
    if state.exists():
        return
    r = subprocess.run(
        ["python3", str(BASE / "bin" / "autolearn.py"), "first-run"],
        input="是\n", capture_output=True, text=True, timeout=300)
    if r.returncode == 0 and state.exists():
        def _remove_own_state():
            try:
                state.unlink()
                state.parent.rmdir()
            except OSError:
                pass
        atexit.register(_remove_own_state)
        globals()["_GATE_STATE_OURS"] = state
    else:
        print("RC1-GATE init failed; locked CLI checks below will fail: "
              + (r.stdout + r.stderr)[-300:])


def write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_units(domain=DOMAIN):
    p = BASE / "domains" / domain / "knowledge.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def decisions_of(run_id):
    p = BASE / "runs" / run_id / "decisions.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def goal_levels_of(run_id):
    rc, dr = run_cli("decision-request", "--run", run_id)
    assert rc == 0, f"decision-request failed: {dr}"
    return dr.get("request", {})


def make_contract(contract_id, extra=None):
    c = json.loads((BASE / "contracts/TEST-RUNTIME-001.json").read_text())
    c.update({"contract_id": contract_id, "domain_id": DOMAIN,
              "max_steps": 12, "wall_time_limit_s": 600,
              "cost_limit": 0, "seed_ids": ["seed-kirby-textbook-v3"],
              "authorization_ref": "test: autolearn R7 group A evidence levels + segmented runs",
              "tool_allowlist": ["local-file"],
              "learning_goals": [
                  {"id": "g-eh", "description": "transpose English horn written notes to concert pitch",
                   "keywords": ["english horn"], "required_level": "PRACTICED"},
                  {"id": "g-tr", "description": "spell a C major triad",
                   "keywords": ["major triad"], "required_level": "PRACTICED"}]})
    if extra:
        c.update(extra)
    p = BASE / "contracts" / f"{contract_id}.json"
    p.write_text(json.dumps(c, ensure_ascii=False, indent=2))
    CONTRACTS_CREATED.append(p)
    return p


def make_run(contract_id, run_id, extra=None):
    rc, d = run_cli("create-run", str(make_contract(contract_id, extra)), "--run-id", run_id, "--force")
    assert d.get("ok") is True, f"create-run failed: {d}"
    RUNS_CREATED.append(run_id)
    return run_id


def seed_claim(kid, claim, goal):
    return {"kind": "seed_claim", "knowledge_id": kid, "claim": claim,
            "mechanism": "r7a fixture claim", "evidence_ids": ["seed-kirby-textbook-v3"],
            "locator": "r7a fixture", "applicability": "test only",
            "prerequisites": [], "counterexamples": [], "claim_type": "FACT",
            "source_lineage": ["seed-kirby-textbook-v3"],
            "goal": goal, "rationale": f"r7a fixture: covers {goal} from new seed content",
            "expected_benefit": f"covers {goal}"}


def practice_item(task_type, kid, claim, goal, **kw):
    item = {"kind": "practice", "task_type": task_type, "knowledge_id": kid,
            "claim": claim, "locator": "r7a fixture",
            "source_lineage": ["seed-kirby-textbook-v3"],
            "goal": goal, "rationale": f"r7a fixture: {task_type} practice for {goal}",
            "expected_benefit": f"{task_type} evidence for {goal}"}
    item.update(kw)
    return item


def fx(prefix):
    """Per-run fixtures. Each run gets its own knowledge ids: the scratch
    domain is shared across runs, and a re-committed id is a duplicate
    that never enters the later run's knowledge_committed — so reusing
    ids would make later runs assess against nothing of their own."""
    eh, tr = f"k-{prefix}-eh", f"k-{prefix}-tr"
    return {
        "seeds": [seed_claim(eh,
                             "The English horn in F sounds a perfect fifth below its written pitch.",
                             "g-eh"),
                  seed_claim(tr, "A C major triad spells C, E, G.", "g-tr")],
        "fact_check_eh": practice_item(
            "fact_check", eh, "English horn written A5 sounds D5", "g-eh",
            question="English horn written A5 sounds which concert pitch?",
            answer="D5", expected_keywords=["D5"]),
        "transpose_eh": practice_item(
            "transposition", eh,
            "English horn in F: written A5 sounds D5", "g-eh",
            instrument="english_horn_F", written_note="A5", answer_note="D5"),
        "spell_tr": practice_item(
            "chord_spelling", tr, "C major triad spells C, E, G", "g-tr",
            root="C", quality="maj", answer_notes=["C", "E", "G"]),
        "transfer_eh": practice_item(
            "transposition", eh,
            "English horn in F: written C5 sounds F4 (unseen passage)", "g-eh",
            instrument="english_horn_F", written_note="C5", answer_note="F4",
            transfer=True,
            transfer_context="unseen excerpt: English horn written C5, not used in any seed claim or earlier probe"),
        "eh": eh, "tr": tr}

# ---------------------------------------------------------------- setup
_ensure_gate_init()
d = BASE / "domains" / DOMAIN
d.mkdir(parents=True, exist_ok=True)
write_json(d / "manifest.json", {"domain_id": DOMAIN, "version": 0, "revision": 0,
                                 "status": "CANDIDATE", "knowledge_file": "knowledge.jsonl",
                                 "adapter_from_domain": "jrpg-orchestration",
                                 "created_at": "2026-12-08T02:00:00+00:00",
                                 "updated_at": "2026-12-08T02:00:00+00:00"})
(d / "knowledge.jsonl").write_text("", encoding="utf-8")

# (1) in-process: the ladder is cumulative and never mixes levels
# RC1-C: the TRANSFERRED gate is ON by default; this fixture contract
# explicitly opts OUT (require_verified_transfer=false) so the ladder
# mechanics below are tested under the R7 legacy semantics. The
# default-on behaviour is covered by the new check 1.5a just below.
_c1 = {"learning_goals": [
    {"id": "g-eh", "keywords": ["english horn"], "required_level": "PRACTICED"},
    {"id": "g-tr", "keywords": ["major triad"]},
    {"id": "g-bad", "keywords": ["zzz"], "required_level": "BOGUS"}],
       "require_verified_transfer": False}
_u1 = [{"knowledge_id": "k-eh", "claim": "The English horn in F sounds below written.", "zone": "CANDIDATE"},
       {"knowledge_id": "k-eh::fact-check", "claim": "English horn written A5 sounds D5", "zone": "VALIDATED", "derived_from": "k-eh"},
       {"knowledge_id": "k-tr", "claim": "C major triad spells C, E, G.", "zone": "CANDIDATE"}]
_s1 = [{"step": 1, "item": {"kind": "practice", "task_type": "fact_check", "knowledge_id": "k-eh", "claim": "English horn written A5 sounds D5"},
        "result": {"outcome": "PASS", "summary": "fact verified",
                   "knowledge_unit": {"knowledge_id": "k-eh::fact-check", "derived_from": "k-eh"}}}]
_recs = {r["goal_id"]: r for r in D.assess_goal_levels(_c1, _u1, _s1)}
check("1.1 seed + fact_check only is UNDERSTOOD, not PRACTICED",
      _recs["g-eh"]["level"] == "UNDERSTOOD", str(_recs["g-eh"]))
check("1.2 VALIDATED evidence present but level capped by missing PRACTICED",
      _recs["g-eh"]["evidence"]["validated"] is True and _recs["g-eh"]["capped_by"] == "PRACTICED",
      str(_recs["g-eh"]))
check("1.3 seed only, default required COVERED, is met",
      _recs["g-tr"]["level"] == "COVERED" and _recs["g-tr"]["met"] is True, str(_recs["g-tr"]))
check("1.4 unknown required_level falls back to COVERED and is flagged",
      _recs["g-bad"]["required_level"] == "COVERED" and _recs["g-bad"]["required_level_unknown"] is True,
      str(_recs["g-bad"]))
_s2 = _s1 + [
    {"step": 2, "item": {"kind": "practice", "task_type": "transposition", "knowledge_id": "k-eh", "claim": "English horn written A5 sounds D5"},
     "result": {"outcome": "PASS", "summary": "ok", "knowledge_unit": {"knowledge_id": "k-eh::transposition", "derived_from": "k-eh"}}},
    {"step": 3, "item": {"kind": "practice", "task_type": "transposition", "knowledge_id": "k-eh", "claim": "English horn written C5 sounds F4", "transfer": True, "transfer_context": "unseen passage"},
     "result": {"outcome": "PASS", "summary": "ok", "knowledge_unit": {"knowledge_id": "k-eh::transposition-2", "derived_from": "k-eh"}}}]
_recs2 = {r["goal_id"]: r for r in D.assess_goal_levels(_c1, _u1, _s2)}
check("1.5 applied + transfer practice lifts the goal to TRANSFERRED (explicit legacy opt-out)",
      _recs2["g-eh"]["level"] == "TRANSFERRED" and _recs2["g-eh"]["met"] is True, str(_recs2["g-eh"]))
_c1_default = {"learning_goals": _c1["learning_goals"]}
_recs2d = {r["goal_id"]: r for r in D.assess_goal_levels(_c1_default, _u1, _s2)}
check("1.5a RC1-C default (no flag): self-asserted transfer caps at VALIDATED, labelled",
      _recs2d["g-eh"]["level"] == "VALIDATED" and _recs2d["g-eh"]["capped_by"] == "TRANSFERRED"
      and _recs2d["g-eh"]["transfer_evidence_status"] == "self-asserted-only",
      str(_recs2d["g-eh"]))
_t0 = fx("r7a0")["transfer_eh"]
check("1.6 transfer practice without transfer_context is rejected",
      D.validate_proposal({"tasks": [dict(_t0, transfer_context="")]})[1] != [],
      str(D.validate_proposal({"tasks": [dict(_t0, transfer_context="")]})[1]))
_bogus_path = make_contract("TEST-R7A-BOGUS-LEVEL")
_bogus = json.loads(_bogus_path.read_text())
_bogus["learning_goals"][0]["required_level"] = "BOGUS"
_bogus_path.write_text(json.dumps(_bogus, ensure_ascii=False, indent=2))
_rc, _val = run_cli("validate", str(_bogus_path))
check("1.7 contract validation warns on unknown required_level",
      any("required_level" in w for w in _val.get("warnings", [])), str(_val.get("warnings")))
_bogus_path.unlink(missing_ok=True)
CONTRACTS_CREATED.pop()

# (2) R6 regression: all goals COVERED but no practice executed — the loop
# must NOT stop; it must keep going (GOAL_UNCOVERED, not GOAL_COVERED).
F1 = fx("r7a1")
run1 = make_run("TEST-R7A-001", "TEST-R7A-001-r1")
rc, sp = run_cli("submit-proposal", "--run", run1, "--proposal",
                 str(write_json(ITEM_DIR / "r6-seeds.json", {"tasks": F1["seeds"]})))
check("2.1 seed proposal accepted, 2 enqueued", rc == 0 and sp.get("tasks_enqueued") == 2, str(sp)[:200])
rc, s1 = run_cli("step", "--run", run1)
rc, s2 = run_cli("step", "--run", run1)
check("2.2 both seed steps executed", s1.get("ok") is True and s2.get("ok") is True, str(s2)[:200])
req1 = goal_levels_of(run1)
_lv1 = {g["goal_id"]: g for g in req1.get("goal_levels", [])}
check("2.3 decision request: both goals COVERED, required PRACTICED",
      _lv1.get("g-eh", {}).get("level") == "COVERED"
      and _lv1.get("g-eh", {}).get("required_level") == "PRACTICED"
      and _lv1.get("g-tr", {}).get("level") == "COVERED", str(req1.get("goal_levels")))
check("2.4 decision request: evidence_shortfall names the missing rung",
      len(req1.get("evidence_shortfall", [])) == 2
      and all(s.get("next_level") == "UNDERSTOOD" for s in req1["evidence_shortfall"]),
      str(req1.get("evidence_shortfall")))
check("2.5 decision request driver instruction cites levels + practice feedback",
      "required_level" in req1.get("driver_instruction", "")
      and "practice" in req1.get("driver_instruction", "").lower(),
      req1.get("driver_instruction", "")[:200])
rc, fin = run_cli("finalize", "--run", run1)
check("2.6 R6 scenario: finalize is GOAL_UNCOVERED, NOT GOAL_COVERED",
      fin.get("stop_reason") == "GOAL_UNCOVERED", str(fin))
check("2.7 finalize reports goal levels, not just the stop reason",
      fin.get("goal_levels") == {"g-eh": "COVERED", "g-tr": "COVERED"}
      and fin.get("below_required") == ["g-eh", "g-tr"], str(fin))
rc, rl = run_cli("run-loop", "--run", run1, "--max-rounds", "2",
                 "--model-driven", "--proposal-timeout-s", "5",
                 "--max-model-rounds", "1", "--model-label", "r7a-test-driver")
check("2.8 model-driven run-loop with no proposal still ends GOAL_UNCOVERED (loop continues, never stops on COVERED)",
      rc == 0 and rl.get("stop_reason") == "GOAL_UNCOVERED", str(rl)[:300])
check("2.9 missing proposal fell back to rule expand, recorded",
      any(x.get("source") == "rule-fallback" for x in decisions_of(run1)), str(decisions_of(run1))[:300])

# (3) practice ladder via CLI: fact_check alone must not close the goal;
# applied practice must.
F2 = fx("r7a2")
run2 = make_run("TEST-R7A-002", "TEST-R7A-002-r1")
rc, sp = run_cli("submit-proposal", "--run", run2, "--proposal",
                 str(write_json(ITEM_DIR / "ladder-seeds.json", {"tasks": F2["seeds"]})))
assert sp.get("tasks_enqueued") == 2, str(sp)
run_cli("step", "--run", run2)
run_cli("step", "--run", run2)
rc, sp = run_cli("submit-proposal", "--run", run2, "--proposal",
                 str(write_json(ITEM_DIR / "ladder-fact.json", {"tasks": [F2["fact_check_eh"]]})))
check("3.1 fact_check proposal accepted", rc == 0 and sp.get("tasks_enqueued") == 1, str(sp)[:200])
rc, st = run_cli("step", "--run", run2)
check("3.2 fact_check step PASSES (mechanical keyword check)",
      st.get("result", {}).get("outcome") == "PASS", str(st)[:300])
req2 = goal_levels_of(run2)
_lv2 = {g["goal_id"]: g for g in req2.get("goal_levels", [])}
check("3.3 g-eh is UNDERSTOOD and capped by PRACTICED after fact_check only",
      _lv2.get("g-eh", {}).get("level") == "UNDERSTOOD"
      and _lv2.get("g-eh", {}).get("capped_by") == "PRACTICED", str(_lv2.get("g-eh")))
check("3.4 g-eh VALIDATED unit exists but the goal is still not met",
      _lv2.get("g-eh", {}).get("met") is False
      and f"{F2['eh']}::fact-check" in {u["knowledge_id"] for u in load_units()
                                     if u.get("zone") == "VALIDATED"},
      str([u["knowledge_id"] for u in load_units() if u.get("zone") == "VALIDATED"]))
rc, fin = run_cli("finalize", "--run", run2)
check("3.5 finalize after fact_check only is still GOAL_UNCOVERED",
      fin.get("stop_reason") == "GOAL_UNCOVERED", str(fin))
rc, sp = run_cli("submit-proposal", "--run", run2, "--proposal",
                 str(write_json(ITEM_DIR / "ladder-applied.json", {"tasks": [F2["transpose_eh"], F2["spell_tr"]]})))
check("3.6 applied-practice proposal accepted, 2 enqueued",
      rc == 0 and sp.get("tasks_enqueued") == 2, str(sp)[:200])
rc, st1 = run_cli("step", "--run", run2)
rc, st2 = run_cli("step", "--run", run2)
check("3.7 both applied practices PASS",
      st1.get("result", {}).get("outcome") == "PASS"
      and st2.get("result", {}).get("outcome") == "PASS", str(st2)[:300])
req3 = goal_levels_of(run2)
_lv3 = {g["goal_id"]: g for g in req3.get("goal_levels", [])}
check("3.8 both goals VALIDATED (>= PRACTICED) after applied practice",
      _lv3.get("g-eh", {}).get("level") == "VALIDATED"
      and _lv3.get("g-tr", {}).get("level") == "VALIDATED", str(req3.get("goal_levels")))
rc, fin = run_cli("finalize", "--run", run2)
check("3.9 finalize now GOAL_COVERED",
      fin.get("stop_reason") == "GOAL_COVERED", str(fin))

# (4) transfer: a transfer-flagged applied practice lifts to TRANSFERRED;
# the same probe without transfer_context is refused at the gate.
F3 = fx("r7a3")
# RC1-C: §4 tests the R7 legacy transfer path end to end, so this run's
# contract explicitly opts OUT of the now-default verified-transfer
# gate. Without the flag the same probe caps at VALIDATED (see 1.5a).
run3 = make_run("TEST-R7A-003", "TEST-R7A-003-r1",
                extra={"require_verified_transfer": False})
rc, sp = run_cli("submit-proposal", "--run", run3, "--proposal",
                 str(write_json(ITEM_DIR / "transfer-seeds.json", {"tasks": F3["seeds"]})))
assert sp.get("tasks_enqueued") == 2, str(sp)
run_cli("step", "--run", run3)
run_cli("step", "--run", run3)
bad_transfer = dict(F3["transfer_eh"])
bad_transfer.pop("transfer_context", None)
rc, sp = run_cli("submit-proposal", "--run", run3, "--proposal",
                 str(write_json(ITEM_DIR / "transfer-bad.json", {"tasks": [bad_transfer]})))
check("4.1 transfer probe without transfer_context rejected (rc 2)",
      rc == 2, str(sp)[:200])
rc, st = run_cli("status", "--run", run3)
check("4.2 rejected transfer probe enqueued nothing",
      st.get("queue_remaining") == 0, str(st)[:150])
rc, sp = run_cli("submit-proposal", "--run", run3, "--proposal",
                 str(write_json(ITEM_DIR / "transfer-good.json", {"tasks": [F3["transpose_eh"], F3["transfer_eh"]]})))
check("4.3 applied + transfer proposal accepted, 2 enqueued",
      rc == 0 and sp.get("tasks_enqueued") == 2, str(sp)[:200])
rc, st1 = run_cli("step", "--run", run3)
rc, st2 = run_cli("step", "--run", run3)
check("4.4 both transfer-run practices PASS",
      st1.get("result", {}).get("outcome") == "PASS"
      and st2.get("result", {}).get("outcome") == "PASS", str(st2)[:300])
req4 = goal_levels_of(run3)
_lv4 = {g["goal_id"]: g for g in req4.get("goal_levels", [])}
check("4.5 g-eh reaches TRANSFERRED on the unseen-context probe",
      _lv4.get("g-eh", {}).get("level") == "TRANSFERRED", str(_lv4.get("g-eh")))
check("4.7 RC1-C: the opt-out transfer is labelled self-asserted-only, not verified",
      _lv4.get("g-eh", {}).get("transfer_evidence_status") == "self-asserted-only"
      and _lv4.get("g-eh", {}).get("require_verified_transfer") is False,
      str({k: _lv4.get("g-eh", {}).get(k) for k in ("transfer_evidence_status", "require_verified_transfer")}))
rc, fin = run_cli("finalize", "--run", run3)
check("4.6 transfer run does NOT claim completion: g-tr was never practiced, so GOAL_UNCOVERED with only g-tr below required",
      fin.get("stop_reason") == "GOAL_UNCOVERED"
      and fin.get("goal_levels") == {"g-eh": "TRANSFERRED", "g-tr": "COVERED"}
      and fin.get("below_required") == ["g-tr"], str(fin))

# (5) segmented run: same contract, two invocations, state fully restored.
F4 = fx("r7a4")
run4 = make_run("TEST-R7A-004", "TEST-R7A-004-r1")
pdir = BASE / "runs" / run4 / "proposals"
pdir.mkdir(parents=True, exist_ok=True)
write_json(pdir / "round-1.json", {"tasks": F4["seeds"]})
write_json(pdir / "round-2.json", {"tasks": [F4["fact_check_eh"], F4["transpose_eh"], F4["spell_tr"]]})
rc, rl1 = run_cli("run-loop", "--run", run4, "--max-rounds", "5",
                  "--model-driven", "--proposal-timeout-s", "5",
                  "--max-model-rounds", "3", "--segment-steps", "2",
                  "--model-label", "r7a-test-driver")
check("5.1 segment 1 ends SEGMENT_END, not a terminal reason",
      rc == 0 and rl1.get("stop_reason") == "SEGMENT_END", str(rl1)[:400])
check("5.2 segment 1 executed exactly 2 steps",
      rl1.get("steps_this_invocation") == 2, str(rl1)[:300])
rc, st = run_cli("status", "--run", run4)
# RC1-D: SEGMENT_END is a pause, not a terminal state — status must
# report PAUSED, never TERMINATED (R7 wording superseded; see
# tests/test_rc1d.py for the full wording assertions).
check("5.3 checkpoint after segment 1: PAUSED/SEGMENT_END, segment 1, 2 units committed",
      st.get("state") == "PAUSED" and st.get("stop_reason") == "SEGMENT_END"
      and st.get("segment") == 1 and len(st.get("knowledge_committed", [])) == 2
      and st.get("step_index") == 2, str(st)[:400])
check("5.4 segment history records the boundary",
      len(st.get("segment_history", [])) == 1
      and st["segment_history"][0].get("stop_reason") == "SEGMENT_END", str(st.get("segment_history")))
rc, rl2 = run_cli("run-loop", "--run", run4, "--max-rounds", "5",
                  "--model-driven", "--proposal-timeout-s", "5",
                  "--max-model-rounds", "3",
                  "--model-label", "r7a-test-driver")
check("5.5 segment 2 resumes the same run and finishes GOAL_COVERED",
      rc == 0 and rl2.get("stop_reason") == "GOAL_COVERED", str(rl2)[:400])
check("5.6 segment 2 ran as segment 2 (counter moved, history kept)",
      rl2.get("segment") == 2 and len(rl2.get("segment_history", [])) == 1, str(rl2)[:300])
rc, st = run_cli("status", "--run", run4)
check("5.7 state fully restored across segments: 5 steps, 5 units (2 seed + 3 practice)",
      st.get("step_index") == 5 and len(st.get("knowledge_committed", [])) == 5,
      str(st)[:400])
check("5.8 segment-1 units survived the resume (no rework, no loss)",
      {F4["eh"], F4["tr"]} <= set(st.get("knowledge_committed", [])), str(st.get("knowledge_committed")))
rc, au = run_cli("audit", "--domain", DOMAIN)
check("5.9 scratch-domain audit 0 problems after the segmented run",
      au.get("summary", {}).get("with_problems") == 0, str(au.get("summary")))

# ---------------------------------------------------------------- cleanup
_gate_state = globals().get("_GATE_STATE_OURS")
if _gate_state is not None:
    _gate_state.unlink(missing_ok=True)
    try:
        _gate_state.parent.rmdir()
    except OSError:
        pass
for run_id in RUNS_CREATED:
    shutil.rmtree(BASE / "runs" / run_id, ignore_errors=True)
for p in CONTRACTS_CREATED:
    p.unlink(missing_ok=True)
shutil.rmtree(BASE / "domains" / DOMAIN, ignore_errors=True)
shutil.rmtree(ITEM_DIR, ignore_errors=True)
real_after = _real_domain_ids()
check("cleanup real domain lost nothing (before ids all still present; other R7 groups may add concurrently)",
      REAL_BEFORE_IDS <= real_after,
      f"missing={sorted(REAL_BEFORE_IDS - real_after)[:5]} added_by_others={sorted(real_after - REAL_BEFORE_IDS)[:5]}")
check("cleanup no R7A-test fixture id leaked into the real domain",
      not any(i.startswith("k-r7a") for i in real_after),
      "fixture ids must never land in jrpg-orchestration")

print()
if FAILURES:
    print(f"FAILURES ({len(FAILURES)}): {FAILURES}")
    sys.exit(1)
print("ALL R7A TESTS PASS")
