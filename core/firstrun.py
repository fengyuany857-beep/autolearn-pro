"""AutoLearn Pro core — mandatory first-run gate (RC1-GATE, 2026-12-08).

A fresh workspace must be initialized once, with an explicit Yes/No
decision, before any learning / research / practice / write command
runs. The gate is enforced at the `bin/autolearn.py` main() dispatch
layer (every command passes through it, including run-loop children
re-invoked via _child_argv), in `bin/bootstrap.py --first-run`, and in
`bin/intent.py` generate (a learning entry). There is no bypass: resume
(`run-loop` re-invocation) and adapter switching (a different contract
domain) still go through the same gate for the same workspace.

State file (per workspace, never shared across workspaces):
    <workspace>/.autolearn/first-run.json
Fields (exactly the contract's): initialized (bool), decision
("yes" | "no" | null), decided_at (UTC ISO), installed (installed
component keys), declined (refused component keys), failed_attempts
(failure records), executor_version, workspace (absolute path; must
match the current BASE, otherwise the state belongs to another
workspace and does not unlock this one).

Reuse (no rebuilt probing体系):
- Host capability detection reuses `bin/doctor.py` (run as a
  subprocess, --no-live --json); doctor itself reuses
  `core/hostcap.snapshot()` verbatim for its hostcap probe. This
  module never re-implements a probe.
- The component catalogue (name, category, source, purpose,
  permissions, install method, verify probe) is read from
  `dependencies.json` (manifest v1), never hard-coded.
- Installs reuse the RC1-F bootstrap methods: yt-dlp into the
  canonical venv ($HOME/workspace/tools/yt-venv), pure-Python packages
  via pip --user. System packages, paid services, extra permissions
  and private-data transfer are NEVER installed and NEVER appear in
  the installable list; they are shown with their manual instruction.

Install scope (the only auto-installable components): the manifest
entries whose install text says pip install / pip-install —
requests, PyYAML, numpy (pip --user) and yt-dlp (venv + pip), plus
any generic pip item a manifest lists (G1 override: the package name
is parsed from its install text). Everything else is displayed as
missing-manual / not-installable. Coordinator ruling G1: the
AUTOLEARN_DEPENDENCIES_JSON env var may override the manifest path
(test-only; only changes which dependencies are listed, never
bypasses gate/authorisation/verify). Coordinator ruling G3: only a
missing REQUIRED dependency hard-refuses its mode; yt-dlp is
optional, so video ingest keeps the r9 UNREAD degradation.

Question rules (contract): only an explicit 是/否 (Chinese env) or
Yes/No (English env, --lang en or LANG/LC_ALL starting with en_) is
accepted; case-insensitive for English, surrounding whitespace
tolerated; anything else is invalid. Interactive (stdin is a TTY):
re-ask up to 3 times, then exit 2 with state unchanged.
Non-interactive: an invalid answer exits 2 immediately, state
unchanged, never guessed.

"Yes" path: install ONLY the missing installable components that were
displayed and authorised; verify EACH with a real functional probe
(the same probe definitions doctor uses — a live GET, a real parse, a
real computation, executing the installed binary; file presence /
import success alone never counts). If ANY attempted install or any
required verification fails, the run is blocked: initialized stays
false, the failure is recorded in failed_attempts, exit 2, the gate
stays locked, and the user may retry. Only when every required item
verifies does the state become initialized=true, decision=yes.

"No" path: install nothing; write initialized=true, decision=no.
Only functions whose dependencies the existing environment already
satisfies may run; a locked command whose forced dependency is
missing is refused at the gate (exit 2, naming the dependency).

Locked commands (refused when uninitialized, exit 2): ingest,
create-run, step, run-loop, expand, enqueue, commit, promote,
revoke, quarantine, publish, export-pack, import-pack, eval,
compare, grade-live, finalize, decision-request, submit-proposal,
transfer-check, apply, retest-pack, regress, cancel. Read-only
commands (probe, standards, validate, knowledge, status, report,
audit, first-run, first-run-status) are not locked.
"""
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from core import ioutil as _ioutil

ROOT = Path(__file__).resolve().parent.parent
STATE_DIRNAME = ".autolearn"
STATE_FILENAME = "first-run.json"
MAX_INVALID_ATTEMPTS = 3

UTC = timezone.utc

# ---------------------------------------------------------------- contract
LOCKED_COMMANDS = frozenset({
    "ingest", "create-run", "step", "run-loop", "expand", "enqueue",
    "commit", "promote", "revoke", "quarantine", "publish",
    "export-pack", "import-pack", "eval", "compare", "grade-live",
    "finalize", "decision-request", "submit-proposal", "transfer-check",
    "apply", "retest-pack", "regress", "cancel",
})

# Known auto-installable components (user-local pip/venv, never
# paid, never system-level): install method + package name, mirroring
# RC1-F bootstrap (bin/bootstrap.py). INSTALLABILITY itself is NOT
# decided by this table — it is derived from the manifest install
# text (_is_pip_installable, same rule as C's _installable_ids), so
# a G1 override manifest can add a pip-installable item and the
# yes-path really attempts it (generic pip method + pip-show receipt
# below). Anything whose manifest install text is not pip/venv is
# NEVER installed by first-run.
INSTALLABLE = {
    "requests": {"method": "pip", "package": "requests"},
    "pyyaml": {"method": "pip", "package": "PyYAML"},
    "numpy": {"method": "pip", "package": "numpy"},
    "yt-dlp": {"method": "venv"},
}


def _is_pip_installable(dep):
    """Whether the manifest lists this dependency as pip-installable.
    Same rule C's _installable_ids() uses: the install text contains
    'pip install' (requests / PyYAML / numpy, and any generic pip
    item a manifest override may list) or 'pip-install' (yt-dlp,
    'pip-installs ... into its venv')."""
    text = (dep or {}).get("install", "") or ""
    return "pip install" in text or "pip-install" in text


def _pip_package_from_install(text):
    """Package name from a manifest install string such as
    'pip install --user gate-probe-fictional-xyz': the first token
    after 'pip install' that is not a flag. None when unparseable."""
    t = (text or "")
    i = t.find("pip install")
    if i < 0:
        return None
    for tok in t[i + len("pip install"):].split():
        if tok.startswith("-"):
            continue
        return tok
    return None


def _verify_generic_pip(pkg):
    """Install receipt for a generic pip-installed manifest item with
    no known functional probe: `pip show` must report the package.
    (Known ids use their real functional verifiers instead.)"""
    try:
        r = subprocess.run([sys.executable, "-m", "pip", "show", pkg],
                           capture_output=True, text=True, timeout=60)
        if r.returncode == 0:
            ver = [ln for ln in (r.stdout or "").splitlines()
                   if ln.startswith("Version:")]
            return True, f"pip show {pkg}: " + (ver[0] if ver else "installed")
        return False, f"pip show {pkg} failed rc={r.returncode}"
    except Exception as e:
        return False, f"pip show {pkg} failed: {e}"[:200]

# Manifest id -> doctor probe id(s) used to measure it at detection.
# "hostcap" means the value comes from doctor's hostcap snapshot
# (extras / tiers), not from a probe row.
PROBE_MAP = {
    "python": ["python_version"],
    "python-stdlib-posix": ["fcntl_import"],
    "requests": ["requests_fetch"],
    "workspace-writable": ["persistence"],
    "network-public-web": ["web_search"],
    "network-example-fetch": ["requests_fetch"],
    "network-youtube": ["video_subtitles"],
    "network-pypi": [],
    "yt-dlp": ["yt_dlp_location"],
    "poppler-pdftotext-pdfinfo": ["paper_parse"],
    "ffmpeg-ffprobe": ["media_probe"],
    "curl": ["presence:curl"],
    "pyyaml": ["yaml_parse"],
    "numpy": ["numpy_compute"],
    "pypdf-or-fitz": ["presence:pypdf", "presence:fitz"],
    "cron-scheduler": ["hostcap"],
    "model-driver": ["local_table"],
    "dispatch-tooling": ["hostcap"],
    "skill-autolearn-pro": ["skill:autolearn-pro"],
    "skill-youtube-transcript": ["skill:youtube-transcript"],
    "examiner-independent": ["hostcap"],
    "audio-transcription": ["hostcap"],
    "billing-live": ["hostcap"],
    "long-run-single-session": ["hostcap"],
}

# Doctor probe ids whose category is "required": every one of them
# must measure True for a "yes" initialization to complete. (In a
# --no-live detection run, requests_fetch is skipped, so requests is
# measured separately: by import at detection, by a live GET at
# verification.)
REQUIRED_PROBE_IDS = {"python_version", "fcntl_import", "persistence",
                      "knowledge_persist", "requests_fetch"}

# Locked commands that additionally need live HTTP when the workspace
# was initialized with decision=no (the manifest lists requests as
# required for the core loop; a local-only command does not need it).
_NETWORK_COMMANDS = {"run-loop", "step", "expand"}

_STR = {
    "zh": {
        "already": "已初始化：本工作区已完成首次启动，无需再次初始化。",
        "invalid": "无效回答：只接受 是 或 否。",
        "invalid_retry": "无效回答，请重新回答 是 或 否（还剩 {n} 次）:",
        "invalid_tty_done": "连续 3 次无效回答，退出（状态未变）。",
        "invalid_pipe": "无效回答（非交互式），退出（状态未变）。",
        "question": "是否安装以上缺失的依赖？请回答 是 或 否：",
        "no_install_note": "不安装任何组件，仅使用现有环境已满足依赖的功能。",
    },
    "en": {
        "already": "Already initialized: this workspace has completed first-run.",
        "invalid": "Invalid answer: only Yes or No is accepted.",
        "invalid_retry": "Invalid answer, please answer Yes or No ({n} attempt(s) left):",
        "invalid_tty_done": "3 invalid answers; exiting (state unchanged).",
        "invalid_pipe": "Invalid answer (non-interactive); exiting (state unchanged).",
        "question": "Install the missing dependencies listed above? Please answer Yes or No:",
        "no_install_note": "Nothing will be installed; only functions whose dependencies this environment already satisfies may run.",
    },
}


def _now_iso():
    return datetime.now(UTC).isoformat(timespec="seconds")


# ---------------------------------------------------------------- state IO
def state_path(workspace=None):
    base = Path(workspace).expanduser().resolve() if workspace else _ioutil.BASE.resolve()
    return base / STATE_DIRNAME / STATE_FILENAME


def read_state(workspace=None):
    """Return (state_dict_or_None, problem). problem is one of "ok",
    "missing", "corrupt", "workspace_mismatch", "not_initialized".
    A state file whose workspace does not match the current BASE is
    void: it belongs to another workspace and must not unlock this one."""
    p = state_path(workspace)
    if not p.exists():
        return None, "missing"
    try:
        state = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None, "corrupt"
    if not isinstance(state, dict):
        return None, "corrupt"
    base = (Path(workspace).expanduser().resolve() if workspace
            else _ioutil.BASE.resolve())
    ws = state.get("workspace")
    if not ws or str(Path(ws).expanduser().resolve()) != str(base):
        return None, "workspace_mismatch"
    if not state.get("initialized"):
        return state, "not_initialized"
    return state, "ok"


def _write_state(state, workspace=None):
    p = state_path(workspace)
    _ioutil.atomic_write(p, state)
    return p


def _new_state(workspace, executor_version):
    base = (Path(workspace).expanduser().resolve() if workspace
            else _ioutil.BASE.resolve())
    return {"initialized": False, "decision": None, "decided_at": None,
            "installed": [], "declined": [], "failed_attempts": [],
            "executor_version": executor_version, "workspace": str(base)}


# ---------------------------------------------------------------- manifest
def find_manifest(workspace=None):
    """Locate dependencies.json (manifest v1). Order: the
    AUTOLEARN_DEPENDENCIES_JSON override (coordinator ruling G1,
    test-only: only changes which dependencies are listed, never
    bypasses gate/authorisation/verify), then the workspace root,
    then the executor tree root, then the RC1 group-F copy.
    Returns (manifest_dict, path) or (None, None)."""
    override = (os.environ.get("AUTOLEARN_DEPENDENCIES_JSON") or "").strip()
    if override:
        p = Path(override).expanduser()
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8")), p
            except Exception:
                return None, p
        return None, p
    ws = (Path(workspace).expanduser().resolve() if workspace
          else _ioutil.BASE.resolve())
    cands = [ws / "dependencies.json",
             ROOT / "dependencies.json",
             ROOT / "rc1-work" / "group-f" / "dependencies.json"]
    for c in cands:
        if c.exists():
            try:
                return json.loads(c.read_text(encoding="utf-8")), c
            except Exception:
                return None, c
    return None, None


# ---------------------------------------------------------------- doctor
def run_doctor(workspace, live=False, live_video=False, timeout=600):
    """Run bin/doctor.py as a subprocess (the RC1 detection logic,
    reused verbatim — including its hostcap.snapshot() call) and
    return its parsed JSON report, or None when it produced none."""
    ws = str(Path(workspace).expanduser().resolve() if workspace
             else _ioutil.BASE.resolve())
    env = dict(os.environ)
    env["AUTOLEARN_BASE"] = ws
    cmd = [sys.executable, str(ROOT / "bin" / "doctor.py"),
           "--workspace", ws, "--json"]
    if not live:
        cmd.append("--no-live")
    if live_video:
        cmd.append("--live-video")
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=timeout, env=env)
    except Exception:
        return None
    try:
        return json.loads(r.stdout)
    except Exception:
        return None


# ---------------------------------------------------------------- detection
def _probe_status(probes, hostcap, dep_id):
    """One component's measured status: "present" (a functional probe
    passed), "missing" (a functional probe failed), "unknown" (skipped
    / not measured), "by-design" (absent or unknown by design, per the
    hostcap extras), or "not-probed" (no probe exists for it)."""
    pids = PROBE_MAP.get(dep_id, [])
    if not pids:
        return "not-probed"
    if pids == ["hostcap"]:
        extras = (hostcap or {}).get("extras", {})
        tiers = (hostcap or {}).get("tiers", {})
        if dep_id == "dispatch-tooling":
            avail = (tiers.get("multi_agent") or {}).get("available")
            return "present" if avail else "missing"
        key = {"cron-scheduler": "scheduler:cron",
               "examiner-independent": "examiner:independent",
               "audio-transcription": "audio:transcription",
               "billing-live": "billing:live",
               "long-run-single-session": "long_run:single_session_10h"}.get(dep_id)
        avail = (extras.get(key) or {}).get("available") if key else None
        if avail is True:
            return "present"
        if avail is False:
            return "by-design"
        return "unknown"
    vals = [probes.get(pid, {}).get("ok") for pid in pids
            if pid in probes]
    if not vals:
        return "unknown"
    if any(v is True for v in vals):
        return "present"
    if any(v is False for v in vals):
        return "missing"
    return "unknown"


def _import_ok(name):
    try:
        __import__(name)
        return True
    except Exception:
        return False


def detect_missing(manifest, doctor_report):
    """Return (missing_installable, missing_required, rows). rows is
    the display table: one dict per manifest entry."""
    probes = {p["id"]: p for p in (doctor_report or {}).get("probes", [])}
    hostcap = (doctor_report or {}).get("hostcap", {})
    rows, missing_installable, missing_required = [], [], []
    for dep in (manifest or {}).get("dependencies", []):
        dep_id = dep.get("id")
        status = _probe_status(probes, hostcap, dep_id)
        # requests is skipped by a --no-live doctor run: measure it by
        # import here (detection trigger only; verification after
        # install is the live GET, never the import).
        if dep_id == "requests" and status == "unknown":
            status = "present" if _import_ok("requests") else "missing"
        installable = _is_pip_installable(dep)
        # An installable component whose presence cannot be measured
        # (no probe exists, or doctor skipped it) is treated as
        # missing: the install attempt is the measurement, and a pip
        # install is a no-op when the package is already present.
        # (G1: a manifest-override item such as gate-probe-fictional
        # has no doctor probe, so without this it would never install.)
        if status in ("not-probed", "unknown") and installable:
            status = "missing"
        rows.append({"id": dep_id, "name": dep.get("name"),
                     "category": dep.get("category"), "status": status,
                     "installable": installable,
                     "source": dep.get("source"), "purpose": dep.get("purpose"),
                     "permissions": dep.get("permissions"),
                     "install": dep.get("install"),
                     "verify_probe": dep.get("verify_probe")})
        if status == "missing" and installable:
            missing_installable.append(dep_id)
        if status == "missing":
            for pid in PROBE_MAP.get(dep_id, []):
                if pid in REQUIRED_PROBE_IDS:
                    missing_required.append(dep_id)
                    break
    return missing_installable, missing_required, rows


# ---------------------------------------------------------------- install
def _yt_dlp_exe(home):
    return Path(home) / "workspace" / "tools" / "yt-venv" / "bin" / "yt-dlp"


def install_yt_dlp(home):
    """Create the canonical venv and pip-install yt-dlp there (RC1-F
    bootstrap method). Returns a result dict. Nothing system-wide,
    nothing paid. The binary's presence alone is never treated as a
    successful install: the caller still runs the functional probes."""
    home = Path(home)
    venv = home / "workspace" / "tools" / "yt-venv"
    exe = venv / "bin" / "yt-dlp"
    if exe.exists():
        return {"method": "already-present", "path": str(exe)}
    try:
        venv.parent.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        return {"method": "failed", "path": str(exe),
                "detail": f"cannot create venv parent: {e}"[:300]}
    r = subprocess.run([sys.executable, "-m", "venv", str(venv)],
                       capture_output=True, text=True, timeout=300)
    if r.returncode == 0 and (venv / "bin" / "pip").exists():
        p = subprocess.run([str(venv / "bin" / "pip"), "install", "-q", "yt-dlp"],
                           capture_output=True, text=True, timeout=600)
        if p.returncode == 0 and exe.exists():
            v = subprocess.run([str(exe), "--version"], capture_output=True,
                               text=True, timeout=60)
            if v.returncode == 0 and (v.stdout or "").strip():
                return {"method": "venv", "path": str(exe),
                        "version": (v.stdout or "").strip().splitlines()[0]}
        return {"method": "venv-pip-failed", "path": str(exe),
                "detail": (p.stderr or p.stdout)[-300:]}
    # Fallback: pip --user, then symlink into the canonical path.
    p = subprocess.run([sys.executable, "-m", "pip", "install", "-q",
                        "--user", "yt-dlp"],
                       capture_output=True, text=True, timeout=600)
    user_bin = Path.home() / ".local" / "bin" / "yt-dlp"
    if p.returncode == 0 and user_bin.exists():
        try:
            exe.parent.mkdir(parents=True, exist_ok=True)
            if exe.exists() or exe.is_symlink():
                exe.unlink()
            exe.symlink_to(user_bin)
        except Exception as e:
            return {"method": "failed", "path": str(exe),
                    "detail": f"symlink failed: {e}"[:300]}
        return {"method": "user+symlink", "path": str(exe),
                "target": str(user_bin)}
    return {"method": "failed", "path": str(exe),
            "detail": ((p.stderr or p.stdout) + (r.stderr or ""))[-300:]}


def pip_user_install(packages):
    """pip install --user for missing pure-Python packages. Returns
    {package: {"rc": int, "detail": str}}."""
    out = {}
    for pkg in packages:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-q",
                            "--user", pkg],
                           capture_output=True, text=True, timeout=600)
        out[pkg] = {"rc": r.returncode,
                    "detail": "" if r.returncode == 0
                    else (r.stderr or r.stdout)[-300:]}
    return out


# ---------------------------------------------------------------- verification
def _verify_requests_live():
    """Functional probe, mirroring doctor:requests_fetch: a real GET
    of a public page expecting HTTP 200 (and 'Example Domain' for
    example.com). Import success alone never counts.

    Multi-URL fallback: the shared egress is documented-flaky per
    host (the manifest: "flaky on shared egress"), and a single probe
    target can break for the proxy while the network is fine — on
    2026-12-08 example.com failed 3/3 via requests (ChunkedEncoding /
    ProxyError) while pypi.org answered 3/3 and curl 3/3. So the
    check tries example.com, then pypi.org, then wikipedia.org, and
    passes on the first success. It fails only when ALL THREE fail,
    i.e. the host genuinely cannot reach the public web."""
    targets = [("https://example.com", "Example Domain"),
               ("https://pypi.org/", None),
               ("https://en.wikipedia.org/wiki/Main_Page", None)]
    details = []
    for url, needle in targets:
        try:
            import requests
            r = requests.get(url, timeout=15,
                             headers={"User-Agent": "AutoLearn-Pro-firstrun/1.0"})
            if r.status_code == 200 and (needle is None or needle in r.text):
                return True, f"HTTP {r.status_code} {url}"
            details.append(f"{url}: HTTP {r.status_code}")
        except Exception as e:
            details.append(f"{url}: {type(e).__name__}: {str(e)[:120]}")
    return False, "live GET failed on all targets: " + "; ".join(details)


def _verify_yaml():
    """Functional probe, mirroring doctor:yaml_parse: really parse."""
    try:
        import yaml
        parsed = yaml.safe_load("a: 1\nb: [x, y]\n")
        if parsed == {"a": 1, "b": ["x", "y"]}:
            return True, f"yaml {yaml.__version__}; safe_load ok"
        return False, f"yaml parsed to unexpected value: {parsed!r}"
    except Exception as e:
        return False, f"yaml parse failed: {e}"[:200]


def _verify_numpy():
    """Functional probe, mirroring doctor:numpy_compute: really compute."""
    try:
        import numpy as np
        arr = np.array([0, 16384, -16384, 8192], dtype=np.int16).astype(float) / 32768.0
        rms = float(np.sqrt(np.mean(arr ** 2)))
        if 0 < rms < 1:
            return True, f"numpy {np.__version__}; RMS={rms:.4f}"
        return False, f"numpy RMS out of range: {rms}"
    except Exception as e:
        return False, f"numpy compute failed: {e}"[:200]


def _verify_ytdlp():
    """Functional probes for yt-dlp: the binary really executes
    (--version) and really loads its extractors (--list-extractors,
    no network). Presence of the file alone never counts."""
    exe = _yt_dlp_exe(Path.home())
    if not exe.exists():
        return False, f"yt-dlp binary missing at {exe}"
    try:
        v = subprocess.run([str(exe), "--version"], capture_output=True,
                           text=True, timeout=60)
        if v.returncode != 0 or not (v.stdout or "").strip():
            return False, f"yt-dlp --version failed rc={v.returncode}"
        ver = (v.stdout or "").strip().splitlines()[0]
    except Exception as e:
        return False, f"yt-dlp --version failed: {e}"[:200]
    try:
        le = subprocess.run([str(exe), "--list-extractors"], capture_output=True,
                            text=True, timeout=120)
        names = [ln.strip() for ln in (le.stdout or "").splitlines()
                 if ln.strip()]
        if le.returncode == 0 and names:
            return True, f"yt-dlp {ver}; {len(names)} extractors listed"
        return False, (f"yt-dlp --list-extractors failed rc={le.returncode}: "
                       f"{(le.stderr or le.stdout)[-200:]}")
    except Exception as e:
        return False, f"yt-dlp --list-extractors failed: {e}"[:200]


def _fast_required_check(workspace=None):
    """Cheap functional re-check of the doctor 'required' probes, for
    the decision=no gate (no full doctor run, no network search):
    python executes, fcntl imports, persistence round-trips, a
    knowledge unit round-trips. Returns a list of missing ids."""
    missing = []
    try:
        r = subprocess.run([sys.executable, "-c", "print(2+2)"],
                           capture_output=True, text=True, timeout=30)
        if not (r.returncode == 0 and r.stdout.strip() == "4"):
            missing.append("python")
    except Exception:
        missing.append("python")
    try:
        import fcntl  # noqa: F401
    except Exception:
        missing.append("python-stdlib-posix")
    base = (Path(workspace).expanduser().resolve() if workspace
            else _ioutil.BASE.resolve())
    tag = f"_firstrun-probe-{os.getpid()}"
    try:
        probe_dir = base / "runs" / tag
        probe_dir.mkdir(parents=True, exist_ok=True)
        rec = {"probe": "firstrun-persistence", "at": _now_iso(),
               "step_index": 1}
        h = _ioutil.atomic_write(probe_dir / "checkpoint.json", rec)
        back = _ioutil.load_json(probe_dir / "checkpoint.json")
        ok = (back.get("step_index") == 1 and _ioutil.sha256_text(
            json.dumps(back, ensure_ascii=False, indent=2,
                       sort_keys=True)) == h)
        if not ok:
            missing.append("workspace-writable")
    except Exception:
        missing.append("workspace-writable")
    finally:
        shutil.rmtree(base / "runs" / tag, ignore_errors=True)
    try:
        dom = base / "domains" / tag
        dom.mkdir(parents=True, exist_ok=True)
        unit = {"knowledge_id": "k-firstrun-probe-1",
                "claim": "firstrun probe claim (scratch, deleted after readback)",
                "zone": "CANDIDATE", "validation_status": "NOT_TESTED"}
        (dom / "knowledge.jsonl").write_text(
            json.dumps(unit, ensure_ascii=False) + "\n", encoding="utf-8")
        back = [json.loads(ln) for ln in
                (dom / "knowledge.jsonl").read_text(encoding="utf-8").splitlines()
                if ln.strip()]
        if not (len(back) == 1
                and back[0]["knowledge_id"] == "k-firstrun-probe-1"):
            missing.append("knowledge-persist")
    except Exception:
        missing.append("knowledge-persist")
    finally:
        shutil.rmtree(base / "domains" / tag, ignore_errors=True)
    return missing


def _command_extra_missing(cmd, args):
    """Per-command forced dependencies for a decision=no workspace.
    Returns a list of missing manifest ids (empty when satisfied).
    Coordinator ruling G3: only a missing REQUIRED dependency
    hard-refuses its mode. yt-dlp is OPTIONAL: video ingest keeps
    the r9 UNREAD degradation (rc 0, coverage UNREAD, names yt-dlp)
    and is never gate-refused for a missing yt-dlp. Web/video ingest
    and the research loop (run-loop/step/expand) need requests; when
    the live requests check fails on every target, they are refused
    naming requests. Paper/audio/local ingest is NOT gated on its
    optional tools: the executor degrades those to explicit UNREAD
    records by design (RC1-F)."""
    missing = []
    if cmd == "ingest" and args is not None:
        kind = getattr(args, "kind", None)
        if kind in ("web", "video"):
            ok, _ = _verify_requests_live()
            if not ok:
                missing.append("requests")
    elif cmd in _NETWORK_COMMANDS:
        ok, _ = _verify_requests_live()
        if not ok:
            missing.append("requests")
    return missing


# ---------------------------------------------------------------- language
def detect_lang(explicit=None):
    """"en" when --lang en or LANG/LC_ALL starts with en_; else "zh"."""
    if explicit in ("en", "zh"):
        return explicit
    for var in ("LC_ALL", "LANG"):
        v = (os.environ.get(var) or "").strip().lower()
        if v.startswith("en_") or v == "en":
            return "en"
        if v:
            return "zh"
    return "zh"


def parse_answer(text, lang):
    """"yes" / "no" / None (invalid). Chinese env accepts only 是/否;
    English env accepts only Yes/No (case-insensitive). Surrounding
    whitespace is tolerated; anything else — including "y", "maybe",
    an empty line, or the other language's words — is invalid."""
    t = (text or "").strip()
    if lang == "en":
        low = t.lower()
        if low == "yes":
            return "yes"
        if low == "no":
            return "no"
        return None
    if t == "是":
        return "yes"
    if t == "否":
        return "no"
    return None


# ---------------------------------------------------------------- display
def _print_display(out, manifest, mpath, doctor_report, rows,
                   missing_installable, missing_required, lang):
    host = (doctor_report or {}).get("hostcap", {})
    out.write("AutoLearn Pro first-run gate\n")
    out.write(f"workspace: {_ioutil.BASE.resolve()}\n")
    if doctor_report:
        out.write(f"host_mode: {host.get('host_mode')}; "
                  f"degraded: {host.get('degraded')}\n")
    out.write(f"manifest: {mpath} "
              f"({len((manifest or {}).get('dependencies', []))} dependencies)\n")
    out.write("Dependencies (status measured by real functional probes):\n")
    for row in rows:
        mark = {"present": "OK     ", "missing": "MISSING",
                "unknown": "UNKNOWN", "by-design": "BY-DESIGN",
                "not-probed": "NOT-PROBED"}.get(row["status"], "?")
        inst = "installable" if row["installable"] else "not-installable"
        out.write(f"  [{mark}] {row['id']} ({row['category']}, {inst}): "
                  f"{row['name']} — {row['purpose']}\n")
        out.write(f"          source: {row['source']}\n")
        out.write(f"          permissions: {row['permissions']}\n")
        out.write(f"          verify: {row['verify_probe']}\n")
        if not row["installable"]:
            out.write(f"          install (manual only, never automatic): "
                      f"{row['install']}\n")
    if missing_installable:
        out.write("Install plan (only these will be installed, "
                  "user-local only): "
                  + ", ".join(missing_installable) + "\n")
    else:
        out.write("Install plan: nothing missing that can be auto-installed.\n")
    manual = [r["id"] for r in rows
              if r["status"] == "missing" and not r["installable"]]
    if manual:
        out.write("Missing but NEVER auto-installed (manual steps for the "
                  "host owner): " + ", ".join(manual) + "\n")
    if missing_required:
        out.write("Missing REQUIRED components that cannot be installed "
                  "here: " + ", ".join(missing_required) + "\n")
    out.write("Boundaries: this consent never authorises paid services, "
              "system-level changes, extra permissions, or private-data "
              "transfer. Paid / system-level components never appear in "
              "the installable list.\n")
    out.flush()


# ---------------------------------------------------------------- the flow
def run_first_run(workspace=None, executor_version="UNKNOWN", lang=None,
                  stdin=None, stdout=None):
    """Run the first-run flow for one workspace. Returns an exit code:
    0 initialised, 2 refused / failed / invalid answer."""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    lang = detect_lang(lang)
    s = _STR[lang]
    ws = (Path(workspace).expanduser().resolve() if workspace
          else _ioutil.BASE.resolve())
    if workspace:
        _ioutil.set_base(str(ws))

    state, problem = read_state(str(ws))
    if state is not None and state.get("initialized"):
        if state.get("executor_version") != executor_version:
            state["executor_version"] = executor_version
            _write_state(state, str(ws))
        stdout.write(s["already"] + "\n")
        stdout.write(json.dumps(state, ensure_ascii=False, indent=2) + "\n")
        stdout.flush()
        return 0
    prior_failures = list((state or {}).get("failed_attempts") or [])

    manifest, mpath = find_manifest(str(ws))
    if manifest is None:
        state = _new_state(str(ws), executor_version)
        state["failed_attempts"] = prior_failures + [{
            "at": _now_iso(), "component": "dependencies.json",
            "stage": "detect",
            "detail": "dependency manifest not found in workspace or executor tree; cannot display or install components"}]
        _write_state(state, str(ws))
        stdout.write("first-run FAILED: dependencies.json not found "
                     "(workspace or executor tree); cannot display or "
                     "install components. State kept uninitialized.\n")
        stdout.flush()
        return 2

    doctor_report = run_doctor(str(ws), live=False)
    if doctor_report is None:
        state = _new_state(str(ws), executor_version)
        state["failed_attempts"] = prior_failures + [{
            "at": _now_iso(), "component": "doctor",
            "stage": "detect",
            "detail": "bin/doctor.py produced no JSON report"}]
        _write_state(state, str(ws))
        stdout.write("first-run FAILED: dependency detection (doctor) "
                     "produced no report. State kept uninitialized.\n")
        stdout.flush()
        return 2

    missing_installable, missing_required, rows = detect_missing(
        manifest, doctor_report)
    _print_display(stdout, manifest, mpath, doctor_report, rows,
                   missing_installable, missing_required, lang)

    # The question is asked FIRST, always — even when nothing is
    # missing. Auto-completing as yes when the environment already
    # satisfies everything would silently ignore a 否 answer and would
    # accept invalid answers without ever asking. The yes-path below
    # still live-verifies requests (detection could not measure it)
    # and still records installed=[] when nothing was installed.
    # (A missing required, non-installable component blocks only the
    # yes-path, checked after the answer; it never blocks 否.)
    stdout.write(s["question"] + " ")
    stdout.flush()
    interactive = False
    try:
        interactive = stdin.isatty()
    except Exception:
        interactive = False
    answer = None
    attempts = 0
    while True:
        line = stdin.readline()
        if line == "":
            # EOF counts as one invalid answer.
            attempts += 1
            if interactive and attempts < MAX_INVALID_ATTEMPTS:
                stdout.write(s["invalid_retry"].format(
                    n=MAX_INVALID_ATTEMPTS - attempts) + " ")
                stdout.flush()
                continue
            stdout.write((s["invalid_tty_done"] if interactive
                          else s["invalid_pipe"]) + "\n")
            stdout.flush()
            return 2
        answer = parse_answer(line, lang)
        if answer is not None:
            break
        attempts += 1
        if interactive and attempts < MAX_INVALID_ATTEMPTS:
            stdout.write(s["invalid_retry"].format(
                n=MAX_INVALID_ATTEMPTS - attempts) + " ")
            stdout.flush()
            continue
        stdout.write((s["invalid_tty_done"] if interactive
                      else s["invalid_pipe"]) + "\n")
        stdout.flush()
        return 2

    if answer == "no":
        state = _new_state(str(ws), executor_version)
        state.update({"initialized": True, "decision": "no",
                      "decided_at": _now_iso(), "installed": [],
                      "declined": list(missing_installable),
                      "failed_attempts": prior_failures})
        _write_state(state, str(ws))
        stdout.write(s["no_install_note"] + " Initialized "
                     "(decision=no, nothing installed).\n")
        stdout.write(json.dumps(state, ensure_ascii=False, indent=2) + "\n")
        stdout.flush()
        return 0

    # "Yes" promises the full required set: a required component that
    # is missing and cannot be installed here blocks the yes-path
    # (state stays uninitialized, failure recorded, retry allowed).
    # It never blocked the 否 path above.
    if missing_required:
        state = _new_state(str(ws), executor_version)
        state["failed_attempts"] = prior_failures + [{
            "at": _now_iso(), "component": cid, "stage": "detect",
            "detail": "required component missing and not installable here"}
            for cid in missing_required]
        _write_state(state, str(ws))
        stdout.write("first-run FAILED: required components missing and "
                     "not installable here: "
                     + ", ".join(missing_required)
                     + ". State kept uninitialized; fix the host and retry.\n")
        stdout.flush()
        return 2

    # "Yes": install only the displayed, authorised components.
    home = Path.home()
    rows_by_id = {r["id"]: r for r in rows}
    failures, installed = [], []
    for cid in missing_installable:
        spec = INSTALLABLE.get(cid)
        if spec is not None and spec["method"] == "venv":
            res = install_yt_dlp(home)
            if res.get("method") in ("failed", "venv-pip-failed"):
                failures.append({"at": _now_iso(), "component": cid,
                                 "stage": "install",
                                 "detail": res.get("detail", res.get("method"))})
            else:
                installed.append(cid)
        else:
            # Known pip id, or a generic pip item from a manifest
            # override (G1): the package name comes from the manifest
            # install text.
            pkg = (spec["package"] if spec is not None else
                   _pip_package_from_install(
                       (rows_by_id.get(cid) or {}).get("install", "")))
            if not pkg:
                failures.append({"at": _now_iso(), "component": cid,
                                 "stage": "install",
                                 "detail": "could not determine the pip "
                                           "package name from the manifest "
                                           "install text"})
                continue
            res = pip_user_install([pkg])
            one = res.get(pkg, {})
            if one.get("rc") != 0:
                failures.append({"at": _now_iso(), "component": cid,
                                 "stage": "install",
                                 "detail": one.get("detail", "pip rc != 0")})
            else:
                installed.append(cid)
    # Verify each installed item with a real functional probe, plus the
    # required set (requests live, and the cheap required re-checks).
    verify = {}
    # requests (manifest-required) is always live-verified on the
    # yes-path, whether it was just installed or already present:
    # detection (--no-live) could not measure it.
    verify["requests"] = _verify_requests_live()
    if "pyyaml" in installed:
        verify["pyyaml"] = _verify_yaml()
    if "numpy" in installed:
        verify["numpy"] = _verify_numpy()
    if "yt-dlp" in installed:
        verify["yt-dlp"] = _verify_ytdlp()
    for cid in installed:
        if cid not in verify:
            # Generic pip item from a manifest override (G1): no known
            # functional probe exists, so the pip-show receipt applies.
            pkg = _pip_package_from_install(
                (rows_by_id.get(cid) or {}).get("install", ""))
            verify[cid] = (_verify_generic_pip(pkg) if pkg else
                           (False, "no pip package name in manifest"))
    for cid, (ok, detail) in verify.items():
        if not ok:
            failures.append({"at": _now_iso(), "component": cid,
                             "stage": "verify", "detail": detail})
    fast_missing = _fast_required_check(str(ws))
    for cid in fast_missing:
        failures.append({"at": _now_iso(), "component": cid,
                         "stage": "verify",
                         "detail": "required functional re-check failed after install"})

    if failures:
        state = _new_state(str(ws), executor_version)
        state["failed_attempts"] = prior_failures + failures
        _write_state(state, str(ws))
        stdout.write("first-run FAILED: install/verification failed for: "
                     + ", ".join(sorted({f["component"] for f in failures}))
                     + ". State kept uninitialized; nothing is recorded "
                     "as installed; retry (or answer 否) after fixing the "
                     "cause.\n")
        for f in failures:
            stdout.write(f"  - {f['component']} [{f['stage']}]: "
                         f"{f['detail']}\n")
        stdout.flush()
        return 2

    state = _new_state(str(ws), executor_version)
    state.update({"initialized": True, "decision": "yes",
                  "decided_at": _now_iso(), "installed": sorted(installed),
                  "declined": [], "failed_attempts": prior_failures})
    _write_state(state, str(ws))
    stdout.write("Initialized (decision=yes). Installed and verified: "
                 + (", ".join(sorted(installed)) or "nothing (already present)")
                 + ".\n")
    stdout.write(json.dumps(state, ensure_ascii=False, indent=2) + "\n")
    stdout.flush()
    return 0


def first_run_status(workspace=None):
    """Read-only query: print the state as JSON, never write, never
    install. Exit 0 always (a query that succeeds)."""
    state, problem = read_state(workspace)
    ws = (Path(workspace).expanduser().resolve() if workspace
          else _ioutil.BASE.resolve())
    if state is None:
        print(json.dumps({"initialized": False, "workspace": str(ws),
                          "reason": problem,
                          "message": ("not initialized — run "
                                      "`autolearn first-run` for this "
                                      "workspace"
                                      if problem in ("missing", "corrupt")
                                      else "state file belongs to another "
                                      "workspace (workspace mismatch); it "
                                      "does not unlock this workspace — run "
                                      "`autolearn first-run` here"),
                          "state_file": str(state_path(workspace))},
                         ensure_ascii=False, indent=2))
        return 0
    print(json.dumps(state, ensure_ascii=False, indent=2))
    return 0


# ---------------------------------------------------------------- the gate
def gate_check(cmd, args=None, workspace=None):
    """Enforce the gate for one locked command. Returns None when the
    command may run, else (exit_code, message) — exit 2, naming
    first-run. Read-only: never writes state, never installs."""
    state, problem = read_state(workspace)
    ws = (Path(workspace).expanduser().resolve() if workspace
          else _ioutil.BASE.resolve())
    hint = (f"Run `python3 bin/autolearn.py --workspace {ws} first-run` "
            f"(or `python3 bin/bootstrap.py --workspace {ws} --first-run`) "
            f"before using '{cmd}'.")
    if state is None:
        if problem == "workspace_mismatch":
            return (2, "AutoLearn Pro first-run gate: the state file in "
                       f"{ws}/.autolearn belongs to another workspace; it "
                       f"does not unlock this workspace. {hint}")
        return (2, "AutoLearn Pro first-run gate: workspace "
                   f"{ws} is not initialized. {hint}")
    if not state.get("initialized"):
        return (2, "AutoLearn Pro first-run gate: workspace "
                   f"{ws} initialization did not complete "
                   f"(decision: {state.get('decision')}). "
                   f"Run first-run again to retry. {hint}")
    if state.get("decision") == "yes":
        return None
    if state.get("decision") == "no":
        missing = _fast_required_check(workspace)
        missing += _command_extra_missing(cmd, args)
        missing = sorted(set(missing))
        if missing:
            return (2, "AutoLearn Pro first-run gate: command "
                       f"'{cmd}' needs missing required dependencies: "
                       + ", ".join(missing)
                       + ". This workspace was initialized with "
                         "decision=no (nothing installed). Install them "
                         "manually, or re-run first-run and answer yes.")
        return None
    return (2, "AutoLearn Pro first-run gate: workspace "
               f"{ws} has an unknown first-run decision "
               f"({state.get('decision')!r}). {hint}")
