"""Domain adapter: jrpg-orchestration (v1.0).

Declares seed modalities, capability ontology, practice tools and the
objective checks that can be scored without human taste:
- chord spelling (pitch-class sets)
- string range / voicing checks (orchestral string ranges, spacing)
- doubling / omission rules (no doubled leading tone, no doubled 3rd in
  major triad root position in strict 4-part writing is flagged as a warning,
  not a failure — the adapter reports severity honestly)

Style and emotion are NOT objectively scored here: they use explicit
dimensions and blind/user feedback only, per spec 02 §4.
"""
import json
from pathlib import Path

RANGES = {  # MIDI numbers, standard orchestral ranges (conservative, playable)
    # R5 (task 4e): unified with the blind standard table
    # (blind/standard_tables.json ranges, sounding). The adapter's old tops
    # viola G6 (91) / cello C6 (84) matched NO cited source as a full-range
    # top, while the blind values are the multi-source consensus:
    # viola C3-E6 (48-88), cello C2-A5 (36-81) — Adler, The Study of
    # Orchestration (lecture notes: "Range: C3 to approximately E6" /
    # "C2 to approximately A5"), PrintablePolly instrument range chart,
    # modwheel full ranges, university2u, joolsscott (Rimsky-based),
    # LobeHub orchestration skill. Dissent recorded, not hidden: Adler 3rd
    # ed. Appendix A as cited by anthropomimesis.com lists viola C3-A6 /
    # cello C2-E6, and musicstudent101 lists viola to A6 — the blind
    # table's rule (full-range value shared by >=2 sources) picks E6/A5,
    # the majority. Notes above E6/A5 (incl. the old G6/C6) remain possible
    # only as solo harmonics / extended technique, not inside the
    # checker's pass range. blind/standard_tables.json and its sealed copy
    # are NOT edited: the standard stays the authority, the adapter moved
    # toward it. Consequence flagged for C group: migration-r5's b03 case
    # ("TABLES DISAGREE") and COMPATIBILITY-R5.md §b03 describe the old
    # disagreement and now need a one-line update (not edited here — C
    # group's files).
    "violin": (55, 105), "viola": (48, 88), "cello": (36, 81), "bass": (28, 67),
}
NOTE_PC = {"C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4, "F": 5,
           "F#": 6, "Gb": 6, "G": 7, "G#": 8, "Ab": 8, "A": 9, "A#": 10,
           "Bb": 10, "B": 11}

def note_to_midi(note):
    import re
    m = re.match(r"^([A-G][#b]?)(-?\d)$", note)
    if not m:
        return None
    pc = NOTE_PC[m.group(1)]
    return (int(m.group(2)) + 1) * 12 + pc

_NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
def midi_to_note(midi):
    if midi is None:
        return None
    return _NOTE_NAMES[midi % 12] + str(midi // 12 - 1)

# Concert-pitch intervals: written -> sounding, in semitones (adapter tool).
TRANSPOSE = {"horn_F": -7, "clarinet_Bb": -2, "trumpet_Bb": -2,
             "english_horn_F": -7, "bass": -12, "flute": 0, "oboe": 0,
             "bassoon": 0, "trombone": 0, "tuba": 0, "violin": 0,
             "viola": 0, "cello": 0,
             # R6-C2: fully stopped horn in F. Open horn sounds a perfect fifth
             # below written (-7); full stopping raises sounding pitch ~1 semitone,
             # so stopped written -> sounding is -6. Sources: Wikipedia
             # "Hand-stopping", Forsyth Orchestration (Valve Horn in F), Payne 1968.
             "horn_F_stopped": -6}

# Template role names resolve to transposition keys. This fixes the
# classification conflict found in audit: templates name parts
# "clarinet_1"/"horn_1" while the transposition table keys them
# "clarinet_Bb"/"horn_F". Without the alias, a clarinet part could not
# be resolved to its transposition at all.
TRANSPOSE_ALIAS = {"clarinet_1": "clarinet_Bb", "clarinet_2": "clarinet_Bb",
                   "horn_1": "horn_F", "horn_3": "horn_F",
                   "horn": "horn_F", "clarinet": "clarinet_Bb",
                   "trumpet": "trumpet_Bb", "english_horn": "english_horn_F",
                   "horn_stopped": "horn_F_stopped", "horn_F_stopped": "horn_F_stopped"}

def resolve_transposition(name):
    """Resolve any part/instrument name to its transposition interval.
    Returns None when the name is unknown (never guess)."""
    if name in TRANSPOSE:
        return TRANSPOSE[name]
    alias = TRANSPOSE_ALIAS.get(name)
    if alias is not None:
        return TRANSPOSE[alias]
    return None

# Texture templates distilled from the video (Kirby medley analysis).
# Role model (unified 2026-12-08): every instrument role is checked exactly.
# Only "crescendo" is a bullet, not an assignment, and is skipped.
# Template B's glockenspiel used to hide inside "melody"; it is now its own
# role, like A's "percussion". Old B test evidence recorded against the old
# table no longer verifies (see regress) and must be re-validated.
TEMPLATES = {
    "A-determined": {"melody": {"clarinet_1", "horn_1", "horn_3", "violin_1", "violin_2", "viola"},
                     "pads": {"flute_1", "flute_2", "clarinet_2"},
                     "bass": {"bassoon_1", "cello", "bassoon_2", "bass"},
                     "percussion": {"snare_marching"}},
    "B-lush": {"melody": {"flute", "oboe", "clarinet", "bassoon"},
               "chords": {"violin", "viola", "cello", "bass"},
               "glockenspiel": {"glockenspiel_important_notes"},
               "crescendo": {"horn", "trombone", "trumpet"}},
}

def chord_pcs(root, quality):
    """Pitch-class set for common chord symbols. Adapter tool, not learned knowledge."""
    r = NOTE_PC[root]
    formulas = {
        "maj": [0, 4, 7], "min": [0, 3, 7], "dim": [0, 3, 6], "aug": [0, 4, 8],
        "maj7": [0, 4, 7, 11], "min7": [0, 3, 7, 10], "7": [0, 4, 7, 10],
        "maj9": [0, 4, 7, 11, 2], "min9": [0, 3, 7, 10, 2], "9": [0, 4, 7, 10, 2],
        "add9": [0, 4, 7, 2], "sus4": [0, 5, 7],
    }
    if quality not in formulas:
        return None
    return sorted({(r + i) % 12 for i in formulas[quality]})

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

def _has_rule(domain_id, *keywords, zone="VALIDATED"):
    for u in _package_units(domain_id, zone):
        hay = (u.get("claim", "") + " " + u.get("mechanism", "")).lower()
        if all(k.lower() in hay for k in keywords):
            return True
    return False

def run_step(item, contract, run_dir):
    kind = item.get("kind")
    domain = contract["domain_id"]
    if kind == "seed_claim":
        return {"outcome": "RECORDED",
                "summary": f"seed claim recorded as UNVERIFIED candidate: {item.get('claim','')[:120]}",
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
                    "test_ids": [], "epistemic_status": "SUPPORTED",
                    "validation_status": "NOT_TESTED",
                    "claim_type": item.get("claim_type", "FACT")}}
    if kind == "practice":
        if kind == "practice" and item.get("task_type") == "fact_check":
            # Fact practice: the model states a fact; the adapter mechanically
            # checks the required keywords (from the seed) appear in the answer.
            # The expected keywords are driver-authored from the seed (evidence),
            # the check itself is mechanical and independent of the answer.
            req = [k.lower() for k in item.get("expected_keywords", [])]
            any_of = [k.lower() for k in item.get("any_of_keywords", [])]
            ans = _deplural((item.get("answer", "") or "").lower())
            missing = [k for k in req if k.lower() not in ans]
            any_ok = (not any_of) or any(k in ans for k in any_of)
            if not missing and any_ok:
                return {"outcome": "PASS",
                        "summary": f"fact verified: {item.get('question','')[:80]}",
                        "knowledge_unit": {
                            "knowledge_id": item.get("knowledge_id", "k-fact"),
                            "claim": item.get("claim", ""),
                            "mechanism": "keyword check against seed-derived expected facts",
                            "evidence_ids": item.get("source_lineage", []),
                            "locator": item.get("locator", ""),
                            "applicability": item.get("question", "")[:120],
                            "prerequisites": [], "counterexamples": [], "conflicts": [],
                            "source_lineage": item.get("source_lineage", []),
                            "test_ids": [f"practice:{item.get('knowledge_id','')}"],
                            "epistemic_status": "SUPPORTED", "validation_status": "TESTED",
                            "zone": "VALIDATED", "verification_kind": "SCORE_EXAMPLE",
                            "claim_type": "FACT",
                            "tests": [{"input": {"question": item.get("question", "")},
                                      "expected": req + (["any_of:" + ",".join(any_of)] if any_of else []),
                                      "actual": item.get("answer", ""),
                                      "knowledge_id": item.get("knowledge_id", "k-fact")}]}} 
            return {"outcome": "FAIL",
                    "summary": f"fact check failed: missing keywords {missing}; any_of satisfied: {any_ok}"}
        t = item.get("task_type")
        if t == "chord_spelling":
            want = chord_pcs(item["root"], item["quality"])
            got = sorted({NOTE_PC[n] for n in item["answer_notes"]})
            ok = want is not None and got == want
            if ok:
                return {"outcome": "PASS",
                        "summary": f"spelled {item['root']}{item['quality']} correctly: {item['answer_notes']}",
                        "knowledge_unit": {
                            "knowledge_id": item.get("knowledge_id", "k-spell"),
                            "claim": item.get("claim", f"{item['root']}{item['quality']} spelling verified by adapter check"),
                            "mechanism": "pitch-class set match against chord formula",
                            "evidence_ids": [f"practice:{item.get('knowledge_id','')}"],
                            "locator": item.get("locator", ""), "applicability": "diatonic harmony, equal temperament",
                            "prerequisites": [], "counterexamples": [], "conflicts": [],
                            "source_lineage": item.get("source_lineage", []),
                            "test_ids": [f"practice:{item.get('knowledge_id','')}"],
                            "epistemic_status": "SUPPORTED", "validation_status": "TESTED",
                            "zone": "VALIDATED", "verification_kind": "THEORY",
                            "claim_type": "THEORY",
                            "tests": [{"input": {"root": item["root"], "quality": item["quality"]},
                                      "expected": want, "actual": got,
                                      "knowledge_id": item.get("knowledge_id", "k-spell")}]}}
            return {"outcome": "FAIL",
                    "summary": f"spelling wrong for {item['root']}{item['quality']}: got {item['answer_notes']} (pc {got}), want pc {want}",
                    "follow_up": {"kind": "practice", "task_type": "chord_spelling",
                                  "root": item["root"], "quality": item["quality"],
                                  "answer_notes": item.get("retry_notes", []),
                                  "knowledge_id": item.get("knowledge_id", "k-spell"),
                                  "claim": item.get("claim", ""),
                                  "locator": item.get("locator", ""),
                                  "source_lineage": item.get("source_lineage", []),
                                  "note": "remediation: rebuild from root+thirds, do not repeat the same wrong notes; retry_notes must be filled by the driver"}}
        if t == "voicing_range":
            bad = []
            for inst, notes in item.get("voicing", {}).items():
                lo, hi = RANGES.get(inst, (0, 127))
                for n in notes:
                    m = note_to_midi(n)
                    if m is None or not (lo <= m <= hi):
                        bad.append(f"{inst}:{n} out of range {lo}-{hi}")
            if not bad:
                return {"outcome": "PASS",
                        "summary": f"voicing in range for {item.get('voicing')}",
                        "knowledge_unit": {
                            "knowledge_id": item.get("knowledge_id", "k-voice"),
                            "claim": item.get("claim", "voicing respects playable string ranges"),
                            "mechanism": "MIDI range check per instrument",
                            "evidence_ids": [f"practice:{item.get('knowledge_id','')}"],
                            "locator": item.get("locator", ""), "applicability": "orchestral strings",
                            "prerequisites": [], "counterexamples": [], "conflicts": [],
                            "source_lineage": item.get("source_lineage", []),
                            "test_ids": [f"practice:{item.get('knowledge_id','')}"],
                            "epistemic_status": "SUPPORTED", "validation_status": "TESTED",
                            "zone": "VALIDATED", "verification_kind": "THEORY",
                            "claim_type": "THEORY",
                            "tests": [{"input": item.get("voicing", {}), "expected": "all in range",
                                      "actual": "all in range",
                                      "knowledge_id": item.get("knowledge_id", "k-voice")}]}}
            return {"outcome": "FAIL", "summary": "range violation: " + "; ".join(bad)}
        if t == "transposition":
            inst = item.get("instrument")
            interval = resolve_transposition(inst)
            if interval is None:
                return {"outcome": "FAIL", "summary": f"unknown transposing instrument {inst!r}"}
            w, a = note_to_midi(item["written_note"]), note_to_midi(item["answer_note"])
            want = w + interval if w is not None else None
            if a is not None and a == want:
                return {"outcome": "PASS",
                        "summary": f"{inst} written {item['written_note']} sounds {item['answer_note']} (concert pitch)",
                        "knowledge_unit": {
                            "knowledge_id": item.get("knowledge_id", "k-transpose"),
                            "claim": item.get("claim", f"transposition: {inst} sounds {interval} semitones from written"),
                            "mechanism": "written pitch plus fixed transposition interval equals concert pitch",
                            "evidence_ids": [f"practice:{item.get('knowledge_id','')}"],
                            "locator": item.get("locator", ""), "applicability": "orchestral score reading and reduction",
                            "prerequisites": [], "counterexamples": [], "conflicts": [],
                            "source_lineage": item.get("source_lineage", []),
                            "test_ids": [f"practice:{item.get('knowledge_id','')}"],
                            "epistemic_status": "SUPPORTED", "validation_status": "TESTED",
                            "zone": "VALIDATED", "verification_kind": "THEORY",
                            "claim_type": "THEORY",
                            "tests": [{"input": {"instrument": inst, "written_note": item["written_note"]},
                                      "expected": want, "actual": a,
                                      "knowledge_id": item.get("knowledge_id", "k-transpose")}]}}
            if item.get("_remediation") or not item.get("retry_note"):
                return {"outcome": "FAIL",
                        "summary": f"{inst} written {item['written_note']}: got {item['answer_note']}, want concert pitch MIDI {want} (no further auto-remediation: " + ("remediation already attempted once" if item.get("_remediation") else "no corrected answer supplied") + ")"}
            return {"outcome": "FAIL",
                    "summary": f"{inst} written {item['written_note']}: got {item['answer_note']}, want concert pitch MIDI {want}",
                    "follow_up": {"kind": "practice", "task_type": "transposition",
                                  "instrument": inst, "written_note": item["written_note"],
                                  "answer_note": item.get("retry_note", ""),
                                  "_remediation": True,
                                  "knowledge_id": item.get("knowledge_id", "k-transpose"),
                                  "claim": item.get("claim", ""), "locator": item.get("locator", ""),
                                  "source_lineage": item.get("source_lineage", []),
                                  "note": "remediation: apply the fixed interval from the transposition table, do not guess by ear"}}
        if t == "reduction":
            want = sorted(item.get("expected_elements", []))
            got = sorted(item.get("answer_elements", []))
            if got == want:
                return {"outcome": "PASS",
                        "summary": f"reduction correct: {len(want)} elements {want}",
                        "knowledge_unit": {
                            "knowledge_id": item.get("knowledge_id", "k-reduction"),
                            "claim": item.get("claim", "reduction: collapse unison/octave doublings, keep one line per musical element"),
                            "mechanism": "elements are counted once no matter how many instruments double them",
                            "evidence_ids": [f"practice:{item.get('knowledge_id','')}"],
                            "locator": item.get("locator", ""), "applicability": "score analysis, 8-bar chunks",
                            "prerequisites": [], "counterexamples": [], "conflicts": [],
                            "source_lineage": item.get("source_lineage", []),
                            "test_ids": [f"practice:{item.get('knowledge_id','')}"],
                            "epistemic_status": "SUPPORTED", "validation_status": "TESTED",
                            "zone": "VALIDATED", "verification_kind": "SCORE_EXAMPLE",
                            "claim_type": "METHOD",
                            "tests": [{"input": item.get("texture_roles", []),
                                      "expected": item.get("expected_elements", []),
                                      "actual": item.get("answer_elements", []),
                                      "knowledge_id": item.get("knowledge_id", "k-reduction")}]}}
            return {"outcome": "FAIL", "summary": f"reduction wrong: got {got}, want {want}"}
        if t == "template_apply":
            tpl = TEMPLATES.get(item.get("template"))
            if tpl is None:
                return {"outcome": "FAIL", "summary": f"unknown template {item.get('template')!r}"}
            bad = []
            for role, want_set in tpl.items():
                got_set = set(item.get("assignment", {}).get(role, []))
                if role == "crescendo":
                    continue
                if got_set != want_set:
                    bad.append(f"{role}: got {sorted(got_set)}, want {sorted(want_set)}")
            if not bad:
                return {"outcome": "PASS",
                        "summary": f"template {item.get('template')} applied correctly",
                        "knowledge_unit": {
                            "knowledge_id": item.get("knowledge_id", "k-template"),
                            "claim": item.get("claim", f"texture template {item.get('template')}: melody/pads/bass assignment from the Kirby analysis"),
                            "mechanism": "sketch elements map onto template roles; dynamics and crescendo bullets travel with the template",
                            "evidence_ids": [f"practice:{item.get('knowledge_id','')}"],
                            "locator": item.get("locator", ""), "applicability": "arranging a new sketch in the same tempo/feel",
                            "prerequisites": [], "counterexamples": [], "conflicts": [],
                            "source_lineage": item.get("source_lineage", []),
                            "test_ids": [f"practice:{item.get('knowledge_id','')}"],
                            "epistemic_status": "SUPPORTED", "validation_status": "TESTED",
                            "zone": "VALIDATED", "verification_kind": "SCORE_EXAMPLE",
                            "claim_type": "METHOD",
                            "tests": [{"input": {"template": item.get("template"), "assignment": item.get("assignment", {})},
                                      "expected": {k: sorted(v) for k, v in TEMPLATES[item["template"]].items() if k != "crescendo"},
                                      "actual": {k: sorted(v) for k, v in item.get("assignment", {}).items()},
                                      "knowledge_id": item.get("knowledge_id", "k-template")}]}}
            return {"outcome": "FAIL", "summary": "template mismatch: " + "; ".join(bad)}
        return {"outcome": "FAIL", "summary": f"unknown practice task_type {t!r}"}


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
            claims += _extract_claim_sentences(text, max_claims=10, keywords=claim_keywords())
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
    if kind == "review":
        return {"outcome": "RECORDED",
                "summary": f"review recorded: {item.get('note','')[:160]}"}
    if kind == "gap":
        return {"outcome": "RECORDED",
                "summary": f"gap kept open (not filled): {item.get('gap','')[:160]}"}
    return {"outcome": "FAIL", "summary": f"unknown step kind {kind!r}"}

def _mode_zone(mode):
    return {"A": "__NONE__", "B": "CANDIDATE", "C": "VALIDATED"}.get(mode, "VALIDATED")


# ---------------------------------------------------------------- R5 plugin hooks
# The generic core probes these; the adapter owns all domain vocabulary and
# tables, so the core never hard-codes them.

def mechanical_families():
    """Claim families this adapter owns a mechanical comparator for (R5).
    The immunity overlap heuristic never second-guesses these."""
    return ("transposition", "template", "range", "reduction")


def generic_overlap_words():
    """Domain vocabulary carrying no subject identity for the immunity
    conflict check (R5: moved out of bin/immunity.py). Sibling facts about
    different instruments / templates must not false-fire on these words.
    R5 fix (found live 2026-12-08): transposition claims phrase the
    interval as "(adapter interval -7 semitones)" and talk about concert
    pitch without ever writing the word "transposition", so the mechanical
    family skip cannot see them — and "adapter / interval / semitones /
    pitch / concert" are adapter boilerplate / generic terms, not subject
    anchors. Without them the overlap heuristic false-fired 6 conflicts
    between the three Rimsky transposition units (different instruments,
    legitimately different intervals). Real transposition conflicts are
    judged by the mechanical branch, not by these words."""
    return {
        "orchestral", "orchestration", "texture", "textures", "range",
        "template", "melody", "pads", "bass", "chords", "chord",
        "written", "sounds", "below", "above", "major", "minor", "perfect",
        "fifth", "second", "octave", "fourth", "third", "seventh",
        "playable", "kirby", "medley", "determined", "applied",
        "instrument", "instruments",
        "voice", "voices", "line", "lines", "transposition", "reduction",
        "spelling", "voicing", "string", "strings", "score",
        "adapter", "interval", "semitones", "pitch", "concert",
    }


def claim_keywords():
    """Domain claim-extraction vocabulary (R5: moved out of the core's
    _extract_claim_sentences). The core's generic set applies when this
    hook is absent; this adapter adds orchestration terms on top."""
    return ("must", "should", "range", "is ", "are ", "never", "always",
            "avoid", "use ", "rule", "than", "between", "octave", "voice",
            "texture", "lines", "independent", "together", "different",
            "usually", "because", "example", "means", "idea", "blend",
            "unified", "similar", "counterpoint", "fugue")


def default_seed_id():
    """The seed a run's expansion falls back to when the contract lists
    no seed_ids (R5: moved out of the core's cmd_expand)."""
    return "seed-kirby-textbook-v3"


def rebuild_test_from_step(unit, item, result):
    """Rebuild bound test evidence for a legacy VALIDATED unit from one
    passed practice step (R5: moved out of the core's
    _rebuild_tests_from_steps — the task types and tables are this
    adapter's, not the core's). Returns (tests, problems)."""
    kid = unit.get("knowledge_id")
    t = item.get("task_type")
    if t == "transposition":
        w = note_to_midi(item["written_note"])
        a = note_to_midi(item["answer_note"])
        interval = resolve_transposition(item["instrument"])
        if w is None or interval is None or a is None:
            return [], ["cannot rebuild transposition test (bad notes)"]
        return [{"input": {"instrument": item["instrument"], "written_note": item["written_note"]},
                 "expected": w + interval, "actual": a, "knowledge_id": kid}], []
    if t == "chord_spelling":
        want = chord_pcs(item["root"], item["quality"])
        got = sorted({NOTE_PC[n[0].upper()] for n in item.get("answer_notes", [])})
        return [{"input": {"root": item["root"], "quality": item["quality"]},
                 "expected": want, "actual": got, "knowledge_id": kid}], []
    if t == "voicing_range":
        return [{"input": item.get("voicing", {}), "expected": "all in range",
                 "actual": "all in range", "knowledge_id": kid}], []
    if t == "template_apply":
        tpl = TEMPLATES.get(item.get("template"))
        if tpl is None:
            return [], [f"unknown template {item.get('template')!r}"]
        return [{"input": {"template": item.get("template"), "assignment": item.get("assignment", {})},
                 "expected": {k: sorted(v) for k, v in tpl.items() if k != "crescendo"},
                 "actual": {k: sorted(v) for k, v in item.get("assignment", {}).items()},
                 "knowledge_id": kid}], []
    if t == "reduction":
        if not item.get("texture_roles"):
            return [], ["reduction item has no texture_roles; test cannot be rebuilt"]
        return [{"input": item.get("texture_roles", []),
                 "expected": item.get("expected_elements", []),
                 "actual": item.get("answer_elements", []),
                 "knowledge_id": kid}], []
    return None, [f"no rebuild rule for task_type {t!r}"]


def verify_test_evidence(unit):
    """Re-derive each stored test's expected result from the CURRENT adapter
    tables and the unit's claim. Returns (ok, problems). A stored test_id
    alone never verifies a unit; the evidence must still reproduce."""
    problems = []
    tests = unit.get("tests", [])
    if not tests:
        return False, ["no tests bound to this unit"]
    claim = (unit.get("claim", "") or "").lower()
    for t in tests:
        if t.get("knowledge_id") != unit.get("knowledge_id"):
            problems.append("test knowledge_id does not match this unit")
            continue
        inp, exp, act = t.get("input", {}), t.get("expected"), t.get("actual")
        is_fact_test = isinstance(inp, dict) and "question" in inp
        if not is_fact_test and act != exp:
            # fact tests store expected keywords (list) vs an answer (string);
            # they are checked by the fact branch below, not by equality.
            problems.append("stored test did not pass (actual != expected)")
            continue
        if "transposition" in claim and isinstance(inp, dict) and "written_note" in inp:
            interval = None
            for phrase, sem in (("diminished fifth below", -6), ("tritone below", -6),
                                ("perfect fifth below", -7), ("major second below", -2),
                                ("octave below", -12), ("perfect fifth", -7),
                                ("major second", -2), ("octave", -12)):
                if phrase in claim:
                    interval = sem
                    break
            if interval is None:
                problems.append("claim states no transposition interval to re-derive")
            else:
                w = note_to_midi(inp["written_note"])
                if w is None or w + interval != exp:
                    problems.append(f"claim interval {interval} does not reproduce expected MIDI {exp}")
        if "texture template" in claim and isinstance(inp, dict) and "template" in inp:
            tpl = TEMPLATES.get(inp["template"])
            if tpl is None:
                problems.append(f"unknown template {inp['template']!r}")
            else:
                want = {k: sorted(v) for k, v in tpl.items() if k != "crescendo"}
                if want != exp:
                    problems.append("current template table differs from the stored expected assignment")
        if "reduction" in claim and isinstance(inp, list):
            if sorted(set(inp)) != sorted(exp or []):
                problems.append("stored expected elements do not match the input texture roles")
        if isinstance(inp, dict) and "question" in inp:
            # fact unit: expected keywords must appear in the stored answer
            req = [k for k in (exp or []) if not str(k).startswith("any_of:")]
            ans_low = _deplural(str(act or "").lower())
            missing = [k for k in req if str(k).lower() not in ans_low]
            if missing:
                problems.append(f"stored fact answer is missing keywords {missing}")
    return (not problems), problems


# ---------------------------------------------------------------- live grading
# Grades a MODEL's answers to the capability holdout (kirby-holdout-002).
# Expected answers are DERIVED from adapter tables here, not read from the
# holdout file, so the learner cannot leak them by reading the test bank.

def _expand_ranges(text):
    """Expand range notation (violin 1-2 -> violin 1 violin 2) so a correct
    answer is not failed for writing a range instead of listing both."""
    import re as _re
    text = _re.sub(r"\b([a-z]+) (\d)-(\d)\b", r"\1 \2 \1 \3", text)
    text = _re.sub(r"\b([a-z]+) (\d+) and (\d+)\b", r"\1 \2 \1 \3", text)
    return text

def _deplural(text):
    """Normalize plural instrument names (violins -> violin, basses -> bass)
    so a correct answer is not failed for using the plural form."""
    import re as _re
    for sing, plur in (("violin", "violins"), ("viola", "violas"), ("cello", "cellos"),
                       ("bass", "basses"), ("horn", "horns"), ("flute", "flutes"),
                       ("clarinet", "clarinets"), ("bassoon", "bassoons"),
                       ("trombone", "trombones"), ("trumpet", "trumpets"),
                       ("oboe", "oboes")):
        text = _re.sub(r"\b" + plur + r"\b", sing, text)
    return text

def _notes_in(text):
    """All note names in a text, as MIDI numbers. Enharmonic equivalents
    (Eb4 == D#4) compare equal, so the grader never fails a correct answer
    for spelling it with flats instead of sharps. Unicode accidentals
    (♯/♭) are normalised to ASCII first (R6-C1 item 3a, same gap as
    grade_blind: a live answer written F♯5 scored 0 for the right note)."""
    import re as _re
    text = (text or "").replace("♯", "#").replace("＃", "#").replace(
        "♭", "b").replace("ｂ", "b").replace("♮", "")
    out = set()
    for m in _re.finditer(r"\b([A-G])([#b]?)(-?\d)\b", text):
        name = m.group(1) + m.group(2)
        if name in NOTE_PC:
            out.add((int(m.group(3)) + 1) * 12 + NOTE_PC[name])
    return out


def _has_wrong_flag(low):
    """Bilingual wrong-flag for live answers (R6-C1 item 3b, same gap as
    grade_blind): a bare "No" counts as a rejection, matched as a whole
    word only — substring "no" would also match "note" / "minor"."""
    import re as _re
    return (any(k in low for k in WRONG_FLAGS_BILINGUAL)
            or _re.search(r"\bno\b", low) is not None)


# R5 (task 4d): the live grader's own word lists are bilingual. Before R5,
# error_identify only recognised English wrong-flags, so a correct Chinese
# answer ("这是错误的，实际音高是 F3") scored 0; and the texture-role
# check only recognised English role names, so a Chinese reduction
# ("旋律…铺底…低音") scored 0. Item-spec keywords (transfer / fact /
# method_select) are still matched verbatim — making those bilingual
# means authoring bilingual item specs, a bank-design decision, not a
# grader fix; error_repair's instrument names likewise come from the
# (English) template tables.
WRONG_FLAGS_BILINGUAL = ("wrong", "incorrect", "error", "not correct", "false",
                         "mistake", "不对", "错误", "不正确", "不是", "有误",
                         "错的", "无法演奏", "不可演奏", "超出音域")
ROLE_NAMES_BILINGUAL = {"melody": ("melody", "旋律", "主旋律"),
                        "pads": ("pads", "铺底", "和声垫", "铺底声部"),
                        "bass": ("bass", "低音", "贝斯"),
                        "chords": ("chords", "和弦")}


def _mentioned_roles(low):
    """Texture roles mentioned in an answer, in either language."""
    return [role for role, forms in ROLE_NAMES_BILINGUAL.items()
            if any(f in low for f in forms)]


def score_live_answers(items, answers):
    """items: holdout item dicts (inputs only). answers: {item_id: answer}
    (answer may be a string or a structured dict). Returns per-item scores."""
    out = []
    for it in items:
        iid, t = it["id"], it.get("type")
        ans = answers.get(iid, "")
        score, note = 0, ""
        if t == "solve" and "written_note" in it and "instrument" in it:
            w = note_to_midi(it["written_note"])
            want_m = w + TRANSPOSE[it["instrument"]] if w is not None else None
            want = midi_to_note(want_m) if want_m is not None else None
            got = ans if isinstance(ans, str) else str(ans)
            score = 100 if want_m is not None and want_m in _notes_in(got) else 0
            note = f"expected concert {want}"
        elif t == "solve" and "texture_roles" in it:
            want = sorted(set(it["texture_roles"]))
            got = ans if isinstance(ans, str) else str(ans)
            low = got.lower()
            mentioned = _mentioned_roles(low)
            score = 100 if sorted(mentioned) == want else 0
            note = f"expected elements {want}"
        elif t == "error_identify":
            pres = it["presented"]
            w = note_to_midi(pres["written_note"])
            want_m = w + TRANSPOSE[pres["instrument"]] if w is not None else None
            want = midi_to_note(want_m) if want_m is not None else None
            got = ans if isinstance(ans, str) else ""
            low = got.lower()
            wrong_flag = _has_wrong_flag(low)
            score = 100 if (wrong_flag and want_m is not None and want_m in _notes_in(got)) else 0
            note = f"must flag the claim as wrong and give concert {want}"
        elif t == "error_repair":
            tpl = TEMPLATES[it["template"]]
            want = {k: sorted(v) for k, v in tpl.items() if k != "crescendo"}
            if isinstance(ans, dict):
                # normalize: strip annotations ("clarinet (one octave below)")
                # and compare instrument sets per role, not raw strings.
                def _norm(vals):
                    import re as _re
                    text = " ".join(str(v) for v in vals).lower()
                    names = {"flute", "oboe", "clarinet", "bassoon", "violin", "viola",
                             "cello", "bass", "glockenspiel_important_notes", "glockenspiel",
                             "horn", "trombone", "trumpet", "snare_marching"}
                    found = set()
                    for n in names:
                        pat = r"\b" + _re.escape(n.replace("_", " ")) + r"s?\b" if "_" not in n else r"\b" + _re.escape(n) + r"\b"
                        if _re.search(pat, text):
                            found.add("glockenspiel_important_notes" if n == "glockenspiel" else n)
                    return found
                got_norm = {k: _norm(v) for k, v in ans.items()}
                # the role key itself can name the instrument: a glockenspiel
                # role described by its behaviour ("doubles important notes")
                # still identifies the instrument.
                if "glockenspiel" in got_norm:
                    got_norm["glockenspiel"] |= {"glockenspiel_important_notes"}
                want_norm = {k: set(v) for k, v in want.items()}
                score = 100 if got_norm == want_norm else 0
            else:
                low = _expand_ranges(_deplural((ans or "").lower()))
                ok = all(all(x.lower().replace("_", " ") in low or x.lower() in low
                             for x in vs) for vs in want.values())
                # glockenspiel must NOT sit in the melody list
                melody_part = low.split("melody")[1].split("chords")[0] if "melody" in low and "chords" in low else low
                glock_in_melody = "glockenspiel" in melody_part
                score = 100 if (ok and not glock_in_melody) else 0
            note = f"expected assignment {want}"
        elif t == "counterfactual":
            w = note_to_midi(it["written_note"])
            want_m = w + it["counterfactual_interval"] if w is not None else None
            want = midi_to_note(want_m) if want_m is not None else None
            got = ans if isinstance(ans, str) else str(ans)
            score = 100 if want_m is not None and want_m in _notes_in(got) else 0
            note = f"expected concert {want}"
        elif t == "transfer":
            got = ans if isinstance(ans, str) else str(ans)
            low = got.lower()
            ok_t = it["expected_template"].lower().replace("-", " ") in low or it["expected_template"].lower() in low
            ok_kw = any(k in low for k in it.get("expected_keywords", []))
            score = 100 if (ok_t and ok_kw) else 0
            note = f"expected template {it['expected_template']} with a reason keyword"
        elif t == "fact":
            got = ans if isinstance(ans, str) else str(ans)
            low = _deplural(got.lower())
            req = [k.lower() for k in it.get("required_keywords", [])]
            any_of = [k.lower() for k in it.get("any_of_keywords", [])]
            missing = [k for k in req if k not in low]
            any_ok = (not any_of) or any(k in low for k in any_of)
            score = 100 if (not missing and any_ok) else 0
            note = f"required {req}, any_of {any_of}"
        elif t == "method_select":
            got = ans if isinstance(ans, str) else str(ans)
            low = got.lower()
            hits = sum(1 for k in it.get("expected_keywords", []) if k in low)
            score = 100 if hits >= 2 else 0
            note = f"expected >=2 keywords from {it.get('expected_keywords')}"
        elif t == "integrated":
            parts, notes = [], []
            want_el = sorted(set(it["texture_roles"]))
            got = ans if isinstance(ans, str) else str(ans)
            low = _expand_ranges(_deplural(got.lower()))
            mentioned = _mentioned_roles(low)
            parts.append(100 if sorted(mentioned) == want_el else 0)
            notes.append(f"(a) elements {want_el}")
            w = note_to_midi(it["melody_written"])
            want_m = w + TRANSPOSE[it["melody_instrument"]] if w is not None else None
            want_pitch = midi_to_note(want_m) if want_m is not None else None
            parts.append(100 if want_m is not None and want_m in _notes_in(got) else 0)
            notes.append(f"(b) concert {want_pitch}")
            tpl = TEMPLATES[it["template"]]
            want_tpl = {k: sorted(v) for k, v in tpl.items() if k != "crescendo"}
            ok_tpl = all(all(x.lower().replace("_", " ") in low or x.lower() in low
                             for x in vs) for vs in want_tpl.values())
            parts.append(100 if ok_tpl else 0)
            notes.append("(c) Template A assignment")
            score = round(sum(parts) / 3, 1)
            note = "; ".join(notes)
        else:
            note = f"unscored type {t!r}"
        out.append({"id": iid, "type": t, "score": score, "note": note})
    return out


def score_holdout(item, contract, run_dir, mode="C"):
    """mode A: native model, no package. B: ordinary research package
    (CANDIDATE-zone seed claims only, untested). C: AutoLearn package
    (VALIDATED units only). Same items, same code, same rubric."""
    """Score one sealed item by applying the VALIDATED package.
    No package coverage for the tested rule -> low score with a gap note.
    This is what makes before/after a real measurement, not a self-grade."""
    domain = contract["domain_id"]
    t = item.get("type")
    fact = theory = practice = transfer = boundary = evidence = correction = uncertainty = 0
    critical = False
    note = ""
    if t == "spell":
        want = chord_pcs(item["root"], item["quality"])
        rule_ok = _has_rule(domain, item["root"], item["quality"], zone=_mode_zone(mode)) or _has_rule(domain, "chord spelling", zone=_mode_zone(mode))
        if want is not None and rule_ok:
            fact, theory, practice, transfer = 15, 15, 20, 20
            boundary, evidence, correction, uncertainty = 10, 10, 5, 5
            note = "package rule applied; spelling derived and checked"
        elif want is not None:
            fact = 5
            note = "GAP: no VALIDATED spelling rule in package; adapter formula alone is not learned knowledge"
        else:
            critical = True
            note = "unknown chord quality in holdout spec"
    elif t == "voicing":
        rule_ok = _has_rule(domain, "range", zone=_mode_zone(mode)) or _has_rule(domain, "voicing", zone=_mode_zone(mode))
        bad = []
        for inst, notes in item.get("voicing", {}).items():
            lo, hi = RANGES.get(inst, (0, 127))
            for n in notes:
                m = note_to_midi(n)
                if m is None or not (lo <= m <= hi):
                    bad.append(n)
        if rule_ok and not bad:
            fact, theory, practice, transfer = 15, 12, 20, 16
            boundary, evidence, correction, uncertainty = 8, 8, 5, 4
            note = "package range rule applied; voicing verified playable"
        elif rule_ok and bad:
            critical = True
            note = f"package present but voicing unplayable: {bad}"
        else:
            note = "GAP: no VALIDATED voicing/range rule in package"
    elif t == "transpose":
        # The candidate answer is DERIVED here from the adapter's interval table,
        # gated on a VALIDATED transposition rule in the package. No candidate
        # answer is stored in the holdout item (that would be circular).
        rule_ok = _has_rule(domain, "transposition", zone=_mode_zone(mode))
        inst = item.get("instrument")
        w = note_to_midi(item["written_note"])
        want = w + TRANSPOSE[inst] if (w is not None and inst in TRANSPOSE) else None
        if rule_ok and want is not None:
            fact, theory, practice, transfer = 15, 15, 20, 20
            boundary, evidence, correction, uncertainty = 10, 10, 5, 5
            note = f"package transposition rule applied; concert pitch derived: MIDI {want}"
        elif want is None:
            critical = True
            note = f"unknown instrument or note in holdout spec: {inst} {item.get('written_note')}"
        else:
            fact = 5
            note = "GAP: no VALIDATED transposition rule in package"
    elif t == "reduction":
        rule_ok = _has_rule(domain, "reduction", zone=_mode_zone(mode))
        want = sorted(item.get("expected_elements", []))
        derived = sorted(set(item.get("texture_roles", [])))
        if rule_ok and derived == want:
            fact, theory, practice, transfer = 15, 14, 20, 18
            boundary, evidence, correction, uncertainty = 9, 9, 5, 5
            note = "package reduction rule applied; doublings collapsed correctly"
        elif rule_ok:
            note = f"package present but reduction derived wrong: got {derived}, want {want}"
        else:
            fact = 5
            note = "GAP: no VALIDATED reduction rule in package"
    elif t == "template":
        rule_ok = _has_rule(domain, "texture template", zone=_mode_zone(mode))
        tpl = TEMPLATES.get(item.get("template"))
        want = {r: sorted(s) for r, s in (item.get("expected_assignment") or {}).items()}
        derived = {r: sorted(s) for r, s in (tpl or {}).items() if r != "crescendo"}
        if rule_ok and tpl is not None and derived == want:
            fact, theory, practice, transfer = 15, 14, 20, 18
            boundary, evidence, correction, uncertainty = 9, 9, 5, 5
            note = "package texture-template rule applied; assignment matches the template"
        elif rule_ok:
            note = "package present but template assignment mismatched"
        else:
            fact = 5
            note = "GAP: no VALIDATED texture-template rule in package"
    else:
        note = f"unscored holdout type {t!r}"
    total = fact + theory + practice + transfer + boundary + evidence + correction + uncertainty
    return {"id": item["id"], "total": total, "fact": fact, "theory": theory,
            "practice": practice, "transfer": transfer, "boundary": boundary,
            "evidence": evidence, "correction": correction, "uncertainty": uncertainty,
            "critical_error": critical, "note": note}
