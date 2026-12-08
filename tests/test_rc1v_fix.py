#!/usr/bin/env python3
"""RC1 V-fix regression tests (tests/test_rc1v_fix.py).

Locks in the three code fixes for the blocking defects the independent
V group found in the frozen 1.1.0-r8 package (rc1-work/group-v/REPORT.md),
plus the subtitle-fallback success path (unchanged behaviour):

  1. check_isolation.py no longer crashes when blind/sealed/ is absent
     (release package: sealed material is not shipped by design).
     Sealed-dependent checks (B manifest, D collision, F permissions)
     are recorded as skipped with reasons; the other checks still run;
     exit 0 when they all pass. With sealed/ present, tampering is
     still caught (B hash mismatch / missing file).
  2. retest-pack no longer reports preserved=false just because the
     blind bank cannot run in the receiving workspace. blind_bank is
     reported as skipped with a reason and `preserved` rests only on
     the checkable components (unit preservation, test re-derivation,
     audit). With blind/ present, the old rule (perfect 100.0 /
     wrong 0.0 counted) still applies.
  3. Video subtitle ingest falls back en-orig -> bare en auto
     subtitles. The fallback is recorded in the seed record
     (subtitle_track / subtitle_fallback). The en-orig success path
     is unchanged (one call, no fallback).

Method: real execution throughout. (1) runs the real check_isolation.py
on real tree copies with/without sealed/. (2) runs the real retest-pack
CLI in fresh workspaces with/without a blind/ copy. (3) runs the real
ingest CLI against a stub yt-dlp (the stub only simulates which subtitle
tracks exist; the executor's request sequence, parsing, claim extraction
and seed record are all real). No real video subtitle text is asserted:
the stub serves synthetic cues, and the test asserts only the track
label, the fallback flag, the call sequence and cue counts.

Usage: python3 tests/test_rc1v_fix.py
Exit 0 = all checks pass. Prints a per-check PASS/FAIL list and totals.
Wall time ~1-2 minutes. Stdlib only. Cost UNKNOWN (no model calls).
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GROUP = ROOT / "rc1-work" / "group-v-fix"
TMP = GROUP / "tmp" / "test-rc1v-fix"
PY = sys.executable

passed = []
failed = []


def check(name, cond, detail=""):
    (passed if cond else failed).append(name)
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {detail}")


def run(cmd, env_extra=None, cwd=None, timeout=180):
    env = dict(os.environ)
    env.pop("AUTOLEARN_BASE", None)
    env.pop("AUTOLEARN_WORKSPACE", None)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(cmd, capture_output=True, text=True,
                          timeout=timeout, env=env, cwd=cwd)


def parse_json_prefix(out):
    """Parse stdout that is a JSON document plus trailing plain lines."""
    return json.loads(out[:out.rindex("}") + 1])


def copy_tree_no_sealed(dest):
    """Copy the minimal tree check_isolation.py needs, minus sealed/."""
    if dest.exists():
        shutil.rmtree(dest)
    ignore = shutil.ignore_patterns(
        "__pycache__", "runs", "seeds", "domains", "release", "rc1-work",
        "r6-work", "r7-work", "r8-work", "logs", "holdout", "live-answers",
        "migration-r5", ".git")
    shutil.copytree(ROOT, dest, ignore=ignore)
    shutil.rmtree(dest / "blind" / "sealed", ignore_errors=True)
    return dest


STUB_YTDLP = '''#!/usr/bin/env python3
"""Stub yt-dlp for test_rc1v_fix.py: simulates which subtitle tracks exist.

- Subtitle call (--skip-download): with VFIX_STUB_SUBS=auto-only, an
  --sub-langs en-orig request yields nothing (no en-orig track exists);
  any other request writes one synthetic .vtt file (2 cues).
  With VFIX_STUB_SUBS=orig, en-orig also yields the .vtt.
- Download call (-f ...): writes a few garbage bytes as video.mp4
  (real ffprobe then fails on it, so no frames are extracted -- the
  subtitle path is what this stub exercises).
Every invocation is appended as one JSON line to $VFIX_STUB_LOG.
The URL argument is ignored; no network is used.
"""
import json
import os
import sys

argv = sys.argv[1:]
log_path = os.environ.get("VFIX_STUB_LOG", "")


def log_call(**kw):
    if log_path:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(kw, ensure_ascii=False) + "\\n")


def opt_value(flag):
    return argv[argv.index(flag) + 1] if flag in argv else None


if "-f" in argv:
    out = opt_value("-o") or "video.%(ext)s"
    fn = out.replace("%(ext)s", "mp4")
    Path = __import__("pathlib").Path
    Path(fn).write_bytes(b"stub-video-not-a-real-mp4")
    log_call(mode="download")
    sys.exit(0)

lang = opt_value("--sub-langs")
out = opt_value("-o") or "sub.%(ext)s"
mode = os.environ.get("VFIX_STUB_SUBS", "auto-only")
log_call(mode="subtitles", lang=lang)
if lang == "en-orig" and mode == "auto-only":
    sys.exit(0)  # no en-orig track on this video
fn = out.replace("%(ext)s", "en.vtt")
Path = __import__("pathlib").Path
Path(fn).write_text(
    "WEBVTT\\n\\n"
    "00:00:01.000 --> 00:00:04.000\\n"
    "Stub cue one about violin range.\\n\\n"
    "00:00:05.000 --> 00:00:08.000\\n"
    "Stub cue two about cello range.\\n",
    encoding="utf-8")
sys.exit(0)
'''


def make_stub_home(name, subs_mode):
    """Fake $HOME whose yt-venv yt-dlp is the stub; returns (home, log)."""
    home = TMP / name
    bindir = home / "workspace" / "tools" / "yt-venv" / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    stub = bindir / "yt-dlp"
    stub.write_text(STUB_YTDLP, encoding="utf-8")
    stub.chmod(0o755)
    return home, TMP / (name + "-calls.jsonl")


def ingest_with_stub(home, log_path, subs_mode, ws, seed_id):
    if log_path.exists():
        log_path.unlink()
    env = {"HOME": str(home), "VFIX_STUB_SUBS": subs_mode,
           "VFIX_STUB_LOG": str(log_path),
           "PATH": os.environ.get("PATH", "")}
    r = run([PY, str(ROOT / "bin" / "autolearn.py"), "--workspace", str(ws),
             "ingest", "--seed-id", seed_id, "--kind", "video",
             "--source", "https://www.youtube.com/watch?v=STUBTEST00001"],
            env_extra=env, timeout=300)
    return r


def test_check_isolation_no_sealed():
    tree = copy_tree_no_sealed(TMP / "tree-nosealed")
    r = run([PY, str(tree / "bin" / "check_isolation.py")], cwd=str(tree),
            timeout=300)
    try:
        data = parse_json_prefix(r.stdout)
    except Exception as e:
        check("1a no-sealed: verdict JSON parseable", False, str(e))
        return
    check("1a no-sealed: exit 0", r.returncode == 0, f"rc={r.returncode}")
    check("1b no-sealed: pass=true", data.get("pass") is True,
          f"pass={data.get('pass')}")
    check("1c no-sealed: sealed_available=false",
          data.get("sealed_available") is False,
          f"sealed_available={data.get('sealed_available')}")
    skipped = " ".join(data.get("skipped", []))
    check("1d no-sealed: B skipped with reason", "B: SKIPPED" in skipped, skipped[:120])
    check("1e no-sealed: D skipped with reason", "D: SKIPPED" in skipped, skipped[:120])
    check("1f no-sealed: F skipped with reason", "F: SKIPPED" in skipped, skipped[:120])
    check("1g no-sealed: no failures", data.get("failures") == [],
          f"failures={data.get('failures')}")


def test_check_isolation_tamper_still_caught():
    tree = copy_tree_no_sealed(TMP / "tree-sealed")
    shutil.copytree(ROOT / "blind" / "sealed", tree / "blind" / "sealed")
    manifest = tree / "blind" / "sealed" / "MANIFEST.sha256"
    listed = [ln.split(None, 1)[1].strip() for ln in
              manifest.read_text(encoding="utf-8").splitlines() if ln.strip()]
    victim = tree / "blind" / "sealed" / listed[0]
    raw = victim.read_bytes()
    victim.write_bytes(bytes([raw[0] ^ 0xFF]) + raw[1:])
    r = run([PY, str(tree / "bin" / "check_isolation.py")], cwd=str(tree),
            timeout=300)
    try:
        data = parse_json_prefix(r.stdout)
    except Exception as e:
        check("1h tamper: verdict JSON parseable", False, str(e))
        return
    check("1h tamper: exit 1", r.returncode == 1, f"rc={r.returncode}")
    fails = " ".join(data.get("failures", []))
    check("1i tamper: B hash mismatch caught", "B: hash mismatch" in fails,
          fails[:160])
    # Restore the victim, delete a different listed file: missing must fire.
    victim.write_bytes(raw)
    gone = tree / "blind" / "sealed" / listed[1]
    gone.unlink()
    r2 = run([PY, str(tree / "bin" / "check_isolation.py")], cwd=str(tree),
             timeout=300)
    try:
        data2 = parse_json_prefix(r2.stdout)
    except Exception as e:
        check("1j missing: verdict JSON parseable", False, str(e))
        return
    fails2 = " ".join(data2.get("failures", []))
    check("1j missing: B manifest-file-missing caught",
          "B: manifest file missing" in fails2, fails2[:160])
    check("1k missing: exit 1", r2.returncode == 1, f"rc={r2.returncode}")


def retest_in_ws(ws, domain, with_blind):
    ws.mkdir(parents=True, exist_ok=True)
    if with_blind:
        shutil.copytree(ROOT / "blind", ws / "blind",
                        ignore=shutil.ignore_patterns("sealed"))
    packs = sorted((ROOT / "release" / "packages").glob("minimal-demo-*.kpack.zip"))
    assert len(packs) == 1, f"expected exactly one minimal-demo pack, got {packs}"
    pack = str(packs[0])
    base = [PY, str(ROOT / "bin" / "autolearn.py"), "--workspace", str(ws)]
    r1 = run(base + ["import-pack", "--pack", pack, "--domain", domain],
             timeout=180)
    assert r1.returncode == 0, f"import-pack failed: {r1.stdout[-500:]} {r1.stderr[-500:]}"
    r2 = run(base + ["retest-pack", "--pack", pack, "--domain", domain],
             timeout=180)
    assert r2.returncode == 0, f"retest-pack failed: {r2.stdout[-500:]} {r2.stderr[-500:]}"
    return json.loads(r2.stdout)


def test_retest_no_blind():
    rep = retest_in_ws(TMP / "ws-noblind", "vfix-rt-noblind", with_blind=False)
    pi = rep["package_integrity"]
    check("2a no-blind retest: preserved=true", pi.get("preserved") is True,
          f"preserved={pi.get('preserved')}")
    bb = pi.get("blind_bank", {})
    check("2b no-blind retest: blind_bank skipped", bb.get("status") == "skipped",
          f"blind_bank={bb}")
    check("2c no-blind retest: blind totals stay null (not folded to false)",
          bb.get("perfect_total") is None and bb.get("wrong_total") is None,
          f"blind_bank={bb}")
    check("2d no-blind retest: blind skip reason recorded",
          isinstance(bb.get("reason"), str) and "blind" in bb["reason"].lower(),
          f"reason={bb.get('reason')}")
    check("2e no-blind retest: units preserved",
          pi.get("unit_preservation", {}).get("preserved") is True,
          f"unit_preservation={pi.get('unit_preservation')}")
    tr = pi.get("test_rederivation", {})
    check("2f no-blind retest: tests re-derived",
          tr.get("rederived_ok") == tr.get("validated_checked") and not tr.get("failed"),
          f"test_rederivation={tr}")


def test_retest_with_blind():
    rep = retest_in_ws(TMP / "ws-blind", "vfix-rt-blind", with_blind=True)
    pi = rep["package_integrity"]
    bb = pi.get("blind_bank", {})
    check("2g with-blind retest: preserved=true", pi.get("preserved") is True,
          f"preserved={pi.get('preserved')}")
    check("2h with-blind retest: blind_bank checked",
          bb.get("status") == "checked", f"blind_bank={bb}")
    check("2i with-blind retest: perfect 100.0 / wrong 0.0 counted",
          bb.get("perfect_total") == 100.0 and bb.get("wrong_total") == 0.0,
          f"blind_bank={bb}")


def test_subtitle_fallback():
    home, log_path = make_stub_home("fake-home-auto", "auto-only")
    ws = TMP / "ws-video-auto"
    r = ingest_with_stub(home, log_path, "auto-only", ws, "vfix-stub-auto")
    seed_path = ws / "seeds" / "vfix-stub-auto" / "seed.json"
    check("3a fallback: ingest rc=0", r.returncode == 0, f"rc={r.returncode} {r.stderr[-300:]}")
    if not seed_path.exists():
        check("3b fallback: seed.json written", False, "missing seed.json")
        return
    rec = json.loads(seed_path.read_text(encoding="utf-8"))
    check("3b fallback: coverage TRANSCRIPT_ONLY",
          rec.get("coverage") == "TRANSCRIPT_ONLY",
          f"coverage={rec.get('coverage')}")
    check("3c fallback: subtitle_track recorded as en-auto",
          rec.get("subtitle_track") == "en-auto",
          f"subtitle_track={rec.get('subtitle_track')}")
    check("3d fallback: subtitle_fallback=true",
          rec.get("subtitle_fallback") is True,
          f"subtitle_fallback={rec.get('subtitle_fallback')}")
    check("3e fallback: cues parsed from fallback track",
          (rec.get("cues") or {}).get("count", 0) == 2,
          f"cues={rec.get('cues')}")
    calls = [json.loads(ln) for ln in log_path.read_text(encoding="utf-8").splitlines()
             if ln.strip()] if log_path.exists() else []
    langs = [c.get("lang") for c in calls if c.get("mode") == "subtitles"]
    check("3f fallback: yt-dlp called en-orig first, then en",
          langs == ["en-orig", "en"], f"langs={langs}")


def test_subtitle_enorig_unchanged():
    home, log_path = make_stub_home("fake-home-orig", "orig")
    ws = TMP / "ws-video-orig"
    r = ingest_with_stub(home, log_path, "orig", ws, "vfix-stub-orig")
    seed_path = ws / "seeds" / "vfix-stub-orig" / "seed.json"
    check("3g en-orig: ingest rc=0", r.returncode == 0, f"rc={r.returncode} {r.stderr[-300:]}")
    if not seed_path.exists():
        check("3h en-orig: seed.json written", False, "missing seed.json")
        return
    rec = json.loads(seed_path.read_text(encoding="utf-8"))
    check("3h en-orig: subtitle_track recorded as en-orig",
          rec.get("subtitle_track") == "en-orig",
          f"subtitle_track={rec.get('subtitle_track')}")
    check("3i en-orig: subtitle_fallback=false",
          rec.get("subtitle_fallback") is False,
          f"subtitle_fallback={rec.get('subtitle_fallback')}")
    calls = [json.loads(ln) for ln in log_path.read_text(encoding="utf-8").splitlines()
             if ln.strip()] if log_path.exists() else []
    langs = [c.get("lang") for c in calls if c.get("mode") == "subtitles"]
    check("3j en-orig: single subtitle call, no fallback",
          langs == ["en-orig"], f"langs={langs}")


def main():
    if TMP.exists():
        shutil.rmtree(TMP)
    TMP.mkdir(parents=True)
    test_check_isolation_no_sealed()
    test_check_isolation_tamper_still_caught()
    test_retest_no_blind()
    test_retest_with_blind()
    test_subtitle_fallback()
    test_subtitle_enorig_unchanged()
    print(f"\n{len(passed)} passed, {len(failed)} failed")
    if failed:
        print("FAILED:", failed)
        return 1
    print("ALL RC1V-FIX TESTS PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
