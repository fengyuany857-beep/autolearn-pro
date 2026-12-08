"""Domain adapter: interval-check (minimal example).

Checks one mechanical fact: a named interval's size in semitones,
from this module's own table. Everything else falls through to the
generic behaviour (seed claims recorded as candidates; unsupported
practice task types FAIL with a clear reason, never a guessed PASS).

Source: release ADAPTERS.md §3 (1.1.0-r10). This file is the runnable
form of that documented example; it adds no new capability.
"""
import json
from pathlib import Path

INTERVALS = {"perfect fifth": 7, "major third": 4, "minor third": 3,
             "octave": 12, "perfect fourth": 5}

def run_step(item, contract, run_dir):
    kind = item.get("kind")
    if kind == "seed_claim":
        return {"outcome": "RECORDED",
                "summary": "seed claim recorded as UNVERIFIED candidate: "
                           + item.get("claim", "")[:120],
                "knowledge_unit": {
                    "knowledge_id": item.get("knowledge_id", "k-unknown"),
                    "claim": item.get("claim", ""),
                    "mechanism": item.get("mechanism", ""),
                    "evidence_ids": item.get("evidence_ids", []),
                    "locator": item.get("locator", ""),
                    "applicability": item.get("applicability", ""),
                    "prerequisites": item.get("prerequisites", []),
                    "counterexamples": item.get("counterexamples", []),
                    "conflicts": [], "source_lineage": item.get("source_lineage", []),
                    "test_ids": [], "epistemic_status": "UNVERIFIED",
                    "validation_status": "NOT_TESTED",
                    "claim_type": item.get("claim_type", "FACT")}}
    if kind == "practice" and item.get("task_type") == "interval_size":
        want = INTERVALS.get(item.get("interval"))
        got = item.get("answer_semitones")
        if want is not None and got == want:
            return {"outcome": "PASS",
                    "summary": f"{item['interval']} is {want} semitones",
                    "knowledge_unit": {
                        "knowledge_id": item.get("knowledge_id", "k-interval"),
                        "claim": f"{item['interval']} is {want} semitones",
                        "mechanism": "lookup in the adapter interval table",
                        "evidence_ids": [f"practice:{item.get('knowledge_id','')}"],
                        "locator": item.get("locator", ""),
                        "applicability": "equal temperament",
                        "prerequisites": [], "counterexamples": [],
                        "conflicts": [], "source_lineage": item.get("source_lineage", []),
                        "test_ids": [f"practice:{item.get('knowledge_id','')}"],
                        "epistemic_status": "SUPPORTED",
                        "validation_status": "TESTED",
                        "zone": "VALIDATED", "verification_kind": "THEORY",
                        "claim_type": "THEORY",
                        "tests": [{"input": {"interval": item["interval"]},
                                   "expected": want, "actual": got,
                                   "knowledge_id": item.get("knowledge_id", "k-interval")}]}}
        return {"outcome": "FAIL",
                "summary": f"interval check failed: {item.get('interval')} "
                           f"is {want} semitones, not {got!r}"}
    return {"outcome": "FAIL",
            "summary": f"unsupported step kind/task_type: {kind}/{item.get('task_type')}"}

def verify_test_evidence(unit):
    tests = unit.get("tests", [])
    if not tests:
        return False, ["no tests bound to this unit"]
    problems = []
    for t in tests:
        want = INTERVALS.get((t.get("input") or {}).get("interval"))
        if want is None or t.get("actual") != want or t.get("expected") != want:
            problems.append("stored test does not reproduce from current tables")
    return (not problems), problems

def score_holdout(item, contract, run_dir, mode="C"):
    return {"mode": mode, "score": None,
            "note": "interval-check has no holdout bank; scoring is not implemented"}
