"""AutoLearn Pro core — evidence kinds and the single-authoritative-norm
promotion path (Round 7, group B, 2026-12-08).

Why this module exists (R6 lesson): the R4 admission gate knows only one
shape of truth — a passed bound test, or >= 2 independent sources. That
shape is right for open-world empirical facts (a Rimsky claim, a web
source), but it structurally blocks a whole class of legitimate knowledge:
claims whose ONLY truth-maker is a single authoritative normative document
that DEFINES the system they describe. The Velmora system (R6) is the
proof: 12 units, one seed document, zero promotions — not because any unit
was wrong (the C-group answers built from them scored 100.0), but because
a second independent source cannot exist for a fictional system defined by
one document. "Find a second source" is not a verification step there; it
is a category error.

This module separates FOUR kinds of evidence, which the R4 gate conflated
into "source count / test id":

  faithfulness  规范原文忠实度 — the claim says what the normative source
                says at the recorded locator (verbatim, close paraphrase,
                or a derivation the source itself states). Checked against
                the source text at the locator, never against the claim.
  factuality    事实真实性 — the claim is true. Open world: independent
                sources or a bound test. Closed system: the normative
                source IS the ground truth (the system is defined by it);
                factuality is then established by faithfulness + internal
                consistency + an independent re-derivation, and the record
                must say so explicitly (method "normative-ground-truth").
                It is never established by re-stating the claim.
  derivation    逻辑推导 — the claim follows from stated premises by a
                computation that can be re-executed from premises that do
                NOT include the claim's own numbers (re-derive the
                interval from the naming rule, not by copying Table 1;
                recompute the chord tones from the interval set, not by
                copying the example). Premises, route and result are
                recorded so a reviewer can redo it.
  application   实际应用验证 — the claim works when performed: a passed
                practice step (test_id tracing to a passed step). This is
                the only kind that proves a METHOD was ever performed, and
                no promotion path waives it for METHOD claims.

A record of one kind NEVER substitutes for another: a faithful quote does
not prove truth, a correct derivation does not prove the premises were
faithfully read, and a passed practice does not prove the claim's wording
matches the source. Each kind has its own required fields (KIND_FIELDS)
and its own check; the promotion gate in check_single_source_path()
requires the combination the path demands and refuses anything else.

The single-authoritative-norm path (eligibility, all required):
  1. The unit opts in explicitly (evidence_path ==
     "single-authoritative-norm"). Nothing takes this path by default.
  2. Exactly ONE independent lineage, tier 1 (the defining document is a
     primary text), with source + locator + retrieved_at recorded.
  3. faithfulness verdict PASS (quoted source text on file).
  4. factuality verdict PASS with method "normative-ground-truth" (or the
     ordinary "independent-sources" / "bound-test", which would already
     satisfy the old gate).
  5. derivation PASS or application PASS — at least one check beyond
     faithful quotation. Axioms (claims that ARE the derivation root, or
     definitions with no derivation root in the source) use derivation
     method "consequence-check" (derive consequences from the claim and
     compare with the source) or "independent-restatement" (the same
     proposition in a second, independently-worded passage of the same
     source); the method is recorded, never hidden.
  6. No unresolved conflict touches the unit. An internal inconsistency
     in the source (Tarn +14 vs Ex. 8 +13) FAILS the gate even when the
     rule statement alone is faithfully quoted.

What this path is NOT: it is not a general second-source waiver. It
applies only where the source is the DEFINING authority for the claims
(a closed rule system, a normative specification). Open-world empirical
facts still need the old gate. A unit that takes this path carries the
path name in its promotion record, so the weaker source count stays
visible forever.

Unresolved conflicts: register_unresolved_conflict() records a conflict
with status UNRESOLVED; resolve_conflict() REFUSES to mark one resolved
without a structured basis (kind + checkable reference) and an impact
statement. "The rule looks more likely" is not a basis. A basis is: an
author errata, a second authoritative source, or a derivation both sides
agree on.

This module is pure (no filesystem access) so it is unit-testable in
isolation, like bin/immunity.py.
"""
import re

EVIDENCE_KINDS = ("faithfulness", "factuality", "derivation", "application")

KIND_LABELS = {
    "faithfulness": "规范原文忠实度",
    "factuality": "事实真实性",
    "derivation": "逻辑推导",
    "application": "实际应用验证",
}

# Required fields per kind. "detail" is free-form structured evidence
# (quoted text, recomputation, practice outcome); the per-kind fields
# below are what a reviewer needs to redo the check.
KIND_FIELDS = {
    "faithfulness": ("quoted_text", "match_kind"),
    "factuality": ("method",),
    "derivation": ("premises", "rederived_by", "result"),
    "application": ("practice_step_id", "outcome"),
}

MATCH_KINDS = ("verbatim", "paraphrase", "derived", "restatement")
FACTUALITY_METHODS = ("independent-sources", "bound-test",
                      "normative-ground-truth")
REDERIVED_BY = ("code", "manual-independent")
DERIVATION_RESULTS = ("match", "mismatch")

SINGLE_SOURCE_PATH = "single-authoritative-norm"


def validate_evidence_record(ev):
    """Validate one evidence record against its kind's required fields.
    Returns (ok, problems). A record without a kind, or with a kind
    outside EVIDENCE_KINDS, is invalid — kinds are never inferred."""
    problems = []
    if not isinstance(ev, dict):
        return False, ["evidence record is not a dict"]
    kind = ev.get("kind")
    if kind is None:
        problems.append("evidence record has no kind (faithfulness / "
                        "factuality / derivation / application)")
        return False, problems
    if kind not in EVIDENCE_KINDS:
        problems.append(f"unknown evidence kind {kind!r}")
        return False, problems
    if not ev.get("source"):
        problems.append(f"{kind} evidence record has no source")
    if kind == "faithfulness":
        if not ev.get("quoted_text"):
            problems.append("faithfulness evidence needs quoted_text "
                            "(the source passage the claim matches)")
        mk = ev.get("match_kind")
        if mk not in MATCH_KINDS:
            problems.append(f"faithfulness match_kind must be one of "
                            f"{MATCH_KINDS}, got {mk!r}")
        if not ev.get("locator"):
            problems.append("faithfulness evidence needs a locator")
    if kind == "factuality":
        if ev.get("method") not in FACTUALITY_METHODS:
            problems.append(f"factuality method must be one of "
                            f"{FACTUALITY_METHODS}, got {ev.get('method')!r}")
    if kind == "derivation":
        if not ev.get("premises"):
            problems.append("derivation evidence needs premises "
                            "(locators / ids the derivation starts from)")
        if ev.get("rederived_by") not in REDERIVED_BY:
            problems.append(f"derivation rederived_by must be one of "
                            f"{REDERIVED_BY}, got {ev.get('rederived_by')!r}")
        if ev.get("result") not in DERIVATION_RESULTS:
            problems.append(f"derivation result must be one of "
                            f"{DERIVATION_RESULTS}, got {ev.get('result')!r}")
    if kind == "application":
        if not ev.get("practice_step_id"):
            problems.append("application evidence needs practice_step_id")
        if ev.get("outcome") != "PASS":
            problems.append("application evidence outcome must be PASS "
                            f"(got {ev.get('outcome')!r})")
    return (not problems), problems


def evidence_kinds(evidence):
    """{kind: [records]} for the unit's structured evidence records."""
    out = {k: [] for k in EVIDENCE_KINDS}
    for ev in evidence or []:
        if isinstance(ev, dict) and ev.get("kind") in EVIDENCE_KINDS:
            out[ev["kind"]].append(ev)
    return out


# ------------------------------------------------------------------ note math
_NOTE_BASE = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_NOTE_RE = re.compile(r"^([A-G])([#b]?)(-?\d+)$")
_SHARP_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def note_to_midi(note):
    """Note name (e.g. 'F#5', 'Bb3', 'C4') -> MIDI number (C4 = 60).
    Returns None for anything that does not parse. Domain-independent
    notation math, shared by derivation checks."""
    m = _NOTE_RE.match((note or "").strip())
    if not m:
        return None
    letter, acc, octave = m.group(1), m.group(2), int(m.group(3))
    v = _NOTE_BASE[letter] + (1 if acc == "#" else -1 if acc == "b" else 0)
    return (octave + 1) * 12 + v


def midi_to_note(midi):
    """MIDI number -> sharp-spelled note name (C4 = 60 -> 'C4')."""
    if not isinstance(midi, int):
        return None
    return _SHARP_NAMES[midi % 12] + str(midi // 12 - 1)


# ------------------------------------------------------- single-source gate
def check_single_source_path(unit, verdicts, seed_index=None):
    """Gate for the single-authoritative-norm promotion path. `verdicts`
    is the verifier's per-kind output (produced by real checks against the
    source text — this function judges the verdicts, it does not perform
    them):

      {"faithfulness": {"status": "pass"|"fail", "evidence": {...}},
       "factuality":   {"status": "pass"|"fail",
                        "method": "normative-ground-truth"|...},
       "derivation":   {"status": "pass"|"fail"|"missing",
                        "method": "rederive-from-root"|"consequence-check"|
                                  "independent-restatement"|..., "evidence": {...}},
       "application":  {"status": "pass"|"fail"|"missing", ...},
       "conflict":     {"status": "clean"|"unresolved", "detail": ...}}

    Returns (ok, problems, notes, record). The record names the path and
    the kinds used, so the promotion stays auditable. Never returns ok for
    AUDITORY, METHOD (a method must have been performed, which this path
    does not waive — METHOD keeps its own gate), or THEORY (bound tests
    re-deriving are its own gate). Only FACT may take this path.
    """
    problems, notes = [], []
    ctype = (unit or {}).get("claim_type")
    if ctype != "FACT":
        problems.append(
            f"single-authoritative-norm path is FACT-only; this unit is "
            f"{ctype or 'untyped'} (METHOD needs a performed practice, "
            f"THEORY needs bound tests re-deriving, AUDITORY never promotes)")
        return False, problems, notes, None
    if (unit or {}).get("evidence_path") != SINGLE_SOURCE_PATH:
        problems.append("unit does not opt into the single-authoritative-"
                        "norm path (evidence_path field missing)")
        return False, problems, notes, None
    verdicts = verdicts or {}
    # --- the single source must be one lineage, tier 1.
    evs = [e for e in ((unit or {}).get("evidence") or [])
           if isinstance(e, dict)]
    for ev in evs:
        ok, vproblems = validate_evidence_record(ev)
        if not ok:
            problems += [f"invalid evidence record: {p}" for p in vproblems]
    kinds = evidence_kinds(evs)
    if not any(kinds.values()):
        problems.append("no kind-tagged evidence records on the unit; "
                        "the single-source path needs faithfulness / "
                        "factuality / derivation / application records")
    # Lineage count uses immunity's rule (reprints collapse); import lazily
    # so this module stays importable without the bin/ package.
    # Tier is judged PER LINEAGE: a legacy seed id and a structured record
    # describing the same source work (same lineage key) are one source,
    # and the structured record supplies its tier — a tier-None legacy
    # shadow of the same work must not turn the set {1} into {1, None}
    # and fail the gate (Velmora: seed-velmora appears both as a legacy
    # evidence id and as the structured tier-1 record).
    try:
        import sys
        from pathlib import Path as _P
        from core.ioutil import BASE as _BASE
        _bin = str(_BASE / "bin")
        if _bin not in sys.path:
            sys.path.insert(0, _bin)
        import immunity as _imm
        eff = _imm.effective_evidence(unit, seed_index)
        by_lineage = {}
        for e in eff:
            by_lineage.setdefault(_imm.lineage_key(e), []).append(e)
        real_keys = [k for k in by_lineage
                     if k not in ("src:", "title:", "url:")]
        n_ind = len(real_keys)
        tier_sets = {}
        for k in real_keys:
            tier_sets[k] = {r.get("tier") for r in by_lineage[k]
                            if r.get("tier") is not None}
    except Exception as e:  # fail closed: cannot verify the source, refuse
        problems.append(f"cannot verify single-source lineage ({e}); "
                        f"refusing promotion")
        return False, problems, notes, None
    if n_ind != 1:
        problems.append(f"single-authoritative-norm path needs exactly 1 "
                        f"independent source lineage; found {n_ind}")
    elif list(tier_sets.values())[0] != {1}:
        problems.append(f"the single source must be tier 1 (the defining "
                        f"primary text); tiers found: "
                        f"{sorted(tier_sets[real_keys[0]])}")
    # --- per-kind verdicts.
    fth = verdicts.get("faithfulness") or {}
    if fth.get("status") != "pass":
        problems.append("faithfulness verdict is not PASS: the claim's "
                        "wording was not verified against the normative "
                        "source at its locator "
                        f"(detail: {fth.get('detail', 'none')})")
    fac = verdicts.get("factuality") or {}
    if fac.get("status") != "pass":
        problems.append("factuality verdict is not PASS "
                        f"(detail: {fac.get('detail', 'none')})")
    elif fac.get("method") not in FACTUALITY_METHODS:
        problems.append(f"factuality method {fac.get('method')!r} is not a "
                        f"recognised method {FACTUALITY_METHODS}")
    else:
        notes.append(f"factuality established by {fac['method']}")
    der = verdicts.get("derivation") or {}
    app = verdicts.get("application") or {}
    der_ok = der.get("status") == "pass"
    app_ok = app.get("status") == "pass"
    if not (der_ok or app_ok):
        problems.append("neither derivation nor application evidence "
                        "passes: faithful quotation alone never promotes "
                        "(derivation: "
                        f"{der.get('status', 'missing')} — {der.get('detail', '')}; "
                        f"application: {app.get('status', 'missing')} — {app.get('detail', '')})")
    elif der_ok:
        notes.append(f"derivation passes via {der.get('method', 'unstated')}")
    if app_ok:
        notes.append("application passes (performed practice)")
    # --- conflicts: an unresolved conflict touching the unit refuses,
    # even when every other kind passes (Tarn).
    cfl = verdicts.get("conflict") or {}
    if cfl.get("status") == "unresolved":
        problems.append("unresolved conflict touches this unit: "
                        f"{cfl.get('detail', 'no detail recorded')} — "
                        f"the unit stays CANDIDATE until the conflict is "
                        f"resolved with a recorded basis")
    elif cfl.get("status") not in ("clean", None):
        problems.append(f"conflict verdict status {cfl.get('status')!r} "
                        f"is not recognised (expected clean / unresolved)")
    ok = not problems
    record = None
    if ok:
        record = {
            "path": SINGLE_SOURCE_PATH,
            "kinds_used": [k for k in EVIDENCE_KINDS
                           if (verdicts.get(k) or {}).get("status") == "pass"],
            "derivation_method": der.get("method") if der_ok else None,
            "factuality_method": fac.get("method"),
            "source_lineages": n_ind,
            "source_tier": 1,
        }
    return ok, problems, notes, record


# ------------------------------------------------------- conflict register
CONFLICT_REQUIRED = ("conflict_id", "domain_id", "knowledge_ids",
                     "rule_text", "example_text", "arithmetic", "impact")


def register_unresolved_conflict(register, conflict):
    """Append an UNRESOLVED conflict to a register (a plain list of dicts).
    Returns (ok, problems). The conflict must carry both sides verbatim
    (rule_text, example_text), the arithmetic that shows the disagreement,
    and the impact of leaving it unresolved. Nothing here decides which
    side is right."""
    problems = []
    if not isinstance(conflict, dict):
        return False, ["conflict is not a dict"]
    for f in CONFLICT_REQUIRED:
        if not conflict.get(f):
            problems.append(f"conflict record missing required field {f!r}")
    if problems:
        return False, problems
    if not isinstance(register, list):
        return False, ["conflict register must be a list"]
    rec = dict(conflict)
    rec["status"] = "UNRESOLVED"
    rec["resolution_basis"] = None
    rec["resolved_by"] = None
    register.append(rec)
    return True, []


RESOLUTION_BASIS_KINDS = ("author-errata", "second-authoritative-source",
                          "agreed-derivation")


def resolve_conflict(register, conflict_id, basis, impact, resolved_by):
    """Mark a conflict RESOLVED. REFUSES unless the basis is a structured
    record {"kind": one of RESOLUTION_BASIS_KINDS, "reference": <where the
    basis can be checked>} plus a non-empty impact statement. "The rule
    looks more likely" is not a basis — it is a guess wearing a basis's
    clothes, and this function rejects it by shape, not by judgment.
    Returns (ok, problems)."""
    problems = []
    if not isinstance(basis, dict) or basis.get("kind") not in RESOLUTION_BASIS_KINDS:
        problems.append("cannot resolve a conflict without a structured "
                        "basis: kind must be one of "
                        f"{RESOLUTION_BASIS_KINDS} (author errata, second "
                        f"authoritative source, or agreed derivation) — "
                        f"got {basis!r}; 'looks more likely' is not a basis")
        return False, problems
    if not (basis.get("reference") or "").strip():
        problems.append("resolution basis needs a checkable reference "
                        "(errata location, second source locator, or the "
                        "derivation both sides agree on)")
        return False, problems
    if not (impact or "").strip():
        problems.append("cannot resolve a conflict without an impact "
                        "statement (what changes if this side is wrong)")
        return False, problems
    for rec in register or []:
        if rec.get("conflict_id") == conflict_id:
            if rec.get("status") == "RESOLVED":
                return False, [f"conflict {conflict_id} is already resolved"]
            rec["status"] = "RESOLVED"
            rec["resolution_basis"] = basis
            rec["resolution_impact"] = impact
            rec["resolved_by"] = resolved_by
            return True, []
    return False, [f"conflict {conflict_id} not found in register"]


# ------------------------------------------------- R8-B evidence transfer
# Evidence-transfer rules (Round 8, group B, 2026-12-08). The R7 gap:
# a practice PASS created a separate VALIDATED test-evidence row
# (k-x::fact-check) while the original CANDIDATE unit kept test_ids [],
# so the intuitive path "record CANDIDATE -> fact_check -> promote"
# dead-ended; and nothing in code said whether the practice row's
# VALIDATED zone meant anything for the original. These rules are the
# written answer, enforced by the functions below and by the executor's
# link-back (bin/autolearn.py cmd_step, R8-B item 1). The same rules are
# in r8-work/group-b/EVIDENCE-TRANSFER-RULES.md.
#
#   R1  A practice row's zone is evidence about the TEST, never about
#       the original claim. A ::fact-check / ::<task> row being
#       VALIDATED never flips, implies, or inherits VALIDATED to the
#       original unit. The original changes zone only through an
#       explicit `promote` that passes the full admission gate.
#   R2  A passed step counts as evidence FOR a unit only when the step
#       tested THAT unit: the step item's knowledge_id equals the
#       unit's knowledge_id, or equals the unit's derived_from (a
#       namespaced test-evidence row derives from the unit it tested).
#       A test_id naming another unit's step never counts, even when
#       the step passed.
#   R3  Linking is not promoting. The executor's link-back appends
#       "practice:<step id>" to the original's test_ids (and copies the
#       bound test, re-keyed to the original) after a PASS — that makes
#       the evidence traceable. The original stays CANDIDATE until
#       promote; a linked but unpromoted unit is TESTED, not VALIDATED.
#   R4  A failed or missing step transfers nothing. A test_id with no
#       passed step is dead evidence: admission refuses it, audit flags
#       it, and no promotion may be built on it.
#   R5  No unconditional inheritance. There is no code path that copies
#       a zone, a claim_type, or a validation_status from a practice
#       row to its original; any such copy would be a bug, and
#       tests/test_r8b.py asserts the negative cases.
EVIDENCE_TRANSFER_RULES = (
    "R1 practice-row VALIDATED never implies original VALIDATED; "
    "only an explicit promote passing the full admission gate changes "
    "the original's zone. "
    "R2 a passed step counts for a unit only when the step tested that "
    "unit (item knowledge_id == unit knowledge_id, or == derived_from). "
    "R3 linking test_ids is not promoting: a linked unit stays "
    "CANDIDATE until promoted. "
    "R4 a failed/missing step transfers nothing; a dangling test_id "
    "refuses admission and is flagged by audit. "
    "R5 no unconditional inheritance: no code path copies zone / "
    "claim_type / validation_status from a practice row to its original."
)


def test_link_is_bound_to(unit, test_id, passed):
    """True iff test_id traces to a passed step that tested THIS unit
    (rule R2). `passed` is the {knowledge_id: step record} index from
    _passed_step_index (bin/autolearn.py): keys are the practice item's
    knowledge_id. Legacy markers "practice" / "sandbox-run" refer to
    the unit's own step. A "practice:<kid>" id is bound to this unit
    only when kid == unit knowledge_id or kid == unit derived_from."""
    if not isinstance(unit, dict):
        return False
    if test_id in ("practice", "sandbox-run"):
        return unit.get("knowledge_id") in (passed or {})
    if isinstance(test_id, str) and test_id.startswith("practice:"):
        kid = test_id.split(":", 1)[1]
        if kid not in (passed or {}):
            return False
        return kid in (unit.get("knowledge_id"), unit.get("derived_from"))
    return test_id in (passed or {})


def practice_evidence_may_support(original, practice_unit, passed):
    """Whether practice_unit's passed step may count as evidence FOR the
    original unit (rules R1/R2/R5). Returns (may, reason).
    May is True only when: the practice row derives from the original
    (derived_from == original id) or IS the original; AND its test_ids
    name a step that passed AND tested the original. The practice row
    being VALIDATED is never sufficient on its own — that is the
    no-unconditional-inheritance rule, and this function says so
    explicitly when it refuses."""
    if not isinstance(original, dict) or not isinstance(practice_unit, dict):
        return False, "not unit dicts"
    oid = original.get("knowledge_id")
    if practice_unit.get("knowledge_id") != oid \
            and practice_unit.get("derived_from") != oid:
        return False, (f"practice row {practice_unit.get('knowledge_id')!r} "
                       f"does not derive from original {oid!r}: a practice "
                       f"row's evidence never transfers to an unrelated unit")
    tids = practice_unit.get("test_ids") or []
    bound = [t for t in tids if test_link_is_bound_to(original, t, passed)]
    if not bound:
        return False, (f"no test_id of practice row "
                       f"{practice_unit.get('knowledge_id')!r} traces to a "
                       f"passed step that tested original {oid!r} "
                       f"(test_ids: {tids})")
    return True, (f"passed step(s) {bound} tested original {oid!r}; this "
                  f"supports the original's admission case only — the "
                  f"original still needs an explicit promote (R1/R3)")
