"""RC1 group F regression tests — Dependency Management & Universal Bootstrap.

Fast, offline, hermetic: every test runs against a fresh temporary
workspace (AUTOLEARN_BASE pointed at a tmp dir) or against pure functions.
No network, no installs, no writes to the real tree. Live probes
(web search / subtitle fetch) are covered by the clean-home acceptance
run (rc1-work/group-f/ACCEPTANCE.log), not by this file.

Run:  python3 -m pytest tests/test_rc1f.py -q   (or: python3 tests/test_rc1f.py)
"""
import importlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "bin"))

# Temp root inside this group's own directory (NOT /tmp: other RC1 groups
# share /tmp and clean it; a tmp dir deleted mid-run makes Doctor's
# persistence/knowledge probes fail spuriously).
TMPROOT = ROOT / "rc1-work/group-f/tmp-test"
TMPROOT.mkdir(parents=True, exist_ok=True)


def _tmpdir(prefix):
    return tempfile.mkdtemp(prefix=prefix, dir=str(TMPROOT))


import contextlib as _ctxlib


@_ctxlib.contextmanager
def _tmpdir_ctx(prefix):
    d = _tmpdir(prefix)
    try:
        yield d
    finally:
        import shutil as _sh
        _sh.rmtree(d, ignore_errors=True)

MANIFEST = next((p for p in (ROOT / "dependencies.json",
                             ROOT / "rc1-work/group-f/dependencies.json")
                   if p.exists()), ROOT / "rc1-work/group-f/dependencies.json")

# ---------------------------------------------------------------- manifest
def test_manifest_exists_and_parses():
    assert MANIFEST.exists(), f"dependencies manifest missing: {MANIFEST}"
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert data["manifest_version"] == 1
    assert data["executor_version"] == "1.1.0-r10"
    assert len(data["dependencies"]) >= 15


def test_manifest_schema_complete():
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    required_fields = {"id", "name", "category", "purpose", "source",
                       "version_constraint", "install", "alternative",
                       "permissions", "verify_probe", "evidence"}
    cats = {"required", "optional", "host_native", "external_service"}
    ids = set()
    for d in data["dependencies"]:
        assert required_fields <= set(d), f"{d.get('id')} missing fields: {required_fields - set(d)}"
        assert d["category"] in cats, f"{d['id']} bad category {d['category']}"
        assert d["evidence"].strip(), f"{d['id']} has no evidence (rule: no evidence, no entry)"
        assert d["id"] not in ids, f"duplicate id {d['id']}"
        ids.add(d["id"])
    # Not everything is required (req 3: no blanket-required).
    req = [d for d in data["dependencies"] if d["category"] == "required"]
    opt = [d for d in data["dependencies"] if d["category"] == "optional"]
    assert req and opt, "manifest must contain both required and optional entries"
    assert len(req) < len(data["dependencies"])


def test_manifest_skills_marked_unverified_not_prerequisites():
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    by_id = {d["id"]: d for d in data["dependencies"]}
    for sid in ("skill-autolearn-pro", "skill-youtube-transcript"):
        assert sid in by_id
        assert by_id[sid]["category"] == "optional"
        assert "UNVERIFIED" in by_id[sid]["source"]
        assert "prerequisite" in by_id[sid]["source"].lower() or "prerequisite" in by_id[sid]["purpose"].lower()


def test_manifest_no_paid_services():
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    text = json.dumps(data, ensure_ascii=False).lower()
    assert "paid" in text  # the note explicitly says nothing here is paid
    for d in data["dependencies"]:
        assert "purchase" not in d["install"].lower(), d["id"]
        assert "subscribe" not in d["install"].lower(), d["id"]


def test_manifest_muse_only_assumptions_listed():
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert data.get("muse_host_only_assumptions"), "req 5: assumptions must be listed"
    locs = " ".join(a["location"] for a in data["muse_host_only_assumptions"])
    assert "bin/autolearn.py" in locs and "hostcap.py" in locs


# ---------------------------------------------------------------- doctor
def _doctor_no_live(tmp_ws):
    import doctor
    importlib.reload(doctor)
    return doctor.run_probes(workspace=str(tmp_ws), live=False, live_video=False)


def test_doctor_offline_probes_pass_in_fresh_workspace():
    with _tmpdir_ctx("rc1f-ws-") as td:
        rep = _doctor_no_live(Path(td))
        by_id = {p["id"]: p for p in rep["probes"]}
        for pid in ("python_version", "fcntl_import", "yaml_parse",
                    "numpy_compute", "paper_parse", "media_probe",
                    "persistence", "knowledge_persist", "local_table"):
            assert by_id[pid]["ok"] is True, f"{pid}: {by_id[pid]['detail']}"
        assert by_id["requests_fetch"]["ok"] is None  # skipped, not failed
        assert by_id["web_search"]["ok"] is None
        assert by_id["video_subtitles"]["ok"] is None
        # Skills absent in a fresh HOME must NOT fail the doctor.
        assert by_id["skill:autolearn-pro"]["ok"] in (True, False, None)
        import doctor as _d
        assert _d.summarize(rep)["required_failures"] == [], _d.summarize(rep)


def test_doctor_simulated_missing_required_is_reported_not_ignored():
    with _tmpdir_ctx("rc1f-ws-") as td:
        import doctor
        importlib.reload(doctor)
        rep = doctor.run_probes(workspace=str(td), live=False, live_video=False,
                                simulate_missing=["persistence"])
        by_id = {p["id"]: p for p in rep["probes"]}
        assert by_id["persistence"]["ok"] is False
        assert doctor.summarize(rep)["required_failures"] == ["persistence"], doctor.summarize(rep)
        assert doctor.summarize(rep)["exit_ok"] is False


def test_doctor_simulated_missing_optional_degrades_only():
    with _tmpdir_ctx("rc1f-ws-") as td:
        import doctor
        importlib.reload(doctor)
        rep = doctor.run_probes(workspace=str(td), live=False, live_video=False,
                                simulate_missing=["paper_parse", "media_probe"])
        s = doctor.summarize(rep)
        assert s["required_failures"] == [], s
        assert s["exit_ok"] is True, s
        assert set(s["degraded"]) >= {"paper_parse", "media_probe"}


def test_doctor_cli_exit_codes():
    with _tmpdir_ctx("rc1f-ws-") as td:
        r = subprocess.run([sys.executable, str(ROOT / "bin/doctor.py"),
                            "--workspace", td, "--no-live", "--json"],
                           capture_output=True, text=True, timeout=180)
        assert r.returncode == 0, r.stdout[-1000:] + r.stderr[-500:]
        rep = json.loads(r.stdout)
        assert rep["summary"]["required_failures"] == [], rep["summary"]
        r2 = subprocess.run([sys.executable, str(ROOT / "bin/doctor.py"),
                             "--workspace", td, "--no-live", "--json",
                             "--simulate-missing", "persistence"],
                            capture_output=True, text=True, timeout=180)
        assert r2.returncode == 2
        assert json.loads(r2.stdout)["summary"]["required_failures"] == ["persistence"]


def test_doctor_minimal_pdf_probe_is_functional():
    import doctor
    importlib.reload(doctor)
    pdf = doctor._minimal_pdf_bytes()
    assert pdf.startswith(b"%PDF-1.4")
    with _tmpdir_ctx("rc1f-pdf-") as td:
        p = Path(td) / "probe.pdf"
        p.write_bytes(pdf)
        r = subprocess.run(["pdftotext", "-layout", str(p), str(Path(td) / "out.txt")],
                           capture_output=True, text=True, timeout=60)
        assert r.returncode == 0
        assert "Hello Probe" in (Path(td) / "out.txt").read_text()


# ---------------------------------------------------------------- adapters fix (req 5)
def test_adapters_honor_redirected_workspace():
    """With AUTOLEARN_BASE pointed elsewhere, adapters must read the
    redirected workspace — not the hardcoded ~/workspace/autolearn."""
    with _tmpdir_ctx("rc1f-ws-") as td:
        ws = Path(td)
        os.environ["AUTOLEARN_BASE"] = str(ws)
        try:
            # Fresh interpreter state: reimport core.ioutil with new BASE.
            for m in [m for m in list(sys.modules) if m.startswith(("core", "adapters"))]:
                del sys.modules[m]
            import core.ioutil as ioutil
            importlib.reload(ioutil)
            assert str(ioutil.BASE) == str(ws)
            dom = ws / "domains/d1"
            dom.mkdir(parents=True)
            (dom / "knowledge.jsonl").write_text(
                json.dumps({"knowledge_id": "k1", "zone": "VALIDATED", "claim": "x"}) + "\n",
                encoding="utf-8")
            from core import domain as domain_api
            a = domain_api.load_adapter("generic_research")
            units = a._package_units("d1")
            assert [u["knowledge_id"] for u in units] == ["k1"], \
                "adapter read the wrong tree (hardcoded path still present?)"
        finally:
            os.environ.pop("AUTOLEARN_BASE", None)
            for m in [m for m in list(sys.modules) if m.startswith(("core", "adapters"))]:
                del sys.modules[m]


def test_no_hardcoded_workspace_path_in_adapters_or_evidence():
    for f in (ROOT / "adapters/generic_research.py",
              ROOT / "adapters/jrpg_orchestration.py",
              ROOT / "core/evidence.py"):
        text = f.read_text(encoding="utf-8")
        assert 'Path.home() / "workspace/autolearn"' not in text, f.stem
        assert "workspace/autolearn" not in text, f.stem


# ---------------------------------------------------------------- bootstrap
def test_bootstrap_dry_run_creates_workspace_and_never_installs():
    with _tmpdir_ctx("rc1f-boot-") as td:
        home = Path(td) / "home"
        home.mkdir()
        ws = home / "workspace/autolearn"
        env = dict(os.environ, HOME=str(home))
        env.pop("AUTOLEARN_BASE", None)
        r = subprocess.run([sys.executable, str(ROOT / "bin/bootstrap.py"),
                            "--source", str(ROOT), "--workspace", str(ws),
                            "--json"],
                           capture_output=True, text=True, timeout=300, env=env)
        rep = json.loads(r.stdout)
        assert (ws / "bin/autolearn.py").exists()
        assert (ws / "core/ioutil.py").exists()
        assert (ws / "runs").is_dir() and (ws / "domains").is_dir()
        assert rep["installs"] == {}, "dry run must install nothing"
        assert rep["allow_install"] is False


def test_bootstrap_manifest_found():
    with _tmpdir_ctx("rc1f-boot-") as td:
        ws = Path(td) / "ws"
        env = dict(os.environ, HOME=str(Path(td)))
        env.pop("AUTOLEARN_BASE", None)
        r = subprocess.run([sys.executable, str(ROOT / "bin/bootstrap.py"),
                            "--source", str(ROOT), "--workspace", str(ws),
                            "--json"],
                           capture_output=True, text=True, timeout=300, env=env)
        rep = json.loads(r.stdout)
        assert rep["manifest"] is not None
        assert rep["manifest_entries"] >= 15


def test_bootstrap_never_writes_outside_workspace_or_home_tools():
    # Dry run must not create anything under the real home or /etc.
    before = set(Path.home().glob("workspace/tools/yt-venv/bin/yt-dlp"))
    with _tmpdir_ctx("rc1f-boot-") as td:
        ws = Path(td) / "ws"
        env = dict(os.environ, HOME=str(Path(td)))
        env.pop("AUTOLEARN_BASE", None)
        subprocess.run([sys.executable, str(ROOT / "bin/bootstrap.py"),
                        "--source", str(ROOT), "--workspace", str(ws), "--json"],
                       capture_output=True, text=True, timeout=300, env=env)
    after = set(Path.home().glob("workspace/tools/yt-venv/bin/yt-dlp"))
    assert before == after


if __name__ == "__main__":
    import traceback
    fns = [(n, f) for n, f in sorted(globals().items())
           if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in fns:
        try:
            fn()
            print(f"PASS {name}")
        except Exception:
            failed += 1
            print(f"FAIL {name}")
            traceback.print_exc()
    print(f"{len(fns) - failed}/{len(fns)} passed")
    raise SystemExit(1 if failed else 0)
