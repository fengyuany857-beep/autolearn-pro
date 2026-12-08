"""AutoLearn Pro core — domain-adapter registry and interface (R5).

The plugin seam. The generic core loads a domain adapter by domain_id and
never imports any concrete adapter itself; each domain adapter
is one plugin among others, not a special case of the core.

Adapter interface (a module under adapters/; only run_step is required,
the rest are optional hooks with documented defaults):

  Required:
    run_step(item, contract, run_dir) -> result dict
        Step kinds: seed_claim | practice | research | review | gap.
        May return {"knowledge_unit": {...}} to commit one unit.
    verify_test_evidence(unit) -> (ok, problems)
        Re-derive each bound test from the CURRENT adapter tables.
    score_holdout(item, contract, run_dir, mode="C") -> score dict
        mode A = native (no package), B = CANDIDATE package,
        C = VALIDATED package. Same items, same code, same rubric.

  Optional hooks (the core never assumes them; it probes with getattr):
    claim_keywords() -> iterable of str
        Domain vocabulary for claim-sentence extraction (default: the
        core's generic set in research_tools).
    default_seed_id() -> str | None
        The seed a run's expansion falls back to when the contract lists
        no seed_ids (default: None — no seed).
    rebuild_test_from_step(unit, item, result) -> (tests, problems) | None
        Rebuild bound test evidence for a legacy VALIDATED unit from one
        passed practice step. None = "this adapter cannot rebuild".
    generic_overlap_words() -> iterable of str
        Domain vocabulary that carries no subject identity for the
        immunity conflict check (default: none beyond the core's
        language-generic list).
    mechanical_families() -> iterable of str
        Claim families this adapter owns a mechanical comparator for
        (e.g. transposition / template / range). The immunity overlap
        heuristic never second-guesses those families (default: none).
    score_live_answers(items, answers) -> per-item scores
        Live grading of a model's answers to a capability holdout,
        deriving expected answers from adapter tables (one adapter only).

Fallback: an unknown domain_id loads `generic_research` (objective
corroboration checks only). A domain never crashes the core for want of
an adapter module.
"""
import importlib
import sys
from pathlib import Path

from core.ioutil import ADAPTERS, BASE, DOMAINS

_REGISTRY = {}  # domain_id -> module name; explicit registrations only.


def register_adapter(domain_id, module_name):
    """Register a domain adapter explicitly (used by tests and by future
    domains whose module name does not follow the domain_id convention).
    Registration is in-memory and never persists: production loading is
    always by convention (domain_id with '-' -> '_') or the generic fallback."""
    _REGISTRY[domain_id] = module_name


# RC1-A: the install tree that ships this file (bin/ + core/ + adapters/).
# Adapters are code, not workspace state: the install tree is the fallback
# source, so a code-less workspace still resolves the stock adapters.
_INSTALL_ROOT = Path(__file__).resolve().parent.parent
_INSTALL_ADAPTERS = _INSTALL_ROOT / "adapters"


def load_adapter(domain_id):
    """Load the adapter module for a domain. Convention first, explicit
    registry second, generic_research fallback last. Never raises for an
    unknown domain: the fallback keeps the run working (with weaker checks,
    recorded in the step result, not silently upgraded).

    RC1-A (chosen option (a), search-path repair): the workspace adapters/
    is searched FIRST, so a workspace-installed adapter always wins; the
    install tree adapters/ is the fallback, so a code-less workspace
    (--workspace / AUTOLEARN_BASE pointing at a fresh directory) still
    imports the stock adapters instead of crashing with
    ModuleNotFoundError: No module named 'generic_research' (R8).
    Strictly "workspace-only" loading cannot satisfy that: with no
    adapters in the workspace there would be nothing to load, and
    auto-copying code into the data workspace would re-couple install
    and data -- the exact coupling this fix removes. Install directory,
    adapter directory and data workspace are therefore three separate
    things: code lives in the install tree, user adapters may override
    from the workspace, data lives in the workspace.
    """
    # Inserted in reverse so the final order is workspace adapters first,
    # workspace root second, install-tree adapters last (fallback).
    for p in (str(_INSTALL_ADAPTERS), str(BASE), str(ADAPTERS)):
        if p not in sys.path:
            sys.path.insert(0, p)
    name = _REGISTRY.get(domain_id) or domain_id.replace("-", "_")
    try:
        return importlib.import_module(name)
    except Exception:
        pass
    # Ported domain: an imported knowledge package records the source
    # domain whose adapter judges its content (see core/kpack import_pack).
    # The hint is consulted ONLY when the target has no adapter of its own
    # (a domain's own adapter module always wins); without it a jrpg
    # package imported into a fresh domain is judged by the generic
    # fallback adapter, whose overlap vocabulary does not know
    # orchestration terms — the live symptom was a 42-problem audit on
    # content that audits clean at home.
    try:
        import json
        manifest = json.loads((DOMAINS / domain_id / "manifest.json").read_text(encoding="utf-8"))
        hint = manifest.get("adapter_from_domain")
    except Exception:
        hint = None
    if hint and hint != domain_id:
        try:
            return load_adapter(hint)
        except Exception:
            pass
    return importlib.import_module("generic_research")


def default_seed_id(contract, adapter):
    """The seed expansion falls back to: contract seed_ids[0], else the
    adapter's default_seed_id() hook, else None (no seed — the item is
    still queued, the adapter records the gap as open)."""
    seeds = (contract or {}).get("seed_ids") or []
    if seeds:
        return seeds[0]
    hook = getattr(adapter, "default_seed_id", None)
    if callable(hook):
        try:
            return hook()
        except Exception:
            return None
    return None


def claim_keywords(adapter):
    """Domain claim-extraction vocabulary, or None for the core generic set."""
    hook = getattr(adapter, "claim_keywords", None)
    if callable(hook):
        try:
            return list(hook())
        except Exception:
            return None
    return None


def rebuild_test_from_step(adapter, unit, item, result):
    """Adapter hook for legacy test rebuild. Returns (tests, problems) or
    (None, [reason]) when the adapter cannot rebuild from this step."""
    hook = getattr(adapter, "rebuild_test_from_step", None)
    if not callable(hook):
        return None, ["adapter has no test-rebuild hook for this step type"]
    try:
        return hook(unit, item, result)
    except Exception as e:
        return None, [f"adapter rebuild hook failed: {e}"[:200]]
