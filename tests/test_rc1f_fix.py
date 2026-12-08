"""RC1 F-fix regression tests — missing-dependency explicit degradation.

Three defects found in F-group clean-environment acceptance (RC1):
  (a) paper ingest with pdftotext missing crashes with an uncaught
      FileNotFoundError (bin/autolearn.py:493) and leaves NO seed record.
  (b) video ingest with yt-dlp missing still attempts the download with
      the missing binary path (coverage UNREAD is right, the attempt is not).
  (c) core/research_tools.py _web_search_once has no try/except around
      the DuckDuckGo provider, so a DDG disconnect aborts the search.

Fast, mostly offline: CLI ingest tests run against a fresh temporary
workspace (AUTOLEARN_BASE) and a scratch HOME / empty PATH; the fake
(RC1-GATE: each CLI test first runs `first-run` with answer yes from a
shared scratch HOME that symlinks the real yt-dlp binary, so the gate
passes and the ingest under test still sees its own fake env; the init
needs network for the live requests check, so this file is no longer
fully offline.)
yt-dlp is a local shell script; the web-search tests monkeypatch
requests.get (no network). No writes to the real tree.

Run:  python3 tests/test_rc1f_fix.py [-k substr[,substr...]]
  with no -k, all tests run. With -k, only tests whose name contains
  one of the substrings run (used by shared_edit --test-cmd gates).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "bin"))

# Scratch root inside this group's own directory (NOT /tmp: other RC1
# groups share /tmp and clean it; a tmp dir deleted mid-run breaks tests).
TMPROOT = ROOT / "rc1-work/group-f-fix/tmp-test"
TMPROOT.mkdir(parents=True, exist_ok=True)

import doctor  # noqa: E402  (bin/doctor.py: _minimal_pdf_bytes fixture)


def _tmpdir(prefix):
    return Path(tempfile.mkdtemp(prefix=prefix, dir=str(TMPROOT)))


def _run_ingest(ws, seed_id, kind, source, env_extra=None, timeout=300):
    env = dict(os.environ)
    env["AUTOLEARN_BASE"] = str(ws)
    if env_extra:
        env.update(env_extra)
    r = subprocess.run(
        [sys.executable, str(ROOT / "bin/autolearn.py"), "ingest",
         "--seed-id", seed_id, "--kind", kind, "--source", source],
        capture_output=True, text=True, timeout=timeout, env=env)
    return r


def _seed_rec(ws, seed_id):
    p = Path(ws) / "seeds" / seed_id / "seed.json"
    assert p.exists(), f"seed record missing: {p}"
    return json.loads(p.read_text(encoding="utf-8"))


_GATE_HOME = None


def _gate_home():
    """RC1-GATE: one shared scratch HOME for first-run init, holding a
    symlink at the canonical yt-dlp path to the REAL binary. The init
    then finds every dependency present (nothing is installed into the
    scratch HOME), records decision=yes, and the tests keep their own
    envs (fakehome / empty PATH) for the ingest calls themselves."""
    global _GATE_HOME
    if _GATE_HOME is not None:
        return _GATE_HOME
    home = TMPROOT / "gate-home"
    yt = home / "workspace/tools/yt-venv/bin/yt-dlp"
    yt.parent.mkdir(parents=True, exist_ok=True)
    real = Path.home() / "workspace/tools/yt-venv/bin/yt-dlp"
    if not yt.is_symlink() and not yt.exists() and real.exists():
        yt.symlink_to(real)
    _GATE_HOME = home
    return home


def _init_ws(ws):
    """RC1-GATE: initialize workspace ws (answer yes) before the locked
    ingest command runs. Uses the shared gate HOME above so no real
    dependency is installed anywhere; the tests own envs still apply
    to the ingest calls themselves."""
    home = _gate_home()
    env = dict(os.environ)
    env["HOME"] = str(home)
    env["XDG_CACHE_HOME"] = str(home / ".cache")
    env["AUTOLEARN_BASE"] = str(ws)
    r = subprocess.run(
        [sys.executable, str(ROOT / "bin/autolearn.py"),
         "--workspace", str(ws), "first-run"],
        input="是\n", capture_output=True, text=True, timeout=300, env=env)
    assert r.returncode == 0, (
        "RC1-GATE first-run init failed rc=" + str(r.returncode)
        + ": " + (r.stdout + r.stderr)[-800:])


# ---------------------------------------------------------------- (a) paper / pdftotext
def test_paper_ingest_pdftotext_missing_records_unread():
    """(a) negative: pdftotext hidden via PATH must NOT crash; an explicit
    UNREAD seed record with 'pdftotext missing' must be left."""
    td = _tmpdir("rc1ffix-paper-missing-")
    try:
        ws = td / "ws"
        _init_ws(ws)
        emptybin = td / "emptybin"
        emptybin.mkdir()
        pdf = td / "paper.pdf"
        pdf.write_bytes(doctor._minimal_pdf_bytes())
        r = _run_ingest(ws, "ffix-a", "paper", str(pdf),
                        env_extra={"PATH": str(emptybin)})
        assert r.returncode == 0, f"ingest crashed rc={r.returncode}:\n{r.stderr[-1500:]}"
        rec = _seed_rec(ws, "ffix-a")
        assert rec["coverage"] == "UNREAD", rec
        assert "pdftotext missing" in rec["missing_modalities"], rec
    finally:
        shutil.rmtree(td, ignore_errors=True)


def test_paper_ingest_with_pdftotext_extracts():
    """(a) positive: with pdftotext present, paper ingest is unchanged."""
    td = _tmpdir("rc1ffix-paper-ok-")
    try:
        ws = td / "ws"
        _init_ws(ws)
        pdf = td / "paper.pdf"
        pdf.write_bytes(doctor._minimal_pdf_bytes())
        r = _run_ingest(ws, "ffix-a-ok", "paper", str(pdf))
        assert r.returncode == 0, r.stderr[-1500:]
        rec = _seed_rec(ws, "ffix-a-ok")
        assert rec["coverage"] == "FULL_TEXT_NO_FIGURES", rec
        assert "Hello Probe" in (Path(ws) / "seeds/ffix-a-ok/extracted.txt").read_text(), rec
    finally:
        shutil.rmtree(td, ignore_errors=True)


# ---------------------------------------------------------------- (b) video / yt-dlp
_FAKE_YTDLP = """#!/bin/sh
# Fake yt-dlp for offline tests: subtitle calls write a canned .vtt and
# exit 0; download calls exit 1 without creating a file.
skip=0; out=""; prev=""
for a in "$@"; do
  if [ "$prev" = "-o" ]; then out="$a"; fi
  if [ "$a" = "--skip-download" ]; then skip=1; fi
  prev="$a"
done
if [ "$skip" = "1" ]; then
  dest=$(echo "$out" | sed 's/%(ext)s/vtt/')
  printf 'WEBVTT\\n\\n00:00:01.000 --> 00:00:03.000\\nHello subtitle world\\n' > "$dest"
  exit 0
fi
exit 1
"""


def _fake_home_with_ytdlp(td):
    home = td / "fakehome"
    yt = home / "workspace/tools/yt-venv/bin/yt-dlp"
    yt.parent.mkdir(parents=True)
    yt.write_text(_FAKE_YTDLP, encoding="utf-8")
    yt.chmod(0o755)
    return home


def test_video_ingest_ytdlp_missing_skips_download():
    """(b) negative: yt-dlp missing must skip the download attempt entirely
    (no download_call, no 'frames/audio extraction failed' FileNotFoundError
    string), and record the skip explicitly."""
    td = _tmpdir("rc1ffix-video-missing-")
    try:
        ws = td / "ws"
        _init_ws(ws)
        home = td / "fakehome"  # no yt-venv under it
        home.mkdir()
        r = _run_ingest(ws, "ffix-b", "video",
                        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                        env_extra={"HOME": str(home)})
        assert r.returncode == 0, r.stderr[-1500:]
        rec = _seed_rec(ws, "ffix-b")
        assert rec["coverage"] == "UNREAD", rec
        assert "yt-dlp missing" in rec["missing_modalities"], rec
        assert "download_call" not in rec, f"download attempted with missing binary: {rec}"
        assert rec.get("download", {}).get("status") == "SKIPPED_MISSING_BINARY", rec
        assert not any("frames/audio extraction failed" in m
                       for m in rec["missing_modalities"]), rec
        assert "video frames (yt-dlp missing)" in rec["missing_modalities"], rec
    finally:
        shutil.rmtree(td, ignore_errors=True)


def test_video_ingest_with_ytdlp_present_still_attempts_download():
    """(b) positive: with yt-dlp present, the download attempt still happens
    (behaviour unchanged) — subtitles from the fake binary, download fails
    honestly because the fake binary refuses it."""
    td = _tmpdir("rc1ffix-video-ok-")
    try:
        ws = td / "ws"
        _init_ws(ws)
        home = _fake_home_with_ytdlp(td)
        r = _run_ingest(ws, "ffix-b-ok", "video",
                        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                        env_extra={"HOME": str(home)})
        assert r.returncode == 0, r.stderr[-1500:]
        rec = _seed_rec(ws, "ffix-b-ok")
        assert rec["coverage"] == "TRANSCRIPT_ONLY", rec
        assert rec.get("download_call", {}).get("status") == "ERROR", \
            f"download was not attempted with yt-dlp present: {rec}"
        assert "video frames (download failed)" in rec["missing_modalities"], rec
    finally:
        shutil.rmtree(td, ignore_errors=True)


# ---------------------------------------------------------------- (c) DDG guard
class _FakeResp:
    def __init__(self, text="", json_data=None, status=200):
        self.text = text
        self._json = json_data if json_data is not None else {}
        self.status_code = status

    def json(self):
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.exceptions.HTTPError(f"HTTP {self.status_code}")


def _fake_get_factory(ddg_mode):
    """ddg_mode: 'raise' | 'hit'. Bing returns 0 hits, Wikipedia empty."""
    import requests

    def fake_get(url, params=None, headers=None, timeout=None):
        if "bing.com" in url:
            return _FakeResp(text="<html>no results markup here</html>")
        if "wikipedia.org" in url:
            return _FakeResp(text="{}", json_data={"query": {"search": []}})
        if "duckduckgo.com" in url:
            if ddg_mode == "raise":
                raise requests.exceptions.ConnectionError(
                    "DDG down (simulated RemoteDisconnected)")
            return _FakeResp(
                text='<a class="result__a" href="https://example.org/ddg">DDG title</a>')
        raise AssertionError(f"unexpected url {url}")

    return fake_get


def test_ddg_disconnect_returns_empty_not_abort():
    """(c) negative: DDG disconnect must degrade to [] — _web_search_once
    must not raise, and web_search must return [] instead of re-raising."""
    from core import research_tools as rt
    with mock.patch("requests.get", side_effect=_fake_get_factory("raise")), \
            mock.patch("time.sleep", lambda s: None):
        assert rt._web_search_once("cello range C2", n=3) == []
        assert rt.web_search("cello range C2", n=3, attempts=2) == []


def test_ddg_success_still_used():
    """(c) positive: when DDG works and the others are empty, its results
    are still returned (the guard must not disable the provider)."""
    from core import research_tools as rt
    with mock.patch("requests.get", side_effect=_fake_get_factory("hit")):
        out = rt._web_search_once("cello range C2", n=3)
        assert len(out) == 1 and out[0]["provider"] == "duckduckgo", out
        assert out[0]["url"] == "https://example.org/ddg", out


def test_bing_success_unchanged():
    """(c) positive: a Bing hit still short-circuits before DDG is tried."""
    from core import research_tools as rt
    seen = []

    def fake_get(url, params=None, headers=None, timeout=None):
        seen.append(url)
        if "bing.com" in url:
            return _FakeResp(
                text='<li class="b_algo"><h2><a href="https://example.org/cello">Cello range</a></h2></li>')
        raise AssertionError(f"provider {url} should not have been tried")

    with mock.patch("requests.get", side_effect=fake_get):
        out = rt._web_search_once("cello range C2", n=3)
    assert len(out) == 1 and out[0]["provider"] == "bing", out
    assert not any("duckduckgo" in u for u in seen), seen


if __name__ == "__main__":
    import traceback
    filt = None
    if "-k" in sys.argv:
        filt = sys.argv[sys.argv.index("-k") + 1].split(",")
    fns = [(n, f) for n, f in sorted(globals().items())
           if n.startswith("test_") and callable(f)]
    if filt:
        fns = [(n, f) for n, f in fns if any(s in n for s in filt)]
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
