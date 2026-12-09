"""AutoLearn Pro core — portable knowledge packages (R5, task 3).

Problem it solves: knowledge lived only inside one domain directory on
one host. There was no way to hand a knowledge set to another host, to
verify it had not been altered in transit, to import an older package
safely, or to make sure a revoked unit stayed revoked after a round-trip.

Format (autolearn-kpack v1): a zip containing exactly
  manifest.json     {format, format_version, package_kind, domain_id,
                     source_revision, exported_at, executor_version,
                     unit_count, revoked_ids, evidence: {seeds_carried,
                     passed_tests_carried, evidence_gaps,
                     unsupported_units}, files: {name: sha256}}
  knowledge.jsonl   one unit per line (all zones, including REVOKED rows)
  revocations.json  [{knowledge_id, revoked_at, reason}] (may be empty)

  A FULL package (package_kind "full", the default export) additionally
  carries:
  seeds.json        portable seed manifest: one sanitized record per seed
                    id referenced by the exported units (allowlisted
                    locator fields only — see sanitize_seed_record; host
                    paths and credential-like values are dropped, a
                    non-URL source is replaced by an explicit
                    non-portable marker with recheckable=false)
  passed_tests.json portable passed-step attestations: one record per
                    practice:<knowledge_id> test id referenced by the
                    exported units, copied from the source host's real
                    run checkpoints (run, step, passed_at) plus one sha256
                    fingerprint per carrier unit of that unit's stored
                    bound tests, so the receiving host checks the
                    attestation against the tests the claiming unit
                    actually received (a test id is often carried by
                    several units — base and ::fact-check rows — each
                    with its own bound tests)

  A LIGHT package (package_kind "light", export --light only) carries
  only the three base files: units, zones and revocations, no seed
  manifest, no passed-test records. Its evidence is NOT portable: on
  import every VALIDATED unit is downgraded (see import_pack) and the
  receiving host's audit flags the missing evidence. Old v1 packs with
  no package_kind field are treated as light. Light vs full is the
  package's kind, recorded in the manifest and in verify/import
  reports — a light pack never pretends to be verifiable.

Integrity: the manifest lists the sha256 of every other file; import
recomputes and rejects on any mismatch (tamper -> reject, nothing is
imported). Version: format_version > supported -> reject (newer than this
executor); format_version < 1 -> reject (unsupported old format). Both
are discovered by reading the manifest, not by guessing.

Revocation propagation: the package carries its revocations explicitly.
On import, every id in revocations.json is forced to REVOKED in the
target domain — an active unit imported from an older package is demoted
with reason "revocation propagated from package <file>", and a revoked
row in knowledge.jsonl is never re-activated. Export-after-revoke then
re-import is the propagation test (see tests/test_r5.py).

Import conflicts: a unit id that already exists in the target with
different content is kept as-is (target wins) and recorded as a conflict;
identical content is skipped as already-present. Nothing is silently
overwritten, and the manifest revision is bumped by CAS (expected
revision must match, else the import is refused).

This module is pure filesystem + zip: it never imports the executor or
any adapter, so a package can be verified on any host with this file.
"""
import hashlib
import json
import os
import stat as _stat
import zipfile
import zlib
from datetime import datetime, timezone
from pathlib import Path

from core.ioutil import (BASE, DOMAINS, RUNS, SEEDS, WorkspacePathError,
                         atomic_write, atomic_write_many, atomic_write_text,
                         check_write_target, domain_txn, identifier, load_json,
                         sha256_text, workspace_path, write_explicit_bytes)

FORMAT = "autolearn-kpack"
FORMAT_VERSION = 1
SUPPORTED_VERSIONS = (1,)

# Resource caps for untrusted package input (RC1 hardening). A package
# is never trusted: it is parsed under strict structural and size limits
# before any byte of it is interpreted.
MAX_PACK_BYTES = 16 * 1024 * 1024      # whole compressed file
MAX_MEMBER_BYTES = 8 * 1024 * 1024     # one decompressed member
MAX_TOTAL_BYTES = 16 * 1024 * 1024     # sum of declared member sizes
MAX_MANIFEST_BYTES = 1 * 1024 * 1024
MAX_RECORDS = 10000                    # entries per parsed records list
MAX_MEMBERS = 5
_BASE_NAMES = {"manifest.json", "knowledge.jsonl", "revocations.json"}
_FULL_NAMES = _BASE_NAMES | {"seeds.json", "passed_tests.json"}
_ZONES = {"CANDIDATE", "VALIDATED", "QUARANTINED", "REVOKED"}

UTC = timezone.utc


# ---------------------------------------------------------------- portable evidence (RC1-B)
# Root causes (measured 2026-12-08, reproduction in rc1-work/group-b):
# the R8 release pack imported into a fresh home audited 126/126 problems
# — 321x "missing seed record" and 76x "test id has no passed step" —
# while the source domain audited 0 problems. Both are portability gaps,
# not source defects: seeds/ records and runs/ passed-step checkpoints are
# host-local and the v1 pack carried neither. The R7 "test_ids empty"
# cause is different (fixed in R8 by the link-back); this is new: the
# test_ids exist and resolve at home, but the evidence behind them never
# travelled. The fix carries the evidence (full pack), never relaxes the
# audit: a pack that cannot carry evidence is labelled light and its
# VALIDATED units are downgraded on import instead.
#
# One subtlety the real domain forced: a practice:<kid> test id is often
# carried by several units (the base unit and its ::fact-check /
# ::transposition derived rows), each with its OWN bound tests. The
# attestation therefore binds per carrier unit — test_fingerprints maps
# each carrier knowledge_id to the fingerprint of ITS stored bound tests
# — and both import and audit check the fingerprint of the unit that
# actually claims the test, not of the unit named by the id.

# Seed-record fields allowed to travel. Everything else (ffprobe output,
# volume levels, frame/cue/timeline artefacts, durations, http_status,
# download paths, ...) stays on the exporting host.
SEED_MANIFEST_FIELDS = ("seed_id", "kind", "source", "access_date",
                        "coverage", "content_hash", "language",
                        "license_or_access", "title", "extracted_claim_ids",
                        "claims_authored")

_CREDENTIAL_HINTS = ("token", "password", "passwd", "secret", "api_key",
                     "apikey", "key=")


def _is_portable_source(source):
    """A source locator is portable iff it is a public http(s) URL."""
    return isinstance(source, str) and (source.startswith("https://")
                                        or source.startswith("http://"))


def _looks_private(value):
    """True for host-private paths and credential-like strings. Applied to
    every string that would otherwise travel in a seed manifest."""
    if not isinstance(value, str):
        return False
    low = value.lower()
    return ("/home/" in value or value.startswith("/tmp/")
            or value.startswith("~")
            or any(h in low for h in _CREDENTIAL_HINTS))


def _scrub(value):
    """Recursively drop private-looking strings from a nested value."""
    if isinstance(value, str):
        return None if _looks_private(value) else value
    if isinstance(value, list):
        return [v for v in (_scrub(v) for v in value) if v is not None]
    if isinstance(value, dict):
        return {k: v for k, v in
                ((k, _scrub(val)) for k, val in value.items())
                if v is not None}
    return value


def sanitize_seed_record(rec, package_name, fallback_seed_id=None):
    """Portable form of one seed record, or None when it has no seed_id.
    Allowlisted fields only. A non-URL source (local file path, /tmp path,
    relative host path, or a URL carrying a credential hint) is replaced
    by an explicit non-portable marker with recheckable=false — the path
    itself never travels. The result is marked as a portable record so a
    receiving host can tell it from a locally ingested seed. Three real
    seed records (seed-forsyth-horn, seed-hand-stopping-wiki,
    seed-rimsky-brass-gutenberg) were written without a seed_id field;
    the directory name is their identity — it is the same name the audit
    itself resolves (SEEDS/<id>/seed.json) — so it is accepted as a
    fallback and the fallback is recorded in the output."""
    if not isinstance(rec, dict):
        return None
    sid = rec.get("seed_id") or fallback_seed_id
    if not sid:
        return None
    out = {"seed_id": sid}
    if rec.get("seed_id") != sid:
        out["seed_id_from"] = "directory_name"
    for f in SEED_MANIFEST_FIELDS:
        if f == "seed_id" or f not in rec:
            continue
        v = rec[f]
        if f == "source":
            if _is_portable_source(v) and not _looks_private(v):
                out["source"] = v
                out["recheckable"] = True
            else:
                out["source_location"] = ("local file on exporting host "
                                          "(path not portable)")
                out["recheckable"] = False
            continue
        cleaned = _scrub(v)
        if cleaned is None or cleaned == {} or cleaned == []:
            continue
        out[f] = cleaned
    if "recheckable" not in out:
        out["recheckable"] = False
        out.setdefault("source_location", "no portable source recorded")
    out["portable_seed_record"] = True
    out["exported_in_package"] = package_name
    return out


def bound_test_fingerprint(tests):
    """sha256 of the canonical JSON of a unit's stored bound tests. An
    attestation carries one fingerprint per carrier unit; import and audit
    recompute it from the tests actually received, so a passed-step claim
    cannot be attached to different tests."""
    return sha256_text(json.dumps(tests or [], ensure_ascii=False,
                                  sort_keys=True))


def _collect_passed_steps():
    """{knowledge_id: {run, step, passed_at}} for every passed practice
    step across runs/, read from the same checkpoint shape the executor
    uses. A missing runs/ directory yields {} (no crash, no claim)."""
    passed = {}
    try:
        run_dirs = list(RUNS.iterdir())
    except FileNotFoundError:
        return passed
    for run_d in run_dirs:
        ck = run_d / "checkpoint.json"
        if not ck.exists():
            continue
        try:
            c = load_json(ck)
        except Exception:
            continue
        for st in c.get("completed_steps", []):
            if st.get("result", {}).get("outcome") == "PASS":
                kid = st.get("item", {}).get("knowledge_id")
                if kid and kid not in passed:
                    passed[kid] = {"run": run_d.name,
                                   "step": st.get("step"),
                                   "passed_at": st.get("at")}
    return passed


def _referenced_seeds(units):
    """Distinct seed-* ids referenced by a unit list (evidence_ids and
    source_lineage)."""
    wanted = set()
    for u in units:
        for eid in list(u.get("evidence_ids") or []) + list(u.get("source_lineage") or []):
            if isinstance(eid, str) and eid.startswith("seed-"):
                wanted.add(eid)
    return wanted


def _referenced_practice_tests(units):
    """{test_id: knowledge_id} for practice:<kid> ids referenced by a unit
    list (test_ids and evidence_ids)."""
    wanted = {}
    for u in units:
        for tid in list(u.get("test_ids") or []) + list(u.get("evidence_ids") or []):
            if isinstance(tid, str) and tid.startswith("practice:"):
                wanted[tid] = tid.split(":", 1)[1]
    return wanted


def _test_carriers(units, test_id):
    """Units in the list that claim this practice test id (test_ids or
    evidence_ids)."""
    return [u for u in units
            if test_id in list(u.get("test_ids") or [])
            or test_id in list(u.get("evidence_ids") or [])]


def _test_supported(unit, test_id, carried_tests):
    """(True, None) iff the carried attestation for test_id supports THIS
    unit: an attestation exists, it carries a fingerprint for this unit's
    knowledge_id, the unit has bound tests, and the fingerprint matches
    them. Otherwise (False, missing-reason)."""
    rec = (carried_tests or {}).get(test_id)
    if not rec:
        return False, f"test {test_id}"
    fps = rec.get("test_fingerprints") or {}
    kid = unit.get("knowledge_id")
    if kid not in fps:
        return False, f"test {test_id} (no bound-test fingerprint for this unit)"
    if not unit.get("tests"):
        return False, f"test {test_id} (no bound test)"
    if fps[kid] != bound_test_fingerprint(unit.get("tests")):
        return False, f"test {test_id} (fingerprint mismatch with stored bound test)"
    return True, None


def _unsupported_validated(units, carried_seeds, carried_tests):
    """VALIDATED units whose evidence is not fully carried. Returns
    [{knowledge_id, missing: [...]}]; a unit is supported only when every
    seed it names is in carried_seeds and every practice test it names is
    supported for this unit by carried_tests (see _test_supported)."""
    out = []
    for u in units:
        if u.get("zone") != "VALIDATED":
            continue
        missing = []
        for eid in list(u.get("evidence_ids") or []) + list(u.get("source_lineage") or []):
            if isinstance(eid, str) and eid.startswith("seed-") and eid not in carried_seeds:
                missing.append(f"seed {eid}")
        for tid in list(u.get("test_ids") or []):
            if isinstance(tid, str) and tid.startswith("practice:"):
                ok, reason = _test_supported(u, tid, carried_tests)
                if not ok:
                    missing.append(reason)
        if missing:
            out.append({"knowledge_id": u.get("knowledge_id"),
                        "missing": list(dict.fromkeys(missing))})
    return out


def imported_passed_attestations(domain_id):
    """{test_id: attestation record} from the domain's imported attestation
    file (written by import_pack, never into runs/ — no fake run history
    is ever created). Raw records as installed; callers must check the
    per-carrier fingerprint before treating one as support."""
    d = DOMAINS / domain_id
    ipath = d / "imported_passed_steps.json"
    if not ipath.exists():
        return {}
    try:
        recs = load_json(ipath)
    except Exception:
        return {}
    out = {}
    for r in (recs or []):
        if isinstance(r, dict) and r.get("test_id"):
            out[r["test_id"]] = r
    return out


def imported_passed_steps(domain_id):
    """{knowledge_id: {run, step, passed_at, imported_from_package}} for
    imported attestations whose fingerprint matches at least one carrier
    unit's currently stored bound tests. Summary view only — audit
    resolution is per unit (see imported_test_ok); a kid is listed here
    when any of its carriers still matches. Local runs/ records always
    take precedence — the caller merges local first."""
    attest = imported_passed_attestations(domain_id)
    if not attest:
        return {}
    units = _domain_units(domain_id)
    out = {}
    for tid, r in attest.items():
        kid = r.get("knowledge_id")
        if not kid or kid in out:
            continue
        for carrier in _test_carriers(units, tid):
            fps = r.get("test_fingerprints") or {}
            ck = carrier.get("knowledge_id")
            if (ck in fps and carrier.get("tests")
                    and fps[ck] == bound_test_fingerprint(carrier.get("tests"))):
                out[kid] = {"run": r.get("run"), "step": r.get("step"),
                            "passed_at": r.get("passed_at"),
                            "imported_from_package": r.get("imported_from_package")}
                break
    return out


def imported_test_ok(domain_id, unit, test_id):
    """True iff an imported attestation supports THIS unit's claim of
    test_id (per-carrier fingerprint match against the unit's currently
    stored bound tests)."""
    attest = imported_passed_attestations(domain_id)
    ok, _ = _test_supported(unit, test_id, attest)
    return ok



def _now_iso():
    return datetime.now(UTC).isoformat(timespec="seconds")


class PackError(Exception):
    """Import/export refusal: version, integrity or scope. The message is
    the reason; nothing was imported when this is raised."""


def _domain_units(domain_id):
    d = DOMAINS / domain_id
    kpath = d / "knowledge.jsonl"
    units = []
    if kpath.exists():
        for ln in kpath.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                units.append(json.loads(ln))
    return units


def _read_manifest(domain_id):
    mpath = DOMAINS / domain_id / "manifest.json"
    if mpath.exists():
        return load_json(mpath)
    return {"domain_id": domain_id, "version": 0, "revision": 0,
            "status": "CANDIDATE"}


def export_pack(domain_id, out_path, executor_version="unknown", light=False):
    """Export a domain to a kpack zip. Returns a report dict. The source
    domain is never modified — when the domain dir exists the units and
    manifest are read under the domain lock, so "never modified" means
    acquiring the lock may create `<domain_dir>/.lock` on first
    acquisition and only a pending, already-journaled transaction may be
    completed by the roll-forward before the read. Default is a FULL package: the seed manifest
    and passed-test attestations travel with the units, so a receiving
    host can audit the import clean. With light=True only the three base
    files are written; the manifest then records every VALIDATED unit as
    unsupported, and import downgrades them (see import_pack)."""
    # The unit rows and manifest revision are read under the domain lock
    # when the domain dir exists, so a pending transaction journal is
    # rolled forward first and the exported pair is one consistent
    # snapshot. "The source domain is never modified" means: acquiring
    # domain_txn may create <domain_dir>/.lock on first acquisition and
    # only a pending, already-journaled transaction may be completed —
    # export itself writes nothing else to the domain. An absent domain
    # dir is never created (a missing dir exports as an empty pack, as before).
    dd = workspace_path(DOMAINS, identifier(domain_id, "domain id"))
    if dd.exists():
        with domain_txn(dd, base=BASE):
            units = _domain_units(domain_id)
            manifest_src = _read_manifest(domain_id)
    else:
        units = _domain_units(domain_id)
        manifest_src = _read_manifest(domain_id)
    revocations = [{"knowledge_id": u.get("knowledge_id"),
                    "revoked_at": u.get("revoked_at"),
                    "reason": u.get("revoke_reason")}
                   for u in units if u.get("zone") == "REVOKED"]
    knowledge_text = "".join(json.dumps(u, ensure_ascii=False, sort_keys=True) + "\n"
                             for u in units)
    revocations_text = json.dumps(revocations, ensure_ascii=False, indent=2, sort_keys=True)
    files = {"knowledge.jsonl": sha256_text(knowledge_text),
             "revocations.json": sha256_text(revocations_text)}
    package_kind = "light" if light else "full"
    seeds_out, passed_out, evidence_gaps = [], [], []
    if light:
        evidence_gaps.append({"kind": "light_package",
                              "note": "light export carries no seed manifest "
                                      "or passed-test records; evidence is "
                                      "not portable"})
    else:
        for sid in sorted(_referenced_seeds(units)):
            rec_path = workspace_path(SEEDS, identifier(sid, "seed id"),
                                      "seed.json")
            if not rec_path.exists():
                evidence_gaps.append({"kind": "seed_missing_on_source",
                                      "seed_id": sid})
                continue
            try:
                san = sanitize_seed_record(load_json(rec_path), Path(out_path).name,
                                        fallback_seed_id=sid)
            except Exception as e:
                evidence_gaps.append({"kind": "seed_unreadable", "seed_id": sid,
                                      "error": str(e)[:120]})
                continue
            if san is None:
                evidence_gaps.append({"kind": "seed_unreadable", "seed_id": sid,
                                      "error": "record has no seed_id"})
            else:
                seeds_out.append(san)
        passed = _collect_passed_steps()
        for tid in sorted(_referenced_practice_tests(units)):
            kid = tid.split(":", 1)[1]
            carriers = _test_carriers(units, tid)
            fps = {}
            for carrier in carriers:
                if carrier.get("tests"):
                    fps[carrier.get("knowledge_id")] = bound_test_fingerprint(carrier.get("tests"))
            if kid in passed and fps:
                passed_out.append({"test_id": tid, "knowledge_id": kid,
                                   "run": passed[kid]["run"],
                                   "step": passed[kid].get("step"),
                                   "passed_at": passed[kid].get("passed_at"),
                                   "outcome": "PASS",
                                   "test_fingerprints": fps})
            else:
                reason = ("no passed step on source host" if kid not in passed
                          else "no carrier unit has a bound test to fingerprint")
                evidence_gaps.append({"kind": "passed_step_missing",
                                      "test_id": tid, "knowledge_id": kid,
                                      "reason": reason})
        seeds_text = json.dumps(seeds_out, ensure_ascii=False, indent=2, sort_keys=True)
        passed_text = json.dumps(passed_out, ensure_ascii=False, indent=2, sort_keys=True)
        files["seeds.json"] = sha256_text(seeds_text)
        files["passed_tests.json"] = sha256_text(passed_text)
    carried_seeds = {s.get("seed_id") for s in seeds_out}
    carried_tests = {p.get("test_id"): p for p in passed_out}
    unsupported = _unsupported_validated(units, carried_seeds, carried_tests)
    manifest = {"format": FORMAT, "format_version": FORMAT_VERSION,
                "package_kind": package_kind,
                "domain_id": domain_id,
                "source_revision": manifest_src.get("revision", 0),
                "exported_at": _now_iso(),
                "executor_version": executor_version,
                "unit_count": len(units),
                "revoked_ids": [r["knowledge_id"] for r in revocations],
                "evidence": {"seeds_carried": len(seeds_out),
                             "passed_tests_carried": len(passed_out),
                             "evidence_gaps": evidence_gaps,
                             "unsupported_units": unsupported},
                "files": files}
    out_path = Path(out_path)
    import io as _io_
    buf = _io_.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json",
                   json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True))
        z.writestr("knowledge.jsonl", knowledge_text)
        z.writestr("revocations.json", revocations_text)
        if not light:
            z.writestr("seeds.json", seeds_text)
            z.writestr("passed_tests.json", passed_text)
    # --out is operator-chosen (may live outside the workspace): the
    # parent is canonicalized and the leaf replaced atomically, never
    # written through a link.
    write_explicit_bytes(out_path, buf.getvalue())
    return {"ok": True, "package": str(out_path), "format": FORMAT,
            "format_version": FORMAT_VERSION, "package_kind": package_kind,
            "domain_id": domain_id,
            "source_revision": manifest["source_revision"],
            "unit_count": len(units), "revoked_count": len(revocations),
            "seeds_carried": len(seeds_out),
            "passed_tests_carried": len(passed_out),
            "evidence_gaps": evidence_gaps,
            "unsupported_units": unsupported,
            "exported_at": manifest["exported_at"]}


# ---------------------------------------------------------------- strict parse
def _unique_object(pairs):
    """object_pairs_hook rejecting duplicate keys (strict JSON)."""
    out = {}
    for k, v in pairs:
        if k in out:
            raise PackError(f"duplicate JSON key {k!r}")
        out[k] = v
    return out


def _reject_constant(x):
    raise PackError(f"non-finite JSON literal {x!r}")


def _strict_json(text, what):
    try:
        return json.loads(text, object_pairs_hook=_unique_object,
                          parse_constant=_reject_constant)
    except PackError:
        raise
    except (ValueError, RecursionError) as e:
        raise PackError(f"{what}: invalid JSON ({str(e)[:160]})")


def _strict_json_bytes(raw, what):
    """Strict-UTF8 -> strict-JSON -> re-serializable. The dumps round
    catches escaped surrogates and overflow floats that parsed."""
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError as e:
        raise PackError(f"{what}: not strict UTF-8 ({e})")
    obj = _strict_json(text, what)
    try:
        json.dumps(obj, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, UnicodeEncodeError) as e:
        raise PackError(f"{what}: not re-serializable ({str(e)[:160]})")
    return obj


def _read_member(z, info, limit, what):
    """Read one member from its zip stream under a byte cap; the
    decompressed length must equal the declared size exactly."""
    declared = info.file_size
    if declared > limit:
        raise PackError(f"{what}: declared size {declared} exceeds the "
                        f"{limit}-byte member cap; refusing import")
    with z.open(info) as f:
        raw = f.read(declared + 1)
    if len(raw) != declared:
        raise PackError(f"{what}: decompressed size {len(raw)} does not "
                        f"match the declared {declared}; refusing import")
    return raw


def _check_ref(value, label):
    """A nested path-relevant reference inside package data must be a
    valid identifier — it names managed-namespace dirs/files downstream."""
    identifier(value, label)
    return value


def _read_pack(path, checks):
    """Open, verify and parse a kpack in ONE pass on ONE open regular
    file descriptor. Returns (manifest, units, revocations, seeds,
    passed_tests). Read-only: nothing is written, nothing is trusted —
    the pack is a user-selected input file (it may live outside the
    workspace) and every structural rule below must hold or PackError
    is raised.

    Structural rules: regular file, no final symlink, <=16 MiB
    compressed BEFORE the central directory is read; <=5 members; exact
    member-name set for the package kind (no directories, no extras, no
    repeat names incl. orig_filename); no encrypted, symlink or
    special-mode members; ZIP_STORED or ZIP_DEFLATED only; manifest
    files{} keys exactly match the non-manifest members; every member's
    sha256 matches BEFORE its content is interpreted; per-member and
    total decompressed caps; strict JSON (no duplicate keys, no
    non-finite literals, strict UTF-8, re-serializable); semantic checks
    (version, unit_count, unique ids, zones, revocation consistency,
    identifier-shaped path references, evidence counts)."""
    fd = os.open(str(path),
                 os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if not _stat.S_ISREG(st.st_mode):
            raise PackError("package is not a regular file; refusing import")
        checks.append({"check": "regular file <=16MiB", "pass": st.st_size <= MAX_PACK_BYTES,
                       "detail": f"{st.st_size} bytes"})
        if st.st_size > MAX_PACK_BYTES:
            raise PackError(f"package exceeds the {MAX_PACK_BYTES}-byte "
                            "compressed cap; refusing import")
        with zipfile.ZipFile(fh) as z:
            infos = z.infolist()
            checks.append({"check": "member count <=5",
                           "pass": len(infos) <= MAX_MEMBERS,
                           "detail": f"{len(infos)} members"})
            if len(infos) > MAX_MEMBERS:
                raise PackError(f"package has {len(infos)} members (cap {MAX_MEMBERS}); refusing import")
            names = [i.filename for i in infos]
            if len(set(names)) != len(names):
                raise PackError("duplicate member names; refusing import")
            total_declared = 0
            for i in infos:
                if i.orig_filename != i.filename:
                    raise PackError(f"member {i.filename!r}: orig_filename "
                                    "differs from filename; refusing import")
                if i.is_dir() or i.filename.endswith("/"):
                    raise PackError(f"member {i.filename!r} is a directory; refusing import")
                if i.flag_bits & 0x1:
                    raise PackError(f"member {i.filename!r} is encrypted; refusing import")
                if i.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise PackError(f"member {i.filename!r}: unsupported "
                                    f"compression {i.compress_type}; refusing import")
                mode = (i.external_attr >> 16) & 0xFFFF
                # A mode with a file-type field must be a regular file —
                # symlink/special members are refused. A bare permission
                # mask (type bits zero, e.g. 0o600 from zipfile.writestr)
                # carries no type claim and is fine.
                if _stat.S_IFMT(mode) and not _stat.S_ISREG(mode):
                    raise PackError(f"member {i.filename!r}: non-regular unix "
                                    "mode (symlink/special); refusing import")
                total_declared += i.file_size
            checks.append({"check": "members regular/unencrypted/zip",
                           "pass": True})
            if total_declared > MAX_TOTAL_BYTES:
                raise PackError(f"declared member sizes total {total_declared} "
                                f"bytes (cap {MAX_TOTAL_BYTES}); refusing import")
            by_name = {i.filename: i for i in infos}
            if "manifest.json" not in by_name:
                raise PackError("missing manifest.json")
            manifest_raw = _read_member(z, by_name["manifest.json"],
                                        MAX_MANIFEST_BYTES, "manifest.json")
            manifest = _strict_json_bytes(manifest_raw, "manifest.json")
            if not isinstance(manifest, dict):
                raise PackError("manifest.json is not a JSON object")
            checks.append({"check": "format is autolearn-kpack",
                           "pass": manifest.get("format") == FORMAT,
                           "detail": str(manifest.get("format"))})
            if manifest.get("format") != FORMAT:
                raise PackError(f"not an autolearn-kpack package (format "
                                f"{manifest.get('format')!r}); refusing import")
            ver = manifest.get("format_version")
            if type(ver) is not int or ver not in SUPPORTED_VERSIONS:
                checks.append({"check": "format_version supported", "pass": False,
                               "detail": f"v{ver!r}"})
                if isinstance(ver, int) and ver < FORMAT_VERSION:
                    raise PackError(f"unsupported old format version v{ver} "
                                    f"(this executor supports v{FORMAT_VERSION}); "
                                    "refusing import")
                raise PackError(f"format version {ver!r} is newer than this "
                                f"executor supports (v{FORMAT_VERSION}); refusing import")
            checks.append({"check": "format_version supported", "pass": True,
                           "detail": f"v{ver}"})
            kind = manifest.get("package_kind", "light")
            if kind not in ("light", "full"):
                checks.append({"check": "package_kind known", "pass": False,
                               "detail": str(kind)})
                raise PackError(f"unknown package_kind {kind!r}; refusing import")
            checks.append({"check": "package_kind known", "pass": True,
                           "detail": str(kind)})
            expected = _FULL_NAMES if kind == "full" else _BASE_NAMES
            if set(names) != expected:
                raise PackError(f"member set {sorted(names)} is not exactly "
                                f"{sorted(expected)} for a {kind} package; "
                                "refusing import")
            files = manifest.get("files")
            if not isinstance(files, dict) or set(files) != expected - {"manifest.json"}:
                raise PackError("manifest files{} must list exactly the "
                                "non-manifest members; refusing import")
            raws = {}
            for fname in sorted(files):
                raw = _read_member(z, by_name[fname], MAX_MEMBER_BYTES, fname)
                got = hashlib.sha256(raw).hexdigest()
                want = files[fname]
                checks.append({"check": f"sha256 {fname}", "pass": got == want,
                               "detail": f"manifest {str(want)[:12]}.. computed {got[:12]}.."})
                if got != want:
                    raise PackError(f"integrity failure: {fname} hash mismatch "
                                    "(package tampered or corrupted); refusing import")
                raws[fname] = raw
            # Parse with the verified raw bytes.
            revocations = _strict_json_bytes(raws["revocations.json"], "revocations.json")
            if not isinstance(revocations, list) or len(revocations) > MAX_RECORDS:
                raise PackError("revocations.json is not a bounded JSON list; refusing import")
            try:
                knowledge_text = raws["knowledge.jsonl"].decode("utf-8", errors="strict")
            except UnicodeDecodeError as e:
                raise PackError(f"knowledge.jsonl: not strict UTF-8 ({e})")
            units = []
            for ln in knowledge_text.splitlines():
                if not ln.strip():
                    continue
                u = _strict_json(ln, "knowledge.jsonl")
                if not isinstance(u, dict):
                    raise PackError("knowledge.jsonl: a row is not a JSON object")
                try:
                    json.dumps(u, ensure_ascii=False, allow_nan=False).encode("utf-8")
                except (ValueError, UnicodeEncodeError) as e:
                    raise PackError(f"knowledge.jsonl: row not re-serializable ({str(e)[:160]})")
                units.append(u)
            if len(units) > MAX_RECORDS:
                raise PackError("knowledge.jsonl exceeds the records cap; refusing import")
            seeds, passed_tests = [], []
            if kind == "full":
                seeds = _strict_json_bytes(raws["seeds.json"], "seeds.json")
                passed_tests = _strict_json_bytes(raws["passed_tests.json"], "passed_tests.json")
                if not isinstance(seeds, list) or not isinstance(passed_tests, list) \
                        or len(seeds) > MAX_RECORDS or len(passed_tests) > MAX_RECORDS:
                    raise PackError("full-package evidence files are not bounded "
                                    "JSON lists; refusing import")
            # ---- semantic validation --------------------------------
            if not isinstance(manifest.get("domain_id"), str) or not manifest["domain_id"]:
                raise PackError("manifest domain_id missing")
            try:
                identifier(manifest["domain_id"], "source domain id")
            except WorkspacePathError:
                raise PackError("manifest domain_id is not a safe identifier; refusing import")
            sr = manifest.get("source_revision")
            if sr is not None and (type(sr) is not int or sr < 0):
                raise PackError("manifest source_revision is not a nonnegative int")
            uc = manifest.get("unit_count")
            checks.append({"check": "unit_count matches manifest",
                           "pass": uc == len(units), "detail": f"{len(units)} units"})
            if type(uc) is not int or uc != len(units):
                raise PackError(f"unit_count {uc!r} != {len(units)} parsed units; refusing import")
            ev = manifest.get("evidence")
            if ev is not None:
                if not isinstance(ev, dict):
                    raise PackError("manifest evidence is not an object; refusing import")
                for key, actual in (("seeds_carried", len(seeds)),
                                    ("passed_tests_carried", len(passed_tests))):
                    if key in ev:
                        if type(ev[key]) is not int or ev[key] != actual:
                            raise PackError(f"manifest evidence.{key}={ev[key]!r} "
                                            f"!= {actual} parsed records; refusing import")
            kids = []
            for u in units:
                kid = u.get("knowledge_id")
                try:
                    identifier(kid, "knowledge_id", namespaced=True)
                except WorkspacePathError:
                    raise PackError(f"knowledge_id {kid!r} is not a safe identifier; refusing import")
                kids.append(kid)
                # A packaged domain_id is a diagnostic claim only — it is
                # never trusted (import rewrites it to the target) — but it
                # must still be identifier-shaped when present.
                if "domain_id" in u:
                    try:
                        identifier(u["domain_id"], "unit domain_id")
                    except WorkspacePathError:
                        raise PackError(f"unit {kid}: unsafe unit domain_id "
                                        f"{u.get('domain_id')!r}")
                zone = u.get("zone", "CANDIDATE")
                if zone not in _ZONES:
                    raise PackError(f"unit {kid}: unknown zone {zone!r}; refusing import")
                u["zone"] = zone
                # Field shapes used downstream must be validated BEFORE
                # their contents are interpreted: each id list is a list
                # of str when present (None tolerated where shipped packs
                # carry null), tests is a list of objects.
                for fname in ("evidence_ids", "test_ids", "source_lineage"):
                    v = u.get(fname)
                    if v is not None and (not isinstance(v, list)
                                          or not all(isinstance(x, str) for x in v)):
                        raise PackError(f"unit {kid}: {fname} is not a list of "
                                        "strings; refusing import")
                tests_f = u.get("tests")
                if tests_f is not None and (not isinstance(tests_f, list)
                                            or not all(isinstance(t, dict) for t in tests_f)):
                    raise PackError(f"unit {kid}: tests is not a list of objects; "
                                    "refusing import")
                # Path-relevant references nested in unit data must be
                # identifiers — they name seed dirs / test ids downstream.
                for ref in list(u.get("evidence_ids") or []) + list(u.get("source_lineage") or []):
                    if isinstance(ref, str) and ref.startswith("seed-"):
                        try:
                            _check_ref(ref, "seed reference")
                        except WorkspacePathError:
                            raise PackError(f"unit {kid}: unsafe seed reference {ref!r}")
                for tid in list(u.get("test_ids") or []) + list(u.get("evidence_ids") or []):
                    if isinstance(tid, str) and tid.startswith("practice:"):
                        try:
                            identifier(tid.split(":", 1)[1], "practice id", namespaced=True)
                        except WorkspacePathError:
                            raise PackError(f"unit {kid}: unsafe practice id {tid!r}")
            if len(set(kids)) != len(kids):
                raise PackError("duplicate knowledge_id in package; refusing import")
            rev_kids = []
            for r in revocations:
                if not isinstance(r, dict):
                    raise PackError("revocations.json: a record is not an object")
                rk = r.get("knowledge_id")
                try:
                    identifier(rk, "revocation knowledge_id", namespaced=True)
                except WorkspacePathError:
                    raise PackError(f"revocation id {rk!r} is not a safe identifier; refusing import")
                for opt in ("reason", "revoked_at"):
                    if r.get(opt) is not None and not isinstance(r[opt], str):
                        raise PackError(f"revocation {rk}: {opt} is not a "
                                        "string; refusing import")
                rev_kids.append(rk)
            if len(set(rev_kids)) != len(rev_kids):
                raise PackError("duplicate revocation id; refusing import")
            revoked_ids = manifest.get("revoked_ids")
            if revoked_ids is not None:
                if not isinstance(revoked_ids, list):
                    raise PackError("manifest revoked_ids is not a list; refusing import")
                for rid in revoked_ids:
                    try:
                        identifier(rid, "revoked_ids entry", namespaced=True)
                    except WorkspacePathError:
                        raise PackError(f"revoked_ids entry {rid!r} is not a "
                                        "safe identifier; refusing import")
                if len(set(revoked_ids)) != len(revoked_ids):
                    raise PackError("duplicate revoked_ids entries; refusing import")
                if set(revoked_ids) != set(rev_kids):
                    raise PackError("manifest revoked_ids does not equal the "
                                    "revocations.json set; refusing import")
            rev_set = set(rev_kids)
            for u in units:
                if u.get("zone") == "REVOKED" and u.get("knowledge_id") not in rev_set:
                    raise PackError(f"unit {u.get('knowledge_id')} is REVOKED but "
                                    "has no revocations.json entry; refusing import")
            for s in seeds:
                if not isinstance(s, dict):
                    raise PackError("seeds.json: a record is not an object")
                try:
                    identifier(s.get("seed_id"), "seed_id")
                except WorkspacePathError:
                    raise PackError(f"seed_id {s.get('seed_id')!r} is not a safe "
                                    "identifier; refusing import")
            if len({s["seed_id"] for s in seeds}) != len(seeds):
                raise PackError("duplicate seed_id in seeds.json; refusing import")
            kid_set = set(kids)
            seen_tids = set()
            for p in passed_tests:
                if not isinstance(p, dict):
                    raise PackError("passed_tests.json: a record is not an object")
                tid = p.get("test_id")
                if not isinstance(tid, str) or not tid:
                    raise PackError("passed_tests.json: a record has no test_id")
                # An attestation id is exactly 'practice:' + a namespaced
                # knowledge id carried in this package.
                if not tid.startswith("practice:"):
                    raise PackError(f"passed test id {tid!r} is not a "
                                    "'practice:' attestation id; refusing import")
                try:
                    attested = identifier(tid.split(":", 1)[1],
                                          "attested knowledge_id",
                                          namespaced=True)
                except WorkspacePathError:
                    raise PackError(f"passed test id {tid!r} names an unsafe "
                                    "knowledge id; refusing import")
                if attested not in kid_set:
                    raise PackError(f"passed test {tid!r} attests a knowledge_id "
                                    "not in this package; refusing import")
                if tid in seen_tids:
                    raise PackError(f"duplicate test_id {tid!r}; refusing import")
                seen_tids.add(tid)
                run = p.get("run")
                if run is not None:
                    try:
                        identifier(run, "run id")
                    except WorkspacePathError:
                        raise PackError(f"passed test {tid}: unsafe run id {run!r}")
                fps = p.get("test_fingerprints")
                if fps is not None:
                    if not isinstance(fps, dict):
                        raise PackError(f"passed test {tid}: test_fingerprints "
                                        "is not an object; refusing import")
                    for ck, cv in fps.items():
                        try:
                            identifier(ck, "test_fingerprints key",
                                       namespaced=True)
                        except WorkspacePathError:
                            raise PackError(f"passed test {tid}: unsafe "
                                            f"carrier id {ck!r}")
                        if not (isinstance(cv, str) and len(cv) == 64
                                and all(c in "0123456789abcdef" for c in cv)):
                            raise PackError(f"passed test {tid}: fingerprint "
                                            f"for {ck!r} is not a hex sha256; "
                                            "refusing import")
            return manifest, units, revocations, seeds, passed_tests


def verify_pack(path):
    """Verify a package WITHOUT importing it. Returns a report dict with
    ok True/False and a checks list; on failure `error` names the reason
    and the failed check is recorded too. Read-only: one open fd, no
    writes, no trust. (See _read_pack for the rules.)"""
    path = Path(path)
    checks = []
    try:
        manifest, units, revocations, seeds, passed_tests = _read_pack(path, checks)
        return {"ok": True, "package": str(path), "manifest": manifest,
                "checks": checks}
    except PackError as e:
        checks.append({"check": "package refused", "pass": False,
                       "detail": str(e)[:300]})
        return {"ok": False, "package": str(path),
                "error": str(e)[:500], "checks": checks}
    except (OSError, zipfile.BadZipFile, ValueError, TypeError,
            RuntimeError, NotImplementedError, RecursionError,
            EOFError, zlib.error) as e:
        # Fail closed: ANY parse/shape error is ok=False + a recorded
        # check, never an uncaught exception, never a write.
        checks.append({"check": "package refused", "pass": False,
                       "detail": str(e)[:300]})
        return {"ok": False, "package": str(path),
                "error": f"verify failed: {e}"[:300], "checks": checks}


def import_pack(path, target_domain, expected_revision=None):
    """Import a verified package into a target domain. The pack is parsed
    ONCE by _read_pack (the same verified snapshot is consumed — the
    path is never re-opened). Refuses (raising PackError, importing
    nothing) on any structural, integrity, version or revision-conflict
    failure.

    Trust downgrade (RC1 hardening): a package is untrusted input.
    - Every newly imported unit that is not REVOKED/QUARANTINED lands as
      CANDIDATE with epistemic_status UNVERIFIED, validation_status
      NOT_TESTED, verification_kind UNKNOWN; the original descriptors
      are preserved under `imported_original_status`. A VALIDATED row in
      a pack is a claim, never evidence — validation must be re-earned
      locally. Package test assertions are never executed.
    - Conflicts: an existing local row always wins (incl. local
      VALIDATED rows), except that a packaged revocation still
      propagates and demotes it.
    - Revocations: every packaged revocation is forced REVOKED in the
      target; a tombstone revocation (unit absent) is preserved as a
      minimal REVOKED row so a later import/commit cannot re-animate it.
    - Evidence travels DOMAIN-SCOPED only: seeds and passed-test
      records are archived in imported_pack_evidence.json inside the
      target domain — nothing is installed into the globally trusted
      seeds/ or runs/ namespaces.
    - The source-adapter hint is recorded only when the package's domain
      is a stock adapter (core.domain.STOCK_DOMAIN_ADAPTERS); package
      metadata can never steer loading to arbitrary code.

    Write order: all identifiers and managed paths are validated and
    every outgoing object is serialized BEFORE the first mkdir/write;
    then the domain lock (domain_txn) is taken, the existing units,
    ordering and manifest revision are re-read INSIDE the lock, and
    knowledge.jsonl + imported_pack_evidence.json + manifest.json are
    committed together via atomic_write_many behind a single-file
    journal (.txn.json). Guaranteed now: concurrent commits/imports on
    the same domain serialize (no lost update between cooperating
    processes), and a crash mid-import leaves a journal the NEXT domain
    operation rolls forward — for any reader that enters the domain
    lock the three files converge to either the old or the new set,
    never a torn mix; lock-free readers can still observe an
    intermediate set (single files are rename-atomic only) until the
    next domain_txn completes the roll-forward. Remaining bounds: flock is
    advisory (cooperating processes only; a hostile same-UID peer is
    not covered), and power-loss durability is limited to fsync of the
    files and their directories."""
    checks = []
    manifest, units, revocations, seeds, passed_tests = _read_pack(path, checks)
    kind = manifest.get("package_kind", "light")
    carried_seeds = {s["seed_id"]: s for s in seeds}
    carried_tests = {p["test_id"]: p for p in passed_tests}
    # Identifiers and managed paths BEFORE the first mkdir/write.
    target_domain = identifier(target_domain, "domain id")
    d = workspace_path(DOMAINS, target_domain)
    mpath = workspace_path(d, "manifest.json")
    kpath = workspace_path(d, "knowledge.jsonl")
    workspace_path(d, ".lock")
    evpath = workspace_path(d, "imported_pack_evidence.json")
    # No-follow preflight of every destination BEFORE the first read or
    # write below: a linked or non-regular manifest / knowledge file /
    # evidence archive / lock / journal is refused, never written through.
    for dest in (mpath, kpath, evpath, d / ".lock", d / ".txn.json"):
        check_write_target(dest, base=BASE)
    # Revision conflict is checked before any directory is created.
    man = _read_manifest(target_domain)
    if expected_revision is not None and man.get("revision") != expected_revision:
        raise PackError(f"revision conflict: expected {expected_revision}, actual {man.get('revision')}")
    imported, skipped, conflicts, revoked_applied, downgraded = [], [], [], [], []
    provenance = (f"{manifest.get('domain_id')}@{manifest.get('source_revision')} "
                  f"via {Path(path).name}")
    # The domain transaction covers the whole read-modify-write below:
    # existing units, ordering and the manifest revision are re-read
    # under the lock, and the three domain files are committed through
    # one journal (see the docstring for what is and is not covered).
    with domain_txn(d, base=BASE):
        man = _read_manifest(target_domain)
        if expected_revision is not None and man.get("revision") != expected_revision:
            raise PackError(f"revision conflict: expected {expected_revision}, actual {man.get('revision')}")
        existing = {}
        if kpath.exists():
            for ln in kpath.read_text(encoding="utf-8").splitlines():
                if ln.strip():
                    u = json.loads(ln)
                    existing[u.get("knowledge_id")] = u
        for u in units:
            kid = u.get("knowledge_id")
            # Build the imported view of the packaged row first: identical
            # resulting content is skipped (a re-import of the same pack is
            # idempotent); differing existing content always wins.
            nu = dict(u)
            original = {k: nu.get(k) for k in
                        ("zone", "epistemic_status", "validation_status",
                         "verification_kind", "test_ids", "tests")}
            nu["domain_id"] = target_domain
            nu["imported_from"] = provenance
            nu["imported_at"] = _now_iso()
            nu["imported_original_status"] = original
            if nu.get("zone") == "REVOKED":
                pass  # stays revoked (a revocation entry is guaranteed by _read_pack)
            elif nu.get("zone") == "QUARANTINED":
                pass  # quarantine carries over; never upgraded by an import
            else:
                # Everything else — including a packaged VALIDATED — is an
                # unverified CANDIDATE here. Archived assertions are
                # informational, never evidence.
                nu["zone"] = "CANDIDATE"
                nu["epistemic_status"] = "UNVERIFIED"
                nu["validation_status"] = "NOT_TESTED"
                nu["verification_kind"] = "UNKNOWN"
            if kid in existing:
                # Ignore the volatile stamp when comparing content.
                same = {k: v for k, v in existing[kid].items() if k != "imported_at"} \
                       == {k: v for k, v in nu.items() if k != "imported_at"}
                if same:
                    skipped.append(kid)
                else:
                    conflicts.append({"knowledge_id": kid,
                                      "reason": "target already has this id with different content; target kept, package row not imported"})
                continue
            if nu["zone"] == "CANDIDATE" and u.get("zone") != "CANDIDATE":
                downgraded.append(kid)
            existing[kid] = nu
            imported.append(kid)
        # Revocation propagation: every revoked id in the package is forced
        # REVOKED in the target — an active unit from an older package is
        # demoted, never resurrected; an absent unit leaves a tombstone so a
        # later import/commit cannot re-animate it.
        for r in revocations:
            kid = r.get("knowledge_id")
            if kid in existing and existing[kid].get("zone") != "REVOKED":
                existing[kid]["zone"] = "REVOKED"
                existing[kid]["revoked_at"] = r.get("revoked_at") or _now_iso()
                existing[kid]["revoke_reason"] = (f"revocation propagated from package {Path(path).name}: "
                                                  f"{r.get('reason') or 'revoked in source domain'}")
                revoked_applied.append(kid)
            elif kid in existing:
                revoked_applied.append(kid)  # already revoked; stays revoked
            else:
                tombstone = {"knowledge_id": kid, "domain_id": target_domain,
                             "claim": "", "zone": "REVOKED",
                             "revoked_at": r.get("revoked_at") or _now_iso(),
                             "revoke_reason": (f"revocation propagated from package "
                                               f"{Path(path).name}: {r.get('reason') or 'revoked in source domain'}"),
                             "evidence": [], "evidence_ids": [], "test_ids": [],
                             "epistemic_status": "UNVERIFIED",
                             "validation_status": "NOT_TESTED",
                             "imported_from": provenance, "imported_at": _now_iso()}
                existing[kid] = tombstone
                revoked_applied.append(kid)
        # Domain-scoped evidence archive: portable seed records + passed-test
        # attestations are informational context for the local owner — they
        # never enter the globally trusted seeds/ or runs/ namespaces.
        evidence_archive = {
            "archive": "imported_pack_evidence", "package": str(path),
            "imported_from": provenance, "imported_at": _now_iso(),
            "note": ("untrusted package records kept for diagnostics only; "
                     "they are not evidence and no packaged test was executed"),
            "seeds": [dict(s, imported_from_package=provenance)
                      for s in (carried_seeds[k] for k in sorted(carried_seeds))],
            "passed_tests": [dict(p, imported_from_package=provenance)
                             for p in (carried_tests[t] for t in sorted(carried_tests))]}
        # Serialize ALL outgoing data before the first write.
        if kpath.exists():
            old_order = [json.loads(ln).get("knowledge_id") for ln in
                         kpath.read_text(encoding="utf-8").splitlines() if ln.strip()]
        else:
            old_order = []
        final, seen = [], set()
        for kid in old_order:
            if kid in existing:
                final.append(existing[kid]); seen.add(kid)
        for kid, u in existing.items():
            if kid not in seen:
                final.append(u)
        try:
            knowledge_text = "".join(json.dumps(u, ensure_ascii=False, sort_keys=True,
                                                allow_nan=False) + "\n" for u in final)
        except (ValueError, TypeError) as e:
            raise PackError(f"outgoing data not serializable ({str(e)[:160]}); nothing imported")
        # Source-adapter hint: only ever a stock adapter name — a package
        # cannot steer adapter loading to arbitrary code (see
        # core.domain.load_adapter).
        from core.domain import STOCK_DOMAIN_ADAPTERS, next_revision
        src_domain = manifest.get("domain_id")
        if src_domain in STOCK_DOMAIN_ADAPTERS:
            man.setdefault("adapter_from_domain", src_domain)
        man["revision"] = next_revision(man, final)
        man["version"] = man["revision"]
        man["updated_at"] = _now_iso()
        # Serialize ALL three outgoing documents before the first mkdir —
        # a serialization failure must leave the workspace untouched.
        try:
            evidence_text = json.dumps(evidence_archive, ensure_ascii=False,
                                       indent=2, sort_keys=True, allow_nan=False)
            manifest_text = json.dumps(man, ensure_ascii=False,
                                       indent=2, sort_keys=True, allow_nan=False)
            for t in (knowledge_text, evidence_text, manifest_text):
                t.encode("utf-8")
        except (ValueError, UnicodeEncodeError) as e:
            raise PackError(f"outgoing data not serializable ({str(e)[:160]}); nothing imported")
        atomic_write_many(d, {"knowledge.jsonl": knowledge_text,
                          "imported_pack_evidence.json": evidence_text,
                          "manifest.json": manifest_text}, base=BASE)
    return {"ok": True, "package": str(path), "target_domain": target_domain,
            "source_domain": src_domain,
            "source_revision": manifest.get("source_revision"),
            "format_version": manifest.get("format_version"),
            "package_kind": kind,
            "package_unit_count": len(units),
            "imported": imported, "skipped_already_present": skipped,
            "conflicts_target_kept": conflicts,
            "revocations_applied": revoked_applied,
            "downgraded": downgraded,
            "evidence_archive": str(evpath),
            "note": ("imported units are informational CANDIDATEs; packaged "
                     "tests/assertions were never executed and seeds/ and "
                     "runs/ were not touched"),
            "target_revision": man["revision"],
            "target_unit_count": len(final)}
