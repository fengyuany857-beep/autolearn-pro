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
import re
import sys
import tempfile
from pathlib import Path


class WorkspacePathError(ValueError):
    """A managed-namespace path or identifier failed validation:
    the operation must be refused, not redirected."""


def identifier(value, label, *, namespaced=False):
    """Return `value` iff it is a safe identifier for a managed-namespace
    name (domain, run, seed, contract, adapter basename): ASCII
    alphanumerics, '_' and '-' only, <= 128 chars. With namespaced=True,
    '::'-separated segments are also allowed (knowledge/test ids).
    Anything else raises WorkspacePathError."""
    pattern = (r"[A-Za-z0-9_-]+(?:::[A-Za-z0-9_-]+)*" if namespaced
               else r"[A-Za-z0-9_-]+")
    if isinstance(value, str) and len(value) <= 128 and re.fullmatch(pattern, value):
        return value
    raise WorkspacePathError(f"invalid {label}")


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


def workspace_path(root, *parts, base=None):
    """Resolve a path inside the managed workspace namespace and refuse
    anything unsafe. `root` is a fixed child of the canonical base
    (e.g. DOMAINS/RUNS/SEEDS under BASE; `base` overrides the canonical
    root for a caller-managed workspace that is not the global BASE);
    `parts` are trusted literals or identifier() output — never raw
    caller input.

    Checks (in order): root is a child of canonical BASE; every
    component is a non-empty, non-dot literal with no separator; the
    lexical candidate stays under BASE; the fully resolved path equals
    the lexical candidate (no hidden resolution); and every component
    from BASE down — existing or dangling — is not a symlink. A
    non-existing leaf is fine. Raises WorkspacePathError on any
    violation. This is a pre-write check only: it makes no claim
    against a process concurrently mutating the directories."""
    canon_base = Path(base if base is not None else BASE).resolve()
    root_p = Path(root)
    try:
        rel_root = root_p.relative_to(canon_base)
    except ValueError:
        raise WorkspacePathError(f"managed root escapes workspace: {root_p}")
    if not rel_root.parts:
        raise WorkspacePathError(f"managed root must be a child of BASE: {root_p}")
    comps = []
    for p in parts:
        s = str(p)
        if s in ("", ".", "..") or "/" in s or "\\" in s or "\x00" in s:
            raise WorkspacePathError(f"unsafe path component {s!r}")
        comps.append(s)
    candidate = root_p.joinpath(*comps) if comps else root_p
    try:
        rel = candidate.relative_to(canon_base)
    except ValueError:
        raise WorkspacePathError(f"path escapes workspace: {candidate}")
    if candidate.resolve() != candidate:
        raise WorkspacePathError(f"path resolves through a link: {candidate}")
    node = canon_base
    for part in rel.parts:
        node = node / part
        if node.is_symlink():
            raise WorkspacePathError(f"symlink component rejected: {node}")
    return candidate


def atomic_write_text(path, text):
    """Atomically write `text` to `path` (exclusive-name temp file in the
    target directory + os.replace) then read back and verify the hash.
    Only this call's own temporary file is ever removed."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent,
                                         prefix=".autolearn-",
                                         delete=False, mode="w",
                                         encoding="utf-8") as f:
            tmp = Path(f.name)
            f.write(text)
        os.replace(tmp, path)
        tmp = None
        back = path.read_text(encoding="utf-8")
        if sha256_text(back) != sha256_text(text):
            raise RuntimeError(f"readback verify failed for {path}")
        return sha256_text(text)
    finally:
        if tmp is not None:
            try:
                tmp.unlink()
            except OSError:
                pass


def atomic_write(path, obj):
    """Write JSON atomically (temp + os.replace) then read back and verify hash."""
    text = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True)
    return atomic_write_text(path, text)


def append_jsonl(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False, sort_keys=True) + "\n")
