"""RC1 group D tests: unified run state (SEGMENT_END is a pause, not terminal).

Real runs through the CLI subprocess + in-process checks. Fixtures live in
scratch domain `test-rc1d` (adapter_from_domain=jrpg-orchestration, so the
jrpg adapter's mechanical fact_check / transposition / chord_spelling
checks are the practice evidence) and scratch runs TEST-RC1D-*; temp item
files live under rc1-work/group-d/test-items/ (NOT shared /tmp).
The real domain is never written: its ids are snapshotted before and
compared after.
Run: python3 tests/test_rc1d.py
Exit 0 = all pass.
"""
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

BASE = Path.home() / "workspace/autolearn"
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "bin"))

FAILURES = []
DOMAIN = "test-rc1d"
RUNS_CREATED = []
CONTRACTS_CREATED = []
ITEM_DIR = BASE / "rc1-work" / "group-d" / "test-items"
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


def events_of(run_id):
    p = BASE / "runs" / run_id / "events.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def checkpoint_of(run_id):
    return json.loads((BASE / "runs" / run_id / "checkpoint.json").read_text())


def ledger_of(run_id):
    return json.loads((BASE / "runs" / run_id / "ledger.json").read_text())


def sha256_file(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def make_contract(contract_id, max_steps=12, wall=600):
    c = json.loads((BASE / "contracts/TEST-RUNTIME-001.json").read_text())
    c.update({"contract_id": contract_id, "domain_id": DOMAIN,
              "max_steps": max_steps, "wall_time_limit_s": wall,
              "cost_limit": 0, "seed_ids": ["seed-kirby-textbook-v3"],
              "authorization_ref": "test: autolearn RC1 group D unified run state",
              "tool_allowlist": ["local-file"],
              "learning_goals": [
                  {"id": "g-eh", "description": "transpose English horn written notes to concert pitch",
                   "keywords": ["english horn"], "required_level": "PRACTICED"},
                  {"id": "g-tr", "description": "spell a C major triad",
                   "keywords": ["major triad"], "required_level": "PRACTICED"}]})
    p = BASE / "contracts" / f"{contract_id}.json"
    p.write_text(json.dumps(c, ensure_ascii=False, indent=2))
    CONTRACTS_CREATED.append(p)
    return p


def make_run(contract_id, run_id, **ckw):
    rc, d = run_cli("create-run", str(make_contract(contract_id, **ckw)), "--run-id", run_id, "--force")
    assert d.get("ok") is True, f"create-run failed: {d}"
    RUNS_CREATED.append(run_id)
    return run_id


def seed_claim(kid, claim, goal):
    return {"kind": "seed_claim", "knowledge_id": kid, "claim": claim,
            "mechanism": "rc1d fixture claim", "evidence_ids": ["seed-kirby-textbook-v3"],
            "locator": "rc1d fixture", "applicability": "test only",
            "prerequisites": [], "counterexamples": [], "claim_type": "FACT",
            "source_lineage": ["seed-kirby-textbook-v3"],
            "goal": goal, "rationale": f"rc1d fixture: covers {goal} from new seed content",
            "expected_benefit": f"covers {goal}"}


def practice_item(task_type, kid, claim, goal, **kw):
    item = {"kind": "practice", "task_type": task_type, "knowledge_id": kid,
            "claim": claim, "locator": "rc1d fixture",
            "source_lineage": ["seed-kirby-textbook-v3"],
            "goal": goal, "rationale": f"rc1d fixture: {task_type} practice for {goal}",
            "expected_benefit": f"{task_type} evidence for {goal}"}
    item.update(kw)
    return item


def fx(prefix):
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
        "eh": eh, "tr": tr}


# ---------------------------------------------------------------- setup
d = BASE / "domains" / DOMAIN
d.mkdir(parents=True, exist_ok=True)
write_json(d / "manifest.json", {"domain_id": DOMAIN, "version": 0, "revision": 0,
                                 "status": "CANDIDATE", "knowledge_file": "knowledge.jsonl",
                                 "adapter_from_domain": "jrpg-orchestration",
                                 "created_at": "2026-12-08T04:00:00+00:00",
                                 "updated_at": "2026-12-08T04:00:00+00:00"})
(d / "knowledge.jsonl").write_text("", encoding="utf-8")

# (1) SEGMENT_END wording + pause/resume + frozen contract + cumulative budget.
F1 = fx("rc1d1")
run1 = make_run("TEST-RC1D-001", "TEST-RC1D-001-r1")
pdir = BASE / "runs" / run1 / "proposals"
pdir.mkdir(parents=True, exist_ok=True)
write_json(pdir / "round-1.json", {"tasks": F1["seeds"]})
write_json(pdir / "round-2.json", {"tasks": [F1["fact_check_eh"], F1["transpose_eh"], F1["spell_tr"]]})
rc, rl1 = run_cli("run-loop", "--run", run1, "--max-rounds", "5",
                  "--model-driven", "--proposal-timeout-s", "5",
                  "--max-model-rounds", "3", "--segment-steps", "2",
                  "--model-label", "rc1d-test-driver")
check("1.1 segment 1 ends SEGMENT_END, not a terminal reason",
      rc == 0 and rl1.get("stop_reason") == "SEGMENT_END", str(rl1)[:400])
check("1.2 segment 1 executed exactly 2 steps",
      rl1.get("steps_this_invocation") == 2, str(rl1)[:300])
rc, st = run_cli("status", "--run", run1)
check("1.3 status after segment 1: state PAUSED (never TERMINATED), stop SEGMENT_END",
      st.get("state") == "PAUSED" and st.get("stop_reason") == "SEGMENT_END"
      and st.get("segment") == 1 and len(st.get("knowledge_committed", [])) == 2
      and st.get("step_index") == 2, str(st)[:400])
ck1 = checkpoint_of(run1)
check("1.4 checkpoint after segment 1: state PAUSED, stop SEGMENT_END",
      ck1.get("state") == "PAUSED" and ck1.get("stop_reason") == "SEGMENT_END", str(ck1)[:300])
ev1 = events_of(run1)
check("1.5 event stream after segment 1: NO finalized event",
      not any(e.get("event") == "finalized" for e in ev1),
      str([e.get("event") for e in ev1]))
check("1.6 event stream after segment 1: segment_paused recorded, resumable",
      any(e.get("event") == "segment_paused" and e.get("stop_reason") == "SEGMENT_END"
          for e in ev1),
      str([e.get("event") for e in ev1]))
check("1.7 segment history records the boundary",
      len(ck1.get("segment_history", [])) == 1
      and ck1["segment_history"][0].get("stop_reason") == "SEGMENT_END", str(ck1.get("segment_history")))
rc, fin1 = run_cli("finalize", "--run", run1)
check("1.8 standalone finalize on the paused run: state PAUSED, stop SEGMENT_END",
      fin1.get("state") == "PAUSED" and fin1.get("stop_reason") == "SEGMENT_END", str(fin1))
check("1.9 re-finalize adds no finalized event (pause stays a pause)",
      not any(e.get("event") == "finalized" for e in events_of(run1)),
      str([e.get("event") for e in events_of(run1)]))
fp1 = dict(checkpoint_of(run1).get("contract_fingerprint", {}))
frozen1 = sha256_file(BASE / "runs" / run1 / "frozen-contract.json")
led1 = ledger_of(run1)
started1 = checkpoint_of(run1).get("started_at")
check("1.10 segment 1 used 2 of 12 steps under the frozen contract",
      led1["used"]["steps"] == 2 and led1["limits"]["max_steps"] == 12, str(led1))
rc, rl2 = run_cli("run-loop", "--run", run1, "--max-rounds", "5",
                  "--model-driven", "--proposal-timeout-s", "5",
                  "--max-model-rounds", "3",
                  "--model-label", "rc1d-test-driver")
check("1.11 segment 2 resumes the same run and finishes GOAL_COVERED",
      rc == 0 and rl2.get("stop_reason") == "GOAL_COVERED", str(rl2)[:400])
check("1.12 segment 2 ran as segment 2 (counter moved, history kept)",
      rl2.get("segment") == 2 and len(rl2.get("segment_history", [])) == 1, str(rl2)[:300])
rc, st = run_cli("status", "--run", run1)
check("1.13 cumulative budget: 5 steps total, 5 units, no rework",
      st.get("step_index") == 5 and len(st.get("knowledge_committed", [])) == 5
      and {F1["eh"], F1["tr"]} <= set(st.get("knowledge_committed", [])), str(st)[:400])
ck2 = checkpoint_of(run1)
check("1.14 frozen contract fingerprint identical across segments",
      ck2.get("contract_fingerprint") == fp1, f"{ck2.get('contract_fingerprint')} vs {fp1}")
check("1.15 frozen contract file identical across segments",
      sha256_file(BASE / "runs" / run1 / "frozen-contract.json") == frozen1)
check("1.16 wall clock continuous: started_at unchanged across segments",
      ck2.get("started_at") == started1, f"{ck2.get('started_at')} vs {started1}")
check("1.17 terminal finalize still reports TERMINATED + a finalized event",
      st.get("state") == "TERMINATED" and st.get("stop_reason") == "GOAL_COVERED"
      and any(e.get("event") == "finalized" and e.get("stop_reason") == "GOAL_COVERED"
              for e in events_of(run1)),
      str(st)[:300])

# (2) direct step on a PAUSED run resumes it (manual resume path).
F6 = fx("rc1d6")
run6 = make_run("TEST-RC1D-006", "TEST-RC1D-006-r1")
pdir6 = BASE / "runs" / run6 / "proposals"
pdir6.mkdir(parents=True, exist_ok=True)
write_json(pdir6 / "round-1.json", {"tasks": F6["seeds"]})
write_json(pdir6 / "round-2.json", {"tasks": [F6["fact_check_eh"], F6["transpose_eh"], F6["spell_tr"]]})
rc, rl6 = run_cli("run-loop", "--run", run6, "--max-rounds", "5",
                  "--model-driven", "--proposal-timeout-s", "5",
                  "--max-model-rounds", "3", "--segment-steps", "2",
                  "--model-label", "rc1d-test-driver")
assert rl6.get("stop_reason") == "SEGMENT_END", str(rl6)[:300]
rc, st6 = run_cli("status", "--run", run6)
assert st6.get("state") == "PAUSED", str(st6)[:300]
rc, sp6 = run_cli("step", "--run", run6)
check("2.1 direct step on a PAUSED run executes (manual resume)",
      rc == 0 and sp6.get("ok") is True, str(sp6)[:300])
rc, st6 = run_cli("status", "--run", run6)
check("2.2 after the manual step the run is ACTIVE again, step_index 3",
      st6.get("state") == "ACTIVE" and st6.get("stop_reason") is None
      and st6.get("step_index") == 3, str(st6)[:300])

# (3) cancel: terminal, and resume is refused.
F2 = fx("rc1d2")
run2 = make_run("TEST-RC1D-002", "TEST-RC1D-002-r1")
rc, sp = run_cli("submit-proposal", "--run", run2, "--proposal",
                 str(write_json(ITEM_DIR / "cancel-seeds.json", {"tasks": F2["seeds"]})))
assert sp.get("tasks_enqueued") == 2, str(sp)
rc, s1 = run_cli("step", "--run", run2)
assert s1.get("ok") is True, str(s1)[:200]
rc, cx = run_cli("cancel", "--run", run2, "--reason", "rc1d test cancel")
check("3.1 cancel reports TERMINATED / CANCELLED",
      rc == 0 and cx.get("state") == "TERMINATED", str(cx))
rc, st = run_cli("status", "--run", run2)
check("3.2 status after cancel: TERMINATED / CANCELLED, 1 step kept",
      st.get("state") == "TERMINATED" and st.get("stop_reason") == "CANCELLED"
      and st.get("step_index") == 1, str(st)[:300])
rc, s2 = run_cli("step", "--run", run2)
check("3.3 step after cancel is refused (rc 2, names CANCELLED)",
      rc == 2 and "CANCELLED" in str(s2), str(s2)[:300])
rc, rl = run_cli("run-loop", "--run", run2, "--max-rounds", "2",
                 "--model-label", "rc1d-test-driver")
check("3.4 run-loop after cancel is refused (rc 2)",
      rc == 2 and "CANCELLED" in str(rl), str(rl)[:300])

# (4) step-budget exhaustion: BUDGET_EXHAUSTED, resume refused.
F3 = fx("rc1d3")
run3 = make_run("TEST-RC1D-003", "TEST-RC1D-003-r1", max_steps=2)
# All 5 items enqueued up front, so after the 2-step budget is spent
# genuine work (3 practices) still sits in the queue: the run is
# BUDGET_EXHAUSTED with work remaining, not finished.
rc, sp = run_cli("submit-proposal", "--run", run3, "--proposal",
                 str(write_json(ITEM_DIR / "budget-all.json",
                                {"tasks": F3["seeds"] + [F3["fact_check_eh"], F3["transpose_eh"], F3["spell_tr"]]})))
assert sp.get("tasks_enqueued") == 5, str(sp)
rc, rl3 = run_cli("run-loop", "--run", run3, "--max-rounds", "5",
                  "--model-driven", "--proposal-timeout-s", "5",
                  "--max-model-rounds", "3",
                  "--model-label", "rc1d-test-driver")
check("4.1 step budget spent: run-loop ends BUDGET_EXHAUSTED at 2 steps",
      rc == 0 and rl3.get("stop_reason") == "BUDGET_EXHAUSTED", str(rl3)[:400])
rc, st = run_cli("status", "--run", run3)
check("4.2 status after step exhaustion: TERMINATED / BUDGET_EXHAUSTED, queue still holds work",
      st.get("state") == "TERMINATED" and st.get("stop_reason", "").startswith("BUDGET_EXHAUSTED")
      and st.get("queue_remaining", 0) > 0, str(st)[:300])
rc, s3 = run_cli("step", "--run", run3)
check("4.3 step after step exhaustion is refused (rc 2, names BUDGET_EXHAUSTED)",
      rc == 2 and "BUDGET_EXHAUSTED" in str(s3), str(s3)[:300])
rc, rl = run_cli("run-loop", "--run", run3, "--max-rounds", "2",
                 "--model-label", "rc1d-test-driver")
check("4.4 run-loop after step exhaustion is refused (rc 2)",
      rc == 2 and "BUDGET_EXHAUSTED" in str(rl), str(rl)[:300])

# (5) wall-clock budget exhaustion: BUDGET_EXHAUSTED:wall_time, resume refused.
F4 = fx("rc1d4")
run4 = make_run("TEST-RC1D-004", "TEST-RC1D-004-r1", max_steps=12, wall=3)
rc, sp = run_cli("submit-proposal", "--run", run4, "--proposal",
                 str(write_json(ITEM_DIR / "wall-seeds.json", {"tasks": F4["seeds"]})))
assert sp.get("tasks_enqueued") == 2, str(sp)
rc, s1 = run_cli("step", "--run", run4)
assert s1.get("ok") is True, str(s1)[:200]
time.sleep(4)
rc, s2 = run_cli("step", "--run", run4)
check("5.1 step past the wall limit reports BUDGET_EXHAUSTED:wall_time (rc 3)",
      rc == 3 and s2.get("stop_reason") == "BUDGET_EXHAUSTED:wall_time", str(s2)[:300])
rc, st = run_cli("status", "--run", run4)
check("5.2 status after wall exhaustion: TERMINATED / BUDGET_EXHAUSTED:wall_time",
      st.get("state") == "TERMINATED" and st.get("stop_reason") == "BUDGET_EXHAUSTED:wall_time",
      str(st)[:300])
rc, s3 = run_cli("step", "--run", run4)
check("5.3 step after wall exhaustion is refused (rc 2)",
      rc == 2 and "BUDGET_EXHAUSTED" in str(s3), str(s3)[:300])

# (6) crash recovery: real SIGKILL mid-step, next step recovers, no duplicate.
run5 = make_run("TEST-RC1D-005", "TEST-RC1D-005-r1")
rc, dd = run_cli("enqueue", "--run", run5, "--item",
                 str(write_json(ITEM_DIR / "kill-item.json",
                                {"kind": "sleep_test", "_test_only": True, "sleep_s": 6,
                                 "knowledge_id": "k-rc1d5-kill",
                                 "claim": "rc1d fixture: killable slow step"})))
check("6.1 killable item enqueued", dd.get("ok") is True, str(dd)[:100])
proc = subprocess.Popen(["python3", str(BASE / "bin/autolearn.py"), "step", "--run", run5],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
saw_in_progress = False
for _ in range(50):
    time.sleep(0.2)
    try:
        ck = json.loads((BASE / "runs" / run5 / "checkpoint.json").read_text())
    except Exception:
        continue
    if ck.get("in_progress"):
        saw_in_progress = True
        break
check("6.2 in_progress marker visible while the step runs", saw_in_progress)
os.kill(proc.pid, signal.SIGKILL)
_krc = proc.wait()
check("6.3 process really died by SIGKILL", _krc == -signal.SIGKILL, f"returncode={_krc}")
check("6.4 in_progress survives the kill (crash is detectable)",
      bool(json.loads((BASE / "runs" / run5 / "checkpoint.json").read_text()).get("in_progress")))
rc, dd = run_cli("step", "--run", run5, timeout=60)
check("6.5 next step recovers and completes the interrupted item",
      rc == 0 and dd.get("ok") is True, str(dd)[:300])
check("6.6 recovery event recorded (interrupted item re-queued)",
      any(e.get("event") == "recovered" and "re-queued" in str(e.get("reason", ""))
          for e in events_of(run5)),
      str([e.get("event") for e in events_of(run5)]))
_rows = [u for u in load_units() if u.get("knowledge_id") == "k-rc1d5-kill"]
check("6.7 idempotent: exactly one committed row for the killed item", len(_rows) == 1,
      f"rows={len(_rows)}")
_completed = [s for s in checkpoint_of(run5).get("completed_steps", [])
              if s.get("item", {}).get("knowledge_id") == "k-rc1d5-kill"]
check("6.8 exactly one completed step for the killed item (no duplicate progress)",
      len(_completed) == 1, f"completed={len(_completed)}")
check("6.9 ledger counts the recovered item once (1 step used)",
      ledger_of(run5)["used"]["steps"] == 1, str(ledger_of(run5)["used"]))

# (7) drain-loop guard (E-group finding 12:53): a run-loop whose step
# children keep failing must abort after 3 consecutive failures — not
# spin until the wall budget. Two real failure modes, both genuinely
# executed (no simulation of the guard itself):
#  (a) the ORIGINAL E scenario (rc 1 "run not found", children not
#      inheriting --workspace) was verified manually in a smoke run
#      BEFORE group A landed the inheritance fix: 3x rc 1, wall 5.7s,
#      run-loop stop TOOL_BLOCKED, status TERMINATED/TOOL_BLOCKED,
#      step_index 0, queue untouched. A has since fixed inheritance,
#      so that trigger no longer reproduces — which is the correct end
#      state, not a test gap.
#  (b) the committed regression test below uses a different repeated
#      child failure that exercises the SAME guard: a corrupt domain
#      file makes every step child die fatal (rc 4, JSONDecodeError in
#      commit_knowledge). The guard must still trip after 3.
WS7 = BASE / "rc1-work" / "group-d" / "test-items-ws"
shutil.rmtree(WS7, ignore_errors=True)
(WS7 / "domains" / DOMAIN).mkdir(parents=True, exist_ok=True)
write_json(WS7 / "domains" / DOMAIN / "manifest.json",
           {"domain_id": DOMAIN, "version": 0, "revision": 0,
            "status": "CANDIDATE", "knowledge_file": "knowledge.jsonl",
            "adapter_from_domain": "jrpg-orchestration",
            "created_at": "2026-12-08T05:00:00+00:00",
            "updated_at": "2026-12-08T05:00:00+00:00"})
(WS7 / "domains" / DOMAIN / "knowledge.jsonl").write_text("", encoding="utf-8")
_c7 = json.loads((BASE / "contracts/TEST-RUNTIME-001.json").read_text())
_c7.update({"contract_id": "TEST-RC1D-007", "domain_id": DOMAIN,
            "max_steps": 12, "wall_time_limit_s": 600,
            "cost_limit": 0, "seed_ids": ["seed-kirby-textbook-v3"],
            "authorization_ref": "test: autolearn RC1 group D drain-loop guard",
            "tool_allowlist": ["local-file"],
            "learning_goals": [
                {"id": "g-eh", "description": "transpose English horn written notes to concert pitch",
                 "keywords": ["english horn"], "required_level": "PRACTICED"}]})
write_json(WS7 / "contracts" / "TEST-RC1D-007.json", _c7)
run7 = "TEST-RC1D-007-r1"
rc, d7 = run_cli("--workspace", str(WS7), "create-run",
                str(WS7 / "contracts" / "TEST-RC1D-007.json"),
                "--run-id", run7, "--force")
check("7.0 run created inside the isolated workspace", d7.get("ok") is True, str(d7)[:200])
F7 = fx("rc1d7")
rc, sp = run_cli("--workspace", str(WS7), "submit-proposal", "--run", run7,
                 "--proposal", str(write_json(ITEM_DIR / "drain-seeds.json",
                                             {"tasks": F7["seeds"]})))
check("7.1 seeds enqueued inside the isolated workspace",
      rc == 0 and sp.get("tasks_enqueued") == 2, str(sp)[:200])
# Corrupt the isolated workspace's domain file AFTER setup: every step
# child then dies fatal (rc 4) in commit_knowledge. The real-tree domain
# is untouched (this file lives only under WS7, deleted in cleanup).
with open(WS7 / "domains" / DOMAIN / "knowledge.jsonl", "a", encoding="utf-8") as _f:
    _f.write("CORRUPT-LINE-NOT-JSON\n")
_t7 = time.time()
rc, rl7 = run_cli("--workspace", str(WS7), "run-loop", "--run", run7,
                  "--max-rounds", "5", "--model-label", "rc1d-test-driver",
                  timeout=180)
_elapsed7 = time.time() - _t7
check("7.2 run-loop aborts fast instead of spinning to the wall budget",
      _elapsed7 < 120, f"elapsed={_elapsed7:.1f}s (pre-fix spin: ~9 min)")
# NOTE: the end verdict here is FAILED, not TOOL_BLOCKED: the rc-4
# children recorded a fatal_error, which classify_stop reports before
# the tool_failures check. The rc-1 case (no fatal_error) ends
# TOOL_BLOCKED instead — verified in the pre-A-fix smoke run. Either
# is an explicit failure exit, which is what the guard guarantees.
check("7.3 run-loop reports FAILED with the abort detail (3x rc 4)",
      rc == 0 and rl7.get("stop_reason") == "FAILED"
      and (rl7.get("child_failure_abort") or {}).get("consecutive_failures") == 3
      and (rl7.get("child_failure_abort") or {}).get("last_returncode") == 4
      and "step fatal" in str((rl7.get("child_failure_abort") or {}).get("last_stdout", "")),
      str(rl7)[:400])
rc, st7 = run_cli("--workspace", str(WS7), "status", "--run", run7)
check("7.4 status in the workspace: TERMINATED / FAILED, 0 steps done",
      st7.get("state") == "TERMINATED" and st7.get("stop_reason") == "FAILED"
      and st7.get("step_index") == 0, str(st7)[:300])
_ev7 = [json.loads(l) for l in (WS7 / "runs" / run7 / "events.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
check("7.5 exactly 3 step_subprocess_failed events (rc 4), then loop_stop",
      sum(1 for e in _ev7 if e.get("event") == "step_subprocess_failed") == 3
      and all(e.get("returncode") == 4 for e in _ev7 if e.get("event") == "step_subprocess_failed")
      and any(e.get("event") == "loop_stop" and e.get("reason") == "repeated step subprocess failures"
              for e in _ev7),
      str([e.get("event") for e in _ev7]))
check("7.6 no step event and no completed step: nothing ever executed",
      not any(e.get("event") == "step" for e in _ev7),
      str([e.get("event") for e in _ev7]))
_ck7 = json.loads((WS7 / "runs" / run7 / "checkpoint.json").read_text())
check("7.7 checkpoint records the abort (tool_failures_consecutive 3, cause kept)",
      _ck7.get("tool_failures_consecutive") == 3
      and _ck7.get("child_failure_abort", {}).get("consecutive_failures") == 3
      and "JSONDecodeError" in str(_ck7.get("fatal_error", ""))
      and len(_ck7.get("completed_steps", [])) == 0, str(_ck7)[:300])
check("7.8 interrupted item left in in_progress (recoverable after domain repair)",
      bool(_ck7.get("in_progress")), str(_ck7.get("in_progress")))

# ---------------------------------------------------------------- cleanup
shutil.rmtree(WS7, ignore_errors=True)
for run_id in RUNS_CREATED:
    shutil.rmtree(BASE / "runs" / run_id, ignore_errors=True)
for p in CONTRACTS_CREATED:
    p.unlink(missing_ok=True)
shutil.rmtree(BASE / "domains" / DOMAIN, ignore_errors=True)
shutil.rmtree(ITEM_DIR, ignore_errors=True)
real_after = _real_domain_ids()
check("cleanup real domain lost nothing (before ids all still present)",
      REAL_BEFORE_IDS <= real_after,
      f"missing={sorted(REAL_BEFORE_IDS - real_after)[:5]} added_by_others={sorted(real_after - REAL_BEFORE_IDS)[:5]}")
check("cleanup no RC1D-test fixture id leaked into the real domain",
      not any(i.startswith("k-rc1d") for i in real_after),
      "fixture ids must never land in jrpg-orchestration")

print()
if FAILURES:
    print(f"FAILURES ({len(FAILURES)}):")
    for f in FAILURES:
        print(" - " + f)
    sys.exit(1)
print("ALL RC1D CHECKS PASSED")
