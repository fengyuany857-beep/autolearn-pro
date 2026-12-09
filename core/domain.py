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
import importlib.util
import json
from pathlib import Path

from core.ioutil import (ADAPTERS, BASE, DOMAINS, WorkspacePathError,
                         identifier, sha256_text, workspace_path)

_REGISTRY = {}  # domain_id -> module basename; explicit registrations only.


def register_adapter(domain_id, module_name):
    """Register a domain adapter explicitly (used by tests and by future
    domains whose module name does not follow the domain_id convention).
    Registration is in-memory and never persists, and the value is a
    module BASENAME resolved by exact file lookup only — never an
    arbitrary import string."""
    _REGISTRY[domain_id] = module_name


# RC1-A: the install tree that ships this file (bin/ + core/ + adapters/).
# Adapters are code, not workspace state: the install tree is the fallback
# source, so a code-less workspace still resolves the stock adapters.
_INSTALL_ROOT = Path(__file__).resolve().parent.parent
_INSTALL_ADAPTERS = _INSTALL_ROOT / "adapters"

# Package-origin adapter hints (imported packs record a source domain id)
# may ONLY ever name one of these shipped adapters — the hint selects a
# stock file, it is never used to look up arbitrary code.
STOCK_DOMAIN_ADAPTERS = {
    "generic-research": "generic_research",
    "generic_research": "generic_research",
    "jrpg-orchestration": "jrpg_orchestration",
    "jrpg_orchestration": "jrpg_orchestration",
    "interval-check": "interval_check",
    "interval_check": "interval_check",
    "programming": "programming",
}


def _adapter_file(name):
    """Exact file lookup for a validated adapter basename: the workspace
    adapters/ directory first (workspace-provided adapters are locally
    trusted code, chosen by the host owner — not executable data), then
    the shipped adapters/ tree. Returns a Path or None. A symlinked or
    non-regular candidate is never used."""
    base = identifier(name, "adapter name")
    # Workspace adapters/ first (locally trusted code chosen by the host
    # owner): the candidate is validated through the managed-path helper,
    # so a symlinked adapters/ dir or adapter file is refused.
    try:
        f = workspace_path(ADAPTERS, base + ".py")
        if f.is_file():
            return f
    except (WorkspacePathError, OSError):
        pass
    # Shipped adapters/ next: the resolved path must equal itself — a
    # symlinked parent directory is never accepted either.
    try:
        f = _INSTALL_ADAPTERS / (base + ".py")
        if f.is_file() and not f.is_symlink() and f.resolve() == f:
            return f
    except OSError:
        pass
    return None


def _load_module(path):
    """Load one adapter file under a unique module name derived from its
    path — never through sys.path or an import string."""
    spec = importlib.util.spec_from_file_location(
        "autolearn_adapter_" + sha256_text(str(Path(path).resolve()))[:16],
        str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_adapter(domain_id):
    """Load the adapter module for a domain. Convention first, explicit
    registry second, stock package-origin hint third, generic_research
    fallback last. Never raises for an unknown domain: the fallback keeps
    the run working (with weaker checks, recorded in the step result, not
    silently upgraded).

    Loading is an exact-file lookup, not a name import: the domain string
    is validated as an identifier, converted to a module basename, and
    resolved to an existing regular .py under the workspace adapters/
    (locally trusted code) or the shipped adapters/ tree only. A domain
    id can therefore never name an arbitrary module on sys.path.
    """
    name = _REGISTRY.get(domain_id)
    if name is not None:
        try:
            f = _adapter_file(name)
        except WorkspacePathError:
            f = None
        if f is not None:
            return _load_module(f)
    else:
        conv = None
        if isinstance(domain_id, str):
            try:
                conv = identifier(domain_id.replace("-", "_"), "domain id")
            except WorkspacePathError:
                conv = None
        if conv is not None:
            f = _adapter_file(conv)
            if f is not None:
                return _load_module(f)
        # Ported domain: an imported knowledge package records the source
        # domain whose adapter judges its content (see core/kpack
        # import_pack). The hint is consulted ONLY when the target has no
        # adapter of its own, and ONLY through the fixed stock table — a
        # package manifest can never steer loading to arbitrary code.
        # The manifest lives under the domain's own id (hyphens kept),
        # not the module basename.
        if conv is not None:
            try:
                mpath = workspace_path(
                    DOMAINS, identifier(domain_id, "domain id"),
                    "manifest.json")
                manifest = json.loads(mpath.read_text(encoding="utf-8"))
                hint = manifest.get("adapter_from_domain")
            except Exception:
                hint = None
            stock = (STOCK_DOMAIN_ADAPTERS.get(hint)
                     if isinstance(hint, str) else None)
            if stock and stock != conv:
                f = _INSTALL_ADAPTERS / (stock + ".py")
                if f.is_file() and not f.is_symlink():
                    return _load_module(f)
    f = _INSTALL_ADAPTERS / "generic_research.py"
    return _load_module(f)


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


def next_revision(manifest, units):
    """Next manifest revision: strictly above both the manifest revision and every row revision, so a torn legacy state (row revision > manifest) never re-issues a consumed revision."""
    rows = [u.get("revision") for u in units if isinstance(u.get("revision"), int)]
    return max([manifest.get("revision", 0) or 0] + rows) + 1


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
