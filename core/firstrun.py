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
  module keeps initialization offline; the locked-command gate has
  a separate live check for network modes.
- The component catalogue (name, category, source, purpose,
  permissions, install method, verify probe) is read from
  `dependencies.json` (manifest v1) as DESCRIPTIVE METADATA ONLY —
  installability is never derived from manifest text.

Install scope (RC1 hardening): NOTHING is auto-installed. Every
dependency is manual-only (`_is_pip_installable` returns False for
every entry); the manifest's install text is displayed verbatim as a
manual instruction for the host owner. The legacy auto-install
mechanisms (pip --user, the yt-dlp venv installer, the generic
pip-target flow) are removed entirely — a manifest or environment
variable can never steer this module into running an installer. The
AUTOLEARN_DEPENDENCIES_JSON override is gone: the manifest is the
workspace's own copy or the shipped dependencies.json, nothing else.
Coordinator ruling G3 stands: only a missing REQUIRED dependency
hard-refuses its mode; yt-dlp is optional, so video ingest keeps the
r9 UNREAD degradation.

State receipt: the first-run state records a receipt binding the
decision to what was displayed — the canonical manifest path + its
SHA256, a scope hash (installer policy version + resolved HOME +
resolved interpreter), and the exact install plan shown. When the
manifest or scope changed — or --reconfigure is passed — the old
state is LOCKED (persisted uninitialized, prior failures kept) and
the flow prompts again. The locked-command gate refuses BOTH
decisions on a stale receipt and names `first-run --reconfigure` as
the remedy; first-run-status reports staleness read-only.

Question rules (contract): only an explicit 是/否 (Chinese env) or
Yes/No (English env, --lang en or LANG/LC_ALL starting with en_) is
accepted; case-insensitive for English, surrounding whitespace
tolerated; anything else is invalid. Interactive (stdin is a TTY):
re-ask up to 3 times, then exit 2 with state unchanged.
Non-interactive: an invalid answer exits 2 immediately, state
unchanged, never guessed.

"Yes" path: install NOTHING (nothing is installable); record the
decision with installed=[] against the displayed manual-only scope.
Required components are checked locally at initialization; the live
requests check happens at dispatch for commands that need the network.
A workspace whose required environment is broken does not initialize.
If any required verification fails, the run is blocked: initialized
stays false, the failure is recorded in failed_attempts, exit 2, the
gate stays locked, and the user may retry.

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

# Installer policy (RC1 hardening): manual-only. No dependency is
# auto-installable — the manifest's install text is descriptive
# metadata shown to the host owner, never an instruction this module
# executes. The policy id/version is part of the state receipt's
# scope hash, so any future policy change invalidates old receipts.
INSTALLER_POLICY_ID = "firstrun-installer-policy/v2"
INSTALLER_SCOPE = "manual-only:no-automatic-installs"


def _is_pip_installable(dep):
    """Installability is a code-owned decision, never derived from
    manifest text. Conservative scope: nothing is pip-installable —
    every dependency is manual-only."""
    return False


def _scope_hash():
    """sha256 of the versioned installer-policy scope string: the policy
    id + scope constant + the canonical resolved HOME + the resolved
    interpreter. Any change to the install policy, the home an install
    would have targeted, or the interpreter invalidates stored
    receipts."""
    scope = "|".join([INSTALLER_POLICY_ID, INSTALLER_SCOPE,
                      "home=" + str(Path.home().resolve()),
                      "python=" + str(Path(sys.executable).resolve())])
    return _ioutil.sha256_text(scope)


def _manifest_digest(manifest):
    """Canonical digest of the manifest OBJECT that was displayed: the
    receipt binds to the parsed content shown to the user (canonical
    JSON), so a file swapped after the prompt can never be silently
    authorized — the next staleness check sees the new bytes."""
    return _ioutil.sha256_text(
        json.dumps(manifest, sort_keys=True, ensure_ascii=True,
                   separators=(",", ":"), allow_nan=False))


def _receipt(manifest, mpath, install_plan):
    """The receipt stored in the first-run state: binds the decision to
    exactly what was displayed — canonical resolved manifest path +
    digest of the canonical JSON of the displayed manifest object, the
    scope hash, and the exact install plan shown."""
    return {"manifest_path": str(mpath),
            "manifest_sha256": _manifest_digest(manifest),
            "scope_hash": _scope_hash(),
            "install_plan": list(install_plan)}


def _receipt_stale(state, workspace=None):
    """(stale, reason): does the stored receipt still match the current
    manifest and scope? Read-only; a missing/malformed receipt is a
    clean refusal, never an acceptance. The install-plan component is
    re-compared inside run_first_run where the current plan is known."""
    rec = (state or {}).get("receipt")
    if not isinstance(rec, dict):
        return True, "receipt missing or malformed"
    manifest, mpath = find_manifest(workspace)
    if mpath is None or manifest is None:
        return True, "dependency manifest missing or unreadable"
    if str(mpath) != rec.get("manifest_path"):
        return True, "dependency manifest path changed"
    try:
        if _manifest_digest(manifest) != rec.get("manifest_sha256"):
            return True, "dependency manifest changed"
    except (ValueError, TypeError):
        return True, "dependency manifest not serializable"
    if rec.get("scope_hash") != _scope_hash():
        return True, ("installer scope changed "
                      "(home, interpreter or install policy)")
    return False, None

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
# measured separately by import at detection.)
REQUIRED_PROBE_IDS = {"python_version", "fcntl_import", "persistence",
                      "knowledge_persist", "requests_fetch"}

_NETWORK_COMMANDS = frozenset({"run-loop", "step", "expand"})

_STR = {
    "zh": {
        "already": "已初始化：本工作区已完成首次启动，无需再次初始化。",
        "invalid": "无效回答：只接受 是 或 否。",
        "invalid_retry": "无效回答，请重新回答 是 或 否（还剩 {n} 次）:",
        "invalid_tty_done": "连续 3 次无效回答，退出（状态未变）。",
        "invalid_pipe": "无效回答（非交互式），退出（状态未变）。",
        "question": "是否按以上纯手动方案初始化本工作区（不会自动安装任何依赖；回答 否 则仅以当前依赖齐全的功能继续）？请回答 是 或 否：",
        "no_install_note": "不安装任何组件，仅使用现有环境已满足依赖的功能。",
    },
    "en": {
        "already": "Already initialized: this workspace has completed first-run.",
        "invalid": "Invalid answer: only Yes or No is accepted.",
        "invalid_retry": "Invalid answer, please answer Yes or No ({n} attempt(s) left):",
        "invalid_tty_done": "3 invalid answers; exiting (state unchanged).",
        "invalid_pipe": "Invalid answer (non-interactive); exiting (state unchanged).",
        "question": "Initialize this workspace under the displayed manual-only plan (nothing is installed automatically; answer No to continue with only the features whose dependencies are already satisfied)? Please answer Yes or No:",
        "no_install_note": "Nothing will be installed; only functions whose dependencies this environment already satisfies may run.",
    },
}


def _now_iso():
    return datetime.now(UTC).isoformat(timespec="seconds")


# ---------------------------------------------------------------- state IO
def state_path(workspace=None):
    """The per-workspace state file, validated through the managed-path
    helper: a symlinked .autolearn/ or a symlinked state file (dangling
    included) is refused with WorkspacePathError instead of being read
    or written through."""
    base = Path(workspace).expanduser().resolve() if workspace else _ioutil.BASE.resolve()
    return _ioutil.workspace_path(base / STATE_DIRNAME, STATE_FILENAME,
                                  base=base)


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
    _ioutil.atomic_write(p, state, base=p.parent.parent)
    return p


def _new_state(workspace, executor_version):
    base = (Path(workspace).expanduser().resolve() if workspace
            else _ioutil.BASE.resolve())
    return {"initialized": False, "decision": None, "decided_at": None,
            "installed": [], "declined": [], "failed_attempts": [],
            "executor_version": executor_version, "workspace": str(base)}


# ---------------------------------------------------------------- manifest
def find_manifest(workspace=None):
    """Locate dependencies.json (manifest v1). The workspace's own copy
    first, then the shipped manifest at the executor tree root. There is
    NO environment-variable override (the AUTOLEARN_DEPENDENCIES_JSON
    test hook is removed — a caller-controlled manifest can never steer
    the gate) and no development-tree fallback. Returns
    (manifest_dict, path) or (None, None)."""
    ws = (Path(workspace).expanduser().resolve() if workspace
          else _ioutil.BASE.resolve())
    cands = [ws / "dependencies.json",
             ROOT / "dependencies.json"]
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
        # import here; the live check runs only at network command dispatch.
        if dep_id == "requests" and status == "unknown":
            status = "present" if _import_ok("requests") else "missing"
        installable = _is_pip_installable(dep)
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


# ---------------------------------------------------------------- verification
def _fast_required_check(workspace=None, *, probe_writes=True):
    """Cheap functional re-check of the doctor 'required' probes, for
    the locked-command gate and the first-run yes path (no full doctor
    run, no network search): python executes, fcntl imports,
    persistence round-trips, a knowledge unit round-trips. Returns a
    list of missing ids. probe_writes=False skips the scratch-dir
    persistence probes entirely (access-bit check only) — used by the
    gate so a refused operation never creates directories.

    The probe files live in an exclusive TemporaryDirectory INSIDE the
    workspace — never a predictable name under runs/ or domains/, and
    no rmtree of any pre-existing path. The managed runs/domains roots
    are validated for symlinks before the probe writes."""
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
    # Validate the managed roots first (symlink-safe); refuse rather
    # than write through a linked directory.
    try:
        _ioutil.workspace_path(base / "runs", base=base)
        _ioutil.workspace_path(base / "domains", base=base)
    except _ioutil.WorkspacePathError:
        return missing + ["workspace-writable", "knowledge-persist"]
    if not probe_writes:
        # Gate callers that must not create even scratch dirs (e.g. a
        # malformed-package operation) get the access-bit check only;
        # real persistence round-trips stay reserved for first-run.
        return missing + ([] if os.access(base, os.W_OK | os.X_OK)
                          else ["workspace-writable"])
    try:
        import tempfile
        _ioutil.safe_mkdir(base)
        with tempfile.TemporaryDirectory(prefix=".firstrun-probe-",
                                         dir=str(base)) as tmp:
            probe_dir = Path(tmp)
            rec = {"probe": "firstrun-persistence", "at": _now_iso(),
                   "step_index": 1}
            h = _ioutil.atomic_write(probe_dir / "checkpoint.json", rec,
                                     base=probe_dir)
            back = _ioutil.load_json(probe_dir / "checkpoint.json")
            if not (back.get("step_index") == 1 and _ioutil.sha256_text(
                    json.dumps(back, ensure_ascii=False, indent=2,
                               sort_keys=True)) == h):
                missing.append("workspace-writable")
            unit = {"knowledge_id": "k-firstrun-probe-1",
                    "claim": "firstrun probe claim (scratch, deleted after readback)",
                    "zone": "CANDIDATE", "validation_status": "NOT_TESTED"}
            _ioutil.atomic_write_text(
                probe_dir / "knowledge.jsonl",
                json.dumps(unit, ensure_ascii=False) + "\n", base=probe_dir)
            rows = [json.loads(ln) for ln in
                    (probe_dir / "knowledge.jsonl").read_text(encoding="utf-8").splitlines()
                    if ln.strip()]
            if not (len(rows) == 1
                    and rows[0]["knowledge_id"] == "k-firstrun-probe-1"):
                missing.append("knowledge-persist")
    except Exception:
        missing += ["workspace-writable", "knowledge-persist"]
    return missing


def _verify_requests_live():
    """Functional probe, mirroring doctor:requests_fetch: a real GET
    of a public page expecting HTTP 200 (and 'Example Domain' for
    example.com). Import success alone never counts.

    Tries example.com, then pypi.org, then wikipedia.org, and passes on
    the first success; fails only when all three fail."""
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


def _command_extra_missing(cmd, args):
    """Per-command forced dependencies checked at the locked-command
    gate. Returns a list of missing manifest ids (empty when satisfied).
    Coordinator ruling G3: only a missing REQUIRED dependency
    hard-refuses its mode. yt-dlp is OPTIONAL: video ingest keeps
    the r9 UNREAD degradation (rc 0, coverage UNREAD, names yt-dlp)
    and is never gate-refused for a missing yt-dlp. Web/video ingest
    and the research loop (run-loop/step/expand) need live requests;
    when the live requests check fails on every target, they are
    refused naming requests before looking up the run. Paper/audio/
    local ingest is NOT gated on optional tools: the executor degrades
    those to explicit UNREAD records by design (RC1-F)."""
    if cmd in _NETWORK_COMMANDS or (
            cmd == "ingest" and getattr(args, "kind", None) in ("web", "video")):
        ok, _ = _verify_requests_live()
        if not ok:
            return ["requests"]
    return []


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
        out.write("Install plan: NOTHING is auto-installed — every "
                  "dependency is manual-only (installer policy "
                  + INSTALLER_POLICY_ID + ", " + INSTALLER_SCOPE + ").\n")
    manual = [r["id"] for r in rows
              if r["status"] == "missing" and not r["installable"]]
    if manual:
        out.write("Missing — manual steps for the host owner (never "
                  "auto-installed): " + ", ".join(manual) + "\n")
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
                  stdin=None, stdout=None, reconfigure=False):
    """Run the first-run flow for one workspace. Returns an exit code:
    0 initialised, 2 refused / failed / invalid answer. `reconfigure`
    forces a fresh prompt even when the workspace is already
    initialised; a stale receipt (manifest or scope changed) locks the
    old state the same way before prompting."""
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
        stale, stale_reason = _receipt_stale(state, str(ws))
        if reconfigure or stale:
            # Lock the old authorization BEFORE prompting again: the
            # persisted state goes back to uninitialized, carrying the
            # prior failures, so a crashed or refused reconfigure never
            # leaves the stale decision standing.
            why = ("reconfigure requested"
                   if reconfigure and not stale
                   else (stale_reason or "receipt stale"))
            locked = _new_state(str(ws), executor_version)
            locked["failed_attempts"] = list(state.get("failed_attempts") or []) + [{
                "at": _now_iso(), "component": "receipt", "stage": "stale",
                "detail": why}]
            _write_state(locked, str(ws))
            state = locked
            stdout.write("First-run receipt locked (" + why +
                         "); please answer again.\n")
            stdout.flush()
        else:
            # Current receipt, still initialized: report only — no write
            # (in particular the executor version is never rewritten).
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
    # accept invalid answers without ever asking. The yes-path runs
    # local required checks and records installed=[].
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
                      "failed_attempts": prior_failures,
                      "receipt": _receipt(manifest, mpath, missing_installable)})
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

    # "Yes": nothing is installable (manual-only policy), so nothing is
    # installed and no remote request is made solely for initialization —
    # doctor and the actual web commands own the functional live checks.
    # The cheap LOCAL required re-checks still run: a workspace whose
    # required environment is broken does not initialize.
    failures, installed = [], []
    fast_missing = _fast_required_check(str(ws))
    for cid in fast_missing:
        failures.append({"at": _now_iso(), "component": cid,
                         "stage": "verify",
                         "detail": "required functional re-check failed"})

    if failures:
        state = _new_state(str(ws), executor_version)
        state["failed_attempts"] = prior_failures + failures
        _write_state(state, str(ws))
        stdout.write("first-run FAILED: verification failed for: "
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
                  "declined": [], "failed_attempts": prior_failures,
                  "receipt": _receipt(manifest, mpath, missing_installable)})
    _write_state(state, str(ws))
    stdout.write("Initialized (decision=yes). Installed: "
                 + (", ".join(sorted(installed)) or "nothing — manual-only scope, "
                    "every dependency is installed by the host owner")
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
    # Read-only staleness flag: report it, never write it back.
    stale, reason = _receipt_stale(state, workspace)
    shown = dict(state)
    shown["receipt_stale"] = stale
    if stale:
        shown["initialized"] = False
        shown["receipt_stale_reason"] = reason
        shown["remedy"] = "re-run `first-run --reconfigure` for this workspace"
    print(json.dumps(shown, ensure_ascii=False, indent=2))
    return 0


# ---------------------------------------------------------------- the gate
def gate_check(cmd, args=None, workspace=None):
    """Enforce the gate for one locked command. Returns None when the
    command may run, else (exit_code, message) — exit 2, naming
    first-run. Read-only: never writes state, never installs. A stale
    receipt (manifest or scope changed) refuses BOTH decisions; the
    remedy is `first-run --reconfigure`."""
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
    stale, stale_reason = _receipt_stale(state, workspace)
    if stale:
        return (2, "AutoLearn Pro first-run gate: the first-run receipt "
                   f"for {ws} is stale ({stale_reason}); the earlier "
                   "decision no longer authorizes current conditions. "
                   "Re-run `first-run --reconfigure` to answer again.")
    if state.get("decision") in ("yes", "no"):
        # BOTH decisions re-check the required dependencies at
        # command time: a yes receipt does not make a broken environment
        # runnable, and a no receipt never promised anything was
        # installed. probe_writes=False keeps the gate side-effect-free —
        # no scratch dir is created on the managed paths for a check.
        missing = _fast_required_check(workspace, probe_writes=False)
        missing += _command_extra_missing(cmd, args)
        missing = sorted(set(missing))
        if missing:
            return (2, "AutoLearn Pro first-run gate: command "
                       f"'{cmd}' needs missing required dependencies: "
                       + ", ".join(missing)
                       + ". Install them manually, then re-run "
                         "`first-run --reconfigure` for this workspace "
                         f"(current decision: {state.get('decision')}).")
        return None
    return (2, "AutoLearn Pro first-run gate: workspace "
               f"{ws} has an unknown first-run decision "
               f"({state.get('decision')!r}). {hint}")
