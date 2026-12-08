"""AutoLearn Pro core — host capability probing and automatic degradation (R5).

Problem it solves (R5 task 2): before R5 the executor's `probe` listed
tools, but nothing said WHICH RUN MODE the host could actually sustain,
and a run could silently assume capabilities it did not have (a 10-hour
single session, an independent examiner, live billing). This module
measures five capability tiers with real checks and derives the run mode
from what was actually measured — never from an assumption.

Tiers (each strictly needs the ones below it to be useful):
  conversation     this process runs and can keep state
  web_search       a live no-key search returns hits
  code_execution   a subprocess runs and returns the expected output
  persistent_run   slice + checkpoint survives across processes
                   (NOT a 10h single session: that stays False on this host)
  multi_agent      dispatch tooling responds (devin-cli / codex entry
                   points answer --help/--version). No live dispatch is
                   performed: dispatching would create cost / side effects,
                   and dispatch itself is the driver Muse's action, not
                   the executor's. Tooling-responsive is the honest
                   executor-side measurement; the probe says so.

`probe_capabilities()` returns per-tier {available, detail, evidence}.
`derive_host_mode()` maps the tiers to a mode string plus a `degraded`
list (capabilities that are absent and were downgraded away from).
`snapshot()` is what run reports and run-loop round records carry as
`host_mode` / `degraded`, so a reader can see the mode a run actually
ran under instead of assuming it.
"""
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from core.ioutil import (BASE, RUNS, atomic_write, load_json,
                         sha256_text, workspace_path)

UTC = timezone.utc


def _now_iso():
    return datetime.now(UTC).isoformat(timespec="seconds")


def _check_conversation():
    ok = BASE.exists() and os.access(BASE, os.W_OK)
    return {"available": bool(ok),
            "detail": f"executor process running (pid {os.getpid()}), workspace writable: {ok}",
            "evidence": {"pid": os.getpid(), "workspace": str(BASE)}}


def _check_web_search():
    try:
        from core.research_tools import web_search
        hits = web_search("example", n=1, attempts=2)
        if hits:
            return {"available": True,
                    "detail": f"live no-key search returned {len(hits)} hit(s) via {hits[0].get('provider')}",
                    "evidence": {"provider": hits[0].get("provider"), "url": hits[0].get("url")}}
        return {"available": False,
                "detail": "live search returned 0 hits after retries (flaky shared-egress endpoints)",
                "evidence": {"hits": 0}}
    except Exception as e:
        return {"available": False, "detail": f"live search raised: {e}"[:200],
                "evidence": {}}


def _check_code_execution():
    try:
        r = subprocess.run([sys.executable, "-c", "print(2+2)"],
                           capture_output=True, text=True, timeout=30)
        ok = r.returncode == 0 and r.stdout.strip() == "4"
        return {"available": bool(ok),
                "detail": f"subprocess python3 -c 'print(2+2)' -> {r.stdout.strip()!r} (rc={r.returncode})",
                "evidence": {"returncode": r.returncode, "stdout": r.stdout.strip()}}
    except Exception as e:
        return {"available": False, "detail": f"subprocess failed: {e}"[:200],
                "evidence": {}}


def _check_persistent_run():
    """Slice + checkpoint persistence, measured for real: write a probe
    checkpoint with atomic_write (temp + replace + readback hash) in a
    scratch run dir, read it back in a fresh process-free way, verify the
    hash. A 10-hour uninterrupted single session is NOT claimed: on this
    host long runs are slice-based, and the probe records that as a
    degradation, not as a capability."""
    # Scratch lives in an exclusive TemporaryDirectory inside the
    # workspace — the old fixed runs/_hostcap-probe dir could delete
    # legitimate pre-existing assets and is gone for good. The managed
    # root is symlink-validated before the write; nothing pre-existing
    # is ever removed (no rmtree).
    try:
        import tempfile
        base = BASE.resolve()
        workspace_path(base / "runs", base=base)
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".hostcap-", dir=base) as td:
            probe_dir = Path(td)
            rec = {"probe": "persistent-run", "at": _now_iso(), "step_index": 1}
            h = atomic_write(probe_dir / "checkpoint.json", rec)
            back = load_json(probe_dir / "checkpoint.json")
            ok = back.get("step_index") == 1 and sha256_text(
                json.dumps(back, ensure_ascii=False, indent=2, sort_keys=True)) == h
            return {"available": bool(ok),
                    "detail": ("checkpoint write + readback verify ok (slice+checkpoint "
                               "persistence); single 10h session NOT available on this host"),
                    "evidence": {"checkpoint_scratch": True,
                                 "readback_ok": bool(ok),
                                 "single_session_10h": False}}
    except Exception as e:
        return {"available": False, "detail": f"checkpoint round-trip failed: {e}"[:200],
                "evidence": {}}


def _check_multi_agent():
    """Dispatch tooling responsiveness, without dispatching anything.
    A live dispatch would create cost / side effects and is the driver
    Muse's action; the executor-side fact is whether the entry points
    exist and answer. Each entry point is probed with a read-only flag."""
    import os
    found = []
    devin = Path.home() / "workspace/devin-cli/bin/dispatch_devin.py"
    if devin.exists():
        try:
            r = subprocess.run([sys.executable, str(devin), "--help"],
                               capture_output=True, text=True, timeout=60)
            if r.returncode == 0:
                found.append({"tool": "devin-cli", "entry": str(devin),
                              "check": "--help rc=0"})
        except Exception as e:
            found.append({"tool": "devin-cli", "entry": str(devin),
                          "check": f"--help failed: {e}"[:120]})
    codex = Path.home() / "codex-latest/node_modules/@openai/codex-linux-x64/vendor/x86_64-unknown-linux-musl/bin/codex"
    if codex.exists():
        try:
            r = subprocess.run([str(codex), "--version"],
                               capture_output=True, text=True, timeout=60)
            if r.returncode == 0:
                found.append({"tool": "codex", "entry": str(codex),
                              "check": f"--version rc=0 ({r.stdout.strip()[:60]})"})
        except Exception as e:
            found.append({"tool": "codex", "entry": str(codex),
                          "check": f"--version failed: {e}"[:120]})
    ok = any("rc=0" in f.get("check", "") for f in found)
    return {"available": bool(ok),
            "detail": ("dispatch tooling responsive: " + "; ".join(
                f"{f['tool']} ({f['check']})" for f in found)
                if ok else "no multi-agent dispatch entry point responded"
                ) + "; no live dispatch performed (would create cost/side effects)",
            "evidence": {"entry_points": found,
                         "live_dispatch_performed": False}}


# Capabilities the executor can state from its own checks (mirrors the old
# probe's UNKNOWN/false rows so the mode derivation never forgets them).
_KNOWN_ABSENT = {
    "long_run:single_session_10h": (False, "no uninterrupted 10h session; slice+checkpoint+cron resume only"),
    "examiner:independent": (False, "no independent examiner connected; self-eval only, publish capped at CANDIDATE"),
    "audio:transcription": (False, "no local Whisper/ASR; ffprobe metadata only, no speech-to-text or listening"),
    "billing:live": (None, "UNKNOWN: no live billing API visible to executor; cost recorded as steps/wall-time, USD unknown"),
    "scheduler:cron": (None, "UNKNOWN from executor: cron jobs are created by Muse runtime (cron.add), not by this script"),
}


def probe_capabilities(*, live=True):
    """Measure all five tiers with real checks. Returns
    {"probed_at", "tiers": {name: {available, detail, evidence}}, "extras": ...}.
    live=False skips the only network-dependent check: web_search is then
    reported available=None ("not probed"), never silently True/False."""
    tiers = {
        "conversation": _check_conversation(),
        "web_search": (_check_web_search() if live else
                       {"available": None,
                        "detail": "network probe skipped (--no-live)",
                        "evidence": {}}),
        "code_execution": _check_code_execution(),
        "persistent_run": _check_persistent_run(),
        "multi_agent": _check_multi_agent(),
    }
    extras = {k: {"available": v[0], "detail": v[1]} for k, v in _KNOWN_ABSENT.items()}
    return {"probed_at": _now_iso(), "tiers": tiers, "extras": extras}


def derive_host_mode(probe):
    """Map measured tiers to a run mode + degraded list. The mode names
    what the host can actually do; `degraded` names what was assumed away:
    every tier that measured False/UNKNOWN, plus the known-absent extras."""
    tiers = (probe or {}).get("tiers", {})
    avail = {k: bool(v.get("available")) for k, v in tiers.items()}
    if avail.get("multi_agent") and avail.get("persistent_run"):
        mode = "multi-agent-slice"
    elif avail.get("persistent_run"):
        mode = "persistent-slice"
    elif avail.get("code_execution"):
        mode = "code-execution"
    elif avail.get("web_search"):
        mode = "web-search"
    else:
        mode = "conversation-only"
    degraded = [k for k, v in avail.items() if not v]
    for k, v in (probe or {}).get("extras", {}).items():
        if v.get("available") is not True:
            degraded.append(k)
    return {"host_mode": mode, "degraded": degraded}


def snapshot(*, live=True):
    """One probe + derivation, as stamped into run reports and round records.
    live=False skips the web_search network check (probed offline)."""
    probe = probe_capabilities(live=live)
    mode = derive_host_mode(probe)
    out = {"probed_at": probe["probed_at"], "host_mode": mode["host_mode"],
           "degraded": mode["degraded"], "tiers": probe["tiers"],
           "extras": probe["extras"]}
    return out


if __name__ == "__main__":
    print(json.dumps(snapshot(), ensure_ascii=False, indent=2))
