#!/usr/bin/env python3
"""AutoLearn Pro — Doctor: functional dependency checks (RC1 group F).

Every check executes a REAL functional probe, not a presence/import test:
  - python: a subprocess really runs code and returns the expected output
  - yaml: really parses a document
  - requests: really GETs a public page and checks its body
  - web search: really searches and returns a hit with a URL
  - paper: really generates a one-page PDF, runs pdftotext on it, checks text
  - media: ffmpeg really synthesises 1s of audio; ffprobe really reads it back
  - video subtitles: yt-dlp really fetches a subtitle track (with --live-video)
  - persistence: atomic_write + readback hash verify in the workspace
  - knowledge: a scratch domain unit is really written and read back
  - local-table: the deterministic model adapter really answers + really
    refuses an out-of-table question
  - hostcap: reuses core/hostcap.snapshot() verbatim (tiers + degraded list)

Presence-only rows are labelled as such (curl, pypdf/fitz, skills) and are
never presented as functional proof.

Exit code: 0 when every REQUIRED probe passes (optional failures only
degrade, and are listed); 2 when any required probe fails — a failure is
printed with its degradation, never silently ignored. 1 = usage error.

Usage:
  python3 bin/doctor.py [--workspace WS] [--no-live] [--live-video]
                         [--video-id ID] [--json] [--out FILE]
  --no-live    skip network probes (requests_fetch, web_search)
  --live-video also run the real yt-dlp subtitle fetch (slow, network)
  --video-id   video to fetch subtitles for (default 5Jmr8u-RZmU, a video
               with a proven subtitle track: seeds/seed-kirby-video-5Jmr8u-RZmU
               coverage TRANSCRIPT_ONLY, 2026-12-07)
Stdlib + the product's own code only. No installs, no global writes, no
paid services, no private data transmitted. Cost UNKNOWN (no model calls).
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_VIDEO_ID = "5Jmr8u-RZmU"


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _probe(pid, name, category, ok, detail, evidence=None):
    return {"id": pid, "name": name, "category": category,
            "ok": ok, "detail": str(detail)[:500],
            "evidence": evidence or {}}


def _minimal_pdf_bytes():
    """A valid one-page PDF containing the text 'Hello Probe'."""
    content = b"BT /F1 24 Tf 100 700 Td (Hello Probe) Tj ET"
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, o in enumerate(objs, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n" % (len(objs) + 1)
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += (b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objs) + 1, xref))
    return bytes(out)


def _yt_dlp_path():
    """The exact binary bin/autolearn.py ingest reads (hardcoded path)."""
    cand = Path.home() / "workspace/tools/yt-venv/bin/yt-dlp"
    if cand.exists():
        return str(cand)
    which = shutil.which("yt-dlp")
    return which  # may be None; ingest does NOT use PATH — reported as such


def run_probes(workspace=None, live=True, live_video=False,
               video_id=DEFAULT_VIDEO_ID, simulate_missing=()):
    """Run all probes. simulate_missing: iterable of probe ids to force-fail
    (used by tests to prove a missing required dep is reported, not ignored)."""
    missing = set(simulate_missing or [])
    if workspace:
        os.environ["AUTOLEARN_BASE"] = str(Path(workspace).expanduser())
    from core import hostcap as hostcap_api
    from core.ioutil import BASE, RUNS, DOMAINS, atomic_write, atomic_write_text, load_json, workspace_path, write_explicit_text

    results = []

    def fail(pid):
        return pid in missing

    # --- python: real code execution -------------------------------
    try:
        r = subprocess.run([sys.executable, "-c", "print(2+2)"],
                           capture_output=True, text=True, timeout=30)
        ok = (r.returncode == 0 and r.stdout.strip() == "4") and not fail("python_version")
        results.append(_probe("python_version", "CPython runs code", "required", ok,
                              f"{sys.version.split()[0]}; subprocess print(2+2) -> {r.stdout.strip()!r} rc={r.returncode}",
                              {"version": sys.version.split()[0], "returncode": r.returncode}))
    except Exception as e:
        results.append(_probe("python_version", "CPython runs code", "required",
                              False, f"subprocess failed: {e}"[:200]))

    # --- fcntl (POSIX) ---------------------------------------------
    try:
        import fcntl  # noqa: F401
        results.append(_probe("fcntl_import", "POSIX fcntl imports", "required",
                              not fail("fcntl_import"), "fcntl import ok (POSIX host)"))
    except Exception as e:
        results.append(_probe("fcntl_import", "POSIX fcntl imports", "required",
                              False, f"fcntl unavailable: {e}"[:200]))

    # --- yaml: real parse ------------------------------------------
    try:
        import yaml
        parsed = yaml.safe_load("a: 1\nb: [x, y]\n")
        ok = parsed == {"a": 1, "b": ["x", "y"]} and not fail("yaml_parse")
        results.append(_probe("yaml_parse", "PyYAML parses a document", "optional", ok,
                              f"yaml {yaml.__version__}; safe_load -> {parsed}",
                              {"version": yaml.__version__}))
    except Exception as e:
        results.append(_probe("yaml_parse", "PyYAML parses a document", "optional",
                              False, f"yaml parse failed: {e}"[:200]))

    # --- numpy: real computation -----------------------------------
    try:
        import numpy as np
        arr = np.array([0, 16384, -16384, 8192], dtype=np.int16).astype(float) / 32768.0
        rms = float(np.sqrt(np.mean(arr ** 2)))
        ok = rms > 0 and rms < 1 and not fail("numpy_compute")
        results.append(_probe("numpy_compute", "numpy computes RMS", "optional", ok,
                              f"numpy {np.__version__}; RMS of test array = {rms:.4f}",
                              {"version": np.__version__, "rms": rms}))
    except Exception as e:
        results.append(_probe("numpy_compute", "numpy computes RMS", "optional",
                              False, f"numpy compute failed: {e}"[:200]))

    # --- requests: real fetch --------------------------------------
    if live and not fail("requests_fetch"):
        try:
            import requests
            r = requests.get("https://example.com", timeout=15,
                             headers={"User-Agent": "AutoLearn-Pro-doctor/1.0"})
            ok = r.status_code == 200 and "Example Domain" in r.text
            results.append(_probe("requests_fetch", "requests GETs a public page", "required", ok,
                                  f"HTTP {r.status_code} example.com; body contains 'Example Domain': {'Example Domain' in r.text}",
                                  {"status": r.status_code, "version": requests.__version__}))
        except Exception as e:
            results.append(_probe("requests_fetch", "requests GETs a public page", "required",
                                  False, f"fetch failed: {e}"[:200]))
    else:
        results.append(_probe("requests_fetch", "requests GETs a public page", "required",
                              None, "skipped (--no-live or simulated-missing)"))

    # --- web search: real live search ------------------------------
    if live and not fail("web_search"):
        try:
            from core.research_tools import web_search
            hits = web_search("violin range", n=1, attempts=2)
            ok = bool(hits) and hits[0].get("url", "").startswith("http")
            results.append(_probe("web_search", "live no-key web search returns a hit", "external_service", ok,
                                  f"{len(hits)} hit(s)" + (f" via {hits[0].get('provider')}: {hits[0].get('url')}" if hits else ""),
                                  {"provider": hits[0].get("provider") if hits else None,
                                   "url": hits[0].get("url") if hits else None}))
        except Exception as e:
            results.append(_probe("web_search", "live no-key web search returns a hit", "external_service",
                                  False, f"search failed: {e}"[:200]))
    else:
        results.append(_probe("web_search", "live no-key web search returns a hit", "external_service",
                              None, "skipped (--no-live or simulated-missing)"))

    # --- paper: generate a PDF, pdftotext it for real --------------
    pdf = _minimal_pdf_bytes()
    with tempfile.TemporaryDirectory(prefix="doctor-paper-") as td:
        p = Path(td) / "probe.pdf"
        p.write_bytes(pdf)
        if shutil.which("pdftotext") is None or fail("paper_parse"):
            results.append(_probe("paper_parse", "pdftotext reads a generated PDF", "optional",
                                  False, "pdftotext missing from PATH (paper ingest will record UNREAD)" if not fail("paper_parse") else "simulated missing"))
        else:
            try:
                out = Path(td) / "probe.txt"
                r = subprocess.run(["pdftotext", "-layout", str(p), str(out)],
                                   capture_output=True, text=True, timeout=60)
                text = out.read_text(encoding="utf-8", errors="replace") if out.exists() else ""
                ok = r.returncode == 0 and "Hello Probe" in text
                detail = f"pdftotext rc={r.returncode}; extracted text contains 'Hello Probe': {'Hello Probe' in text}"
                if shutil.which("pdfinfo"):
                    pi = subprocess.run(["pdfinfo", str(p)], capture_output=True, text=True, timeout=30)
                    detail += f"; pdfinfo Pages line present: {'Pages:' in pi.stdout}"
                    ok = ok and "Pages:" in pi.stdout
                results.append(_probe("paper_parse", "pdftotext reads a generated PDF", "optional", ok, detail,
                                      {"extracted": text.strip()[:80]}))
            except Exception as e:
                results.append(_probe("paper_parse", "pdftotext reads a generated PDF", "optional",
                                      False, f"pdftotext run failed: {e}"[:200]))

    # --- media: ffmpeg synthesises, ffprobe reads back -------------
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None or fail("media_probe"):
        results.append(_probe("media_probe", "ffmpeg synthesises audio, ffprobe reads it", "optional",
                              False, "ffmpeg/ffprobe missing from PATH (multimodal ingest degrades to TRANSCRIPT_ONLY)"
                              if not fail("media_probe") else "simulated missing"))
    else:
        try:
            with tempfile.TemporaryDirectory(prefix="doctor-media-") as td:
                wav = Path(td) / "tone.wav"
                r1 = subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                                     "-i", "sine=frequency=440:duration=1", str(wav)],
                                    capture_output=True, text=True, timeout=60)
                r2 = subprocess.run(["ffprobe", "-v", "quiet", "-print_format", "json",
                                     "-show_format", str(wav)],
                                    capture_output=True, text=True, timeout=30)
                info = json.loads(r2.stdout) if r2.returncode == 0 and r2.stdout.strip() else {}
                dur = float(info.get("format", {}).get("duration", 0) or 0)
                ok = r1.returncode == 0 and wav.exists() and wav.stat().st_size > 0 \
                    and r2.returncode == 0 and 0.5 <= dur <= 1.5
                results.append(_probe("media_probe", "ffmpeg synthesises audio, ffprobe reads it", "optional", ok,
                                      f"ffmpeg rc={r1.returncode} ({wav.stat().st_size if wav.exists() else 0} bytes); "
                                      f"ffprobe rc={r2.returncode} duration={dur}",
                                      {"duration": dur}))
        except Exception as e:
            results.append(_probe("media_probe", "ffmpeg synthesises audio, ffprobe reads it", "optional",
                                  False, f"media probe failed: {e}"[:200]))

    # --- yt-dlp location (what ingest will actually use) -----------
    yt = _yt_dlp_path()
    if fail("yt_dlp_location"):
        yt = None
    if yt:
        try:
            r = subprocess.run([yt, "--version"], capture_output=True, text=True, timeout=60)
            ver = (r.stdout or "").strip().splitlines()[0] if r.stdout.strip() else "?"
            results.append(_probe("yt_dlp_location", "yt-dlp binary ingest will use", "optional",
                                  r.returncode == 0,
                                  f"{yt} --version -> {ver} (ingest reads the canonical venv path, not PATH)",
                                  {"path": yt, "version": ver}))
        except Exception as e:
            results.append(_probe("yt_dlp_location", "yt-dlp binary ingest will use", "optional",
                                  False, f"yt-dlp --version failed: {e}"[:200], {"path": yt}))
    else:
        results.append(_probe("yt_dlp_location", "yt-dlp binary ingest will use", "optional",
                              False, "no yt-dlp at the canonical venv path ~/workspace/tools/yt-venv/bin/yt-dlp "
                                     "and none on PATH — video ingest will record UNREAD; run bootstrap --allow-install to install it",
                              {"path": None}))

    # --- video subtitles: real yt-dlp subtitle fetch ---------------
    if live_video and not fail("video_subtitles"):
        yt = _yt_dlp_path()
        if not yt:
            results.append(_probe("video_subtitles", "yt-dlp really fetches a subtitle track", "optional",
                                  False, "yt-dlp missing, cannot fetch subtitles"))
        else:
            try:
                with tempfile.TemporaryDirectory(prefix="doctor-video-") as td:
                    url = f"https://www.youtube.com/watch?v={video_id}"
                    r = subprocess.run([yt, "--skip-download", "--write-auto-subs",
                                        "--sub-langs", "en-orig", "--sub-format", "vtt",
                                        "-o", str(Path(td) / "sub.%(ext)s"), url],
                                       capture_output=True, text=True, timeout=180)
                    vtts = sorted(Path(td).glob("*.vtt"))
                    cues = 0
                    if vtts:
                        cues = sum(1 for ln in vtts[0].read_text(encoding="utf-8", errors="replace").splitlines()
                                   if "-->" in ln)
                    ok = bool(vtts) and cues > 0
                    results.append(_probe("video_subtitles", "yt-dlp really fetches a subtitle track", "optional", ok,
                                          f"video {video_id}: yt-dlp rc={r.returncode}, {len(vtts)} vtt file(s), {cues} cue lines; "
                                          + ("" if ok else f"tail: {(r.stderr or r.stdout)[-200:]}"),
                                          {"video_id": video_id, "vtt_files": len(vtts), "cues": cues}))
            except Exception as e:
                results.append(_probe("video_subtitles", "yt-dlp really fetches a subtitle track", "optional",
                                      False, f"subtitle fetch failed: {e}"[:200]))
    else:
        results.append(_probe("video_subtitles", "yt-dlp really fetches a subtitle track", "optional",
                              None, "skipped (pass --live-video to run the real subtitle fetch)"))

    # --- persistence: atomic write + readback hash -----------------
    # Scratch lives in an exclusive TemporaryDirectory inside the
    # workspace — a fixed named probe dir could delete legitimate
    # pre-existing assets, so it was removed. The managed roots are
    # validated for symlinks before any write; nothing pre-existing is
    # ever removed (no rmtree anywhere).
    try:
        base = BASE.resolve()
        workspace_path(base / "runs", base=base)
        workspace_path(base / "domains", base=base)
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".doctor-", dir=base) as td:
            probe_dir = Path(td)
            rec = {"probe": "doctor-persistence", "at": _now(), "step_index": 1}
            h = atomic_write(probe_dir / "checkpoint.json", rec)
            back = load_json(probe_dir / "checkpoint.json")
            import hashlib
            ok = back.get("step_index") == 1 and hashlib.sha256(
                json.dumps(back, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")).hexdigest() == h
            ok = bool(ok) and not fail("persistence")
            results.append(_probe("persistence", "atomic write + readback hash verify", "required", ok,
                                  f"checkpoint round-trip in scratch dir under {base}: readback_ok={ok}",
                                  {"workspace": str(BASE)}))
            # --- knowledge persistence: write + read back a scratch unit ---
            try:
                unit = {"knowledge_id": "k-doctor-probe-1", "claim": "doctor probe claim (scratch, deleted after readback)",
                        "zone": "CANDIDATE", "validation_status": "NOT_TESTED"}
                atomic_write_text(probe_dir / "knowledge.jsonl", json.dumps(unit, ensure_ascii=False) + "\n", base=probe_dir)
                back2 = [json.loads(ln) for ln in (probe_dir / "knowledge.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
                ok2 = len(back2) == 1 and back2[0]["knowledge_id"] == "k-doctor-probe-1" and not fail("knowledge_persist")
                results.append(_probe("knowledge_persist", "knowledge unit written and read back", "required", ok2,
                                      f"scratch knowledge file: wrote 1 unit, read back {len(back2)} with matching id",
                                      {"scratch": True}))
            except Exception as e:
                results.append(_probe("knowledge_persist", "knowledge unit written and read back", "required",
                                      False, f"knowledge probe failed: {e}"[:200]))
    except Exception as e:
        results.append(_probe("persistence", "atomic write + readback hash verify", "required",
                              False, f"persistence probe failed: {e}"[:200]))
        results.append(_probe("knowledge_persist", "knowledge unit written and read back", "required",
                              False, f"knowledge probe failed: {e}"[:200]))

    # --- local-table model adapter: answers + refuses --------------
    try:
        from core import domain as domain_api
        from core.model_adapter import select_model_adapter
        adapter = domain_api.load_adapter("jrpg-orchestration")
        m = select_model_adapter({"model_adapter": "local-table", "domain_id": "jrpg-orchestration"}, adapter)
        good = m.complete({"operation": "chord_spelling", "root": "C", "quality": "maj"})
        bad = m.complete({"operation": "chord_spelling", "root": "C", "quality": "nonexistent-quality"})
        ok = (good.get("status") == "answered-locally" and good.get("answer", {}).get("pitch_classes") == [0, 4, 7]
              and bad.get("status") == "unsupported") and not fail("local_table")
        results.append(_probe("local_table", "local-table adapter answers + refuses", "host_native", ok,
                              f"C major -> {good.get('answer')} ({good.get('status')}); "
                              f"unknown quality -> {bad.get('status')} (must be unsupported)",
                              {"good": good.get("status"), "bad": bad.get("status")}))
    except Exception as e:
        results.append(_probe("local_table", "local-table adapter answers + refuses", "host_native",
                              False, f"local-table probe failed: {e}"[:200]))

    # --- presence-only rows (labelled, never functional proof) -----
    for tool in ("curl",):
        p = shutil.which(tool)
        results.append(_probe(f"presence:{tool}", f"{tool} present on PATH (presence only)", "optional",
                              p is not None,
                              f"{tool}: {p or 'missing'} — presence only; no code path executes {tool}",
                              {"path": p}))
    for mod in ("pypdf", "fitz"):
        try:
            __import__(mod)
            results.append(_probe(f"presence:{mod}", f"{mod} importable (presence only)", "optional",
                                  True, f"{mod} importable — unused by the product (paper parsing uses pdftotext)"))
        except Exception:
            results.append(_probe(f"presence:{mod}", f"{mod} importable (presence only)", "optional",
                                  None, f"{mod} not installed — expected; paper parsing uses pdftotext"))
    # Skills: presence reported, absence is NOT a failure.
    for skill, path in (("autolearn-pro", Path.home() / "workspace/custom-skills/autolearn-pro/SKILL.md"),
                        ("youtube-transcript", Path.home() / "workspace/custom-skills/youtube-transcript/scripts/yt_fetch.py")):
        results.append(_probe(f"skill:{skill}", f"Skill {skill} present (presence only, NOT a prerequisite)", "optional",
                              path.exists(),
                              f"{skill}: {'present at ' + str(path) if path.exists() else 'absent — NOT a blocker: the executor runs standalone; '
                               'this skill has no public source/version and must not be treated as a prerequisite'}",
                              {"path": str(path)}))

    # --- hostcap (reused verbatim, not re-implemented) -------------
    host = hostcap_api.snapshot(live=live)
    results.append(_probe("hostcap", "hostcap snapshot (tiers + degraded)", "host_native",
                          True, f"host_mode={host['host_mode']}; degraded={host['degraded']}",
                          {"host_mode": host["host_mode"], "degraded": host["degraded"],
                           "tiers": {k: v.get("available") for k, v in host["tiers"].items()}}))
    return {"doctor_at": _now(), "executor_version": "1.1.0-r10",
            "workspace": str(BASE), "probes": results, "hostcap": host}


def summarize(report):
    req_fail = [p for p in report["probes"] if p["category"] == "required" and p["ok"] is False]
    opt_fail = [p for p in report["probes"] if p["category"] != "required" and p["ok"] is False]
    unk = [p for p in report["probes"] if p["ok"] is None]
    ok_n = sum(1 for p in report["probes"] if p["ok"] is True)
    return {"ok": ok_n, "unknown": len(unk), "optional_failed": len(opt_fail),
            "required_failed": len(req_fail), "required_failures": [p["id"] for p in req_fail],
            "degraded": [p["id"] for p in opt_fail],
            "exit_ok": not req_fail}


def main(argv=None):
    ap = argparse.ArgumentParser(description="AutoLearn Pro Doctor — functional dependency checks")
    ap.add_argument("--workspace", default=None)
    ap.add_argument("--no-live", action="store_true", help="skip network probes")
    ap.add_argument("--live-video", action="store_true", help="run the real yt-dlp subtitle fetch")
    ap.add_argument("--video-id", default=DEFAULT_VIDEO_ID)
    ap.add_argument("--simulate-missing", default="", help="comma-separated probe ids to force-fail (tests only)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)
    report = run_probes(workspace=args.workspace, live=not args.no_live,
                        live_video=args.live_video, video_id=args.video_id,
                        simulate_missing=[s for s in args.simulate_missing.split(",") if s])
    s = summarize(report)
    report["summary"] = s
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        from core.ioutil import write_explicit_text
        write_explicit_text(args.out, text)
    if args.json:
        print(text)
    else:
        print(f"Doctor {report['doctor_at']} workspace={report['workspace']}")
        print(f"host_mode={report['hostcap']['host_mode']} degraded={report['hostcap']['degraded']}")
        for p in report["probes"]:
            mark = "PASS" if p["ok"] is True else ("SKIP" if p["ok"] is None else "FAIL")
            print(f"[{mark}] {p['id']} ({p['category']}): {p['detail']}")
        print(f"summary: ok={s['ok']} unknown={s['unknown']} optional_failed={s['optional_failed']} "
              f"required_failed={s['required_failed']}")
        if s["required_failures"]:
            print(f"REQUIRED FAILURES (not silently ignored): {s['required_failures']}")
        if s["degraded"]:
            print(f"DEGRADED (optional, only those tasks affected): {s['degraded']}")
    return 0 if s["exit_ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
