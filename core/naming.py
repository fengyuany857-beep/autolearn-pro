"""AutoLearn Pro core — knowledge-id namespacing (R5, task 4b).

Rule (fixes the R4 harp failure): a knowledge_id names ONE record from
ONE step type. A step that TESTS an already-recorded claim must not reuse
the claim's id — the commit would be judged a duplicate and the tested,
VALIDATED version would never land.

  seed_claim k-x        -> unit id k-x            (the claim record)
  fact_check k-x        -> unit id k-x::fact-check (the test-evidence record)
  practice k-x (other)  -> unit id k-x::<task_type> when k-x already exists

The step reference is NOT renamed: the unit's test_ids stay
"practice:<item knowledge_id>" (the step that passed), so audit and
promote keep resolving the passed step. Only the unit row id and the
bound tests' knowledge_id are namespaced, and a `derived_from` field
records the base id. A byte-identical re-commit of the same step type is
still a duplicate (idempotency is preserved); only a genuinely different
record for the same base id gets a new namespace.
"""

NAMESPACE_SEP = "::"


def step_label(kind, task_type=None):
    """Namespace label for a step: the task type when present (fact_check,
    chord_spelling, ...), else the step kind (practice, research, ...)."""
    return (task_type or kind or "step").replace("_", "-")


def derive_unit_id(existing_ids, base_id, label):
    """First unused id in the namespace chain:
    base -> base::label -> base::label-2 -> base::label-3 ..."""
    if base_id not in existing_ids:
        return base_id
    cand = f"{base_id}{NAMESPACE_SEP}{label}"
    if cand not in existing_ids:
        return cand
    n = 2
    while f"{cand}-{n}" in existing_ids:
        n += 1
    return f"{cand}-{n}"


def _tests_equal(a, b):
    """Bound tests equal modulo the owner back-reference: the stored row's
    tests carry knowledge_id == the row's (possibly namespaced) id, while a
    freshly built unit's tests carry knowledge_id == the base id. The
    back-reference is not record content."""
    def _norm(tests):
        return [{k: v for k, v in (t or {}).items() if k != "knowledge_id"}
                for t in (tests or [])]
    return _norm(a) == _norm(b)


def _same_record(a, b):
    """True when two unit dicts are the same record (same claim, same zone,
    same bound tests): a re-commit, not a new step-type record."""
    if a is None or b is None:
        return False
    return (a.get("claim") == b.get("claim")
            and a.get("zone") == b.get("zone")
            and _tests_equal(a.get("tests"), b.get("tests")))


def resolve_commit_id(existing_ids, existing_row, new_unit, kind, task_type=None,
                      existing_by_id=None):
    """Decide the id a step's knowledge_unit commits under.

    Returns (unit_id, namespaced: bool, reason: str).
      - no existing row with this id            -> base id, not namespaced
      - existing row, same record              -> base id (commit_knowledge
                                                  will report duplicate)
      - existing row, different record, and the step is a practice/test
        step (kind == "practice")              -> namespaced id
      - existing row, different record, other kinds -> base id (the caller
        keeps the duplicate verdict; only test steps upgrade a claim)
      - the first namespaced id already holds this exact record
        (same claim / zone / tests modulo the owner back-reference)
                                                  -> that namespaced id,
        not namespaced further (commit_knowledge will report duplicate;
        without this, a re-presented practice step chains to -2, -3, ...).
        Needs existing_by_id (id -> row); when it is not supplied the
        check is skipped.
    """
    base_id = new_unit.get("knowledge_id")
    if existing_row is None:
        return base_id, False, "no existing row"
    if _same_record(existing_row, new_unit):
        return base_id, False, "identical re-commit (duplicate)"
    if kind == "practice":
        label = step_label(kind, task_type)
        first = f"{base_id}{NAMESPACE_SEP}{label}"
        if existing_by_id:
            cand_row = existing_by_id.get(first)
            if cand_row is not None and _same_record(cand_row, new_unit):
                return first, False, ("identical re-commit of the namespaced "
                                      "record (duplicate)")
        nid = derive_unit_id(set(existing_ids), base_id, label)
        return nid, True, (f"practice step tests an already-recorded claim; "
                           f"namespaced to {nid} so the tested version lands")
    return base_id, False, "non-practice re-commit of an existing id (duplicate)"
