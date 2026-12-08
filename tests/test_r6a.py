"""Round 6 group A tests: model-driven learning loop (task 1).

All real runs through the CLI subprocess (run_cli) + in-process checks of
core/decision. Fixtures live in scratch domain `test-r6a` and scratch runs
TEST-R6A-*; temp item/proposal files live under r6-work/group-a/test-items/
(NOT shared /tmp — R5 cross-contamination lesson). Cleanup deletes ONLY
those scratch assets. The real domain is never written: its ids are
snapshotted before and compared after.
Run: python3 tests/test_r6a.py
Exit 0 = all pass.
"""
import json, shutil, subprocess, sys, time
from pathlib import Path

BASE = Path.home() / "workspace/autolearn"
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "bin"))
from core import decision as D

FAILURES = []
DOMAIN = "test-r6a"
RUNS_CREATED = []
CONTRACTS_CREATED = []
ITEM_DIR = BASE / "r6-work" / "group-a" / "test-items"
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


def decisions_of(run_id):
    p = BASE / "runs" / run_id / "decisions.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def make_contract(contract_id):
    c = json.loads((BASE / "contracts/TEST-RUNTIME-001.json").read_text())
    c.update({"contract_id": contract_id, "domain_id": DOMAIN,
              "max_steps": 12, "wall_time_limit_s": 600,
              "cost_limit": 0, "seed_ids": ["seed-kirby-textbook-v3"],
              "authorization_ref": "test: autolearn R6 group A model-driven loop",
              "tool_allowlist": ["local-file"],
              "learning_goals": [
                  {"id": "g-alpha", "description": "learn the alpha-ridge fact",
                   "keywords": ["alpha-ridge"]},
                  {"id": "g-beta", "description": "learn the beta-valley fact",
                   "keywords": ["beta-valley"]}]})
    p = BASE / "contracts" / f"{contract_id}.json"
    p.write_text(json.dumps(c, ensure_ascii=False, indent=2))
    CONTRACTS_CREATED.append(p)
    return p


def make_run(contract_id, run_id):
    rc, d = run_cli("create-run", str(make_contract(contract_id)), "--run-id", run_id, "--force")
    assert d.get("ok") is True, f"create-run failed: {d}"
    RUNS_CREATED.append(run_id)
    return run_id


def seed_claim(kid, claim, goal):
    return {"kind": "seed_claim", "knowledge_id": kid, "claim": claim,
            "mechanism": "r6a fixture claim", "evidence_ids": ["seed-kirby-textbook-v3"],
            "locator": "r6a fixture", "applicability": "test only",
            "prerequisites": [], "counterexamples": [], "claim_type": "FACT",
            "source_lineage": ["seed-kirby-textbook-v3"],
            "goal": goal, "rationale": f"r6a fixture: covers {goal} from new seed content",
            "expected_benefit": f"covers {goal}"}


# ---------------------------------------------------------------- setup
d = BASE / "domains" / DOMAIN
d.mkdir(parents=True, exist_ok=True)
write_json(d / "manifest.json", {"domain_id": DOMAIN, "version": 0, "revision": 0,
                                 "status": "CANDIDATE", "knowledge_file": "knowledge.jsonl",
                                 "created_at": "2026-12-08T01:50:00+00:00",
                                 "updated_at": "2026-12-08T01:50:00+00:00"})
(d / "knowledge.jsonl").write_text("", encoding="utf-8")

# (1) decision request: full schema, no sealed content, goals uncovered
run1 = make_run("TEST-R6A-001", "TEST-R6A-001-r1")
rc, dr = run_cli("decision-request", "--run", run1)
check("1.1 decision-request ok", rc == 0 and dr.get("ok") is True, str(dr)[:120])
req = dr.get("request", {})
check("1.2 request has all required fields",
      all(k in req for k in ("checkpoint_summary", "goal_coverage", "uncovered_gaps",
                             "practice_failures", "evidence_conflicts", "resources",
                             "driver_instruction")), str(sorted(req.keys())))
check("1.3 goals uncovered at start",
      req.get("goal_coverage", {}).get("uncovered_count") == 2, str(req.get("goal_coverage")))
check("1.4 request contains no sealed/holdout reference",
      "sealed" not in json.dumps(req) and "holdout" not in json.dumps(req).lower().replace("holdout sets", ""))
check("1.5 request file written to run dir",
      (BASE / "runs" / run1 / "decision-requests" / "round-1.json").exists())

# (2) rule expand on a fresh run generates 0 — the contrast baseline:
# expand only derives from this run's gaps/failures/eval GAPs/prereqs.
rc, ex = run_cli("expand", "--run", run1)
check("2.1 rule expand on fresh run generates 0", ex.get("generated") == 0, str(ex)[:200])

# (3) finalize distinguishes queue-drained from goal-met
rc, fin = run_cli("finalize", "--run", run1)
check("3.1 finalize with uncovered goals is GOAL_UNCOVERED, not TARGET_MET",
      fin.get("stop_reason") == "GOAL_UNCOVERED", str(fin))

# (4) invalid proposal is rejected and enqueues nothing
bad = write_json(ITEM_DIR / "bad-proposal.json", {"tasks": [
    {"kind": "seed_claim", "knowledge_id": "k-r6a-bad",
     "claim": "alpha-ridge is here", "locator": "x",
     "evidence_ids": ["seed-kirby-textbook-v3"],
     "goal": "g-alpha", "expected_benefit": "covers g-alpha"}]})  # no rationale
rc, sp = run_cli("submit-proposal", "--run", run1, "--proposal", str(bad))
check("4.1 proposal without rationale rejected (rc 2)", rc == 2, str(sp)[:200])
rc, st = run_cli("status", "--run", run1)
check("4.2 rejected proposal enqueued nothing", st.get("queue_remaining") == 0, str(st)[:120])
check("4.3 rejection recorded as a decision",
      any(x.get("decision", "").startswith("proposal REJECTED") for x in decisions_of(run1)),
      str(decisions_of(run1))[:200])

# (5) valid model proposal enqueues new tasks rule expand could not make
good = write_json(ITEM_DIR / "good-proposal.json", {"tasks": [
    seed_claim("k-r6a-alpha", "The alpha-ridge fact: alpha-ridge marks the test ridge.", "g-alpha"),
    seed_claim("k-r6a-beta", "The beta-valley fact: beta-valley marks the test valley.", "g-beta")]})
rc, sp = run_cli("submit-proposal", "--run", run1, "--proposal", str(good),
                 "--decision", "model proposes alpha+beta seed claims from new content")
check("5.1 valid proposal accepted, 2 enqueued",
      rc == 0 and sp.get("tasks_enqueued") == 2, str(sp)[:200])
check("5.2 proposal resumed GOAL_UNCOVERED run",
      run_cli("status", "--run", run1)[1].get("state") == "ACTIVE")
rc, s1 = run_cli("step", "--run", run1)
rc, s2 = run_cli("step", "--run", run1)
check("5.3 both proposed steps executed",
      s1.get("ok") is True and s2.get("ok") is True, str(s2)[:200])
check("5.4 proposed units committed to scratch domain",
      {u["knowledge_id"] for u in load_units()} >= {"k-r6a-alpha", "k-r6a-beta"})
rc, fin = run_cli("finalize", "--run", run1)
check("5.5 finalize with all goals covered is GOAL_COVERED",
      fin.get("stop_reason") == "GOAL_COVERED", str(fin))
rc, dr2 = run_cli("decision-request", "--run", run1)
check("5.6 coverage now 2/2 uncovered 0",
      dr2.get("request", {}).get("goal_coverage", {}).get("uncovered_count") == 0)
check("5.7 DECISIONS.md exists with model entry",
      (BASE / "runs" / run1 / "DECISIONS.md").exists()
      and "model" in (BASE / "runs" / run1 / "DECISIONS.md").read_text())

# (6) run-loop --model-driven with NO proposal: rule fallback, recorded
run2 = make_run("TEST-R6A-002", "TEST-R6A-002-r1")
rc, rl = run_cli("run-loop", "--run", run2, "--max-rounds", "2",
                 "--model-driven", "--proposal-timeout-s", "5",
                 "--max-model-rounds", "1",
                 "--model-label", "r6a-test-driver")
check("6.1 model-driven run-loop completes", rc == 0, str(rl)[:300])
dec2 = decisions_of(run2)
check("6.2 missing proposal fell back to rule expand, recorded",
      any(x.get("source") == "rule-fallback" for x in dec2), str(dec2)[:300])
check("6.3 run-loop stop reason is GOAL_UNCOVERED",
      rl.get("stop_reason") == "GOAL_UNCOVERED", str(rl)[:200])

# (7) run-loop --model-driven WITH a pre-placed proposal: it is applied
run3 = make_run("TEST-R6A-003", "TEST-R6A-003-r1")
pdir = BASE / "runs" / run3 / "proposals"
pdir.mkdir(parents=True, exist_ok=True)
write_json(pdir / "round-1.json", {"tasks": [
    seed_claim("k-r6a-gamma", "The alpha-ridge fact, second angle: alpha-ridge runs north.", "g-alpha")]})
rc, rl = run_cli("run-loop", "--run", run3, "--max-rounds", "3",
                 "--model-driven", "--proposal-timeout-s", "5",
                 "--max-model-rounds", "2",
                 "--model-label", "r6a-test-driver")
check("7.1 model-driven run-loop with proposal completes", rc == 0, str(rl)[:300])
dec3 = decisions_of(run3)
check("7.2 pre-placed proposal was applied (source=model)",
      any(x.get("source") == "model" and x.get("tasks_enqueued") == 1 for x in dec3),
      str(dec3)[:300])
check("7.3 proposed unit committed by run-loop",
      "k-r6a-gamma" in {u["knowledge_id"] for u in load_units()})
check("7.4 still GOAL_UNCOVERED (g-beta never proposed)",
      rl.get("stop_reason") == "GOAL_UNCOVERED", str(rl)[:200])

# (8) a GOAL_UNCOVERED run resumes when new work is enqueued (step path)
rc, en = run_cli("enqueue", "--run", run3, "--item",
                 str(write_json(ITEM_DIR / "beta-item.json",
                                seed_claim("k-r6a-beta2", "The beta-valley fact, second angle: beta-valley runs south.", "g-beta"))))
check("8.1 enqueue into GOAL_UNCOVERED run ok", en.get("ok") is True, str(en)[:150])
rc, stp = run_cli("step", "--run", run3)
check("8.2 step resumes and executes after GOAL_UNCOVERED",
      stp.get("ok") is True, str(stp)[:200])
rc, fin = run_cli("finalize", "--run", run3)
check("8.3 finalize now GOAL_COVERED", fin.get("stop_reason") == "GOAL_COVERED", str(fin))

# ---------------------------------------------------------------- cleanup
for run_id in RUNS_CREATED:
    shutil.rmtree(BASE / "runs" / run_id, ignore_errors=True)
for p in CONTRACTS_CREATED:
    p.unlink(missing_ok=True)
shutil.rmtree(BASE / "domains" / DOMAIN, ignore_errors=True)
shutil.rmtree(ITEM_DIR, ignore_errors=True)
real_after = _real_domain_ids()
check("cleanup real domain lost nothing (before ids all still present; other R6 groups may add concurrently)",
      REAL_BEFORE_IDS <= real_after,
      f"missing={sorted(REAL_BEFORE_IDS - real_after)[:5]} added_by_others={sorted(real_after - REAL_BEFORE_IDS)[:5]}")
check("cleanup no R6A-test fixture id leaked into the real domain",
      not any(i in real_after for i in
              ("k-r6a-alpha", "k-r6a-beta", "k-r6a-gamma", "k-r6a-beta2")),
      "demo units k-r6a-ww-* are legitimate real-domain content, not test fixtures")

print()
if FAILURES:
    print(f"FAILURES ({len(FAILURES)}): {FAILURES}")
    sys.exit(1)
print("ALL R6A TESTS PASS")
