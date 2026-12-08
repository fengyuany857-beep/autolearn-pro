#!/usr/bin/env python3
"""AutoLearn Pro — Bootstrap: universal install + Doctor entry (RC1 group F).

What it does, in order:
  1. Loads the machine-readable dependency manifest (dependencies.json).
     Manifest lookup: <workspace>/dependencies.json, then the directory
     containing this script's parent (the release root), then
     rc1-work/group-f/dependencies.json under the same root.
  2. Lays out a fresh workspace skeleton (bin/core/adapters/blind code
     copied from --source; runs/domains/contracts/seeds/holdout/logs dirs)
     WITHOUT touching any existing state (existing files are never
     overwritten; an existing workspace is reused as-is).
  3. Runs Doctor (bin/doctor.py, --no-live unless --live) and prints the
     per-dependency plan: present / missing-installable / missing-manual /
     degraded-by-design.
  4. Installs NOTHING unless --allow-install is passed. With it, only
     user-local installs happen:
       - yt-dlp: a venv is created at $HOME/workspace/tools/yt-venv
         (the exact path bin/autolearn.py ingest reads) and pip-installs
         yt-dlp there. If venv creation fails, pip --user installs it and
         a symlink is placed at the canonical venv path; the report says
         which path was taken.
       - requests / PyYAML / numpy: pip install --user (only the ones
         Doctor found missing).
     System packages (poppler-utils, ffmpeg) and any paid service are
     NEVER installed automatically: Bootstrap prints the exact manual
     command and marks the dependency missing-manual.
  5. Runs Doctor again and reports the before/after delta.

Hard boundaries (task req 10): no global config is modified (no apt, no
/etc, no shell rc files, no system python); no private data is
transmitted (the only network use is pip downloading public packages
from PyPI, and Doctor's public probes); no paid service is installed or
configured; no cron/scheduler is created. Installing requires the
--allow-install flag AND the plan printed first; --yes confirms the
printed plan. Without --allow-install this is a dry run (plan only).

Usage:
  python3 bin/bootstrap.py --source SRC --workspace WS [--allow-install] [--yes] [--live]
  python3 bin/bootstrap.py --source SRC --workspace WS --allow-install --yes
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

CODE_DIRS = ("bin", "core", "adapters", "blind")
STATE_DIRS = ("runs", "domains", "contracts", "seeds", "holdout", "logs")
MANUAL_INSTALL_CMDS = {
    "poppler-pdftotext-pdfinfo": "sudo apt install -y poppler-utils   # or: brew install poppler (macOS)",
    "ffmpeg-ffprobe": "sudo apt install -y ffmpeg   # or: brew install ffmpeg (macOS)",
    "curl": "sudo apt install -y curl",
}
PIP_INSTALLABLE = {"requests": "requests", "pyyaml": "PyYAML", "numpy": "numpy"}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def find_manifest(source, workspace):
    cands = [Path(workspace) / "dependencies.json",
             Path(source) / "dependencies.json",
             Path(source) / "rc1-work/group-f/dependencies.json",
             ROOT / "dependencies.json",
             ROOT / "rc1-work/group-f/dependencies.json"]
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
    src = Path(source).expanduser().resolve()
    ws = Path(workspace).expanduser().resolve()
    copied, skipped = [], []
    for d in CODE_DIRS:
        sdir, tdir = src / d, ws / d
        tdir.mkdir(parents=True, exist_ok=True)
        if not sdir.exists():
            continue
        for f in sorted(sdir.glob("*.py")) + sorted(sdir.glob("*.json")):
            t = tdir / f.name
            if t.exists():
                skipped.append(str(t))
            else:
                shutil.copy2(f, t)
                copied.append(str(t))
        # sub-packages (core/* is flat .py files; keep it simple)
    for d in STATE_DIRS:
        (ws / d).mkdir(parents=True, exist_ok=True)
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


def install_yt_dlp(home):
    """Create the canonical venv and pip-install yt-dlp there. Returns a
    dict describing what actually happened (venv / user+symlink / failed)."""
    venv = Path(home) / "workspace/tools/yt-venv"
    exe = venv / "bin/yt-dlp"
    if exe.exists():
        return {"method": "already-present", "path": str(exe)}
    venv.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([sys.executable, "-m", "venv", str(venv)],
                       capture_output=True, text=True, timeout=300)
    if r.returncode == 0 and (venv / "bin/pip").exists():
        p = subprocess.run([str(venv / "bin/pip"), "install", "-q", "yt-dlp"],
                           capture_output=True, text=True, timeout=600)
        if p.returncode == 0 and exe.exists():
            v = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=60)
            return {"method": "venv", "path": str(exe),
                    "version": (v.stdout or "").strip().splitlines()[0] if v.stdout.strip() else "?"}
        return {"method": "venv-pip-failed", "path": str(exe),
                "detail": (p.stderr or p.stdout)[-300:]}
    # Fallback: pip --user, then symlink into the canonical path.
    p = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--user", "yt-dlp"],
                       capture_output=True, text=True, timeout=600)
    user_bin = Path.home() / ".local/bin/yt-dlp"
    if p.returncode == 0 and user_bin.exists():
        exe.parent.mkdir(parents=True, exist_ok=True)
        if exe.exists() or exe.is_symlink():
            exe.unlink()
        exe.symlink_to(user_bin)
        return {"method": "user+symlink", "path": str(exe), "target": str(user_bin)}
    return {"method": "failed", "path": str(exe),
            "detail": ((p.stderr or p.stdout) + (r.stderr or ""))[-300:]}


def pip_user_install(packages):
    """pip install --user for missing pure-Python packages. Returns per-package rc."""
    out = {}
    for pkg in packages:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--user", pkg],
                           capture_output=True, text=True, timeout=600)
        out[pkg] = {"rc": r.returncode,
                    "detail": "" if r.returncode == 0 else (r.stderr or r.stdout)[-300:]}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="AutoLearn Pro Bootstrap — universal install + Doctor")
    ap.add_argument("--source", default=str(ROOT), help="release/source tree to copy code from")
    ap.add_argument("--workspace", default=None,
                    help="workspace root (default: $AUTOLEARN_BASE or ~/workspace/autolearn)")
    ap.add_argument("--allow-install", action="store_true",
                    help="permit user-local installs (yt-dlp venv, pip --user). Nothing installs without this.")
    ap.add_argument("--yes", action="store_true", help="confirm the printed install plan")
    ap.add_argument("--live", action="store_true", help="run Doctor with live network probes")
    ap.add_argument("--live-video", action="store_true", help="also run the real yt-dlp subtitle probe")
    ap.add_argument("--first-run", action="store_true", help="RC1-GATE: run the mandatory first-run gate flow (core/firstrun.py, shared with autolearn first-run) after laying out the workspace, then exit with its code")
    ap.add_argument("--lang", default=None, choices=["en", "zh"], help="first-run question language (default: from LANG/LC_ALL)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    home = Path.home()
    ws = Path(args.workspace).expanduser().resolve() if args.workspace else \
        Path(os.environ.get("AUTOLEARN_BASE") or (home / "workspace/autolearn")).expanduser().resolve()
    report = {"bootstrap_at": _now(), "source": str(Path(args.source).expanduser().resolve()),
              "workspace": str(ws), "allow_install": bool(args.allow_install),
              "steps": [], "installs": {}, "manual_steps": []}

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
                gate_mod.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_gate, gate_mod)
                report["steps"].append("first-run: copied core/firstrun.py from the current tree (source predates the gate)")
        sys.path.insert(0, str(ROOT / "bin"))
        import immunity as _immunity
        from core import firstrun as _firstrun
        report["steps"].append("first-run: delegating to the shared first-run core flow (core/firstrun.py)")
        rc = _firstrun.run_first_run(
            workspace=str(ws),
            executor_version=_immunity.EXECUTOR_VERSION,
            lang=args.lang)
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

    # The yt-dlp venv lives under the install HOME, matching the hardcoded
    # path bin/autolearn.py ingest reads (Path.home()/workspace/tools/...).
    report["yt_dlp_canonical_path"] = str(home / "workspace/tools/yt-venv/bin/yt-dlp")

    before, _rc = run_doctor(ws, live=args.live, live_video=False)
    report["doctor_before"] = before.get("summary", {})
    probes = {p["id"]: p for p in before.get("probes", [])}
    report["steps"].append(f"doctor before: {before.get('summary', {})}")

    # --- plan ------------------------------------------------------
    plan_install, plan_manual = [], []
    if probes.get("yt_dlp_location", {}).get("ok") is not True:
        plan_install.append("yt-dlp (venv at $HOME/workspace/tools/yt-venv)")
    for pid, pkg in (("yaml_parse", "PyYAML"), ("numpy_compute", "numpy")):
        if probes.get(pid, {}).get("ok") is not True:
            plan_install.append(f"{pkg} (pip --user)")
    if probes.get("requests_fetch", {}).get("ok") is not True and args.live:
        plan_install.append("requests (pip --user)")
    for dep, cmd in MANUAL_INSTALL_CMDS.items():
        pid = {"poppler-pdftotext-pdfinfo": "paper_parse",
               "ffmpeg-ffprobe": "media_probe", "curl": "presence:curl"}[dep]
        if probes.get(pid, {}).get("ok") is not True:
            plan_manual.append(f"{dep}: {cmd}")
    report["plan_install"] = plan_install
    report["plan_manual"] = plan_manual
    if plan_manual:
        report["manual_steps"] = plan_manual
    if plan_install and not args.allow_install:
        report["steps"].append("install plan present but --allow-install NOT passed: dry run only, nothing installed")
    if plan_install and args.allow_install and not args.yes:
        report["steps"].append("install plan present and --allow-install passed but --yes NOT passed: nothing installed (confirm with --yes)")
    if plan_install and args.allow_install and args.yes:
        report["steps"].append(f"installing with authorization (--allow-install --yes): {plan_install}")
        if any("yt-dlp" in p for p in plan_install):
            report["installs"]["yt-dlp"] = install_yt_dlp(home)
        pip_pkgs = [PIP_INSTALLABLE[k] for k in ("requests", "pyyaml", "numpy")
                    if any(k in p.lower() or PIP_INSTALLABLE[k].lower() in p.lower() for p in plan_install)]
        # requests only attempted when its probe actually failed live; yaml/numpy from plan
        pip_pkgs = sorted(set(pip_pkgs))
        if pip_pkgs:
            report["installs"]["pip_user"] = pip_user_install(pip_pkgs)
        report["steps"].append(f"installs finished: {report['installs']}")
    if plan_manual:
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
        if plan_install:
            print(f"install plan: {plan_install}")
        if plan_manual:
            print("manual (host owner only, never auto-installed):")
            for m in plan_manual:
                print(f"   {m}")
        if report["installs"]:
            print(f"installs: {json.dumps(report['installs'], ensure_ascii=False)}")
        print(f"doctor before: {report['doctor_before']}")
        print(f"doctor after: {report['doctor_after']}")
        print("RESULT: " + ("OK — all required probes pass" if report["exit_ok"]
                            else "REQUIRED PROBES STILL FAILING — see doctor_after.required_failures (not silently ignored)"))
    return 0 if report["exit_ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
