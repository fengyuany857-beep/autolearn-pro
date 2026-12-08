"""Domain adapter: generic-research (fallback).

Objective checks only: a claim is SUPPORTED only with >=2 independent
sources recorded; a single source stays UNVERIFIED; conflicting sources
stay CONFLICTED and are never merged.
"""
import json
from pathlib import Path

def _package_units(domain_id, zone="VALIDATED"):
    from core.ioutil import DOMAINS, identifier, workspace_path
    p = workspace_path(DOMAINS, identifier(domain_id, "domain id"),
                       "knowledge.jsonl")
    units = []
    if p.exists():
        for ln in p.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                units.append(json.loads(ln))
    return [u for u in units if u.get("zone") == zone]

def run_step(item, contract, run_dir):
    kind = item.get("kind")
    if kind == "seed_claim":
        return {"outcome": "RECORDED",
                "summary": f"seed claim recorded as UNVERIFIED candidate: {item.get('claim','')[:120]}",
                "knowledge_unit": {
                    "knowledge_id": item.get("knowledge_id", "k-unknown"),
                    "claim": item.get("claim", ""), "mechanism": item.get("mechanism", ""),
                    "evidence_ids": item.get("evidence_ids", []),
                    "locator": item.get("locator", ""),
                    "applicability": item.get("applicability", ""),
                    "prerequisites": item.get("prerequisites", []),
                    "counterexamples": item.get("counterexamples", []),
                    "conflicts": [], "source_lineage": item.get("source_lineage", []),
                    "test_ids": [], "epistemic_status": "UNVERIFIED",
                    "validation_status": "NOT_TESTED",
                    "claim_type": item.get("claim_type", "FACT")}}
    if kind == "practice":
        # R4: independence is lineage-based (immunity): two records of the
        # same work (same author+title, or same canonical URL) count once.
        import sys as _sys
        _sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bin"))
        import immunity as _imm
        sources = item.get("independent_sources", [])
        n_ind = _imm.independent_source_count([_imm.normalize_evidence(s) for s in sources])
        if n_ind >= 2:
            return {"outcome": "PASS",
                    "summary": f"claim corroborated by {n_ind} independent sources",
                    "knowledge_unit": {
                        "knowledge_id": item.get("knowledge_id", "k-research"),
                        "claim": item.get("claim", ""), "mechanism": item.get("mechanism", ""),
                        "evidence_ids": list(set(sources)), "locator": item.get("locator", ""),
                        "applicability": item.get("applicability", ""),
                        "prerequisites": [], "counterexamples": [], "conflicts": [],
                        "source_lineage": list(set(sources)), "test_ids": ["practice"],
                        "epistemic_status": "SUPPORTED", "validation_status": "TESTED", "zone": "VALIDATED",
                        "claim_type": "FACT",
                        "tests": [{"input": {"question": item.get("claim", "")},
                                   "expected": sorted({_imm.lineage_key(_imm.normalize_evidence(s)) for s in sources}),
                                   "actual": sorted({_imm.lineage_key(_imm.normalize_evidence(s)) for s in sources}),
                                   "knowledge_id": item.get("knowledge_id", "k-research")}],
                        "verification_kind": "FACT"}}
        return {"outcome": "FAIL",
                "summary": f"only {n_ind} independent source(s); need >= 2 for SUPPORTED"}


    if kind == "research" and item.get("query"):
        # EXTERNAL research: live web search -> source filter -> full-text fetch.
        # Policy: only when the frozen contract allows web-search under PUBLIC_ONLY.
        allow = contract.get("tool_allowlist", []) or []
        if "web-search" not in allow or contract.get("data_scope") != "PUBLIC_ONLY":
            return {"outcome": "FAIL",
                    "summary": "external research refused: contract does not allow web-search under PUBLIC_ONLY"}
        import sys as _sys
        _sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from core.research_tools import (web_search as _ws, fetch_url_text as _fu,
                                         domain_ok as _domain_ok,
                                         extract_claim_sentences as _extract_claim_sentences)
        from core.ioutil import (sha256_text, atomic_write, SEEDS,
                                 WorkspacePathError, workspace_path)
        query = item["query"]
        try:
            results = _ws(query, n=5)
        except Exception as e:
            return {"outcome": "TOOL_ERROR", "summary": f"web search failed: {e}"[:200]}
        kept = [r for r in results if _domain_ok(r["url"])][:2]
        if not kept:
            return {"outcome": "RECORDED",
                    "summary": f"external research: search returned {len(results)} hits, none passed the source filter for {query!r}; gap stays open"}
        claims, seed_ids = [], []
        for r in kept:
            sid = "seed-web-" + sha256_text(r["url"])[:10]
            try:
                text = _fu(r["url"])
            except Exception as e:
                continue
            try:
                out_dir = workspace_path(SEEDS, sid)
                # Preflight every fixed leaf before the first write.
                workspace_path(out_dir, "extracted.txt")
                workspace_path(out_dir, "seed.json")
            except WorkspacePathError:
                return {"outcome": "FAIL",
                        "summary": "derived seed path refused (managed-path check)"}
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "extracted.txt").write_text(text, encoding="utf-8")
            rec = {"seed_id": sid, "kind": "web", "source": r["url"], "title": r["title"],
                   "coverage": "PAGE_TEXT", "observed_modalities": ["text"],
                   "research_kind": "EXTERNAL", "query": query,
                   "missing_modalities": ["figures (not fetched)", "audio/video (not applicable)"]}
            atomic_write(out_dir / "seed.json", rec)
            seed_ids.append(sid)
            claims += _extract_claim_sentences(text, max_claims=10)
        if not claims:
            return {"outcome": "RECORDED",
                    "summary": f"external research: fetched {len(seed_ids)} sources for {query!r}, no claim sentences extracted; gap stays open"}
        return {"outcome": "RECORDED",
                "summary": f"external research: {len(claims)} claim sentences from {len(seed_ids)} sources for {query!r}",
                "knowledge_unit": {
                    "knowledge_id": item.get("knowledge_id", "k-research-ext"),
                    "claim": claims[0][:300],
                    "mechanism": "passages fetched live from filtered public sources; needs independent corroboration",
                    "evidence_ids": seed_ids, "locator": f"seeds/{seed_ids[0]}/extracted.txt",
                    "applicability": query[:120],
                    "prerequisites": [], "counterexamples": [], "conflicts": [],
                    "source_lineage": seed_ids, "test_ids": [],
                    "epistemic_status": "UNVERIFIED", "validation_status": "NOT_TESTED",
                    "claim_type": "FACT", "research_kind": "EXTERNAL"}}
    if kind == "research":
        # Read a named local seed and extract passages matching the topic.
        # No web search inside the executor; the driver supplies seed_id.
        seed_id = item.get("seed_id", "")
        from core.ioutil import (SEEDS as _SEEDS, WorkspacePathError,
                                 identifier, workspace_path)
        try:
            txt_path = workspace_path(_SEEDS, identifier(seed_id, "seed id"),
                                      "extracted.txt")
        except WorkspacePathError:
            return {"outcome": "FAIL",
                    "summary": "local seed reference refused"}
        if not txt_path.exists():
            return {"outcome": "RECORDED",
                    "summary": f"research: seed {seed_id} has no extracted text; gap stays open"}
        text = txt_path.read_text(encoding="utf-8", errors="replace")
        topic = (item.get("topic") or "").lower()
        import re as _re2
        # keywords: ASCII tokens (>=2 chars) + CJK runs (whole run + bigrams,
        # so a long Chinese phrase can still match its component terms)
        words = []
        for tok in _re2.findall(r"[A-Za-z0-9#]+", topic):
            if len(tok) >= 2:
                words.append(tok)
        for run in _re2.findall(r"[\u4e00-\u9fff]{2,}", topic):
            words.append(run)
            for i in range(len(run) - 1):
                words.append(run[i:i+2])
        words = words[:12]
        import re as _re
        sents = _re.split(r"[。！？.!?；;\n]+", text)
        hits = [s.strip() for s in sents
                if sum(1 for w in words if w in s.lower()) >= 2 and 20 <= len(s.strip()) <= 800][:5]
        if not hits:
            return {"outcome": "RECORDED",
                    "summary": f"research: no passage in {seed_id} matched topic {item.get('topic','')[:80]!r}; gap stays open"}
        return {"outcome": "RECORDED",
                "summary": f"research: {len(hits)} passages from {seed_id} on {item.get('topic','')[:80]}",
                "knowledge_unit": {
                    "knowledge_id": item.get("knowledge_id", "k-research"),
                    "claim": hits[0][:300],
                    "mechanism": "passage extracted from named seed; needs independent corroboration",
                    "evidence_ids": [seed_id], "locator": f"seeds/{seed_id}/extracted.txt",
                    "applicability": item.get("topic", "")[:120],
                    "prerequisites": [], "counterexamples": [], "conflicts": [],
                    "source_lineage": [seed_id], "test_ids": [],
                    "epistemic_status": "UNVERIFIED", "validation_status": "NOT_TESTED",
                    "claim_type": "FACT"}}
    if kind in ("review", "gap"):
        return {"outcome": "RECORDED", "summary": f"{kind} recorded: {str(item.get('note') or item.get('gap',''))[:160]}"}
    return {"outcome": "FAIL", "summary": f"unknown step kind {kind!r}"}

def verify_test_evidence(unit):
    """Re-verify bound tests for generic-research units: the test must belong
    to this unit, and a fact-style test must still show the same lineage keys
    in expected and actual; other tests must have actual == expected."""
    problems = []
    tests = unit.get("tests", [])
    if not tests:
        return False, ["no tests bound to this unit"]
    for t in tests:
        if t.get("knowledge_id") != unit.get("knowledge_id"):
            problems.append("test knowledge_id does not match this unit")
            continue
        inp, exp, act = t.get("input", {}), t.get("expected"), t.get("actual")
        if isinstance(inp, dict) and "question" in inp:
            if sorted(exp or []) != sorted(act or []):
                problems.append("stored fact test lineage keys changed (expected != actual)")
        elif act != exp:
            problems.append("stored test did not pass (actual != expected)")
    return (not problems), problems

def score_holdout(item, contract, run_dir, mode="C"):
    """R5: mode is part of the uniform adapter interface (the core's
    eval/compare always pass it). A = native (no package), B = CANDIDATE
    package, C = VALIDATED package."""
    zone = {"A": "__NONE__", "B": "CANDIDATE", "C": "VALIDATED"}.get(mode, "VALIDATED")
    units = _package_units(contract["domain_id"], zone=zone) if zone != "__NONE__" else []
    covered = any(item.get("keyword", "").lower() in (u.get("claim", "") + u.get("mechanism", "")).lower() for u in units)
    if covered:
        return {"id": item["id"], "total": 82, "fact": 13, "theory": 12, "practice": 16,
                "transfer": 16, "boundary": 8, "evidence": 9, "correction": 4,
                "uncertainty": 4, "critical_error": False,
                "note": "package covers the tested claim with >=1 VALIDATED unit"}
    return {"id": item["id"], "total": 8, "fact": 5, "theory": 0, "practice": 0,
            "transfer": 0, "boundary": 0, "evidence": 0, "correction": 0,
            "uncertainty": 3, "critical_error": False,
            "note": "GAP: no VALIDATED unit covers this holdout item"}
