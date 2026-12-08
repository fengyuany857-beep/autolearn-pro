"""Round 4 immunity + run-loop tests (tasks 1.x, 2.x, 3.5).

Covers: lineage normalization, per-type admission gates, AUDITORY never
promotes, QUARANTINED promote refusal, conflict -> quarantine, counterexample
marking, revoke with dependent demotion, contract-scoped expand + backlog,
budget/standard tamper refusal in run-loop, per-round ledger + model identity,
cost gate. All fixtures live in scratch domain `test-r4` and scratch runs
TEST-R4-*; cleanup at the end deletes ONLY those scratch assets (prior
rounds' assets are never touched).
Run: python3 tests/test_immunity_r4.py
Exit 0 = all pass.
"""
import json, os, shutil, subprocess, sys, threading, time
from pathlib import Path

BASE = Path.home() / "workspace/autolearn"
sys.path.insert(0, str(BASE / "bin"))
sys.path.insert(0, str(BASE / "adapters"))
import immunity as I

FAILURES = []
DOMAIN = "test-r4"
RUNS_CREATED = []
CONTRACTS_CREATED = []
NOW = "2026-12-08T01:50:00+00:00"

# R5 (task 4e): the real domain is shared with other live R5 work, so its
# counts move. Snapshot its ids BEFORE any test work: the cleanup check is
# "nothing removed, nothing leaked" — never a hard-coded count (the old
# "31 units / 18 validated" assertion was stale the moment R4 added units).
def _real_domain_ids():
    p = BASE / "domains/jrpg-orchestration/knowledge.jsonl"
    return {json.loads(l).get("knowledge_id") for l in p.read_text(encoding="utf-8").splitlines() if l.strip()}
REAL_BEFORE_IDS = _real_domain_ids()


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f" | {detail}" if detail else ""))
    if not cond:
        FAILURES.append(name)


def run_cli(*argv, timeout=120):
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


def load_units():
    p = BASE / "domains" / DOMAIN / "knowledge.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def unit_by_id(kid):
    for u in load_units():
        if u.get("knowledge_id") == kid:
            return u
    return None


def commit_unit(unit):
    p = write_json(Path(f"/tmp/r4-unit-{unit['knowledge_id']}.json"), unit)
    return run_cli("commit", "--domain", DOMAIN, "--unit", str(p))


def make_contract(contract_id, max_steps=20, wall=600, cost_limit=0,
                  seed_ids=("seed-kirby-textbook-v3",)):
    c = json.loads((BASE / "contracts/TEST-RUNTIME-001.json").read_text())
    c.update({"contract_id": contract_id, "domain_id": DOMAIN,
              "max_steps": max_steps, "wall_time_limit_s": wall,
              "cost_limit": cost_limit, "seed_ids": list(seed_ids),
              "authorization_ref": "test: autolearn R4 immunity tests",
              "tool_allowlist": ["local-file", "public-web-fetch"]})
    p = BASE / "contracts" / f"{contract_id}.json"
    p.write_text(json.dumps(c, ensure_ascii=False, indent=2))
    CONTRACTS_CREATED.append(p)
    return p


def make_run(contract_id, run_id):
    cpath = make_contract(contract_id)
    rc, d = run_cli("create-run", str(cpath), "--run-id", run_id, "--force")
    assert d.get("ok") is True, f"create-run failed: {d}"
    RUNS_CREATED.append(run_id)
    return run_id


def enqueue(run_id, item, priority=5):
    p = write_json(Path(f"/tmp/r4-item-{run_id}-{item.get('knowledge_id','x')}-{time.time_ns()}.json"), item)
    return run_cli("enqueue", "--run", run_id, "--item", str(p), "--priority", str(priority))


def ev2(source, tier, locator="p. 12"):
    return {"source": source, "url": source, "locator": locator, "tier": tier,
            "retrieved_at": NOW, "scope": "modern standard orchestra"}


# ---------------------------------------------------------------- setup
d = BASE / "domains" / DOMAIN
d.mkdir(parents=True, exist_ok=True)
write_json(d / "manifest.json", {"domain_id": DOMAIN, "version": 0, "revision": 0,
                                 "status": "CANDIDATE", "knowledge_file": "knowledge.jsonl",
                                 "created_at": NOW, "updated_at": NOW})
(d / "knowledge.jsonl").write_text("", encoding="utf-8")

# (1) lineage normalization
check("1.1 same URL, tracking params stripped",
      I.lineage_key({"url": "https://www.example.com/p/?utm_source=x&b=1"}) ==
      I.lineage_key({"url": "http://example.com/p?b=1"}))
check("1.2 same work reprinted at another host collapses",
      I.lineage_key({"author": "McKay", "title": "Creative Orchestration", "url": "https://a.com/x"}) ==
      I.lineage_key({"author": "mckay", "title": "Creative  Orchestration", "url": "https://b.com/y"}))
check("1.3 different works stay distinct",
      I.lineage_key({"author": "McKay", "title": "Creative Orchestration"}) !=
      I.lineage_key({"author": "Kirby", "title": "Textbook"}))
check("1.4 reprints count once",
      I.independent_source_count([{"url": "https://example.com/p?utm_source=x"},
                                  {"url": "https://example.com/p"},
                                  {"url": "https://other.com/q"}]) == 2)
check("1.5 reprint groups found",
      len(I.find_reprints([{"url": "https://example.com/p"},
                           {"url": "https://example.com/p?fbclid=z"}])) == 1)

# ---------------------------------------------------------------- passed-step fixtures
run_id = make_run("TEST-R4-IMM-001", "TEST-R4-IMM-001-r1")
# a passed generic practice step (2 independent sources) -> passed index entry
rc, dd = enqueue(run_id, {"kind": "practice",
                          "independent_sources": ["https://example.com/src-a",
                                                  "https://other.com/src-b"],
                          "knowledge_id": "k-r4-src", "claim": "r4 fixture: two sources corroborate"})
check("1.6 fixture practice enqueued", dd.get("ok") is True, str(dd)[:100])
rc, dd = run_cli("step", "--run", run_id)
check("1.7 fixture practice PASSES", dd.get("result", {}).get("outcome") == "PASS",
      str(dd.get("result", {}))[:120])

# (2) per-type admission via promote
def base_unit(kid, claim, claim_type, **kw):
    u = {"knowledge_id": kid, "claim": claim, "mechanism": "r4 fixture",
         "evidence_ids": [], "locator": "p. 12", "applicability": "test only",
         "prerequisites": [], "counterexamples": [], "conflicts": [],
         "source_lineage": [], "test_ids": [], "epistemic_status": "SUPPORTED",
         "validation_status": "NOT_TESTED", "claim_type": claim_type}
    u.update(kw)
    return u

# 2a AUDITORY: full-looking evidence, still never promotes
rc, dd = commit_unit(base_unit(
    "k-r4-auditory", "r4 fixture: the passage sounds lush and warm",
    "AUDITORY", test_ids=["practice:k-r4-src"],
    tests=[{"input": {"question": "does it sound lush?"},
            "expected": ["lush"], "actual": "it sounds lush",
            "knowledge_id": "k-r4-auditory"}],
    evidence=[ev2("https://example.com/hear", 3)]))
check("2a.1 auditory unit committed", dd.get("ok") is True, str(dd)[:100])
rc, dd = run_cli("promote", "--domain", DOMAIN, "--knowledge-id", "k-r4-auditory")
check("2a.2 AUDITORY promote refused", rc == 2 and "AUDITORY" in str(dd), str(dd)[:160])
check("2a.3 AUDITORY stays CANDIDATE",
      (unit_by_id("k-r4-auditory") or {}).get("zone") == "CANDIDATE")

# 2b FACT, one source, no test -> refused
rc, dd = commit_unit(base_unit(
    "k-r4-fact1", "r4 fixture: single-source fact without a test",
    "FACT", evidence=[ev2("https://example.com/only", 3)]))
rc, dd = run_cli("promote", "--domain", DOMAIN, "--knowledge-id", "k-r4-fact1")
check("2b FACT one source + no test refused", rc == 2 and "independent" in str(dd), str(dd)[:160])

# 2c FACT, two reprints (same author+title) -> refused (counts once)
rc, dd = commit_unit(base_unit(
    "k-r4-fact-reprint", "r4 fixture: reprint pair pretends to be two sources",
    "FACT", evidence=[
        {"source": "https://a.com/mckay", "url": "https://a.com/mckay",
         "author": "McKay", "title": "Creative Orchestration",
         "locator": "p. 3", "tier": 1, "retrieved_at": NOW,
         "scope": "modern standard orchestra"},
        {"source": "https://b.com/mckay", "url": "https://b.com/mckay",
         "author": "McKay", "title": "Creative Orchestration",
         "locator": "p. 3", "tier": 1, "retrieved_at": NOW,
         "scope": "modern standard orchestra"}]))
rc, dd = run_cli("promote", "--domain", DOMAIN, "--knowledge-id", "k-r4-fact-reprint")
check("2c FACT reprint pair refused", rc == 2 and "independent" in str(dd), str(dd)[:160])

# 2d FACT, two genuinely independent tiered sources -> promotes
rc, dd = commit_unit(base_unit(
    "k-r4-fact2", "r4 fixture: McKay book Creative Orchestration outlines 8 orchestral textures",
    "FACT", evidence=[ev2("https://example.com/mckay", 1),
                      ev2("https://other.com/mckay-review", 2)]))
rc, dd = run_cli("promote", "--domain", DOMAIN, "--knowledge-id", "k-r4-fact2")
check("2d FACT two independent sources promotes", rc == 0 and dd.get("zone") == "VALIDATED",
      str(dd)[:160])

# 2e METHOD without any test -> refused
rc, dd = commit_unit(base_unit(
    "k-r4-method0", "r4 fixture: a method never performed",
    "METHOD"))
rc, dd = run_cli("promote", "--domain", DOMAIN, "--knowledge-id", "k-r4-method0")
check("2e METHOD never performed refused", rc == 2 and "METHOD" in str(dd), str(dd)[:160])

# 2f THEORY with a bound test that does not re-derive -> refused
rc, dd = commit_unit(base_unit(
    "k-r4-theory-bad", "r4 fixture: theory with a failing bound test",
    "THEORY", test_ids=["practice:k-r4-src"],
    tests=[{"input": {"x": 1}, "expected": 2, "actual": 3,
            "knowledge_id": "k-r4-theory-bad"}]))
rc, dd = run_cli("promote", "--domain", DOMAIN, "--knowledge-id", "k-r4-theory-bad")
check("2f THEORY non-reproducing test refused", rc == 2 and "re-derive" in str(dd), str(dd)[:160])

# 2g QUARANTINED unit cannot promote (task 1.6)
rc, dd = commit_unit(base_unit(
    "k-r4-quar", "r4 fixture: quarantined claim",
    "FACT", evidence=[ev2("https://example.com/q1", 3), ev2("https://other.com/q2", 3)]))
rc, dd = run_cli("quarantine", "--domain", DOMAIN, "--knowledge-id", "k-r4-quar",
                 "--reason", "test quarantine")
check("2g.1 quarantine command works", rc == 0 and dd.get("zone") == "QUARANTINED", str(dd)[:120])
rc, dd = run_cli("promote", "--domain", DOMAIN, "--knowledge-id", "k-r4-quar")
check("2g.2 QUARANTINED promote refused", rc == 2 and "QUARANTINED" in str(dd), str(dd)[:160])

# 2h conflict -> quarantine on promote (task 1.5)
# k-r4-fact2 (VALIDATED) says 8 textures; a 7-textures claim must quarantine.
rc, dd = commit_unit(base_unit(
    "k-r4-fact7", "r4 fixture: McKay book Creative Orchestration outlines 7 orchestral textures",
    "FACT", evidence=[ev2("https://example.com/m7", 3), ev2("https://other.com/m7b", 3)]))
rc, dd = run_cli("promote", "--domain", DOMAIN, "--knowledge-id", "k-r4-fact7")
check("2h.1 conflicting FACT promote refused", rc == 2, str(dd)[:160])
check("2h.2 conflicting FACT is QUARANTINED",
      (unit_by_id("k-r4-fact7") or {}).get("zone") == "QUARANTINED",
      str(unit_by_id("k-r4-fact7") or {})[:200])

# (3) counterexample marking (task 1.5): a failed practice marks the claim
rc, dd = commit_unit(base_unit(
    "k-r4-contested", "r4 fixture: claim that will fail a practice",
    "FACT", evidence=[ev2("https://example.com/c1", 3), ev2("https://other.com/c2", 3)]))
rc, dd = run_cli("promote", "--domain", DOMAIN, "--knowledge-id", "k-r4-contested")
check("3.1 contested fixture promotes first", rc == 0 and dd.get("zone") == "VALIDATED", str(dd)[:120])
rc, dd = enqueue(run_id, {"kind": "practice", "independent_sources": ["https://only-one.example/x"],
                          "knowledge_id": "k-r4-contested",
                          "claim": "r4 fixture: claim that will fail a practice"})
rc, dd = run_cli("step", "--run", run_id)
check("3.2 practice FAILs as designed", dd.get("result", {}).get("outcome") == "FAIL",
      str(dd.get("result", {}))[:120])
_u = unit_by_id("k-r4-contested") or {}
check("3.3 counterexample recorded on the unit",
      any("practice failed" in c for c in _u.get("counterexamples", [])), str(_u.get("counterexamples"))[:160])
check("3.4 VALIDATED unit flagged contested", _u.get("contested") is True)
rc, dd = run_cli("audit", "--domain", DOMAIN)
_prob = [p for p in dd.get("problems", []) if p.get("knowledge_id") == "k-r4-contested"]
check("3.5 audit flags the contested unit", len(_prob) >= 1, str(_prob)[:160])

# (4) revoke rehearsal (task 1.7): dedicated test units, then removed
rc, dd = commit_unit(base_unit(
    "k-r4-base", "r4 fixture: base unit to be revoked",
    "FACT", evidence=[ev2("https://example.com/base1", 3), ev2("https://other.com/base2", 3)]))
rc, dd = run_cli("promote", "--domain", DOMAIN, "--knowledge-id", "k-r4-base")
check("4.1 base unit promotes", rc == 0 and dd.get("zone") == "VALIDATED", str(dd)[:120])
rc, dd = commit_unit(base_unit(
    "k-r4-dep", "r4 fixture: dependent unit",
    "FACT", prerequisites=["k-r4-base"], test_ids=["practice:k-r4-base"],
    evidence=[ev2("https://example.com/dep1", 3), ev2("https://other.com/dep2", 3)]))
rc, dd = run_cli("promote", "--domain", DOMAIN, "--knowledge-id", "k-r4-dep")
check("4.2 dependent unit promotes", rc == 0 and dd.get("zone") == "VALIDATED", str(dd)[:120])
_pkg = BASE / "packages" / "test-r4-package.txt"
_pkg.write_text("TEST R4 PACKAGE (scratch, deleted by the test)\n- [k-r4-base] base unit to be revoked\n",
                encoding="utf-8")
rc, dd = run_cli("revoke", "--domain", DOMAIN, "--knowledge-id", "k-r4-base",
                 "--reason", "R4 rehearsal: fixture fact withdrawn")
check("4.3 revoke succeeds", rc == 0, str(dd)[:200])
_rep = dd.get("report", {}) if isinstance(dd, dict) else {}
check("4.4 base is REVOKED", (unit_by_id("k-r4-base") or {}).get("zone") == "REVOKED")
check("4.5 dependent demoted to CANDIDATE",
      (unit_by_id("k-r4-dep") or {}).get("zone") == "CANDIDATE",
      str(unit_by_id("k-r4-dep") or {})[:200])
check("4.6 demotion reason names the revoked unit",
      "k-r4-base" in ((unit_by_id("k-r4-dep") or {}).get("demotion_reason") or ""))
check("4.7 report lists the package", "test-r4-package.txt" in (_rep.get("packages_listing_unit") or []),
      str(_rep.get("packages_listing_unit")))
check("4.8 report ran regress", isinstance(_rep.get("regress_summary_after_revoke"), dict)
      and "validated" in (_rep.get("regress_summary_after_revoke") or {}),
      str(_rep.get("regress_summary_after_revoke"))[:160])
check("4.9 revoke is idempotent", run_cli("revoke", "--domain", DOMAIN,
      "--knowledge-id", "k-r4-base", "--reason", "again")[1].get("duplicate") is True)
rc, dd = run_cli("promote", "--domain", DOMAIN, "--knowledge-id", "k-r4-base")
check("4.10 REVOKED unit cannot promote", rc == 2 and "REVOKED" in str(dd), str(dd)[:120])

# (5) contract-scoped expand (task 2.1)
run2 = make_run("TEST-R4-SCOPE-001", "TEST-R4-SCOPE-001-r1")
# in-scope CANDIDATE unit committed by THIS run (seed_claim step)
rc, dd = enqueue(run2, {"kind": "seed_claim", "knowledge_id": "k-r4-in-scope",
                        "claim": "r4 fixture: in-scope unit",
                        "evidence_ids": ["seed-kirby-textbook-v3"],
                        "source_lineage": ["seed-kirby-textbook-v3"],
                        "prerequisites": ["in-scope-prereq-topic"]})
rc, dd = run_cli("step", "--run", run2)
check("5.1 in-scope unit committed by the run",
      (unit_by_id("k-r4-in-scope") or {}).get("zone") == "CANDIDATE", str(dd)[:160])
# out-of-scope domain CANDIDATE unit: old gap, unrelated seeds, not committed here
rc, dd = commit_unit(base_unit(
    "k-r4-old-gap", "r4 fixture: old domain gap, unrelated to this run",
    "FACT", evidence_ids=["seed-some-other"], source_lineage=["seed-some-other"],
    prerequisites=["unrelated-old-prereq-topic"]))
rc, dd = run_cli("expand", "--run", run2)
check("5.2 expand runs", rc == 0, str(dd)[:160])
_q = (json.loads((BASE / "runs" / run2 / "checkpoint.json").read_text())
      .get("queue", []))
check("5.3 in-scope prereq IS queued",
      any(i.get("topic") == "in-scope-prereq-topic" for i in _q), str(_q)[:300])
check("5.4 out-of-scope prereq is NOT queued",
      not any(i.get("topic") == "unrelated-old-prereq-topic" for i in _q), str(_q)[:300])
_bl = BASE / "runs" / run2 / "backlog.md"
check("5.5 backlog file records the out-of-scope gap",
      _bl.exists() and "unrelated-old-prereq-topic" in _bl.read_text(), "")
check("5.6 expand reports the backlog count", dd.get("backlog_out_of_scope", 0) >= 1,
      str(dd)[:200])

# (6) run-loop: per-round ledger, model identity, tamper refusal (tasks 2.2-2.4)
run3 = make_run("TEST-R4-LOOP-001", "TEST-R4-LOOP-001-r1")
_c = json.loads((BASE / "contracts" / "TEST-R4-LOOP-001.json").read_text())
_c["max_steps"] = 4
(BASE / "contracts" / "TEST-R4-LOOP-001.json").write_text(json.dumps(_c, ensure_ascii=False, indent=2))
# recreate the run so the ledger freezes max_steps=4
rc, dd = run_cli("create-run", str(BASE / "contracts" / "TEST-R4-LOOP-001.json"),
                 "--run-id", run3, "--force")
check("6.0 loop run created with max_steps 4", dd.get("ok") is True, str(dd)[:120])
for i in range(1, 5):
    rc, dd = enqueue(run3, {"kind": "sleep_test", "_test_only": True, "sleep_s": 2,
                            "knowledge_id": f"k-r4-loop-{i}",
                            "claim": f"r4 fixture: loop slow step {i}"})
    assert dd.get("ok") is True, dd
_loop_proc = subprocess.Popen(
    ["python3", str(BASE / "bin/autolearn.py"), "run-loop", "--run", run3,
     "--max-rounds", "3", "--model-label", "test-model-r4",
     "--strategy-note", "test strategy: expand-first"],
    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

def _tamper():
    # Tamper the CONTRACT (not the ledger): steps rewrite ledger.json on
    # every save, so a ledger edit made mid-step would be clobbered by the
    # in-flight step's stale copy — a file race, not a detector failure.
    # The contract is never rewritten by steps, so this tamper persists
    # until the loop's round-2 integrity check refuses and restores it.
    time.sleep(3)
    cp = BASE / "runs" / run3 / "contract.json"
    try:
        con = json.loads(cp.read_text())
        con["max_steps"] = 999
        cp.write_text(json.dumps(con, ensure_ascii=False, indent=2))
        print("TAMPER applied: contract max_steps -> 999")
    except Exception as e:
        print(f"TAMPER failed: {e}")

threading.Thread(target=_tamper, daemon=True).start()
try:
    _out, _err = _loop_proc.communicate(timeout=120)
    _loop_rc = _loop_proc.returncode
except subprocess.TimeoutExpired:
    _loop_proc.kill()
    _out, _err = _loop_proc.communicate()
    _loop_rc = "TIMEOUT"
check("6.1 run-loop finishes", _loop_rc == 0, f"rc={_loop_rc} err={_err[-300:]} out={_out[-300:]}")
_events = [json.loads(l) for l in (BASE / "runs" / run3 / "events.jsonl").read_text().splitlines() if l.strip()]
check("6.2 tamper was detected and refused",
      any(e.get("event") == "contract_tamper_refused" for e in _events),
      str([e.get("event") for e in _events]))
_led = json.loads((BASE / "runs" / run3 / "ledger.json").read_text())
check("6.3 frozen contract restored (max_steps back to 4)",
      json.loads((BASE / "runs" / run3 / "contract.json").read_text()).get("max_steps") == 4,
      str(json.loads((BASE / "runs" / run3 / "contract.json").read_text()).get("max_steps")))
check("6.3b ledger limits were never raised",
      _led["limits"].get("max_steps") == 4, str(_led["limits"]))
check("6.4 loop stayed within the ORIGINAL budget and kept its progress",
      _led["used"].get("steps", 0) == 4, str(_led["used"]))
_rounds = [json.loads(l) for l in (BASE / "runs" / run3 / "rounds.jsonl").read_text().splitlines() if l.strip()]
check("6.5 per-round ledger exists", len(_rounds) >= 1, f"rounds={len(_rounds)}")
_r0 = _rounds[0] if _rounds else {}
check("6.6 round records expected benefit + knowledge increment",
      "expected_benefit" in _r0 and "knowledge_increment" in _r0, str(_r0)[:300])
check("6.7 round records practice passes/failures + resources",
      "practice" in _r0 and "resources" in _r0 and _r0.get("resources", {}).get("cost_usd_unknown") is True,
      str(_r0)[:300])
check("6.8 round records executor version + model label",
      _r0.get("executor_version") == I.EXECUTOR_VERSION and _r0.get("model_label") == "test-model-r4",
      str(_r0)[:300])
check("6.9 round records strategy change AND weight constancy",
      "expand-first" in str(_r0.get("strategy_change")) and "no fine-tuning" in str(_r0.get("weight_change")),
      str(_r0)[:300])
rc, dd = run_cli("report", "--run", run3)
check("6.10 report carries model label + strategy + weight note",
      dd.get("model_label") == "test-model-r4"
      and "no fine-tuning" in str(dd.get("weight_change"))
      and len(dd.get("rounds_ledger", [])) >= 1, str(dd)[:300])

# (7b) evidence tier / staleness / scope (tasks 1.2, 1.4)
rc, dd = commit_unit(base_unit(
    "k-r4-stale", "r4 fixture: stale evidence with a mismatched scope",
    "FACT", evidence=[
        {"source": "https://example.com/old", "url": "https://example.com/old",
         "locator": "p. 9", "tier": 4, "retrieved_at": "2020-01-01T00:00:00+00:00",
         "scope": "baroque pitch"},
        ev2("https://other.com/fresh", 3)]))
rc, dd = run_cli("audit", "--domain", DOMAIN)
_warn = [w for w in dd.get("warnings", []) if w.get("knowledge_id") == "k-r4-stale"]
check("7b.1 audit warns on stale evidence (>365d)",
      any("days old" in str(w) for w in _warn), str(_warn)[:300])
check("7b.2 audit warns on scope mismatch",
      any("scope" in str(w) for w in _warn), str(_warn)[:300])
rc, dd = commit_unit(base_unit(
    "k-r4-notier", "r4 fixture: evidence without a recorded tier",
    "FACT", evidence=[
        {"source": "https://example.com/nt1", "url": "https://example.com/nt1",
         "locator": "p. 1", "retrieved_at": NOW, "scope": "modern standard orchestra"},
        ev2("https://other.com/nt2", 3)]))
rc, dd = run_cli("promote", "--domain", DOMAIN, "--knowledge-id", "k-r4-notier")
check("7b.3 FACT with unrecorded tier refused", rc == 2 and "tier" in str(dd), str(dd)[:200])

# (7) cost gate (task 3.5): cost_limit=0 refuses a potentially-charged item
run4 = make_run("TEST-R4-COST-001", "TEST-R4-COST-001-r1")
rc, dd = enqueue(run4, {"kind": "model-call", "cost_class": "potential-charge",
                        "knowledge_id": "k-r4-charged",
                        "claim": "r4 fixture: would-be charged call"})
check("7.1 charged item enqueued", dd.get("ok") is True, str(dd)[:100])
rc, dd = enqueue(run4, {"kind": "sleep_test", "_test_only": True, "sleep_s": 1,
                        "knowledge_id": "k-r4-after-gate",
                        "claim": "r4 fixture: step after the gate"})
rc, dd = run_cli("step", "--run", run4)
check("7.2 charged item refused by the cost gate",
      dd.get("result", {}).get("outcome") == "COST_GATE_REFUSED", str(dd)[:200])
check("7.3 refused item committed nothing",
      unit_by_id("k-r4-charged") is None)
rc, dd = run_cli("step", "--run", run4)
check("7.4 run continues with the next item",
      dd.get("result", {}).get("outcome") == "RECORDED", str(dd)[:160])

# (8) ledger-limits integrity, direct unit test (task 2.3, second half):
# tamper the ledger limits on a synthetic frozen state; the helper must
# restore ONLY the limits and keep legitimate used counters.
import autolearn as _AL
_rd = BASE / "runs" / run4
_frozen_c = (_rd / "contract.json").read_bytes()
_frozen_l = (_rd / "ledger.json").read_bytes()
_fp = {"contract": _AL.sha256_text(_frozen_c.decode("utf-8")),
       "ledger_limits": _AL.sha256_text(json.dumps(
           json.loads(_frozen_l.decode("utf-8"))["limits"],
           ensure_ascii=False, sort_keys=True))}
_led = json.loads(_frozen_l.decode("utf-8"))
_led["limits"]["max_steps"] = 999
_led["used"]["steps"] = 3
(_rd / "ledger.json").write_text(json.dumps(_led, ensure_ascii=False, indent=2))
_ref = _AL._integrity_check(_rd, _fp, _frozen_c, _frozen_l, rnd=99)
_after = json.loads((_rd / "ledger.json").read_text())
check("8.1 ledger tamper detected", _ref == 1, f"refusals={_ref}")
check("8.2 ledger limits restored",
      _after["limits"].get("max_steps") == json.loads(_frozen_l.decode("utf-8"))["limits"]["max_steps"],
      str(_after["limits"]))
check("8.3 legitimate used counters kept (not rewound)", _after["used"].get("steps") == 3,
      str(_after["used"]))
# clean contract tamper must NOT fire
_ref2 = _AL._integrity_check(_rd, _fp, _frozen_c, _frozen_l, rnd=100)
check("8.4 clean state passes with 0 refusals", _ref2 == 0, f"refusals={_ref2}")

# ---------------------------------------------------------------- cleanup + verdict
print()
print("--- cleanup: deleting ONLY R4 scratch assets ---")
for run_id in RUNS_CREATED:
    shutil.rmtree(BASE / "runs" / run_id, ignore_errors=True)
    print(f"removed run {run_id}")
for p in CONTRACTS_CREATED:
    try:
        p.unlink()
        print(f"removed contract {p.name}")
    except FileNotFoundError:
        pass
_pkg = BASE / "packages" / "test-r4-package.txt"
if _pkg.exists():
    _pkg.unlink()
    print("removed package test-r4-package.txt")
shutil.rmtree(BASE / "domains" / DOMAIN, ignore_errors=True)
print(f"removed domain {DOMAIN}")
for f in Path("/tmp").glob("r4-unit-*.json"):
    f.unlink(missing_ok=True)
for f in Path("/tmp").glob("r4-item-*.json"):
    f.unlink(missing_ok=True)

# the real domain must be untouched: audit still 0 problems
rc, dd = run_cli("audit", "--domain", "jrpg-orchestration")
_real_ok = dd.get("summary", {}).get("with_problems") == 0
check("cleanup real domain audit still 0 problems", _real_ok, str(dd.get("summary")))
_after_ids = _real_domain_ids()
check("cleanup real domain lost nothing (before ids all still present)",
      REAL_BEFORE_IDS <= _after_ids,
      f"before={len(REAL_BEFORE_IDS)} after={len(_after_ids)} missing={sorted(REAL_BEFORE_IDS - _after_ids)[:5]}")
check("cleanup no R4-test id leaked into the real domain",
      not any(i.startswith("k-r4-") for i in _after_ids))

print()
if FAILURES:
    print(f"{len(FAILURES)} FAILURES: {FAILURES}")
    sys.exit(1)
print("ALL R4 IMMUNITY TESTS PASS")
