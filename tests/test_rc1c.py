"""RC1 group C tests: transfer verification (migration check).

1. Corpus snapshots: freeze a byte-identical pre-attempt copy of the
   corpus, verify its integrity (tamper -> fail), and refuse a dest
   inside the corpus.
2. R8 reproduction: the v1/v2 retrieval-zero-hit records that
   re-validated as invalid (self-reference: the migration unit the
   attempt itself committed to domains/jrpg-orchestration/
   knowledge.jsonl) validate against a pre-attempt snapshot, and still
   fail WITHOUT a snapshot (negative control: a real self-reference is
   still caught, not waved through).
3. Sealed mtime root cause: the v2 sealed file's hash matches its
   record (content unchanged); its mtime is 16.387 ms after a
   second-truncated sealed_at, and the same record with a
   full-precision sealed_at validates. make_sealed_record records full
   precision.
4. TRANSFERRED gate default ON (RC1-C decision): a self-asserted
   transfer no longer lifts a goal without an explicit
   require_verified_transfer=false opt-out; verified evidence does.
5. Real domains are never written by this file (hash guard).

Scratch state lives under rc1-work/group-c/tmp/ (never shared /tmp,
never the real domains). Run: python3 tests/test_rc1c.py
Exit 0 = all pass. Cost UNKNOWN (no model calls).
"""
import hashlib
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

BASE = Path.home() / "workspace/autolearn"
sys.path.insert(0, str(BASE))
from core import decision as D
from core import transfer as TR

FAILURES = []
TMP = BASE / "rc1-work/group-c/tmp"
SCRATCH = TMP / "repro-base"          # a self-contained mini-workspace
SNAP = SCRATCH / "snapshots" / "pre-attempt"
REAL_KNOW = BASE / "domains/jrpg-orchestration/knowledge.jsonl"
V1_LINE_NO = 128                      # 1-indexed, k-wormhole-v1-common-tone::fact-check-2
V2_LINE_NO = 151                      # 1-indexed, k-wormhole-v2-common-tones3::fact-check-2


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f" | {detail}" if detail else ""))
    if not cond:
        FAILURES.append(name)


def sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


# --- real-domain hash guard (read-only check, §5) -----------------------
real_before = {d: sha256(BASE / f"domains/{d}/knowledge.jsonl")
               for d in ("jrpg-orchestration", "velmora")}

# --- scratch corpus ------------------------------------------------------
if SCRATCH.exists():
    shutil.rmtree(SCRATCH)
for root in ("domains", "runs", "seeds", "contracts"):
    (SCRATCH / root).mkdir(parents=True)
(SCRATCH / "evidence-logs").mkdir(parents=True)
real_lines = REAL_KNOW.read_text(encoding="utf-8").splitlines()
v1_line = real_lines[V1_LINE_NO - 1]
v2_line = real_lines[V2_LINE_NO - 1]
assert json.loads(v1_line)["knowledge_id"] == "k-wormhole-v1-common-tone::fact-check-2", v1_line[:120]
assert json.loads(v2_line)["knowledge_id"] == "k-wormhole-v2-common-tones3::fact-check-2", v2_line[:120]
assert "Dmin11" in v1_line and "Abmin11" in v1_line
assert "Bmin11" in v2_line and "Fmin11" in v2_line
# Pre-attempt corpus: the real domain file WITHOUT the two lines the
# attempts themselves committed (that is exactly the self-reference).
pre_lines = [ln for i, ln in enumerate(real_lines, 1)
             if i not in (V1_LINE_NO, V2_LINE_NO)]
(SCRATCH / "domains/jrpg-orchestration").mkdir(parents=True)
(SCRATCH / "domains/jrpg-orchestration/knowledge.jsonl").write_text(
    "\n".join(pre_lines) + "\n", encoding="utf-8")
# Retrieval logs live OUTSIDE the corpus roots (as R8-E kept them in
# r8-work/group-e/): a log names the query terms, so a log inside the
# corpus would make every snapshot grep hit itself.
for name in ("transfer-v1-retrieval.log", "transfer-v2-retrieval.log"):
    shutil.copy(BASE / f"r8-work/group-e/{name}",
                SCRATCH / "evidence-logs" / name)


def retrieval_rec(terms, log, snapshot=None, snapshot_sha256=None):
    rec = {"kind": "retrieval-zero-hit", "query_terms": terms,
           "corpus": ["domains", "runs", "seeds", "contracts"],
           "log_path": f"evidence-logs/{log}"}
    if snapshot is not None:
        rec["snapshot_dir"] = snapshot
    if snapshot_sha256 is not None:
        rec["snapshot_sha256"] = snapshot_sha256
    return rec


V1_TERMS = ["Dmin11", "Abmin11"]
V2_TERMS = ["Bmin11", "Fmin11"]

# ---------------------------------------------------------------- §1 snapshot mechanics
print("== §1 corpus snapshot: freeze / verify / tamper ==")
dest, man = TR.freeze_corpus_snapshot(SCRATCH, None, SNAP, label="rc1c-repro")
check("1.1 freeze writes manifest with full-precision frozen_at",
      man["schema"] == "autolearn-corpus-snapshot/v1"
      and "." in man["frozen_at"] and man["frozen_at"].endswith("+00:00")
      and len(man["files"]) >= 1 and man["snapshot_sha256"],
      f"frozen_at={man['frozen_at']} files={len(man['files'])}")
check("1.2 manifest per-file sha256 matches the copied bytes",
      all(sha256(SNAP / f["rel"]) == f["sha256"] for f in man["files"]),
      f"{len(man['files'])} files re-hashed")
ok, probs, _ = TR.verify_corpus_snapshot(SNAP)
check("1.3 untouched snapshot verifies", ok is True, str(probs))
# tamper: one byte in a snapshot copy
tampered = SNAP.parent / "tampered"
shutil.copytree(SNAP, tampered)
kp = tampered / "domains/jrpg-orchestration/knowledge.jsonl"
data = kp.read_bytes()
kp.write_bytes(data[:100] + b"X" + data[101:])
ok, probs, _ = TR.verify_corpus_snapshot(tampered)
check("1.4 one-byte change in a snapshot copy fails verification",
      ok is False and any("changed after freezing" in p for p in probs), str(probs))
# tamper: edit the manifest itself
tampered2 = SNAP.parent / "tampered2"
shutil.copytree(SNAP, tampered2)
m2 = json.loads((tampered2 / "manifest.json").read_text())
m2["files"][0]["sha256"] = "0" * 64
(tampered2 / "manifest.json").write_text(json.dumps(m2, indent=2))
ok, probs, _ = TR.verify_corpus_snapshot(tampered2)
check("1.5 edited manifest fails verification (hash mismatch)",
      ok is False and any("hash mismatch" in p for p in probs), str(probs))
# extra unlisted file
tampered3 = SNAP.parent / "tampered3"
shutil.copytree(SNAP, tampered3)
(tampered3 / "domains" / "planted.txt").write_text("Dmin11 Abmin11\n")
ok, probs, _ = TR.verify_corpus_snapshot(tampered3)
check("1.6 unlisted file inside a snapshot fails verification",
      ok is False and any("unlisted file" in p for p in probs), str(probs))
try:
    TR.freeze_corpus_snapshot(SCRATCH, None, SCRATCH / "domains" / "snap-in-corpus")
    check("1.7 snapshot dest inside a corpus root is refused", False, "no error raised")
except ValueError as e:
    check("1.7 snapshot dest inside a corpus root is refused", True, str(e))
try:
    TR.freeze_corpus_snapshot(SCRATCH, None, SNAP)
    check("1.8 freeze into a non-empty dir is refused", False, "no error raised")
except ValueError as e:
    check("1.8 freeze into a non-empty dir is refused", True, str(e))
r = subprocess.run([sys.executable, "-m", "core.transfer", "freeze",
                    "--dest", str(SCRATCH / "snapshots" / "cli-freeze"),
                    "--label", "rc1c-cli"],
                   cwd=str(BASE), capture_output=True, text=True, timeout=120)
check("1.9 `python -m core.transfer freeze` CLI works",
      r.returncode == 0 and json.loads(r.stdout).get("ok") is True,
      (r.stdout + r.stderr)[-300:])
# NOTE: 1.9 froze the REAL base (cwd=BASE, no --base). It writes only
# under rc1-work/group-c/tmp (the --dest path is absolute, outside the
# corpus roots), so no real domain is touched; the hash guard in §5
# proves it.

# ---------------------------------------------------------------- §2 R8 reproduction
print("== §2 R8 self-reference reproduction, with and without snapshot ==")
live_know = SCRATCH / "domains/jrpg-orchestration/knowledge.jsonl"
v1_ev_snap = retrieval_rec(V1_TERMS, "transfer-v1-retrieval.log",
                           snapshot="snapshots/pre-attempt",
                           snapshot_sha256=man["snapshot_sha256"])
v1_ev_live = retrieval_rec(V1_TERMS, "transfer-v1-retrieval.log")
# Pre-attempt state (nothing committed yet): both forms pass.
ok, probs, kinds = TR.validate_unseen_evidence(v1_ev_snap, base=SCRATCH)
check("2.1 pre-attempt: v1 retrieval + snapshot validates",
      ok is True, str(probs))
ok, probs, kinds = TR.validate_unseen_evidence(v1_ev_live, base=SCRATCH)
check("2.2 pre-attempt: v1 retrieval without snapshot also validates",
      ok is True, str(probs))
# Simulate the attempt: commit the migration units to the LIVE domain
# file, exactly as the R8 runs did (same lines, same terms).
with open(live_know, "a", encoding="utf-8") as f:
    f.write(v1_line + "\n")
    f.write(v2_line + "\n")
ok, probs, kinds = TR.validate_unseen_evidence(v1_ev_snap, base=SCRATCH)
check("2.3 post-commit: v1 retrieval + pre-attempt snapshot still validates",
      ok is True, str(probs))
ok, probs, kinds = TR.validate_unseen_evidence(v1_ev_live, base=SCRATCH)
check("2.4 post-commit: v1 retrieval WITHOUT snapshot is invalid (negative control)",
      ok is False and any("FOUND the query terms" in p for p in probs), str(probs))
v2_ev_snap = retrieval_rec(V2_TERMS, "transfer-v2-retrieval.log",
                           snapshot="snapshots/pre-attempt",
                           snapshot_sha256=man["snapshot_sha256"])
v2_ev_live = retrieval_rec(V2_TERMS, "transfer-v2-retrieval.log")
ok, probs, kinds = TR.validate_unseen_evidence(v2_ev_snap, base=SCRATCH)
check("2.5 post-commit: v2 retrieval + pre-attempt snapshot validates",
      ok is True, str(probs))
ok, probs, kinds = TR.validate_unseen_evidence(v2_ev_live, base=SCRATCH)
check("2.6 post-commit: v2 retrieval WITHOUT snapshot is invalid",
      ok is False and any("FOUND the query terms" in p for p in probs), str(probs))
ok, probs, kinds = TR.validate_unseen_evidence(
    retrieval_rec(V1_TERMS, "transfer-v1-retrieval.log",
                  snapshot="snapshots/tampered"), base=SCRATCH)
check("2.7 tampered snapshot: v1 evidence is invalid (tamper-evidence)",
      ok is False and any("snapshot:" in p for p in probs), str(probs))
ok, probs, kinds = TR.validate_unseen_evidence(
    retrieval_rec(V1_TERMS, "transfer-v1-retrieval.log",
                  snapshot="snapshots/pre-attempt",
                  snapshot_sha256="0" * 64), base=SCRATCH)
check("2.8 wrong recorded snapshot_sha256 is invalid",
      ok is False and any("snapshot_sha256" in p for p in probs), str(probs))
# CLI end to end against the scratch workspace (--workspace), both ways.
ev_snap_path = write_json(SCRATCH / "v1-evidence-snapshot.json",
                          [v1_ev_snap])
ev_live_path = write_json(SCRATCH / "v1-evidence-live.json", [v1_ev_live])
for argv, want_rc, name in (
        (["--workspace", str(SCRATCH), "transfer-check", "--evidence",
          str(ev_snap_path)], 0, "2.9 CLI transfer-check + snapshot: rc 0"),
        (["--workspace", str(SCRATCH), "transfer-check", "--evidence",
          str(ev_live_path)], 2, "2.10 CLI transfer-check, no snapshot: rc 2")):
    rr = subprocess.run([sys.executable, str(BASE / "bin/autolearn.py"), *argv],
                        capture_output=True, text=True, timeout=180)
    try:
        out = json.loads(rr.stdout)
    except Exception:
        out = {"raw": rr.stdout[-300:], "stderr": rr.stderr[-300:]}
    check(name, rr.returncode == want_rc and out.get("ok") == (want_rc == 0),
          f"rc={rr.returncode} ok={out.get('ok')}")

# ---------------------------------------------------------------- §3 sealed mtime
print("== §3 sealed mtime: root cause is second-truncation, not a clock ==")
sealed_path = BASE / "r8-work/group-e/transfer-v2-task-sealed.txt"
sealed_sha = "27eacb5676c546002ced50ceba656d86b217a864fa11c775ee9888dad2289b21"
check("3.0 sealed file hash still matches its R8 record (file unchanged)",
      sha256(sealed_path) == sealed_sha, sha256(sealed_path)[:16])
mtime_iso = datetime.fromtimestamp(sealed_path.stat().st_mtime,
                                   tz=timezone.utc).isoformat()
check("3.1 mtime is 04:01:18.016387Z, i.e. AFTER the truncated sealed_at",
      mtime_iso.startswith("2026-12-08T04:01:18.016387"), mtime_iso)
sealed_trunc = {"kind": "sealed", "path": str(sealed_path),
                "sealed_at": "2026-12-08T04:01:18+00:00", "sha256": sealed_sha}
ok, probs, kinds = TR.validate_unseen_evidence(sealed_trunc)
check("3.2 truncated sealed_at: sealed alone is invalid, and the problem names truncation",
      ok is False and any("truncated to whole seconds" in p for p in probs),
      str(probs))
sealed_full = dict(sealed_trunc, sealed_at="2026-12-08T04:01:18.016387+00:00")
ok, probs, kinds = TR.validate_unseen_evidence(sealed_full)
check("3.3 same file, full-precision sealed_at: sealed validates",
      ok is True, str(probs))
fresh = TMP / "seal-test.txt"
fresh.write_text("sealed material: Bmin11 -> Fmin11\n", encoding="utf-8")
rec = TR.make_sealed_record(str(fresh), base=BASE)
check("3.4 make_sealed_record records full-precision sealed_at and validates",
      "." in rec["sealed_at"] and
      TR.validate_unseen_evidence(rec)[0] is True, str(rec))
fresh.write_text("sealed material: TAMPERED\n", encoding="utf-8")
ok, probs, kinds = TR.validate_unseen_evidence(rec)
check("3.5 content changed after sealing: hash mismatch still fails",
      ok is False and any("hash mismatch" in p for p in probs), str(probs))
late = {"kind": "sealed", "path": str(sealed_path),
        "sealed_at": "2026-12-08T04:01:16+00:00", "sha256": sealed_sha}
ok, probs, kinds = TR.validate_unseen_evidence(late)
check("3.6 sealed_at 2s early (real lateness, not truncation): invalid without the truncation note",
      ok is False and not any("truncated to whole seconds" in p for p in probs),
      str(probs))
# Why R8-E saw "verified before, invalid after": validate() returns True
# when ANY form passes. Pre-run the retrieval form passed, masking the
# sealed failure; post-run the retrieval form failed too, unmasking it.
v2_both = [{"kind": "retrieval-zero-hit", "query_terms": V2_TERMS,
            "corpus": ["domains", "runs", "seeds", "contracts"],
            "exclude_roots": ["runs/LEARN-R8E-WORMHOLE-002-r1"],
            "log_path": "r8-work/group-e/transfer-v2-retrieval.log"},
           dict(sealed_trunc, path="r8-work/group-e/transfer-v2-task-sealed.txt")]
ok, probs, kinds = TR.validate_unseen_evidence(v2_both, base=BASE)
check("3.7 filed v2 evidence as-is (live corpus, truncated seal): invalid on both forms",
      ok is False and len([p for p in probs if "retrieval" in p or "sealed" in p]) == 2,
      str(probs))

# ---------------------------------------------------------------- §4 gate default
print("== §4 TRANSFERRED gate: default ON, explicit opt-out only ==")


def _steps(evidence=None, context="unseen task"):
    item = {"kind": "practice", "task_type": "transposition",
            "knowledge_id": "k-t",
            "claim": "Clarinet in Bb written G5 sounds F5",
            "transfer": True, "transfer_context": context}
    if evidence is not None:
        item["transfer_evidence"] = evidence
    return [{"step": 1, "item": item,
             "result": {"outcome": "PASS",
                        "knowledge_unit": {"knowledge_id": "k-t::transposition",
                                           "derived_from": "k-t"}}}]


_cover = [{"knowledge_id": "k-t",
           "claim": "The clarinet in Bb sounds a major second below its written pitch.",
           "zone": "VALIDATED"}]
_goal = {"id": "g-t", "description": "transpose clarinet in Bb",
         "keywords": ["clarinet in bb"], "required_level": "TRANSFERRED"}


def _level(extra, steps):
    c = {"learning_goals": [_goal]}
    c.update(extra)
    return D.assess_goal_levels(c, _cover, steps)[0]


rec = _level({}, _steps())
check("4.1 default (no flag) + self-asserted: VALIDATED, capped by TRANSFERRED, labelled",
      rec["level"] == "VALIDATED" and rec["capped_by"] == "TRANSFERRED"
      and rec["transfer_evidence_status"] == "self-asserted-only"
      and rec["require_verified_transfer"] is True,
      str({k: rec[k] for k in ("level", "capped_by", "transfer_evidence_status")}))
rec = _level({"require_verified_transfer": False}, _steps())
check("4.2 explicit opt-out + self-asserted: TRANSFERRED (R7 legacy, still labelled)",
      rec["level"] == "TRANSFERRED"
      and rec["transfer_evidence_status"] == "self-asserted-only"
      and rec["require_verified_transfer"] is False,
      str({k: rec[k] for k in ("level", "transfer_evidence_status")}))
gen_dir = TMP / "genev"
gen_dir.mkdir(parents=True, exist_ok=True)
(gen_dir / "gen_task.py").write_text("# generator\n", encoding="utf-8")
out = gen_dir / "task.json"
out.write_text('{"task": "clarinet G5->F5"}\n', encoding="utf-8")
gen_ev = {"kind": "generation",
          "script_path": "rc1-work/group-c/tmp/genev/gen_task.py",
          "output_path": "rc1-work/group-c/tmp/genev/task.json",
          "generated_at": datetime.now(timezone.utc).isoformat(),
          "sha256": sha256(out)}
rec = _level({}, _steps(evidence=gen_ev))
check("4.3 default + verified generation evidence: TRANSFERRED, status verified",
      rec["level"] == "TRANSFERRED"
      and rec["transfer_evidence_status"] == "verified",
      str({k: rec[k] for k in ("level", "transfer_evidence_status")}))
bad_ev = {"kind": "sealed", "path": "rc1-work/group-c/tmp/genev/task.json",
          "sealed_at": "2020-01-01T00:00:00+00:00",
          "sha256": "0" * 64}
rec = _level({}, _steps(evidence=bad_ev))
check("4.4 default + filed-but-failing evidence: VALIDATED, status invalid",
      rec["level"] == "VALIDATED" and rec["capped_by"] == "TRANSFERRED"
      and rec["transfer_evidence_status"] == "invalid",
      str({k: rec[k] for k in ("level", "capped_by", "transfer_evidence_status")}))
plain = [{"step": 1, "item": {"kind": "practice", "task_type": "transposition",
                              "knowledge_id": "k-t", "claim": "x"},
          "result": {"outcome": "PASS",
                     "knowledge_unit": {"knowledge_id": "k-t::transposition",
                                        "derived_from": "k-t"}}}]
rec = _level({}, plain)
check("4.5 no transfer at all: status none, level below TRANSFERRED",
      rec["transfer_evidence_status"] == "none" and rec["level"] == "VALIDATED",
      str({k: rec[k] for k in ("level", "transfer_evidence_status")}))
cov = D.assess_goals({"learning_goals": [_goal]}, _cover, _steps())
check("4.6 assess_goals under the default: goal uncovered, next level TRANSFERRED",
      cov["uncovered_count"] == 1
      and cov["below_required"][0]["next_level"] == "TRANSFERRED",
      str(cov["below_required"]))

# ---------------------------------------------------------------- §5 real-domain guard
print("== §5 real domains untouched ==")
real_after = {d: sha256(BASE / f"domains/{d}/knowledge.jsonl")
              for d in ("jrpg-orchestration", "velmora")}
check("5.1 real domain knowledge files unchanged by this test file",
      real_after == real_before, str(real_after))

print()
if FAILURES:
    print(f"RC1C TESTS FAIL: {len(FAILURES)} failures: {FAILURES}")
    sys.exit(1)
print("ALL RC1C TESTS PASS")
