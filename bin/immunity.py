"""AutoLearn Pro — knowledge immunity system (Round 4, 2026-12-08).

Implements the admission, lineage, conflict and revocation primitives that
the executor (bin/autolearn.py) and the adapters call. This module is pure:
it reads only the data handed to it (units, seed records, adapter tables)
and never touches the filesystem, so it is unit-testable in isolation.

Design notes (these ARE the admission standards; they are also printed by
`autolearn.py standards`):
- Claim types and their admission standards (NOT one mechanical rule):
  - FACT: needs source + locator + retrieval date, re-checkable evidence,
    a clean conflict check, AND either (a) a passed test bound to the unit
    or (b) >= 2 independent sources. One source alone never validates an
    untested fact. EXCEPTION (R7-B, core/evidence.py): a FACT unit that
    explicitly opts into the "single-authoritative-norm" path, with
    kind-tagged evidence verdicts supplied by a real verifier, may
    promote on ONE tier-1 source when that source DEFINES the system
    (a closed rule system / normative specification): faithfulness PASS
    + factuality by normative-ground-truth + derivation or application
    PASS + no unresolved conflict. Four evidence kinds are distinguished
    (faithfulness / factuality / derivation / application) and never
    substituted for each other; see core/evidence.py.
  - THEORY: needs bound test evidence that re-derives from the CURRENT
    adapter tables (or textbook derivation recorded in the unit), plus a
    clean conflict check. A test_id alone never promotes a unit.
  - METHOD: needs at least one passed practice (a test_id tracing to a
    passed step) plus bound tests that re-derive, plus a clean conflict
    check. A method that was never performed stays CANDIDATE.
  - AUDITORY: can NEVER be promoted to VALIDATED in this system: there is
    no listening capability (no ASR, no OMR, no pitch transcription), so no
    real listening evidence can exist. Auditory claims stay CANDIDATE with
    an explicit `auditory-unverified` marker.
- Source tiers: 1 textbook / score (primary text), 2 peer-reviewed,
  3 trusted reference, 4 general web, 5 unknown / unclassified. Every new
  evidence record must carry a tier (or an explicit `tier: null` with a
  `tier_basis` note); pre-R4 legacy seed evidence is admitted with a note,
  not silently upgraded.
- Independence: two evidence records are ONE source when their lineage
  normalizes to the same key (same canonical URL, or same author + title).
  A reprint at another URL does not count as a second source.
- Staleness / scope: every evidence record carries `retrieved_at` and a
  `scope` (e.g. "modern standard orchestra" for instrument ranges). Evidence
  older than 365 days or used outside its recorded scope raises a warning.
- Conflict: a new claim is checked against every VALIDATED unit — mechanically
  for transposition / template / range claims (adapter tables), by keyword
  + note/number overlap for fact claims. A hit quarantines the claim; it
  never promotes.
- Zones: CANDIDATE (unverified), VALIDATED, QUARANTINED (isolated, cannot
  promote), REVOKED (withdrawn, with dependents demoted).
"""
import hashlib, json, re
from urllib.parse import urlparse, parse_qsl, urlencode

EXECUTOR_VERSION = "1.1.0-r10"

CLAIM_TYPES = ("FACT", "THEORY", "METHOD", "AUDITORY")

SOURCE_TIERS = {
    1: "textbook / score (primary text)",
    2: "peer-reviewed",
    3: "trusted reference",
    4: "general web",
    5: "unknown / unclassified",
}

ADMISSION_STANDARDS = {
    "FACT": {
        "requires": [
            ">=1 evidence record with source + locator + retrieved_at",
            "evidence tier recorded (legacy seed evidence: noted, not upgraded)",
            "evidence re-checkable (seed record exists / URL fetchable)",
            "conflict check vs VALIDATED units is clean",
            "AND either a passed bound test OR >=2 independent sources",
            "OR (R7-B single-authoritative-norm path only): the unit opts in "
            "explicitly, exactly 1 tier-1 lineage that DEFINES the system, "
            "faithfulness PASS + factuality by normative-ground-truth + "
            "derivation or application PASS + no unresolved conflict "
            "(kind-tagged evidence verdicts from a real verifier; see "
            "core/evidence.py — faithful quotation alone never promotes)",
        ],
        "note": "One untested source never validates a fact; two sources must be independent (lineage check). "
                "Evidence kinds (faithfulness / factuality / derivation / application) are distinct and never substituted.",
    },
    "THEORY": {
        "requires": [
            "bound test evidence that re-derives from the CURRENT adapter tables",
            "conflict check vs VALIDATED units is clean",
        ],
        "note": "Derivable from adapter tables or a recorded textbook derivation. A test_id alone never promotes.",
    },
    "METHOD": {
        "requires": [
            ">=1 passed practice (test_id traces to a passed step)",
            "bound tests re-derive from the current adapter tables",
            "conflict check vs VALIDATED units is clean",
        ],
        "note": "A method that was never performed stays CANDIDATE.",
    },
    "AUDITORY": {
        "requires": ["NEVER promotable to VALIDATED in this system"],
        "note": "No listening capability exists (no ASR/OMR/pitch transcription), so no real listening evidence can exist. Auditory claims stay CANDIDATE with an explicit auditory-unverified marker.",
    },
}

ZONES = ("CANDIDATE", "VALIDATED", "QUARANTINED", "REVOKED")

STALENESS_DAYS = 365

# ---------------------------------------------------------------- lineage
_TRACKING_PARAMS = {"utm_source", "utm_medium", "utm_campaign", "utm_term",
                    "utm_content", "fbclid", "gclid", "si", "ref", "spm"}

def normalize_url(url):
    """Canonical URL for lineage comparison: lower host, strip www. and
    scheme (http/https mirrors are the same source), drop tracking query
    params, drop fragment and trailing slash, sort the rest."""
    try:
        p = urlparse(url.strip())
        host = p.netloc.lower()
        if host.startswith("www."):
            host = host[4:]
        path = p.path.rstrip("/") or "/"
        qs = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
              if k.lower() not in _TRACKING_PARAMS]
        qs.sort()
        query = urlencode(qs)
        return f"{host}{path}" + (f"?{query}" if query else "")
    except Exception:
        return (url or "").strip().lower()

def _norm_text(s):
    s = (s or "").lower()
    s = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", s)
    return " ".join(s.split())

def lineage_key(ev):
    """One lineage key per distinct source work. Same author + title is the
    same work even when reprinted at another URL; otherwise the canonical
    URL identifies the source; otherwise the source string itself."""
    if isinstance(ev, str):
        return "src:" + _norm_text(ev)
    author = _norm_text(ev.get("author"))
    title = _norm_text(ev.get("title"))
    if author and title:
        return "work:" + author + " || " + title
    url = (ev.get("url") or "").strip()
    if url:
        return "url:" + normalize_url(url)
    if title:
        return "title:" + title
    src = (ev.get("source") or "").strip()
    return "src:" + _norm_text(src)

def normalize_evidence(ev):
    """Normalize one evidence record to the R4 shape. Accepts a dict (new)
    or a legacy string (a seed id or a practice: id). Legacy records keep
    tier None with an explicit basis note — never silently upgraded."""
    if isinstance(ev, str):
        return {"source": ev, "locator": None, "tier": None,
                "tier_basis": "legacy-unclassified (pre-R4 evidence id)",
                "retrieved_at": None, "scope": None, "url": None,
                "author": None, "title": None, "publisher": None}
    out = {"source": ev.get("source"), "locator": ev.get("locator"),
           "tier": ev.get("tier"), "tier_basis": ev.get("tier_basis"),
           "retrieved_at": ev.get("retrieved_at"), "scope": ev.get("scope"),
           "url": ev.get("url"), "author": ev.get("author"),
           "title": ev.get("title"), "publisher": ev.get("publisher")}
    if out["tier"] is not None:
        try:
            out["tier"] = int(out["tier"])
        except Exception:
            out["tier"] = None
    return out

def independent_source_count(evidence):
    """Distinct lineage keys across evidence records (reprints collapse)."""
    keys = set()
    for ev in evidence or []:
        k = lineage_key(ev)
        if k and k not in ("src:", "title:", "url:"):
            keys.add(k)
    return len(keys)

def find_reprints(evidence):
    """Groups of evidence records sharing one lineage key (non-independent)."""
    groups = {}
    for ev in evidence or []:
        groups.setdefault(lineage_key(ev), []).append(ev)
    return {k: v for k, v in groups.items() if len(v) > 1}

# ---------------------------------------------------------------- claim typing
def infer_claim_type(unit):
    """Infer a claim type for a legacy unit that has none. Returns None when
    it cannot be inferred (caller must then refuse promotion)."""
    if unit.get("claim_type") in CLAIM_TYPES:
        return unit["claim_type"]
    tests = unit.get("tests", []) or []
    if any(isinstance(t.get("input"), dict) and "question" in t["input"] for t in tests):
        return "FACT"
    vk = unit.get("verification_kind")
    if vk == "THEORY":
        return "THEORY"
    if vk == "AUDITORY":
        return "AUDITORY"
    if vk == "SCORE_EXAMPLE":
        claim = (unit.get("claim", "") or "").lower()
        if any(w in claim for w in ("template", "reduction", "apply", "applied")):
            return "METHOD"
        return "FACT"
    return None

def effective_evidence(unit, seed_index=None):
    """Combine structured unit['evidence'] with legacy evidence_ids /
    source_lineage seed ids. For legacy seeds, fill locator/retrieved_at
    from the unit and the seed record when available."""
    evs = [normalize_evidence(e) for e in (unit.get("evidence") or [])]
    seed_index = seed_index or {}
    for eid in list(unit.get("evidence_ids") or []) + list(unit.get("source_lineage") or []):
        if not isinstance(eid, str):
            continue
        if eid.startswith("practice:"):
            continue
        if any((e.get("source") == eid) for e in evs):
            continue
        rec = normalize_evidence(eid)
        rec["locator"] = rec["locator"] or unit.get("locator")
        seed = seed_index.get(eid) or {}
        if seed.get("access_date"):
            rec["retrieved_at"] = seed.get("access_date")
        if seed.get("source"):
            rec["url"] = seed.get("source")
        if seed.get("title"):
            rec["title"] = seed.get("title")
        evs.append(rec)
    return evs

# Words that carry no subject identity in ANY domain: generic English
# vocabulary. A fact-overlap conflict needs a shared ANCHOR outside this
# list (a proper name or distinctive term), so sibling facts about
# different subjects do not false-fire on shared jargon.
# R5: domain vocabulary (music-theory words, template names, seed-specific
# terms) used to live in this list. It now comes from the domain adapter's
# generic_overlap_words() hook (see detect_conflicts): the core keeps only
# language-generic words, so no domain noun sits in core logic.
_GENERIC_OVERLAP_WORDS = {
    "book", "section", "standard", "modern", "music", "musical",
    "note", "notes", "example", "theme", "analysis", "comes",
    "from", "with", "that", "this",
}

# ---------------------------------------------------------------- structured claims
# R6-C1 (item 2): the mechanical conflict branches used to be KEYWORD
# triggered — the transposition branch only ran when the word
# "transposition" appeared in BOTH claims, and the range branch only when
# the word "range" appeared. Real transposition claims phrase the interval
# as "(adapter interval -7 semitones)" and never write the word, so the
# mechanical branch was dead for them: R5's audit false-fired 6
# fact-overlap conflicts between the three Rimsky transposition units
# (different instruments, legitimately different intervals), and a genuine
# same-instrument conflict stated only in words ("The clarinet in Bb
# sounds a perfect fifth below concert pitch." vs validated -2) was missed
# entirely. The branches below are now STRUCTURED: a claim is parsed into
# subject instrument(s) + interval / range span / template name, and the
# conflict is judged from those parsed fields. The word "transposition"
# (or "range" / "template") appearing or not appearing no longer decides
# anything; the unit's machine marker `source_step` is honoured as a
# structured signal when the text alone does not parse.
_INTERVAL_WORDS = {
    # (interval name, direction) -> semitones, written -> sounding.
    ("perfect unison", "below"): 0, ("perfect unison", "above"): 0,
    ("minor second", "below"): -1, ("minor second", "above"): 1,
    ("major second", "below"): -2, ("major second", "above"): 2,
    ("minor third", "below"): -3, ("minor third", "above"): 3,
    ("major third", "below"): -4, ("major third", "above"): 4,
    ("perfect fourth", "below"): -5, ("perfect fourth", "above"): 5,
    ("tritone", "below"): -6, ("tritone", "above"): 6,
    ("augmented fourth", "below"): -6, ("augmented fourth", "above"): 6,
    ("diminished fifth", "below"): -6, ("diminished fifth", "above"): 6,
    ("perfect fifth", "below"): -7, ("perfect fifth", "above"): 7,
    ("minor sixth", "below"): -8, ("minor sixth", "above"): 8,
    ("major sixth", "below"): -9, ("major sixth", "above"): 9,
    ("minor seventh", "below"): -10, ("minor seventh", "above"): 10,
    ("major seventh", "below"): -11, ("major seventh", "above"): 11,
    ("octave", "below"): -12, ("octave", "above"): 12,
}
_BELOW_WORDS = ("below", "lower", "beneath", "down")
_ABOVE_WORDS = ("above", "higher", "up")
_NON_TRANSPOSING = ("non-transposing", "non transposing", "no transposition",
                    "written pitch is concert pitch", "sounds at concert pitch",
                    "written is concert", "not a transposing")
_INTERVAL_NUM_RE = re.compile(
    r"(?:adapter interval|written-to-sounding|interval)\s+(-?\d+)\s*semitones?")
_INTERVAL_BARE_RE = re.compile(r"(-?\d+)\s*semitones?")
_NOTE_SPAN_RE = re.compile(
    r"\b([A-G][#b]?-?\d)\s*(?:to|-|–|—)\s*([A-G][#b]?-?\d)\b")
_WS_PAIR_RE = re.compile(
    r"written\s+([A-G][#b]?-?\d)\s+sounds?(?:\s+concert)?\s+([A-G][#b]?-?\d)",
    re.IGNORECASE)


def _written_sounding_pair(text):
    """An explicit written -> sounding note pair ("written C4 sounds F4").
    Returns (written, sounding) or None. Two bare notes in a claim are NOT
    a pair: they may be two instruments' notes, a range span, or a list."""
    m = _WS_PAIR_RE.search(text or "")
    return (m.group(1), m.group(2)) if m else None
_RANGE_TOP_RE = re.compile(
    r"\b(?:top|upper|highest|lowest|limit|ceiling)\b[^.;]{0,40}?\b([A-G][#b]?-?\d)\b")

# Display phrases for transposing instruments. The adapter's TRANSPOSE /
# TRANSPOSE_ALIAS keys give the machine names ("horn_F", "clarinet_Bb");
# claims write them as "horn in F", "English horn", "cor anglais", ...,
# so the parser knows those spellings too. Longest phrase wins, and a
# consumed span is never re-matched ("oboe in F" is the English horn,
# not the oboe).
_DISPLAY_INSTRUMENTS = {
    "horn in f": "horn_F", "english horn in f": "english_horn_F",
    "english horn": "english_horn_F", "cor anglais": "english_horn_F",
    "alto oboe": "english_horn_F", "oboe in f": "english_horn_F",
    "clarinet in bb": "clarinet_Bb", "clarinet in a": "clarinet_A",
    "trumpet in bb": "trumpet_Bb", "trumpet in d": "trumpet_D",
    "bass clarinet in bb": "bass_clarinet_Bb",
    "double bass": "bass",
}


def _parse_interval_semitones(text):
    """Transposition interval in semitones (written -> sounding), from the
    claim's STRUCTURE: an explicit numeric interval first, then the interval
    named in words with a direction, then a non-transposing statement.
    Returns None when the claim states no interval at all."""
    low = (text or "").lower()
    m = _INTERVAL_NUM_RE.search(low)
    if m:
        return int(m.group(1))
    if any(p in low for p in _NON_TRANSPOSING):
        return 0
    for (name, direction), semis in _INTERVAL_WORDS.items():
        if name in low:
            words = _BELOW_WORDS if direction == "below" else _ABOVE_WORDS
            if any(w in low for w in words):
                return semis
    return None


def _parse_instruments(text, adapter):
    """Canonical instrument keys named in the claim, longest phrase first.
    Returns [(canonical_key, start_offset), ...]. Only the adapter's own
    tables are consulted, so the core names no instrument. A playing-condition
    qualifier ("stopped") within 40 characters before the instrument mention
    is kept on the subject ("horn_F:stopped"): a fully stopped horn sounding
    -6 semitones is a scoped exception, not a contradiction of the general
    horn-in-F -7 rule, so the two subjects must not be compared as equal."""
    low = (text or "").lower()
    phrases = dict(_DISPLAY_INSTRUMENTS)
    if adapter is not None:
        for key in list(getattr(adapter, "TRANSPOSE", {}) or {}):
            phrases.setdefault(key.lower().replace("_", " "), key)
        for key, target in (getattr(adapter, "TRANSPOSE_ALIAS", {}) or {}).items():
            phrases.setdefault(key.lower().replace("_", " "), target)
    found = []
    spans = []
    for phrase in sorted(phrases, key=len, reverse=True):
        for m in re.finditer(r"\b" + re.escape(phrase) + r"\b", low):
            if any(not (m.end() <= s or m.start() >= e) for s, e in spans):
                continue
            spans.append((m.start(), m.end()))
            key = phrases[phrase]
            before = low[max(0, m.start() - 40):m.start()]
            if re.search(r"\bstopped\b", before):
                key = key + ":stopped"
            if key not in [k for k, _ in found]:
                found.append((key, m.start()))
    return found


def _parse_range_instruments(text, adapter):
    """Instruments (adapter RANGES keys) named in the claim."""
    low = (text or "").lower()
    out = []
    if adapter is not None:
        for key in (getattr(adapter, "RANGES", {}) or {}):
            if re.search(r"\b" + re.escape(key.lower().replace("_", " ")) + r"\b", low):
                out.append(key)
    return out


def parse_structured_claim(unit, adapter=None):
    """Parse a claim into its structured fields. Returns a dict:
      {"kind": "transposition" | "range" | "template" | "fact",
       "subjects": [canonical instrument keys or template names],
       "interval": int | None,            (transposition only)
       "span": (lo_note, hi_note) | None, (range only)
       "top": note | None}                (range only)
    The unit's machine marker `source_step` ("transposition" / "range" /
    "template") is honoured: a claim the executor recorded as a
    transposition step IS a transposition claim even when its text alone
    does not parse to an interval. A claim that parses to no mechanical
    structure is kind "fact" and is judged only by the overlap heuristic.
    """
    claim = (unit or {}).get("claim", "") or ""
    step = (unit or {}).get("source_step") or ""
    # The machine marker wins over text when present. Without a marker,
    # parse order is specificity order: a template claim names its template
    # ("A-determined"), and its assignment prose also mentions instruments
    # and octave intervals ("clarinet an octave below") that would
    # otherwise misparse as a transposition claim with interval -12.
    if step == "template":
        return {"kind": "template",
                "subjects": _template_names(claim, adapter),
                "interval": None, "span": None, "top": None}
    if step == "transposition":
        insts = [k for k, _ in _parse_instruments(claim, adapter)]
        return {"kind": "transposition", "subjects": insts,
                "interval": _parse_interval_semitones(claim),
                "span": None, "top": None}
    if step == "range":
        rinsts = _parse_range_instruments(claim, adapter)
        span_m = _NOTE_SPAN_RE.search(claim)
        top_m = _RANGE_TOP_RE.search(claim)
        return {"kind": "range", "subjects": rinsts, "interval": None,
                "span": (span_m.group(1), span_m.group(2)) if span_m else None,
                "top": top_m.group(1) if top_m else None}
    names = _template_names(claim, adapter)
    if names:
        return {"kind": "template", "subjects": names,
                "interval": None, "span": None, "top": None}
    insts = [k for k, _ in _parse_instruments(claim, adapter)]
    interval = _parse_interval_semitones(claim)
    if insts and interval is not None:
        return {"kind": "transposition", "subjects": insts,
                "interval": interval, "span": None, "top": None}
    rinsts = _parse_range_instruments(claim, adapter)
    span_m = _NOTE_SPAN_RE.search(claim)
    top_m = _RANGE_TOP_RE.search(claim)
    span = (span_m.group(1), span_m.group(2)) if span_m else None
    top = top_m.group(1) if top_m else None
    if rinsts and (span or top):
        return {"kind": "range", "subjects": rinsts,
                "interval": None, "span": span, "top": top}
    return {"kind": "fact", "subjects": [], "interval": None,
            "span": None, "top": None}


def _template_names(claim, adapter):
    """Template names (adapter TEMPLATES keys) named in the claim text."""
    low = (claim or "").lower()
    names = []
    if adapter is not None:
        for name in (getattr(adapter, "TEMPLATES", {}) or {}):
            if name.lower() in low:
                names.append(name)
    return names


# ---------------------------------------------------------------- conflict detection
_STOPWORDS = {"the", "a", "an", "is", "are", "was", "were", "of", "to", "in",
              "for", "on", "by", "with", "as", "at", "from", "that", "this",
              "it", "its", "be", "been", "has", "have", "had", "and", "or",
              "which", "when", "than", "then", "also", "used", "use", "uses"}
_NEGATIONS = {"not", "never", "no", "without", "cannot", "cant", "isnt", "arent"}
_NOTE_RE = re.compile(r"\b([A-G])([#b]?)(-?\d)\b")
_NUM_RE = re.compile(r"\b\d+(?:\.\d+)?\b")

def _content_tokens(text):
    toks = re.findall(r"[a-z]+", (text or "").lower())
    return {t for t in toks if t not in _STOPWORDS and len(t) >= 3}

# R7-B: the overlap branch fires only for near-duplicate restatements of
# the SAME proposition, not for siblings that merely share domain
# vocabulary. Evidence (2026-12-08, Velmora adjudication): with only the
# old ">=4 shared tokens + an anchor" rule, every instrument unit
# conflicted with every other instrument unit (shared boilerplate:
# written / sounds / semitones / range / pitch), the weave rules
# conflicted with each other (voice / lowest / middle / highest), and
# Rill conflicted with Tarn (chord / root) — 20 false positives across
# 12 units, all siblings with legitimately different values. The two
# genuine overlap positives on record are near-identical restatements
# (R6-C1 2.12: "3 English horns" vs "2 English horns"; R4 2h: "7
# orchestral textures" vs "8"): their content-token sets are identical,
# Jaccard 1.0, while the worst Velmora sibling pair scores 0.727
# (templated instrument claims). Threshold 0.8 separates with margin on
# both sides. Deliberate recall cost, recorded here: a genuine
# contradiction phrased very differently (Jaccard < 0.8) now escapes this
# branch — it must be caught by a mechanical branch, a later audit, or
# human review. A false positive QUARANTINES a good unit; a miss does
# not promote a bad one (promotion still needs its own evidence).
OVERLAP_MIN_JACCARD = 0.8

def _content_jaccard(a, b):
    """Jaccard similarity of the two claims' content-token sets: 1.0 =
    same proposition in the same words, 0.0 = nothing shared."""
    ta, tb = _content_tokens(a), _content_tokens(b)
    if not ta and not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)

def _notes_in(text):
    return {m.group(0) for m in _NOTE_RE.finditer(text or "")}

def _numbers_in(text):
    return set(_NUM_RE.findall(text or ""))

def detect_conflicts(new_unit, validated_units, adapter=None):
    """Check a candidate claim against every VALIDATED unit. Mechanical
    checks (transposition / template / range via adapter tables) judge the
    families they own; a conservative fact-overlap check judges the rest.
    The overlap check requires a shared distinctive anchor (a proper name or
    specific term, not generic theory jargon) plus differing notes/numbers
    or a negation asymmetry — sibling facts about different instruments must
    never false-fire. Returns a list of conflict dicts.

    R5: the mechanical families and the domain stopwords come from the
    adapter (mechanical_families() / generic_overlap_words() hooks). An
    adapter that declares no families gets no mechanical branches and the
    overlap check applies to every claim; the core itself names no family
    and no domain vocabulary."""
    conflicts = []
    claim = new_unit.get("claim", "") or ""
    claim_low = claim.lower()
    # --- adapter-owned vocabulary (R5): families + generic words, or empty.
    families = ()
    generic_words = set(_GENERIC_OVERLAP_WORDS)
    if adapter is not None:
        try:
            families = tuple(getattr(adapter, "mechanical_families", lambda: ())() or ())
        except Exception:
            families = ()
        try:
            generic_words |= set(getattr(adapter, "generic_overlap_words", lambda: ())() or ())
        except Exception:
            pass
    # --- structured parse (R6-C1): the mechanical branches judge parsed
    # fields, never the presence of a word in the claim text.
    new_struct = parse_structured_claim(new_unit, adapter)
    # --- mechanical: range (once, against the adapter table, not per unit).
    # Triggered by a parsed range structure (instrument + span/top note),
    # not by the word "range".
    if new_struct["kind"] == "range" and adapter is not None:
        ranges = getattr(adapter, "RANGES", {}) or {}
        for inst in new_struct["subjects"]:
            if inst not in ranges:
                continue
            lo, hi = ranges[inst]
            for n in _notes_in(claim):
                m = adapter.note_to_midi(n)
                if m is not None and not (lo <= m <= hi):
                    range_unit = next(
                        (v.get("knowledge_id") for v in (validated_units or [])
                         if parse_structured_claim(v, adapter)["kind"] == "range"
                         and inst in parse_structured_claim(v, adapter)["subjects"]),
                        "adapter-table")
                    conflicts.append({"validated_id": range_unit, "kind": "range",
                                      "reason": f"claimed note {n} for {inst} is outside the adapter range {lo}-{hi} (MIDI)"})
                    break
    for v in validated_units or []:
        if v.get("knowledge_id") == new_unit.get("knowledge_id"):
            continue
        vclaim = v.get("claim", "") or ""
        vlow = vclaim.lower()
        v_struct = parse_structured_claim(v, adapter)
        # --- mechanical: transposition. Judged from parsed subjects and
        # intervals. Either side may be the transposition claim (parsed or
        # marked); the other side only needs to name the same instrument:
        # when both intervals are known they decide; when only one is
        # known, the other side's written/sounding notes are checked
        # against it; when neither is known, same-written/different-
        # sounding notes decide. A transposition pair never falls through
        # to the word-overlap heuristic.
        if new_struct["kind"] == "transposition" or v_struct["kind"] == "transposition":
            shared = (set(k for k, _ in _parse_instruments(claim, adapter))
                      & set(k for k, _ in _parse_instruments(vclaim, adapter)))
            if shared:
                i_new, i_v = new_struct["interval"], v_struct["interval"]
                if i_new is not None and i_v is not None:
                    if i_new != i_v:
                        conflicts.append({"validated_id": v.get("knowledge_id"),
                                          "kind": "transposition",
                                          "reason": f"transposition interval for {sorted(shared)} disagrees: new claim states {i_new} semitones, validated unit {v.get('knowledge_id')} states {i_v} semitones"})
                else:
                    # Note evidence only counts as an explicit written ->
                    # sounding pair ("written C4 sounds F4"), never as "two
                    # notes happen to appear" (the mutes claim's "lowest
                    # notes on the bassoon (B1) and on the oboe and English
                    # horn (B3)" are two different instruments' lowest
                    # notes, not a written/sounding pair, and must not be
                    # judged against a transposition interval).
                    pair_new = _written_sounding_pair(claim)
                    pair_v = _written_sounding_pair(vclaim)
                    known = i_new if i_new is not None else i_v
                    if known is not None and adapter is not None:
                        other_pair = pair_v if i_new is not None else pair_new
                        if other_pair is not None:
                            w, snd = other_pair
                            want = adapter.note_to_midi(w) + known
                            if adapter.note_to_midi(snd) != want:
                                conflicts.append({"validated_id": v.get("knowledge_id"),
                                                  "kind": "transposition",
                                                  "reason": f"transposition claim disagrees with validated unit {v.get('knowledge_id')}: written {w} sounds {snd}, but interval {known} semitones requires a different sounding note"})
                    elif pair_new is not None and pair_v is not None:
                        if pair_new[0] == pair_v[0] and pair_new[1] != pair_v[1]:
                            conflicts.append({"validated_id": v.get("knowledge_id"),
                                              "kind": "transposition",
                                              "reason": f"transposition claim disagrees with validated unit {v.get('knowledge_id')}: written {pair_new[0]} sounds {pair_new[1]} vs {pair_v[1]}"})
            continue
        # --- mechanical: range-vs-range. Same instrument, different stated
        # span or top note.
        if new_struct["kind"] == "range" and v_struct["kind"] == "range":
            shared = set(new_struct["subjects"]) & set(v_struct["subjects"])
            if shared:
                if (new_struct["span"] and v_struct["span"]
                        and new_struct["span"] != v_struct["span"]):
                    conflicts.append({"validated_id": v.get("knowledge_id"),
                                      "kind": "range",
                                      "reason": f"range span for {sorted(shared)} disagrees: new claim states {new_struct['span']}, validated unit {v.get('knowledge_id')} states {v_struct['span']}"})
                elif (new_struct["top"] and v_struct["top"]
                        and new_struct["top"] != v_struct["top"]):
                    conflicts.append({"validated_id": v.get("knowledge_id"),
                                      "kind": "range",
                                      "reason": f"range top note for {sorted(shared)} disagrees: new claim states {new_struct['top']}, validated unit {v.get('knowledge_id')} states {v_struct['top']}"})
            continue
        # --- mechanical: template (same template name, different assignment).
        # Triggered by the parsed template NAME, not by the word "template".
        if new_struct["kind"] == "template" and v_struct["kind"] == "template":
            if adapter is None:
                continue
            shared = set(new_struct["subjects"]) & set(v_struct["subjects"])
            for tpl_name in shared:
                tpl = adapter.TEMPLATES[tpl_name]
                want = {k: sorted(s) for k, s in tpl.items() if k != "crescendo"}
                for t in (v.get("tests") or []):
                    exp = t.get("expected")
                    if isinstance(exp, dict) and exp != want:
                        conflicts.append({"validated_id": v.get("knowledge_id"),
                                          "kind": "template",
                                          "reason": f"validated unit {v.get('knowledge_id')} stores a template assignment that differs from the current {tpl_name} table"})
            continue
        # --- fact overlap: only for claims outside the mechanical families,
        # and only with a shared distinctive anchor + a differing value.
        # A claim that parsed to a mechanical family is judged by that
        # family's branch above, never by word overlap — this is what
        # stopped the R5 false positives, structurally rather than by
        # extending a stopword list. (The "reduction" family has no
        # structured parser yet, so its old word-level skip is kept.)
        # R7-B: additionally the two claims must be near-duplicate
        # restatements of the same proposition (content-token Jaccard >=
        # OVERLAP_MIN_JACCARD, 0.8): siblings sharing domain vocabulary
        # (Velmora instruments, weave rules, Rill vs Tarn) score at most
        # 0.727 and must not fire; the genuine positives on record score
        # 1.0. See _content_jaccard.
        if (new_struct["kind"] in families or v_struct["kind"] in families
                or "reduction" in claim_low or "reduction" in vlow):
            continue
        shared = _content_tokens(claim) & _content_tokens(vclaim)
        anchors = {t for t in shared if len(t) >= 5 and t not in generic_words}
        if len(shared) >= 4 and anchors:
            jac = _content_jaccard(claim, vclaim)
            if jac < OVERLAP_MIN_JACCARD:
                continue
            notes_diff = _notes_in(claim) != _notes_in(vclaim) and (_notes_in(claim) or _notes_in(vclaim))
            nums_diff = _numbers_in(claim) != _numbers_in(vclaim) and (_numbers_in(claim) or _numbers_in(vclaim))
            neg_new = bool(_NEGATIONS & set(re.findall(r"[a-z]+", claim_low)))
            neg_v = bool(_NEGATIONS & set(re.findall(r"[a-z]+", vlow)))
            if (notes_diff or nums_diff) or (neg_new != neg_v):
                conflicts.append({"validated_id": v.get("knowledge_id"),
                                  "kind": "fact-overlap",
                                  "reason": f"claim overlaps validated unit {v.get('knowledge_id')} on anchor {sorted(anchors)[:4]} (content Jaccard {jac:.2f}) but differs in notes/numbers/negation: {claim[:90]} vs {vclaim[:90]}"})
    # de-duplicate by (validated_id, kind)
    seen, out = set(), []
    for c in conflicts:
        k = (c["validated_id"], c["kind"])
        if k not in seen:
            seen.add(k)
            out.append(c)
    return out

# ---------------------------------------------------------------- admission
def _test_refers_to_passed(t, unit_kid, passed):
    """A test id traces to a passed step. Legacy markers 'practice' /
    'sandbox-run' mean the unit's own practice step."""
    if t in ("practice", "sandbox-run"):
        return unit_kid in passed
    if isinstance(t, str) and t.startswith("practice:"):
        return t.split(":", 1)[1] in passed
    return t in passed

def check_admission(unit, validated_units, passed, adapter=None, seed_index=None,
                    evidence_verdicts=None):
    """Per-type admission gate for promotion. Returns
    (ok, problems, notes, claim_type). `passed` maps knowledge_id -> passed
    step record. Never returns ok=True for AUDITORY.

    R7-B: `evidence_verdicts` carries kind-tagged verdicts from a real
    evidence verifier (see core/evidence.py). It is honoured ONLY when the
    unit explicitly opts into the single-authoritative-norm path
    (unit["evidence_path"] == "single-authoritative-norm"): then the FACT
    "passed test OR >=2 independent sources" requirement is replaced by
    that path's gate (faithfulness + normative-ground-truth factuality +
    derivation/application + no unresolved conflict). Without the opt-in,
    or without verdicts, the old rule applies unchanged; a single-source
    FACT with no verdicts is refused, never silently promoted."""
    problems, notes = [], []
    ctype = infer_claim_type(unit)
    if ctype is None:
        problems.append("claim_type missing and cannot be inferred from verification_kind/tests; classify the unit before promotion")
        return False, problems, notes, None
    if ctype == "AUDITORY":
        problems.append("AUDITORY claims can never be VALIDATED: no listening capability exists in this system; keep CANDIDATE with the auditory-unverified marker")
        return False, problems, notes, ctype
    conflicts = detect_conflicts(unit, validated_units, adapter)
    if conflicts:
        problems.append("conflict with VALIDATED unit(s): " + "; ".join(c["reason"][:160] for c in conflicts))
    evs = effective_evidence(unit, seed_index)
    single_source_path = (unit.get("evidence_path") == "single-authoritative-norm")
    single_source_ok = False
    if ctype == "FACT" and single_source_path:
        if evidence_verdicts is None:
            problems.append("single-authoritative-norm path requires kind-tagged "
                            "evidence verdicts from a real verifier; none supplied "
                            "(run the evidence verifier first — faithful quotation "
                            "alone never promotes)")
        else:
            try:
                import sys as _sys
                from pathlib import Path as _Path
                _base = str(_Path(__file__).resolve().parents[1])
                if _base not in _sys.path:
                    _sys.path.insert(0, _base)
                from core import evidence as _ev
                _ok, _probs, _notes, _rec = _ev.check_single_source_path(
                    unit, evidence_verdicts, seed_index)
                notes += [f"single-authoritative-norm: {n}" for n in _notes]
                if _ok:
                    single_source_ok = True
                    notes.append(f"single-authoritative-norm path passes "
                                 f"(kinds used: {_rec['kinds_used']}, "
                                 f"derivation: {_rec['derivation_method']})")
                else:
                    problems += [f"single-authoritative-norm: {p}" for p in _probs]
            except ImportError as e:
                problems.append(f"single-authoritative-norm path unavailable: "
                                f"core.evidence cannot be imported ({e}); refusing")
    if ctype == "FACT":
        if not evs:
            problems.append("FACT needs >=1 evidence record with source + locator + retrieved_at; none found")
        else:
            for e in evs:
                if not e.get("source"):
                    problems.append("evidence record without a source")
                if not e.get("locator"):
                    problems.append(f"evidence {e.get('source')} has no locator (page / timestamp / cue)")
                if not e.get("retrieved_at"):
                    problems.append(f"evidence {e.get('source')} has no retrieval date")
                if e.get("tier") is None:
                    if (e.get("tier_basis") or "").startswith("legacy"):
                        notes.append(f"evidence {e.get('source')}: tier unclassified (legacy seed, noted not upgraded)")
                    else:
                        problems.append(f"evidence {e.get('source')} has no recorded tier")
            for eid in list(unit.get("evidence_ids") or []) + list(unit.get("source_lineage") or []):
                if isinstance(eid, str) and eid.startswith("seed-") and seed_index is not None and eid not in seed_index:
                    problems.append(f"evidence not re-checkable: missing seed record {eid}")
        has_test = bool(unit.get("test_ids")) and any(
            _test_refers_to_passed(t, unit.get("knowledge_id"), passed)
            for t in (unit.get("test_ids") or []))
        if not has_test and independent_source_count(evs) < 2 and not single_source_ok:
            # R8-B: when the unit is relying on the test route, a
            # dangling test_id (named, but with no passed step behind
            # it) is dead evidence — name it, so the refusal says which
            # link is broken instead of only repeating the source-count
            # rule. Diagnostic only: the admission decision is unchanged.
            # (A unit that promotes via >=2 independent sources may
            # legitimately carry an unpassed test_id — R4 4.2 — so this
            # fires only when the test route is load-bearing.)
            if unit.get("test_ids"):
                dangling = [t for t in (unit.get("test_ids") or [])
                            if not _test_refers_to_passed(
                                t, unit.get("knowledge_id"), passed)]
                if dangling:
                    problems.append("test_ids name no passed step: "
                                    + ", ".join(dangling))
            problems.append("FACT without a passed test needs >=2 independent sources; found "
                            f"{independent_source_count(evs)} (reprints collapse to one lineage)")
        if len(evs) >= 2 and independent_source_count(evs) < len(evs):
            reps = find_reprints(evs)
            notes.append(f"evidence contains reprints sharing one lineage: {list(reps)}; counted once")
    if ctype in ("THEORY", "METHOD"):
        if not unit.get("test_ids"):
            problems.append(f"{ctype} needs >=1 test_id tracing to a passed step; none found")
        else:
            missing = [t for t in unit["test_ids"]
                       if not _test_refers_to_passed(t, unit.get("knowledge_id"), passed)]
            if missing:
                problems.append(f"test_ids with no passed step: {missing}")
        if not unit.get("tests"):
            problems.append(f"{ctype} needs bound tests (input/expected/actual) to re-derive; none stored")
        elif adapter is not None and hasattr(adapter, "verify_test_evidence"):
            ok, vproblems = adapter.verify_test_evidence(unit)
            if not ok:
                problems += [f"bound test does not re-derive: {p}" for p in vproblems]
        elif adapter is not None:
            problems.append("domain adapter has no test verifier")
    if ctype == "METHOD":
        # a method must have been performed at least once: a bound test whose
        # actual result came from a passed practice step
        performed = any(
            _test_refers_to_passed(t, unit.get("knowledge_id"), passed)
            for t in (unit.get("test_ids") or []))
        if not performed:
            problems.append("METHOD was never performed: no test_id traces to a passed practice step")
    return (not problems), problems, notes, ctype

# ---------------------------------------------------------------- counterexamples
def record_counterexample(units, knowledge_id, note):
    """Mark a failed practice against the claim it tested. Returns
    (found, contested): contested=True when a VALIDATED unit is now flagged."""
    for u in units:
        if u.get("knowledge_id") == knowledge_id:
            ces = u.setdefault("counterexamples", [])
            if note not in ces:
                ces.append(note)
            contested = False
            if u.get("zone") == "VALIDATED":
                u["contested"] = True
                contested = True
            return True, contested
    return False, False

# ---------------------------------------------------------------- cost gate
FREE_OPERATIONS = {"local-step", "local-ingest", "local-search",
                   "free-web-search", "free-web-fetch", "checkpoint", "ledger",
                   "audit", "regress", "report", "expand", "enqueue"}
POTENTIALLY_CHARGED_OPERATIONS = {"model-call", "paid-search", "paid-api",
                                  "external-paid", "paid-ingest"}

def check_cost_gate(contract, cost_class):
    """Unknown-cost safety: when the cost is not known to be free, an
    operation is refused unless the frozen contract carries a cost budget
    (cost_limit > 0). Returns (ok, reason)."""
    if cost_class in (None, "", "free"):
        return True, "free operation"
    if cost_class in POTENTIALLY_CHARGED_OPERATIONS or cost_class == "potential-charge":
        limit = (contract or {}).get("cost_limit")
        if limit in (None, 0):
            return False, (f"cost gate refused: operation class {cost_class!r} may incur metered cost "
                           f"but the contract cost_limit is {limit} (UNKNOWN cost is not free cost)")
        return True, f"allowed under contract cost_limit {limit}; real cost remains UNKNOWN"
    return False, f"unknown cost class {cost_class!r}: refused (not on the free whitelist)"

# ---------------------------------------------------------------- scope guard
def scoped_target_ok(run_id, domain_id, kind, ref):
    """Task-scope isolation: a run may only touch its own run directory and
    its own domain's knowledge. Anything else is refused, never rewritten."""
    if kind == "run-file":
        parts = str(ref).split("/")
        if len(parts) >= 2 and parts[0] == "runs" and parts[1] == run_id:
            return True, "in-scope run file"
        return False, f"scope refused: {ref!r} is outside run {run_id}"
    if kind == "domain-file":
        parts = str(ref).split("/")
        if len(parts) >= 2 and parts[0] == "domains" and parts[1] == domain_id:
            return True, "in-scope domain file"
        return False, f"scope refused: {ref!r} is outside domain {domain_id}"
    if kind == "domain-commit":
        if ref == domain_id:
            return True, "domain matches contract"
        return False, f"scope refused: unit claims domain {ref!r}, contract domain is {domain_id!r}"
    return False, f"unknown scope kind {kind!r}"

# ---------------------------------------------------------------- deadline-aware subprocess
def run_tool(cmd, timeout_s, label, cwd=None):
    """Run a subprocess with a hard deadline. On timeout the whole process
    group is killed (start_new_session + killpg) so no orphan keeps running.
    Returns {returncode, stdout, stderr, status, wall_s} with status in
    OK | TIMEOUT | ERROR. Never raises for a timeout: the caller classifies."""
    import subprocess, time as _time
    t0 = _time.perf_counter()
    proc = None
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True,
                                cwd=cwd, start_new_session=True)
        out, err = proc.communicate(timeout=timeout_s)
        return {"returncode": proc.returncode, "stdout": out or "",
                "stderr": err or "", "status": "OK" if proc.returncode == 0 else "ERROR",
                "wall_s": round(_time.perf_counter() - t0, 2), "label": label}
    except subprocess.TimeoutExpired:
        # Kill the whole process group (start_new_session put the child in
        # its own group): a bare child kill would orphan grandchildren.
        import os, signal
        try:
            if proc is not None:
                os.killpg(proc.pid, signal.SIGKILL)
        except Exception:
            pass
        try:
            out, err = proc.communicate(timeout=5)
        except Exception:
            out, err = "", ""
        return {"returncode": None, "stdout": out or "", "stderr": err or "",
                "status": "TIMEOUT", "wall_s": round(_time.perf_counter() - t0, 2),
                "label": label, "timeout_s": timeout_s}
