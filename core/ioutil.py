"""AutoLearn Pro core — shared paths and IO helpers (R5 decoupling).

Single home for the filesystem layout and the small JSON/hash helpers that
the executor (bin/autolearn.py), the domain adapters and the core modules
all need. Nothing in here imports any domain adapter or any model: this
module is domain-free by construction, so adapters can import it without
creating the old adapter -> executor import cycle.

Write-path hardening (safe_mkdir / safe_unlink / check_write_target /
safe_lock / append_text / atomic_write_* / atomic_write / append_jsonl):
managed writes go through a descriptor walk from the filesystem root
that opens every component O_DIRECTORY|O_NOFOLLOW, and the leaf is only
ever a single-link regular file — symlinks and hard links are refused,
never written through. Staging files get exclusive random names and the
destination is only ever replaced, never opened for writing. These are
bounded guarantees: no protection is claimed against mutable mounts, a
hostile same-UID peer adding links after the fstat checks, a directory
being relocated mid-walk, or power-loss (durability is limited to
fsync of the files and their parent directories). Hosts lacking the
POSIX descriptor primitives fail closed with WorkspacePathError.

Cross-file transactions (domain_txn / atomic_write_many / recover_txn):
a domain's manifest+knowledge+evidence set is mutated under the
domain's flock with a single-file journal. A crash mid-transaction
leaves a .txn.json journal that the NEXT domain operation rolls
forward before doing its own work, so the file set converges to the
complete transaction instead of staying torn. The lock is advisory:
it serializes cooperating processes and threads — re-entrancy is
thread-bound (only the thread holding the transaction may re-enter or
run atomic_write_many; any other thread blocks on the flock).
"""
import errno
import hashlib
import json
import os
import re
import secrets
import stat
import sys
import threading
from contextlib import contextmanager
from pathlib import Path

try:
    import fcntl
except ImportError:  # non-POSIX host: safe file access fails closed
    fcntl = None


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

    Exception to the no-follow rule below: an explicitly selected root
    (flag or env var) is canonicalized here with .resolve() — a symlinked
    element of the workspace ROOT itself is honoured because the operator
    chose it. Every component UNDER that resolved root is still walked
    no-follow. The early workspace_path() check in the CLI is a
    convenience check only, not the security boundary — the descriptor
    walk at write time is.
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


def _absolute(path):
    path = Path(path).expanduser()
    if '..' in path.parts or '\\' in str(path) or '\x00' in str(path):
        raise WorkspacePathError(f'unsafe write path: {path}')
    return Path.cwd() / path


@contextmanager
def _parent(path, *, create=False, base=None, directory=False):
    """Yield (dir_fd, leaf_name) for `path`, reached by a no-follow
    descriptor walk from the filesystem root: every component is opened
    with O_DIRECTORY|O_NOFOLLOW, so a symlink or non-directory anywhere
    in the chain is refused instead of traversed. Write paths are never
    resolved at the I/O layer — the lexical path is what gets checked.
    With create=True missing directories are made component-by-component
    inside the already-verified parent. Fails closed (WorkspacePathError)
    when the host lacks the descriptor primitives."""
    path = _absolute(path)
    if base is not None and (path == _absolute(base) or not path.is_relative_to(_absolute(base))):
        raise WorkspacePathError(f'write escapes workspace: {path}')
    if (os.name != 'posix' or not hasattr(os, 'O_NOFOLLOW') or not hasattr(os, 'O_DIRECTORY')
            or not hasattr(os, 'O_NONBLOCK') or not {os.open, os.mkdir, os.stat, os.rename, os.unlink} <= os.supports_dir_fd
            or os.stat not in os.supports_follow_symlinks or fcntl is None):
        raise WorkspacePathError('safe file access unavailable on this host')
    if path.anchor != '/' or not path.name:
        raise WorkspacePathError(f'invalid write path: {path}')
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open('/', flags)
    try:
        for part in (path.parts[1:] if directory else path.parts[1:-1]):
            try:
                child = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(part, dir_fd=fd)
                except FileExistsError:
                    pass
                child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd, path.name
    except OSError as e:
        if e.errno in (errno.ELOOP, errno.ENOTDIR):
            raise WorkspacePathError(f'unsafe path component: {path}') from e
        raise
    finally:
        os.close(fd)


def _regular(st, name):
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise WorkspacePathError(f'not a single-link regular file: {name}')


def _check_leaf(fd, name):
    try:
        st = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    _regular(st, name)


def check_write_target(path, *, base=None):
    """Preflight a managed write target: the parent chain is no-follow
    safe and an existing leaf is a single-link regular file. A missing
    leaf or missing directory is fine (creation is allowed)."""
    try:
        with _parent(path, base=base) as (fd, name):
            _check_leaf(fd, name)
    except FileNotFoundError:
        pass


def safe_mkdir(path, *, base=None):
    """Create `path` (and missing parents) through the no-follow
    descriptor walk; a symlinked or non-directory component is refused."""
    with _parent(path, create=True, base=base, directory=True):
        pass


def safe_unlink(path, *, base=None):
    """Remove `path` only when it is a single-link regular file reached
    through a no-follow parent chain."""
    with _parent(path, base=base) as (fd, name):
        _check_leaf(fd, name)
        os.unlink(name, dir_fd=fd)


@contextmanager
def _locked_file(path, flags, *, base=None):
    """Open `path` (created 0600 if missing) under the verified parent
    fd, refuse a linked/non-regular leaf both before and after taking an
    exclusive flock, and yield the locked fd."""
    with _parent(path, create=True, base=base) as (parent, name):
        _check_leaf(parent, name)
        fd = os.open(name, flags | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=parent)
        try:
            _regular(os.fstat(fd), name)
            fcntl.flock(fd, fcntl.LOCK_EX)
            _regular(os.fstat(fd), name)
            yield fd
        finally:
            os.close(fd)


@contextmanager
def safe_lock(path, *, base=None):
    """Exclusive advisory lock on `path` (creating it and its parents):
    the lock file is opened O_NOFOLLOW and verified a single-link regular
    file under flock before the critical section runs."""
    with _locked_file(path, os.O_RDWR, base=base):
        yield


def append_text(path, text, *, base=None):
    """Append `text` under the exclusive lock: O_APPEND on a verified
    regular file, flock-held for the write, fsync before release."""
    data = text.encode('utf-8')
    with _locked_file(path, os.O_WRONLY | os.O_APPEND, base=base) as fd:
        with os.fdopen(os.dup(fd), 'ab') as f:
            f.write(data)
            f.flush()
            os.fsync(fd)


def atomic_write_bytes(path, data, *, base=None):
    """Atomically replace `path` with `data`: write an exclusive-name
    staging file inside the verified parent directory, verify the staged
    bytes by re-reading, then os.rename onto the leaf name. The
    destination is never opened for writing — a symlink or hard-linked
    leaf is refused before the replace, never written through. Returns
    the sha256 of `data`. Only this call's own staging file is removed.
    """
    digest = hashlib.sha256(data).hexdigest()
    with _parent(path, create=True, base=base) as (parent, name):
        _check_leaf(parent, name)
        tmp = '.autolearn-' + secrets.token_hex(16)
        fd = os.open(tmp, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
        try:
            with os.fdopen(os.dup(fd), 'w+b') as f:
                f.write(data)
                f.flush()
                os.fsync(fd)
                f.seek(0)
                back = hashlib.sha256()
                for chunk in iter(lambda: f.read(65536), b''):
                    back.update(chunk)
                if back.hexdigest() != digest:
                    raise RuntimeError(f'staged write verification failed for {path}')
            st = os.fstat(fd)
            _regular(st, tmp)
            if not os.path.samestat(st, os.stat(tmp, dir_fd=parent, follow_symlinks=False)):
                raise WorkspacePathError(f'staged file changed for {path}')
            _check_leaf(parent, name)
            os.rename(tmp, name, src_dir_fd=parent, dst_dir_fd=parent)
            os.fsync(parent)
        finally:
            try:
                if os.path.samestat(os.fstat(fd), os.stat(tmp, dir_fd=parent, follow_symlinks=False)):
                    os.unlink(tmp, dir_fd=parent)
            except FileNotFoundError:
                pass
            finally:
                os.close(fd)
    return digest


def atomic_write_text(path, text, *, base=None):
    """Atomically write `text` to `path` (see atomic_write_bytes);
    returns the sha256 of the encoded bytes."""
    return atomic_write_bytes(path, text.encode('utf-8'), base=base)


def atomic_write(path, obj, *, base=None):
    """Write JSON atomically (staged exclusive file + rename) inside
    the no-follow-verified parent; returns the sha256 of the bytes."""
    return atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True), base=base)


def append_jsonl(path, obj, *, base=None):
    """Append one canonical-JSON record under the exclusive lock."""
    append_text(path, json.dumps(obj, ensure_ascii=False, sort_keys=True) + '\n', base=base)


# ---------------------------------------------------------------- domain transactions
_TXN_JOURNAL = ".txn.json"
_TXN_LEAF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*")
_TXN_STATE = {}


def _txn_leaf_ok(name):
    """A transaction entry names a plain leaf file — no separators, no
    dot components, no hidden-nesting tricks."""
    return isinstance(name, str) and _TXN_LEAF.fullmatch(name) is not None


def check_txn_journal(dir, *, base=None):
    """Read and validate <dir>/.txn.json without creating or modifying any
    file (including .lock). Returns None when `dir` or `.txn.json` does not
    exist, or the validated list of entry dicts. Raises WorkspacePathError
    if the journal is a symlink, multi-link, non-regular file, or fails
    JSON/schema/sha256 validation."""
    journal = Path(dir) / _TXN_JOURNAL
    try:
        with _parent(journal, base=base) as (fd, name):
            try:
                st = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                return None
            _regular(st, name)
            try:
                jfd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                              dir_fd=fd)
            except FileNotFoundError:
                return None
            try:
                _regular(os.fstat(jfd), name)
                with os.fdopen(os.dup(jfd), 'rb') as f:
                    raw = f.read()
            finally:
                os.close(jfd)
    except FileNotFoundError:
        return None
    try:
        doc = json.loads(raw.decode('utf-8'))
        entries = doc["entries"] if doc.get("version") == 1 else None
        if not isinstance(entries, list):
            raise ValueError("bad journal shape")
        for e in entries:
            if (not isinstance(e, dict) or not _txn_leaf_ok(e.get("name"))
                    or not isinstance(e.get("text"), str)
                    or e.get("sha256") != sha256_text(e["text"])):
                raise ValueError(f"bad journal entry {e!r}"[:120])
    except (ValueError, KeyError, TypeError, UnicodeDecodeError) as e:
        raise WorkspacePathError(
            f"unverifiable transaction journal {journal}: state needs "
            f"manual review ({e})") from e
    return entries


def recover_txn(dir, *, base=None):
    """Roll a pending `.txn.json` journal in `dir` FORWARD to completion
    (idempotent: entries already applied are simply rewritten). A
    corrupt or unverifiable journal fails closed — nothing is changed
    and the journal is left for manual review. Returns True when a
    journal was recovered."""
    entries = check_txn_journal(dir, base=base)
    if entries is None:
        return False
    journal = Path(dir) / _TXN_JOURNAL
    for e in entries:
        atomic_write_text(Path(dir) / e["name"], e["text"], base=base)
    safe_unlink(journal, base=base)
    return True


@contextmanager
def domain_txn(domain_dir, *, base):
    """Exclusive domain transaction: flock on <domain_dir>/.lock plus
    roll-forward recovery of a pending journal left by a crashed
    transaction. Re-entrant ONLY for the thread that holds the
    transaction (a nested acquisition on the same dir by that thread is
    a no-op — a second flock on a second fd would self-deadlock); any
    other thread or process takes its own flock and waits, so
    cooperating threads and processes are serialized.
    Yields True iff THIS acquisition rolled a pending journal forward
    (the value recover_txn returned); a nested same-thread re-entry
    yields False — no new acquisition means no new recovery."""
    key = str(_absolute(domain_dir))
    me = threading.get_ident()
    held = _TXN_STATE.get(key)
    if held is not None and held[0] == me:
        _TXN_STATE[key] = (me, held[1] + 1)
        try:
            yield False
        finally:
            _TXN_STATE[key] = (me, held[1])
        return
    check_txn_journal(domain_dir, base=base)
    with safe_lock(Path(domain_dir) / ".lock", base=base):
        _TXN_STATE[key] = (me, 1)
        try:
            yield recover_txn(domain_dir, base=base)
        finally:
            _TXN_STATE.pop(key, None)


def atomic_write_many(dir, entries, *, base):
    """Atomically commit a multi-file transaction inside `dir`:
    {leaf_name: text} is journaled to <dir>/.txn.json first, then every
    entry is replaced atomically, then the journal is removed. MUST be
    called inside domain_txn(dir) — the journal only protects the set
    when every writer holds the domain lock. A crash leaves the journal;
    the next domain_txn rolls it forward."""
    dir = Path(dir)
    key = str(_absolute(dir))
    held = _TXN_STATE.get(key)
    if held is None or held[0] != threading.get_ident():
        raise WorkspacePathError(
            f"atomic_write_many outside domain_txn: {dir}")
    items = []
    for name in sorted(entries):
        if not _txn_leaf_ok(name):
            raise WorkspacePathError(f"unsafe transaction leaf name {name!r}")
        text = entries[name]
        check_write_target(dir / name, base=base)
        items.append({"name": name, "sha256": sha256_text(text),
                      "text": text})
    journal = json.dumps({"version": 1, "entries": items},
                         ensure_ascii=False, sort_keys=True)
    atomic_write_text(dir / _TXN_JOURNAL, journal, base=base)
    for e in items:
        atomic_write_text(dir / e["name"], e["text"], base=base)
    safe_unlink(dir / _TXN_JOURNAL, base=base)


def _read_regular(dir_fd, leaf):
    """Read `leaf` (under dir fd `dir_fd`, already stat-verified by the
    caller) through O_NOFOLLOW|O_NONBLOCK; a symlink or multi-link leaf
    is refused. Returns the file bytes."""
    sfd = os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                  dir_fd=dir_fd)
    try:
        _regular(os.fstat(sfd), leaf)
        with os.fdopen(os.dup(sfd), 'rb') as f:
            return f.read()
    finally:
        os.close(sfd)


@contextmanager
def safe_stage_dir(parent, *, base):
    """Create an exclusive `.stage-<random>` working dir (mode 0700) under
    `parent` for tool output that must not be trusted into the managed
    namespace directly. Yields the stage Path; on exit every entry inside
    it is removed without following links, then the dir itself."""
    with _parent(parent, create=True, base=base, directory=True) as (pfd, _):
        stage = None
        for _ in range(64):
            name = ".stage-" + secrets.token_hex(8)
            try:
                os.mkdir(name, 0o700, dir_fd=pfd)
            except FileExistsError:
                continue
            stage = name
            break
        if stage is None:
            raise WorkspacePathError(f"cannot create exclusive stage dir in {parent}")
        try:
            yield Path(parent) / stage
        finally:
            try:
                st = os.stat(stage, dir_fd=pfd, follow_symlinks=False)
                if stat.S_ISDIR(st.st_mode):
                    sfd = os.open(stage, os.O_RDONLY | os.O_DIRECTORY
                                  | os.O_NOFOLLOW, dir_fd=pfd)
                    try:
                        _clean_dir(sfd)
                    finally:
                        os.close(sfd)
                    os.rmdir(stage, dir_fd=pfd)
                else:
                    os.unlink(stage, dir_fd=pfd)
            except FileNotFoundError:
                pass


def _clean_dir(fd):
    """Unlink every entry under an open dir fd without following links:
    files/links unlinked, subdirs recursed into and removed."""
    for name in os.listdir(fd):
        st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if stat.S_ISDIR(st.st_mode):
            child = os.open(name, os.O_RDONLY | os.O_DIRECTORY
                            | os.O_NOFOLLOW, dir_fd=fd)
            try:
                _clean_dir(child)
            finally:
                os.close(child)
            os.rmdir(name, dir_fd=fd)
        else:
            os.unlink(name, dir_fd=fd)


def import_staged_file(stage_dir, name, dest, *, base):
    """Import one expected product out of a stage dir into the managed
    namespace: `stage_dir/name` must be a single-link regular file
    reached no-follow (a symlinked or hardlinked tool product is
    refused, never read through), then `dest` is replaced atomically."""
    for c in (name,):
        if c in ("", ".", "..") or "/" in c or "\\" in c or "\x00" in c:
            raise WorkspacePathError(f"unsafe staged name {name!r}")
    with _parent(Path(stage_dir) / name, base=base) as (fd, leaf):
        _check_leaf(fd, leaf)
        data = _read_regular(fd, leaf)
    return atomic_write_bytes(dest, data, base=base)


def _explicit_target(path):
    """Canonicalize an operator-chosen output path: the parent directory
    is resolved (operator-chosen directory symlinks are honoured, same
    policy as resolve_base for the workspace root); everything below is
    still walked no-follow by the writer."""
    p = Path(path).expanduser()
    if not p.is_absolute():
        p = Path.cwd() / p
    return p.parent.resolve() / p.name


def write_explicit_bytes(path, data):
    """Atomically write `data` to an operator-chosen path outside the
    managed workspace base (CLI --out style destinations): the parent
    is canonicalized, a symlink/hardlink/non-regular leaf is refused,
    and the replace is atomic."""
    return atomic_write_bytes(_explicit_target(path), data)


def write_explicit_text(path, text):
    """Text form of write_explicit_bytes (UTF-8)."""
    return write_explicit_bytes(path, text.encode('utf-8'))


def safe_copy_file(src, dst, *, base):
    """Copy a single file into the managed namespace: `src` is opened
    O_NOFOLLOW and must be a single-link regular file; `dst` is
    atomically replaced under `base`."""
    with _parent(src) as (fd, leaf):
        _check_leaf(fd, leaf)
        data = _read_regular(fd, leaf)
    return atomic_write_bytes(dst, data, base=base)
