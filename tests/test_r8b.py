"""Round 8 group B tests: knowledge lifecycle (tasks 1-4).

1. Evidence linkage: a fact_check / practice PASS chains its bound test
   back to the original CANDIDATE unit (test_ids non-empty, traceable),
   and "record CANDIDATE -> fact_check -> promote" completes end to end.
2. Evidence-transfer rules: a practice row's VALIDATED zone never
   auto-flips the original; only an explicit promote through the full
   admission gate does. Positive AND negative cases.
3. History preserved: Tarn stays UNRESOLVED (no adjudication); the 4
   REVOKED jrpg units stay REVOKED; no history rewritten.
4. Transfer evidence: sealed / retrieval-zero-hit / generation records
   validate (and tampered ones fail); a real transfer task runs with a
   verified record under the require_verified_transfer contract gate.

All CLI runs are real (subprocess), in scratch domain `test-r8b`
(manifest adapter_from_domain=jrpg-orchestration, same pattern as
R7A's test-r7a) and scratch runs TEST-R8B-*; temp items live under
r8-work/group-b/tmp/ (NOT shared /tmp). The real domains are never
written: their knowledge.jsonl hashes are snapshotted before and
compared after.
Run: python3 tests/test_r8b.py
Exit 0 = all pass.
"""
import hashlib
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

BASE = Path.home() / "workspace/autolearn"
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "bin"))
from core import decision as D
from core import evidence as EV
from core import transfer as TR
import immunity as IMM

FAILURES = []
DOMAIN = "test-r8b"
SUFFIX = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
RUN_ID = f"TEST-R8B-E2E-{SUFFIX}"
CONTRACT_ID = "TEST-R8B-001"
KID = f"k-r8b-{SUFFIX}-cl"
TMP = BASE / "r8-work/group-b/tmp"
EVIDENCE_DIR = BASE / "r8-work/group-b/evidence"
SEED_ID = "seed-kirby-textbook-v3"

# RC1 integration: the \u00a72 transfer generator picks the first candidate
# note with zero grep hits across the corpus (domains/, runs/, seeds/,
# contracts/). Every successful run writes its chosen phrase into its
# own runs/TEST-R8B-E2E-* checkpoint/events, permanently consuming one
# candidate from the fixed 8-note list \u2014 after 8 runs the generator
# fails with "every candidate already appears in the corpus" (hit in
# the 2026-12-08 14:0x integration regression: 2.9a/2.9c). The test is
# its own fixture owner: remove prior scratch runs before starting so
# each run starts from a clean fixture and the zero-hit check is
# genuinely true at generation time. Only TEST-R8B-E2E-* dirs are
# removed; real runs (LEARN-*) and the preserved evidence copies in
# r8-work/group-b/evidence/ (fixed names, overwritten per run) are
# untouched. domains/test-r8b/ is truncated fresh in \u00a72 setup.
for _old in sorted((BASE / "runs").glob("TEST-R8B-E2E-*")):
    shutil.rmtree(_old, ignore_errors=True)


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


def unit_by_id(units, kid):
    return next((u for u in units if u.get("knowledge_id") == kid), None)


def sha256_file(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _real_domain_hashes():
    return {d: sha256_file(BASE / "domains" / d / "knowledge.jsonl")
            for d in ("jrpg-orchestration", "velmora")}


REAL_BEFORE = _real_domain_hashes()
REAL_BEFORE_IDS = {json.loads(l).get("knowledge_id")
                   for l in (BASE / "domains/jrpg-orchestration/knowledge.jsonl")
                   .read_text(encoding="utf-8").splitlines() if l.strip()}
TARN_REGISTER_BEFORE = sha256_file(BASE / "r7-work/group-b/tarn-conflict-register.json")


# ------------------------------------------------------- §1 in-process rules
print("== §1 evidence-transfer rules & gate preservation (in-process) ==")
passed = {"k-x": {"run": "r", "step": 1}}
orig = {"knowledge_id": "k-x"}
prac = {"knowledge_id": "k-x::fact-check", "derived_from": "k-x",
        "test_ids": ["practice:k-x"], "zone": "VALIDATED"}
check("1.1a practice row evidence MAY support its own original",
      EV.practice_evidence_may_support(orig, prac, passed)[0] is True,
      str(EV.practice_evidence_may_support(orig, prac, passed)))
check("1.1b unrelated practice row evidence must NOT transfer",
      EV.practice_evidence_may_support(
          orig, {"knowledge_id": "k-y", "test_ids": ["practice:k-x"]}, passed)[0] is False)
check("1.1c dangling test_id transfers nothing (step never passed)",
      EV.practice_evidence_may_support(
          orig, dict(prac, test_ids=["practice:k-nope"]), passed)[0] is False)
check("1.1d VALIDATED zone alone is never sufficient (no test_ids)",
      EV.practice_evidence_may_support(
          orig, dict(prac, test_ids=[]), passed)[0] is False)
check("1.2a test link bound to the original unit itself",
      EV.test_link_is_bound_to(orig, "practice:k-x", passed) is True)
check("1.2b test link bound via derived_from (namespaced row)",
      EV.test_link_is_bound_to(prac, "practice:k-x", passed) is True)
check("1.2c test link naming another unit's step is NOT bound",
      EV.test_link_is_bound_to(
          {"knowledge_id": "k-y"}, "practice:k-x", passed) is False)
check("1.2d legacy 'practice' marker refers to the unit's own step",
      EV.test_link_is_bound_to(orig, "practice", passed) is True)
check("1.2e rules text names all five rules",
      all(r in EV.EVIDENCE_TRANSFER_RULES for r in ("R1", "R2", "R3", "R4", "R5")))

# Gate preservation: the ONLY new route to promotion is a genuinely
# passed step. One source + no test still refuses; a dangling test_id
# still refuses; a passed test admits.
seed_rec = json.loads((BASE / f"seeds/{SEED_ID}/seed.json").read_text())
seed_index = {SEED_ID: seed_rec}
from core import domain as domain_api
adapter = domain_api.load_adapter("jrpg-orchestration")


def _fact_unit(test_ids):
    return {"knowledge_id": "k-r8b-gate", "claim_type": "FACT",
            "claim": "The clarinet in Bb sounds a major second below its written pitch.",
            "evidence_ids": [SEED_ID], "source_lineage": [SEED_ID],
            "locator": "R8B gate fixture", "test_ids": list(test_ids),
            "zone": "CANDIDATE"}


ok1, probs1, _, _ = IMM.check_admission(_fact_unit([]), [], {}, adapter, seed_index)
check("1.3a gate NOT weakened: 1 source + no test still refused",
      ok1 is False and any(">=2 independent sources" in p for p in probs1), str(probs1))
ok2, probs2, _, _ = IMM.check_admission(_fact_unit(["practice:k-nope"]), [], {},
                                        adapter, seed_index)
check("1.3b dangling test_id (step never passed) still refused",
      ok2 is False and any("k-nope" in p for p in probs2), str(probs2))
ok3, probs3, notes3, _ = IMM.check_admission(
    _fact_unit(["practice:k-r8b-gate"]), [], {"k-r8b-gate": {"run": "r", "step": 1}},
    adapter, seed_index)
check("1.3c genuinely passed test admits a 1-source FACT (the fixed path)",
      ok3 is True, f"problems={probs3} notes={notes3}")
ok4, _, _, _ = IMM.check_admission(
    {"knowledge_id": "k-r8b-gate2", "claim_type": "FACT",
     "claim": "The clarinet in Bb sounds a major second below its written pitch.",
     "evidence_ids": [SEED_ID],
     "evidence": [{"source": "Kirby v3 textbook", "locator": "p.1",
                   "tier": 1, "retrieved_at": "2026-12-07T16:24:47+00:00"},
                  {"source": "second independent source", "author": "A. Other",
                   "title": "Second Source", "locator": "p.2", "tier": 2,
                   "retrieved_at": "2026-12-07T16:24:47+00:00"}],
     "source_lineage": [SEED_ID], "locator": "R8B gate fixture",
     "test_ids": [], "zone": "CANDIDATE"},
    [], {}, adapter, seed_index)
check("1.3d old rule unchanged: 2 independent sources, no test, still admits",
      ok4 is True)

# Tarn: no adjudication, weak bases refused, real register untouched.
print("== §1 Tarn (read-only) ==")
tarn_reg = json.loads((BASE / "r7-work/group-b/tarn-conflict-register.json")
                      .read_text(encoding="utf-8"))
check("1.4a Tarn conflict register still UNRESOLVED",
      tarn_reg.get("status") == "UNRESOLVED" and tarn_reg.get("resolution_basis") is None,
      str(tarn_reg.get("status")))
_reg_copy = [dict(tarn_reg)]
ok_r1, _ = EV.resolve_conflict(
    _reg_copy, "tarn-plus14-vs-plus13",
    {"kind": "looks-likely", "reference": "the rule looks more likely"},
    "impact", "r8b-test")
check("1.4b 'looks more likely' is refused as a resolution basis",
      ok_r1 is False and _reg_copy[0]["status"] == "UNRESOLVED")
ok_r2, _ = EV.resolve_conflict(
    _reg_copy, "tarn-plus14-vs-plus13",
    {"kind": "author-errata", "reference": ""}, "impact", "r8b-test")
check("1.4c valid basis kind without a checkable reference is refused",
      ok_r2 is False)
ok_r3, _ = EV.resolve_conflict(
    _reg_copy, "tarn-plus14-vs-plus13",
    {"kind": "author-errata", "reference": "hypothetical errata p.9"},
    "impact if wrong: scores change", "r8b-test")
check("1.4d a real structured basis WOULD resolve (function works; copy only)",
      ok_r3 is True and _reg_copy[0]["status"] == "RESOLVED")
check("1.4e real register file untouched by the copy exercise",
      sha256_file(BASE / "r7-work/group-b/tarn-conflict-register.json") == TARN_REGISTER_BEFORE)
# The Tarn unit itself cannot promote on the single-source path while the
# conflict is unresolved (R7-B scratch row carries the opt-in + evidence).
scratch_tarn = None
for ln in (BASE / "r7-work/group-b/scratch-domain/knowledge.jsonl").read_text(
        encoding="utf-8").splitlines():
    if ln.strip():
        u = json.loads(ln)
        if u.get("knowledge_id") == "k-velmora-tarn":
            scratch_tarn = u
verdicts = {"faithfulness": {"status": "pass"},
            "factuality": {"status": "pass", "method": "normative-ground-truth"},
            "derivation": {"status": "fail", "detail": "+14 re-derives 74, Ex. 8 gives 73"},
            "application": {"status": "missing"},
            "conflict": {"status": "unresolved",
                         "detail": "Tarn +14 (rule) vs +13 (Ex. 8)"}}
ok5, probs5, _, _ = IMM.check_admission(
    scratch_tarn, [], {}, domain_api.load_adapter("velmora"), seed_index,
    evidence_verdicts=verdicts)
check("1.4f Tarn unit promotion refused while conflict unresolved",
      ok5 is False and any("unresolved conflict" in p for p in probs5), str(probs5))

# Transfer validator: positive and negative cases, each form separately.
print("== §1 transfer validator ==")
corpus_dir = TMP / "t-corpus"
shutil.rmtree(corpus_dir, ignore_errors=True)
(corpus_dir).mkdir(parents=True, exist_ok=True)
(corpus_dir / "a.txt").write_text("orchestration notes about strings\n", encoding="utf-8")
sealed_path = TMP / "t-sealed.txt"
sealed_path.write_text("sealed transfer material v1\n", encoding="utf-8")
sealed_sha = sha256_file(sealed_path)
# Full-precision timestamp: second-truncated sealed_at would fail the
# mtime check for a file written in the same second (mtime carries
# sub-second precision). Recording code must not truncate.
now_iso = datetime.now(timezone.utc).isoformat()
ok_s, probs_s, _ = TR.validate_unseen_evidence(
    {"kind": "sealed", "path": str(sealed_path), "sha256": sealed_sha,
     "sealed_at": now_iso})
check("1.5a sealed evidence validates (hash + time match)", ok_s is True, str(probs_s))
sealed_path.write_text("sealed transfer material v1 TAMPERED\n", encoding="utf-8")
ok_s2, _, _ = TR.validate_unseen_evidence(
    {"kind": "sealed", "path": str(sealed_path), "sha256": sealed_sha,
     "sealed_at": now_iso})
check("1.5b tampered sealed file FAILS (hash mismatch)", ok_s2 is False)
sealed_path.write_text("sealed transfer material v1\n", encoding="utf-8")
ok_s3, _, _ = TR.validate_unseen_evidence(
    {"kind": "sealed", "path": str(TMP / "t-no-such-file.txt"),
     "sha256": sealed_sha, "sealed_at": now_iso})
check("1.5c missing sealed file FAILS", ok_s3 is False)
ret_log = TMP / "t-retrieval.log"
ret_log.write_text("command: grep\nquery_terms: [\"quux-zz-123\"]\nresult: 0 hits\n",
                   encoding="utf-8")
ok_r, probs_r, _ = TR.validate_unseen_evidence(
    {"kind": "retrieval-zero-hit", "query_terms": ["quux-zz-123"],
     "corpus": [str(corpus_dir)], "log_path": str(ret_log)})
check("1.5d retrieval zero-hit validates (re-run finds nothing)", ok_r is True, str(probs_r))
(corpus_dir / "b.txt").write_text("the quux-zz-123 phrase is here\n", encoding="utf-8")
ok_r2, _, _ = TR.validate_unseen_evidence(
    {"kind": "retrieval-zero-hit", "query_terms": ["quux-zz-123"],
     "corpus": [str(corpus_dir)], "log_path": str(ret_log)})
check("1.5e retrieval with a real hit FAILS (not unseen)", ok_r2 is False)
(corpus_dir / "b.txt").unlink()
ok_r3, _, _ = TR.validate_unseen_evidence(
    {"kind": "retrieval-zero-hit", "query_terms": ["quux-zz-123"],
     "corpus": [str(corpus_dir)], "log_path": str(TMP / "t-no-log.log")})
check("1.5f retrieval without a log file FAILS", ok_r3 is False)
gen_script = TMP / "t-gen.py"
gen_script.write_text("# generator\n", encoding="utf-8")
gen_out = TMP / "t-gen-out.json"
gen_out.write_text('{"task": 1}\n', encoding="utf-8")
ok_g, probs_g, _ = TR.validate_unseen_evidence(
    {"kind": "generation", "script_path": str(gen_script),
     "output_path": str(gen_out), "generated_at": now_iso,
     "sha256": sha256_file(gen_out)})
check("1.5g generation record validates", ok_g is True, str(probs_g))
ok_g2, _, _ = TR.validate_unseen_evidence(
    {"kind": "generation", "script_path": str(TMP / "t-no-script.py"),
     "output_path": str(gen_out), "generated_at": now_iso,
     "sha256": sha256_file(gen_out)})
check("1.5h generation with missing script FAILS", ok_g2 is False)
ok_e, _, _ = TR.validate_unseen_evidence({"kind": "driver-says-so"})
check("1.5i unknown evidence kind FAILS", ok_e is False)
ok_e2, _, _ = TR.validate_unseen_evidence(None)
check("1.5j no evidence at all FAILS", ok_e2 is False)
check("1.5k status: verified / self-asserted-only / none / invalid",
      TR.transfer_evidence_status(
          {"transfer_evidence": [{"kind": "generation", "script_path": str(gen_script),
                                  "output_path": str(gen_out), "generated_at": now_iso,
                                  "sha256": sha256_file(gen_out)}]})[0] == "verified"
      and TR.transfer_evidence_status({"transfer_context": "x"})[0] == "self-asserted-only"
      and TR.transfer_evidence_status({})[0] == "none"
      and TR.transfer_evidence_status({"transfer_evidence": {"kind": "bogus"}})[0] == "invalid")

# Decision gate: verified-transfer opt-in (in-process).
print("== §1 verified-transfer gate (in-process) ==")
gen_ev = [{"kind": "generation", "script_path": str(gen_script),
           "output_path": str(gen_out), "generated_at": now_iso,
           "sha256": sha256_file(gen_out)}]


def _goal_steps(evidence=None, context="unseen task"):
    item = {"kind": "practice", "task_type": "transposition",
            "knowledge_id": "k-t",
            "claim": "Clarinet in Bb written G5 sounds F5",
            "transfer": True, "transfer_context": context}
    if evidence is not None:
        item["transfer_evidence"] = evidence
    return [{"step": 1, "item": item,
             "result": {"outcome": "PASS",
                        "knowledge_unit": {"knowledge_id": "k-t::transposition",
                                           "derived_from": "k-t"}}}]


_cover = [{"knowledge_id": "k-t",
           "claim": "The clarinet in Bb sounds a major second below its written pitch.",
           "zone": "VALIDATED"}]
_goal = {"id": "g-t", "description": "transpose clarinet in Bb",
         "keywords": ["clarinet in bb"], "required_level": "TRANSFERRED"}


def _level(contract_extra, steps):
    c = {"learning_goals": [_goal]}
    c.update(contract_extra)
    return D.assess_goal_levels(c, _cover, steps)[0]


rec_gate = _level({"require_verified_transfer": True}, _goal_steps())
check("1.6a gate ON + self-asserted transfer: stays VALIDATED, capped by TRANSFERRED",
      rec_gate["level"] == "VALIDATED" and rec_gate["capped_by"] == "TRANSFERRED"
      and rec_gate["transfer_evidence_status"] == "self-asserted-only",
      str({k: rec_gate[k] for k in ("level", "capped_by", "transfer_evidence_status")}))
rec_ver = _level({"require_verified_transfer": True}, _goal_steps(evidence=gen_ev))
check("1.6b gate ON + verified transfer evidence: TRANSFERRED, status verified",
      rec_ver["level"] == "TRANSFERRED"
      and rec_ver["transfer_evidence_status"] == "verified",
      str({k: rec_ver[k] for k in ("level", "transfer_evidence_status")}))
# RC1-C: the gate default flipped to ON (see core/decision.py). The
# R7 legacy semantics now needs an EXPLICIT opt-out; a missing flag
# no longer means "self-asserted counts".
rec_leg = _level({"require_verified_transfer": False}, _goal_steps())
check("1.6c gate OFF via explicit opt-out (R7 legacy): self-asserted transfer still counts, but labelled",
      rec_leg["level"] == "TRANSFERRED"
      and rec_leg["transfer_evidence_status"] == "self-asserted-only",
      str({k: rec_leg[k] for k in ("level", "capped_by", "transfer_evidence_status")}))
rec_def = _level({}, _goal_steps())
check("1.6d RC1-C default (no flag): self-asserted transfer caps at VALIDATED, labelled",
      rec_def["level"] == "VALIDATED" and rec_def["capped_by"] == "TRANSFERRED"
      and rec_def["transfer_evidence_status"] == "self-asserted-only",
      str({k: rec_def[k] for k in ("level", "capped_by", "transfer_evidence_status")}))

# ------------------------------------------------------- §2 CLI end to end
print("== §2 CLI end to end (scratch domain test-r8b) ==")
dom = BASE / "domains" / DOMAIN
dom.mkdir(parents=True, exist_ok=True)
write_json(dom / "manifest.json",
           {"domain_id": DOMAIN, "adapter_from_domain": "jrpg-orchestration",
            "revision": 0, "version": 0, "status": "CANDIDATE",
            "knowledge_file": "knowledge.jsonl",
            "created_at": now_iso, "updated_at": now_iso})
(dom / "knowledge.jsonl").write_text("", encoding="utf-8")
contract = json.loads((BASE / "contracts/TEST-RUNTIME-001.json").read_text())
contract.update({"contract_id": CONTRACT_ID, "domain_id": DOMAIN,
                 "max_steps": 12, "wall_time_limit_s": 600,
                 "cost_limit": 0, "seed_ids": [SEED_ID],
                 "authorization_ref": "test: autolearn R8 group B e2e (CANDIDATE->fact_check->promote + verified transfer)",
                 "tool_allowlist": ["local-file"],
                 "require_verified_transfer": True,
                 "learning_goals": [
                     {"id": "g-cl",
                      "description": "transpose the clarinet in Bb to concert pitch",
                      "keywords": ["clarinet in bb"], "required_level": "TRANSFERRED"}]})
contract_path = write_json(BASE / "contracts" / f"{CONTRACT_ID}.json", contract)
rc, d = run_cli("create-run", str(contract_path), "--run-id", RUN_ID, "--force")
check("2.1 create-run ok", rc == 0 and d.get("ok") is True, str(d))

seed_item = {"kind": "seed_claim", "knowledge_id": KID,
             "claim": "The clarinet in Bb sounds a major second below its written pitch.",
             "mechanism": "r8b fixture claim",
             "evidence_ids": [SEED_ID], "locator": "seed-kirby-textbook-v3",
             "applicability": "test only", "prerequisites": [],
             "counterexamples": [], "claim_type": "FACT",
             "source_lineage": [SEED_ID], "goal": "g-cl",
             "rationale": "r8b fixture: covers g-cl",
             "expected_benefit": "covers g-cl"}
rc, d = run_cli("enqueue", "--run", RUN_ID,
                "--item", str(write_json(TMP / "seed-item.json", seed_item)))
assert rc == 0 and d.get("ok") is True, f"enqueue seed failed: {d}"
rc, d = run_cli("step", "--run", RUN_ID)
check("2.2 seed_claim RECORDED", rc == 0 and d.get("result", {}).get("outcome") == "RECORDED",
      str(d.get("result", {}).get("outcome")))
base = unit_by_id(load_units(), KID)
check("2.3 base unit CANDIDATE with EMPTY test_ids after seed_claim",
      base is not None and base.get("zone") == "CANDIDATE"
      and base.get("test_ids") == [], str(base and base.get("test_ids")))

fc_item = {"kind": "practice", "task_type": "fact_check", "knowledge_id": KID,
           "claim": "Clarinet in Bb written D5 sounds C5",
           "question": "Clarinet in Bb written D5 sounds which concert pitch?",
           "answer": "C5", "expected_keywords": ["C5"],
           "locator": "r8b fixture", "source_lineage": [SEED_ID],
           "goal": "g-cl", "rationale": "r8b fixture: fact_check for g-cl",
           "expected_benefit": "fact_check evidence for g-cl"}
rc, d = run_cli("enqueue", "--run", RUN_ID,
                "--item", str(write_json(TMP / "factcheck-item.json", fc_item)))
assert rc == 0 and d.get("ok") is True, f"enqueue fact_check failed: {d}"
rc, d = run_cli("step", "--run", RUN_ID)
res = d.get("result", {})
check("2.4 fact_check PASS", rc == 0 and res.get("outcome") == "PASS", str(res.get("outcome")))
check("2.5 link-back fired: test_linked_to_base.linked",
      res.get("test_linked_to_base", {}).get("linked") is True, str(res.get("test_linked_to_base")))
units = load_units()
base = unit_by_id(units, KID)
fc_row = unit_by_id(units, KID + "::fact-check")
check("2.6a practice row ::fact-check is VALIDATED",
      fc_row is not None and fc_row.get("zone") == "VALIDATED"
      and fc_row.get("derived_from") == KID, str(fc_row and fc_row.get("zone")))
check("2.6b NO auto-inheritance: base stays CANDIDATE after the PASS (R1)",
      base is not None and base.get("zone") == "CANDIDATE", str(base and base.get("zone")))
check("2.6c base test_ids now link the passed step (non-empty, traceable)",
      base is not None and base.get("test_ids") == [f"practice:{KID}"],
      str(base and base.get("test_ids")))
check("2.6d base validation_status TESTED, bound test copied + re-keyed",
      base is not None and base.get("validation_status") == "TESTED"
      and len(base.get("tests") or []) == 1
      and (base.get("tests") or [{}])[0].get("knowledge_id") == KID,
      str(base and base.get("tests")))

rc, d = run_cli("promote", "--domain", DOMAIN, "--knowledge-id", KID)
check("2.7 promote succeeds through the full admission gate",
      rc == 0 and d.get("ok") is True and d.get("zone") == "VALIDATED", str(d))
base = unit_by_id(load_units(), KID)
check("2.8 promoted base is VALIDATED with verification_kind stamped",
      base is not None and base.get("zone") == "VALIDATED"
      and base.get("verification_kind") == "FACT"
      and base.get("promoted_by", "").startswith("R4 admission gate"),
      str(base and (base.get("verification_kind"), base.get("promoted_by"))))

# Transfer demo: generate the task (mechanical choice + zero-hit log),
# verify the evidence BEFORE the attempt, then run it.
gen = subprocess.run(["python3", str(TMP / "gen_transfer_task.py"), KID, RUN_ID],
                     capture_output=True, text=True, timeout=120)
check("2.9a transfer task generated (mechanical choice, zero-hit)",
      gen.returncode == 0, (gen.stdout or "")[:200] + (gen.stderr or "")[:200])
task = json.loads((TMP / "transfer-task.json").read_text())
transfer_evidence = json.loads((TMP / "transfer-evidence.json").read_text())
rc, d = run_cli("transfer-check", "--evidence", str(TMP / "transfer-evidence.json"))
check("2.9b transfer-check CLI passes BEFORE the attempt (rc 0)",
      rc == 0 and d.get("ok") is True, str(d))
check("2.9c generated task is clarinet Bb on an unseen written note "
      "(note picked mechanically; G5 was already used by the previous run)",
      task.get("instrument") == "clarinet_Bb"
      and task.get("knowledge_id") == KID
      and task.get("written_note") and task.get("answer_note")
      and EV.note_to_midi(task["answer_note"])
      == EV.note_to_midi(task["written_note"]) - 2
      and f"written {task['written_note']} sounds {task['answer_note']}"
      in (transfer_evidence[1].get("query_terms") or []),
      str({k: task.get(k) for k in ("written_note", "answer_note")}))
task["transfer_evidence"] = transfer_evidence
rc, d = run_cli("enqueue", "--run", RUN_ID,
                "--item", str(write_json(TMP / "transfer-item.json", task)))
assert rc == 0 and d.get("ok") is True, f"enqueue transfer failed: {d}"
rc, d = run_cli("step", "--run", RUN_ID)
res = d.get("result", {})
check("2.10 transfer practice PASS (adapter table check)",
      rc == 0 and res.get("outcome") == "PASS", str(res.get("outcome")))
rc, d = run_cli("finalize", "--run", RUN_ID)
check("2.11 finalize: g-cl reaches TRANSFERRED under the verified gate",
      rc == 0 and (d.get("goal_levels") or {}).get("g-cl") == "TRANSFERRED",
      str(d.get("goal_levels")))
# Same assessment in-process, to read the full record incl. status.
ckpt = json.loads((BASE / "runs" / RUN_ID / "checkpoint.json").read_text())
committed = [u for u in load_units() if u.get("knowledge_id") in ckpt.get("knowledge_committed", [])]
recs = D.assess_goal_levels(contract, committed, ckpt.get("completed_steps", []))
rec_cl = next((r for r in recs if r.get("goal_id") == "g-cl"), {})
check("2.12 goal record: TRANSFERRED with transfer_evidence_status verified",
      rec_cl.get("level") == "TRANSFERRED"
      and rec_cl.get("transfer_evidence_status") == "verified"
      and rec_cl.get("transfer_evidence_problems") == [],
      str({k: rec_cl.get(k) for k in ("level", "transfer_evidence_status",
                                      "transfer_evidence_problems")}))
rc, d = run_cli("audit", "--domain", DOMAIN)
check("2.13 audit on the scratch domain: 0 problems",
      rc == 0 and (d.get("summary") or {}).get("with_problems") == 0, str(d.get("summary")))

# Preserve the execution trace for the report.
EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
for src, name in [
        (BASE / "runs" / RUN_ID / "checkpoint.json", "e2e-checkpoint.json"),
        (BASE / "runs" / RUN_ID / "contract.json", "e2e-contract.json"),
        (BASE / "runs" / RUN_ID / "events.jsonl", "e2e-events.jsonl"),
        (dom / "knowledge.jsonl", "e2e-knowledge.jsonl"),
        (dom / "manifest.json", "e2e-manifest.json"),
        (TMP / "transfer-task.json", "transfer-task.json"),
        (TMP / "transfer-evidence.json", "transfer-evidence.json"),
        (TMP / "retrieval-zero-hit.log", "retrieval-zero-hit.log")]:
    if Path(src).exists():
        shutil.copy2(src, EVIDENCE_DIR / name)
write_json(EVIDENCE_DIR / "e2e-finalize.json", d)

# ------------------------------------------------------- §3 real domains
print("== §3 real domains: history preserved, no pollution ==")
after = _real_domain_hashes()
check("3.1 real jrpg + velmora knowledge files byte-identical to baseline",
      after == REAL_BEFORE, str(after))
check("3.2 no R8B fixture id leaked into the real domain",
      not ({u.get("knowledge_id") for u in
            [json.loads(l) for l in
             (BASE / "domains/jrpg-orchestration/knowledge.jsonl").read_text(
                 encoding="utf-8").splitlines() if l.strip()]}
           & {KID, KID + "::fact-check", KID + "::transposition"}))
jrpg_units = [json.loads(l) for l in
              (BASE / "domains/jrpg-orchestration/knowledge.jsonl").read_text(
                  encoding="utf-8").splitlines() if l.strip()]
revoked = sorted(u.get("knowledge_id") for u in jrpg_units if u.get("zone") == "REVOKED")
# Baseline at task start: 4 REVOKED. C group added 2 more REVOKED rows
# (k-prereq-*, 2026-12-08 03:38 UTC) by concurrent R8 work — the
# expectation is therefore a SUBSET check on the original 4, plus a
# full listing for the report. None of the 4 may have been revived.
check("3.3 the 4 baseline REVOKED jrpg units are still REVOKED (not revived)",
      {"k-research-ww-double-tonguing", "k-research-ww-eng-horn",
       "k-rimsky-brass-stopped-transpose",
       "k-rimsky-brass-stopped-transpose::transposition"} <= set(revoked),
      f"all REVOKED now: {revoked}")
rc, d = run_cli("promote", "--domain", "jrpg-orchestration",
                "--knowledge-id", "k-rimsky-brass-stopped-transpose")
check("3.4 promote on a REVOKED unit is refused (rc 2, no write)",
      rc == 2 and d.get("ok") is False, str(d))
check("3.5 jrpg knowledge file still byte-identical after the refused promote",
      sha256_file(BASE / "domains/jrpg-orchestration/knowledge.jsonl") == REAL_BEFORE["jrpg-orchestration"])
rc, d = run_cli("audit", "--domain", "jrpg-orchestration")
check("3.6a audit jrpg: 0 problems",
      rc == 0 and (d.get("summary") or {}).get("with_problems") == 0, str(d.get("summary")))
rc, d = run_cli("audit", "--domain", "velmora")
check("3.6b audit velmora: 0 problems",
      rc == 0 and (d.get("summary") or {}).get("with_problems") == 0, str(d.get("summary")))
tarn = unit_by_id([json.loads(l) for l in
                   (BASE / "domains/velmora/knowledge.jsonl").read_text(
                       encoding="utf-8").splitlines() if l.strip()],
                  "k-velmora-tarn")
check("3.7 Tarn unit still CANDIDATE, still marked UNRESOLVED in its claim",
      tarn is not None and tarn.get("zone") == "CANDIDATE"
      and "UNRESOLVED" in (tarn.get("claim") or ""), str(tarn and tarn.get("zone")))
check("3.8 Tarn register file byte-identical to baseline",
      sha256_file(BASE / "r7-work/group-b/tarn-conflict-register.json") == TARN_REGISTER_BEFORE)

print()
print(f"R8B: {len(FAILURES)} failures")
if FAILURES:
    print("FAILED: " + "; ".join(FAILURES))
    sys.exit(1)
print("ALL R8B TESTS PASS")
