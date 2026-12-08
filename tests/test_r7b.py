#!/usr/bin/env python3
"""Round 7 group B — evidence kinds + single-authoritative-norm path +
Tarn conflict handling.

Covers:
  (1) four evidence kinds: record validation per kind, kinds never
      substituted for each other;
  (2) single-authoritative-norm gate: accepts a FACT with one tier-1
      defining source + faithfulness + normative-ground-truth factuality
      + derivation, refuses when any piece is missing, refuses
      non-FACT, refuses without verdicts, refuses an unresolved
      conflict (Tarn shape);
  (3) fact-overlap Jaccard tightening: Velmora sibling pairs (20 false
      positives before the fix) score 0, the genuine positives (R6-C1
      2.12, R4 2h) still fire;
  (4) unresolved-conflict register: resolve without a basis is refused;
  (5) check_admission integration: the old >=2-sources rule still
      applies by default; the new path applies only with opt-in +
      verdicts.
The real velmora domain is read, never written, by this file.

Run: python3 tests/test_r7b.py
Exit 0 = all pass.
"""
import json, sys
from pathlib import Path

BASE = Path.home() / "workspace/autolearn"
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "bin"))
import immunity as IMM
from core import evidence as EV

FAILURES = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f" | {detail}" if detail else ""))
    if not cond:
        FAILURES.append(name)


SEED_URL = "/home/hatch/workspace/autolearn/r6-work/group-b1/questions/velmora-seed.md"
SEED_AT = "2026-12-08T01:07:13+00:00"
LOC = "seed-velmora section 1"


def ev(kind, **kw):
    base = {"kind": kind, "source": "seed-velmora", "url": SEED_URL,
            "locator": LOC, "tier": 1,
            "tier_basis": "authoritative normative specification",
            "retrieved_at": SEED_AT,
            "scope": "Velmora closed system"}
    base.update(kw)
    return base


def fact_unit(**kw):
    u = {"knowledge_id": "k-t", "claim": "test claim",
         "claim_type": "FACT", "evidence_ids": ["seed-velmora"],
         "source_lineage": ["seed-velmora"], "locator": LOC,
         "test_ids": [], "evidence": [
             ev("faithfulness", quoted_text="source passage",
                match_kind="verbatim"),
             ev("factuality", method="normative-ground-truth"),
             ev("derivation", premises=["seed-velmora section 1"],
                rederived_by="code", result="match")],
         "evidence_path": "single-authoritative-norm"}
    u.update(kw)
    return u


VERDICTS = {
    "faithfulness": {"status": "pass",
                     "detail": "claim matches source at locator"},
    "factuality": {"status": "pass", "method": "normative-ground-truth",
                   "detail": "seed defines the system"},
    "derivation": {"status": "pass", "method": "rederive-from-root",
                   "detail": "interval recomputed from naming rule"},
    "application": {"status": "missing", "detail": "no practice step"},
    "conflict": {"status": "clean"},
}
SEED_INDEX = {"seed-velmora": {"access_date": SEED_AT, "source": SEED_URL}}

# ---------------------------------------------------------- (1) record kinds
ok, ps = EV.validate_evidence_record(
    ev("faithfulness", quoted_text="q", match_kind="verbatim"))
check("1.1 faithfulness record valid", ok, str(ps))
ok, ps = EV.validate_evidence_record(ev("faithfulness", match_kind="verbatim"))
check("1.2 faithfulness without quoted_text refused", not ok, str(ps))
ok, ps = EV.validate_evidence_record(
    ev("faithfulness", quoted_text="q", match_kind="word-for-word"))
check("1.3 faithfulness bad match_kind refused", not ok, str(ps))
ok, ps = EV.validate_evidence_record(ev("factuality", method="bound-test"))
check("1.4 factuality bound-test valid", ok, str(ps))
ok, ps = EV.validate_evidence_record(ev("factuality", method="looks-right"))
check("1.5 factuality invented method refused", not ok, str(ps))
ok, ps = EV.validate_evidence_record(
    ev("derivation", premises=["s1"], rederived_by="code", result="match"))
check("1.6 derivation record valid", ok, str(ps))
ok, ps = EV.validate_evidence_record(
    ev("derivation", premises=["s1"], rederived_by="copied", result="match"))
check("1.7 derivation rederived_by=copied refused", not ok, str(ps))
ok, ps = EV.validate_evidence_record(
    ev("application", practice_step_id="p1", outcome="PASS"))
check("1.8 application PASS valid", ok, str(ps))
ok, ps = EV.validate_evidence_record(
    ev("application", practice_step_id="p1", outcome="FAIL"))
check("1.9 application FAIL refused as evidence", not ok, str(ps))
ok, ps = EV.validate_evidence_record({"source": "x"})
check("1.10 record without kind refused", not ok, str(ps))
bad = ev("faithfulness", quoted_text="q", match_kind="verbatim")
bad["kind"] = "hearsay"
ok, ps = EV.validate_evidence_record(bad)
check("1.11 unknown kind refused", not ok, str(ps))
check("1.12 note_to_midi", EV.note_to_midi("F#5") == 78
      and EV.note_to_midi("Bb3") == 58 and EV.note_to_midi("C4") == 60
      and EV.note_to_midi("junk") is None,
      f"F#5={EV.note_to_midi('F#5')} Bb3={EV.note_to_midi('Bb3')}")
check("1.13 midi_to_note round-trips",
      EV.midi_to_note(60) == "C4" and EV.midi_to_note(78) == "F#5")

# ---------------------------------------------------------- (2) the gate
ok, ps, ns, rec = EV.check_single_source_path(
    fact_unit(), VERDICTS, SEED_INDEX)
check("2.1 full single-source case passes", ok, str(ps))
check("2.2 gate record names path + kinds",
      ok and rec["path"] == "single-authoritative-norm"
      and set(rec["kinds_used"]) == {"faithfulness", "factuality", "derivation"},
      str(rec))
v = dict(VERDICTS); v["derivation"] = {"status": "missing"}
ok, ps, _, _ = EV.check_single_source_path(fact_unit(), v, SEED_INDEX)
check("2.3 derivation AND application missing refused", not ok, str(ps))
v = dict(VERDICTS)
v["application"] = {"status": "pass", "detail": "practice p1 PASS"}
v["derivation"] = {"status": "missing"}
ok, ps, _, _ = EV.check_single_source_path(fact_unit(), v, SEED_INDEX)
check("2.4 application can substitute for derivation", ok, str(ps))
v = dict(VERDICTS)
v["faithfulness"] = {"status": "fail", "detail": "no match at locator"}
ok, ps, _, _ = EV.check_single_source_path(fact_unit(), v, SEED_INDEX)
check("2.5 faithfulness fail refused", not ok, str(ps))
v = dict(VERDICTS)
v["factuality"] = {"status": "pass", "method": "two-web-pages"}
ok, ps, _, _ = EV.check_single_source_path(fact_unit(), v, SEED_INDEX)
check("2.6 factuality invented method refused", not ok, str(ps))
v = dict(VERDICTS)
v["conflict"] = {"status": "unresolved",
                 "detail": "rule +14 vs example +13"}
ok, ps, _, _ = EV.check_single_source_path(fact_unit(), v, SEED_INDEX)
check("2.7 unresolved conflict refused (Tarn shape)", not ok, str(ps))
ok, ps, _, _ = EV.check_single_source_path(
    fact_unit(evidence_path=None), VERDICTS, SEED_INDEX)
check("2.8 no opt-in refused", not ok, str(ps))
ok, ps, _, _ = EV.check_single_source_path(
    fact_unit(claim_type="METHOD"), VERDICTS, SEED_INDEX)
check("2.9 METHOD cannot take this path", not ok, str(ps))
ok, ps, _, _ = EV.check_single_source_path(
    fact_unit(claim_type="AUDITORY"), VERDICTS, SEED_INDEX)
check("2.10 AUDITORY cannot take this path", not ok, str(ps))
two = fact_unit()
two["evidence"] = two["evidence"] + [ev("faithfulness", source="other-doc",
                                        url="https://example.com/other",
                                        quoted_text="q",
                                        match_kind="verbatim")]
ok, ps, _, _ = EV.check_single_source_path(two, VERDICTS, SEED_INDEX)
check("2.11 two lineages refused", not ok, str(ps))
tier3 = fact_unit()
for e in tier3["evidence"]:
    e["tier"] = 3
ok, ps, _, _ = EV.check_single_source_path(tier3, VERDICTS, SEED_INDEX)
check("2.12 non-tier-1 source refused", not ok, str(ps))

# ------------------------------------------- (3) overlap Jaccard tightening
velmora = [json.loads(l) for l in
           (BASE / "domains/velmora/knowledge.jsonl").read_text(
               encoding="utf-8").splitlines() if l.strip()]
total = 0
for u in velmora:
    cs = IMM.detect_conflicts(
        u, [v for v in velmora if v["knowledge_id"] != u["knowledge_id"]],
        None)
    total += len(cs)
check("3.1 velmora sibling pairs: 0 conflicts (was 20)", total == 0,
      f"conflicts={total}")
n12 = {"knowledge_id": "n12", "claim":
       "Rimsky: the first-class formation may be altered by the permanent "
       "addition of a piccolo part, and a composer may write for 3 English "
       "horns without increasing the number of players."}
vf = {"knowledge_id": "v-fact", "claim":
      "Rimsky: the first-class formation may be altered by the permanent "
      "addition of a piccolo part, and a composer may write for 2 English "
      "horns without increasing the number of players."}
cs = IMM.detect_conflicts(n12, [vf], None)
check("3.2 genuine fact conflict still fires (2.12)",
      len(cs) == 1 and cs[0]["kind"] == "fact-overlap", str(cs))
f7 = {"knowledge_id": "k-r4-fact7", "claim":
      "r4 fixture: McKay book Creative Orchestration outlines 7 orchestral textures"}
f2 = {"knowledge_id": "k-r4-fact2", "claim":
      "r4 fixture: McKay book Creative Orchestration outlines 8 orchestral textures"}
cs = IMM.detect_conflicts(f7, [f2], None)
check("3.3 genuine fact conflict still fires (R4 2h)",
      len(cs) == 1 and cs[0]["kind"] == "fact-overlap", str(cs))
check("3.4 jaccard values separate (siblings <=0.73, true =1.0)",
      IMM._content_jaccard(n12["claim"], vf["claim"]) == 1.0
      and max(IMM._content_jaccard(a["claim"], b["claim"])
              for i, a in enumerate(velmora) for b in velmora[i + 1:]) < 0.8,
      "max sibling jaccard="
      f"{max(IMM._content_jaccard(a['claim'], b['claim']) for i, a in enumerate(velmora) for b in velmora[i + 1:]):.3f}")

# -------------------------------------------- (4) conflict register (Tarn)
reg = []
ok, ps = EV.register_unresolved_conflict(reg, {
    "conflict_id": "tarn-plus14-vs-plus13",
    "domain_id": "velmora",
    "knowledge_ids": ["k-velmora-tarn"],
    "rule_text": "Tarn chord: root +2 +9 +14 semitones.",
    "example_text": "Ex. 8: C, D, A, Db (60, 62, 69, 73).",
    "arithmetic": "60+14=74 (D5) per the rule; example top note is 73 (+13).",
    "impact": "blocks k-velmora-tarn promotion; v06 scoring uses sealed +14."})
check("4.1 unresolved conflict registers", ok and len(reg) == 1
      and reg[0]["status"] == "UNRESOLVED", str(ps))
empty_reg = []
ok2, _ = EV.register_unresolved_conflict(empty_reg, {
    "conflict_id": "c-empty", "domain_id": "velmora",
    "knowledge_ids": ["k-velmora-tarn"], "rule_text": "r",
    "example_text": "e", "arithmetic": "1 != 2", "impact": "i"})
check("4.1b register into an empty list keeps the record (no throwaway copy)",
      ok2 and len(empty_reg) == 1, f"len={len(empty_reg)}")
ok, ps = EV.resolve_conflict(reg, "tarn-plus14-vs-plus13", "", "x", "b")
check("4.2 resolve without basis refused", not ok, str(ps))
ok, ps = EV.resolve_conflict(reg, "tarn-plus14-vs-plus13",
                             "the rule looks more likely", "x", "b")
check("4.3 'looks more likely' is not a basis — still refused",
      not ok, str(ps))
ok, ps = EV.resolve_conflict(reg, "tarn-plus14-vs-plus13",
                             {"kind": "author-errata",
                              "reference": "seed-velmora errata note 2026-12-08"},
                             "top note becomes D5 (74); v06 key unchanged",
                             "r7b-test")
check("4.3b structured basis resolves", ok, str(ps))
check("4.3c resolved record keeps basis + impact",
      reg[0]["status"] == "RESOLVED"
      and reg[0]["resolution_basis"]["kind"] == "author-errata",
      str(reg[0].get("resolution_basis")))
ok, ps = EV.register_unresolved_conflict(reg, {"conflict_id": "c2"})
check("4.4 incomplete conflict refused", not ok, str(ps))
ok, ps = EV.resolve_conflict(reg, "no-such-id",
                             {"kind": "author-errata",
                              "reference": "seed-velmora errata note"},
                             "x", "b")
check("4.5 resolve unknown id refused", not ok, str(ps))

# --------------------------------------- (5) check_admission integration
ok, ps, ns, ct = IMM.check_admission(fact_unit(), [], {}, None,
                                     SEED_INDEX, VERDICTS)
check("5.1 check_admission: single-source path promotes", ok, str(ps))
ok, ps, ns, ct = IMM.check_admission(fact_unit(), [], {}, None, SEED_INDEX)
check("5.2 same unit WITHOUT verdicts refused", not ok, str(ps))
ok, ps, ns, ct = IMM.check_admission(fact_unit(evidence_path=None), [], {},
                                     None, SEED_INDEX, VERDICTS)
check("5.3 no opt-in: old rule applies, one source refused",
      not ok and any(">=2 independent" in p for p in ps), str(ps))
v = dict(VERDICTS)
v["conflict"] = {"status": "unresolved", "detail": "rule +14 vs example +13"}
ok, ps, ns, ct = IMM.check_admission(fact_unit(), [], {}, None,
                                     SEED_INDEX, v)
check("5.4 unresolved conflict refused via check_admission",
      not ok, str(ps))
plain = fact_unit(evidence_path=None, evidence=[])
plain["evidence_ids"] = ["seed-velmora"]
ok, ps, ns, ct = IMM.check_admission(plain, [], {}, None, SEED_INDEX)
check("5.5 old rule unchanged for ordinary FACT", not ok, str(ps))

print()
if FAILURES:
    print(f"R7B TESTS FAILED: {len(FAILURES)} failures: {FAILURES}")
    sys.exit(1)
print("ALL R7B TESTS PASS")
