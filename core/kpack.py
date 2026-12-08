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
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from core.ioutil import DOMAINS, RUNS, SEEDS, atomic_write, load_json, sha256_text

FORMAT = "autolearn-kpack"
FORMAT_VERSION = 1
SUPPORTED_VERSIONS = (1,)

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
    domain is never modified. Default is a FULL package: the seed manifest
    and passed-test attestations travel with the units, so a receiving
    host can audit the import clean. With light=True only the three base
    files are written; the manifest then records every VALIDATED unit as
    unsupported, and import downgrades them (see import_pack)."""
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
            rec_path = SEEDS / sid / "seed.json"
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
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json",
                   json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True))
        z.writestr("knowledge.jsonl", knowledge_text)
        z.writestr("revocations.json", revocations_text)
        if not light:
            z.writestr("seeds.json", seeds_text)
            z.writestr("passed_tests.json", passed_text)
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


def verify_pack(path):
    """Verify a package WITHOUT importing it. Returns a report dict with
    ok True/False and a checks list; on failure `error` names the reason
    (version or hash mismatch) and no import happens. A full package must
    also contain seeds.json and passed_tests.json, listed in the manifest
    files map with matching hashes and parseable as JSON lists; a light
    package (or an old v1 pack with no package_kind) needs only the three
    base files."""
    path = Path(path)
    checks = []
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            for needed in ("manifest.json", "knowledge.jsonl", "revocations.json"):
                checks.append({"check": f"has {needed}", "pass": needed in names})
            if "manifest.json" not in names:
                return {"ok": False, "package": str(path),
                        "error": "missing manifest.json", "checks": checks}
            manifest = json.loads(z.read("manifest.json").decode("utf-8"))
            checks.append({"check": "format is autolearn-kpack",
                           "pass": manifest.get("format") == FORMAT,
                           "detail": str(manifest.get("format"))})
            ver = manifest.get("format_version")
            if ver in SUPPORTED_VERSIONS:
                checks.append({"check": "format_version supported", "pass": True,
                               "detail": f"v{ver}"})
            elif isinstance(ver, int) and ver < FORMAT_VERSION:
                return {"ok": False, "package": str(path),
                        "error": f"unsupported old format version v{ver} (this executor supports v{FORMAT_VERSION}); refusing import",
                        "checks": checks + [{"check": "format_version supported",
                                             "pass": False, "detail": f"v{ver} is older than supported v{FORMAT_VERSION}"}]}
            else:
                return {"ok": False, "package": str(path),
                        "error": f"format version v{ver} is newer than this executor supports (v{FORMAT_VERSION}); refusing import",
                        "checks": checks + [{"check": "format_version supported",
                                             "pass": False, "detail": f"v{ver}"}]}
            kind = manifest.get("package_kind", "light")
            checks.append({"check": "package_kind known", "pass": kind in ("light", "full"),
                           "detail": str(kind)})
            if kind not in ("light", "full"):
                return {"ok": False, "package": str(path),
                        "error": f"unknown package_kind {kind!r}; refusing import",
                        "checks": checks}
            if kind == "full":
                for needed in ("seeds.json", "passed_tests.json"):
                    present = needed in names
                    listed = needed in (manifest.get("files") or {})
                    checks.append({"check": f"has {needed} (full package)",
                                   "pass": present and listed,
                                   "detail": f"in zip: {present}, in manifest files: {listed}"})
                    if not (present and listed):
                        return {"ok": False, "package": str(path),
                                "error": f"full package missing {needed} (listed in manifest files and present in zip required); refusing import",
                                "checks": checks}
            for fname, want in (manifest.get("files") or {}).items():
                got = sha256_text(z.read(fname).decode("utf-8"))
                checks.append({"check": f"sha256 {fname}", "pass": got == want,
                               "detail": f"manifest {str(want)[:12]}.. computed {got[:12]}.."})
                if got != want:
                    return {"ok": False, "package": str(path),
                            "error": f"integrity failure: {fname} hash mismatch (package tampered or corrupted); refusing import",
                            "checks": checks}
            if kind == "full":
                try:
                    seeds = json.loads(z.read("seeds.json").decode("utf-8"))
                    passed_tests = json.loads(z.read("passed_tests.json").decode("utf-8"))
                except Exception as e:
                    return {"ok": False, "package": str(path),
                            "error": f"full package evidence files unreadable: {e}"[:200],
                            "checks": checks}
                checks.append({"check": "seeds.json is a list",
                               "pass": isinstance(seeds, list),
                               "detail": f"{len(seeds) if isinstance(seeds, list) else '?'} seed records"})
                checks.append({"check": "passed_tests.json is a list",
                               "pass": isinstance(passed_tests, list),
                               "detail": f"{len(passed_tests) if isinstance(passed_tests, list) else '?'} attestations"})
                if not isinstance(seeds, list) or not isinstance(passed_tests, list):
                    return {"ok": False, "package": str(path),
                            "error": "full package evidence files malformed (expected JSON lists); refusing import",
                            "checks": checks}
            units = [json.loads(ln) for ln in
                     z.read("knowledge.jsonl").decode("utf-8").splitlines() if ln.strip()]
            checks.append({"check": "unit_count matches manifest",
                           "pass": len(units) == manifest.get("unit_count"),
                           "detail": f"{len(units)} units"})
            return {"ok": True, "package": str(path), "manifest": manifest,
                    "checks": checks}
    except zipfile.BadZipFile:
        return {"ok": False, "package": str(path),
                "error": "not a valid zip package", "checks": checks}
    except PackError as e:
        raise
    except Exception as e:
        return {"ok": False, "package": str(path),
                "error": f"verify failed: {e}"[:300], "checks": checks}


def import_pack(path, target_domain, expected_revision=None):
    """Import a verified package into a target domain. Refuses (raising
    PackError, importing nothing) on version or integrity failure, and on
    a manifest-revision conflict. Returns an import report dict.

    Evidence handling (RC1-B):
    - Full pack: portable seed records are installed into the host's
      seeds/ (sanitized at export; a real local record is never
      overwritten — a differing local record is kept and the clash is
      reported), and passed-test attestations are installed as the
      domain-scoped imported_passed_steps.json (never into runs/ — no
      fake run history). A VALIDATED unit whose evidence is not fully
      carried is downgraded to CANDIDATE / UNVERIFIED with a named
      reason; its test_ids are kept, so the audit still shows the gap.
    - Light pack: no evidence travels, so every imported VALIDATED unit
      is downgraded the same way. CANDIDATE / QUARANTINED / REVOKED
      units are never upgraded by an import."""
    verdict = verify_pack(path)
    if not verdict.get("ok"):
        raise PackError(verdict.get("error", "package verification failed"))
    manifest = verdict["manifest"]
    kind = manifest.get("package_kind", "light")
    with zipfile.ZipFile(path) as z:
        units = [json.loads(ln) for ln in
                 z.read("knowledge.jsonl").decode("utf-8").splitlines() if ln.strip()]
        revocations = json.loads(z.read("revocations.json").decode("utf-8"))
        carried_seeds = {}
        carried_tests = {}
        if kind == "full":
            for s in json.loads(z.read("seeds.json").decode("utf-8")):
                if isinstance(s, dict) and s.get("seed_id"):
                    carried_seeds[s["seed_id"]] = s
            for p in json.loads(z.read("passed_tests.json").decode("utf-8")):
                if isinstance(p, dict) and p.get("test_id"):
                    carried_tests[p["test_id"]] = p
    d = DOMAINS / target_domain
    d.mkdir(parents=True, exist_ok=True)
    mpath = d / "manifest.json"
    man = _read_manifest(target_domain)
    if expected_revision is not None and man.get("revision") != expected_revision:
        raise PackError(f"revision conflict: expected {expected_revision}, actual {man.get('revision')}")
    kpath = d / "knowledge.jsonl"
    existing = {}
    if kpath.exists():
        for ln in kpath.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                u = json.loads(ln)
                existing[u.get("knowledge_id")] = u
    imported, skipped, conflicts, revoked_applied, downgraded = [], [], [], [], []
    provenance = (f"{manifest.get('domain_id')}@{manifest.get('source_revision')} "
                  f"via {Path(path).name}")
    for u in units:
        kid = u.get("knowledge_id")
        if kid in existing:
            if existing[kid] == u:
                skipped.append(kid)
            else:
                conflicts.append({"knowledge_id": kid,
                                  "reason": "target already has this id with different content; target kept, package row not imported"})
            continue
        u = dict(u)
        u["domain_id"] = target_domain
        u["imported_from"] = provenance
        u["imported_at"] = _now_iso()
        if u.get("zone") == "VALIDATED":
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
                missing = list(dict.fromkeys(missing))
                u["zone_before_downgrade"] = "VALIDATED"
                u["zone"] = "CANDIDATE"
                u["validation_status"] = "UNVERIFIED"
                u["verification_kind"] = "UNKNOWN"
                u["downgrade_reason"] = ("imported VALIDATED unit lacks portable "
                                         "evidence: " + "; ".join(missing))
                u["downgraded_on_import"] = provenance
                downgraded.append({"knowledge_id": kid, "missing": missing})
        existing[kid] = u
        imported.append(kid)
    # Revocation propagation: every revoked id in the package is forced
    # REVOKED in the target — an active unit from an older package is
    # demoted, never resurrected.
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
    # Install portable seed records (host-global seeds/). A real local
    # record is never overwritten: identical content_hash -> already
    # present; anything else -> local kept, clash reported.
    seeds_installed, seeds_present, seed_conflicts = [], [], []
    for sid in sorted(carried_seeds):
        entry = dict(carried_seeds[sid])
        entry["imported_from_package"] = provenance
        entry["imported_at"] = _now_iso()
        target = SEEDS / sid / "seed.json"
        if target.exists():
            try:
                local = load_json(target)
            except Exception:
                local = {}
            lh, rh = local.get("content_hash"), entry.get("content_hash")
            if (lh and rh and lh == rh) or (
                    local.get("imported_from_package")
                    and local.get("content_hash") == rh
                    and local.get("seed_id") == sid):
                seeds_present.append(sid)
            else:
                seed_conflicts.append({"seed_id": sid,
                                       "reason": "a different local seed record already exists; local record kept, package record not installed"})
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(target, entry)
            seeds_installed.append(sid)
    # Install passed-test attestations (domain-scoped file, never runs/).
    attest_installed = []
    if carried_tests:
        attest = []
        for tid in sorted(carried_tests):
            rec = dict(carried_tests[tid])
            rec["imported_from_package"] = provenance
            rec["imported_at"] = _now_iso()
            attest.append(rec)
        ipath = d / "imported_passed_steps.json"
        merged = {}
        if ipath.exists():
            try:
                for r in load_json(ipath):
                    if isinstance(r, dict) and r.get("test_id"):
                        merged[r["test_id"]] = r
            except Exception:
                pass
        for r in attest:
            merged[r["test_id"]] = r
        atomic_write(ipath, [merged[k] for k in sorted(merged)])
        attest_installed = sorted(carried_tests)
    # Preserve original file order, append new rows last.
    if kpath.exists():
        old_order = [json.loads(ln).get("knowledge_id") for ln in
                     kpath.read_text(encoding="utf-8").splitlines() if ln.strip()]
    else:
        old_order = []
    final = []
    seen = set()
    for kid in old_order:
        if kid in existing:
            final.append(existing[kid]); seen.add(kid)
    for kid, u in existing.items():
        if kid not in seen:
            final.append(u)
    kpath.write_text("".join(json.dumps(u, ensure_ascii=False, sort_keys=True) + "\n"
                             for u in final), encoding="utf-8")
    # Record the source adapter identity on the target manifest so the
    # ported domain can be audited / regressed / promoted with the correct
    # adapter in its new home (see core.domain.load_adapter). The hint is
    # consulted only when the target has no adapter of its own; it never
    # overrides one.
    man.setdefault("adapter_from_domain", manifest.get("domain_id"))
    man["revision"] = man.get("revision", 0) + 1
    man["version"] = man["revision"]
    man["updated_at"] = _now_iso()
    atomic_write(mpath, man)
    return {"ok": True, "package": str(path), "target_domain": target_domain,
            "source_domain": manifest.get("domain_id"),
            "source_revision": manifest.get("source_revision"),
            "format_version": manifest.get("format_version"),
            "package_kind": kind,
            "imported": imported, "skipped_already_present": skipped,
            "conflicts_target_kept": conflicts,
            "revocations_applied": revoked_applied,
            "downgraded": downgraded,
            "seeds_installed": seeds_installed,
            "seeds_already_present": seeds_present,
            "seed_conflicts": seed_conflicts,
            "passed_tests_installed": attest_installed,
            "target_revision": man["revision"],
            "target_unit_count": len(final)}
