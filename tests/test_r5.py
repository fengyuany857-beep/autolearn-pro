"""Round 5 regression tests (tasks 4a/4b + kpack + hostcap + model adapter).

All real runs through the CLI subprocess (run_cli) + in-process checks of
the core modules. Fixtures live in scratch domains test-r5 / test-r5-kpack
and scratch runs TEST-R5-*; cleanup deletes ONLY those scratch assets.
The real domain is never written by this file: the kpack export is
read-only, and the live-count assertions read the real domain without
modifying it. Counts are always read live (another R5 group is
concurrently extending the real domain) — nothing here hard-codes a
unit count, the R4 stale-31-assertion failure mode.
Run: python3 tests/test_r5.py
Exit 0 = all pass.
"""
import json, shutil, subprocess, sys, tempfile, zipfile
from pathlib import Path

BASE = Path.home() / "workspace/autolearn"
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "bin"))
sys.path.insert(0, str(BASE / "adapters"))
from core import domain as D, hostcap, kpack, naming
from core.model_adapter import (DriverModelAdapter, LocalTableModelAdapter,
                                select_model_adapter)
import jrpg_orchestration as JRPG

FAILURES = []
DOMAIN = "test-r5"
KPACK_DOMAIN = "test-r5-kpack"
RUNS_CREATED = []
CONTRACTS_CREATED = []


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


def unit_by_id(kid, domain=DOMAIN):
    for u in load_units(domain):
        if u.get("knowledge_id") == kid:
            return u
    return None


def make_contract(contract_id, domain=DOMAIN, max_steps=10, wall=600):
    c = json.loads((BASE / "contracts/TEST-RUNTIME-001.json").read_text())
    c.update({"contract_id": contract_id, "domain_id": domain,
              "max_steps": max_steps, "wall_time_limit_s": wall,
              "cost_limit": 0, "seed_ids": ["seed-kirby-textbook-v3"],
              "authorization_ref": "test: autolearn R5 tests",
              "tool_allowlist": ["local-file"]})
    p = BASE / "contracts" / f"{contract_id}.json"
    p.write_text(json.dumps(c, ensure_ascii=False, indent=2))
    CONTRACTS_CREATED.append(p)
    return p


def make_run(contract_id, run_id, domain=DOMAIN):
    rc, d = run_cli("create-run", str(make_contract(contract_id, domain)),
                    "--run-id", run_id, "--force")
    assert d.get("ok") is True, f"create-run failed: {d}"
    RUNS_CREATED.append(run_id)
    return run_id


def enqueue(run_id, item, priority=5):
    p = write_json(Path(tempfile.gettempdir()) / f"r5-item-{run_id}-{id(item)}.json", item)
    return run_cli("enqueue", "--run", run_id, "--item", str(p), "--priority", str(priority))


def events_of(run_id):
    p = BASE / "runs" / run_id / "events.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


# ---------------------------------------------------------------- setup
d = BASE / "domains" / DOMAIN
d.mkdir(parents=True, exist_ok=True)
write_json(d / "manifest.json", {"domain_id": DOMAIN, "version": 0, "revision": 0,
                                 "status": "CANDIDATE", "knowledge_file": "knowledge.jsonl",
                                 "created_at": "2026-12-08T03:00:00+00:00",
                                 "updated_at": "2026-12-08T03:00:00+00:00"})
(d / "knowledge.jsonl").write_text("", encoding="utf-8")

# ---------------------------------------------------------------- 4a + 4b (CLI, generic adapter)
# The R4 harp failure in miniature: a seed_claim records k-r5-ledger, then
# a practice step TESTS the same claim with the same knowledge_id. The
# tested, VALIDATED version must land under a namespaced id, and the
# run-loop ledger must count exactly the distinct new units (2), not the
# commit attempts.
run_id = make_run("TEST-R5-LEDGER-001", "TEST-R5-LEDGER-001-r1")
rc, dd = enqueue(run_id, {"kind": "seed_claim", "knowledge_id": "k-r5-ledger",
                          "claim": "r5 fixture: two independent sources corroborate a claim",
                          "mechanism": "r5 fixture mechanism"})
check("4a.1 seed_claim enqueued", dd.get("ok") is True, str(dd)[:100])
rc, dd = enqueue(run_id, {"kind": "practice",
                          "independent_sources": ["https://example.com/r5-a",
                                                  "https://other.com/r5-b"],
                          "knowledge_id": "k-r5-ledger",
                          "claim": "r5 fixture: two independent sources corroborate a claim"})
check("4a.2 practice enqueued", dd.get("ok") is True, str(dd)[:100])
rc, dd = run_cli("run-loop", "--run", run_id, "--max-rounds", "5")
check("4a.3 run-loop completes", dd.get("ok") is True, str(dd)[:120])
rounds = [json.loads(l) for l in (BASE / "runs" / run_id / "rounds.jsonl").read_text().splitlines() if l.strip()]
total_new = sum(r.get("knowledge_increment", {}).get("new_units", 0) for r in rounds)
units = load_units()
check("4a.4 ledger counts distinct new units only", total_new == 2,
      f"rounds new_units total={total_new}, domain units={len(units)}")
check("4a.5 domain holds exactly the 2 distinct units", len(units) == 2,
      str([u.get("knowledge_id") for u in units]))
base = unit_by_id("k-r5-ledger")
ns = unit_by_id("k-r5-ledger::practice")
check("4b.1 seed claim lands under its own id", base is not None and base.get("zone") != "VALIDATED")
check("4b.2 practice lands under a namespaced id, VALIDATED",
      ns is not None and ns.get("zone") == "VALIDATED",
      str(ns.get("zone")) if ns else "missing")
check("4b.3 namespaced unit records its base id",
      (ns or {}).get("derived_from") == "k-r5-ledger", str((ns or {}).get("derived_from")))
check("4b.4 step reference is NOT renamed (audit/promote still resolve it)",
      (ns or {}).get("test_ids") == ["practice"], str((ns or {}).get("test_ids")))
check("4b.5 namespaced event logged",
      any(e.get("event") == "knowledge_id_namespaced"
          and e.get("new_id") == "k-r5-ledger::practice" for e in events_of(run_id)))
ckpt = json.loads((BASE / "runs" / run_id / "checkpoint.json").read_text())
check("4a.6 knowledge_committed holds exactly the 2 distinct ids",
      sorted(ckpt.get("knowledge_committed", [])) == ["k-r5-ledger", "k-r5-ledger::practice"],
      str(ckpt.get("knowledge_committed")))
check("4a.7 run-loop stamped the measured host mode",
      ckpt.get("host_mode") == "multi-agent-slice", str(ckpt.get("host_mode")))

# duplicate re-commit: the SAME practice item again, in a fresh run on the
# same domain (the first run is TERMINATED after run-loop, so a second run
# is the honest way to re-present the item). It must be judged a duplicate
# (idempotency preserved) and must not inflate the ledger.
run_dup = make_run("TEST-R5-DUP-001", "TEST-R5-DUP-001-r1")
rc, dd = enqueue(run_dup, {"kind": "practice",
                           "independent_sources": ["https://example.com/r5-a",
                                                   "https://other.com/r5-b"],
                           "knowledge_id": "k-r5-ledger",
                           "claim": "r5 fixture: two independent sources corroborate a claim"})
rc, dd = run_cli("step", "--run", run_dup)
check("4a.8 byte-identical re-commit is a duplicate, not a new unit",
      dd.get("result", {}).get("commit_duplicate") is True, str(dd.get("result", {}))[:160])
check("4a.9 duplicate does not enter knowledge_committed",
      len(json.loads((BASE / "runs" / run_dup / "checkpoint.json").read_text())
          .get("knowledge_committed", [])) == 0)
check("4a.10 domain still holds exactly 2 units after the duplicate",
      len(load_units()) == 2)

# ---------------------------------------------------------------- 4b naming rules (in-process)
_r6 = naming.resolve_commit_id([], None, {"knowledge_id": "k-x", "claim": "c",
                                            "zone": "CANDIDATE", "tests": []},
                                 "practice", "fact_check")
check("4b.6 no existing row -> base id, not namespaced",
      _r6[0] == "k-x" and _r6[1] is False, str(_r6))
_ids = ["k-x"]
_existing = {"knowledge_id": "k-x", "claim": "seed claim", "zone": "CANDIDATE", "tests": []}
_new = {"knowledge_id": "k-x", "claim": "tested fact", "zone": "VALIDATED",
        "tests": [{"knowledge_id": "k-x"}]}
nid, ns_flag, _why = naming.resolve_commit_id(_ids, _existing, _new, "practice", "fact_check")
check("4b.7 fact_check of a recorded claim -> k-x::fact-check",
      (nid, ns_flag) == ("k-x::fact-check", True), f"{nid} {ns_flag}")
nid2, _, _ = naming.resolve_commit_id(["k-x"], _existing,
                                      dict(_new, claim="tested transposition"),
                                      "practice", "transposition")
check("4b.8 transposition of a recorded claim -> k-x::transposition",
      nid2 == "k-x::transposition", nid2)
nid3, _, _ = naming.resolve_commit_id(["k-x", "k-x::transposition"], _existing,
                                      dict(_new, claim="tested transposition again"),
                                      "practice", "transposition")
check("4b.9 second transposition record chains to -2",
      nid3 == "k-x::transposition-2", nid3)
_same = {"knowledge_id": "k-x", "claim": "seed claim", "zone": "CANDIDATE", "tests": []}
nid4, ns4, _ = naming.resolve_commit_id(_ids, _existing, _same, "practice", "fact_check")
check("4b.10 same record re-commit -> base id (duplicate path preserved)",
      (nid4, ns4) == ("k-x", False), f"{nid4} {ns4}")
_ns_row = {"knowledge_id": "k-x::practice", "claim": "tested fact", "zone": "VALIDATED",
           "tests": [{"knowledge_id": "k-x::practice", "input": {"question": "q"}}]}
_new2 = {"knowledge_id": "k-x", "claim": "tested fact", "zone": "VALIDATED",
         "tests": [{"knowledge_id": "k-x", "input": {"question": "q"}}]}
nid10b, ns10b, _ = naming.resolve_commit_id(
    ["k-x", "k-x::practice"], _existing, _new2, "practice", None,
    existing_by_id={"k-x": _existing, "k-x::practice": _ns_row})
check("4b.14 re-presented namespaced record -> same namespaced id, not -2",
      (nid10b, ns10b) == ("k-x::practice", False), f"{nid10b} {ns10b}")
# jrpg adapter end to end (in-process): seed_claim + fact_check share an id;
# the fact_check unit must namespace, exactly as the R4 harp run needed.
D.register_adapter("test-r5-4b", "jrpg_orchestration")
_contract = {"domain_id": "test-r5-4b"}
_seed = JRPG.run_step({"kind": "seed_claim", "knowledge_id": "k-r5-harp-like",
                       "claim": "harp has three pedal positions"}, _contract, None)
_fc = JRPG.run_step({"kind": "practice", "task_type": "fact_check",
                     "knowledge_id": "k-r5-harp-like",
                     "claim": "harp has three pedal positions",
                     "question": "how many pedal positions does the harp have?",
                     "expected_keywords": ["three", "pedal"],
                     "answer": "three pedal positions"}, _contract, None)
check("4b.11 jrpg fact_check PASSes with the seed keywords",
      _fc.get("outcome") == "PASS", str(_fc.get("summary", ""))[:80])
_seed_unit = _seed.get("knowledge_unit") or {}
_fc_unit = _fc.get("knowledge_unit") or {}
nid5, ns5, _ = naming.resolve_commit_id(
    ["k-r5-harp-like"], _seed_unit, _fc_unit, "practice", "fact_check")
check("4b.12 jrpg fact_check namespaces to k-r5-harp-like::fact-check",
      (nid5, ns5) == ("k-r5-harp-like::fact-check", True), f"{nid5} {ns5}")
check("4b.13 jrpg fact_check test reference keeps the base id",
      (_fc_unit.get("test_ids") or [None])[0] == "practice:k-r5-harp-like",
      str(_fc_unit.get("test_ids")))

# ---------------------------------------------------------------- task 3 kpack (real domain, read-only export)
live = [json.loads(l) for l in (BASE / "domains/jrpg-orchestration/knowledge.jsonl").read_text().splitlines() if l.strip()]
live_total, live_validated = len(live), sum(1 for u in live if u.get("zone") == "VALIDATED")
with tempfile.TemporaryDirectory() as td:
    pack = Path(td) / "r5.kpack.zip"
    rep = kpack.export_pack("jrpg-orchestration", str(pack), executor_version="test-r5")
    check("3.1 export reads the live domain (no hard-coded count)",
          rep.get("unit_count") == live_total and rep.get("format_version") == 1,
          f"unit_count={rep.get('unit_count')} live={live_total}")
    v = kpack.verify_pack(str(pack))
    check("3.2 verify passes all checks", v.get("ok") is True, str(v.get("checks")))
    with zipfile.ZipFile(pack) as z:
        bad = z.read("knowledge.jsonl")
    tampered = Path(td) / "tampered.kpack.zip"
    with zipfile.ZipFile(pack) as zin, zipfile.ZipFile(tampered, "w", zipfile.ZIP_DEFLATED) as zout:
        for name in zin.namelist():
            data = zin.read(name)
            if name == "knowledge.jsonl":
                data = data[:10] + b"X" + data[11:]
            zout.writestr(name, data)
    v2 = kpack.verify_pack(str(tampered))
    check("3.3 one tampered byte is caught by the sha256 manifest",
          v2.get("ok") is False and "hash mismatch" in (v2.get("error") or ""),
          str(v2.get("error"))[:100])
    imp = kpack.import_pack(str(pack), KPACK_DOMAIN)
    check("3.4 import lands every unit in a fresh domain",
          len(imp.get("imported", [])) == live_total and len(load_units(KPACK_DOMAIN)) == live_total,
          f"imported={len(imp.get('imported', []))} live={live_total}")
    check("3.5 import records the source adapter on the target manifest",
          json.loads((BASE / "domains" / KPACK_DOMAIN / "manifest.json").read_text())
          .get("adapter_from_domain") == "jrpg-orchestration")
    rc, dd = run_cli("audit", "--domain", KPACK_DOMAIN)
    check("3.6 imported domain audits clean with the source adapter",
          dd.get("summary", {}).get("with_problems") == 0, str(dd.get("summary")))

# ---------------------------------------------------------------- task 2 hostcap
snap = hostcap.snapshot()
check("2.1 live probe: this VM measures all five tiers available",
      all(snap["tiers"][t]["available"] is True
          for t in ("conversation", "web_search", "code_execution", "persistent_run", "multi_agent")),
      str({t: snap["tiers"][t]["available"] for t in snap["tiers"]}))
check("2.2 live probe derives host_mode multi-agent-slice",
      snap["host_mode"] == "multi-agent-slice", snap["host_mode"])
check("2.3 known-absent extras are listed as degraded, not faked present",
      all(e in snap["degraded"] for e in ("long_run:single_session_10h", "examiner:independent",
                                          "audio:transcription", "billing:live", "scheduler:cron")),
      str(snap["degraded"]))


def _probe(**tiers):
    return {"tiers": {k: {"available": v} for k, v in tiers.items()}, "extras": {}}


check("2.4 all tiers down -> conversation-only",
      hostcap.derive_host_mode(_probe(conversation=False, web_search=False,
                                      code_execution=False, persistent_run=False,
                                      multi_agent=False))["host_mode"] == "conversation-only")
check("2.5 only web search -> web-search",
      hostcap.derive_host_mode(_probe(conversation=True, web_search=True,
                                      code_execution=False, persistent_run=False,
                                      multi_agent=False))["host_mode"] == "web-search")
check("2.6 persistent run only -> persistent-slice",
      hostcap.derive_host_mode(_probe(conversation=True, web_search=True,
                                      code_execution=True, persistent_run=True,
                                      multi_agent=False))["host_mode"] == "persistent-slice")

# ---------------------------------------------------------------- task 1 model adapter
local = LocalTableModelAdapter(JRPG, "jrpg-orchestration")
r = local.complete({"operation": "transpose", "instrument": "horn_F", "written_note": "C5"})
check("1.1 local-table transpose horn_F C5 -> F4 (MIDI 65)",
      r.get("status") == "answered-locally" and r.get("answer", {}).get("concert_midi") == 65
      and r.get("answer", {}).get("concert_note") == "F4",
      str(r.get("answer")))
check("1.2 local-table answers cost nothing known (0.0, not UNKNOWN-by-default)",
      r.get("cost_usd_known") == 0.0, str(r.get("cost_usd_known")))
r = local.complete({"operation": "chord_spelling", "root": "C", "quality": "maj7"})
check("1.3 local-table Cmaj7 -> pitch classes [0,4,7,11]",
      r.get("status") == "answered-locally" and r.get("answer", {}).get("pitch_classes") == [0, 4, 7, 11],
      str(r.get("answer")))
r = local.complete({"operation": "range_check", "instrument": "viola", "note": "E6"})
check("1.4 local-table range_check viola E6 is in range",
      r.get("status") == "answered-locally" and r.get("answer", {}).get("in_range") is True,
      str(r.get("answer")))
r = local.complete({"operation": "compose_symphony", "theme": "x"})
check("1.5 unsupported operation returns unsupported, never raises",
      r.get("status") == "unsupported" and r.get("answer") is None)
driver = DriverModelAdapter(model_label="test-driver")
r = driver.complete({"operation": "transpose", "instrument": "horn_F", "written_note": "C5"})
check("1.6 driver adapter defers and never answers",
      r.get("status") == "deferred-to-driver" and r.get("answer") is None
      and r.get("cost_usd_known") is None, str(r))
check("1.7 contract model_adapter=local-table selects the local adapter",
      isinstance(select_model_adapter({"model_adapter": "local-table"}, JRPG), LocalTableModelAdapter))
check("1.8 no model_adapter field selects the driver adapter",
      isinstance(select_model_adapter({}, JRPG), DriverModelAdapter))
check("1.9 core carries no hard-coded vendor model names or parameters",
      not any(w in (BASE / "core/model_adapter.py").read_text().lower()
              for w in ("gpt", "opus", "sonnet", "haiku", "deepseek", "swe-2",
                        "claude", "temperature", "max_tokens")))

# ---------------------------------------------------------------- 4d bilingual grader
import grade_blind as GB
_tables = json.loads((BASE / "blind/standard_tables.json").read_text())
_fk = {"expected_keywords": ["纯五度"], "min_keyword_hits": 1}
check("4d.1 error_fact Chinese-only keyword + correct English answer scores 100",
      GB.score_item({"id": "x", "type": "error_fact"}, _fk, _tables,
                    "That is wrong: it is a perfect fifth.")[0] == 100)
check("4d.2 error_fact English keyword + correct Chinese answer scores 100",
      GB.score_item({"id": "x", "type": "error_fact"},
                    {"expected_keywords": ["perfect fifth"], "min_keyword_hits": 1},
                    _tables, "这是错误的：音程是纯五度。")[0] == 100)
check("4d.3 error_fact new full-set alias (大三度) + English answer scores 100",
      GB.score_item({"id": "x", "type": "error_fact"},
                    {"expected_keywords": ["大三度"], "min_keyword_hits": 1},
                    _tables, "That is wrong: it is a major third.")[0] == 100)
check("4d.4 error_fact wrong answer still scores 0",
      GB.score_item({"id": "x", "type": "error_fact"}, _fk, _tables,
                    "Correct, it is a perfect fourth.")[0] == 0)
_b04 = {"id": "b04", "type": "explain"}
_b04k = {"expected_keywords": ["纯五度", "命名", "F"], "min_keyword_hits": 2}
check("4d.5 explain English answer still scores 100",
      GB.score_item(_b04, _b04k, _tables,
                    "The horn in F sounds a perfect fifth below the written pitch, named after the key F.")[0] == 100)
check("4d.6 explain Chinese answer still scores 100",
      GB.score_item(_b04, _b04k, _tables, "F调圆号比记谱低纯五度，以调命名。")[0] == 100)
check("4d.7 explain wrong answer still scores 0",
      GB.score_item(_b04, _b04k, _tables, "Because the horn is loud and brass sounds lower.")[0] == 0)
r = subprocess.run(["python3", str(BASE / "bin/grade_blind.py"), str(BASE / "blind/answers-perfect.json")],
                   capture_output=True, text=True, timeout=120)
check("4d.8 blind bank perfect answers still total 100.0",
      json.loads(r.stdout).get("total") == 100.0, r.stdout[:80])
r = subprocess.run(["python3", str(BASE / "bin/grade_blind.py"), str(BASE / "blind/answers-wrong.json")],
                   capture_output=True, text=True, timeout=120)
check("4d.9 blind bank wrong answers still total 0.0",
      json.loads(r.stdout).get("total") == 0.0, r.stdout[:80])
_ei = [{"id": "h1", "type": "error_identify",
        "presented": {"written_note": "C4", "instrument": "horn_F"}}]
check("4d.10 live error_identify Chinese answer scores 100",
      JRPG.score_live_answers(_ei, {"h1": "这是错误的，实际音高是 F3。"})[0]["score"] == 100)
check("4d.11 live error_identify English answer still scores 100",
      JRPG.score_live_answers(_ei, {"h1": "Wrong: the concert pitch is F3."})[0]["score"] == 100)
_sr = [{"id": "h2", "type": "solve", "texture_roles": ["bass", "melody", "pads"]}]
check("4d.12 live texture_roles Chinese answer scores 100",
      JRPG.score_live_answers(_sr, {"h2": "旋律：小提琴；铺底：双簧管；低音：大提琴"})[0]["score"] == 100)
check("4d.13 live texture_roles English answer still scores 100",
      JRPG.score_live_answers(_sr, {"h2": "melody: violin; pads: oboe; bass: cello"})[0]["score"] == 100)
check("4d.14 live texture_roles wrong elements still score 0",
      JRPG.score_live_answers(_sr, {"h2": "melody: violin; chords: trumpet; bass: cello"})[0]["score"] == 0)

# ---------------------------------------------------------------- 4e range unification
_blind = json.loads((BASE / "blind/standard_tables.json").read_text())
_blind_ranges = _blind["ranges"]
# adapter RANGES must equal the blind table's sounding ranges for every
# instrument both cover (adapter "bass" == blind "double_bass" sounding).
# If either table drifts, this fails instead of silently masking it — the
# R4 failure mode was the adapter's wider tops (viola 91, cello 84)
# passing notes the blind checker flags.
_shared = {"violin": "violin", "viola": "viola", "cello": "cello", "bass": "double_bass"}
_mismatch = {a: (JRPG.RANGES[a], _blind_ranges[b]["sounding"])
             for a, b in _shared.items()
             if list(JRPG.RANGES[a]) != _blind_ranges[b]["sounding"]}
check("4e.1 adapter RANGES == blind standard table (shared instruments)",
      not _mismatch, str(_mismatch))
check("4e.2 viola top is E6 (88), not the old G6 (91)",
      JRPG.RANGES["viola"] == (48, 88), str(JRPG.RANGES["viola"]))
check("4e.3 cello top is A5 (81), not the old C6 (84)",
      JRPG.RANGES["cello"] == (36, 81), str(JRPG.RANGES["cello"]))
_local = LocalTableModelAdapter(JRPG, "jrpg-orchestration")
check("4e.4 range_check viola G6 is now out of range",
      _local.complete({"operation": "range_check", "instrument": "viola", "note": "G6"})
      .get("answer", {}).get("in_range") is False)
check("4e.5 range_check cello C6 is now out of range",
      _local.complete({"operation": "range_check", "instrument": "cello", "note": "C6"})
      .get("answer", {}).get("in_range") is False)
check("4e.6 range_check viola E6 / cello A5 stay in range",
      _local.complete({"operation": "range_check", "instrument": "viola", "note": "E6"})
      .get("answer", {}).get("in_range") is True
      and _local.complete({"operation": "range_check", "instrument": "cello", "note": "A5"})
      .get("answer", {}).get("in_range") is True)
check("4e.7 domain's own VALIDATED viola claim (C3-E6) agrees with the unified table",
      (lambda u: u is not None and "C3-E6" in (u.get("claim") or ""))(unit_by_id("k-range-viola", "jrpg-orchestration")))

# ---------------------------------------------------------------- cleanup (scratch assets only)
shutil.rmtree(BASE / "domains" / DOMAIN, ignore_errors=True)
shutil.rmtree(BASE / "domains" / KPACK_DOMAIN, ignore_errors=True)
for run_id in RUNS_CREATED:
    shutil.rmtree(BASE / "runs" / run_id, ignore_errors=True)
for p in CONTRACTS_CREATED:
    p.unlink(missing_ok=True)
for f in Path(tempfile.gettempdir()).glob("r5-item-*.json"):
    f.unlink(missing_ok=True)

# the real domain must be untouched by this file: audit still 0 problems
# and no scratch id leaked in (counts may legitimately grow while another
# R5 group works the same domain, so the check is subset + no-leak, never
# a hard-coded count).
rc, dd = run_cli("audit", "--domain", "jrpg-orchestration")
_real_ok = dd.get("summary", {}).get("with_problems") == 0
check("cleanup real domain audit still 0 problems", _real_ok, str(dd.get("summary")))
_after = [json.loads(l) for l in (BASE / "domains/jrpg-orchestration/knowledge.jsonl").read_text().splitlines() if l.strip()]
_after_ids = {u.get("knowledge_id") for u in _after}
check("cleanup no R5-test id leaked into the real domain",
      not any(i.startswith("k-r5-") for i in _after_ids))

print()
if FAILURES:
    print(f"{len(FAILURES)} FAILURES: {FAILURES}")
    sys.exit(1)
print("ALL R5 TESTS PASS")
