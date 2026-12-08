"""AutoLearn Pro core — shared paths and IO helpers (R5 decoupling).

Single home for the filesystem layout and the small JSON/hash helpers that
the executor (bin/autolearn.py), the domain adapters and the core modules
all need. Nothing in here imports any domain adapter or any model: this
module is domain-free by construction, so adapters can import it without
creating the old adapter -> executor import cycle.
"""
import hashlib
import json
import os
import sys
from pathlib import Path


def _default_base():
    """The historical default workspace (unchanged since R5)."""
    return Path.home() / "workspace" / "autolearn"


def resolve_base(explicit=None):
    """Resolve the workspace root, in priority order:

    1. an explicit path (CLI --workspace / set_base argument),
    2. the AUTOLEARN_BASE environment variable (AUTOLEARN_WORKSPACE
       is accepted as an alias),
    3. the historical default ~/workspace/autolearn.

    R8-A: this replaces the R5-R7 hard-coded BASE (the R7-known
    contamination cause: a clean-install test wrote into the live
    workspace because there was no way to point the executor
    elsewhere). With no explicit path and no env var, the result is
    byte-identical to the old hard-coded value, so old behaviour and
    old paths keep working unchanged.
    """
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get("AUTOLEARN_BASE") or os.environ.get("AUTOLEARN_WORKSPACE")
    if env:
        return Path(env).expanduser().resolve()
    return _default_base()


BASE = resolve_base()
RUNS = BASE / "runs"
DOMAINS = BASE / "domains"
CONTRACTS = BASE / "contracts"
SEEDS = BASE / "seeds"
HOLDOUT = BASE / "holdout"
LOGS = BASE / "logs"
ADAPTERS = BASE / "adapters"


def set_base(path):
    """Rebind this module's workspace constants to a new root and
    propagate the new values to core modules that already imported
    copies (core.domain, core.hostcap, core.kpack).

    Canonical route for a fresh process is the AUTOLEARN_BASE env var
    (read at import time, so every module agrees). set_base() is for
    in-process switching (e.g. bin/autolearn.py --workspace, tests):
    it updates this module and every already-imported core module, but
    it cannot reach names a caller already bound locally with
    ``from core.ioutil import BASE`` -- such callers must re-import or
    use the env var. Returns the resolved new BASE.
    """
    global BASE, RUNS, DOMAINS, CONTRACTS, SEEDS, HOLDOUT, LOGS, ADAPTERS
    BASE = resolve_base(path)
    RUNS = BASE / "runs"
    DOMAINS = BASE / "domains"
    CONTRACTS = BASE / "contracts"
    SEEDS = BASE / "seeds"
    HOLDOUT = BASE / "holdout"
    LOGS = BASE / "logs"
    ADAPTERS = BASE / "adapters"
    for mod_name in ("core.domain", "core.hostcap", "core.kpack"):
        mod = sys.modules.get(mod_name)
        if mod is None:
            continue
        for name in ("BASE", "RUNS", "DOMAINS", "CONTRACTS",
                     "SEEDS", "HOLDOUT", "LOGS", "ADAPTERS"):
            if hasattr(mod, name):
                setattr(mod, name, globals()[name])
    return BASE


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(65536), b""):
            h.update(b)
    return h.hexdigest()


def sha256_text(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def load_json(p):
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def atomic_write(path, obj):
    """Write JSON atomically (temp + os.replace) then read back and verify hash."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    text = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True)
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    back = path.read_text(encoding="utf-8")
    if sha256_text(back) != sha256_text(text):
        raise RuntimeError(f"readback verify failed for {path}")
    return sha256_text(text)


def append_jsonl(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False, sort_keys=True) + "\n")
