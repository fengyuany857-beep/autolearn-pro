"""AutoLearn Pro core — checkable "unseen material" evidence for transfer
tasks (Round 8, group B, 2026-12-08).

R7 legacy (honest boundary, see IMPROVEMENTS-2026-12-08-R7.md legacy item
5): a transfer-flagged practice carried only `transfer_context`, a
driver-written string naming the unseen material. A mechanical check
could verify the string was non-empty; it could NOT verify that the
material really was unseen. That gap is still open for any transfer
claim that files no evidence below.

This module defines the three CHECKABLE forms of unseen-evidence. A
transfer task files a `transfer_evidence` record (a dict, or a list of
dicts); a transfer claim counts as independently checkable only when
validate_unseen_evidence() passes at least one form:

  sealed              密封材料 — the task material was written to a file
                      BEFORE it was attempted, and the file's sha256 is
                      recorded. Checkable: the file exists, its hash
                      matches the record, and its mtime is not after the
                      recorded sealed_at. What it proves: the material
                      existed in exactly this form at that time. What it
                      does NOT prove: that the driver never read the
                      file, or that the material was not derived from
                      something already seen.
  retrieval-zero-hit  检索零命中 — distinctive terms of the task were
                      searched across the knowledge corpus (domains,
                      runs, seeds, contracts) and matched nothing. The
                      validator RE-RUNS the search itself from the
                      recorded query terms and corpus roots (it never
                      executes a stored command), so a doctored log
                      cannot pass. What it proves: the task's distinctive
                      content is absent from the corpus as recorded.
                      What it does NOT prove: absence from the driver's
                      own memory, or from sources outside the corpus.
  generation          生成记录 — the task was produced by a recorded
                      script at a recorded time. Checkable: the script
                      exists, the output exists, its hash matches, and
                      the timestamp parses. What it proves: provenance
                      (the task did not exist before the script ran).
                      What it does NOT prove: that the script's inputs
                      were themselves unseen.

No form proves "the driver never saw this". That is stated here, in the
R8-B report, and in EVIDENCE-TRANSFER-RULES.md, rather than papered
over: the three forms make the claim checkable against the recorded
corpus and the recorded timeline, which is strictly more than a
self-asserted string, and strictly less than a proof about a mind.

Enforcement (R8-B, default changed RC1-C): core/decision.py carries
the evidence through to the goal record (`transfer_evidence_status`:
"verified" / "self-asserted-only" / "none" / "invalid"). Since RC1
(2026-12-08, group C decision) the hard gate is ON BY DEFAULT: a
transfer step with only a self-asserted context does NOT lift the goal
to TRANSFERRED; it leaves the goal at VALIDATED with
capped_by=TRANSFERRED and the status labelled self-asserted-only. A
contract may explicitly opt OUT with `require_verified_transfer:
false`, restoring the R7 semantics (self-asserted transfer counts,
still labelled). The opt-out must be explicit — a missing flag no
longer silently means "self-asserted counts". Historical finalize
records computed under the old default are NOT rewritten; they keep
the level they were recorded with, and any re-assessment under the
new default reports the capped level instead.

Corpus snapshots (RC1-C, fixes the R8 domain-file self-reference):
a retrieval-zero-hit record may carry `snapshot_dir` (plus optional
`snapshot_sha256`). The snapshot is a byte-identical copy of the
corpus roots taken BEFORE the attempt (see freeze_corpus_snapshot):
every file's sha256 is recorded in manifest.json and the manifest
itself is hash-bound, so the validator can prove the snapshot is the
pre-attempt corpus and then grep the snapshot instead of the live
corpus. The attempt's own writes land only in live files, so they can
never make a genuinely-unseen term "found". Equivalence basis: the
snapshot copy is byte-identical to the corpus at freeze time (per-file
sha256), integrity is re-checked on every validation, and the grep
itself is the same fixed-string re-run — the only difference from the
R8 live re-run is WHICH copy of the corpus is searched. A record
without a snapshot still uses the live re-run (legacy behaviour); a
hit there stays invalid, because the validator cannot tell a
self-written hit from a genuinely-prior one — fail closed, and file a
snapshot next time.

Sealed records (RC1-C): `sealed_at` MUST be recorded at full
precision (microseconds, e.g. from the file's own mtime via
make_sealed_record). A `sealed_at` truncated to whole seconds makes
the strict mtime check fail for any file written in the same second
(the R8 v2 case: mtime 04:01:18.016387Z vs sealed_at 04:01:18Z —
16.387 ms late, file hash unchanged). The validator keeps the strict
comparison and fails closed; it only adds a diagnostic naming the
sub-second truncation when the hash matches.

This module is pure except for the filesystem reads the checks need
(hash a file, run a local grep); it makes no network calls and writes
nothing.
"""
import hashlib
import json
import os
import re
import stat as _stat
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from core import ioutil as _ioutil

EVIDENCE_KINDS = ("sealed", "retrieval-zero-hit", "generation")

# The corpus a zero-hit retrieval is searched over. Paths are resolved
# against the autolearn BASE (workspace/autolearn) unless absolute.
DEFAULT_CORPUS = ("domains", "runs", "seeds", "contracts")


def _base():
    from core.ioutil import BASE
    return BASE


def _resolve(path, base=None):
    p = Path(path)
    if p.is_absolute():
        return p
    return (base or _base()) / p


def _sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(65536), b""):
            h.update(b)
    return h.hexdigest()


def _parse_ts(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception:
        return None


SNAPSHOT_SCHEMA = "autolearn-corpus-snapshot/v1"


def _now_full_iso():
    """Full-precision UTC timestamp (microseconds, never truncated to
    whole seconds — see the R8 v2 sealed case in the module docstring).
    """
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _canonical_json(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


def _snapshot_manifest_hash(manifest):
    """Hash of the manifest with its own snapshot_sha256 field removed,
    so the hash binds the recorded content without self-reference."""
    m = {k: v for k, v in manifest.items() if k != "snapshot_sha256"}
    return hashlib.sha256(_canonical_json(m).encode("utf-8")).hexdigest()


def freeze_corpus_snapshot(base, roots, dest, label=None):
    """Freeze a byte-identical copy of the corpus BEFORE an attempt.

    Copies every file under each root (relative paths preserved) into
    dest, and writes dest/manifest.json listing each file's rel path,
    sha256, size and mtime plus frozen_at (full precision). The
    manifest is bound by snapshot_sha256 (hash of the canonical
    manifest without that field).

    Fail-closed rules: dest must NOT lie inside any corpus root (a
    snapshot inside the corpus would itself be grepped, and its
    copies contain the very terms under test); dest must not already
    hold files (no mixing two freezes). Returns (dest_path, manifest).
    Pure filesystem work; no network, no model calls.
    """
    import json as _json

    base = Path(base)
    roots = [str(r) for r in (roots or list(DEFAULT_CORPUS))]
    dest = Path(dest)
    dest_abs = dest if dest.is_absolute() else (base / dest)
    dest_abs = dest_abs.resolve()
    for r in roots:
        root_abs = (_resolve(r, base)).resolve()
        if dest_abs == root_abs or root_abs in dest_abs.parents:
            raise ValueError(
                f"snapshot dest {dest_abs} lies inside corpus root "
                f"{root_abs}: the snapshot would be searched as corpus")
    if dest_abs.exists() and any(dest_abs.iterdir()):
        raise ValueError(f"snapshot dest {dest_abs} is not empty")
    # Preflight all corpus roots and source files before creating dest_abs
    # so a refused freeze (missing root, symlink/hardlink, or escaping path)
    # leaves zero artifacts on disk.
    planned = []
    for r in sorted(roots):
        root = _resolve(r, base)
        if not root.exists():
            raise FileNotFoundError(f"corpus root missing: {root}")
        entries = []
        for p in sorted(root.rglob("*")):
            if not p.is_file():
                continue
            st = os.lstat(p)
            if not _stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                raise ValueError(
                    f"corpus file is not a single-link regular file: {p}")
            rel = str(p.relative_to(base))
            if Path(rel).is_absolute() or ".." in Path(rel).parts:
                raise ValueError(f"snapshot member escapes dest: {rel}")
            target = dest_abs / rel
            target.relative_to(dest_abs)
            entries.append((p, st, rel, target))
        planned.append((r, entries))
    _ioutil.safe_mkdir(dest_abs)
    files = []
    for r, entries in planned:
        # Create the root dir in the snapshot even when it holds no
        # files yet: an empty corpus root is still a root, and the
        # validator requires every recorded root to exist in the
        # snapshot (an absent empty root failed validation in the
        # first RC1-C test run).
        _ioutil.safe_mkdir(dest_abs / r, base=dest_abs)
        for p, st, rel, target in entries:
            digest = _ioutil.safe_copy_file(p, target, base=dest_abs)
            files.append({
                "rel": rel,
                "sha256": digest,
                "size_bytes": st.st_size,
                "mtime": datetime.fromtimestamp(
                    st.st_mtime, tz=timezone.utc).isoformat(
                        timespec="microseconds")})
    manifest = {"schema": SNAPSHOT_SCHEMA,
                "frozen_at": _now_full_iso(),
                "label": label or "",
                "roots": sorted(roots),
                "files": files}
    manifest["snapshot_sha256"] = _snapshot_manifest_hash(manifest)
    _ioutil.atomic_write_text(
        dest_abs / "manifest.json",
        _json.dumps(manifest, ensure_ascii=False, indent=2),
        base=dest_abs)
    return dest_abs, manifest


def verify_corpus_snapshot(snapshot_dir, base=None):
    """Re-verify a frozen snapshot: manifest schema + self-hash, then
    every listed file present with matching sha256/size, and no
    unlisted files (an unlisted file inside the snapshot could carry
    terms the grep would then see without any record of them).
    Returns (ok, problems, manifest_or_None)."""
    import json as _json

    sdir = _resolve(snapshot_dir, base) if base is not None \
        else Path(snapshot_dir)
    problems = []
    mpath = sdir / "manifest.json"
    if not mpath.exists():
        return False, [f"snapshot manifest missing: {mpath}"], None
    try:
        manifest = _json.loads(mpath.read_text(encoding="utf-8"))
    except Exception as e:
        return False, [f"snapshot manifest unreadable: {e}"], None
    if manifest.get("schema") != SNAPSHOT_SCHEMA:
        problems.append(f"snapshot schema {manifest.get('schema')!r} "
                        f"!= {SNAPSHOT_SCHEMA!r}")
    want = manifest.get("snapshot_sha256") or ""
    if not want:
        problems.append("snapshot manifest has no snapshot_sha256")
    elif _snapshot_manifest_hash(manifest) != want:
        problems.append("snapshot manifest hash mismatch (manifest "
                        "edited after freezing)")
    if _parse_ts(manifest.get("frozen_at")) is None:
        problems.append("snapshot manifest frozen_at does not parse "
                        f"(got {manifest.get('frozen_at')!r})")
    listed = {f.get("rel") for f in (manifest.get("files") or [])}
    for f in (manifest.get("files") or []):
        rel = f.get("rel") or ""
        p = sdir / rel
        if not p.exists():
            problems.append(f"snapshot file missing: {rel}")
            continue
        data = p.read_bytes()
        if hashlib.sha256(data).hexdigest() != (f.get("sha256") or ""):
            problems.append(f"snapshot file changed after freezing: {rel}")
        if len(data) != f.get("size_bytes"):
            problems.append(f"snapshot file size changed: {rel}")
    on_disk = {str(p.relative_to(sdir)) for p in sdir.rglob("*")
               if p.is_file() and p.name != "manifest.json"}
    for extra in sorted(on_disk - listed):
        problems.append(f"snapshot holds unlisted file: {extra}")
    return (not problems), problems, manifest


def make_sealed_record(path, base=None):
    """Build a sealed evidence record for an existing file, with
    sealed_at taken from the file's own mtime at FULL precision
    (microseconds). A sealed_at truncated to whole seconds fails the
    strict mtime check for any file written in the same second — the
    R8 v2 failure — so recorders must use this helper (or an equally
    full-precision timestamp), never timespec="seconds"."""
    p = _resolve(path, base)
    if not p.exists():
        raise FileNotFoundError(f"cannot seal missing file: {p}")
    st = p.stat()
    sealed_at = datetime.fromtimestamp(
        st.st_mtime, tz=timezone.utc).isoformat(timespec="microseconds")
    rel = str(p.relative_to(base)) if base is not None \
        and str(p).startswith(str(Path(base))) else str(path)
    return {"kind": "sealed", "path": rel,
            "sha256": _sha256_file(p), "sealed_at": sealed_at}


def _check_sealed(rec, base):
    """Sealed material: file exists, hash matches, mtime <= sealed_at."""
    problems = []
    p = _resolve(rec.get("path", ""), base)
    if not str(rec.get("path") or "").strip():
        return False, ["sealed evidence has no path"]
    if not p.exists():
        return False, [f"sealed file missing: {p}"]
    want = (rec.get("sha256") or "").lower()
    if not want:
        return False, ["sealed evidence has no sha256 to check against"]
    try:
        got = _sha256_file(p)
    except Exception as e:
        return False, [f"sealed file unreadable: {e}"]
    if got != want:
        problems.append(f"sealed file hash mismatch: recorded {want[:12]}…, "
                        f"actual {got[:12]}… (file changed after sealing)")
    sealed_at = _parse_ts(rec.get("sealed_at"))
    if sealed_at is None:
        problems.append("sealed evidence sealed_at does not parse "
                        f"(got {rec.get('sealed_at')!r})")
    else:
        try:
            mtime = datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc)
            if mtime > sealed_at:
                # RC1-C: keep the strict comparison (fail closed), but
                # name the known truncation cause when it fits: hash
                # already matched above, so the content is unchanged
                # since sealing — a sub-second gap means the recorded
                # sealed_at was truncated to whole seconds (R8 v2:
                # mtime 04:01:18.016387Z vs sealed_at 04:01:18Z).
                # The record is still invalid as filed; re-record it
                # with make_sealed_record (full precision) instead of
                # loosening this check.
                msg = ("sealed file mtime is AFTER sealed_at "
                       "(file modified after the recorded seal time)")
                if not problems:
                    delta = (mtime - sealed_at).total_seconds()
                    if 0 < delta < 1.0:
                        msg += (f" — by {delta:.6f}s with matching hash: "
                                "content unchanged since sealing; the "
                                "recorded sealed_at was truncated to "
                                "whole seconds. Re-record it at full "
                                "precision (make_sealed_record); the "
                                "check itself is not loosened.")
                problems.append(msg)
        except Exception as e:
            problems.append(f"cannot stat sealed file: {e}")
    return (not problems), problems


def _check_retrieval(rec, base):
    """Retrieval zero-hit: re-run the search from the recorded terms and
    corpus roots; the log must exist and name the same terms. Never
    executes a stored command string."""
    problems = []
    terms = rec.get("query_terms") or []
    if not terms or not all(isinstance(t, str) and t.strip() for t in terms):
        return False, ["retrieval evidence needs non-empty query_terms"]
    corpus = rec.get("corpus") or list(DEFAULT_CORPUS)
    roots = [_resolve(c, base) for c in corpus]
    missing = [str(r) for r in roots if not r.exists()]
    if missing:
        problems.append(f"retrieval corpus root(s) missing: {missing}")
    log = _resolve(rec.get("log_path", ""), base) if rec.get("log_path") else None
    if log is None:
        problems.append("retrieval evidence has no log_path")
    elif not log.exists():
        problems.append(f"retrieval log missing: {log}")
    else:
        try:
            text = log.read_text(encoding="utf-8", errors="replace")
        except Exception as e:
            problems.append(f"retrieval log unreadable: {e}")
            text = ""
        else:
            for t in terms:
                if t not in text:
                    problems.append(f"retrieval log does not name query term {t!r}")
            if "0 hit" not in text and "zero hit" not in text.lower() \
                    and "no matches" not in text.lower():
                problems.append("retrieval log carries no zero-hit marker "
                                "('0 hits' / 'no matches')")
    if problems:
        return False, problems
    # RC1-C: frozen-corpus snapshot. When the record names snapshot_dir,
    # the re-run searches the PRE-ATTEMPT snapshot copy (integrity
    # re-verified here), never the live corpus — so the attempt's own
    # writes (e.g. the migration unit it commits to the domain file)
    # cannot turn a genuinely-unseen term into a "found" hit. A record
    # without a snapshot falls through to the legacy live re-run below,
    # where a hit stays invalid: the validator cannot tell a
    # self-written hit from a genuinely-prior one.
    snap = rec.get("snapshot_dir")
    if snap:
        snap_dir = _resolve(snap, base)
        sok, sprobs, smanifest = verify_corpus_snapshot(snap_dir)
        if not sok:
            return False, [f"snapshot: {p}" for p in sprobs]
        want_snap = (rec.get("snapshot_sha256") or "").lower()
        if want_snap and smanifest is not None \
                and (smanifest.get("snapshot_sha256") or "").lower() != want_snap:
            return False, ["snapshot: recorded snapshot_sha256 does not "
                           "match the snapshot manifest"]
        snap_roots = [snap_dir / c for c in corpus]
        missing_snap = [str(r) for r in snap_roots if not r.exists()]
        if missing_snap:
            return False, ["snapshot: corpus root(s) missing from the "
                           f"frozen snapshot: {missing_snap}"]
        cmd = ["grep", "-r", "-F"]
        for ex in (rec.get("exclude_roots") or []):
            cmd.append("--exclude-dir=" + str(Path(ex).name))
        for t in terms:
            cmd += ["-e", str(t)]
        cmd += ["--"] + [str(r) for r in snap_roots]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True,
                               timeout=120)
        except Exception as e:
            return False, [f"snapshot retrieval re-run failed: {e}"]
        if r.returncode == 0:
            hits = (r.stdout or "")[:400]
            return False, ["snapshot retrieval re-run FOUND the query "
                           "terms in the FROZEN corpus (not unseen): "
                           f"{hits!r}"]
        if r.returncode != 1:
            return False, ["snapshot retrieval re-run error "
                           f"(grep rc={r.returncode}): "
                           f"{(r.stderr or '')[:200]}"]
        return True, []
    # Independent re-run: fixed-string grep over the corpus roots. Exit 1
    # (no match) is the pass; exit 0 means the terms ARE in the corpus.
    # `exclude_roots` names corpus sub-paths the attempt itself created
    # (e.g. the attempting run's own checkpoint directory): the check
    # asks whether the terms were in the corpus BEFORE the attempt, so
    # files the attempt itself wrote are not prior-corpus evidence. The
    # exclusion is part of the filed record, so a reviewer can see
    # exactly what was left out — an undisclosed exclusion would be a
    # hole; a recorded one is a stated scope.
    cmd = ["grep", "-r", "-F"]
    for ex in (rec.get("exclude_roots") or []):
        cmd.append("--exclude-dir=" + str(Path(ex).name))
    # One -e per term: without it, grep treats every term after the
    # first as a FILE path (rc 2), not a pattern — a silent false pass.
    for t in terms:
        cmd += ["-e", str(t)]
    cmd += ["--"] + [str(r) for r in roots]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except Exception as e:
        return False, [f"retrieval re-run failed: {e}"]
    if r.returncode == 0:
        hits = (r.stdout or "")[:400]
        return False, ["retrieval re-run FOUND the query terms in the "
                       f"corpus (not unseen): {hits!r}"]
    if r.returncode != 1:
        return False, [f"retrieval re-run error (grep rc={r.returncode}): "
                       f"{(r.stderr or '')[:200]}"]
    return True, []


def _check_generation(rec, base):
    """Generation record: script exists, output exists, hash matches,
    generated_at parses."""
    problems = []
    script = _resolve(rec.get("script_path", ""), base) if rec.get("script_path") else None
    out = _resolve(rec.get("output_path", ""), base) if rec.get("output_path") else None
    if script is None or not str(rec.get("script_path") or "").strip():
        return False, ["generation evidence has no script_path"]
    if not script.exists():
        return False, [f"generation script missing: {script}"]
    if out is None or not str(rec.get("output_path") or "").strip():
        return False, ["generation evidence has no output_path"]
    if not out.exists():
        return False, [f"generation output missing: {out}"]
    want = (rec.get("sha256") or "").lower()
    if not want:
        return False, ["generation evidence has no sha256 to check against"]
    try:
        got = _sha256_file(out)
    except Exception as e:
        return False, [f"generation output unreadable: {e}"]
    if got != want:
        problems.append(f"generation output hash mismatch: recorded "
                        f"{want[:12]}…, actual {got[:12]}…")
    if _parse_ts(rec.get("generated_at")) is None:
        problems.append("generation evidence generated_at does not parse "
                        f"(got {rec.get('generated_at')!r})")
    return (not problems), problems


_CHECKERS = {"sealed": _check_sealed,
             "retrieval-zero-hit": _check_retrieval,
             "generation": _check_generation}


def validate_unseen_evidence(record, base=None):
    """Validate one transfer_evidence record (dict) or a list of them.
    Returns (ok, problems, checked_kinds). ok is True only when at least
    one form validates end-to-end. A record with no recognised kind, or
    with every form failing, is not checkable evidence — it is a claim
    wearing evidence's shape, and the caller must treat it as such."""
    base = base or _base()
    recs = record if isinstance(record, list) else [record]
    problems, checked = [], []
    for rec in recs:
        if not isinstance(rec, dict):
            problems.append(f"transfer evidence record is not a dict: {rec!r}")
            continue
        kind = rec.get("kind")
        if kind not in _CHECKERS:
            problems.append(f"unknown transfer evidence kind {kind!r} "
                            f"(expected one of {EVIDENCE_KINDS})")
            continue
        ok, probs = _CHECKERS[kind](rec, base)
        checked.append(kind)
        if ok:
            return True, [], checked
        problems += [f"{kind}: {p}" for p in probs]
    if not checked:
        problems.append("no checkable transfer evidence filed "
                        "(no sealed / retrieval-zero-hit / generation record)")
    return False, problems, checked


def transfer_evidence_status(item):
    """Status of a transfer-flagged practice item's unseen-evidence:
    ("verified" | "self-asserted-only" | "none" | "invalid", problems).
    - verified: a transfer_evidence record validates.
    - invalid: a record was filed but fails validation (worse than none:
      it claims checkability it does not have).
    - self-asserted-only: only transfer_context (a driver string) names
      the unseen material — the R7 legacy shape.
    - none: neither context nor evidence."""
    ev = (item or {}).get("transfer_evidence")
    if ev is not None:
        ok, problems, _ = validate_unseen_evidence(ev)
        if ok:
            return "verified", []
        return "invalid", problems
    if (item or {}).get("transfer_context"):
        return "self-asserted-only", []
    return "none", []


# ---------------------------------------------------------------- CLI
# `python -m core.transfer freeze --dest <dir> [--roots ...] [--label ...]`
# freezes a pre-attempt corpus snapshot (see freeze_corpus_snapshot).
# Deliberately a module entry point, not a bin/autolearn.py subcommand:
# transfer-check already routes through validate_unseen_evidence, so
# snapshot evidence validates through the existing CLI with no
# executor change. Run from the workspace root so relative corpus
# roots resolve against it.
if __name__ == "__main__":
    import argparse

    _ap = argparse.ArgumentParser(
        description="Freeze a pre-attempt corpus snapshot for "
                    "transfer-evidence retrieval checks.")
    _ap.add_argument("command", choices=["freeze"])
    _ap.add_argument("--dest", required=True,
                     help="snapshot directory (must lie OUTSIDE the "
                          "corpus roots; must not already hold files)")
    _ap.add_argument("--roots", nargs="+", default=list(DEFAULT_CORPUS),
                     help="corpus roots relative to the workspace base "
                          "(default: domains runs seeds contracts)")
    _ap.add_argument("--label", default="",
                     help="free-text label recorded in the manifest")
    _ap.add_argument("--base", default=None,
                     help="workspace base (default: AUTOLEARN_BASE or "
                          "~/workspace/autolearn)")
    _a = _ap.parse_args()
    _base = Path(_a.base).expanduser().resolve() if _a.base else _base()
    try:
        _dest, _man = freeze_corpus_snapshot(_base, _a.roots, _a.dest,
                                             label=_a.label)
    except Exception as _e:
        print(json.dumps({"ok": False, "error": str(_e)},
                         ensure_ascii=False))
        raise SystemExit(2)
    print(json.dumps({"ok": True, "snapshot_dir": str(_dest),
                      "frozen_at": _man["frozen_at"],
                      "snapshot_sha256": _man["snapshot_sha256"],
                      "files": len(_man["files"])},
                     ensure_ascii=False, indent=2))
