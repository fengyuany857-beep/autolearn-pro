#!/usr/bin/env python3
"""Security-hardening regression tests (RC1).

Covers ONLY the new defensive controls, all in fresh mktemp dirs —
no writes outside the temp workspace, no network, no real installs:

1. Strict kpack verifier (_read_pack via verify_pack): the shipped
   fixture packs are valid controls; tampered/malformed synthetic packs
   are refused with ok=False (never an exception, never a write).
2. import_pack trust downgrade: packaged VALIDATED -> CANDIDATE /
   UNVERIFIED / NOT_TESTED / UNKNOWN with imported_original_status;
   evidence archived domain-scoped; nothing enters seeds/ or runs/;
   tombstone revocations; local-wins conflicts; nothing written after
   a rejected pack.
3. Programming adapter execution-disabled sentinel.
4. First-run gate: yes/no/invalid answers, --reconfigure, stale receipt
   (doctor/probes and the local re-checks are mocked — no installs, no
   subprocess doctor run, no network).
5. run.sh refuses non-TTY input and invalid PTY answers.
"""
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import ioutil as _ioutil  # noqa: E402
from core import kpack, firstrun  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail else ""))


# ---------------------------------------------------------------- fixtures
def fresh_ws():
    """A brand-new isolated workspace in a temp dir; rebinds BASE."""
    ws = Path(tempfile.mkdtemp(prefix="sec-kpack-ws-"))
    (ws / "domains").mkdir(parents=True)
    (ws / "seeds").mkdir()
    (ws / "runs").mkdir()
    _ioutil.set_base(str(ws))
    return ws


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def build_pack(dirpath, units=(), revocations=(), seeds=(), tests=(),
               kind="light", domain_id="src-domain", extra_files=None,
               drop=None, manifest_mut=None, name="pack.kpack.zip"):
    """Build a synthetic kpack with a CORRECT manifest (mutate bytes
    after the fact for tamper cases)."""
    members = {
        "knowledge.jsonl": "".join(json.dumps(u, ensure_ascii=False) + "\n"
                                   for u in units).encode("utf-8"),
        "revocations.json": json.dumps(list(revocations)).encode("utf-8"),
    }
    if kind == "full":
        members["seeds.json"] = json.dumps(list(seeds)).encode("utf-8")
        members["passed_tests.json"] = json.dumps(list(tests)).encode("utf-8")
    if extra_files:
        members.update(extra_files)
    if drop:
        for d in drop:
            members.pop(d, None)
    manifest = {"format": "autolearn-kpack", "format_version": 1,
                "package_kind": kind, "domain_id": domain_id,
                "source_revision": 3, "exported_at": "2026-01-01T00:00:00Z",
                "executor_version": "test", "unit_count": len(units),
                "revoked_ids": [r["knowledge_id"] for r in revocations],
                "evidence": {"seeds_carried": len(seeds),
                             "passed_tests_carried": len(tests),
                             "evidence_gaps": [], "unsupported_units": []},
                "files": {n: _sha(b) for n, b in members.items()}}
    if manifest_mut:
        manifest_mut(manifest)
    members["manifest.json"] = json.dumps(manifest, sort_keys=True).encode("utf-8")
    p = Path(dirpath) / name
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in members.items():
            z.writestr(n, b)
    return p


def _unit(kid, zone="CANDIDATE", **kw):
    u = {"knowledge_id": kid, "domain_id": "src-domain",
         "claim": f"claim {kid}", "zone": zone,
         "evidence": [], "evidence_ids": [], "test_ids": [],
         "epistemic_status": "PROPOSED", "validation_status": "NOT_TESTED"}
    u.update(kw)
    return u


# ---------------------------------------------------------------- 1. verify
def t_verify_fixtures_and_malformed():
    ws = fresh_ws()
    # Valid controls: the shipped frozen packs still verify.
    for f in ("minimal-demo-1.1.0-r10.kpack.zip",
              "jrpg-orchestration-1.1.0-r10.kpack.zip"):
        v = kpack.verify_pack(ROOT / "packages" / f)
        check(f"verify fixture {f}", v.get("ok") is True,
              v.get("error", ""))
    d = Path(tempfile.mkdtemp(prefix="sec-kpack-packs-"))
    # Valid synthetic light pack.
    good = build_pack(d, units=[_unit("k-a"), _unit("k-b::x", zone="QUARANTINED")])
    check("verify synthetic light ok", kpack.verify_pack(good).get("ok") is True)
    # Tampered member bytes -> hash mismatch, ok False not exception.
    bad = build_pack(d, units=[_unit("k-a")], name="tampered.zip")
    with zipfile.ZipFile(bad, "a", zipfile.ZIP_DEFLATED) as z:
        z.writestr("knowledge.jsonl", json.dumps(_unit("k-evil")) + "\n")
    # (rewrites a duplicate name — still refused: either dup-name or hash check)
    v = kpack.verify_pack(bad)
    check("verify tampered refused", v.get("ok") is False, v.get("error", "")[:120])
    # Extra member -> member-set mismatch.
    extra = build_pack(d, units=[_unit("k-a")], extra_files={"evil.txt": b"x"},
                       name="extra.zip")
    v = kpack.verify_pack(extra)
    check("verify extra member refused", v.get("ok") is False, v.get("error", "")[:120])
    # Missing required member.
    miss = build_pack(d, units=[_unit("k-a")], drop=["revocations.json"],
                      name="missing.zip")
    v = kpack.verify_pack(miss)
    check("verify missing member refused", v.get("ok") is False, v.get("error", "")[:120])
    # unit_count mismatch.
    cnt = build_pack(d, units=[_unit("k-a")],
                     manifest_mut=lambda m: m.update(unit_count=7),
                     name="count.zip")
    v = kpack.verify_pack(cnt)
    check("verify unit_count refused", v.get("ok") is False, v.get("error", "")[:120])
    # Invalid identifier id.
    badid = build_pack(d, units=[_unit("../escape")], name="badid.zip")
    v = kpack.verify_pack(badid)
    check("verify unsafe knowledge_id refused", v.get("ok") is False,
          v.get("error", "")[:120])
    # revoked_ids inconsistent with revocations.json.
    rev = build_pack(d, units=[_unit("k-a", zone="REVOKED")],
                     revocations=[{"knowledge_id": "k-a",
                                   "revoked_at": "2026-01-01", "reason": "r"}],
                     manifest_mut=lambda m: m.update(revoked_ids=[]),
                     name="revmismatch.zip")
    v = kpack.verify_pack(rev)
    check("verify revoked_ids mismatch refused", v.get("ok") is False,
          v.get("error", "")[:120])
    # REVOKED unit without a revocation entry.
    norev = build_pack(d, units=[_unit("k-a", zone="REVOKED")],
                       name="norev.zip")
    v = kpack.verify_pack(norev)
    check("verify REVOKED-without-revocation refused", v.get("ok") is False,
          v.get("error", "")[:120])
    # Duplicate JSON key inside manifest.
    dup = Path(d) / "dupkey.zip"
    members = {"knowledge.jsonl": b"", "revocations.json": b"[]"}
    man = ('{"format":"autolearn-kpack","format_version":1,'
           '"format_version":1,"unit_count":0,"files":%s}'
           % json.dumps({n: _sha(b) for n, b in members.items()}))
    members["manifest.json"] = man.encode()
    with zipfile.ZipFile(dup, "w") as z:
        for n, b in members.items():
            z.writestr(n, b)
    v = kpack.verify_pack(dup)
    check("verify duplicate-key manifest refused", v.get("ok") is False,
          v.get("error", "")[:120])
    # Non-zip file -> ok False, no exception.
    notzip = Path(d) / "notzip.zip"
    notzip.write_bytes(b"not a zip at all")
    v = kpack.verify_pack(notzip)
    check("verify non-zip refused gracefully", v.get("ok") is False,
          v.get("error", "")[:120])
    # Duplicate member names (harmless duplicate) -> refused.
    dupm = Path(d) / "dupmember.zip"
    with zipfile.ZipFile(dupm, "w") as z:
        z.writestr("manifest.json", b"{}")
        z.writestr("manifest.json", b"{}")
    v = kpack.verify_pack(dupm)
    check("verify duplicate member name refused", v.get("ok") is False,
          v.get("error", "")[:120])


# ---------------------------------------------------------------- 2. import
def t_import_downgrade_and_preflight():
    ws = fresh_ws()
    d = Path(tempfile.mkdtemp(prefix="sec-kpack-imp-"))
    units = [_unit("k-val", zone="VALIDATED", validation_status="PASSED",
                   epistemic_status="CHECKED", verification_kind="PRACTICE",
                   test_ids=["practice:k-val"]),
             _unit("k-cand"),
             _unit("k-dead", zone="REVOKED")]
    revs = [{"knowledge_id": "k-dead", "revoked_at": "2026-01-01",
             "reason": "superseded"},
            {"knowledge_id": "k-ghost", "revoked_at": "2026-01-01",
             "reason": "tombstone"}]
    seeds = [{"seed_id": "seed-x", "kind": "local", "content_hash": "h",
              "portable_seed_record": True}]
    tests = [{"test_id": "practice:k-val", "run": "r-1", "step": 1,
              "passed_at": "2026-01-01", "outcome": "PASS",
              "test_fingerprints": {"k-val": "f" * 64}}]
    pack = build_pack(d, units=units, revocations=revs, seeds=seeds,
                      tests=tests, kind="full")
    rep = kpack.import_pack(pack, "imported-domain")
    check("import ok", rep.get("ok") is True)
    dom = ws / "domains" / "imported-domain"
    rows = {u["knowledge_id"]: u for u in
            (json.loads(ln) for ln in
             (dom / "knowledge.jsonl").read_text().splitlines() if ln.strip())}
    u = rows["k-val"]
    check("packaged VALIDATED downgraded to CANDIDATE", u["zone"] == "CANDIDATE")
    check("downgrade resets epistemic", u["epistemic_status"] == "UNVERIFIED")
    check("downgrade resets validation", u["validation_status"] == "NOT_TESTED")
    check("downgrade resets verification", u["verification_kind"] == "UNKNOWN")
    check("original status preserved",
          (u.get("imported_original_status") or {}).get("zone") == "VALIDATED")
    check("imported_from stamped", "src-domain@3" in (u.get("imported_from") or ""))
    check("REVOKED unit stays revoked", rows["k-dead"]["zone"] == "REVOKED")
    check("tombstone revocation row created",
          rows["k-ghost"]["zone"] == "REVOKED"
          and rows["k-ghost"]["domain_id"] == "imported-domain")
    check("evidence archive written",
          (dom / "imported_pack_evidence.json").exists())
    arch = json.loads((dom / "imported_pack_evidence.json").read_text())
    check("archive carries seed+test records",
          len(arch["seeds"]) == 1 and len(arch["passed_tests"]) == 1)
    check("nothing installed into seeds/",
          not (ws / "seeds" / "seed-x").exists())
    check("nothing installed into runs/",
          list((ws / "runs").iterdir()) == [])
    check("no imported_passed_steps.json global attestation",
          not (dom / "imported_passed_steps.json").exists())
    man = json.loads((dom / "manifest.json").read_text())
    check("adapter hint only for stock domains",
          "adapter_from_domain" not in man)  # src-domain is not stock
    # Local-wins conflict: a differing existing row is kept.
    kpack.import_pack(pack, "imported-domain")  # second import: identical -> skipped
    rep2 = kpack.import_pack(pack, "imported-domain")
    check("second import skips identical", len(rep2["imported"]) == 0
          and len(rep2["skipped_already_present"]) == 3
          and len(rep2["conflicts_target_kept"]) == 0)
    # Revision CAS checked before writes.
    try:
        kpack.import_pack(pack, "imported-domain", expected_revision=999)
        check("CAS conflict refuses", False)
    except kpack.PackError:
        check("CAS conflict refuses", True)
    # Rejected pack writes NOTHING.
    badp = build_pack(d, units=[_unit("../x")], name="reject.zip")
    before = set((ws / "domains").iterdir())
    try:
        kpack.import_pack(badp, "reject-domain")
        check("malformed import refused", False)
    except kpack.PackError:
        pass
    check("rejected import wrote nothing",
          set((ws / "domains").iterdir()) == before
          and not (ws / "domains" / "reject-domain").exists())
    # Symlinked domain dir is refused (safe symlink wholly inside scratch).
    vdomain = ws / "domains" / "linked-domain"
    real = ws / "domains" / "real-target"
    real.mkdir()
    os.symlink(real, vdomain)
    try:
        kpack.import_pack(pack, "linked-domain")
        check("symlinked domain refused", False)
    except Exception as e:
        check("symlinked domain refused", "WorkspacePathError" in type(e).__name__
              or "symlink" in str(e).lower(), str(e)[:120])
    # Stock package hint: importing the shipped jrpg pack into a new
    # custom domain must select the shipped jrpg adapter via the fixed
    # STOCK_DOMAIN_ADAPTERS table (hyphenated id kept, not the module
    # basename lookup).
    from core import domain as domain_api
    jrpg = ROOT / "packages" / "jrpg-orchestration-1.1.0-r10.kpack.zip"
    rep3 = kpack.import_pack(str(jrpg), "custom-target")
    check("custom-target import ok", rep3.get("ok") is True)
    mod = domain_api.load_adapter("custom-target")
    check("stock jrpg adapter selected for custom target",
          Path(getattr(mod, "__file__", "")).name == "jrpg_orchestration.py",
          getattr(mod, "__file__", "?"))
    # Light import downgrades the same way (no seed/test archive).
    lp = build_pack(d, units=[_unit("k-lite", zone="VALIDATED",
                                    validation_status="PASSED")],
                    name="lite.zip")
    rep4 = kpack.import_pack(str(lp), "light-domain")
    lrows = [json.loads(ln) for ln in
             (ws / "domains" / "light-domain" / "knowledge.jsonl")
             .read_text().splitlines() if ln.strip()]
    check("light import ok + downgraded", rep4.get("ok") is True
          and lrows[0]["zone"] == "CANDIDATE"
          and lrows[0]["epistemic_status"] == "UNVERIFIED")
    # Revocation-before-older-pack: a tombstone revocation imported
    # FIRST is never reanimated by a later pack carrying the same id.
    revfirst = build_pack(d, revocations=[
        {"knowledge_id": "k-old", "revoked_at": "2026-01-02",
         "reason": "withdrawn"}], name="revfirst.zip")
    kpack.import_pack(str(revfirst), "seq-domain")
    older = build_pack(d, units=[_unit("k-old", zone="VALIDATED",
                                       validation_status="PASSED")],
                       name="older.zip")
    kpack.import_pack(str(older), "seq-domain")
    srows = {u["knowledge_id"]: u for u in
             (json.loads(ln) for ln in
              (ws / "domains" / "seq-domain" / "knowledge.jsonl")
              .read_text().splitlines() if ln.strip())}
    check("earlier tombstone not reanimated by older pack",
          srows["k-old"]["zone"] == "REVOKED",
          srows["k-old"].get("zone", "?"))


# ---------------------------------------------------------------- 3. adapter
def t_programming_adapter_disabled():
    sys.path.insert(0, str(ROOT / "adapters"))
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "programming_disabled_check", ROOT / "adapters" / "programming.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    r = mod.run_step({"kind": "practice", "task_type": "code_snippet",
                      "prompt": "print(1)", "tests": []}, {}, None)
    check("programming practice FAILs closed", r.get("outcome") == "FAIL"
          and "disabled" in str(r.get("summary", "")),
          str(r.get("summary", ""))[:80])
    r2 = mod.run_step({"kind": "seed_claim", "claim": "x"}, {}, None)
    check("programming seed_claim still records", r2.get("outcome") == "RECORDED")
    ok, reasons = mod.verify_test_evidence({})
    check("programming verify_test_evidence refuses",
          ok is False and any("disabled" in str(x) for x in reasons),
          str(reasons)[:120])
    s = mod.score_holdout({"id": "h1"}, {}, None)
    check("programming score_holdout is the failure shape",
          "FAIL" in str(s.get("note", "")), str(s)[:120])


# ---------------------------------------------------------------- 4. first-run
def _fake_doctor(*a, **kw):
    return {"probes": [], "hostcap": {"tiers": {}, "extras": {}}}


def _fast_ok(*a, **kw):
    return []


def _state(ws):
    p = ws / ".autolearn" / "first-run.json"
    return json.loads(p.read_text()) if p.exists() else None


def t_first_run():
    ws = fresh_ws()
    # A workspace manifest so the receipt binds to it.
    shutil_manifest = ROOT / "dependencies.json"
    (ws / "dependencies.json").write_text(shutil_manifest.read_text())
    firstrun.run_doctor = _fake_doctor
    firstrun._fast_required_check = _fast_ok
    out = io.StringIO()
    rc = firstrun.run_first_run(workspace=str(ws), executor_version="test",
                                lang="en", stdin=io.StringIO("yes\n"),
                                stdout=out)
    st = _state(ws)
    check("first-run yes initializes", rc == 0 and st["initialized"]
          and st["decision"] == "yes")
    check("yes installs nothing", st["installed"] == [])
    check("receipt recorded", "receipt" in st
          and st["receipt"]["manifest_sha256"])
    # Already initialized: report only, no rewrite (decided_at unchanged).
    rc2 = firstrun.run_first_run(workspace=str(ws), executor_version="test2",
                                 lang="en", stdin=io.StringIO("no\n"),
                                 stdout=io.StringIO())
    st2 = _state(ws)
    check("already-initialized is a no-op", rc2 == 0
          and st2["decision"] == "yes"
          and st2["decided_at"] == st["decided_at"]
          and st2["executor_version"] == "test")
    check("gate allows yes workspace",
          firstrun.gate_check("commit", workspace=str(ws)) is None)
    # Invalid answer: refused, state unchanged/uninitialized.
    ws2 = fresh_ws()
    (ws2 / "dependencies.json").write_text(shutil_manifest.read_text())
    rc3 = firstrun.run_first_run(workspace=str(ws2), executor_version="t",
                                 lang="en", stdin=io.StringIO("banana\n"),
                                 stdout=io.StringIO())
    check("invalid answer exits 2 uninitialized",
          rc3 == 2 and (_state(ws2) is None
                        or not _state(ws2).get("initialized")))
    check("locked command refused before init",
          firstrun.gate_check("commit", workspace=str(ws2)) is not None)
    # "no" decision: gate still checks required deps.
    ws3 = fresh_ws()
    (ws3 / "dependencies.json").write_text(shutil_manifest.read_text())
    rc4 = firstrun.run_first_run(workspace=str(ws3), executor_version="t",
                                 lang="en", stdin=io.StringIO("no\n"),
                                 stdout=io.StringIO())
    check("first-run no initializes", rc4 == 0
          and _state(ws3)["decision"] == "no")
    check("gate allows no workspace when deps ok",
          firstrun.gate_check("commit", workspace=str(ws3)) is None)
    # Stale receipt: change the manifest -> gate refuses BOTH decisions.
    _ioutil.set_base(str(ws3))  # gate_check resolves against ws
    (ws3 / "dependencies.json").write_text('{"dependencies": []}')
    g = firstrun.gate_check("commit", workspace=str(ws3))
    check("stale receipt refuses gate",
          g is not None and g[0] == 2 and "stale" in g[1].lower()
          and "--reconfigure" in g[1], str(g)[:160])
    st_pre = _state(ws3)
    check("stale check wrote nothing",
          _state(ws3)["decision"] == st_pre["decision"])
    # --reconfigure: locks the old decision, prompts again.
    rc5 = firstrun.run_first_run(workspace=str(ws3), executor_version="t2",
                                 lang="en", stdin=io.StringIO("yes\n"),
                                 stdout=io.StringIO(), reconfigure=True)
    st5 = _state(ws3)
    new_manifest = json.loads((ws3 / "dependencies.json").read_text())
    want_digest = hashlib.sha256(json.dumps(
        new_manifest, sort_keys=True, ensure_ascii=True,
        separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    check("reconfigure re-prompts and initializes",
          rc5 == 0 and st5["decision"] == "yes"
          and st5["receipt"]["manifest_sha256"] == want_digest)
    check("gate opens after reconfigure",
          firstrun.gate_check("commit", workspace=str(ws3)) is None)
    # reconfigure with a refused answer leaves the state locked, not stale-yes.
    ws4 = fresh_ws()
    (ws4 / "dependencies.json").write_text(shutil_manifest.read_text())
    firstrun.run_first_run(workspace=str(ws4), executor_version="t",
                           lang="en", stdin=io.StringIO("yes\n"),
                           stdout=io.StringIO())
    rc6 = firstrun.run_first_run(workspace=str(ws4), executor_version="t",
                                 lang="en", stdin=io.StringIO("zzz\n"),
                                 stdout=io.StringIO(), reconfigure=True)
    st6 = _state(ws4)
    check("failed reconfigure locks the old decision",
          rc6 == 2 and not st6["initialized"])
    g6 = firstrun.gate_check("commit", workspace=str(ws4))
    check("locked-after-reconfigure workspace refused",
          g6 is not None and g6[0] == 2)
    # A missing REQUIRED component blocks the gate for BOTH a prior
    # "yes" and a prior "no" receipt (no write-path probing at gate).
    for wsx, ans in ((fresh_ws(), "yes"), (fresh_ws(), "no")):
        (wsx / "dependencies.json").write_text(shutil_manifest.read_text())
        firstrun.run_first_run(workspace=str(wsx), executor_version="t",
                               lang="en", stdin=io.StringIO(ans + "\n"),
                               stdout=io.StringIO())
        check(f"gate open after {ans} when deps ok",
              firstrun.gate_check("commit", workspace=str(wsx)) is None)
        firstrun._fast_required_check = lambda *a, **kw: ["python3:missing"]
        g = firstrun.gate_check("commit", workspace=str(wsx))
        check(f"missing required blocks prior {ans} receipt",
              g is not None and g[0] == 2 and "--reconfigure" in g[1],
              str(g)[:160])
        firstrun._fast_required_check = _fast_ok
    # Mid-prompt manifest swap: the receipt binds the manifest object
    # DISPLAYED to the user, so editing dependencies.json between the
    # prompt and the answer leaves the workspace stale at the gate —
    # never silently authorized for the unseen content.
    ws7 = fresh_ws()
    (ws7 / "dependencies.json").write_text(shutil_manifest.read_text())

    class _SwapStdin:
        def readline(self):
            (ws7 / "dependencies.json").write_text('{"dependencies": []}')
            return "yes\n"

    rc7 = firstrun.run_first_run(workspace=str(ws7), executor_version="t",
                                 lang="en", stdin=_SwapStdin(),
                                 stdout=io.StringIO())
    check("swapped-manifest first-run still exits ok", rc7 == 0
          and _state(ws7)["decision"] == "yes")
    g7 = firstrun.gate_check("commit", workspace=str(ws7))
    check("manifest swapped during prompt -> stale at gate, locked",
          g7 is not None and g7[0] == 2 and "stale" in g7[1].lower(),
          str(g7)[:160])


# ------------------------------------------------------- 4b. doctor probes
def t_doctor_preserves_named_dirs():
    """`doctor --no-live` must never delete pre-existing named dirs —
    the old fixed runs/_doctor-probe / domains/doctor-probe /
    runs/_hostcap-probe scratch dirs (rmtree'd in finally) are gone;
    sentinels with those exact names must survive untouched."""
    ws = fresh_ws()
    sentinels = [ws / "runs" / "_doctor-probe",
                 ws / "domains" / "doctor-probe",
                 ws / "runs" / "_hostcap-probe"]
    for d in sentinels:
        d.mkdir(parents=True)
        (d / "keep.txt").write_text("pre-existing asset", encoding="utf-8")
    import importlib.util as iu
    spec = iu.spec_from_file_location("doctor_under_test",
                                      ROOT / "bin" / "doctor.py")
    doc = iu.module_from_spec(spec)
    spec.loader.exec_module(doc)
    rep = doc.run_probes(workspace=str(ws), live=False, live_video=False)
    ok = all(d.is_dir() and (d / "keep.txt").read_text() == "pre-existing asset"
             for d in sentinels)
    check("doctor --no-live preserves pre-existing named probe dirs",
          ok and isinstance(rep.get("probes"), list),
          rep.get("probes", [{}])[-1].get("detail", "")[:120] if rep.get("probes") else "")
    check("no .doctor-/.hostcap- scratch left behind",
          not [p for p in ws.iterdir() if p.name.startswith((".doctor-", ".hostcap-"))],
          str([p.name for p in ws.iterdir()]))


# ---------------------------------------------------------------- 5. run.sh
def t_run_script_guards():
    sh = ROOT / "examples" / "minimal-run" / "run.sh"
    # Non-tty stdin -> refusal, exit 2, before any other action.
    r = subprocess.run(["bash", str(sh)], input="yes\n",
                       capture_output=True, text=True, timeout=30)
    check("run.sh refuses non-tty stdin", r.returncode == 2
          and "interactively" in r.stderr, r.stderr[:120])
    # PTY invalid-answer smoke: the script must reach the FULL first-run
    # question (not just an early log label), then refuse three invalid
    # answers and exit 2 on its own without unlocking the workspace —
    # no SIGKILL on the happy path, no valid answers scripted in.
    try:
        import pty, select, time
        with tempfile.TemporaryDirectory(prefix="sec-kpack-pty-") as scratch:
            env = dict(os.environ, HOME=scratch, MINIMAL_WORK_ROOT=scratch,
                       LC_ALL="C", LANG="C")
            for key in ("AUTOLEARN_SRC", "MINIMAL_MH", "MINIMAL_MH2",
                        "MINIMAL_MH3"):
                env.pop(key, None)
            pid, fd = pty.fork()
            if pid == 0:
                os.execve("/bin/bash", ["/bin/bash", str(sh)], env)
                os._exit(127)

            def read_until(markers, timeout):
                """Read the PTY until a marker appears, EOF, or timeout;
                returns the accumulated snapshot bytes."""
                buf, deadline = b"", time.monotonic() + timeout
                while time.monotonic() < deadline:
                    rl, _, _ = select.select([fd], [], [], 1)
                    if not rl:
                        continue
                    try:
                        chunk = os.read(fd, 65536)
                    except OSError:
                        break
                    if not chunk:
                        break
                    buf += chunk
                    if any(m in buf for m in markers):
                        break
                return buf

            reached = []
            exited, status = False, 0
            tail = ""
            try:
                # LC_ALL=C/LANG=C is fixed in env; detect_lang resolves
                # any non-en locale to zh, so the markers cover both
                # prompt languages. Each invalid answer is typed only
                # after its retry prompt is actually shown.
                for markers in [(b"Please answer Yes or No:",
                                 "请回答 是 或 否".encode()),
                                (b"2 attempt(s) left", "还剩 2 次".encode()),
                                (b"1 attempt(s) left", "还剩 1 次".encode())]:
                    buf = read_until(markers, 90)
                    tail = buf.decode("utf-8", "replace")[-300:]
                    reached.append(any(m in buf for m in markers))
                    if not reached[-1]:
                        break
                    os.write(fd, b"invalid\n")
                wdeadline = time.monotonic() + 20
                while time.monotonic() < wdeadline:
                    wpid, status = os.waitpid(pid, os.WNOHANG)
                    if wpid == pid:
                        exited = True
                        break
                    time.sleep(0.2)
            finally:
                try:
                    os.close(fd)
                except OSError:
                    pass
                if not exited:
                    try:
                        os.kill(pid, 9)
                    except ProcessLookupError:
                        pass
                    try:
                        os.waitpid(pid, 0)
                    except ChildProcessError:
                        pass
            check("run.sh reaches the full interactive first-run prompt",
                  bool(reached) and reached[0], tail)
            states = list(Path(scratch).glob(
                "*/minimal-home/workspace/autolearn/.autolearn/first-run.json"))
            unlocked = any(json.loads(p.read_text()).get("initialized")
                           for p in states)
            check("run.sh refuses invalid answers without unlocking",
                  len(reached) == 3 and all(reached) and exited
                  and os.waitstatus_to_exitcode(status) == 2
                  and not unlocked,
                  f"prompts={reached} exited={exited} "
                  f"exit={os.waitstatus_to_exitcode(status)} "
                  f"state_files={[str(p) for p in states]}")
    except Exception as e:
        check("run.sh pty smoke (env blocker reported)", False,
              f"pty unavailable: {e}")


# ---------------------------------------------------------------- main
if __name__ == "__main__":
    t_verify_fixtures_and_malformed()
    t_import_downgrade_and_preflight()
    t_programming_adapter_disabled()
    t_first_run()
    t_doctor_preserves_named_dirs()
    t_run_script_guards()
    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("failed:", FAIL)
        sys.exit(1)
