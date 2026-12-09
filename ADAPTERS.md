# Adapter interfaces — Model / Host / Domain (1.1.0-r10)

Three seams, three contracts. The core never hard-codes a model name,
a host tool, or a subject; each seam is a small interface a new host or
domain implements.

## 1. Model adapter — `core/model_adapter.py`

**Purpose.** The executor itself never calls a model and never fakes a
model answer. Every model call goes through one `complete(request)`; the
executor records the request and the adapter answers, defers, or refuses.

**Contract.**

```python
class ModelAdapter(ABC):
    @property
    @abstractmethod
    def label(self): ...
        # Human-readable model identity, e.g. 'driver (label from run)'
        # or 'local-table/<domain-id>'. Never a hard-coded vendor model.

    @abstractmethod
    def complete(self, request): ...
        # request: dict with at least {"operation": ...}.
        # Returns a response dict (both implementations, same shape):
        #   {"status": "answered-locally" | "deferred-to-driver" | "unsupported",
        #    "answer": <value or None>,
        #    "model": <label string>,
        #    "local": <bool>,
        #    "cost_usd_known": <float | None>,   # None = UNKNOWN, never 0-by-default
        #    "note": <human-readable>}
        # Never raises for an unsupported operation: return "unsupported".

    def capabilities(self):
        # {"label": ..., "calls_model_directly": False}
```

**Selection.** `select_model_adapter(contract, domain_adapter,
model_label=None)`:

- contract field `"model_adapter" == "local-table"` → the local table
  adapter (below);
- anything else (including absent) → `DriverModelAdapter` with the
  driver-declared label (from `model_label` argument or the contract's
  `model_label` field).

**Implementations shipped.**

| Adapter | Behaviour |
|---|---|
| `DriverModelAdapter` (default) | Represents the driving agent turn as the model. `complete()` does NOT answer: it records the request and returns `status="deferred-to-driver"`, `answer=None`. The label is whatever the driver declared on the run. Executor-side cost is zero; the driver's own model cost is UNKNOWN to this executor. |
| `LocalTableModelAdapter` (free, offline) | Answers ONLY table lookups against the domain adapter's own tables. Operations: `{"operation": "transpose", "instrument", "written_note"}` → concert pitch (MIDI + note name); `{"operation": "chord_spelling", "root", "quality"}` → sorted pitch-class set; `{"operation": "range_check", "instrument", "note"}` → `{"in_range", "range_midi", "note_midi"}`. Anything outside these operations returns `"unsupported"` — it never guesses. `cost_usd_known` is `0.0` (a genuinely free local lookup, not an estimate). |

**Adding a new model adapter.** Subclass `ModelAdapter`, implement
`label` and `complete`, return the response shape above, and register
the selection in `select_model_adapter` (or pass the instance where a
contract selects it). Rules: never raise for unsupported operations;
never return a fabricated answer; report cost as `None` unless a real
price was read; keep the model label visible in step results and
ledgers so a model change shows up as a label change (the blind retest
records the score delta under the new label).

## 2. Host capability interface — `core/hostcap.py`

**Purpose.** Say which run mode a host can actually sustain, measured
with real checks — never assumed. `probe_capabilities()` returns
per-tier `{available, detail, evidence}`; `derive_host_mode()` maps
the tiers to a mode string plus a `degraded` list; `snapshot()` is what
run reports and round records carry as `host_mode` / `degraded`.

**Tiers** (each strictly needs the ones below it to be useful):

| Tier | What it measures (real check) |
|---|---|
| `conversation` | This process runs and the workspace is writable. |
| `web_search` | A live no-key search returns hits (via `core.research_tools.web_search`, 2 attempts). 0 hits after retries = unavailable (flaky shared-egress endpoints are reported, not hidden). |
| `code_execution` | A subprocess runs and returns the expected output (`python3 -c "print(2+2)"` → `4`). |
| `persistent_run` | Slice + checkpoint survives across processes: write a probe checkpoint with `atomic_write`, read it back, verify the hash. A 10-hour uninterrupted single session is explicitly NOT claimed — on this host long runs are slice-based, and the probe records that as a degradation. |
| `multi_agent` | Dispatch tooling responds to a read-only flag (`devin-cli --help`, `codex --version`). No live dispatch is performed: dispatching would create cost / side effects and is the driver's action, not the executor's. Tooling-responsive is the honest executor-side measurement; the probe says so. |

**Known-absent extras** (mirrored into every snapshot so the mode
derivation never forgets them): `long_run:single_session_10h`,
`examiner:independent`, `audio:transcription` (all False),
`billing:live`, `scheduler:cron` (both UNKNOWN — the executor cannot
see a billing API or a cron table).

**Derived modes:** `multi-agent-slice` (multi_agent + persistent_run)
→ `persistent-slice` → `code-execution` → `web-search` →
`conversation-only`.

**Adding a tier.** Add a `_check_<name>()` function returning
`{available, detail, evidence}`, register it in `probe_capabilities()`,
and (if it is a capability a run mode depends on) teach
`derive_host_mode()` about it. A check must never have side effects
beyond its own probe (no dispatch, no purchase, no file writes outside
its scratch dir, and the scratch dir is removed afterwards).

## 3. Domain adapter — `core/domain.py`

**Purpose.** The plugin seam. The generic core loads a domain adapter
by `domain_id` and never imports any concrete adapter itself.

**Loading.** `load_adapter(domain_id)` (RC1 hardening):

1. convention: module basename = `domain_id` with `-` replaced by `_`,
   resolved to the *exact file* `adapters/<basename>.py` — first under
   the workspace `adapters/` (workspace-provided adapters are locally
   trusted code, not executable data), then under the shipped
   `adapters/` in the executor tree. There is no `sys.path`
   manipulation and no import by a user-controlled module name: the
   file is loaded via `importlib.util.spec_from_file_location` under a
   unique internal name, and symlinked adapter files are refused;
2. explicit in-memory registry (`register_adapter(domain_id,
   module_name)`, used by tests) — still resolved to a basename file
   under `adapters/`, never an arbitrary module path;
3. `generic_research` fallback — an unknown domain never crashes the
   core (the fallback is recorded in the step result, not silently
   upgraded);
4. ported-domain hint: an imported package may record
   `adapter_from_domain` in the target manifest, consulted only when
   the target has no adapter of its own AND the hint names a stock
   adapter from the fixed `STOCK_DOMAIN_ADAPTERS` table — package
   metadata can never steer loading to arbitrary code.

**Interface.** A module under `adapters/`; only `run_step` is required,
the rest are optional hooks the core probes with `getattr`:

```python
# Required:
run_step(item, contract, run_dir) -> result dict
    # Step kinds: seed_claim | practice | research | review | gap.
    # May return {"knowledge_unit": {...}} to commit one unit.
    # Result: {"outcome": "RECORDED" | "PASS" | "FAIL" | ..., "summary": str,
    #          "knowledge_unit": {...} (optional),
    #          "follow_up": {...} (optional, a remediation step)}

verify_test_evidence(unit) -> (ok, problems)
    # Re-derive each bound test from the CURRENT adapter tables.
    # A stored test_id alone never verifies a unit.

score_holdout(item, contract, run_dir, mode="C") -> score dict
    # mode A = native (no package), B = CANDIDATE package,
    # C = VALIDATED package. Same items, same code, same rubric.

# Optional hooks (core never assumes them; it probes with getattr):
claim_keywords() -> iterable of str
    # Domain vocabulary for claim-sentence extraction
    # (default: the core's generic set in research_tools).
default_seed_id() -> str | None
    # Seed a run's expansion falls back to when the contract lists
    # no seed_ids (default: None — no seed).
rebuild_test_from_step(unit, item, result) -> (tests, problems) | None
    # Rebuild bound test evidence for a legacy VALIDATED unit from one
    # passed practice step. None = "this adapter cannot rebuild".
generic_overlap_words() -> iterable of str
    # Domain vocabulary that carries no subject identity for the
    # immunity conflict check.
mechanical_families() -> iterable of str
    # Claim families this adapter owns a mechanical comparator for
    # (e.g. transposition / template / range); the immunity overlap
    # heuristic never second-guesses those families.
score_live_answers(items, answers) -> per-item scores
    # Live grading of a model's answers to a capability holdout,
    # deriving expected answers from adapter tables.
```

**The `programming` adapter is execution-disabled (RC1 hardening).**
`adapters/programming.py` runs no snippet: `practice` returns
`{"outcome": "FAIL"}` with the reason
`"programming execution disabled: no trusted isolation is available"`,
`verify_test_evidence` refuses every attestation the same way, and
`score_holdout` always reports failure. Seeding, review and gap steps
still work. This is a hard boundary, not a degradation: no code path in
the executor executes model- or package-supplied programs.

**Rules for a new adapter.**

- Import only `core.*` (never `bin/autolearn.py` — the old adapter →
  executor import cycle is gone by design).
- A `seed_claim` records the claim as a CANDIDATE; it does not verify it.
- A `practice` step must be mechanically checkable from tables the
  adapter owns; the check must not depend on the answer's wording
  beyond explicit expected keywords or values.
- `verify_test_evidence` must re-derive, not re-read: recompute the
  expected value from the current tables and compare with the stored
  test. If the tables changed, the test fails and the unit is demoted
  — that is the mechanism working, not a bug.
- Never read `holdout/` or `blind/sealed/`. Never import a model.
- Keep the adapter's tables versioned and cited: when a table value is
  a consensus (e.g. the jrpg adapter's string ranges, unified with the
  blind standard table in R5), record the sources and the dissent in a
  comment; do not silently pick one side.

## Minimal new adapter (complete, runnable)

A domain that checks one thing mechanically — whether a stated
interval in semitones matches the adapter's own interval table — and
leaves everything else to the generic fallback behaviour. Save as
`adapters/interval_check.py` and use `domain_id: interval-check`.

```python
"""Domain adapter: interval-check (minimal example).

Checks one mechanical fact: a named interval's size in semitones,
from this module's own table. Everything else falls through to the
generic behaviour (seed claims recorded as candidates; unsupported
practice task types FAIL with a clear reason, never a guessed PASS).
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
```

Wire it up: no registration is needed — `load_adapter("interval-check")`
finds `adapters/interval_check.py` by convention. A contract with
`"domain_id": "interval-check"` and a `practice` step of
`task_type: interval_size` (fields `interval`, `answer_semitones`,
`knowledge_id`, `claim`) will PASS or FAIL mechanically. Test it with
the same commands as the minimal example (`examples/minimal-run/`).
