#!/usr/bin/env python3
"""AutoLearn Pro — Muse host executor (v1.1.0-r5, 2026-12-08).

Implements the spec's concept interfaces against real Muse host capabilities:
contract validation, seed ingestion (video/paper/audio/web/local), the
SELECT -> ACQUIRE -> UNDERSTAND -> PRACTICE -> FEEDBACK -> CANDIDATE_COMMIT loop,
budget ledger with reserve/settle, lease, checkpoint with CAS + readback verify,
four-zone knowledge store, sealed-holdout blind evaluation, publish/revoke,
resume/cancel, and the apply router.

Round 4 (2026-12-08) adds the knowledge immunity system (bin/immunity.py):
per-claim-type admission (FACT/THEORY/METHOD/AUDITORY), source tiers,
lineage-based independence, conflict detection with quarantine, revocation
with dependent demotion, contract-scoped expansion with a backlog file,
per-round ledgers with model identity and tamper refusal, cost-gate and
scope guards, and deadline-aware tool calls. See `standards` for the rules.

Round 5 (2026-12-08, group A) decouples the core: the generic engine now
lives in core/ (ioutil, research_tools, domain registry, model_adapter,
naming, hostcap, kpack) and each domain adapter is one plugin among
others — the core never imports any of them, model calls go through the
model-adapter interface, and no domain vocabulary remains in core logic.
Host capabilities are probed for real and runs record their host_mode /
degraded fields; knowledge packages (kpack v1) export/import with version
and sha256 verification plus revocation propagation.

Round 6 group A (2026-12-08) adds the model-driven loop seam: the
executor writes a per-round decision request (core/decision.py), the
driving model submits proposals via `submit-proposal`, decisions are
recorded in runs/<run-id>/decisions.jsonl + DECISIONS.md, `finalize`
distinguishes GOAL_UNCOVERED from TARGET_MET, and `run-loop
--model-driven` waits for a proposal before falling back to rule expand.
Executor version 1.1.0-r10.

RC1-GATE (2026-12-08) adds the mandatory first-run gate
(core/firstrun.py): a fresh workspace must complete `first-run`
(explicit Yes/No) before any learning / research / practice / write
command runs. The gate is enforced at main() dispatch (every command,
including run-loop children re-invoked via _child_argv), in
bin/bootstrap.py --first-run, and in bin/intent.py generate; resume
and adapter switching cannot bypass it. See `first-run-status` for
the per-workspace state.

Round 7 group A (2026-12-08) fixes the learning-completion semantics
and adds segmented runs (core/decision.py): five cumulative evidence
levels COVERED / UNDERSTOOD / PRACTICED / VALIDATED / TRANSFERRED, a
per-goal `required_level` in the contract (default COVERED), and
classify_stop that reports GOAL_UNCOVERED while any goal is below its
required level — a contract requiring practice can no longer stop on
recorded claims alone (the R6 Velmora lesson). `run-loop
--segment-steps N` pauses a run at a segment boundary (stop reason
SEGMENT_END, a paused resumable state, not a final one); re-invoking
`run-loop` on the same frozen contract continues the same run. The host
cannot sustain a 10-hour single session, so long learning is split into
segments this way — never by editing a checkpoint by hand.

Design honesty notes (do not remove):
- Model-call cost is UNKNOWN to this executor (no live billing API); the ledger
  records steps / wall time / calls and marks cost unknown. Never present an
  estimate as actual spend.
- A step executed here is deterministic (adapter checks, file IO). Interpretive
  understanding text is recorded as events by the driving Muse turn; it is
  labelled as such and never counted as evaluation evidence.
- Self-evaluation by the same executor is NOT independent evidence. Published
  expert-level claims require an independent examiner or explicit user approval.
  Default publish state is CANDIDATE.
- Long runs are slice-based: one `step` call advances one loop step from the
  last verified checkpoint. A cron may call `step` repeatedly; interruption
  between steps loses nothing.
"""
import argparse, hashlib, json, os, re, shutil, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path

# R5: the generic core lives in core/ (sibling of bin/). The executor imports
# it; nothing in core/ imports the executor or any domain adapter.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from core import domain as domain_api
from core import decision as decision_api
from core import hostcap as hostcap_api
from core import firstrun as firstrun_api
from core import kpack as kpack_api
from core import model_adapter as model_api
from core import naming as naming_api
from core import ioutil as _io
from core.ioutil import (BASE, RUNS, DOMAINS, CONTRACTS, SEEDS, HOLDOUT,
                         LOGS, ADAPTERS, sha256_file, sha256_text, load_json,
                         atomic_write_text, atomic_write_bytes,
                         WorkspacePathError, identifier, workspace_path,
                         check_write_target, check_txn_journal, safe_lock, safe_mkdir,
                         safe_unlink, domain_txn, safe_stage_dir,
                         import_staged_file, atomic_write_many)


def atomic_write(path, obj):
    """JSON write routed through the managed-write layer with the
    workspace base enforced — kept under the historical name because
    adapters and older scripts import it from this module."""
    return _io.atomic_write(path, obj, base=BASE)


def append_jsonl(path, obj):
    """Locked single-record JSONL append with base=BASE enforced (same
    historical-name reasoning as atomic_write)."""
    return _io.append_jsonl(path, obj, base=BASE)


def _manifest_json(man):
    """Manifest serialization identical to atomic_write's (canonical
    JSON, indent 2, sorted keys) — used when the manifest travels inside
    a multi-file transaction instead of being written alone."""
    return json.dumps(man, ensure_ascii=False, indent=2, sort_keys=True)


def _units_jsonl(units):
    """knowledge.jsonl serialization identical to _write_domain_units /
    the legacy atomic_write_text form."""
    return "\n".join(json.dumps(u, ensure_ascii=False) for u in units) + "\n"


from core import research_tools as _rt
# Compatibility re-exports: adapters and older scripts used to import these
# names from autolearn. They now live in core.research_tools.
web_search = _rt.web_search
fetch_url_text = _rt.fetch_url_text
_domain_ok = _rt.domain_ok
_extract_claim_sentences = _rt.extract_claim_sentences
BLOCKED_DOMAINS = _rt.BLOCKED_DOMAINS

# Knowledge immunity system (Round 4): claim-type admission, source tiers,
# lineage / independence, conflict detection, cost gate, scope guard and
# deadline-aware subprocesses. Pure helpers; the executor owns all IO.
import immunity
EXECUTOR_VERSION = immunity.EXECUTOR_VERSION

UTC = timezone.utc

def now_iso():
    return datetime.now(UTC).isoformat(timespec="seconds")

def _is_holdout_path(path):
    try:
        return Path(path).expanduser().resolve().is_relative_to(HOLDOUT.resolve())
    except Exception:
        return False

def log_event(run_dir, event, **kw):
    run_dir = Path(run_dir)
    rec = {"ts": now_iso(), "event": event}
    rec.update(kw)
    with domain_txn(run_dir, base=BASE):
        append_jsonl(run_dir / "events.jsonl", rec)
    return rec

# Locks moved to core.ioutil.safe_lock: the lock file is opened through
# the no-follow descriptor walk and verified a single-link regular file
# under flock — a planted link is refused before the critical section.

# ---------------------------------------------------------------- probe
def cmd_transfer_check(args):
    """R8-B: verify a transfer_evidence record (sealed / retrieval-zero-hit /
    generation, see core/transfer.py). Reads a JSON file holding one record
    or a list of records; prints the verdict. Exit 0 only when at least one
    form validates end-to-end. This is the standalone check a reviewer runs
    on a filed transfer claim; the goal assessor (core/decision.py) calls
    the same validator in-process."""
    try:
        rec = load_json(Path(args.evidence))
    except Exception as e:
        print(json.dumps({"ok": False, "error": f"cannot read evidence file: {e}"}, ensure_ascii=False))
        return 2
    try:
        import sys as _sys
        _base = str(Path(__file__).resolve().parents[1])
        if _base not in _sys.path:
            _sys.path.insert(0, _base)
        from core import transfer as _transfer
        ok, problems, checked = _transfer.validate_unseen_evidence(rec)
    except Exception as e:
        print(json.dumps({"ok": False, "error": f"transfer validator unavailable: {e}"}, ensure_ascii=False))
        return 2
    print(json.dumps({"ok": ok, "checked_kinds": checked, "problems": problems,
                      "evidence_file": args.evidence}, ensure_ascii=False, indent=2))
    return 0 if ok else 2

def cmd_probe(args):
    checks = {}
    live = not getattr(args, "no_live", False)
    def check(name, ok, detail):
        checks[name] = {"ok": ok if ok is None else bool(ok), "detail": str(detail)}
    check("python", True, sys.version.split()[0])
    check("workspace_writable", os.access(BASE, os.W_OK), str(BASE))
    import shutil as _sh
    for tool in ("ffmpeg", "ffprobe", "pdftotext", "curl"):
        check(f"tool:{tool}", _sh.which(tool) is not None, _sh.which(tool) or "missing")
    yt = Path.home() / "workspace/tools/yt-venv/bin/yt-dlp"
    check("tool:yt-dlp", yt.exists(), str(yt) if yt.exists() else "missing (youtube_transcript venv)")
    try:
        import yaml; check("lib:yaml", True, yaml.__version__)
    except Exception as e:
        check("lib:yaml", False, str(e))
    try:
        import requests; check("lib:requests", True, requests.__version__)
    except Exception as e:
        check("lib:requests", False, str(e))
    for mod in ("pypdf", "fitz"):
        try:
            __import__(mod); check(f"lib:{mod}", True, "available")
        except Exception:
            check(f"lib:{mod}", False, "not installed (paper parsing uses pdftotext)")
    # network: real fetch of a small public page — only in live mode;
    # --no-live never opens egress and reports the check unknown.
    if live:
        try:
            import requests
            r = requests.get("https://example.com", timeout=10, headers={"User-Agent": "AutoLearn-Pro-probe/1.0"})
            check("network:public-fetch", r.status_code == 200, f"HTTP {r.status_code} example.com")
        except Exception as e:
            check("network:public-fetch", False, str(e)[:200])
    else:
        check("network:public-fetch", None, "skipped (--no-live): no egress opened")
    # scheduler / billing: not verifiable from inside this process
    check("scheduler:cron", None, "UNKNOWN from executor: cron jobs are created by Muse runtime (cron.add), not by this script")
    check("billing:live", None, "UNKNOWN: no live billing API visible to executor; cost recorded as steps/wall-time, USD unknown")
    check("examiner:independent", False, "no independent examiner connected; self-eval only, publish capped at CANDIDATE")
    check("audio:transcription", False, "no local Whisper/ASR; ffprobe metadata only, no speech-to-text or listening")
    check("long_run:single_session_10h", False, "no uninterrupted 10h session; slice+checkpoint+cron resume only")
    check("immunity:executor_version", True, EXECUTOR_VERSION)
    check("immunity:claim_types", True, "FACT/THEORY/METHOD/AUDITORY admission enforced by `promote`; see `standards`")
    ok = sum(1 for v in checks.values() if v["ok"] is True)
    unk = sum(1 for v in checks.values() if v["ok"] is None)
    bad = sum(1 for v in checks.values() if v["ok"] is False)
    # R5 (task 2): measured host capabilities + the run mode they imply.
    # A capability the probe cannot measure is reported as degraded, never
    # assumed present.
    _host = hostcap_api.snapshot(live=live)
    out = {"probe_at": now_iso(), "executor_version": EXECUTOR_VERSION,
           "ok": ok, "unknown": unk, "failed_or_absent": bad, "checks": checks,
           "host_capabilities": _host,
           "host_mode": _host["host_mode"], "degraded": _host["degraded"]}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0

# ---------------------------------------------------------------- contract
REQUIRED_CONTRACT_FIELDS = ["contract_id", "intent", "goal", "domain_id",
    "scope_allow", "scope_deny", "expected_capabilities", "depth_policy",
    "deadline_mode", "publish_policy", "evaluation_policy", "resume_policy",
    "cancellation_policy"]

def validate_contract_data(c):
    errors, warnings = [], []
    # Managed-namespace names are validated as identifiers BEFORE any
    # path is derived from them (run dir, contract file, domain dir,
    # seed dirs) — a malformed name is an error, never normalized away.
    for label, val in (("contract_id", c.get("contract_id")),
                       ("domain_id", c.get("domain_id"))):
        try:
            identifier(val, label)
        except WorkspacePathError as e:
            errors.append(str(e))
    for sid in (c.get("seed_ids") or []):
        try:
            identifier(sid, "seed_id")
        except WorkspacePathError as e:
            errors.append(str(e))
    for f in REQUIRED_CONTRACT_FIELDS:
        if f not in c or c[f] in (None, "", []):
            errors.append(f"missing required field: {f}")
    if c.get("intent") != "LEARN":
        warnings.append(f"intent is {c.get('intent')!r}, expected LEARN for a learning run")
    if c.get("state") not in (None, "DRAFT"):
        warnings.append(f"unexpected state {c.get('state')!r} on a new contract")
    limits = [c.get("wall_time_limit_s"), c.get("active_time_limit_s"),
              c.get("token_limit"), c.get("cost_limit")]
    if all(v in (None, 0) for v in limits) and c.get("max_steps") in (None, 0):
        errors.append("no finite budget: need wall_time_limit_s, cost_limit, token_limit or max_steps")
    if c.get("cost_limit") is None:
        warnings.append("cost_limit is null: run is zero-new-cost only; any metered call needs re-authorization")
    if not c.get("authorization_ref"):
        errors.append("authorization_ref is null: no verifiable authorization; an example or unapproved draft must not activate")
    # R7: per-goal required_level must name a real evidence level; an
    # unknown value falls back to COVERED at assessment time and is
    # flagged there — warn here so the author notices before running.
    for g in (c.get("learning_goals") or []):
        rl = (g or {}).get("required_level")
        if rl and rl not in decision_api.LEVELS:
            warnings.append(f"learning goal {g.get('id')!r} has unknown required_level {rl!r}; treated as COVERED")
        if rl and rl != "COVERED" and not (g or {}).get("keywords"):
            warnings.append(f"learning goal {g.get('id')!r} requires {rl} but declares no keywords; coverage can never match")
    if c.get("data_scope") not in (None, "PUBLIC_ONLY"):
        warnings.append(f"data_scope {c.get('data_scope')!r} is not PUBLIC_ONLY; private data needs explicit scope")
    if c.get("tool_allowlist") == []:
        warnings.append("tool_allowlist empty: default deny for external actions; only local file/script steps allowed")
    return errors, warnings

def cmd_validate(args):
    c = load_json(args.contract)
    errors, warnings = validate_contract_data(c)
    result = {"contract_id": c.get("contract_id"), "revision": c.get("revision", 1),
              "errors": errors, "warnings": warnings,
              "activatable": not errors, "checked_at": now_iso()}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not errors else 2

def cmd_create_run(args):
    c = load_json(args.contract)
    errors, warnings = validate_contract_data(c)
    if errors:
        print(json.dumps({"ok": False, "errors": errors, "warnings": warnings}, ensure_ascii=False, indent=2))
        return 2
    run_id = c["contract_id"] + "-r1" if args.run_id is None else args.run_id
    # Preflight every managed path BEFORE the first mkdir/write: the run
    # dir and the contract file must validate inside the workspace
    # namespace (no traversal, no symlinked component).
    run_dir = workspace_path(RUNS, identifier(run_id, "run id"))
    contract_path = workspace_path(CONTRACTS, identifier(c["contract_id"], "contract_id") + ".json")
    workspace_path(DOMAINS, identifier(c["domain_id"], "domain_id"))
    # Every fixed run leaf this command will write is preflighted BEFORE
    # the first mkdir — a symlinked leaf is refused, never written through.
    for name in _RUN_LEAVES:
        workspace_path(run_dir, name)
        check_write_target(run_dir / name, base=BASE)
    check_write_target(contract_path, base=BASE)
    if run_dir.exists() and not args.force:
        print(json.dumps({"ok": False, "error": f"run exists: {run_id} (use --force to recreate)"}, ensure_ascii=False))
        return 2
    check_txn_journal(run_dir, base=BASE)
    safe_mkdir(run_dir, base=BASE)
    c = dict(c); c["state"] = "READY"; c["revision"] = c.get("revision", 1)
    ledger = {"run_id": run_id, "contract_id": c["contract_id"],
              "limits": {"wall_time_limit_s": c.get("wall_time_limit_s"),
                         "max_steps": c.get("max_steps"),
                         "cost_limit_usd": c.get("cost_limit")},
              "used": {"steps": 0, "wall_s": 0, "calls": 0,
                       "cost_usd_known": 0.0, "cost_usd_unknown": True,
                       "executor_s": 0.0, "tool_s": 0.0,
                       "model_inference_s": None},
              "timing_note": "model_inference_s is None: the executor cannot measure Muse's thinking time; wall_s covers the whole run, executor_s covers adapter/script time, tool_s covers subprocess time",
              "reserved": {"steps": 0}, "status": "OPEN", "created_at": now_iso()}
    ckpt = {"run_id": run_id, "domain_id": c["domain_id"], "contract_revision": c.get("revision", 1),
            "state": "READY", "step_index": 0, "completed_steps": [],
            "knowledge_committed": [], "queue": [], "pending": [],
            "stop_reason": None, "started_at": None, "updated_at": now_iso()}
    with domain_txn(run_dir, base=BASE):
        if not args.force and any((run_dir / name).exists() for name in ("contract.json", "ledger.json", "checkpoint.json", "events.jsonl")):
            print(json.dumps({"ok": False, "error": f"run exists: {run_id} (use --force to recreate)"}, ensure_ascii=False))
            return 2
        atomic_write(contract_path, c)
        _save_run_txn(
            run_dir, ledger=ledger, ckpt=ckpt,
            events=[("run_created", {"contract_id": c["contract_id"], "warnings": warnings})],
            extra={"contract.json": json.dumps(c, ensure_ascii=False, indent=2, sort_keys=True)},
        )
    print(json.dumps({"ok": True, "run_id": run_id, "run_dir": str(run_dir),
                      "state": "READY", "warnings": warnings}, ensure_ascii=False, indent=2))
    return 0

# ---------------------------------------------------------------- seeds
# ---------------------------------------------------------------- web research

def _parse_vtt_cues(vtt_path):
    """Parse WebVTT cues into [{start, end, text}]. Timestamps are kept so
    frames can be aligned to what is being said at that moment."""
    import re as _re
    cues = []
    raw = vtt_path.read_text(encoding="utf-8", errors="replace")
    def _ts(t):
        parts = t.strip().split(":")
        try:
            if len(parts) == 3:
                return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
            return int(parts[0]) * 60 + float(parts[1])
        except Exception:
            return None
    for block in raw.split("\n\n"):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        m = _re.search(r"([0-9:.]+)\s*-->\s*([0-9:.]+)", " ".join(lines))
        if not m:
            continue
        start, end = _ts(m.group(1)), _ts(m.group(2))
        text = " ".join(ln for ln in lines if "-->" not in ln and not ln[0].isdigit())
        text = _re.sub(r"<[^>]+>", "", text).strip()
        if start is not None and end is not None and text:
            cues.append({"start": round(start, 1), "end": round(end, 1), "text": text})
    return cues

# ---------------------------------------------------------------- ingest helpers
def _tool_timeout(default_s, deadline_epoch):
    """R4 (task 3.3): a tool call never gets more wall time than the run has
    left. Without a deadline the plain default applies."""
    if deadline_epoch is None:
        return default_s
    import time as _t
    return max(10, min(default_s, int(deadline_epoch - _t.time())))

def _video_multimodal(out_dir, video, dur, cues, deadline_epoch=None):
    """Dynamic keyframe selection + energy contour + timeline alignment.
    Returns a dict for the seed record. Score notation is NOT read (no OMR);
    the contour is energy only, not transcription."""
    import math, struct, wave
    result = {"frames": [], "frame_selection": None, "contour": None, "timeline": None}
    # 1. scene-change frames (dynamic selection), fallback to evenly spaced
    scene_frames = []
    try:
        r = immunity.run_tool(["ffmpeg", "-y", "-v", "info", "-i", str(video),
                               "-vf", "select='gt(scene,0.35)',scale=640:-1,showinfo",
                               "-vsync", "vfr", "-frames:v", "8",
                               str(out_dir / "frame-scene-%02d.jpg")],
                              _tool_timeout(180, deadline_epoch), "ffmpeg-scene-select")
        pts = re.findall(r"pts_time:([0-9.]+)", r["stderr"] or "")
        files = sorted(out_dir.glob("frame-scene-*.jpg"))
        for f, t in zip(files, pts):
            scene_frames.append({"file": f.name, "t": float(t)})
    except Exception:
        pass
    if scene_frames:
        result["frames"] = scene_frames
        result["frame_selection"] = f"scene-change (threshold 0.35), {len(scene_frames)} frames"
    else:
        n = 6 if dur > 60 else 3
        for i in range(n):
            ts = (dur * (i + 0.5) / n) if dur else i * 30
            immunity.run_tool(["ffmpeg", "-y", "-v", "error", "-ss", str(round(ts, 1)),
                               "-i", str(video), "-frames:v", "1",
                               str(out_dir / f"frame-{i+1:02d}.jpg")],
                              _tool_timeout(60, deadline_epoch), "ffmpeg-frame")
        result["frames"] = [{"file": f.name, "t": round(dur * (i + 0.5) / n, 1) if dur else i * 30}
                            for i, f in enumerate(sorted(out_dir.glob("frame-*.jpg")))]
        result["frame_selection"] = f"evenly spaced fallback ({len(result['frames'])} frames, no scene changes detected)"
    # 2. audio sample + energy contour (first 30s, 16kHz mono)
    immunity.run_tool(["ffmpeg", "-y", "-v", "error", "-i", str(video),
                       "-t", "30", "-ac", "1", "-ar", "16000",
                       str(out_dir / "audio-sample.wav")],
                      _tool_timeout(120, deadline_epoch), "ffmpeg-audio-sample")
    wav_path = out_dir / "audio-sample.wav"
    if wav_path.exists():
        try:
            w = wave.open(str(wav_path), "rb")
            n = w.getnframes()
            raw = w.readframes(n)
            w.close()
            import numpy as np
            samples = np.frombuffer(raw, dtype=np.int16).astype(float) / 32768.0
            win = 8000  # 0.5s at 16kHz
            contour = []
            for i in range(0, max(1, len(samples) // win)):
                seg = samples[i * win:(i + 1) * win]
                rms = float(np.sqrt(np.mean(seg ** 2))) if len(seg) else 0.0
                contour.append({"t": round(i * 0.5, 1),
                                "rms_db": round(20 * math.log10(rms + 1e-6), 1)})
            med = float(np.median([c["rms_db"] for c in contour])) if contour else -60.0
            segments, cur = [], None
            for c in contour:
                high = c["rms_db"] > med
                if cur is None or cur["high"] != high:
                    if cur:
                        segments.append(cur)
                    cur = {"start": c["t"], "end": c["t"] + 0.5, "high": high, "vals": [c["rms_db"]]}
                else:
                    cur["end"] = c["t"] + 0.5
                    cur["vals"].append(c["rms_db"])
            if cur:
                segments.append(cur)
            result["contour"] = {"window_s": 0.5, "median_rms_db": round(med, 1),
                                 "points": contour,
                                 "segments": [{"start": sg["start"], "end": sg["end"],
                                              "high": sg["high"],
                                              "mean_rms_db": round(sum(sg["vals"]) / len(sg["vals"]), 1)}
                                             for sg in segments]}
        except Exception as e:
            result["contour"] = {"error": str(e)[:200]}
    # 3. timeline alignment: frame -> cues overlapping it -> energy at that time
    timeline = []
    for fr in result["frames"]:
        t = fr["t"]
        overlapping = [c["text"] for c in cues if c["start"] <= t <= c["end"]]
        rms = None
        if result["contour"] and result["contour"].get("points"):
            pts = result["contour"]["points"]
            near = min(pts, key=lambda c: abs(c["t"] - t))
            rms = near["rms_db"] if abs(near["t"] - t) <= 1.0 else None
        timeline.append({"frame": fr["file"], "t": t, "cues": overlapping[:2], "rms_db": rms})
    result["timeline"] = timeline
    # 4. audio-visual cross-check: do "loud" cues fall in high-energy segments?
    loud_words = ("forte", "loud", "crescendo", "swell", "big", "powerful", "fortissimo")
    loud_cues = [c for c in cues if any(w in c["text"].lower() for w in loud_words)]
    # the contour only covers the sampled window (first 30s): cues outside it
    # have no energy measurement and must not count as misaligned.
    if result["contour"] and result["contour"].get("points"):
        t_max = result["contour"]["points"][-1]["t"]
        loud_cues = [c for c in loud_cues if (c["start"] + c["end"]) / 2 <= t_max]
    if loud_cues and result["contour"] and result["contour"].get("segments"):
        med = result["contour"]["median_rms_db"]
        aligned = 0
        for c in loud_cues:
            mid = (c["start"] + c["end"]) / 2
            seg = next((sg for sg in result["contour"]["segments"]
                        if sg["start"] <= mid <= sg["end"]), None)
            if seg and seg["mean_rms_db"] > med:
                aligned += 1
        result["av_crosscheck"] = {"loud_cues": len(loud_cues), "aligned_high_energy": aligned,
                                   "verdict": "aligned" if loud_cues and aligned == len(loud_cues) else
                                              ("partially aligned" if aligned else "no loud cue falls in a high-energy segment")}
    else:
        result["av_crosscheck"] = {"loud_cues": len(loud_cues), "aligned_high_energy": 0,
                                   "verdict": "no loud cues or no contour to check against"}
    return result

def cmd_ingest(args):
    """Ingest one seed. Kinds: video (yt-dlp subtitles), paper (pdftotext),
    audio (ffprobe metadata only), web (requests fetch), local (text/md/json).
    Always records observed vs missing modalities; never claims unread content."""
    import time as _time
    _t0 = _time.perf_counter()
    seed_id = args.seed_id
    if args.kind in ("local", "paper", "audio") and _is_holdout_path(args.source):
        print(json.dumps({"ok": False, "error": "holdout isolation: sealed test material cannot be ingested as a seed"}, ensure_ascii=False))
        return 2
    rec = {"seed_id": seed_id, "kind": args.kind, "source": args.source,
           "access_date": now_iso(), "observed_modalities": [],
           "missing_modalities": [], "coverage": None,
           "extracted_claim_ids": [], "license_or_access": "recorded as given; no paywall bypass attempted"}
    # The seed directory is managed namespace: validate the id and the
    # target (incl. leaf symlinks) BEFORE any write. The --source file
    # itself is the user's explicit input and is not namespace-checked.
    seed_id = identifier(seed_id, "seed id")
    rec["seed_id"] = seed_id
    out_dir = workspace_path(SEEDS, seed_id)
    # Fixed leafs ingest can write — preflighted BEFORE the first mkdir.
    # Tool-generated names (sub-*.vtt, video.*, frame-*.jpg) come from the
    # tools' own -o patterns inside out_dir, which itself is validated.
    for leaf in ("seed.json", "extracted.txt", "paper.txt", "cues.json",
                 "audio-sample.wav"):
        workspace_path(out_dir, leaf)
    safe_mkdir(out_dir, base=BASE)
    text = ""
    if args.kind == "local":
        p = Path(args.source).expanduser()
        if not p.exists():
            rec["coverage"] = "UNREAD"; rec["missing_modalities"] = ["file not found: " + args.source]
        else:
            raw = p.read_bytes()
            rec["content_hash"] = sha256_file(p)
            rec["observed_modalities"] = ["text"]
            if p.suffix.lower() in (".json",):
                data = json.loads(raw.decode("utf-8"))
                text = data.get("text", "") if isinstance(data, dict) else ""
                rec["claims_authored"] = data.get("claims", [])
                rec["language"] = data.get("language", "unknown")
            else:
                text = raw.decode("utf-8", errors="replace")
            rec["coverage"] = "FULL_TEXT" if text else "EMPTY"
    elif args.kind == "web":
        try:
            import requests
            r = requests.get(args.source, timeout=20, headers={"User-Agent": "AutoLearn-Pro-ingest/1.0"})
            rec["http_status"] = r.status_code
            if r.status_code == 200:
                html = r.text
                text = re.sub(r"<[^>]+>", " ", html)
                text = re.sub(r"\s+", " ", text)[:20000]
                rec["observed_modalities"] = ["text"]
                rec["coverage"] = "PAGE_TEXT"
            else:
                rec["coverage"] = "UNREAD"; rec["missing_modalities"] = [f"HTTP {r.status_code}"]
        except Exception as e:
            rec["coverage"] = "UNREAD"; rec["missing_modalities"] = [f"fetch failed: {e}"[:200]]
    elif args.kind == "paper":
        p = Path(args.source).expanduser()
        if p.exists() and p.suffix.lower() == ".pdf":
            rec["content_hash"] = sha256_file(p)
            try:
                with safe_stage_dir(out_dir, base=BASE) as stage:
                    tmp = stage / "paper.txt"
                    r = subprocess.run(["pdftotext", "-layout", str(p), str(tmp)],
                                       capture_output=True, text=True, timeout=120)
                    stage_err = None
                    if r.returncode == 0 and tmp.exists():
                        try:
                            import_staged_file(stage, "paper.txt",
                                               out_dir / "paper.txt", base=BASE)
                        except WorkspacePathError as e:
                            stage_err = str(e)[:200]
            except FileNotFoundError:
                # RC1 F-fix (a): a missing pdftotext is a degraded ingest, not a
                # crash — leave an explicit UNREAD seed record.
                rec["coverage"] = "UNREAD"; rec["missing_modalities"] = ["pdftotext missing"]
            except Exception as e:
                rec["coverage"] = "UNREAD"; rec["missing_modalities"] = ["pdftotext failed: " + str(e)[:200]]
            else:
                if stage_err is None and r.returncode == 0 and (out_dir / "paper.txt").exists():
                    text = (out_dir / "paper.txt").read_text(encoding="utf-8", errors="replace")
                    try:
                        pi = subprocess.run(["pdfinfo", str(p)], capture_output=True, text=True, timeout=30)
                        m = re.search(r"Pages:\s*(\d+)", pi.stdout or "")
                        if m:
                            rec["pages"] = int(m.group(1))
                    except Exception:
                        pass  # RC1 integration: pdfinfo is best-effort; text already extracted
                    rec["observed_modalities"] = ["text"]
                    rec["missing_modalities"] = ["figures (not OCRed)", "formulas layout (text only)"]
                    rec["coverage"] = "FULL_TEXT_NO_FIGURES" if text.strip() else "EMPTY"
                else:
                    rec["coverage"] = "UNREAD"; rec["missing_modalities"] = ["pdftotext failed: " + (stage_err or r.stderr)[:200]]
        else:
            rec["coverage"] = "UNREAD"; rec["missing_modalities"] = ["not a local PDF: " + args.source]
    elif args.kind == "video":
        yt = Path.home() / "workspace/tools/yt-venv/bin/yt-dlp"
        helper = Path.home() / "workspace/custom-skills/youtube-transcript/scripts/yt_fetch.py"
        if not yt.exists():
            rec["coverage"] = "UNREAD"; rec["missing_modalities"] = ["yt-dlp missing"]
        else:
            # RC1 V-fix: subtitle fetch falls back en-orig -> bare en auto
            # subtitles. Some videos publish auto subtitles only as bare
            # `en` (no `en-orig` track); the old fixed en-orig request
            # missed those entirely (UNREAD, 0 claims). The fallback is
            # recorded in the seed record (subtitle_track /
            # subtitle_fallback); the en-orig success path is unchanged.
            subtitle_track = None
            subtitle_attempts = []
            with safe_stage_dir(out_dir, base=BASE) as stage:
                for _lang, _tag in (("en-orig", "orig"), ("en", "auto")):
                    r = immunity.run_tool([str(yt), "--skip-download", "--write-auto-subs",
                                           "--sub-langs", _lang, "--sub-format", "vtt",
                                           "-o", str(stage / f"sub-{_tag}.%(ext)s"), args.source],
                                          _tool_timeout(180, args.deadline_epoch), "yt-dlp-subtitles")
                    subtitle_attempts.append({"lang": _lang, "status": r["status"],
                                              "wall_s": r["wall_s"]})
                    if sorted(stage.glob("*.vtt")):
                        subtitle_track = "en-orig" if _tag == "orig" else "en-auto"
                        break
                rec["tool_call"] = {"label": "yt-dlp-subtitles", "status": r["status"],
                                    "wall_s": r["wall_s"]}
                rec["subtitle_track"] = subtitle_track
                rec["subtitle_fallback"] = subtitle_track == "en-auto"
                rec["subtitle_attempts"] = subtitle_attempts
                vtts = sorted(stage.glob("*.vtt"))
                if vtts:
                    try:
                        import_staged_file(stage, vtts[0].name,
                                           out_dir / vtts[0].name, base=BASE)
                    except WorkspacePathError:
                        vtts = []
            cues = []
            if vtts:
                vtt = out_dir / vtts[0].name
                cues = _parse_vtt_cues(vtt)
                atomic_write(out_dir / "cues.json", cues)
                rec["cues"] = {"count": len(cues), "file": "cues.json"}
                raw = vtt.read_text(encoding="utf-8", errors="replace")
                lines, seen = [], set()
                for ln in raw.splitlines():
                    ln = re.sub(r"<[^>]+>", "", ln).strip()
                    if ln and not ln[0].isdigit() and "-->" not in ln and ln not in seen:
                        seen.add(ln); lines.append(ln)
                text = " ".join(lines)
                rec["observed_modalities"] = ["subtitles"]
                rec["missing_modalities"] = ["video frames (not watched)", "on-screen score demo (not visible from subtitles)", "music audio (not transcribed)"]
                rec["coverage"] = "TRANSCRIPT_ONLY"
            else:
                rec["coverage"] = "UNREAD"
                rec["missing_modalities"] = ["no subtitle track retrieved", "video frames (not watched)", "music audio (not transcribed)"]
                rec["yt_dlp_tail"] = (r["stderr"] or r["stdout"])[-500:]
        if not yt.exists():
            # RC1 F-fix (b): yt-dlp is missing — subtitles are already UNREAD
            # above; do not invoke a binary that does not exist for the
            # download. Record the skip explicitly and leave the seed record.
            rec["download"] = {"status": "SKIPPED_MISSING_BINARY"}
            rec["missing_modalities"] += ["video frames (yt-dlp missing)", "audio sample (yt-dlp missing)"]
            rec["duration_s"] = round(_time.perf_counter() - _t0, 1)
            atomic_write(out_dir / "seed.json", rec)
            print(json.dumps(rec, ensure_ascii=False))
            return 0
        # multi-modal: frames + audio sample (best effort, explicit degradation)
        # budget gate: a long download must not start when the wall budget is nearly gone
        if args.deadline_epoch is not None:
            import time as _time
            if _time.time() > args.deadline_epoch - 60:
                rec["missing_modalities"] += ["video download skipped: wall budget nearly exhausted"]
                rec["download"] = {"status": "SKIPPED_BUDGET"}
                atomic_write(out_dir / "seed.json", rec)
                print(json.dumps(rec, ensure_ascii=False))
                return 0
        try:
            # deterministic format: 134 = 360p mp4 video-only, 140 = m4a audio.
            # "worst" is unreliable here (format unavailable without a JS
            # runtime; --js-runtimes node instead wakes a dead POT-provider
            # server on 127.0.0.1:4416), so pin known-good itags.
            with safe_stage_dir(out_dir, base=BASE) as stage:
                dl_args = [str(yt), "-f", "134+140/134",
                           "-o", str(stage / "video.%(ext)s"), args.source]
                dl = immunity.run_tool(dl_args, _tool_timeout(300, args.deadline_epoch), "yt-dlp-download")
                rec["download_call"] = {"label": "yt-dlp-download", "status": dl["status"],
                                        "wall_s": dl["wall_s"]}
                vids = sorted(stage.glob("video.*"))
                vids = [v for v in vids if v.suffix.lower() in (".mp4", ".webm", ".mkv", ".mov")]
                if vids:
                    v = vids[0]
                    probe = immunity.run_tool(["ffprobe", "-v", "quiet", "-print_format", "json",
                                               "-show_format", "-show_streams", str(v)],
                                              _tool_timeout(60, args.deadline_epoch), "ffprobe")
                    if probe["returncode"] == 0:
                        info = json.loads(probe["stdout"])
                        dur = float(info.get("format", {}).get("duration", 0) or 0)
                        rec["video_streams"] = info
                        rec["observed_modalities"] += ["video frames", "audio stream metadata"]
                        mm = _video_multimodal(stage, v, dur, cues, args.deadline_epoch)
                        # Only the expected products are imported out of
                        # the stage; the downloaded video itself is
                        # discarded with the stage dir.
                        frames = []
                        for f in mm["frames"]:
                            try:
                                import_staged_file(stage, f["file"],
                                                   out_dir / f["file"], base=BASE)
                            except WorkspacePathError:
                                continue
                            frames.append(out_dir / f["file"])
                        try:
                            import_staged_file(stage, "audio-sample.wav",
                                               out_dir / "audio-sample.wav", base=BASE)
                        except WorkspacePathError:
                            pass
                        rec["frames_extracted"] = [f.name for f in frames]
                        rec["frame_selection"] = mm["frame_selection"]
                        rec["energy_contour"] = mm["contour"]
                        rec["timeline"] = mm["timeline"]
                        rec["av_crosscheck"] = mm["av_crosscheck"]
                        if (out_dir / "audio-sample.wav").exists():
                            rec["audio_sample"] = "audio-sample.wav (first 30s, 16kHz mono; level only, no transcription)"
                        rec["missing_modalities"] = [m for m in rec.get("missing_modalities", [])
                                                     if "video frames" not in m and "music audio" not in m]
                        rec["download"] = {"status": "OK", "format": "134+140"}
                        rec["parse"] = {"subtitles": "ok", "frames": len(frames), "audio_sample": "ok"}
                        rec["understanding"] = {"status": "subtitle-derived only", "claims": len(rec.get("extracted_claims", []))}
                        rec["missing_modalities"] += ["score notation in frames (not OCRed)", "speech-to-text (subtitles only, no ASR)"]
                        if rec.get("coverage") == "TRANSCRIPT_ONLY":
                            rec["coverage"] = "TRANSCRIPT_PLUS_FRAMES"
                else:
                    rec["missing_modalities"] += ["video frames (download failed)", "audio sample (download failed)"]
                    rec["video_download_tail"] = (dl["stderr"] or dl["stdout"])[-300:]
        except Exception as e:
            rec["missing_modalities"] += [f"frames/audio extraction failed: {e}"[:160]]
    elif args.kind == "audio":
        r = immunity.run_tool(["ffprobe", "-v", "quiet", "-print_format", "json",
                               "-show_format", "-show_streams", args.source],
                              _tool_timeout(60, args.deadline_epoch), "ffprobe")
        if r["returncode"] == 0:
            info = json.loads(r["stdout"])
            rec["observed_modalities"] = ["container metadata", "stream metadata"]
            rec["missing_modalities"] = ["speech-to-text (no ASR)", "pitch/spectrum listening (no transcription)"]
            rec["coverage"] = "METADATA_ONLY"
            rec["ffprobe"] = info
            # volumedetect prints its stats at info level; -v error hides them.
            lv = immunity.run_tool(["ffmpeg", "-i", args.source,
                                    "-af", "volumedetect", "-f", "null", "-"],
                                   _tool_timeout(120, args.deadline_epoch), "ffmpeg-volumedetect")
            levels = re.findall(r"(mean_volume|max_volume):\s*(-?[\d.]+) dB", lv["stderr"] or "")
            rec["levels_db"] = dict(levels) if levels else {}
            rec["observed_modalities"] += ["audio level analysis"]
            rec["missing_modalities"] += ["pitch analysis", "speech-to-text", "listening judgement"]
        else:
            rec["coverage"] = "UNREAD"; rec["missing_modalities"] = ["ffprobe failed: " + r["stderr"][:200]]
    else:
        rec["coverage"] = "UNREAD"; rec["missing_modalities"] = [f"unknown kind {args.kind}"]
    if text:
        atomic_write_text(out_dir / "extracted.txt", text, base=BASE)
        claims = _extract_claim_sentences(text)
        rec["extracted_claim_ids"] = [f"{seed_id}-c{i+1}" for i in range(len(claims))]
        rec["extracted_claims"] = claims
    if rec.get("claims_authored"):
        rec["extracted_claim_ids"] = [c.get("id", f"{seed_id}-a{i+1}") for i, c in enumerate(rec["claims_authored"])]
    rec["duration_s"] = round(_time.perf_counter() - _t0, 1)
    atomic_write(out_dir / "seed.json", rec)
    print(json.dumps(rec, ensure_ascii=False, indent=2))
    return 0

# ---------------------------------------------------------------- knowledge store
def domain_paths(domain_id):
    d = workspace_path(DOMAINS, identifier(domain_id, "domain id"))
    return d, workspace_path(d, "manifest.json"), workspace_path(d, "knowledge.jsonl")

def load_manifest(domain_id):
    _, mpath, _ = domain_paths(domain_id)
    if mpath.exists():
        return load_json(mpath)
    return {"domain_id": domain_id, "version": 0, "revision": 0,
            "status": "CANDIDATE", "knowledge_file": "knowledge.jsonl",
            "created_at": now_iso(), "updated_at": now_iso()}

def _seed_index():
    """{seed_id: seed record} for evidence re-checkability (R4)."""
    idx = {}
    if SEEDS.exists():
        for d in SEEDS.iterdir():
            rec = d / "seed.json"
            if rec.exists():
                try:
                    idx[d.name] = load_json(rec)
                except Exception:
                    pass
    return idx

def _passed_step_index():
    """{knowledge_id: {run, step}} for every passed practice step, across runs."""
    passed = {}
    # RC1-A: a fresh workspace legitimately has no runs/ yet; that is an
    # empty index, not an error (R8: bare FileNotFoundError traceback).
    if not RUNS.exists():
        return passed
    for run_d in RUNS.iterdir():
        ck = run_d / "checkpoint.json"
        if not ck.exists():
            continue
        try:
            c = load_json(ck)
        except Exception:
            continue
        for st in c.get("completed_steps", []):
            if st.get("result", {}).get("outcome") == "PASS":
                kid = st.get("item", {}).get("knowledge_id")
                if kid:
                    passed[kid] = {"run": run_d.name, "step": st.get("step")}
    return passed

def cmd_standards(_args):
    """Print the knowledge-immunity admission standards (claim types, source
    tiers, zones). This is the help output for the R4 gate: what `promote`
    enforces is stated here, not only in code comments."""
    print(json.dumps({"executor_version": EXECUTOR_VERSION,
                      "claim_types": immunity.ADMISSION_STANDARDS,
                      "source_tiers": {str(k): v for k, v in immunity.SOURCE_TIERS.items()},
                      "zones": list(immunity.ZONES),
                      "staleness_days": immunity.STALENESS_DAYS,
                      "note": ("FACT needs source+locator+retrieved date and either a passed "
                               "bound test or >=2 INDEPENDENT sources (reprints collapse). "
                               "R7-B exception: a FACT unit that explicitly opts into the "
                               "single-authoritative-norm path may promote on ONE tier-1 source "
                               "that DEFINES the system, with kind-tagged evidence verdicts "
                               "(faithfulness + normative-ground-truth factuality + derivation "
                               "or application, no unresolved conflict). "
                               "THEORY needs bound tests re-derived from current adapter tables. "
                               "METHOD needs a performed practice. AUDITORY can never be VALIDATED.")},
                     ensure_ascii=False, indent=2))
    return 0

def commit_knowledge(domain_id, unit, expected_revision=None):
    """CAS commit of one knowledge unit. expected_revision must match the
    manifest revision or the commit is rejected (no silent overwrite).
    R4: a unit that explicitly claims another domain is refused (scope
    guard), never silently rewritten; evidence records are normalized and
    their independent-source count is recorded."""
    if isinstance(unit, dict) and unit.get("domain_id") not in (None, domain_id):
        ok, reason = immunity.scoped_target_ok(None, domain_id, "domain-commit", unit.get("domain_id"))
        return {"ok": False, "error": "scope refused: " + reason}
    d, mpath, kpath = domain_paths(domain_id)
    # Preflight every managed leaf BEFORE the first write: a linked or
    # non-regular manifest / knowledge file / lock is refused here, not
    # written through. The domain dir itself is created by safe_lock.
    for path in (mpath, kpath, d / ".lock", d / ".txn.json"):
        check_write_target(path, base=BASE)
    with domain_txn(d, base=BASE):
        man = load_manifest(domain_id)
        if expected_revision is not None and man["revision"] != expected_revision:
            return {"ok": False, "error": "revision conflict",
                    "expected": expected_revision, "actual": man["revision"]}
        unit = dict(unit)
        unit["domain_id"] = domain_id
        unit["updated_at"] = now_iso()
        unit.setdefault("created_at", now_iso())
        unit.setdefault("zone", "CANDIDATE")
        unit.setdefault("epistemic_status", "UNVERIFIED")
        unit.setdefault("validation_status", "NOT_TESTED")
        # R4 evidence normalization: structured records keep tier/url/locator/
        # retrieved date; independence is computed from lineage, reprints
        # collapse to one source. Legacy evidence_ids stay as-is.
        if unit.get("evidence") is not None:
            evs = [immunity.normalize_evidence(e) for e in unit["evidence"]]
            unit["evidence"] = evs
            unit["independent_source_count"] = immunity.independent_source_count(evs)
            reps = immunity.find_reprints(evs)
            if reps:
                unit["lineage_flags"] = [f"reprint group {k}: {len(v)} records counted once"
                                         for k, v in reps.items()]
        # idempotency: same knowledge_id already committed -> return existing, no duplicate row
        existing_text = ""
        rows = []
        if kpath.exists():
            existing_text = kpath.read_text(encoding="utf-8")
            rows = [json.loads(ln) for ln in existing_text.splitlines() if ln.strip()]
        old = next((r for r in rows if r.get("knowledge_id") == unit.get("knowledge_id")), None)
        if old is not None:
            # Legacy torn state: a row revision above the manifest
            # revision means a previous write was interrupted after the
            # row landed but before the manifest caught up. Reconcile the
            # manifest up to the highest committed row revision (over ALL
            # rows) so a consumed revision is never re-issued.
            row_revs = [r.get("revision") for r in rows
                        if isinstance(r.get("revision"), int)]
            maxrow = max(row_revs) if row_revs else 0
            if maxrow > (man.get("revision") or 0):
                man["revision"] = maxrow
                man["version"] = man["revision"]
                man["updated_at"] = now_iso()
                atomic_write_many(d, {"manifest.json": _manifest_json(man)},
                                  base=BASE)
            return {"ok": True, "duplicate": True, "revision": old.get("revision"),
                    "knowledge_id": unit.get("knowledge_id"), "zone": old.get("zone")}
        rev = domain_api.next_revision(man, rows)
        unit["revision"] = rev
        man["revision"] = rev
        man["version"] = rev
        man["updated_at"] = now_iso()
        new_line = json.dumps(unit, ensure_ascii=False, sort_keys=True) + "\n"
        knowledge_text = existing_text
        if knowledge_text and not knowledge_text.endswith("\n"):
            knowledge_text += "\n"
        knowledge_text += new_line
        manifest_json = _manifest_json(man)
        atomic_write_many(d, {"knowledge.jsonl": knowledge_text,
                              "manifest.json": manifest_json}, base=BASE)
        h = sha256_text(manifest_json)
        # readback verify
        lines = kpath.read_text(encoding="utf-8").strip().splitlines()
        last = json.loads(lines[-1])
        if last.get("knowledge_id") != unit.get("knowledge_id"):
            raise RuntimeError("knowledge readback verify failed")
        return {"ok": True, "revision": man["revision"], "manifest_hash": h,
                "knowledge_id": unit.get("knowledge_id"), "zone": unit["zone"]}

def cmd_commit(args):
    unit = load_json(args.unit)
    # B-01: an externally submitted unit enters only as an unverified
    # CANDIDATE — a privileged zone or validation status is refused
    # outright, never silently kept. (The private trusted adapter path
    # inside run_step is unchanged: adapters commit what they earned.)
    if not isinstance(unit, dict) or unit.get("zone", "CANDIDATE") != "CANDIDATE":
        print(json.dumps({"ok": False,
                          "error": "commit refused: externally submitted units must be "
                                   "plain objects with zone CANDIDATE (or no zone); privileged "
                                   "status is earned by local evidence, not claimed on input"},
                         ensure_ascii=False))
        return 2
    unit = dict(unit, epistemic_status="UNVERIFIED",
                validation_status="NOT_TESTED", verification_kind="UNKNOWN")
    res = commit_knowledge(args.domain, unit, expected_revision=args.expected_revision)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 2

def cmd_knowledge(args):
    _, _, kpath = domain_paths(args.domain)
    units = []
    if kpath.exists():
        for ln in kpath.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                u = json.loads(ln)
                if args.zone is None or u.get("zone") == args.zone:
                    units.append(u)
    print(json.dumps({"domain": args.domain, "count": len(units), "units": units},
                     ensure_ascii=False, indent=2))
    return 0

# ---------------------------------------------------------------- learn loop
_RUN_LEAVES = ("contract.json", "ledger.json", "checkpoint.json",
               "lease.json", ".lock", "cancelled", "events.jsonl")


def _holdout_file(domain_id, set_id):
    """Managed-path-checked <HOLDOUT>/<domain>/<set>.json — a caller's
    domain/set id can never resolve outside the sealed bank."""
    return workspace_path(HOLDOUT, identifier(domain_id, "domain id"),
                          identifier(set_id, "holdout set id") + ".json")


def _run_dir(run_id):
    d = workspace_path(RUNS, identifier(run_id, "run id"))
    if not d.exists():
        raise SystemExit(f"run not found: {run_id}")
    # The fixed run leaves are validated too (existing or not): a
    # symlinked leaf inside a run dir is refused, never read through.
    for name in _RUN_LEAVES:
        workspace_path(d, name)
    return d

def _load_run(run_id):
    d = _run_dir(run_id)
    return d, load_json(d / "contract.json"), load_json(d / "ledger.json"), load_json(d / "checkpoint.json")

def _save_ledger(run_dir, ledger):
    atomic_write(Path(run_dir) / "ledger.json", ledger)

def _save_checkpoint(run_dir, ckpt):
    ckpt["updated_at"] = now_iso()
    atomic_write(Path(run_dir) / "checkpoint.json", ckpt)

def _read_regular_text_if_exists(path):
    path = Path(path)
    if not path.exists():
        return ""
    with _io._parent(path, base=BASE) as (fd, leaf):
        return _io._read_regular(fd, leaf).decode("utf-8")

def _save_run_txn(run_dir, *, ledger=None, ckpt=None, events=None, extra=None):
    """Commit run-level multi-file state atomically via domain_txn's
    journal (<run_dir>/.txn.json). Must be called inside
    domain_txn(run_dir, base=BASE)."""
    run_dir = Path(run_dir)
    entries = {}
    if ledger is not None:
        entries["ledger.json"] = json.dumps(ledger, ensure_ascii=False, indent=2, sort_keys=True)
    if ckpt is not None:
        ckpt["updated_at"] = now_iso()
        entries["checkpoint.json"] = json.dumps(ckpt, ensure_ascii=False, indent=2, sort_keys=True)
    if events:
        existing_ev = _read_regular_text_if_exists(run_dir / "events.jsonl")
        new_lines = []
        for ev_name, ev_kw in events:
            rec = {"ts": now_iso(), "event": ev_name}
            rec.update(ev_kw)
            new_lines.append(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
        entries["events.jsonl"] = existing_ev + "".join(new_lines)
    if extra:
        entries.update(extra)
    if entries:
        atomic_write_many(run_dir, entries, base=BASE)

def _budget_exhausted(ledger, ckpt):
    lim = ledger["limits"]
    if lim.get("max_steps") is not None and ledger["used"]["steps"] >= lim["max_steps"]:
        return "BUDGET_EXHAUSTED:max_steps"
    if lim.get("wall_time_limit_s") is not None and ckpt.get("started_at"):
        start = datetime.fromisoformat(ckpt["started_at"])
        if (datetime.now(UTC) - start).total_seconds() > lim["wall_time_limit_s"]:
            return "BUDGET_EXHAUSTED:wall_time"
    return None

def _load_adapter(domain_id):
    """Load the domain adapter via the core registry (R5). The core never
    imports a concrete adapter; unknown domains fall back to
    generic_research (see core/domain.py)."""
    return domain_api.load_adapter(domain_id)

def _record_counterexample(domain_id, knowledge_id, note):
    """R4 (task 1.5): a failed practice marks the claim it tested. Appends
    to the unit's counterexamples; a VALIDATED unit is flagged contested.
    Returns (found, contested). No-op when the unit does not exist yet."""
    _, _, kpath = domain_paths(domain_id)
    if not kpath.exists():
        return False, False
    d, _, _ = domain_paths(domain_id)
    with domain_txn(d, base=BASE):
        units = [json.loads(ln) for ln in kpath.read_text(encoding="utf-8").splitlines() if ln.strip()]
        found, contested = immunity.record_counterexample(units, knowledge_id, note)
        if found:
            atomic_write_text(kpath, "\n".join(json.dumps(u, ensure_ascii=False) for u in units) + "\n", base=BASE)
    return found, contested

def _link_passed_test_to_base(domain_id, item, result):
    """R8-B (item 1): chain a PASSED practice step's bound test back to
    the original unit it tested. The step's item knowledge_id IS the
    original unit's id (a practice step tests an already-recorded
    claim); the adapter's knowledge_unit may have been namespaced to
    k-x::<task> on commit, but the step reference is never renamed.
    Appends "practice:<item knowledge_id>" to the original's test_ids
    (deduped — a re-presented step links once), sets validation_status
    TESTED, and copies the bound tests re-keyed to the original id
    (deduped by content). Returns {"linked": bool, ...}. This writes
    the domain file (atomic replace + manifest revision bump) under the
    domain lock. It never changes the original's zone: linking is not
    promoting (core/evidence.py R1/R3). A failure here never fails the
    step itself — the caller records the note and the step's PASS
    stands on its own test-evidence row."""
    base_kid = item.get("knowledge_id")
    committed_id = result.get("knowledge_id_namespaced") or \
        (result.get("knowledge_unit") or {}).get("knowledge_id")
    d, _, kpath = domain_paths(domain_id)
    if not kpath.exists():
        return {"linked": False, "reason": f"domain file missing for {domain_id}"}
    for path in (d / "manifest.json", kpath, d / ".txn.json"):
        check_write_target(path, base=BASE)
    with domain_txn(d, base=BASE):
        units = [json.loads(ln) for ln in kpath.read_text(encoding="utf-8").splitlines() if ln.strip()]
        base = next((u for u in units if u.get("knowledge_id") == base_kid), None)
        if base is None:
            return {"linked": False,
                    "reason": f"no base unit {base_kid!r} in domain {domain_id} "
                              f"(practice tested a fresh id; its own row "
                              f"already carries the test_ids)"}
        if base_kid == committed_id:
            return {"linked": False,
                    "reason": "practice unit is the base unit; test_ids "
                              "already on the row"}
        tid = f"practice:{base_kid}"
        if tid in (base.get("test_ids") or []):
            return {"linked": False, "reason": "already linked",
                    "test_id": tid}
        base.setdefault("test_ids", []).append(tid)
        base["validation_status"] = "TESTED"
        base["updated_at"] = now_iso()
        copied = 0
        new_tests = (result.get("knowledge_unit") or {}).get("tests") or []
        def _norm(t):
            return {k: v for k, v in (t or {}).items() if k != "knowledge_id"}
        existing_norm = [_norm(t) for t in (base.get("tests") or [])]
        for t in new_tests:
            nt = dict(t or {})
            nt["knowledge_id"] = base_kid
            if _norm(nt) not in existing_norm:
                base.setdefault("tests", []).append(nt)
                existing_norm.append(_norm(nt))
                copied += 1
        man = load_manifest(domain_id)
        rev = domain_api.next_revision(man, units)
        man["revision"] = rev
        man["version"] = rev
        man["updated_at"] = now_iso()
        atomic_write_many(d, {"knowledge.jsonl": _units_jsonl(units),
                              "manifest.json": _manifest_json(man)},
                          base=BASE)
        return {"linked": True, "test_id": tid, "base_id": base_kid,
                "tests_copied": copied, "revision": man["revision"]}

def cmd_step(args):
    """Advance ONE loop step from the last verified checkpoint.
    Step kinds come from the run queue: seed_claim | practice | review | gap.
    Practice steps run the domain adapter's objective check; a pass promotes
    the linked knowledge unit CANDIDATE -> VALIDATED (test evidence recorded).
    A failed practice step records a negative result and queues remediation
    with a changed method (never a blind retry of the identical step)."""
    run_dir = _run_dir(args.run)
    with domain_txn(run_dir, base=BASE):
        return _cmd_step_locked(args, run_dir)

def _cmd_step_locked(args, run_dir):
    run_dir, contract, ledger, ckpt = _load_run(args.run)
    # crash recovery FIRST: before any queue-empty or terminated check, or a
    # mid-step crash would look like an empty queue and lose the item.
    # crash recovery: a step interrupted mid-run leaves in_progress set.
    # The item was popped on disk, so re-queue it; nothing is lost.
    if ckpt.get("in_progress"):
        ip = ckpt.pop("in_progress")
        ckpt["queue"].append(ip["item"])
        _save_run_txn(run_dir, ckpt=ckpt,
                      events=[("recovered", {"reason": "in-progress step from interrupted run re-queued",
                                             "step": ip.get("step")})])
    # RC1-D: a PAUSED run (SEGMENT_END) resumes through the same path
    # as a resumable TERMINATED run. A direct step on a paused run is a
    # manual resume: it clears the pause and runs the next queued item.
    if ckpt.get("state") in ("TERMINATED", "PAUSED"):
        # queue-dry termination is not final: new work arrived, resume.
        # Budget-exhausted and cancelled terminations stay terminal.
        # R7: SEGMENT_END is a paused state, resumable like QUEUE_EMPTY /
        # GOAL_UNCOVERED; resuming consumes the one-shot segment marker.
        if ckpt.get("stop_reason") in ("QUEUE_EMPTY", "GOAL_UNCOVERED", "SEGMENT_END") and ckpt.get("queue"):
            _prev_reason = ckpt.get("stop_reason")
            ckpt["state"] = "ACTIVE"; ckpt["stop_reason"] = None
            ckpt.pop("segment_end", None)
            ckpt["resumed_after_queue_empty"] = ckpt.get("resumed_after_queue_empty", 0) + 1
            _save_run_txn(run_dir, ckpt=ckpt,
                          events=[("resumed", {"reason": ("segment resumed after SEGMENT_END pause"
                                                          if _prev_reason == "SEGMENT_END"
                                                          else "queue refilled after QUEUE_EMPTY")})])
        else:
            _label = "paused" if ckpt.get("state") == "PAUSED" else "terminated"
            print(json.dumps({"ok": False, "error": f"run {_label}: {ckpt.get('stop_reason')}"}, ensure_ascii=False))
            return 2
    if (run_dir / "cancelled").exists():
        ckpt["state"] = "TERMINATED"; ckpt["stop_reason"] = "CANCELLED"
        _save_checkpoint(run_dir, ckpt)
        print(json.dumps({"ok": False, "error": "run cancelled; no new steps started"}, ensure_ascii=False))
        return 2
    if ckpt.get("state") == "READY":
        ckpt["state"] = "ACTIVE"; ckpt["started_at"] = now_iso()
    exhausted = _budget_exhausted(ledger, ckpt)
    if exhausted:
        ckpt["state"] = "TERMINATED"; ckpt["stop_reason"] = exhausted
        _save_run_txn(run_dir, ckpt=ckpt, events=[("terminated", {"reason": exhausted})])
        print(json.dumps({"ok": False, "stop_reason": exhausted}, ensure_ascii=False))
        return 3
    if ledger["limits"] != {"wall_time_limit_s": contract.get("wall_time_limit_s"),
                            "max_steps": contract.get("max_steps"),
                            "cost_limit_usd": contract.get("cost_limit")}:
        print(json.dumps({"ok": False, "error": "LIMITS_TAMPERED: ledger limits differ from the frozen contract; refusing to step"}, ensure_ascii=False))
        return 2
    if not ckpt.get("queue"):
        ckpt["state"] = "TERMINATED"; ckpt["stop_reason"] = "QUEUE_EMPTY"
        _save_checkpoint(run_dir, ckpt)
        print(json.dumps({"ok": True, "stop_reason": "QUEUE_EMPTY", "step_index": ckpt["step_index"]}, ensure_ascii=False))
        return 0
    # R4 cost gate (task 3.5): peek at the next item BEFORE running it. A
    # potentially-charged operation with no cost budget in the frozen contract
    # is refused, the item is dropped (not executed, not re-queued), the run
    # continues with the next item. UNKNOWN cost is never treated as free.
    _best = min(range(len(ckpt["queue"])),
                key=lambda i: (ckpt["queue"][i].get("priority", 5), i))
    _peek = ckpt["queue"][_best]
    _cost_class = _peek.get("cost_class") or ("model-call" if _peek.get("kind") == "model-call" else "free")
    # R5: a model-call routed to the LOCAL table model makes no metered call
    # (its complete() returns cost_usd_known 0.0), so the cost class is free
    # for that contract selection. Any other model-call keeps the gate.
    if _peek.get("kind") == "model-call" and contract.get("model_adapter") == "local-table":
        _cost_class = "free"
    _gate_ok, _gate_reason = immunity.check_cost_gate(contract, _cost_class)
    if not _gate_ok:
        dropped = ckpt["queue"].pop(_best)
        ckpt["completed_steps"].append({"step": ckpt["step_index"] + 1, "item": dropped,
                                        "result": {"outcome": "COST_GATE_REFUSED",
                                                   "summary": _gate_reason},
                                        "at": now_iso(), "executor_s": 0.0})
        ckpt["step_index"] += 1
        ledger["used"]["steps"] += 1
        _save_run_txn(run_dir, ledger=ledger, ckpt=ckpt,
                      events=[("cost_gate_refused", {"kind": dropped.get("kind"),
                                                     "cost_class": _cost_class,
                                                     "reason": _gate_reason})])
        print(json.dumps({"ok": True, "run": args.run, "step": ckpt["step_index"],
                          "item": dropped,
                          "result": {"outcome": "COST_GATE_REFUSED", "summary": _gate_reason},
                          "queue_remaining": len(ckpt["queue"])}, ensure_ascii=False, indent=2))
        return 0
    # lease: refuse to step if another LIVE lease holds the run. A lease whose
    # pid is dead is stale (crashed step) and must not block recovery.
    lease_path = run_dir / "lease.json"
    if lease_path.exists():
        try:
            lease = load_json(lease_path)
            if lease.get("expires_at") and lease["expires_at"] > now_iso() and lease.get("pid") != os.getpid():
                alive = True
                try:
                    os.kill(lease["pid"], 0)
                except (ProcessLookupError, PermissionError):
                    alive = False
                except Exception:
                    alive = True
                if alive:
                    print(json.dumps({"ok": False, "error": "lease held by another live step", "lease": lease}, ensure_ascii=False))
                    return 2
                safe_unlink(lease_path, base=BASE)
                log_event(run_dir, "recovered", reason="stale lease from dead pid removed",
                          pid=lease.get("pid"))
        except Exception:
            pass
    lease = {"run_id": args.run, "pid": os.getpid(), "acquired_at": now_iso(),
             "expires_at": datetime.now(UTC).timestamp() + 600}
    lease["expires_at"] = datetime.fromtimestamp(lease["expires_at"], UTC).isoformat(timespec="seconds")
    atomic_write(lease_path, lease)
    import time as _time
    _step_t0 = _time.perf_counter()
    try:
        with domain_txn(run_dir, base=BASE):
            run_dir, contract, ledger, ckpt = _load_run(args.run)
            if ckpt.get("state") == "READY":
                ckpt["state"] = "ACTIVE"; ckpt["started_at"] = now_iso()
            # dynamic queue: lowest priority number first, FIFO within a priority
            best = min(range(len(ckpt["queue"])),
                       key=lambda i: (ckpt["queue"][i].get("priority", 5), i))
            item = ckpt["queue"].pop(best)
            step_no = ckpt["step_index"] + 1
            # crash marker: persisted BEFORE the adapter runs, so an interrupt
            # (SIGKILL, VM replacement) is detectable and the item recoverable.
            ckpt["in_progress"] = {"step": step_no, "item": item, "started_at": now_iso()}
            _save_checkpoint(run_dir, ckpt)
            # R4 TEST_ONLY slow step (task 3.1): a real, slow, killable step
            # for interrupt-recovery tests. Only runs when the item carries
            # the explicit _test_only flag; production items never match.
            _exec_t0 = _time.perf_counter()
            if item.get("kind") == "sleep_test" and item.get("_test_only") is True:
                import time as _st
                _st.sleep(float(item.get("sleep_s", 5)))
                result = {"outcome": "RECORDED",
                          "summary": "TEST_ONLY slow step completed",
                          "knowledge_unit": {
                              "knowledge_id": item.get("knowledge_id", "k-test-slow"),
                              "claim": item.get("claim", "TEST_ONLY slow step claim"),
                              "mechanism": "test-only slow step",
                              "evidence_ids": [], "locator": "test",
                              "applicability": "test only", "prerequisites": [],
                              "counterexamples": [], "conflicts": [],
                              "source_lineage": [], "test_ids": [],
                              "epistemic_status": "UNVERIFIED",
                              "validation_status": "NOT_TESTED",
                              "claim_type": "FACT"}}
                exec_s = round(_time.perf_counter() - _exec_t0, 6)
            elif item.get("kind") == "model-call":
                # R5: model calls go through the model-adapter interface
                # (core/model_adapter.py). The driver adapter defers (the
                # driving Muse turn is the model; the executor never fakes
                # an answer); the local-table adapter answers table lookups
                # deterministically and free. No model name is hard-coded.
                _madapter = model_api.select_model_adapter(
                    contract, _load_adapter(contract["domain_id"]),
                    ckpt.get("model_label"))
                _mres = _madapter.complete(item.get("request") or {})
                result = {"outcome": "RECORDED",
                          "summary": (f"model-call via { _mres['model']}: "
                                      f"{_mres['status']} — {_mres['note']}"[:300]),
                          "model_adapter": _mres["model"],
                          "model_status": _mres["status"],
                          "model_answer": _mres.get("answer"),
                          "model_cost_usd_known": _mres.get("cost_usd_known")}
                exec_s = round(_time.perf_counter() - _exec_t0, 6)
            else:
                adapter = _load_adapter(contract["domain_id"])
                try:
                    result = adapter.run_step(item, contract, run_dir)
                except Exception as e:
                    result = {"outcome": "TOOL_ERROR", "summary": f"adapter raised: {e}"[:300]}
                exec_s = round(_time.perf_counter() - _exec_t0, 6)
            ckpt["step_index"] = step_no
            ckpt["in_progress"] = None
            ckpt["completed_steps"].append({"step": step_no, "item": item,
                                            "result": result, "at": now_iso(),
                                            "executor_s": exec_s})
            if result.get("outcome") == "TOOL_ERROR":
                ckpt["tool_failures"] = ckpt.get("tool_failures", 0) + 1
                ckpt["tool_failures_consecutive"] = ckpt.get("tool_failures_consecutive", 0) + 1
            else:
                ckpt["tool_failures_consecutive"] = 0
            if result.get("knowledge_unit"):
                # R4 scope guard (task 3.2): a unit claiming another domain is
                # refused, never silently rewritten into this domain.
                _ku = result["knowledge_unit"]
                if _ku.get("domain_id") not in (None, contract["domain_id"]):
                    result["commit_refused"] = (f"scope refused: unit claims domain "
                                                f"{_ku.get('domain_id')!r}, contract domain is "
                                                f"{contract['domain_id']!r}")
                    log_event(run_dir, "commit_refused", reason=result["commit_refused"],
                              knowledge_id=_ku.get("knowledge_id"))
                else:
                    # R5 (task 4b): a practice step TESTS an already-recorded
                    # claim; it must not reuse the claim's id — the commit
                    # would judge it a duplicate and the tested, VALIDATED
                    # version would never land (R4 harp run: 3 fact_check
                    # PASSes lost). Namespace by step type when the id is
                    # taken by a different record. The step reference
                    # (test_ids "practice:<item id>") is NOT renamed, so
                    # audit/promote keep resolving the passed step.
                    if item.get("kind") == "practice":
                        _, _rows = _load_domain_units(contract["domain_id"])
                        _existing_ids = [u.get("knowledge_id") for u in _rows]
                        _existing = next((u for u in _rows
                                          if u.get("knowledge_id") == _ku.get("knowledge_id")), None)
                        _nid, _ns, _why = naming_api.resolve_commit_id(
                            _existing_ids, _existing, _ku,
                            item.get("kind"), item.get("task_type"),
                            existing_by_id={u.get("knowledge_id"): u for u in _rows})
                        if _ns:
                            _ku["knowledge_id"] = _nid
                            _ku["derived_from"] = item.get("knowledge_id")
                            _ku["source_step"] = item.get("task_type") or item.get("kind")
                            for _t in (_ku.get("tests") or []):
                                if _t.get("knowledge_id") == item.get("knowledge_id"):
                                    _t["knowledge_id"] = _nid
                            result["knowledge_id_namespaced"] = _nid
                            log_event(run_dir, "knowledge_id_namespaced",
                                      base_id=item.get("knowledge_id"), new_id=_nid, reason=_why)
                    res = commit_knowledge(contract["domain_id"], _ku)
                    if res.get("ok") and not res.get("duplicate"):
                        ckpt["knowledge_committed"].append(res["knowledge_id"])
                    elif res.get("ok") and res.get("duplicate"):
                        # R5 (task 4a): a duplicate commit adds NO unit, so
                        # it must not enter knowledge_committed — the
                        # run-loop ledger counts distinct new units from
                        # this list (R4 harp run counted 9, real was 6).
                        result["commit_duplicate"] = True
                        log_event(run_dir, "commit_duplicate",
                                  knowledge_id=res.get("knowledge_id"))
                    else:
                        result["commit_refused"] = res.get("error")
                        log_event(run_dir, "commit_refused", reason=res.get("error"),
                                  knowledge_id=_ku.get("knowledge_id"))
            # R8-B (item 1): link a passed practice step back to the
            # original CANDIDATE unit it tested. Before this, a PASS
            # landed only as a separate VALIDATED test-evidence row
            # (k-x::fact-check) while the original kept test_ids [],
            # so "record CANDIDATE -> fact_check -> promote" could
            # never complete. The link-back appends
            # "practice:<step id>" (and the bound test, re-keyed) to
            # the original — LINKING IS NOT PROMOTING (core/evidence.py
            # rules R1/R3): the original stays CANDIDATE until an
            # explicit promote passes the full admission gate.
            if (result.get("outcome") == "PASS"
                    and item.get("kind") == "practice"
                    and item.get("knowledge_id")):
                _link = _link_passed_test_to_base(
                    contract["domain_id"], item, result)
                if _link.get("linked"):
                    result["test_linked_to_base"] = _link
                    log_event(run_dir, "test_linked_to_base",
                              knowledge_id=item.get("knowledge_id"),
                              test_id=_link.get("test_id"),
                              tests_copied=_link.get("tests_copied", 0))
                elif _link.get("reason"):
                    result["test_link_note"] = _link.get("reason")
            # R4 counterexample marking (task 1.5): a failed practice marks the
            # claim it tested; a VALIDATED unit is flagged contested.
            if result.get("outcome") == "FAIL" and item.get("knowledge_id"):
                _found, _contested = _record_counterexample(
                    contract["domain_id"], item["knowledge_id"],
                    f"practice failed: {item.get('task_type') or item.get('kind')}: "
                    f"{str(result.get('summary', ''))[:160]}")
                if _found:
                    log_event(run_dir, "counterexample_recorded",
                              knowledge_id=item["knowledge_id"], contested=_contested)
            if result.get("follow_up"):
                ckpt["queue"].append(result["follow_up"])
            ledger["used"]["steps"] += 1
            ledger["used"]["calls"] += 1
            ledger["used"]["executor_s"] = round(ledger["used"].get("executor_s", 0.0) + exec_s, 6)
            if ckpt.get("started_at"):
                start = datetime.fromisoformat(ckpt["started_at"])
                ledger["used"]["wall_s"] = round((datetime.now(UTC) - start).total_seconds(), 1)
            _save_run_txn(run_dir, ledger=ledger, ckpt=ckpt,
                          events=[("step", {"step": step_no, "kind": item.get("kind"),
                                            "outcome": result.get("outcome"), "executor_s": exec_s,
                                            "detail": str(result.get("summary", ""))[:300]})])
    except Exception as e:
        # an error outside the adapter call (commit, checkpoint write) is a
        # run-level failure, not a step failure: record it and stop cleanly.
        try:
            _run_dir, _c, _l, _ck = _load_run(args.run)
            _ck["fatal_error"] = f"{type(e).__name__}: {e}"[:300]
            _save_run_txn(_run_dir, ckpt=_ck,
                          events=[("fatal", {"error": _ck["fatal_error"]})])
        except Exception:
            pass
        print(json.dumps({"ok": False, "error": f"step fatal: {e}"[:300]}, ensure_ascii=False))
        return 4
    finally:
        try:
            safe_unlink(lease_path, base=BASE)
        except FileNotFoundError:
            pass
    print(json.dumps({"ok": True, "run": args.run, "step": step_no,
                      "item": item, "result": result,
                      "queue_remaining": len(ckpt["queue"])}, ensure_ascii=False, indent=2))
    return 0

def _item_signature(item):
    # R5: the model-call request is part of the identity — two model calls
    # with different requests are different items (without this, the second
    # call in a run was refused as a duplicate of the first).
    keys = (item.get("kind"), item.get("task_type"), item.get("knowledge_id"),
            item.get("claim"), item.get("topic"), item.get("gap"),
            item.get("request"))
    return sha256_text(json.dumps(keys, ensure_ascii=False, sort_keys=True))

def cmd_enqueue(args):
    run_dir = _run_dir(args.run)
    item = load_json(args.item)
    item.setdefault("priority", args.priority)
    item.setdefault("source", args.source)
    sig = _item_signature(item)
    with domain_txn(run_dir, base=BASE):
        run_dir, contract, ledger, ckpt = _load_run(args.run)
        seen = {_item_signature(i) for i in ckpt.get("queue", [])}
        # A failed step is not "done": its item may be re-queued after a fix
        # (e.g. an adapter bug). Only successfully completed items block re-queue.
        seen |= {_item_signature(s.get("item", {})) for s in ckpt.get("completed_steps", [])
                 if s.get("result", {}).get("outcome") in ("PASS", "RECORDED")}
        if sig in seen:
            print(json.dumps({"ok": False, "error": "duplicate queue item (same kind/task/claim already queued or done)", "signature": sig[:12]}, ensure_ascii=False))
            return 2
        ckpt.setdefault("queue", []).append(item)
        _save_run_txn(run_dir, ckpt=ckpt,
                      events=[("enqueue", {"kind": item.get("kind"), "priority": item["priority"], "source": item.get("source")})])
        print(json.dumps({"ok": True, "queue_len": len(ckpt["queue"]), "item": item}, ensure_ascii=False))
        return 0

def cmd_cancel(args):
    run_dir = _run_dir(args.run)
    with domain_txn(run_dir, base=BASE):
        _, _, _, ckpt = _load_run(args.run)
        ckpt["state"] = "TERMINATED"; ckpt["stop_reason"] = "CANCELLED"
        _save_run_txn(run_dir, ckpt=ckpt,
                      events=[("cancelled", {"reason": args.reason or "user cancel"})],
                      extra={"cancelled": json.dumps({"at": now_iso(), "reason": args.reason or "user cancel"}, ensure_ascii=False)})
    print(json.dumps({"ok": True, "run": args.run, "state": "TERMINATED",
                      "note": "no new steps will start; late results are quarantined, not published"}, ensure_ascii=False))
    return 0

def cmd_status(args):
    run_dir, contract, ledger, ckpt = _load_run(args.run)
    events = []
    ev = run_dir / "events.jsonl"
    if ev.exists():
        events = [json.loads(l) for l in ev.read_text(encoding="utf-8").splitlines() if l.strip()][-10:]
    print(json.dumps({"run": args.run, "state": ckpt.get("state"),
                      "stop_reason": ckpt.get("stop_reason"),
                      "segment": ckpt.get("segment", 1),
                      "segment_history": ckpt.get("segment_history", []),
                      "step_index": ckpt.get("step_index"),
                      "queue_remaining": len(ckpt.get("queue", [])),
                      "knowledge_committed": ckpt.get("knowledge_committed"),
                      "ledger": ledger, "recent_events": events}, ensure_ascii=False, indent=2))
    return 0


# ---------------------------------------------------------------- recursive expansion
def _validated_ids(domain_id):
    _, _, kpath = domain_paths(domain_id)
    ids = set()
    if kpath.exists():
        for ln in kpath.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                u = json.loads(ln)
                if u.get("zone") == "VALIDATED":
                    ids.add(u.get("knowledge_id"))
    return ids

def cmd_expand(args):
    """Derive follow-up tasks from gaps, failures, prerequisites and eval
    results. Never raises any budget limit: items beyond the remaining step
    budget are DEFERRED_BUDGET, not queued. Dedup by signature.
    R4 (task 2.1): expansion is scoped to THIS run's contract. Gaps from
    this run's own steps/evals are in scope. Domain-wide prerequisites of
    CANDIDATE units are in scope only when the unit was committed by this
    run or its evidence seeds are in the contract's seed_ids; everything
    else goes to runs/<run-id>/backlog.md and NEVER silently enters the
    queue (the R3 leak: an unrelated old prereq study entered the run)."""
    run_dir = _run_dir(args.run)
    with domain_txn(run_dir, base=BASE):
        return _cmd_expand_locked(args, run_dir)

def _cmd_expand_locked(args, run_dir):
    run_dir, contract, ledger, ckpt = _load_run(args.run)
    domain = contract["domain_id"]
    generated, queued, deferred, skipped = [], [], [], []
    backlog = []
    remaining = None
    if ledger["limits"].get("max_steps") is not None:
        remaining = ledger["limits"]["max_steps"] - ledger["used"]["steps"]
    def offer(item):
        sig = _item_signature(item)
        seen = {_item_signature(i) for i in ckpt.get("queue", [])}
        seen |= {_item_signature(s.get("item", {})) for s in ckpt.get("completed_steps", [])}
        if sig in seen:
            skipped.append(sig[:12]); return
        generated.append(item)
        if remaining is not None and len(queued) >= remaining:
            deferred.append(item)
        else:
            item.setdefault("priority", 5)
            ckpt.setdefault("queue", []).append(item)
            queued.append(item)
    # 1. open gaps -> research items (read a named local seed; no invented source)
    # R5: the seed comes from the contract, else the adapter's default_seed_id()
    # hook. The core no longer hard-codes any domain's seed.
    _adapter = _load_adapter(domain)
    _fallback_seed = domain_api.default_seed_id(contract, _adapter)
    for st in ckpt.get("completed_steps", []):
        it = st.get("item", {})
        if it.get("kind") == "gap":
            offer({"kind": "research", "topic": it.get("gap", "")[:200],
                   "seed_id": _fallback_seed or "",
                   "knowledge_id": "k-research-" + sha256_text(it.get("gap", ""))[:8],
                   "priority": 4, "source": "gap"})
    # 2. failed practice without a later PASS -> review (never a blind retry)
    failed = {}
    for st in ckpt.get("completed_steps", []):
        it, res = st.get("item", {}), st.get("result", {})
        kid = it.get("knowledge_id")
        if res.get("outcome") == "FAIL" and kid:
            failed[kid] = it
        if res.get("outcome") == "PASS" and kid:
            failed.pop(kid, None)
    for kid, it in failed.items():
        offer({"kind": "review", "note": f"unresolved failure for {kid}: {it.get('task_type')} — change method or narrow scope, do not repeat",
               "knowledge_id": "k-review-" + kid, "priority": 3, "source": "failure"})
    # 3. eval GAP notes -> targeted practice with fresh unseen values
    for ev in sorted(run_dir.glob("eval-*.json")):
        data = load_json(ev)
        if data.get("mode", "C") != "C":
            continue
        for pi in data.get("per_item", []):
            if "GAP" in pi.get("note", ""):
                offer({"kind": "gap", "gap": f"eval gap {pi['id']}: {pi['note'][:160]}",
                       "priority": 4, "source": "eval"})
    # 4. prerequisites of CANDIDATE units not covered by any VALIDATED unit
    # R4 scope: only units in this run's contract scope. Out-of-scope
    # prerequisites go to backlog.md, never into this run's queue.
    _, _, kpath = domain_paths(domain)
    if kpath.exists():
        covered = _validated_ids(domain)
        committed_here = set(ckpt.get("knowledge_committed", []))
        contract_seeds = set(contract.get("seed_ids", []) or [])
        for ln in kpath.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            u = json.loads(ln)
            if u.get("zone") != "CANDIDATE":
                continue
            for pre in u.get("prerequisites", []):
                if pre in covered:
                    continue
                item = {"kind": "research", "topic": pre,
                        "seed_id": _fallback_seed or "",
                        "knowledge_id": "k-prereq-" + sha256_text(pre)[:8],
                        "priority": 4, "source": "prereq"}
                unit_seeds = set(u.get("evidence_ids", []) or []) | set(u.get("source_lineage", []) or [])
                in_scope = (u.get("knowledge_id") in committed_here
                            or bool(unit_seeds & contract_seeds))
                if in_scope:
                    offer(item)
                else:
                    backlog.append({"topic": pre, "unit": u.get("knowledge_id"),
                                    "reason": "out of this run's contract scope "
                                              "(unit not committed here; its seeds are not in contract seed_ids)"})
    if backlog:
        blines = ["# Backlog — out-of-scope gaps found by expand (NOT queued)",
                  "",
                  f"Run: {args.run} | contract: {contract.get('contract_id')} | at: {now_iso()}",
                  "",
                  "These gaps belong to the domain, not to this run's contract. "
                  "They are recorded here so they are not silently dropped — and not silently queued.",
                  ""]
        for b in backlog:
            blines.append(f"- [{b['unit']}] {b['topic']} — {b['reason']}")
        blines.append("")
        extra = {"backlog.md": "\n".join(blines)}
    else:
        extra = None
    # RC1-D: expansion that queues work also resumes a PAUSED run
    # (same resumable-state rule as QUEUE_EMPTY / GOAL_UNCOVERED).
    evs = []
    if queued and ckpt.get("state") in ("TERMINATED", "PAUSED"):
        ckpt["state"] = "ACTIVE"
        ckpt["stop_reason"] = None
        ckpt["resumed_by_expansion"] = ckpt.get("resumed_by_expansion", 0) + 1
        evs.append(("resumed", {"reason": "expansion queued new items"}))
    if not generated:
        ckpt["low_yield_streak"] = ckpt.get("low_yield_streak", 0) + 1
    else:
        ckpt["low_yield_streak"] = 0
    evs.append(("expand", {"generated": len(generated), "queued": len(queued),
                           "deferred_budget": len(deferred), "skipped_duplicate": len(skipped)}))
    _save_run_txn(run_dir, ckpt=ckpt, events=evs, extra=extra)
    print(json.dumps({"ok": True, "run": args.run, "generated": len(generated),
                      "queued": len(queued), "deferred_budget": len(deferred),
                      "skipped_duplicate": len(skipped),
                      "backlog_out_of_scope": len(backlog),
                      "low_yield_streak": ckpt.get("low_yield_streak", 0),
                      "items": generated}, ensure_ascii=False, indent=2))
    return 0

# ---------------------------------------------------------------- model-driven decisions (R6, group A)
def _apply_proposal(run_dir, contract, ledger, ckpt, tasks, round_no,
                    source, proposal_path=None):
    """Enqueue validated proposal tasks (dedup by signature, like expand).
    Resumes a GOAL_UNCOVERED / QUEUE_EMPTY terminated run when work
    arrives. Returns {enqueued, rejected_duplicate, items}."""
    run_dir = Path(run_dir)
    with domain_txn(run_dir, base=BASE):
        ckpt = load_json(run_dir / "checkpoint.json")
        enqueued, rejected = [], []
        seen = {_item_signature(i) for i in ckpt.get("queue", [])}
        seen |= {_item_signature(s.get("item", {})) for s in ckpt.get("completed_steps", [])
                 if s.get("result", {}).get("outcome") in ("PASS", "RECORDED")}
        for item in tasks:
            item = dict(item)
            item.setdefault("priority", 4)
            sig = _item_signature(item)
            if sig in seen:
                rejected.append(item.get("knowledge_id") or item.get("topic") or str(sig)[:12])
                continue
            seen.add(sig)
            ckpt.setdefault("queue", []).append(item)
            enqueued.append(item)
        # RC1-D: a proposal that enqueues work also resumes a PAUSED run.
        evs = []
        if enqueued and ckpt.get("state") in ("TERMINATED", "PAUSED") and ckpt.get("stop_reason") in ("QUEUE_EMPTY", "GOAL_UNCOVERED", "SEGMENT_END"):
            ckpt["state"] = "ACTIVE"
            ckpt["stop_reason"] = None
            ckpt["resumed_by_proposal"] = ckpt.get("resumed_by_proposal", 0) + 1
            evs.append(("resumed", {"reason": "model proposal queued new items"}))
        evs.append(("proposal_applied", {"round": round_no, "source": source,
                                         "enqueued": len(enqueued), "rejected_duplicate": len(rejected)}))
        _save_run_txn(run_dir, ckpt=ckpt, events=evs)
    return {"enqueued": len(enqueued), "rejected_duplicate": len(rejected),
            "items": enqueued}


def _next_decision_round(run_dir):
    """Next decision round number = existing decision requests + 1."""
    d = Path(run_dir) / "decision-requests"
    if not d.exists():
        return 1
    return len(list(d.glob("round-*.json"))) + 1


def cmd_decision_request(args):
    """Write the per-round decision request the driving model answers
    (checkpoint summary, goal coverage, gaps, failures, conflicts,
    resources). No sealed/holdout content is ever included."""
    run_dir = _run_dir(args.run)
    with domain_txn(run_dir, base=BASE):
        run_dir, contract, ledger, ckpt = _load_run(args.run)
        round_no = args.round if args.round else _next_decision_round(run_dir)
        domain_dir, _, _ = domain_paths(contract["domain_id"])
        req = decision_api.build_decision_request(
            run_dir, contract, ledger, ckpt, domain_dir, round_no)
        out_dir = Path(run_dir) / "decision-requests"
        safe_mkdir(out_dir, base=BASE)
        out_path = out_dir / f"round-{round_no}.json"
        atomic_write(out_path, req)
        log_event(run_dir, "decision_request", round=round_no,
                  path=str(out_path),
                  uncovered_goals=(req["goal_coverage"] or {}).get("uncovered_count"))
    print(json.dumps({"ok": True, "run": args.run, "round": round_no,
                      "path": str(out_path), "request": req},
                     ensure_ascii=False, indent=2))
    return 0


def cmd_submit_proposal(args):
    """Validate a driver proposal and enqueue its tasks. A proposal that
    fails validation enqueues nothing; the rejection is recorded as a
    decision so it is visible, not silent."""
    run_dir, contract, ledger, ckpt = _load_run(args.run)
    round_no = args.round if args.round else _next_decision_round(run_dir)
    try:
        data = load_json(args.proposal)
    except Exception as e:
        print(json.dumps({"ok": False, "error": f"proposal file unreadable: {e}"[:200]}, ensure_ascii=False))
        return 2
    tasks, errors = decision_api.validate_proposal(data)
    if errors:
        decision_api.append_decision(run_dir, {
            "round": round_no, "source": "model",
            "decision": "proposal REJECTED by validation; nothing enqueued",
            "expected_benefit": data.get("expected_benefit", "") if isinstance(data, dict) else "",
            "actual_result": "rejected: " + "; ".join(errors)[:400],
            "feedback": "fix the validation errors and resubmit; rule expand was NOT run as a substitute",
            "next_strategy": "resubmit a valid proposal, or run expand for a rule fallback",
            "tasks_proposed": len(data.get("tasks", [])) if isinstance(data, dict) else 0,
            "tasks_enqueued": 0, "tasks_rejected": len(errors),
            "proposal_path": str(args.proposal)})
        print(json.dumps({"ok": False, "errors": errors}, ensure_ascii=False, indent=2))
        return 2
    applied = _apply_proposal(run_dir, contract, ledger, ckpt, tasks,
                              round_no, "model", proposal_path=str(args.proposal))
    decision_api.append_decision(run_dir, {
        "round": round_no, "source": "model",
        "decision": args.decision or f"model proposed {len(tasks)} tasks; {applied['enqueued']} enqueued",
        "expected_benefit": data.get("expected_benefit", "") or "; ".join(
            t.get("expected_benefit", "") for t in tasks)[:400],
        "actual_result": "pending — tasks enqueued, not yet executed",
        "feedback": "to be filled after the round runs (see next decision record)",
        "next_strategy": "run the queued tasks, then issue the next decision request",
        "tasks_proposed": len(tasks), "tasks_enqueued": applied["enqueued"],
        "tasks_rejected": applied["rejected_duplicate"],
        "proposal_path": str(args.proposal)})
    print(json.dumps({"ok": True, "run": args.run, "round": round_no,
                      "tasks_proposed": len(tasks),
                      "tasks_enqueued": applied["enqueued"],
                      "tasks_rejected_duplicate": applied["rejected_duplicate"],
                      "items": applied["items"]}, ensure_ascii=False, indent=2))
    return 0


# ---------------------------------------------------------------- A/B/C comparison
def cmd_compare(args):
    """Same holdout set, same code, same rubric, three packages:
    A native (no package), B ordinary research (CANDIDATE claims only),
    C AutoLearn (VALIDATED units only)."""
    hpath = _holdout_file(args.domain, args.set_id)
    if not hpath.exists():
        print(json.dumps({"ok": False, "error": f"holdout set not found: {hpath}"}, ensure_ascii=False))
        return 2
    hold = load_json(hpath)
    adapter = _load_adapter(args.domain)
    contract = {"domain_id": args.domain}
    out = {"domain": args.domain, "set_id": args.set_id,
           "holdout_sha256": sha256_file(hpath), "modes": {}}
    for mode in ("A", "B", "C"):
        scores = [adapter.score_holdout(it, contract, None, mode=mode) for it in hold["items"]]
        n = len(scores)
        avg = round(sum(x["total"] for x in scores) / n, 1) if n else 0
        out["modes"][mode] = {"n": n, "average": avg,
                              "critical_errors": sum(1 for x in scores if x.get("critical_error")),
                              "per_item": scores}
    out["deltas"] = {"C_minus_A": round(out["modes"]["C"]["average"] - out["modes"]["A"]["average"], 1),
                     "C_minus_B": round(out["modes"]["C"]["average"] - out["modes"]["B"]["average"], 1),
                     "B_minus_A": round(out["modes"]["B"]["average"] - out["modes"]["A"]["average"], 1)}
    out["compared_at"] = now_iso()
    atomic_write(BASE / f"compare-{args.domain}-{args.set_id}.json", out)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0

# ---------------------------------------------------------------- evidence-chain audit
def cmd_audit(args):
    """Audit every knowledge unit: evidence ids resolve to seeds, test ids
    trace to passed steps, verification kind is explicit, no unit may claim
    AUDITORY verification (no listening capability exists)."""
    domain = args.domain
    _, _, kpath = domain_paths(domain)
    units = []
    if kpath.exists():
        for ln in kpath.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                units.append(json.loads(ln))
    # index passed steps by knowledge_id across all runs
    passed = _passed_step_index()
    seeds = _seed_index()
    # RC1-B: imported attestations (domain-scoped imported_passed_steps.json,
    # per-carrier fingerprint checked by kpack). Local runs/ records always
    # win; a test that resolves only via an imported attestation is recorded
    # as a warning in the unit entry, never silently treated as a local pass.
    # Imported seed records are likewise visible: a non-recheckable one
    # (local-only source on the exporting host) gets a warning, never a
    # problem — the record itself is real locator metadata, not an exemption.
    _local_passed = set(passed)
    _attest = kpack_api.imported_passed_attestations(domain)
    _imported_only_kids = {kid for kid in kpack_api.imported_passed_steps(domain)
                           if kid not in _local_passed}
    _imported_seeds = {sid for sid, rec in seeds.items()
                       if isinstance(rec, dict) and rec.get("imported_from_package")}
    _nonrecheckable_imported = {sid for sid in _imported_seeds
                                if not (seeds.get(sid) or {}).get("recheckable", False)}
    report = {"domain": domain, "audited_at": now_iso(), "units": [], "problems": [],
              "warnings": [], "quarantined": [], "revoked": []}
    validated_units = [u for u in units if u.get("zone") == "VALIDATED"]
    _adapter = _load_adapter(domain)
    # R4: pairwise conflict scan across VALIDATED units (mechanical + overlap)
    for _u in validated_units:
        for _c in immunity.detect_conflicts(_u, validated_units, _adapter):
            report["problems"].append({"knowledge_id": _u.get("knowledge_id"),
                                       "zone": "VALIDATED",
                                       "verification_kind": _u.get("verification_kind", "UNKNOWN"),
                                       "evidence_ok": True, "test_ok": True,
                                       "issues": [f"conflict with {_c['validated_id']}: {_c['reason'][:200]}"]})
    for u in units:
        kid = u.get("knowledge_id")
        entry = {"knowledge_id": kid, "zone": u.get("zone"),
                 "verification_kind": u.get("verification_kind", "UNKNOWN"),
                 "evidence_ok": True, "test_ok": True, "issues": [], "warnings": []}
        if u.get("zone") == "QUARANTINED":
            report["quarantined"].append({"knowledge_id": kid,
                                          "reason": u.get("quarantine_reason")})
        if u.get("zone") == "REVOKED":
            report["revoked"].append({"knowledge_id": kid,
                                      "reason": u.get("revoke_reason")})
        if u.get("contested"):
            entry["issues"].append("contested by a failed practice; re-verify before trusting this unit")
        # original evidence / test trace checks (kept from R3)
        for eid in u.get("evidence_ids", []) + u.get("source_lineage", []):
            if eid.startswith("seed-") and not (SEEDS / eid / "seed.json").exists():
                if not eid.startswith("practice:"):
                    entry["evidence_ok"] = False
                    entry["issues"].append(f"missing seed record: {eid}")
            if eid.startswith("seed-") and eid in _nonrecheckable_imported:
                entry["warnings"].append(
                    f"seed {eid} record imported from package "
                    f"{(seeds.get(eid) or {}).get('imported_from_package')}; "
                    f"source is local-only on the exporting host, re-fetch not possible here")
            if eid.startswith("practice:") and eid.split(":", 1)[1] not in passed:
                if kpack_api.imported_test_ok(domain, u, eid):
                    entry["warnings"].append(
                        f"test {eid} attested by imported package "
                        f"{(_attest.get(eid) or {}).get('imported_from_package')}; "
                        f"passed step not re-run on this host")
                else:
                    entry["test_ok"] = False
                    entry["issues"].append(f"test id has no passed step: {eid}")
        for tid in u.get("test_ids", []):
            if tid in ("practice", "sandbox-run"):
                continue
            if tid.startswith("practice:") and tid.split(":", 1)[1] not in passed:
                if kpack_api.imported_test_ok(domain, u, tid):
                    entry["warnings"].append(
                        f"test {tid} attested by imported package "
                        f"{(_attest.get(tid) or {}).get('imported_from_package')}; "
                        f"passed step not re-run on this host")
                else:
                    entry["test_ok"] = False
                    entry["issues"].append(f"test id has no passed step: {tid}")
        # R4 evidence checks: tier recorded, lineage independence, staleness, scope
        evs = immunity.effective_evidence(u, seeds)
        if evs:
            n_ind = immunity.independent_source_count(evs)
            if len(evs) >= 2 and n_ind < len(evs):
                entry["issues"].append(
                    f"evidence claims {len(evs)} sources but only {n_ind} independent lineages "
                    f"(reprints: {list(immunity.find_reprints(evs))})")
            for e in evs:
                if e.get("tier") is None and not (e.get("tier_basis") or "").startswith("legacy"):
                    entry["warnings"].append(f"evidence {e.get('source')}: tier unclassified")
                ra = e.get("retrieved_at")
                if ra:
                    try:
                        age_days = (datetime.now(UTC) - datetime.fromisoformat(ra)).days
                        if age_days > immunity.STALENESS_DAYS:
                            entry["warnings"].append(
                                f"evidence {e.get('source')} is {age_days} days old "
                                f"(>{immunity.STALENESS_DAYS}d staleness threshold)")
                    except Exception:
                        pass
                scope = e.get("scope")
                if scope and u.get("applicability") and scope.lower() not in u.get("applicability", "").lower():
                    entry["warnings"].append(
                        f"evidence scope {scope!r} differs from unit applicability {u.get('applicability')!r}")
        if u.get("verification_kind") == "AUDITORY":
            entry["issues"].append("AUDITORY claim is impossible: no listening capability")
        if u.get("zone") == "VALIDATED" and u.get("verification_kind", "UNKNOWN") == "UNKNOWN":
            entry["issues"].append("VALIDATED unit without verification_kind (legacy unit)")
        if u.get("zone") == "VALIDATED" and not u.get("test_ids"):
            entry["issues"].append("VALIDATED unit without test_ids")
        if u.get("zone") == "VALIDATED" and immunity.infer_claim_type(u) == "AUDITORY":
            entry["issues"].append("AUDITORY unit must never be VALIDATED")
        entry["warnings"] = list(dict.fromkeys(entry["warnings"]))
        if entry["issues"]:
            report["problems"].append(entry)
        if entry["warnings"]:
            report["warnings"].append({"knowledge_id": kid, "warnings": entry["warnings"]})
        report["units"].append(entry)
    report["summary"] = {"total": len(units),
                         "validated": sum(1 for u in units if u.get("zone") == "VALIDATED"),
                         "quarantined": sum(1 for u in units if u.get("zone") == "QUARANTINED"),
                         "revoked": sum(1 for u in units if u.get("zone") == "REVOKED"),
                         "with_problems": len(report["problems"]),
                         "with_warnings": len(report["warnings"]),
                         "auditory_claims": sum(1 for u in units if u.get("verification_kind") == "AUDITORY"),
                         "imported_passed_tests": len(_imported_only_kids),
                         "imported_seeds": len(_imported_seeds),
                         "imported_nonrecheckable_seeds": len(_nonrecheckable_imported)}
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    atomic_write(DOMAINS / domain / f"audit-{stamp}.json", report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0

# ---------------------------------------------------------------- stop conditions
STOP_REASONS = ("TARGET_MET", "TARGET_PARTIAL", "BUDGET_EXHAUSTED", "LOW_YIELD",
                "TOOL_BLOCKED", "FAILED", "CANCELLED", "QUEUE_EMPTY", "ACTIVE",
                "SEGMENT_END")

def classify_stop(run_dir, contract, ledger, ckpt):
    if (run_dir / "cancelled").exists() or ckpt.get("stop_reason") == "CANCELLED":
        return "CANCELLED"
    if ckpt.get("fatal_error"):
        return "FAILED"
    # R7: a run paused at a segment boundary is SEGMENT_END — a paused,
    # resumable state, not a final verdict. The flag is set by run-loop
    # when its per-invocation step allowance (--segment-steps) is spent;
    # finalize consumes it (see cmd_finalize).
    if ckpt.get("segment_end"):
        return "SEGMENT_END"
    lim = ledger["limits"]
    # Target check first: a run that finished its queue and met its grade
    # met its target even if the step cap was reached exactly at completion.
    # Budget exhaustion only counts when work remains or the grade is unmet.
    # R6 (group A): queue-drained is not goal-met. When the contract
    # declares learning_goals, an empty queue with important uncovered
    # goals is GOAL_UNCOVERED, not TARGET_MET — and it must trigger one
    # model-proposal attempt, not silence. Only all-goals-covered
    # (GOAL_COVERED) allows stopping on an empty queue. Contracts without
    # learning_goals keep the old QUEUE_EMPTY behaviour.
    # R7 (group A): "covered" is judged against each goal's required
    # evidence level (default COVERED). A goal that is only COVERED while
    # its contract requires PRACTICED or above is still uncovered: the
    # loop must keep proposing practice, never stop on recorded claims.
    if not ckpt.get("queue"):
        evals = sorted(run_dir.glob("eval-*.json"))
        grade = None
        if evals:
            grade = load_json(evals[-1]).get("grade", "")
        target = contract.get("target_level", "")
        if grade and target and grade >= target:
            return "TARGET_MET"
        if grade:
            return "TARGET_PARTIAL"
        if lim.get("max_steps") is not None and ledger["used"]["steps"] >= lim["max_steps"]:
            return "BUDGET_EXHAUSTED"
        if contract.get("learning_goals"):
            _, _, _kpath = domain_paths(contract["domain_id"])
            _units = decision_api.load_committed_units(
                Path(_kpath).parent, ckpt.get("knowledge_committed", []))
            # R7: pass this run's completed steps so the level ladder
            # (UNDERSTOOD/PRACTICED/...) can be assessed, not just
            # keyword coverage.
            _cov = decision_api.assess_goals(
                contract, _units,
                completed_steps=ckpt.get("completed_steps", []))
            if _cov is not None:
                if _cov["uncovered_count"] > 0:
                    return "GOAL_UNCOVERED"
                return "GOAL_COVERED"
        return "QUEUE_EMPTY"
    if lim.get("max_steps") is not None and ledger["used"]["steps"] >= lim["max_steps"]:
        return "BUDGET_EXHAUSTED"
    if lim.get("wall_time_limit_s") is not None and ckpt.get("started_at"):
        start = datetime.fromisoformat(ckpt["started_at"])
        if (datetime.now(UTC) - start).total_seconds() > lim["wall_time_limit_s"]:
            return "BUDGET_EXHAUSTED"
    if ckpt.get("wall_exhausted") and ckpt.get("queue"):
        return "BUDGET_EXHAUSTED"
    if ckpt.get("tool_failures_consecutive", 0) >= 3:
        return "TOOL_BLOCKED"
    if ckpt.get("low_yield_streak", 0) >= 2:
        return "LOW_YIELD"
    return "ACTIVE"


def _rebuild_tests_from_steps(domain, unit):
    """Rebuild test evidence for a legacy VALIDATED unit from its passed
    practice step in run checkpoints. Returns (tests, problems).
    R5: the step search is generic (checkpoints); the per-task-type rebuild
    is the adapter's rebuild_test_from_step hook — the core no longer knows
    any domain's task types or tables."""
    kid = unit.get("knowledge_id")
    # candidate step ids: the unit's own id, plus ids referenced by its test_ids
    # (units committed via `commit`, e.g. template v2, point at the practice step
    # that tested the same claim)
    cand_ids = {kid}
    for tid in unit.get("test_ids", []):
        if tid.startswith("practice:"):
            cand_ids.add(tid.split(":", 1)[1])
    latest = None
    # RC1-A: same fresh-workspace tolerance as _passed_step_index().
    if not RUNS.exists():
        return [], ["no passed practice step found for this unit"]
    for run_d in sorted(RUNS.iterdir(), key=lambda d: d.name):
        ck = run_d / "checkpoint.json"
        if not ck.exists():
            continue
        try:
            c = load_json(ck)
        except Exception:
            continue
        for st in c.get("completed_steps", []):
            it, res = st.get("item", {}), st.get("result", {})
            if res.get("outcome") != "PASS" or it.get("knowledge_id") not in cand_ids:
                continue
            latest = (it, res)
    if latest is not None:
        it, res = latest
        adapter = _load_adapter(domain)
        return domain_api.rebuild_test_from_step(adapter, unit, it, res)
    return [], ["no passed practice step found for this unit"]

def cmd_regress(args):
    """Regression validation of every VALIDATED unit: re-derive each stored
    test from current adapter tables. Legacy units without tests get their
    evidence rebuilt from run checkpoints when possible. Units that no longer
    verify are demoted to CANDIDATE with a recorded reason."""
    domain = args.domain
    d, mpath, kpath = domain_paths(domain)
    for path in (mpath, kpath, d / ".txn.json"):
        check_write_target(path, base=BASE)
    if not kpath.exists():
        print(json.dumps({"ok": False, "error": "domain not found"}, ensure_ascii=False))
        return 2
    adapter = _load_adapter(domain)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    report_path = d / f"regress-{stamp}.json"
    check_write_target(report_path, base=BASE)
    report = {"domain": domain, "regressed_at": now_iso(), "results": []}
    with domain_txn(d, base=BASE):
        units = [json.loads(ln) for ln in kpath.read_text(encoding="utf-8").splitlines() if ln.strip()]
        changed = False
        for u in units:
            if u.get("zone") != "VALIDATED":
                continue
            entry = {"knowledge_id": u.get("knowledge_id"), "verdict": None, "problems": []}
            if not u.get("tests"):
                rebuilt, problems = _rebuild_tests_from_steps(domain, u)
                if rebuilt:
                    u["tests"] = rebuilt
                    entry["rebuilt_tests"] = True
                    changed = True
                else:
                    entry["problems"] = problems
            if not entry.get("problems"):
                ok, problems = adapter.verify_test_evidence(u) if hasattr(adapter, "verify_test_evidence") else (bool(u.get("tests")), ["adapter has no verifier"])
                entry["problems"] = problems
                if not ok:
                    entry["verdict"] = "DEMOTED"
                    u["zone"] = "CANDIDATE"
                    u["demoted_at"] = now_iso()
                    u["demotion_reason"] = "; ".join(problems)[:300]
                    changed = True
                else:
                    entry["verdict"] = "KEPT"
            else:
                entry["verdict"] = "DEMOTED"
                u["zone"] = "CANDIDATE"
                u["demoted_at"] = now_iso()
                u["demotion_reason"] = "; ".join(entry["problems"])[:300]
                changed = True
            report["results"].append(entry)
        if changed:
            manifest = load_json(mpath)
            rev = domain_api.next_revision(manifest, units)
            manifest["revision"] = rev
            manifest["version"] = rev
            manifest["updated_at"] = now_iso()
            report["manifest_revision"] = manifest["revision"]
            report["summary"] = {"validated": sum(1 for u in units if u.get("zone") == "VALIDATED"),
                                 "kept": sum(1 for r in report["results"] if r["verdict"] == "KEPT"),
                                 "demoted": sum(1 for r in report["results"] if r["verdict"] == "DEMOTED")}
            atomic_write_many(d, {"knowledge.jsonl": _units_jsonl(units),
                                  "manifest.json": _manifest_json(manifest),
                                  report_path.name: _manifest_json(report)},
                              base=BASE)
        else:
            report["summary"] = {"validated": sum(1 for u in units if u.get("zone") == "VALIDATED"),
                                 "kept": sum(1 for r in report["results"] if r["verdict"] == "KEPT"),
                                 "demoted": sum(1 for r in report["results"] if r["verdict"] == "DEMOTED")}
            atomic_write(report_path, report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0

def cmd_finalize(args):
    run_dir = _run_dir(args.run)
    # RC1-D: SEGMENT_END is a pause, not a terminal verdict. The run
    # reports PAUSED (resumable), never TERMINATED, and the event stream
    # records a pause, never a "finalized" event. A live run (ACTIVE)
    # likewise gets no "finalized" event, and a re-finalize of a paused
    # run must not overwrite its PAUSED / SEGMENT_END record with
    # stop_reason ACTIVE (pre-RC1 this corrupted the run into
    # TERMINATED/ACTIVE, which run-loop then refused to resume).
    # R7: the segment_end marker is one-shot — finalize consumes it so a
    # later standalone finalize on the resumed run does not re-report
    # SEGMENT_END; the stop_reason in the checkpoint keeps the record.
    with domain_txn(Path(run_dir), base=BASE):
        # The run state is read and classified UNDER the lock: the
        # verdict must be computed on the same checkpoint/ledger the
        # transaction then mutates, not on a pre-lock snapshot.
        run_dir, contract, ledger, ckpt = _load_run(args.run)
        reason = classify_stop(run_dir, contract, ledger, ckpt)
        if reason == "SEGMENT_END":
            ckpt["state"] = "PAUSED"
            ckpt["stop_reason"] = reason
            ckpt.pop("segment_end", None)
            _save_run_txn(run_dir, ckpt=ckpt,
                          events=[("segment_paused", {"stop_reason": reason, "resumable": True,
                                                      "note": "segment allowance spent; re-invoke run-loop to resume under the same frozen contract"})])
        elif reason == "ACTIVE":
            # No verdict yet: leave state and stop_reason exactly as they are.
            _save_run_txn(run_dir, ckpt=ckpt,
                          events=[("finalize_checked", {"stop_reason": reason})])
        else:
            ckpt["state"] = "TERMINATED"
            ckpt["stop_reason"] = reason
            ckpt.pop("segment_end", None)
            _save_run_txn(run_dir, ckpt=ckpt,
                          events=[("finalized", {"stop_reason": reason})])
    # RC1-D: when the run is still live (ACTIVE) but carries a recorded
    # pause reason (a SEGMENT_END pause whose one-shot marker was already
    # consumed by an earlier finalize), report the recorded reason — not
    # "ACTIVE", which would overwrite the pause in the caller's view.
    # Otherwise the classify verdict is reported verbatim (terminal
    # reasons and genuinely live runs are unchanged).
    out = {"ok": True, "run": args.run, "state": ckpt["state"],
           "stop_reason": (ckpt.get("stop_reason")
                           if reason == "ACTIVE" and ckpt.get("stop_reason")
                           else reason)}
    if contract.get("learning_goals"):
        _units = decision_api.load_committed_units(
            domain_paths(contract["domain_id"])[0],
            ckpt.get("knowledge_committed", []))
        _cov = decision_api.assess_goals(
            contract, _units, completed_steps=ckpt.get("completed_steps", []))
        if _cov is not None:
            out["goal_levels"] = {r["goal_id"]: r["level"] for r in _cov["levels"]}
            out["goal_required_levels"] = {r["goal_id"]: r["required_level"]
                                           for r in _cov["levels"]}
            out["below_required"] = [b["goal_id"] for b in _cov["below_required"]]
    print(json.dumps(out, ensure_ascii=False))
    return 0


def cmd_promote(args):
    """Promote a CANDIDATE unit to VALIDATED only when it passes the R4
    per-type admission gate (immunity.check_admission): FACT needs source +
    locator + retrieval date and either a passed bound test or >=2
    independent sources; THEORY needs bound tests re-derived from current
    adapter tables; METHOD needs a performed practice; AUDITORY can never
    promote. A conflict hit quarantines the unit instead of promoting it.
    QUARANTINED and REVOKED units are refused outright. CAS on the manifest
    revision. No promotion on claim alone.
    R7-B: --evidence-verdicts <json> supplies kind-tagged verdicts from a
    real evidence verifier; they are honoured ONLY when the unit opts into
    the single-authoritative-norm path (unit["evidence_path"] ==
    "single-authoritative-norm", see core/evidence.py). Without the opt-in
    the old rule applies unchanged."""
    domain = args.domain
    d, mpath, kpath = domain_paths(domain)
    # The .txn.json journal leaf is deliberately NOT preflighted here:
    # refusal paths below must return their verdict even when the
    # journal leaf is poisoned — the journal itself is verified by
    # recover_txn / the managed-write layer when a transaction runs.
    for path in (mpath, kpath):
        check_write_target(path, base=BASE)
    if not kpath.exists():
        print(json.dumps({"ok": False, "error": "domain not found"}, ensure_ascii=False))
        return 2
    # R7-B: kind-tagged evidence verdicts for the single-authoritative-norm
    # path. The file is read, never trusted blindly: check_admission (via
    # core/evidence.py) validates the verdicts' shape and the unit's
    # opt-in before they can waive anything; a missing/unreadable file
    # refuses promotion rather than falling back to the old rule.
    evidence_verdicts = None
    if getattr(args, "evidence_verdicts", None):
        try:
            evidence_verdicts = load_json(Path(args.evidence_verdicts))
        except Exception as e:
            print(json.dumps({"ok": False, "error": "promotion refused: --evidence-verdicts file unreadable",
                              "problems": [str(e)], "knowledge_id": args.knowledge_id}, ensure_ascii=False))
            return 2
    adapter = _load_adapter(domain)
    lines = [json.loads(ln) for ln in kpath.read_text(encoding="utf-8").splitlines() if ln.strip()]
    # Pre-filter without the lock: only a refusal may be decided here —
    # it writes nothing, claims nothing and may be decided on
    # pre-recovery state. An admission pass, a conflict AND a duplicate
    # MUST be decided under the lock: the rows evaluated here could have
    # moved since this read, and a duplicate verdict only holds on the
    # post-recovery state — a pending journal must roll forward before
    # the duplicate is confirmed against the committed manifest.
    decision = _promote_evaluate(domain, lines, args.knowledge_id,
                                 adapter, evidence_verdicts)
    if decision[0] == "refuse":
        print(json.dumps(decision[1], ensure_ascii=False))
        return 2
    with domain_txn(d, base=BASE) as recovered:
        # Re-read and re-evaluate under the lock: the admission verdict,
        # the conflict set and the CAS revision are all decided on THIS
        # content, and only this decision is acted on.
        lines = [json.loads(ln) for ln in kpath.read_text(encoding="utf-8").splitlines() if ln.strip()]
        decision = _promote_evaluate(domain, lines, args.knowledge_id,
                                     adapter, evidence_verdicts)
        if decision[0] == "duplicate":
            out = dict(decision[1])
            out["zone"] = "VALIDATED"
            out["revision"] = load_json(mpath).get("revision")
            out["recovered_journal"] = recovered
            print(json.dumps(out, ensure_ascii=False))
            return 0
        if decision[0] == "refuse":
            print(json.dumps(decision[1], ensure_ascii=False))
            return 2
        if decision[0] == "conflict":
            _, problems, notes = decision
            target = next((u for u in lines if u.get("knowledge_id") == args.knowledge_id), None)
            if target is not None and target.get("zone") not in ("VALIDATED", "QUARANTINED", "REVOKED"):
                target["zone"] = "QUARANTINED"
                target["quarantined_at"] = now_iso()
                target["quarantine_reason"] = "; ".join(problems)[:500]
                atomic_write_text(kpath, _units_jsonl(lines), base=BASE)
            print(json.dumps({"ok": False, "error": "promotion refused: conflict detected; unit QUARANTINED",
                              "problems": problems, "notes": notes,
                              "knowledge_id": args.knowledge_id, "zone": "QUARANTINED"}, ensure_ascii=False))
            return 2
        _, target, ctype, notes, passed = decision
        manifest = load_json(mpath)
        if args.expected_revision is not None and manifest.get("revision") != args.expected_revision:
            print(json.dumps({"ok": False, "error": "CAS conflict: manifest revision mismatch",
                              "expected": args.expected_revision, "actual": manifest.get("revision")}, ensure_ascii=False))
            return 2
        target["zone"] = "VALIDATED"
        target["claim_type"] = ctype
        target["promoted_at"] = now_iso()
        # R8-B: a VALIDATED unit without verification_kind is flagged by
        # audit, and promote is the only path that creates VALIDATED units
        # without one (adapter practice commits stamp their own kind).
        # Stamp the admitted claim type when the unit carries none; never
        # overwrite one the unit or the adapter already set. "FACT" /
        # "THEORY" are established verification_kind values (the generic
        # adapter uses "FACT"); METHOD falls back to its claim type the
        # same way. This changes no admission decision — it only records
        # how the unit was verified.
        target.setdefault("verification_kind", ctype)
        if target.get("evidence_path") == "single-authoritative-norm":
            target["promoted_by"] = ("R7-B single-authoritative-norm path "
                                     "(evidence verdicts filed with the promote call)")
            target["promotion_path"] = "single-authoritative-norm"
            if evidence_verdicts is not None:
                target["evidence_verdicts"] = evidence_verdicts
        else:
            target["promoted_by"] = "R4 admission gate (per-type evidence + conflict check)"
        rev = domain_api.next_revision(manifest, lines)
        manifest["revision"] = rev
        manifest["version"] = rev
        manifest["updated_at"] = now_iso()
        atomic_write_many(d, {"knowledge.jsonl": _units_jsonl(lines),
                              "manifest.json": _manifest_json(manifest)},
                          base=BASE)
        print(json.dumps({"ok": True, "knowledge_id": args.knowledge_id, "zone": "VALIDATED",
                          "claim_type": ctype, "notes": notes,
                          "revision": manifest["revision"], "evidence": passed.get(target["test_ids"][0].split(":", 1)[1]) if target.get("test_ids") else None}, ensure_ascii=False))
        return 0


def _promote_evaluate(domain, lines, knowledge_id, adapter, evidence_verdicts):
    """One promote-admission decision over a given knowledge row set.
    Returns a decision tuple:
      ("duplicate", out)  — already VALIDATED; print out, rc 0
      ("refuse", out)     — refusal; print out, rc 2, nothing written
      ("conflict", problems, notes) — admission failed on a VALIDATED
                            conflict; caller quarantines the in-lock row
      ("ok", target, ctype, notes, passed) — admitted; caller mutates
                            the very `target` object inside `lines` and
                            writes the row set it came from.
    The SAME helper runs pre-lock (as a filter) and in-lock (as the
    decision that is acted on), so a promote can never be gated on a
    stale snapshot."""
    target = next((u for u in lines if u.get("knowledge_id") == knowledge_id), None)
    if target is None:
        return ("refuse", {"ok": False, "error": f"unit not found: {knowledge_id}"})
    # Imported records are informational only: an imported unit can never
    # be promoted directly. Validation must be re-earned locally with a
    # fresh practice under this host's own adapter (RC1 hardening).
    if "imported_from" in target:
        return ("refuse", {"ok": False,
                           "error": "promotion refused: imported units carry no trusted local "
                                    "evidence; run a fresh practice step locally to build "
                                    "independently validated evidence first",
                           "knowledge_id": knowledge_id})
    if target.get("zone") == "VALIDATED":
        return ("duplicate", {"ok": True, "duplicate": True, "knowledge_id": knowledge_id})
    if target.get("zone") == "QUARANTINED":
        return ("refuse", {"ok": False, "error": "promotion refused: unit is QUARANTINED",
                           "reason": target.get("quarantine_reason"),
                           "knowledge_id": knowledge_id})
    if target.get("zone") == "REVOKED":
        return ("refuse", {"ok": False, "error": "promotion refused: unit is REVOKED",
                           "reason": target.get("revoke_reason"),
                           "knowledge_id": knowledge_id})
    passed = _passed_step_index()
    seeds = _seed_index()
    validated = [u for u in lines if u.get("zone") == "VALIDATED"
                 and u.get("knowledge_id") != knowledge_id]
    ok, problems, notes, ctype = immunity.check_admission(
        target, validated, passed, adapter, seeds, evidence_verdicts)
    # Bound tests may predate a table change: rebuild from the latest passed
    # step and re-check before refusing (R3 behaviour, kept).
    if not ok and any("needs bound tests" in p or "does not re-derive" in p for p in problems):
        rebuilt, _ = _rebuild_tests_from_steps(domain, target)
        if rebuilt:
            target["tests"] = rebuilt
            ok, problems, notes, ctype = immunity.check_admission(
                target, validated, passed, adapter, seeds, evidence_verdicts)
    if not ok:
        if any("conflict with VALIDATED" in p for p in problems):
            return ("conflict", problems, notes)
        return ("refuse", {"ok": False, "error": "promotion refused",
                           "problems": problems, "notes": notes,
                           "knowledge_id": knowledge_id})
    return ("ok", target, ctype, notes, passed)

def _load_domain_units(domain):
    _, _, kpath = domain_paths(domain)
    if not kpath.exists():
        return None, []
    return kpath, [json.loads(ln) for ln in kpath.read_text(encoding="utf-8").splitlines() if ln.strip()]

def _write_domain_units(kpath, units):
    atomic_write_text(kpath, "\n".join(json.dumps(u, ensure_ascii=False) for u in units) + "\n", base=BASE)

def cmd_quarantine(args):
    """Move a unit into the QUARANTINED zone (isolation). A quarantined unit
    cannot be promoted until the recorded reason is resolved."""
    domain = args.domain
    kpath, units = _load_domain_units(domain)
    if kpath is None:
        print(json.dumps({"ok": False, "error": "domain not found"}, ensure_ascii=False))
        return 2
    target = next((u for u in units if u.get("knowledge_id") == args.knowledge_id), None)
    if target is None:
        print(json.dumps({"ok": False, "error": f"unit not found: {args.knowledge_id}"}, ensure_ascii=False))
        return 2
    if target.get("zone") == "REVOKED":
        print(json.dumps({"ok": False, "error": "cannot quarantine a REVOKED unit"}, ensure_ascii=False))
        return 2
    d, _, _ = domain_paths(domain)
    with domain_txn(d, base=BASE):
        kpath, units = _load_domain_units(domain)
        if kpath is None:
            print(json.dumps({"ok": False, "error": "domain not found"}, ensure_ascii=False))
            return 2
        target = next((u for u in units if u.get("knowledge_id") == args.knowledge_id), None)
        if target is None:
            print(json.dumps({"ok": False, "error": f"unit not found: {args.knowledge_id}"}, ensure_ascii=False))
            return 2
        if target.get("zone") == "REVOKED":
            print(json.dumps({"ok": False, "error": "cannot quarantine a REVOKED unit"}, ensure_ascii=False))
            return 2
        target["zone"] = "QUARANTINED"
        target["quarantined_at"] = now_iso()
        target["quarantine_reason"] = args.reason or "manual quarantine"
        _write_domain_units(kpath, units)
        print(json.dumps({"ok": True, "knowledge_id": args.knowledge_id, "zone": "QUARANTINED",
                          "reason": target["quarantine_reason"]}, ensure_ascii=False))
        return 0

def _revoke_report_state(ddir, kid):
    """Read back the `revoke-<kid>-<stamp>.json` reports inside `ddir`
    without mutating anything (used by the duplicate-revoke path). Leaf
    names are validated against the same rule that generated them; a
    linked / non-regular or unreadable report is never followed — it is
    reported in the unreadable list instead. Returns
    (pending_report_names, failed_report_names, unreadable_report_names),
    all sorted."""
    pat = re.compile("revoke-" + re.escape(kid) + r"-\d{8}T\d{6}\.json")
    pending, failed, unreadable = [], [], []
    for entry in sorted(Path(ddir).iterdir()):
        if not pat.fullmatch(entry.name):
            continue
        try:
            with _io._parent(entry, base=BASE) as (fd, leaf):
                raw = _io._read_regular(fd, leaf)
            doc = json.loads(raw.decode("utf-8"))
            st = doc.get("status")
            if st == "regress_pending":
                pending.append(entry.name)
            elif st == "regress_failed":
                failed.append(entry.name)
        except Exception:
            unreadable.append(entry.name)
    return pending, failed, unreadable


def cmd_revoke(args):
    """Revoke a knowledge unit (R4 task 1.7): mark it REVOKED with a reason,
    find dependents (units whose tests / prerequisites / evidence reference
    it, and package files that list it), demote VALIDATED dependents back to
    CANDIDATE with a recorded reason, run `regress`, and write a revocation
    report. The unit row is kept (marked, not deleted) so the withdrawal is
    auditable."""
    domain = args.domain
    # The knowledge id is used both as a lookup key and inside the revoke
    # report filename — validate it (namespaced ids allowed) and the
    # generated report path BEFORE the first mutation below.
    kid = identifier(args.knowledge_id, "knowledge id", namespaced=True)
    ddir = workspace_path(DOMAINS, identifier(domain, "domain id"))
    mpath = workspace_path(ddir, "manifest.json")
    workspace_path(ddir, "knowledge.jsonl")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    report_path = workspace_path(ddir, f"revoke-{kid}-{stamp}.json")
    for path in (report_path, mpath, ddir / "knowledge.jsonl", ddir / ".txn.json"):
        check_write_target(path, base=BASE)
    kpath, units = _load_domain_units(domain)
    if kpath is None:
        print(json.dumps({"ok": False, "error": "domain not found"}, ensure_ascii=False))
        return 2
    target = next((u for u in units if u.get("knowledge_id") == kid), None)
    if target is None:
        print(json.dumps({"ok": False, "error": f"unit not found: {kid}"}, ensure_ascii=False))
        return 2
    # packages that list the unit id
    packages = []
    pkg_dir = BASE / "packages"
    if pkg_dir.exists():
        for pf in sorted(pkg_dir.glob("*.txt")):
            try:
                if f"[{kid}]" in pf.read_text(encoding="utf-8", errors="replace"):
                    packages.append(pf.name)
            except Exception:
                pass
    with domain_txn(ddir, base=BASE) as recovered:
        # Re-read under the lock: rows and zone state checked above may
        # have moved since the pre-check.
        kpath, units = _load_domain_units(domain)
        if kpath is None:
            print(json.dumps({"ok": False, "error": "domain not found"}, ensure_ascii=False))
            return 2
        target = next((u for u in units if u.get("knowledge_id") == kid), None)
        if target is None:
            print(json.dumps({"ok": False, "error": f"unit not found: {kid}"}, ensure_ascii=False))
            return 2
        if target.get("zone") == "REVOKED":
            # A duplicate revoke reports state only: it never re-runs
            # regress and never rewrites a report — a crash-recovered
            # transaction still shows its pending reports as pending.
            pending, failed, unreadable = _revoke_report_state(ddir, kid)
            if pending:
                reg_state = "pending"
            elif failed:
                reg_state = "failed"
            else:
                reg_state = "none_pending"
            print(json.dumps({"ok": True, "duplicate": True,
                              "knowledge_id": kid, "zone": "REVOKED",
                              "revision": load_json(mpath).get("revision"),
                              "recovered_journal": recovered,
                              "pending_reports": pending,
                              "failed_reports": failed,
                              "unreadable_reports": unreadable,
                              "regress_status": reg_state},
                             ensure_ascii=False))
            return 0
        dependents = []
        for u in units:
            if u.get("knowledge_id") == kid:
                continue
            refs = []
            for t in (u.get("test_ids") or []):
                if isinstance(t, str) and kid in t:
                    refs.append(f"test_id {t}")
            for t in (u.get("tests") or []):
                if t.get("knowledge_id") == kid:
                    refs.append("bound test knowledge_id")
            if kid in (u.get("prerequisites") or []):
                refs.append("prerequisite")
            if kid in (u.get("evidence_ids") or []) or kid in (u.get("source_lineage") or []):
                refs.append("evidence/source_lineage")
            if refs:
                dependents.append({"knowledge_id": u.get("knowledge_id"),
                                   "zone_before": u.get("zone"), "refs": refs})
        target["zone"] = "REVOKED"
        target["revoked_at"] = now_iso()
        target["revoke_reason"] = args.reason or "revoked"
        demoted = []
        for d in dependents:
            u = next(x for x in units if x.get("knowledge_id") == d["knowledge_id"])
            if u.get("zone") == "VALIDATED":
                u["zone"] = "CANDIDATE"
                u["demoted_at"] = now_iso()
                u["demotion_reason"] = f"dependency revoked: {kid} ({args.reason or 'revoked'})"
                demoted.append(d["knowledge_id"])
        manifest = load_json(mpath)
        rev = domain_api.next_revision(manifest, units)
        manifest["revision"] = rev
        manifest["version"] = rev
        manifest["updated_at"] = now_iso()
        # The revoke lands atomically: rows, manifest and the report
        # (with a pending regress summary — the regress child can only
        # run AFTER this lock is released, it takes the same lock) are
        # one transaction. A crash leaves a journal the next domain op
        # rolls forward; the report then still carries
        # "status": "regress_pending" so the missing regress summary is
        # visible, never silently absent.
        report = {"domain": domain, "knowledge_id": kid, "revoked_at": now_iso(),
                  "reason": args.reason or "revoked",
                  "dependents_found": dependents, "dependents_demoted": demoted,
                  "packages_listing_unit": packages,
                  "regress_summary_after_revoke": {"status": "pending"},
                  "status": "regress_pending",
                  "manifest_revision": manifest["revision"]}
        atomic_write_many(ddir, {"knowledge.jsonl": _units_jsonl(units),
                                 "manifest.json": _manifest_json(manifest),
                                 report_path.name: _manifest_json(report)},
                          base=BASE)
    # run regress for real and record its summary in the report.
    # Only a zero exit code AND a valid regress summary (int validated/kept/
    # demoted, no error key) mark the report "complete" and return rc 0.
    # Any refusal (e.g. first-run gate rc 2), non-zero exit, timeout, or
    # malformed/error summary records status "regress_failed" and exits
    # non-zero — never silently reporting complete.
    reg_rc = None
    reg_ok = False
    try:
        reg = subprocess.run(_child_argv("regress", "--domain", domain),
                             capture_output=True, text=True, timeout=120)
        reg_rc = reg.returncode
        try:
            reg_doc = json.loads(reg.stdout)
        except Exception:
            reg_doc = None
        summary = reg_doc.get("summary") if isinstance(reg_doc, dict) else None
        summary_valid = (
            isinstance(summary, dict)
            and "error" not in summary
            and all(isinstance(summary.get(k), int) and not isinstance(summary.get(k), bool)
                    for k in ("validated", "kept", "demoted"))
        )
        if reg_rc == 0 and summary_valid:
            reg_ok = True
            reg_summary = summary
        else:
            if isinstance(reg_doc, dict) and reg_doc.get("error"):
                err_detail = str(reg_doc.get("error"))[:300]
            elif isinstance(summary, dict) and summary.get("error"):
                err_detail = str(summary.get("error"))[:300]
            else:
                err_detail = ((reg.stderr or reg.stdout or "").strip()
                              or f"regress exited with rc {reg_rc}")[-300:]
            reg_summary = {"status": "failed", "returncode": reg_rc,
                           "error": err_detail}
    except Exception as e:
        reg_summary = {"status": "failed", "returncode": reg_rc,
                       "error": f"{type(e).__name__}: {e}"[:300]}
    report["regress_returncode"] = reg_rc
    report["regress_summary_after_revoke"] = reg_summary
    if reg_ok:
        report["status"] = "complete"
        atomic_write(report_path, report)
        print(json.dumps({"ok": True, "report": report}, ensure_ascii=False, indent=2))
        return 0
    report["status"] = "regress_failed"
    atomic_write(report_path, report)
    print(json.dumps({"ok": False,
                      "error": "revoke committed but post-revoke regress failed",
                      "regress_returncode": reg_rc,
                      "report": report}, ensure_ascii=False, indent=2))
    return reg_rc if isinstance(reg_rc, int) and reg_rc != 0 else 1

# ---------------------------------------------------------------- evaluation
def cmd_eval(args):
    """Blind sealed-holdout evaluation. The holdout file is read ONLY here;
    learn/step code paths never import this function. Items the learner has
    seen (same wording as seed/practice) are flagged LEAKED and excluded.
    Rubric (spec 03 §2): fact 15, theory 15, practice 20, transfer 20,
    boundary 10, evidence 10, correction 5, uncertainty 5 = 100.
    L4 bar: total >= 85, key dims (practice/transfer) >= 80% of their max,
    no critical error. Without an independent examiner the grade is
    CANDIDATE, never a certified expert claim."""
    run_dir, contract, ledger, ckpt = _load_run(args.run)
    hpath = _holdout_file(contract["domain_id"], args.set_id)
    if not hpath.exists():
        print(json.dumps({"ok": False, "error": f"holdout set not found: {hpath}"}, ensure_ascii=False))
        return 2
    hold = load_json(hpath)
    adapter = _load_adapter(contract["domain_id"])
    seen_texts = set()
    for s in ckpt.get("completed_steps", []):
        seen_texts.add(json.dumps(s.get("item", {}), ensure_ascii=False))
    scores, leaked = [], []
    for it in hold["items"]:
        if json.dumps(it.get("task", ""), ensure_ascii=False) in seen_texts:
            leaked.append(it["id"]); continue
        scores.append(adapter.score_holdout(it, contract, run_dir, mode=args.mode))
    total = sum(s["total"] for s in scores) if scores else 0
    n = len(scores)
    avg = round(total / n, 1) if n else 0
    key_ok = all(s["practice"] >= 16 and s["transfer"] >= 16 for s in scores) if scores else False
    critical = any(s.get("critical_error") for s in scores)
    grade = "L0-UNMEASURED"
    if n:
        if avg >= 85 and key_ok and not critical:
            grade = "L4-CANDIDATE"
        elif avg >= 70 and not critical:
            grade = "L3-CANDIDATE"
        elif avg >= 50:
            grade = "L2-CANDIDATE"
        else:
            grade = "L1-CANDIDATE"
    result = {"run": args.run, "domain": contract["domain_id"], "holdout_set": args.set_id,
              "holdout_sha256": sha256_file(hpath), "n_scored": n, "n_leaked_excluded": len(leaked),
              "leaked_ids": leaked, "average": avg, "key_dims_ok": key_ok,
              "critical_error": critical, "grade": grade,
              "mode": args.mode,
              "examiner": "SELF (same executor) — NOT independent evidence; use compare for A/B/C separation",
              "per_item": scores, "evaluated_at": now_iso()}
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    eval_leaf = f"eval-{args.set_id}-{stamp}.json"
    with domain_txn(run_dir, base=BASE):
        _save_run_txn(
            run_dir,
            events=[("eval", {"set": args.set_id, "grade": grade, "average": avg})],
            extra={eval_leaf: json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True)},
        )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0

def cmd_publish(args):
    d, mpath, _ = domain_paths(args.domain)
    if args.status == "PUBLISHED" and not args.approved:
        print(json.dumps({"ok": False, "error": "PUBLISHED requires --approved (independent examiner or explicit user approval)"}, ensure_ascii=False))
        return 2
    with domain_txn(d, base=BASE):
        man = load_manifest(args.domain)
        man["status"] = args.status
        man["updated_at"] = now_iso()
        atomic_write(mpath, man)
        print(json.dumps({"ok": True, "domain": args.domain, "status": args.status,
                          "revision": man["revision"]}, ensure_ascii=False))
        return 0

def cmd_apply(args):
    """Router: apply a published/candidate domain package to a fresh task.
    Reads minimal relevant VALIDATED units only; CANDIDATE units are shown
    as candidates, never as verified fact. No matching unit -> native assist
    with an explicit boundary note."""
    d, _, kpath = domain_paths(args.domain)
    units = []
    man = {"domain_id": args.domain, "status": "CANDIDATE", "revision": 0}
    if d.exists():
        # Read under the domain lock so a pending .txn.json journal is
        # rolled forward first and the matched set + manifest revision
        # are one consistent snapshot (the lock also creates no files
        # beyond .lock inside an already-existing domain dir).
        with domain_txn(d, base=BASE):
            if kpath.exists():
                for ln in kpath.read_text(encoding="utf-8").splitlines():
                    if ln.strip():
                        u = json.loads(ln)
                        if u.get("zone") == "VALIDATED":
                            hay = (u.get("claim", "") + " " + " ".join(u.get("prerequisites", []))).lower()
                            if any(t.lower() in hay for t in args.terms):
                                units.append(u)
            man = load_manifest(args.domain)
    print(json.dumps({"domain": args.domain, "package_status": man["status"],
                      "revision": man["revision"], "matched_validated": units,
                      "note": "no match" if not units else "apply with cited evidence and stated uncertainty; candidate-zone knowledge was not used",
                      "task": args.task}, ensure_ascii=False, indent=2))
    return 0


def cmd_grade_live(args):
    """Grade a model's answers to a capability holdout set. Expected answers
    are derived by the domain adapter from first principles, never read from
    the holdout file. The answers file is the model's own output.
    R5: the domain is a --domain flag (default jrpg-orchestration keeps the
    old CLI working) and the adapter comes from the registry; the core no
    longer hard-codes the domain or its module."""
    domain = getattr(args, "domain", None) or "jrpg-orchestration"
    holdout = _holdout_file(domain, args.set_id)
    if not holdout.exists():
        print(json.dumps({"ok": False, "error": f"holdout set not found: {args.set_id}"}, ensure_ascii=False))
        return 2
    h = load_json(holdout)
    answers = load_json(Path(args.answers))
    adapter = _load_adapter(domain)
    if not hasattr(adapter, "score_live_answers"):
        print(json.dumps({"ok": False, "error": f"domain adapter for {domain} has no score_live_answers"}, ensure_ascii=False))
        return 2
    per = adapter.score_live_answers(h["items"], answers)
    avg = round(sum(r["score"] for r in per) / len(per), 1) if per else 0.0
    out = {"ok": True, "set_id": args.set_id, "group": args.group,
           "domain": domain, "average": avg, "items": per}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0

def cmd_report(args):
    run_dir, contract, ledger, ckpt = _load_run(args.run)
    evals = sorted(run_dir.glob("eval-*.json"))
    eval_data = [load_json(e) for e in evals]
    rounds = []
    rl = run_dir / "rounds.jsonl"
    if rl.exists():
        rounds = [json.loads(l) for l in rl.read_text(encoding="utf-8").splitlines() if l.strip()]
    report = {"run_id": args.run, "domain": contract["domain_id"],
              "contract_revision": contract.get("revision"),
              "executor_version": EXECUTOR_VERSION,
              "model_label": ckpt.get("model_label", "UNKNOWN (driver did not declare)"),
              # R5 (task 2): the mode this run actually ran under, stamped
              # by run-loop from a real capability probe. Runs started
              # before R5 honestly report UNKNOWN instead of assuming.
              "host_mode": ckpt.get("host_mode", "UNKNOWN (run started before R5 hostcap)"),
              "degraded": ckpt.get("host_degraded", []),
              "hostcap_probed_at": ckpt.get("hostcap_probed_at"),
              "strategy_changes": ckpt.get("strategy_changes", []),
              "weight_change": "none - no fine-tuning in this system; weights constant",
              "rounds_ledger": rounds,
              "stop_reason": ckpt.get("stop_reason"), "state": ckpt.get("state"),
              "confirmed_usage": ledger["used"],
              "timing": {"wall_s": ledger["used"].get("wall_s"),
                         "executor_s": ledger["used"].get("executor_s"),
                         "tool_s": ledger["used"].get("tool_s"),
                         "model_inference_s": ledger["used"].get("model_inference_s"),
                         "note": ledger.get("timing_note")},
              "pending_usage": "none recorded; billing is UNKNOWN, see ledger",
              "cost_note": "cost_usd_known 0.0 is executor-tracked only; real model cost is UNKNOWN (no billing API). 0.0 is NOT proof of zero spend.",
              "steps_completed": ckpt.get("step_index"),
              "knowledge_committed": ckpt.get("knowledge_committed"),
              "evaluations": eval_data,
              "checkpoint_readback": "verified on every write (sha256 compare)",
              "authorized_next_action": None, "reported_at": now_iso()}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def _fingerprint_file(path):
    try:
        return sha256_file(path)
    except Exception:
        return None

def _integrity_check(run_dir, frozen_fp, frozen_contract, frozen_ledger, rnd):
    """R4 (task 2.3): one round's frozen-contract check. Returns the number
    of refusals this call made (0, 1 or 2). Contract: whole file (it never
    changes legitimately) — a change is refused and the frozen bytes are
    restored. Ledger: ONLY the limits are frozen — the used counters grow
    legitimately every step, so a whole-file compare would false-fire on
    every round and a whole-file restore would rewind real progress; only
    the limits are restored, used counters are kept."""
    run_dir = Path(run_dir)
    refusals = 0
    restored_ledger = None
    extra = {}
    evs = []
    with domain_txn(run_dir, base=BASE):
        _cur_c = (run_dir / "contract.json").read_bytes()
        if sha256_text(_cur_c.decode("utf-8", "replace")) != frozen_fp["contract"]:
            refusals += 1
            extra["contract.json"] = frozen_contract.decode("utf-8")
            evs.append(("contract_tamper_refused", {
                "file": "contract.json", "round": rnd,
                "detail": "mid-run change to the frozen contract refused; original restored, loop continues under the original contract"}))
        try:
            _cur_led = json.loads((run_dir / "ledger.json").read_text(encoding="utf-8"))
            _cur_limits_fp = sha256_text(json.dumps(_cur_led.get("limits", {}),
                                                    ensure_ascii=False, sort_keys=True))
        except Exception:
            _cur_led, _cur_limits_fp = None, None
        if _cur_limits_fp != frozen_fp["ledger_limits"]:
            refusals += 1
            if _cur_led is not None:
                _cur_led["limits"] = json.loads(frozen_ledger.decode("utf-8"))["limits"]
                restored_ledger = _cur_led
            else:
                extra["ledger.json"] = frozen_ledger.decode("utf-8")
            evs.append(("contract_tamper_refused", {
                "file": "ledger.json", "round": rnd,
                "detail": "mid-run change to the frozen ledger limits refused; original limits restored (used counters kept), loop continues under the original contract"}))
        if refusals:
            _save_run_txn(run_dir, ledger=restored_ledger, events=evs, extra=extra or None)
    return refusals

def _child_argv(*cmd):
    """argv for re-invoking this executor as a subprocess (RC1-A).

    A --workspace selection is process-local: main() rebinds this
    process's module globals, but the AUTOLEARN_BASE env var is NOT
    set — so a child spawned without the flag silently falls back to
    the default workspace. In run-loop that meant expand/step reported
    "run not found" while the parent kept looping (E group, RC1 12:53).
    Chosen form: explicit --workspace passthrough (not AUTOLEARN_BASE
    env passthrough) — visible in ps output, honoured even if the child
    environment is scrubbed, and identical whether the parent was
    started with --workspace or AUTOLEARN_BASE. BASE here is the
    module global main() already rebound for this process.
    """
    return [sys.executable, __file__, "--workspace", str(BASE), *cmd]


def cmd_run_loop(args):
    """Autonomous learning loop: expand -> step until the queue drains ->
    repeat while expansion yields new work and budget remains. Each round is
    driven by the real CLI (subprocess), so checkpoint persistence is exercised.
    No manual expand/step calls are needed between rounds. Stops on budget,
    low yield, tool block, or max rounds. Human interventions (if any) must be
    recorded by the driver in INTERVENTIONS.md inside the run dir.
    R4 (tasks 2.2-2.4):
    - Per-round ledger (runs/<run>/rounds.jsonl): expected benefit, actual
      knowledge increment, practice passes/failures with reasons, resources
      (wall time, steps, cost known/UNKNOWN).
    - Budget/standard protection: the contract + ledger are frozen at loop
      start (sha256 + frozen copies in the run dir). Every round re-reads
      them from disk; a mid-run raise of the budget or lowering of the
      grading standard is REFUSED (frozen copies restored, event logged)
      and the loop continues under the original contract.
    - Model identity: every round records the executor version and the
      driver-declared model label (--model-label). Strategy changes
      (config/method adjustments, --strategy-note) are recorded separately
      from weight changes: this system has no fine-tuning, so weights are
      always constant — a strategy change is never a weight change.
    R7 (task 6, segmented runs): --segment-steps N caps the steps THIS
    invocation executes. When the cap is spent with work remaining under
    the frozen contract, the run pauses as SEGMENT_END (checkpoint
    segment_history records the boundary); re-invoking run-loop on the
    same run resumes it as the next segment under the SAME frozen
    contract and cumulative budgets (steps used, wall from the original
    started_at). A run whose goals are met keeps its real terminal
    reason (GOAL_COVERED etc.) — the segment cap never overrides it."""
    import subprocess as _sp, time as _time
    run_dir, contract, ledger, ckpt = _load_run(args.run)
    # RC1-D: a PAUSED run is refused only for a genuinely terminal
    # stop reason; SEGMENT_END (the only PAUSED reason) resumes below.
    if ckpt.get("state") in ("TERMINATED", "PAUSED") and ckpt.get("stop_reason") not in ("QUEUE_EMPTY", "GOAL_UNCOVERED", "SEGMENT_END", None):
        print(json.dumps({"ok": False, "error": f"run is terminated: {ckpt.get('stop_reason')}"}, ensure_ascii=False))
        return 2
    if args.segment_steps is not None and args.segment_steps <= 0:
        print(json.dumps({"ok": False, "error": "--segment-steps must be a positive step count"}, ensure_ascii=False))
        return 2
    # R5 (task 2): stamp the measured host capabilities on the run. The
    # report and the round records carry host_mode / degraded so a reader
    # sees the mode this run actually ran under — never an assumption.
    # The snapshot is live only when the contract actually authorizes
    # public-web research; a local-only run must not cause egress here.
    _host = hostcap_api.snapshot(
        live=("web-search" in (contract.get("tool_allowlist") or [])
              and contract.get("data_scope") == "PUBLIC_ONLY"))
    # R7 segmented resume: a SEGMENT_END run continues as the next segment
    # of the SAME run under the SAME frozen contract — budgets stay
    # cumulative (steps used, and wall time from the original started_at).
    # Only the segment counter moves; nothing is re-authorized.
    _resumed_segment = None
    strategy_notes = list(args.strategy_note or [])
    with domain_txn(run_dir, base=BASE):
        run_dir, contract, ledger, ckpt = _load_run(args.run)
        # freeze the contract + ledger limits: the loop runs under these, nothing
        # else. The contract is static (whole-file fingerprint). The ledger is a
        # LIVE counter: only its LIMITS are frozen — legitimate step progress in
        # `used` must never be rewound by a restore.
        frozen_contract = (run_dir / "contract.json").read_bytes()
        frozen_ledger = (run_dir / "ledger.json").read_bytes()
        frozen_fp = {"contract": sha256_text(frozen_contract.decode("utf-8")),
                     "ledger_limits": sha256_text(json.dumps(
                         json.loads(frozen_ledger.decode("utf-8"))["limits"],
                         ensure_ascii=False, sort_keys=True))}
        ckpt["contract_fingerprint"] = frozen_fp
        ckpt["executor_version"] = EXECUTOR_VERSION
        ckpt["model_label"] = args.model_label
        ckpt["host_mode"] = _host["host_mode"]
        ckpt["host_degraded"] = _host["degraded"]
        ckpt["hostcap_probed_at"] = _host["probed_at"]
        if ckpt.get("stop_reason") == "SEGMENT_END":
            ckpt["segment"] = ckpt.get("segment", 1) + 1
            _resumed_segment = ckpt["segment"]
            ckpt.pop("segment_end", None)
            ckpt["stop_reason"] = None
            ckpt["state"] = "ACTIVE"
        if strategy_notes:
            ckpt.setdefault("strategy_changes", []).extend(
                [{"at": now_iso(), "note": n} for n in strategy_notes])
        _start_evs = [("loop_start", {"executor_version": EXECUTOR_VERSION,
                                      "model_label": args.model_label, "strategy_notes": strategy_notes,
                                      "segment": ckpt.get("segment", 1),
                                      "resumed_segment": _resumed_segment,
                                      "segment_steps": args.segment_steps,
                                      "weight_change": "none - no fine-tuning in this system; weights constant"})]
        if _resumed_segment is not None:
            _start_evs.append(("segment_resumed", {"segment": _resumed_segment,
                                                   "reason": "run-loop re-invoked on a SEGMENT_END run; same frozen contract, cumulative budgets"}))
        _save_run_txn(
            run_dir, ckpt=ckpt, events=_start_evs,
            extra={
                "frozen-contract.json": frozen_contract.decode("utf-8"),
                "frozen-ledger.json": frozen_ledger.decode("utf-8"),
            },
        )
    tamper_refusals = 0
    wall = contract.get("wall_time_limit_s")
    start = _time.time()
    if ckpt.get("started_at"):
        try:
            start = datetime.fromisoformat(ckpt["started_at"]).timestamp()
        except Exception:
            pass
    deadline = start + wall if wall else None
    margin = min(30, max(0, wall // 4)) if wall else 30
    rounds = []
    model_rounds = 0  # R6: count of model-proposal attempts in this loop
    steps_this_invocation = 0  # R7: steps executed by THIS run-loop call
    segment_closed = False  # R7: True once this invocation closed a segment
    # RC1-D: consecutive step-subprocess failures in the drain loop
    # (E-group finding 12:53: a child that keeps exiting rc=1, e.g. "run
    # not found" when it does not inherit --workspace, used to spin the
    # drain loop until the wall budget — 9 min, step_index 0). After
    # MAX_CONSECUTIVE_CHILD_FAILURES the loop aborts to TOOL_BLOCKED.
    consecutive_child_failures = 0
    child_failure_abort = None  # set to a detail dict once the guard trips

    def _maybe_close_segment(rnd):
        """R7: close the segment (stop reason SEGMENT_END) — but only when
        the run would otherwise be ACTIVE, i.e. work genuinely remains
        under the frozen contract. A run whose goals are met (or whose
        budget is spent) keeps its real terminal reason instead."""
        nonlocal segment_closed
        with domain_txn(run_dir, base=BASE):
            _rd, _c, _l, _ck = _load_run(args.run)
            if classify_stop(_rd, _c, _l, _ck) != "ACTIVE":
                return False
            _ck["segment_end"] = True
            _ck.setdefault("segment_history", []).append(
                {"segment": _ck.get("segment", 1), "ended_at": now_iso(),
                 "steps_used": _l["used"]["steps"], "stop_reason": "SEGMENT_END"})
            _save_run_txn(_rd, ckpt=_ck,
                          events=[("segment_end", {"segment": _ck.get("segment", 1),
                                                   "round": rnd, "steps_used": _l["used"]["steps"],
                                                   "reason": "per-invocation step allowance spent; run paused, resumable by re-invoking run-loop"})])
        segment_closed = True
        return True

    for rnd in range(1, args.max_rounds + 1):
        # R4 integrity check (task 2.3): refuse mid-run budget raises /
        # standard lowerings, restore the frozen values, keep going.
        tamper_refusals += _integrity_check(run_dir, frozen_fp, frozen_contract,
                                            frozen_ledger, rnd)
        if deadline and _time.time() > deadline - margin:
            with domain_txn(run_dir, base=BASE):
                _rd, _c, _l, _ck = _load_run(args.run)
                _ck["wall_exhausted"] = True
                _save_run_txn(_rd, ckpt=_ck,
                              events=[("loop_stop", {"reason": "wall budget nearly exhausted", "round": rnd})])
            break
        if ledger["limits"].get("max_steps") is not None and ledger["used"]["steps"] >= ledger["limits"]["max_steps"]:
            log_event(run_dir, "loop_stop", reason="step budget exhausted", round=rnd)
            break
        # R7: per-invocation step allowance spent — close the segment
        # (paused, resumable) instead of burning the contract budget.
        if (args.segment_steps is not None
                and steps_this_invocation >= args.segment_steps
                and _maybe_close_segment(rnd)):
            break
        _rd, _c, _l, _ck = _load_run(args.run)
        _completed_before = len(_ck.get("completed_steps", []))
        _committed_before = set(_ck.get("knowledge_committed", []))
        _queue_before = len(_ck.get("queue", []))
        ex = _sp.run(_child_argv("expand", "--run", args.run),
                     capture_output=True, text=True, timeout=120)
        try:
            exd = json.loads(ex.stdout)
        except Exception:
            exd = {"generated": -1, "error": ex.stderr[-300:]}
        steps_this_round = 0
        while True:
            run_dir, contract, ledger, ckpt = _load_run(args.run)
            if not ckpt.get("queue"):
                break
            if deadline and _time.time() > deadline - margin:
                with domain_txn(run_dir, base=BASE):
                    _rd, _c, _l, _ck = _load_run(args.run)
                    _ck["wall_exhausted"] = True
                    _save_checkpoint(_rd, _ck)
                break
            if ledger["limits"].get("max_steps") is not None and ledger["used"]["steps"] >= ledger["limits"]["max_steps"]:
                break
            # R7: per-invocation step allowance spent — stop stepping;
            # the segment closes at the next round top (or after the loop).
            if (args.segment_steps is not None
                    and steps_this_invocation >= args.segment_steps):
                break
            st = _sp.run(_child_argv("step", "--run", args.run),
                         capture_output=True, text=True, timeout=300)
            steps_this_round += 1
            steps_this_invocation += 1
            try:
                std = json.loads(st.stdout)
            except Exception:
                std = {}
            if std.get("stop_reason") or st.returncode in (2, 3):
                break
            # RC1-D: a step child that exits abnormally executed no step
            # — rc 1 (uncaught exception, e.g. "run not found" without
            # --workspace), rc 4 (step fatal), or rc 0 without an ok
            # payload. It must not spin the drain loop forever: three
            # consecutive such failures abort the loop to TOOL_BLOCKED
            # (same threshold as classify_stop's tool_failures_consecutive).
            if st.returncode == 0 and std.get("ok") is True:
                consecutive_child_failures = 0
            else:
                consecutive_child_failures += 1
                log_event(run_dir, "step_subprocess_failed", round=rnd,
                          returncode=st.returncode,
                          consecutive_failures=consecutive_child_failures,
                          stderr_tail=(st.stderr or "")[-300:])
                if consecutive_child_failures >= 3:
                    child_failure_abort = {
                        "consecutive_failures": consecutive_child_failures,
                        "last_returncode": st.returncode,
                        "last_stderr": (st.stderr or "")[-300:],
                        "last_stdout": (st.stdout or "")[-300:]}
                    break
        _rd, _c, _l, _ck = _load_run(args.run)
        # R7: a round that executed steps made progress — it is not
        # low-yield, even when expand derived nothing new (expand 0 is
        # normal in a model-driven run: the model, not expand, supplies
        # the next work). Without this reset the streak would hit 2
        # mid-segment and classify_stop would report LOW_YIELD instead of
        # letting the segment close as SEGMENT_END.
        if steps_this_round > 0:
            with domain_txn(run_dir, base=BASE):
                _rd, _c, _l, _ck = _load_run(args.run)
                if _ck.get("low_yield_streak"):
                    _ck["low_yield_streak"] = 0
                    _save_checkpoint(_rd, _ck)
        new_steps = _ck.get("completed_steps", [])[_completed_before:]
        passes = [s for s in new_steps if s.get("result", {}).get("outcome") == "PASS"]
        failures = [{"step": s.get("step"), "kind": s.get("item", {}).get("kind"),
                     "reason": str(s.get("result", {}).get("summary", ""))[:200]}
                    for s in new_steps if s.get("result", {}).get("outcome") in ("FAIL", "TOOL_ERROR", "COST_GATE_REFUSED")]
        round_rec = {"round": rnd, "at": now_iso(),
                     "expected_benefit": {"expand_generated": exd.get("generated", -1),
                                          "queue_depth_at_round_start": _queue_before},
                     # R5 (task 4a): new_units counts DISTINCT new unit ids
                     # added this round (set difference), not the length
                     # delta of knowledge_committed — duplicate commits used
                     # to inflate it (R4 harp run: 9 counted, 6 real).
                     "knowledge_increment": {"new_units": len(set(_ck.get("knowledge_committed", [])) - _committed_before),
                                             "practice_passes": len(passes)},
                     "practice": {"passes": len(passes), "failures": failures},
                     "resources": {"wall_s": round(_time.time() - start, 1),
                                   "steps": steps_this_round,
                                   "cost_usd_known": 0.0, "cost_usd_unknown": True},
                     "executor_version": EXECUTOR_VERSION,
                     "model_label": args.model_label,
                     "host_mode": _ck.get("host_mode"),
                     "degraded": _ck.get("host_degraded", []),
                     "strategy_change": strategy_notes or "none",
                     "weight_change": "none - no fine-tuning in this system; weights constant",
                     "integrity": {"tamper_refusals_so_far": tamper_refusals}}
        rounds.append({"round": rnd, "expand_generated": exd.get("generated", -1),
                       "steps": steps_this_round,
                       "wall_elapsed_s": round(_time.time() - start, 1)})
        with domain_txn(run_dir, base=BASE):
            _existing_rounds = _read_regular_text_if_exists(run_dir / "rounds.jsonl")
            _round_line = json.dumps(round_rec, ensure_ascii=False, sort_keys=True) + "\n"
            _save_run_txn(run_dir, events=[("loop_round", dict(rounds[-1]))],
                          extra={"rounds.jsonl": _existing_rounds + _round_line})
        # RC1-D: the child-failure guard tripped — do not start another
        # round (no proposal wait, no further spawns); the post-loop
        # block records TOOL_BLOCKED.
        if child_failure_abort is not None:
            break
        if exd.get("generated", -1) == 0 and not ckpt.get("queue"):
            if not args.model_driven:
                break
            # R6 model-driven: queue drained but the loop is not over
            # until the goals say so. One model-proposal attempt per
            # round; a missing/timed-out proposal falls back to rule
            # expand and is recorded as such — never silent.
            _rd, _c, _l, _ck = _load_run(args.run)
            _stop = classify_stop(_rd, _c, _l, _ck)
            if _stop in ("TARGET_MET", "BUDGET_EXHAUSTED", "GOAL_COVERED"):
                break
            model_rounds += 1
            if model_rounds > args.max_model_rounds:
                log_event(run_dir, "loop_stop",
                          reason="max model-proposal rounds reached", round=rnd)
                break
            with domain_txn(run_dir, base=BASE):
                _rd, _c, _l, _ck = _load_run(args.run)
                _req = decision_api.build_decision_request(
                    _rd, _c, _l, _ck, domain_paths(_c["domain_id"])[0], rnd)
                _req_dir = Path(_rd) / "decision-requests"
                safe_mkdir(_req_dir, base=BASE)
                atomic_write(_req_dir / f"round-{rnd}.json", _req)
                log_event(run_dir, "decision_request", round=rnd,
                          path=str(_req_dir / f"round-{rnd}.json"))
            _pdir = Path(args.proposal_dir) if args.proposal_dir else (Path(_rd) / "proposals")
            _pfile = _pdir / f"round-{rnd}.json"
            _deadline = _time.time() + max(0, args.proposal_timeout_s)
            _found = None
            while _time.time() <= _deadline:
                if _pfile.exists():
                    _found = _pfile
                    break
                _time.sleep(2)
            if _found is not None:
                try:
                    _pdata = load_json(_found)
                    _tasks, _errs = decision_api.validate_proposal(_pdata)
                except Exception as e:
                    _tasks, _errs = [], [f"proposal unreadable: {e}"[:200]]
                if _errs:
                    decision_api.append_decision(_rd, {
                        "round": rnd, "source": "model",
                        "decision": "proposal REJECTED by validation; nothing enqueued",
                        "expected_benefit": "",
                        "actual_result": "rejected: " + "; ".join(_errs)[:400],
                        "feedback": "fix the validation errors and resubmit",
                        "next_strategy": "rule expand fallback this round",
                        "tasks_proposed": 0, "tasks_enqueued": 0,
                        "tasks_rejected": len(_errs),
                        "proposal_path": str(_found)})
                    log_event(run_dir, "proposal_rejected", round=rnd, errors=_errs[:3])
                    break
                _rd2, _c2, _l2, _ck2 = _load_run(args.run)
                _applied = _apply_proposal(_rd2, _c2, _l2, _ck2, _tasks, rnd,
                                           "model", proposal_path=str(_found))
                decision_api.append_decision(_rd2, {
                    "round": rnd, "source": "model",
                    "decision": f"model proposed {len(_tasks)} tasks; {_applied['enqueued']} enqueued",
                    "expected_benefit": "; ".join(t.get("expected_benefit", "") for t in _tasks)[:400],
                    "actual_result": "pending — tasks enqueued, not yet executed",
                    "feedback": "to be filled after the round runs",
                    "next_strategy": "run the queued tasks, then issue the next decision request",
                    "tasks_proposed": len(_tasks),
                    "tasks_enqueued": _applied["enqueued"],
                    "tasks_rejected": _applied["rejected_duplicate"],
                    "proposal_path": str(_found)})
                if _applied["enqueued"] == 0:
                    break
                # R7: a model proposal that enqueued new work is progress
                # too — reset the low-yield streak (see the steps reset
                # above); a model-driven loop that keeps receiving work
                # must not be stopped as LOW_YIELD.
                with domain_txn(run_dir, base=BASE):
                    _rd3, _c3, _l3, _ck3 = _load_run(args.run)
                    _ck3["low_yield_streak"] = 0
                    _save_checkpoint(_rd3, _ck3)
                continue
            # No proposal in time: rule-expand fallback, recorded.
            _ex2 = _sp.run(_child_argv("expand", "--run", args.run),
                           capture_output=True, text=True, timeout=120)
            try:
                _exd2 = json.loads(_ex2.stdout)
            except Exception:
                _exd2 = {"generated": -1}
            decision_api.append_decision(_rd, {
                "round": rnd, "source": "rule-fallback",
                "decision": (f"no model proposal within {args.proposal_timeout_s}s; "
                             f"rule expand fallback generated {_exd2.get('generated', -1)} tasks"),
                "expected_benefit": "rule expand only derives from gaps/failures/eval GAPs/prereqs",
                "actual_result": f"expand generated {_exd2.get('generated', -1)} tasks",
                "feedback": "fallback is weaker than a model proposal by design; see decision request for uncovered goals",
                "next_strategy": "finalize will record GOAL_UNCOVERED if goals remain uncovered",
                "tasks_proposed": 0, "tasks_enqueued": _exd2.get("generated", 0),
                "tasks_rejected": 0, "proposal_path": None})
            log_event(run_dir, "proposal_timeout_fallback", round=rnd,
                      expand_generated=_exd2.get("generated", -1))
            if not _exd2.get("generated"):
                break
            continue
    # R7: the rounds loop can also end by max_rounds with the segment
    # allowance spent — close the segment here instead of finalizing ACTIVE.
    # (Not on a child-failure abort: that run is TOOL_BLOCKED, not paused.)
    if (args.segment_steps is not None
            and steps_this_invocation >= args.segment_steps
            and not segment_closed
            and child_failure_abort is None):
        _maybe_close_segment(rounds[-1]["round"] if rounds else 0)
    # RC1-D: record the child-failure abort as an explicit terminal
    # state in the checkpoint BEFORE the finalize subprocess runs: the
    # finalize child itself may fail the same way (e.g. no --workspace),
    # so the checkpoint must already carry TOOL_BLOCKED. A successful
    # finalize re-derives TOOL_BLOCKED from tool_failures_consecutive
    # >= 3 — unless a step recorded a fatal_error, in which case it
    # reports FAILED instead. Either way the exit is an explicit
    # failure state, never a silent spin.
    if child_failure_abort is not None:
        with domain_txn(run_dir, base=BASE):
            _rd, _c, _l, _ck = _load_run(args.run)
            _ck["tool_failures_consecutive"] = max(_ck.get("tool_failures_consecutive", 0), 3)
            _ck["state"] = "TERMINATED"
            _ck["stop_reason"] = "TOOL_BLOCKED"
            _ck["child_failure_abort"] = child_failure_abort
            _save_run_txn(_rd, ckpt=_ck,
                          events=[("loop_stop", {"reason": "repeated step subprocess failures",
                                                 "consecutive_failures": child_failure_abort["consecutive_failures"],
                                                 "last_returncode": child_failure_abort["last_returncode"]})])
    fin = _sp.run(_child_argv("finalize", "--run", args.run),
                  capture_output=True, text=True, timeout=60)
    try:
        find = json.loads(fin.stdout)
    except Exception:
        find = {}
    _rd, _c, _l, _ck = _load_run(args.run)
    out = {"ok": True, "run": args.run, "rounds": rounds,
           "wall_elapsed_s": round(_time.time() - start, 1),
           # RC1-D: if the finalize child failed the same way the step
           # children did, report the checkpoint's recorded verdict
           # instead of None.
           "stop_reason": find.get("stop_reason") or _ck.get("stop_reason"),
           "child_failure_abort": child_failure_abort,
           "segment": _ck.get("segment", 1),
           "segment_history": _ck.get("segment_history", []),
           "steps_this_invocation": steps_this_invocation,
           "executor_version": EXECUTOR_VERSION,
           "model_label": args.model_label,
           "strategy_change": strategy_notes or "none",
           "weight_change": "none - no fine-tuning in this system; weights constant",
           "tamper_refusals": tamper_refusals,
           "rounds_ledger": str(run_dir / "rounds.jsonl")}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0

# ---------------------------------------------------------------- portable knowledge packages (R5, task 3)
def cmd_export_pack(args):
    """Export a domain to a portable kpack zip (manifest + sha256 list)."""
    try:
        rep = kpack_api.export_pack(args.domain, args.out,
                                    executor_version=EXECUTOR_VERSION,
                                    light=getattr(args, "light", False))
    except Exception as e:
        print(json.dumps({"ok": False, "error": f"export failed: {e}"[:300]}, ensure_ascii=False))
        return 2
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0


def cmd_import_pack(args):
    """Import a kpack zip into a target domain (version + hash verified;
    revocations propagate; nothing is silently overwritten)."""
    try:
        rep = kpack_api.import_pack(args.pack, args.domain,
                                    expected_revision=args.expected_revision)
    except kpack_api.PackError as e:
        print(json.dumps({"ok": False, "error": str(e)[:500]}, ensure_ascii=False))
        return 2
    except Exception as e:
        print(json.dumps({"ok": False, "error": f"import failed: {e}"[:300]}, ensure_ascii=False))
        return 2
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0


def cmd_retest_pack(args):
    """Capability re-test after a model change. The report keeps TWO
    measurements strictly separate (R6-C1 item 5) — they can disagree, and
    conflating them was the R5 gap ("retest delta 0.0" read as if the new
    model had been tested, when no new model had answered anything):

    (A) package_integrity — did the PACKAGE survive the move, measured
        deterministically from the stored package (tag re-measurement,
        not fresh answers):
          (1) blind-bank sanity: grade_blind perfect (100.0) / wrong (0.0)
              — a public grader smoke check ONLY, never a capability
              claim. When the blind bank cannot run in this workspace it
              is reported as skipped (RC1 V-fix).
          (2) import coverage: the package's knowledge ids landed in the
              target without conflicts (from the import report — the
              same parse that was verified, never a second open).
          (3) packaged tests are NEVER re-derived or executed on import:
              a pack is untrusted input, so test re-derivation is
              reported as skipped_untrusted_package_tests.
    (B) fresh_model_capability — did the NEW MODEL answer the bank well,
        measured ONLY from fresh answers the new model actually produced
        (grade-live over --set-id with --fresh-answers; --baseline-answers
        gives the old model's fresh answers for the delta). Without
        --fresh-answers the section reports status "not_measured" and no
        fresh delta is claimed. No deterministic capability field is
        asserted: score_delta_model_change is null — a tag change cannot
        be measured without fresh answers."""
    import subprocess as _sp
    try:
        imp = kpack_api.import_pack(args.pack, args.domain)
    except kpack_api.PackError as e:
        print(json.dumps({"ok": False, "error": str(e)[:500]}, ensure_ascii=False))
        return 2
    except Exception as e:
        print(json.dumps({"ok": False, "error": f"import failed: {e}"[:300]}, ensure_ascii=False))
        return 2
    src_domain = imp.get("source_domain")
    def _run(cmd):
        r = _sp.run(cmd, capture_output=True, text=True, timeout=180)
        try:
            return json.loads(r.stdout)
        except Exception:
            return {"error": (r.stderr or r.stdout)[-300:], "returncode": r.returncode}
    gb = Path(__file__).resolve().parent / "grade_blind.py"
    def _ans_path(p):
        pp = Path(p)
        return str(pp if pp.is_absolute() else BASE / pp)
    perfect = _run([sys.executable, str(gb), _ans_path(args.perfect_answers)])
    wrong = _run([sys.executable, str(gb), _ans_path(args.wrong_answers)])
    # RC1 V-fix: the blind bank may be absent in the receiving workspace
    # (sealed material is not shipped, and a bare workspace has no blind/
    # answers at all). A null grade is "cannot check", never "failed":
    # report it as skipped and let `preserved` rest only on the
    # checkable components. When the bank IS present, the old rule
    # (perfect 100.0 and wrong 0.0) still applies in full.
    blind_available = (perfect.get("total") is not None
                       and wrong.get("total") is not None)
    blind_ok = (blind_available and perfect.get("total") == 100.0
                and wrong.get("total") == 0.0)
    blind_reason = None
    if not blind_available:
        blind_reason = ("blind-bank grading unavailable in this workspace "
                        "(no blind/ answers or grade_blind could not run); "
                        "blind-bank smoke check skipped, not counted in preserved")
    aud = _run(_child_argv("audit", "--domain", args.domain))
    # (2) import coverage from the import report (the same verified parse;
    # the pack is never re-opened): every knowledge id the package carried
    # must now exist in the target, and no conflict may have been kept.
    _, _, kpath = domain_paths(args.domain)
    tgt_ids = {json.loads(ln).get("knowledge_id") for ln in
               kpath.read_text(encoding="utf-8").splitlines() if ln.strip()}
    pkg_ids = set(imp.get("imported", [])) | set(imp.get("skipped_already_present", []))
    coverage_missing = sorted(k for k in pkg_ids if k not in tgt_ids)
    conflicts = imp.get("conflicts_target_kept", [])
    # (3) packaged tests are untrusted input: they are never re-derived
    # or executed here.
    test_rederivation = {"status": "skipped_untrusted_package_tests",
                         "validated_checked": 0, "rederived_ok": 0,
                         "failed": []}
    package_integrity = {
        "kind": "tag_remeasurement",
        "note": ("Deterministic re-measurement of the STORED package under a "
                 "new model label. It proves the package survived the move; "
                 "it does NOT measure the new model's fresh answers — see "
                 "fresh_model_capability. Imported units are informational "
                 "CANDIDATEs; package test records are never executed."),
        "blind_bank": {"status": "smoke-checked" if blind_available else "skipped",
                       "scope": "public grader smoke check only — not a capability claim",
                       "reason": blind_reason,
                       "perfect_total": perfect.get("total"),
                       "wrong_total": wrong.get("total"),
                       "n_items": perfect.get("n_items")},
        "unit_preservation": {"package_units": imp.get("package_unit_count"),
                              "imported": len(imp.get("imported", [])),
                              "skipped_already_present": len(imp.get("skipped_already_present", [])),
                              "conflicts": len(conflicts),
                              "coverage_missing": coverage_missing,
                              "preserved": (not coverage_missing and not conflicts)},
        "test_rederivation": test_rederivation,
        "audit_summary": aud.get("summary"),
        "preserved": (not coverage_missing and not conflicts
                      and (not blind_available or blind_ok)),
    }
    # --- (B) fresh-model capability: only from fresh answers -----------
    fresh_domain = getattr(args, "fresh_domain", None) or src_domain
    fresh = {"kind": "fresh_answers", "set_id": args.set_id,
             "domain": fresh_domain, "model_after": args.model_after,
             "model_before": args.model_before}
    if getattr(args, "fresh_answers", None):
        gl = _run(_child_argv("grade-live",
                   "--set-id", args.set_id, "--domain", fresh_domain,
                   "--answers", _ans_path(args.fresh_answers)))
        if gl.get("ok"):
            fresh["status"] = "measured"
            fresh["fresh_average"] = gl.get("average")
            fresh["fresh_per_item"] = [
                {"id": it.get("id"), "type": it.get("type"),
                 "score": it.get("score")} for it in gl.get("items", [])]
        else:
            fresh["status"] = "error"
            fresh["error"] = str(gl.get("error", gl))[:300]
        if getattr(args, "baseline_answers", None):
            bl = _run(_child_argv("grade-live",
                       "--set-id", args.set_id, "--domain", fresh_domain,
                       "--answers", _ans_path(args.baseline_answers)))
            if bl.get("ok"):
                fresh["baseline_average"] = bl.get("average")
                if fresh.get("fresh_average") is not None:
                    fresh["delta"] = round(
                        fresh["fresh_average"] - bl["average"], 1)
            else:
                fresh["baseline_error"] = str(bl.get("error", bl))[:300]
        if "delta" not in fresh:
            fresh["delta"] = None
            fresh["delta_note"] = ("no baseline fresh answers supplied; pass "
                                   "--baseline-answers for a fresh-model delta")
    else:
        fresh["status"] = "not_measured"
        fresh["reason"] = ("no fresh answers supplied: the new model never "
                           "answered the bank in this run. Pass --fresh-answers "
                           "<grade-live answers file for --set-id> to measure "
                           "fresh-model capability; a 0.0 tag delta in "
                           "package_integrity is NOT a fresh-model result.")
        fresh["fresh_average"] = None
        fresh["delta"] = None
    rep = {"ok": True, "pack": args.pack, "domain": args.domain,
           "source_domain": src_domain,
           "model_before": args.model_before, "model_after": args.model_after,
           "import": {"imported": len(imp.get("imported", [])),
                      "skipped": len(imp.get("skipped_already_present", [])),
                      "conflicts": len(imp.get("conflicts_target_kept", [])),
                      "revocations_applied": imp.get("revocations_applied", [])},
           "package_integrity": package_integrity,
           "fresh_model_capability": fresh,
           # --- kept verbatim for the R5 kpack verification -------------
           "blind_bank": package_integrity["blind_bank"],
           "unit_preservation": package_integrity["unit_preservation"],
           "test_rederivation": package_integrity["test_rederivation"],
           "audit_summary": aud.get("summary"),
           "score_delta_model_change": None,
           "score_delta_fresh_model": fresh.get("delta"),
           "delta_basis": ("score_delta_model_change is null: no deterministic "
                           "capability delta is asserted — packaged tests are "
                           "untrusted and are never re-executed, and a tag "
                           "change alone cannot be measured without fresh "
                           "answers. The fresh-model delta is "
                           "score_delta_fresh_model (section "
                           "fresh_model_capability) and is null unless fresh "
                           "answers were supplied."),
           "retested_at": now_iso()}
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    atomic_write(DOMAINS / args.domain / f"retest-pack-{stamp}.json", rep)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0


# ---------------------------------------------------------------- first-run gate (RC1-GATE)
def cmd_first_run(args):
    """Run the mandatory first-run flow (core/firstrun.py). Exit 0 when
    the workspace is initialized, 2 otherwise."""
    return firstrun_api.run_first_run(
        executor_version=EXECUTOR_VERSION, lang=getattr(args, "lang", None),
        reconfigure=getattr(args, "reconfigure", False))


def cmd_first_run_status(_args):
    """Read-only first-run status query: never writes, never installs."""
    return firstrun_api.first_run_status()


def main():
    p = argparse.ArgumentParser(prog="autolearn")
    # R8-A: explicit workspace selection. Same effect as AUTOLEARN_BASE;
    # the env var is the canonical route for fresh processes (import-time),
    # this flag rebinds the already-imported constants for this process.
    p.add_argument("--workspace", default=None,
                   help="workspace root (default: $AUTOLEARN_BASE or ~/workspace/autolearn)")
    sub = p.add_subparsers(dest="cmd", required=True)
    pr_ = sub.add_parser("probe"); pr_.add_argument("--no-live", action="store_true", help="skip the public network fetch and the live web_search tier (reported unknown, no egress opened)")
    sub.add_parser("standards")
    v = sub.add_parser("validate"); v.add_argument("contract")
    c = sub.add_parser("create-run"); c.add_argument("contract"); c.add_argument("--run-id"); c.add_argument("--force", action="store_true")
    i = sub.add_parser("ingest"); i.add_argument("--seed-id", required=True); i.add_argument("--kind", required=True, choices=["video", "paper", "audio", "web", "local"]); i.add_argument("--source", required=True); i.add_argument("--deadline-epoch", type=float, default=None)
    cm = sub.add_parser("commit"); cm.add_argument("--domain", required=True); cm.add_argument("--unit", required=True); cm.add_argument("--expected-revision", type=int)
    k = sub.add_parser("knowledge"); k.add_argument("--domain", required=True); k.add_argument("--zone")
    s = sub.add_parser("step"); s.add_argument("--run", required=True)
    e = sub.add_parser("enqueue"); e.add_argument("--run", required=True); e.add_argument("--item", required=True); e.add_argument("--priority", type=int, default=5); e.add_argument("--source", default="user")
    cx = sub.add_parser("cancel"); cx.add_argument("--run", required=True); cx.add_argument("--reason")
    st = sub.add_parser("status"); st.add_argument("--run", required=True)
    ev = sub.add_parser("eval"); ev.add_argument("--run", required=True); ev.add_argument("--set-id", required=True); ev.add_argument("--mode", default="C", choices=["A", "B", "C"])
    pb = sub.add_parser("publish"); pb.add_argument("--domain", required=True); pb.add_argument("--status", required=True, choices=["CANDIDATE", "REVIEWED", "PUBLISHED", "REVOKED"]); pb.add_argument("--approved", action="store_true")
    ap = sub.add_parser("apply"); ap.add_argument("--domain", required=True); ap.add_argument("--task", required=True); ap.add_argument("--terms", nargs="+", required=True)
    rp = sub.add_parser("report"); rp.add_argument("--run", required=True)
    ex = sub.add_parser("expand"); ex.add_argument("--run", required=True)
    cp = sub.add_parser("compare"); cp.add_argument("--domain", required=True); cp.add_argument("--set-id", required=True)
    au = sub.add_parser("audit"); au.add_argument("--domain", required=True)
    fi = sub.add_parser("finalize"); fi.add_argument("--run", required=True)
    rg = sub.add_parser("regress"); rg.add_argument("--domain", required=True)
    gl = sub.add_parser("grade-live"); gl.add_argument("--set-id", required=True); gl.add_argument("--answers", required=True); gl.add_argument("--group", default=""); gl.add_argument("--domain", default="jrpg-orchestration")
    xp = sub.add_parser("export-pack"); xp.add_argument("--domain", required=True); xp.add_argument("--out", required=True); xp.add_argument("--light", action="store_true", default=False, help="light package: units, zones and revocations only, no seed manifest or passed-test records; VALIDATED units are downgraded on import (RC1-B)")
    ip = sub.add_parser("import-pack"); ip.add_argument("--pack", required=True); ip.add_argument("--domain", required=True); ip.add_argument("--expected-revision", type=int, default=None)
    rt = sub.add_parser("retest-pack"); rt.add_argument("--pack", required=True); rt.add_argument("--domain", required=True); rt.add_argument("--set-id", default="kirby-holdout-001"); rt.add_argument("--perfect-answers", default="blind/answers-perfect.json"); rt.add_argument("--wrong-answers", default="blind/answers-wrong.json"); rt.add_argument("--model-before", default="UNKNOWN (driver did not declare)"); rt.add_argument("--model-after", default="UNKNOWN (driver did not declare)"); rt.add_argument("--fresh-answers", default=None, help="grade-live answers file the NEW model actually produced for --set-id; without it fresh-model capability is reported not_measured, never inferred from the tag delta"); rt.add_argument("--baseline-answers", default=None, help="grade-live answers file the OLD model produced for --set-id; enables the fresh-model delta"); rt.add_argument("--fresh-domain", default=None, help="domain the --set-id holdout belongs to; defaults to the package source domain")
    rl = sub.add_parser("run-loop"); rl.add_argument("--run", required=True); rl.add_argument("--max-rounds", type=int, default=5)
    rl.add_argument("--model-label", default="UNKNOWN (driver did not declare)")
    rl.add_argument("--strategy-note", action="append", default=[])
    rl.add_argument("--model-driven", action="store_true",
                    help="R6: when a round drains the queue, write a decision request and wait for a model proposal (proposals/round-N.json) before falling back to rule expand")
    rl.add_argument("--proposal-dir", default=None,
                    help="directory holding round-N.json proposals (default: runs/<run>/proposals)")
    rl.add_argument("--proposal-timeout-s", type=int, default=30,
                    help="seconds to wait for a proposal file before rule-expand fallback")
    rl.add_argument("--max-model-rounds", type=int, default=3,
                    help="max model-proposal attempts per run-loop invocation")
    rl.add_argument("--segment-steps", type=int, default=None,
                    help="R7: per-invocation step allowance for segmented runs; "
                    "when spent the run pauses as SEGMENT_END (resumable by "
                    "re-invoking run-loop on the same frozen contract); "
                    "omit for a single-invocation run up to the contract budget")
    dr = sub.add_parser("decision-request"); dr.add_argument("--run", required=True); dr.add_argument("--round", type=int, default=None)
    sp = sub.add_parser("submit-proposal"); sp.add_argument("--run", required=True); sp.add_argument("--proposal", required=True); sp.add_argument("--round", type=int, default=None); sp.add_argument("--decision", default=None)
    pr = sub.add_parser("promote"); pr.add_argument("--domain", required=True); pr.add_argument("--knowledge-id", required=True); pr.add_argument("--expected-revision", type=int, default=None); pr.add_argument("--evidence-verdicts", default=None, help="R7-B: JSON file with kind-tagged evidence verdicts for the single-authoritative-norm path (honoured only when the unit opts in)")
    qz = sub.add_parser("quarantine"); qz.add_argument("--domain", required=True); qz.add_argument("--knowledge-id", required=True); qz.add_argument("--reason")
    rv = sub.add_parser("revoke"); rv.add_argument("--domain", required=True); rv.add_argument("--knowledge-id", required=True); rv.add_argument("--reason", required=True)
    tc = sub.add_parser("transfer-check"); tc.add_argument("--evidence", required=True, help="R8-B: JSON file with a transfer_evidence record (or list); verifies sealed / retrieval-zero-hit / generation evidence (core/transfer.py)")
    fr = sub.add_parser("first-run"); fr.add_argument("--lang", default=None, choices=["en", "zh"], help="question language (default: from LANG/LC_ALL; en_ -> English, otherwise Chinese)"); fr.add_argument("--reconfigure", action="store_true", help="lock the current receipt and answer the first-run prompt again (remedy for a stale receipt)")
    sub.add_parser("first-run-status")
    args = p.parse_args()
    if getattr(args, "workspace", None):
        # R8-A: rebind the workspace for this process (see --workspace).
        # set_base() propagates to core.domain/hostcap/kpack; rebind this
        # module's own imported copies as well.
        import core.ioutil as _ioutil
        _ioutil.set_base(args.workspace)
        for _n in ("BASE", "RUNS", "DOMAINS", "CONTRACTS", "SEEDS",
                   "HOLDOUT", "LOGS", "ADAPTERS"):
            globals()[_n] = getattr(_ioutil, _n)
    # RC1-GATE: mandatory first-run gate at the main() dispatch layer.
    # Every command passes through here, including run-loop children
    # re-invoked via _child_argv (they carry --workspace and are
    # re-checked); in-process cmd_* calls bypass only by design.
    # Managed-namespace failures — in the gate AND in the command — are
    # a clean refusal (JSON, exit 2), never a traceback or a write
    # outside the workspace.
    try:
        if args.cmd in firstrun_api.LOCKED_COMMANDS:
            _block = firstrun_api.gate_check(args.cmd, args)
            if _block is not None:
                _code, _msg = _block
                print(_msg, file=sys.stderr)
                return _code
        fn = {"probe": cmd_probe, "standards": cmd_standards, "validate": cmd_validate, "create-run": cmd_create_run,
              "ingest": cmd_ingest, "commit": cmd_commit, "knowledge": cmd_knowledge,
              "step": cmd_step, "enqueue": cmd_enqueue, "cancel": cmd_cancel,
              "status": cmd_status, "eval": cmd_eval, "publish": cmd_publish,
              "apply": cmd_apply, "report": cmd_report, "expand": cmd_expand,
              "compare": cmd_compare, "audit": cmd_audit, "finalize": cmd_finalize,
              "promote": cmd_promote, "run-loop": cmd_run_loop, "regress": cmd_regress,
              "decision-request": cmd_decision_request,
              "submit-proposal": cmd_submit_proposal,
              "grade-live": cmd_grade_live, "quarantine": cmd_quarantine,
              "revoke": cmd_revoke, "export-pack": cmd_export_pack,
              "transfer-check": cmd_transfer_check,
              "import-pack": cmd_import_pack, "retest-pack": cmd_retest_pack,
              "first-run": cmd_first_run,
              "first-run-status": cmd_first_run_status}[args.cmd]
        return fn(args)
    except WorkspacePathError as e:
        print(json.dumps({"ok": False,
                          "error": f"managed-path refusal: {e}"},
                         ensure_ascii=False))
        return 2

if __name__ == "__main__":
    raise SystemExit(main())
