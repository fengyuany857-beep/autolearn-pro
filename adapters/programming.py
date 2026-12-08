"""Domain adapter: programming.

SECURITY (RC1 hardening): all snippet execution is disabled. Running
item-supplied code — the previous practice/sandbox model — requires a
trusted isolation boundary this adapter does not have, and the old
"sandboxed subprocess" claim was not one. Practice steps therefore FAIL
closed, stored test evidence is never re-executed, and the holdout
always scores the failure shape. Seed claims, review and gap steps still
record normally (they execute nothing).
"""

_DISABLED = "programming execution disabled: no trusted isolation is available"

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
        return {"outcome": "FAIL", "summary": _DISABLED}
    if kind in ("review", "gap"):
        return {"outcome": "RECORDED", "summary": f"{kind} recorded: {str(item.get('note') or item.get('gap',''))[:160]}"}
    return {"outcome": "FAIL", "summary": f"unknown step kind {kind!r}"}

def verify_test_evidence(unit):
    """Stored tests are NEVER re-executed: there is no trusted isolation
    to run item-supplied code under, so no programming unit can be
    verified by this adapter."""
    return False, [_DISABLED]

def score_holdout(item, contract, run_dir, mode="C"):
    # Execution-based scoring cannot run without trusted isolation;
    # always the failure shape.
    return {"id": item["id"], "total": 5, "fact": 2, "theory": 0, "practice": 0,
            "transfer": 0, "boundary": 0, "evidence": 0, "correction": 0,
            "uncertainty": 3, "critical_error": False,
            "note": "GAP/FAIL: " + _DISABLED}
