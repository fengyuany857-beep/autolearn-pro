"""Regression tests for the infinite-remediation-queue bug (item 9).

Covers: (a) original failure scenario, (b) bypass variants,
(c) normal remediation flow, (d) CLI-level queue boundedness.
Run: python3 tests/test_remediation.py
Exit 0 = all pass.
"""
import json, subprocess, sys
from datetime import datetime
from pathlib import Path

BASE = Path.home() / "workspace/autolearn"
sys.path.insert(0, str(BASE / "adapters"))
import jrpg_orchestration as A

CONTRACT = {"domain_id": "jrpg-orchestration"}
FAILURES = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f" | {detail}" if detail else ""))
    if not cond:
        FAILURES.append(name)


def run_cli(*argv):
    r = subprocess.run(["python3", str(BASE / "bin/autolearn.py"), *argv],
                       capture_output=True, text=True, timeout=120)
    try:
        return r.returncode, json.loads(r.stdout)
    except Exception:
        return r.returncode, {"raw": r.stdout[-500:], "stderr": r.stderr[-300:]}


def _ensure_gate_init():
    """RC1-GATE: the CLI section (d) below needs an initialized
    workspace. This test runs against the REAL workspace, so
    transiently initialize it (answer yes) ONLY when no state file
    exists. A state file created here is removed again at exit
    (atexit). A pre-existing user state is never touched, never
    removed, and never overwritten."""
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
    else:
        print("RC1-GATE init failed; CLI checks below will fail: "
              + (r.stdout + r.stderr)[-300:])


_ensure_gate_init()

# (a) original failure: wrong answer with a retry -> exactly one follow-up;
#     follow-up answered wrong again -> FAIL and NO further follow-up.
item = {"kind": "practice", "task_type": "transposition", "instrument": "bass",
        "written_note": "D3", "answer_note": "D3", "retry_note": "D2",
        "knowledge_id": "k-test-bass", "claim": "transposition: bass D3 -> D2"}
r1 = A.run_step(item, CONTRACT, None)
check("a1 first failure returns FAIL", r1["outcome"] == "FAIL", r1.get("summary", "")[:80])
check("a2 first failure queues exactly one follow-up", "follow_up" in r1)
fu = r1["follow_up"]
check("a3 follow-up is marked remediation", fu.get("_remediation") is True)
check("a4 follow-up carries the retry answer", fu.get("answer_note") == "D2")
fu_wrong = dict(fu); fu_wrong["answer_note"] = "D3"  # answer wrong again
r2 = A.run_step(fu_wrong, CONTRACT, None)
check("a5 remediation failure returns FAIL", r2["outcome"] == "FAIL", r2.get("summary", "")[:90])
check("a6 remediation failure queues NO further follow-up", "follow_up" not in r2)

# (b) bypass variants
empty = {"kind": "practice", "task_type": "transposition", "instrument": "horn_F",
         "written_note": "D5", "answer_note": "", "_remediation": True,
         "knowledge_id": "k-test-horn", "claim": "transposition: horn D5 -> G4"}
rb = A.run_step(empty, CONTRACT, None)
check("b1 empty-answer remediation FAILs", rb["outcome"] == "FAIL")
check("b2 empty-answer remediation queues nothing", "follow_up" not in rb)
direct = {"kind": "practice", "task_type": "transposition", "instrument": "horn_F",
          "written_note": "D5", "answer_note": "A4", "_remediation": True,
          "knowledge_id": "k-test-horn2", "claim": "transposition: horn D5 -> G4"}
rd = A.run_step(direct, CONTRACT, None)
check("b3 remediation-flagged wrong answer FAILs", rd["outcome"] == "FAIL")
check("b4 remediation-flagged wrong answer queues nothing", "follow_up" not in rd)

# (c) normal remediation flow: FAIL -> correct retry -> PASS
r3 = A.run_step(fu, CONTRACT, None)
check("c1 correct retry PASSES", r3["outcome"] == "PASS", r3.get("summary", "")[:80])
check("c2 passing remediation emits no follow-up", "follow_up" not in r3)

# (d) CLI-level boundedness: a run with one failing item, stepped 4 times,
#     must never grow the queue beyond the single follow-up and must end.
rc, d = run_cli("validate", str(BASE / "contracts/LEARN-KIRBY-ORCH-001.json"))
contract_id = "LEARN-KIRBY-ORCH-001"
# Unique run id per invocation (R4 fix): the old fixed id TEST-REMEDIATION-001
# made d1/d2/d3 fail on any rerun because the prior run directory still
# existed; rerun-ability must not depend on deleting prior run records.
run_id = "TEST-REMEDIATION-" + datetime.now().strftime("%Y%m%dT%H%M%S")
cpath = BASE / f"contracts/{run_id}.json"
c = json.loads((BASE / "contracts/LEARN-KIRBY-ORCH-001.json").read_text())
c.update({"contract_id": run_id, "max_steps": 10,
          "seed_ids": ["seed-kirby-video-5Jmr8u-RZmU"]})
cpath.write_text(json.dumps(c, ensure_ascii=False, indent=2))
rc, d = run_cli("create-run", str(cpath), "--run-id", run_id)
check("d1 run created", d.get("ok") is True, str(d)[:120])
item_path = BASE / f"runs/{run_id}/bad-item.json"
item_path.parent.mkdir(parents=True, exist_ok=True)
item_path.write_text(json.dumps(
    {"kind": "practice", "task_type": "transposition", "instrument": "bass",
     "written_note": "D3", "answer_note": "D3", "retry_note": "D3",
     "knowledge_id": "k-test-bad", "claim": "transposition: bass D3 -> D2"},
    ensure_ascii=False))
rc, d = run_cli("enqueue", "--run", run_id, "--item", str(item_path))
check("d2 item enqueued", d.get("ok") is True, str(d)[:120])
max_q = 0
for i in range(4):
    rc, d = run_cli("step", "--run", run_id)
    rc2, st = run_cli("status", "--run", run_id)
    q = st.get("queue_remaining", 0)
    max_q = max(max_q, q)
    if d.get("stop_reason"):
        break
check("d3 queue never exceeds 1 pending follow-up", max_q <= 1, f"max queue {max_q}")
check("d4 run terminates (no infinite loop)", d.get("stop_reason") in ("QUEUE_EMPTY", "BUDGET_EXHAUSTED") or st.get("state") == "TERMINATED",
      str(d)[:120])

print()
if FAILURES:
    print(f"{len(FAILURES)} FAILURES: {FAILURES}")
    sys.exit(1)
print("ALL REMEDIATION TESTS PASS")
