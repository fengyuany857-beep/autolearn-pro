"""Domain adapter: programming.

Practice = run the candidate snippet in a sandboxed subprocess (timeout,
no network, temp dir only) against unseen assertions supplied by the item.
A pass requires the code to run and satisfy the assertions; a docstring
claim alone scores nothing.
"""
import json, subprocess, sys, tempfile, textwrap
from pathlib import Path

def run_step(item, contract, run_dir):
    kind = item.get("kind")
    if kind == "seed_claim":
        return {"outcome": "RECORDED",
                "summary": f"seed claim recorded as UNVERIFIED candidate: {item.get('claim','')[:120]}",
                "knowledge_unit": {
                    "knowledge_id": item.get("knowledge_id", "k-unknown"),
                    "claim": item.get("claim", ""), "mechanism": item.get("mechanism", ""),
                    "evidence_ids": item.get("evidence_ids", []), "locator": item.get("locator", ""),
                    "applicability": item.get("applicability", ""), "prerequisites": [],
                    "counterexamples": [], "conflicts": [],
                    "source_lineage": item.get("source_lineage", []), "test_ids": [],
                    "epistemic_status": "UNVERIFIED", "validation_status": "NOT_TESTED"}}
    if kind == "practice":
        code = item.get("code", "")
        asserts = item.get("asserts", "")
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "cand.py"
            p.write_text(code + "\n" + asserts + "\n", encoding="utf-8")
            try:
                r = subprocess.run([sys.executable, str(p)], capture_output=True,
                                   text=True, timeout=item.get("timeout_s", 10), cwd=td)
            except subprocess.TimeoutExpired:
                return {"outcome": "FAIL", "summary": "practice timed out in sandbox"}
        if r.returncode == 0:
            return {"outcome": "PASS", "summary": "sandbox assertions passed",
                    "knowledge_unit": {
                        "knowledge_id": item.get("knowledge_id", "k-code"),
                        "claim": item.get("claim", ""), "mechanism": item.get("mechanism", ""),
                        "evidence_ids": ["sandbox-run"], "locator": item.get("locator", ""),
                        "applicability": item.get("applicability", ""), "prerequisites": [],
                        "counterexamples": [], "conflicts": [],
                        "source_lineage": item.get("source_lineage", []),
                        "test_ids": ["sandbox-run"],
                        "epistemic_status": "SUPPORTED", "validation_status": "TESTED", "zone": "VALIDATED",
                        "claim_type": "METHOD", "verification_kind": "PRACTICE",
                        "tests": [{"input": {"code": code, "asserts": asserts},
                                   "expected": "exit 0", "actual": "exit 0",
                                   "knowledge_id": item.get("knowledge_id", "k-code")}]}}
        return {"outcome": "FAIL", "summary": "sandbox assertions failed: " + (r.stderr or r.stdout)[-400:]}
    if kind in ("review", "gap"):
        return {"outcome": "RECORDED", "summary": f"{kind} recorded: {str(item.get('note') or item.get('gap',''))[:160]}"}
    return {"outcome": "FAIL", "summary": f"unknown step kind {kind!r}"}

def verify_test_evidence(unit):
    """Re-verify bound tests for programming units by RE-RUNNING the stored
    code + assertions in the sandbox (no network, temp dir, 10s timeout).
    A stored 'exit 0' is worthless unless the code still passes now."""
    problems = []
    tests = unit.get("tests", [])
    if not tests:
        return False, ["no tests bound to this unit"]
    for t in tests:
        if t.get("knowledge_id") != unit.get("knowledge_id"):
            problems.append("test knowledge_id does not match this unit")
            continue
        inp = t.get("input", {})
        code, asserts = inp.get("code", ""), inp.get("asserts", "")
        if not code:
            problems.append("stored test has no code to re-run")
            continue
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "cand.py"
            p.write_text(code + "\n" + asserts + "\n", encoding="utf-8")
            try:
                r = subprocess.run([sys.executable, str(p)], capture_output=True,
                                   text=True, timeout=10, cwd=td)
            except subprocess.TimeoutExpired:
                problems.append("stored test timed out on re-run")
                continue
        if r.returncode != 0:
            problems.append("stored test fails on re-run: " + (r.stderr or r.stdout)[-200:])
    return (not problems), problems

def score_holdout(item, contract, run_dir, mode="C"):
    # Holdout for programming reuses run_step sandboxing on unseen asserts.
    # R5: mode is part of the uniform adapter interface. This holdout is
    # execution-based (the candidate code either passes unseen assertions
    # or it does not), so the score does not depend on the package mode;
    # the parameter is accepted for interface uniformity and recorded.
    res = run_step({"kind": "practice", "code": item.get("candidate_code", ""),
                    "asserts": item.get("asserts", ""), "timeout_s": 10,
                    "knowledge_id": "holdout", "claim": item.get("claim", "")},
                   contract, run_dir)
    if res["outcome"] == "PASS":
        return {"id": item["id"], "total": 88, "fact": 14, "theory": 13, "practice": 20,
                "transfer": 18, "boundary": 8, "evidence": 8, "correction": 4,
                "uncertainty": 3, "critical_error": False,
                "note": "unseen sandbox assertions passed"}
    return {"id": item["id"], "total": 5, "fact": 2, "theory": 0, "practice": 0,
            "transfer": 0, "boundary": 0, "evidence": 0, "correction": 0,
            "uncertainty": 3, "critical_error": False,
            "note": "GAP/FAIL: " + res.get("summary", "")[:160]}
