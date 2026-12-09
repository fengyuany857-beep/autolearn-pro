#!/usr/bin/env python3
"""AutoLearn Pro — Bootstrap: universal install + Doctor entry (RC1 group F).

What it does, in order:
  1. Loads the machine-readable dependency manifest (dependencies.json)
     as descriptive metadata. Manifest lookup: <workspace>/dependencies.json,
     then the directory containing this script's parent (the release root).
     There is no development-tree fallback and no env-var override.
  2. Lays out a fresh workspace skeleton (bin/core/adapters/blind code
     copied from --source; runs/domains/contracts/seeds/holdout/logs dirs)
     WITHOUT touching any existing state (existing files are never
     overwritten; an existing workspace is reused as-is).
  3. Runs Doctor (bin/doctor.py, --no-live unless --live) and prints the
     per-dependency plan: present / missing-manual / degraded-by-design.
  4. Installs NOTHING — RC1 hardening removed every installer path.
     --allow-install / --yes are still recognised for compatibility but
     fail immediately directing the user at `--first-run`; all
     dependencies are manual-only now.
  5. Runs Doctor again and reports the before/after delta.

Hard boundaries: no global config is modified (no apt, no /etc, no shell
rc files, no system python); no private data is transmitted (the only
network use is Doctor's public probes, with --live); no paid service is
installed or configured; no cron/scheduler is created. Setup-only.

Usage:
  python3 bin/bootstrap.py --source SRC --workspace WS [--live]
  python3 bin/bootstrap.py --source SRC --workspace WS --first-run [--reconfigure]
Stdlib only. Exit 0 = bootstrap complete (all required Doctor probes pass
afterwards); 2 = a required probe still fails (listed, not hidden).
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import ioutil as _ioutil

CODE_DIRS = ("bin", "core", "adapters", "blind")
STATE_DIRS = ("runs", "domains", "contracts", "seeds", "holdout", "logs")
MANUAL_INSTALL_CMDS = {
    "poppler-pdftotext-pdfinfo": "sudo apt install -y poppler-utils   # or: brew install poppler (macOS)",
    "ffmpeg-ffprobe": "sudo apt install -y ffmpeg   # or: brew install ffmpeg (macOS)",
    "curl": "sudo apt install -y curl",
}

def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def find_manifest(source, workspace):
    """The workspace copy, then the source/release copy, then the shipped
    one — no development-tree fallback, no env-var override."""
    cands = [Path(workspace) / "dependencies.json",
             Path(source) / "dependencies.json",
             ROOT / "dependencies.json"]
    for c in cands:
        if c.exists():
            return c
    return None


def load_manifest(source, workspace):
    p = find_manifest(source, workspace)
    if p is None:
        return None, None
    return json.loads(p.read_text(encoding="utf-8")), p


def layout_workspace(source, workspace):
    """Copy code dirs (never overwrite existing files) and create state dirs."""
    import stat as _stat
    src = Path(source).expanduser().resolve()
    ws = Path(workspace).expanduser().resolve()
    # Preflight every target directory before creating any directory or
    # copying any file so a symlinked/non-directory component refuses
    # with zero leftover artifacts.
    if os.path.lexists(ws):
        st_ws = os.lstat(ws)
        if not _stat.S_ISDIR(st_ws.st_mode):
            raise _ioutil.WorkspacePathError(f"unsafe workspace root: {ws}")
    for d in (*CODE_DIRS, *STATE_DIRS):
        tdir = ws / d
        if os.path.lexists(tdir):
            st = os.lstat(tdir)
            if not _stat.S_ISDIR(st.st_mode):
                raise _ioutil.WorkspacePathError(f"unsafe path component: {tdir}")
    copied, skipped = [], []
    for d in CODE_DIRS:
        sdir, tdir = src / d, ws / d
        _ioutil.safe_mkdir(tdir, base=ws)
        if not sdir.exists():
            continue
        for f in sorted(sdir.glob("*.py")) + sorted(sdir.glob("*.json")):
            t = tdir / f.name
            # lexists: an existing symlink at the target counts as
            # existing — skipped, never followed (a symlinked PARENT
            # dir is refused by the copy itself).
            if os.path.lexists(t):
                skipped.append(str(t))
            else:
                _ioutil.safe_copy_file(f, t, base=ws)
                copied.append(str(t))
        # sub-packages (core/* is flat .py files; keep it simple)
    for d in STATE_DIRS:
        _ioutil.safe_mkdir(ws / d, base=ws)
    # __init__ markers for the copied core package
    return ws, copied, skipped


def run_doctor(workspace, live, live_video=False):
    env = dict(os.environ)
    env["AUTOLEARN_BASE"] = str(Path(workspace).expanduser().resolve())
    env["HOME"] = os.environ.get("HOME", str(Path.home()))
    cmd = [sys.executable, str(ROOT / "bin/doctor.py"),
           "--workspace", str(workspace), "--json"]
    if not live:
        cmd.append("--no-live")
    if live_video:
        cmd.append("--live-video")
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600, env=env)
    try:
        return json.loads(r.stdout), r.returncode
    except Exception:
        return {"error": "doctor produced no JSON", "stdout": r.stdout[-500:],
                "stderr": r.stderr[-500:], "probes": []}, 2


def main(argv=None):
    ap = argparse.ArgumentParser(description="AutoLearn Pro Bootstrap — universal install + Doctor")
    ap.add_argument("--source", default=str(ROOT), help="release/source tree to copy code from")
    ap.add_argument("--workspace", default=None,
                    help="workspace root (default: $AUTOLEARN_BASE or ~/workspace/autolearn)")
    ap.add_argument("--allow-install", action="store_true",
                    help="REMOVED (RC1 hardening): recognised for compatibility but fails — use --first-run")
    ap.add_argument("--yes", action="store_true",
                    help="REMOVED (RC1 hardening): recognised for compatibility but fails — use --first-run")
    ap.add_argument("--reconfigure", action="store_true",
                    help="with --first-run: lock the current receipt and answer the prompt again")
    ap.add_argument("--live", action="store_true", help="run Doctor with live network probes")
    ap.add_argument("--live-video", action="store_true", help="also run the real yt-dlp subtitle probe")
    ap.add_argument("--first-run", action="store_true", help="RC1-GATE: run the mandatory first-run gate flow (core/firstrun.py, shared with autolearn first-run) after laying out the workspace, then exit with its code")
    ap.add_argument("--lang", default=None, choices=["en", "zh"], help="first-run question language (default: from LANG/LC_ALL)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    # RC1 hardening: bootstrap never installs. The legacy flags stay
    # argparse-recognised but fail EARLY — before any workspace layout —
    # directing the user at the first-run gate. Setup-only mode
    # (no flags) remains non-installing.
    if args.allow_install or args.yes:
        print(json.dumps({"ok": False,
                          "error": "bootstrap no longer installs anything: "
                                   "--allow-install/--yes were removed (RC1 hardening). "
                                   "Run `python3 bin/bootstrap.py --first-run` (or "
                                   "`python3 bin/autolearn.py first-run`) and answer the "
                                   "prompt; dependencies are manual-only now."},
                         ensure_ascii=False), file=sys.stderr)
        return 2

    home = Path.home()
    ws = Path(args.workspace).expanduser().resolve() if args.workspace else \
        Path(os.environ.get("AUTOLEARN_BASE") or (home / "workspace/autolearn")).expanduser().resolve()
    report = {"bootstrap_at": _now(), "source": str(Path(args.source).expanduser().resolve()),
              "workspace": str(ws),
              "steps": [], "manual_steps": []}

    manifest, mpath = load_manifest(args.source, ws)
    report["manifest"] = str(mpath) if mpath else None
    report["manifest_entries"] = len(manifest["dependencies"]) if manifest else 0
    if manifest is None:
        report["steps"].append("WARNING: dependencies.json not found; continuing with Doctor only (manifest lookup failed)")
    else:
        report["steps"].append(f"manifest loaded: {mpath} ({len(manifest['dependencies'])} dependencies, "
                               f"manifest_version {manifest.get('manifest_version')})")

    ws, copied, skipped = layout_workspace(args.source, ws)
    report["steps"].append(f"workspace layout: {len(copied)} code files copied, {len(skipped)} existing files kept (never overwritten)")
    report["copied"] = copied

    if args.first_run:
        # RC1-GATE: --first-run shares the first-run core flow
        # (core/firstrun.py) with `autolearn first-run` — one flow, not
        # two implementations. Layout already ran above, so the
        # workspace has its code dirs; ensure the gate module itself is
        # present even when --source is an older tree without it.
        gate_mod = ws / "core" / "firstrun.py"
        if not gate_mod.exists():
            src_gate = ROOT / "core" / "firstrun.py"
            if src_gate.exists():
                _ioutil.safe_mkdir(gate_mod.parent, base=ws)
                _ioutil.safe_copy_file(src_gate, gate_mod, base=ws)
                report["steps"].append("first-run: copied core/firstrun.py from the current tree (source predates the gate)")
        sys.path.insert(0, str(ROOT / "bin"))
        import immunity as _immunity
        from core import firstrun as _firstrun
        report["steps"].append("first-run: delegating to the shared first-run core flow (core/firstrun.py)")
        rc = _firstrun.run_first_run(
            workspace=str(ws),
            executor_version=_immunity.EXECUTOR_VERSION,
            lang=args.lang,
            reconfigure=args.reconfigure)
        report["first_run_rc"] = rc
        text = json.dumps(report, ensure_ascii=False, indent=2)
        if args.json:
            print(text)
        else:
            print("Bootstrap --first-run " + report["bootstrap_at"])
            print("source=" + report["source"] + "\nworkspace=" + report["workspace"])
            for st in report["steps"]:
                print(" - " + st)
            print("RESULT: " + ("OK — workspace initialized" if rc == 0
                                else "FIRST-RUN DID NOT COMPLETE (see above)"))
        return rc

    # The yt-dlp venv path bin/autolearn.py ingest reads — displayed for
    # the host owner's manual install; bootstrap never creates it.
    report["yt_dlp_canonical_path"] = str(home / "workspace/tools/yt-venv/bin/yt-dlp")

    before, _rc = run_doctor(ws, live=args.live, live_video=False)
    report["doctor_before"] = before.get("summary", {})
    probes = {p["id"]: p for p in before.get("probes", [])}
    report["steps"].append(f"doctor before: {before.get('summary', {})}")

    # --- plan: MANUAL ONLY --------------------------------------------
    # Nothing is auto-installed (RC1 hardening): every gap Doctor finds
    # is reported as a manual step for the host owner.
    plan_manual = []
    if probes.get("yt_dlp_location", {}).get("ok") is not True:
        plan_manual.append("yt-dlp: python3 -m venv ~/workspace/tools/yt-venv && "
                           "~/workspace/tools/yt-venv/bin/pip install yt-dlp")
    for pid, pkg in (("yaml_parse", "PyYAML"), ("numpy_compute", "numpy")):
        if probes.get(pid, {}).get("ok") is not True:
            plan_manual.append(f"{pkg}: python3 -m pip install --user {pkg.lower()}")
    if args.live and probes.get("requests_fetch", {}).get("ok") is not True:
        plan_manual.append("requests: python3 -m pip install --user requests")
    for dep, cmd in MANUAL_INSTALL_CMDS.items():
        pid = {"poppler-pdftotext-pdfinfo": "paper_parse",
               "ffmpeg-ffprobe": "media_probe", "curl": "presence:curl"}[dep]
        if probes.get(pid, {}).get("ok") is not True:
            plan_manual.append(f"{dep}: {cmd}")
    report["plan_manual"] = plan_manual
    if plan_manual:
        report["manual_steps"] = plan_manual
        report["steps"].append("manual steps (never auto-installed; host owner runs them): " + "; ".join(plan_manual))

    after, _rc2 = run_doctor(ws, live=args.live, live_video=args.live_video)
    report["doctor_after"] = after.get("summary", {})
    s = after.get("summary", {})
    report["exit_ok"] = bool(s.get("exit_ok"))
    report["steps"].append(f"doctor after: {s}")

    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json:
        print(text)
    else:
        print(f"Bootstrap {report['bootstrap_at']}")
        print(f"source={report['source']}\nworkspace={report['workspace']}")
        print(f"manifest: {report['manifest']} ({report['manifest_entries']} entries)")
        for st in report["steps"]:
            print(f" - {st}")
        if plan_manual:
            print("manual (host owner only, never auto-installed):")
            for m in plan_manual:
                print(f"   {m}")
        print(f"doctor before: {report['doctor_before']}")
        print(f"doctor after: {report['doctor_after']}")
        print("RESULT: " + ("OK — all required probes pass" if report["exit_ok"]
                            else "REQUIRED PROBES STILL FAILING — see doctor_after.required_failures (not silently ignored)"))
    return 0 if report["exit_ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
