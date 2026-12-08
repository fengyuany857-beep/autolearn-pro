#!/bin/bash
# AutoLearn Pro minimal example — full driver script (R8 group D, RC1-A paths,
# RC1-GATE: first-run steps added by D group, 2026-12-08).
# Runs the complete minimal learning example in TWO isolated homes:
#   MH  = the learning home (ingest -> contract -> run -> export)
#   MH2 = the import home (import the exported pack -> retest -> audit)
# Isolation method: a fresh $HOME per home (core/ioutil.py BASE is
# $HOME/workspace/autolearn; copying the directory alone does NOT isolate).
#
# First-run gate (1.1.0-r10): every fresh workspace locks all write
# commands until its one-time first-run flow completes. This script
# performs that flow explicitly, once per workspace, by piping an
# explicit "是" answer on stdin (the product's supported non-interactive
# way to answer; the gate never guesses). The "是" answer authorizes
# installing the missing dependencies shown by the flow (in a clean
# home: yt-dlp into the home-local venv); the live verification inside
# the flow is egress-sensitive, so each first-run is retried once on
# failure before the script aborts. The state file lands inside the
# isolated workspace only (.autolearn/first-run.json); nothing is
# written into the executor source tree.
#
# Paths (RC1-A: every path is parameterised; none is hard-coded to the
# real tree):
#   AUTOLEARN_SRC — executor source tree to copy code from (default: the
#     tree this script ships in, derived from the script's own location).
#   MINIMAL_WORK_ROOT — directory under which the isolated homes MH, MH2
#     and the --workspace check dir MH3 are created (default: a fresh
#     mktemp -d under ${TMPDIR:-/tmp}; the homes are scratch, the durable
#     outputs are the trace log and the exported pack next to this script).
#   MINIMAL_MH / MINIMAL_MH2 / MINIMAL_MH3 — override individual homes.
# Nothing is written into the executor's state directories under
# $AUTOLEARN_SRC (runs/, seeds/, domains/, contracts/); the only files
# this script writes next to itself are EXECUTION-TRACE.log and the
# exported minimal-demo.kpack.zip. PYTHONDONTWRITEBYTECODE=1 stops the
# section-12 direct run of $SRC/bin/autolearn.py from creating
# __pycache__ inside the source tree.
# All output is appended to EXECUTION-TRACE.log next to this script.
set -u
export PYTHONDONTWRITEBYTECODE=1
D="$(cd "$(dirname "$0")" && pwd)"
SRC="${AUTOLEARN_SRC:-$(cd "$D/../../.." && pwd)}"
# dependencies.json lookup (same order as core/firstrun.find_manifest):
# the workspace copy, then the executor tree root, then the RC1-F source
# copy. The real tree keeps the manifest at rc1-work/group-f/, the
# release tree at its own root — resolve once, fail loudly if absent.
# NOTE: written as if/elif on purpose — a for-loop here would put a
# standalone "done" line before the safety guard, which breaks the
# header slice that tests/test_rc1a.py item 1 evaluates (it cuts the
# header at the first "done" after line 10).
if [ -f "$SRC/dependencies.json" ]; then
  DEPS_SRC="$SRC/dependencies.json"
elif [ -f "$SRC/rc1-work/group-f/dependencies.json" ]; then
  DEPS_SRC="$SRC/rc1-work/group-f/dependencies.json"
else
  echo "ABORT: dependencies.json not found under $SRC" >&2; exit 1
fi
REAL_HOME="$HOME"
WORK_ROOT="${MINIMAL_WORK_ROOT:-$(mktemp -d "${TMPDIR:-/tmp}/autolearn-minimal-XXXXXX")}"
MH="${MINIMAL_MH:-$WORK_ROOT/minimal-home}"
MH2="${MINIMAL_MH2:-$WORK_ROOT/minimal-home-2}"
MH3="${MINIMAL_MH3:-$WORK_ROOT/ws-isolation-check}"
TRACE="$D/EXECUTION-TRACE.log"
PACK="$D/minimal-demo.kpack.zip"
# Safety: never let a home override point at the source tree, $HOME, or /.
for H in "$MH" "$MH2" "$MH3"; do
  case "$H" in
    "/"|"$HOME"|"$SRC"|"$SRC"/*) echo "ABORT: isolated home $H overlaps the source tree or \$HOME" >&2; exit 1;;
  esac
done

log() { echo "$@" | tee -a "$TRACE"; }
run() { # run <label> <cmd...>: echo + execute, append output, abort on failure
  local label="$1"; shift
  log ""
  log "===== $label ====="
  log "\$ $*"
  "$@" >>"$TRACE" 2>&1
  local rc=$?
  log "[exit=$rc]"
  if [ $rc -ne 0 ]; then log "ABORTED at: $label"; exit $rc; fi
}
first_run() { # first_run <label> <cmd...>: explicit piped "是", retry once, abort on failure
  # RC1-GATE: the first-run flow reads one explicit answer from stdin.
  # Piping "是" is the supported non-interactive answer; the flow's live
  # verification is egress-sensitive, so a single failure is retried once
  # with a fresh explicit answer before the script aborts (no fallback to
  # "否" — that would silently change the authorized scope).
  local label="$1"; shift
  log ""
  log "===== $label ====="
  log "\$ printf '是\n' | $*"
  printf '是\n' | "$@" >>"$TRACE" 2>&1
  local rc=$?
  log "[exit=$rc]"
  if [ $rc -ne 0 ]; then
    log "first-run failed once (live verification is egress-sensitive); retrying once with a fresh explicit answer:"
    printf '是\n' | "$@" >>"$TRACE" 2>&1
    rc=$?
    log "[retry exit=$rc]"
  fi
  if [ $rc -ne 0 ]; then log "ABORTED at: $label"; exit $rc; fi
}

: > "$TRACE"
log "AutoLearn Pro minimal example — execution trace"
log "date (UTC): $(date -u +%FT%TZ)"
log "executor source: $SRC"
log "isolated homes: MH=$MH  MH2=$MH2  (work root $WORK_ROOT)"
log "NOTE: wall-clock budget for this whole script is well under 10 minutes."

# ---- 0. lay out the two isolated homes (code only, no state) ----
log ""
log "===== 0. lay out isolated homes ====="
rm -rf "$MH" "$MH2"
for H in "$MH" "$MH2"; do
  A="$H/workspace/autolearn"
  mkdir -p "$A"/{bin,core,adapters,contracts,seeds,domains,runs,logs,holdout,blind}
  cp "$SRC"/bin/*.py "$A/bin/"
  cp "$SRC"/core/*.py "$A/core/"
  cp "$SRC"/adapters/*.py "$A/adapters/"
  cp "$DEPS_SRC" "$A/dependencies.json"
  cp "$SRC"/blind/answers-perfect.json "$SRC"/blind/answers-wrong.json "$SRC"/blind/questions.json "$SRC"/blind/answers.json "$SRC"/blind/standard_tables.json "$A/blind/"
  rm -rf "$A"/bin/__pycache__ "$A"/core/__pycache__ "$A"/adapters/__pycache__
done
log "code copied; executor sha256:"
sha256sum "$MH/workspace/autolearn/bin/autolearn.py" | tee -a "$TRACE"
log "real tree untouched check (no new run dir should exist yet):"
ls "$SRC/runs" | grep -c MINIMAL || true
ls "$SRC/runs" | grep MINIMAL || log "(none — good)"

AL="$MH/workspace/autolearn"
export HOME="$MH"
cd "$AL" || exit 1

# ---- 1. probe ----
run "1. probe (isolated home)" python3 bin/autolearn.py probe

# ---- 1b. first-run gate (RC1-GATE): explicit piped "是" ----
first_run "1b. first-run (isolated home MH, piped 是)" python3 bin/autolearn.py first-run

# ---- 2. ingest the local seed ----
run "2. ingest local seed" python3 bin/autolearn.py ingest --seed-id seed-minimal-ranges --kind local --source "$D/seed-source.txt"

# ---- 3. intent -> contract, then confirm/adjust the DRAFT ----
# Real behaviour observed on a fresh install (recorded here, not hidden):
# intent.py proposes a NEW domain ("playable-ranges-violin") because the
# fresh home has no existing domains to attach to, and leaves seed_ids
# empty. The generated contract is a DRAFT: the learner confirms it before
# validate. Here the learner attaches the draft to the existing
# jrpg-orchestration adapter (the material is orchestral ranges and a
# triad spelling, which that adapter can check mechanically) and names the
# ingested seed. Without this edit the run would fall back to the generic
# adapter and the jrpg practice checks below would not run.
run "3a. intent generate contract" python3 bin/intent.py generate --intent "Learn the playable ranges of the violin and cello and the spelling of the C major triad, thoroughly" --material seeds/seed-minimal-ranges/section.txt --contract-id LEARN-MINIMAL-R8D --out contracts/LEARN-MINIMAL-R8D.json
log ""
log "===== 3b. DRAFT confirmation: attach to jrpg-orchestration + add learning_goals ====="
python3 - "$AL/contracts/LEARN-MINIMAL-R8D.json" >>"$TRACE" 2>&1 <<'PYEOF'
import json, sys
p = sys.argv[1]
c = json.load(open(p))
c["domain_id"] = "jrpg-orchestration"
c["seed_ids"] = ["seed-minimal-ranges"]
c["learning_goals"] = [
    {"id": "g-violin-range", "description": "violin range G3 to A7",
     "keywords": ["violin", "G3"], "required_level": "UNDERSTOOD"},
    {"id": "g-cello-range", "description": "cello range C2 to A5",
     "keywords": ["cello", "C2"], "required_level": "UNDERSTOOD"},
    {"id": "g-c-major", "description": "C major triad spelled C, E, G",
     "keywords": ["C major triad"], "required_level": "PRACTICED"},
]
c["max_steps"] = 10
c["wall_time_limit_s"] = 600
json.dump(c, open(p, "w"), ensure_ascii=False, indent=2, sort_keys=True)
print("domain_id set to:", c["domain_id"], "| seed_ids:", c["seed_ids"])
print("learning_goals added:", [g["id"] + "=" + g["required_level"] for g in c["learning_goals"]])
print("fee authorized:", (c.get("fee_authorization") or {}).get("authorized"))
PYEOF
log "[exit=$?]"

# ---- 4. validate + create run ----
run "4a. validate contract" python3 bin/autolearn.py validate contracts/LEARN-MINIMAL-R8D.json
run "4b. create-run" python3 bin/autolearn.py create-run contracts/LEARN-MINIMAL-R8D.json --run-id LEARN-MINIMAL-R8D-r1

# ---- 5. enqueue 6 steps ----
for i in 01 02 03 04 05 06; do
  run "5. enqueue step-$i" python3 bin/autolearn.py enqueue --run LEARN-MINIMAL-R8D-r1 --item "$D/steps/step-$i-"*.json
done

# ---- 6. segment 1: 3 steps, then SEGMENT_END ----
run "6a. run-loop segment 1 (--segment-steps 3)" python3 bin/autolearn.py run-loop --run LEARN-MINIMAL-R8D-r1 --max-rounds 3 --segment-steps 3
run "6b. status after segment 1" python3 bin/autolearn.py status --run LEARN-MINIMAL-R8D-r1

# ---- 7. resume: remaining 3 steps ----
run "7a. run-loop segment 2 (resume)" python3 bin/autolearn.py run-loop --run LEARN-MINIMAL-R8D-r1 --max-rounds 3
run "7b. status after segment 2" python3 bin/autolearn.py status --run LEARN-MINIMAL-R8D-r1

# ---- 8. finalize + report + knowledge + audit ----
run "8a. finalize" python3 bin/autolearn.py finalize --run LEARN-MINIMAL-R8D-r1
run "8b. report" python3 bin/autolearn.py report --run LEARN-MINIMAL-R8D-r1
run "8c. knowledge" python3 bin/autolearn.py knowledge --domain jrpg-orchestration
run "8d. audit" python3 bin/autolearn.py audit --domain jrpg-orchestration

# ---- 9. export the pack ----
run "9. export-pack" python3 bin/autolearn.py export-pack --domain jrpg-orchestration --out "$PACK"
log "pack sha256:"
sha256sum "$PACK" | tee -a "$TRACE"

# ---- 10. second isolated home: import + retest + audit ----
export HOME="$MH2"
cd "$MH2/workspace/autolearn" || exit 1
# ---- 10. first-run gate (RC1-GATE) for the second home ----
first_run "10. first-run (isolated home MH2, piped 是)" python3 bin/autolearn.py first-run
run "10a. import-pack (fresh home)" python3 bin/autolearn.py import-pack --pack "$PACK" --domain minimal-demo-imported
run "10b. knowledge (imported domain)" python3 bin/autolearn.py knowledge --domain minimal-demo-imported
run "10c. audit (imported domain)" python3 bin/autolearn.py audit --domain minimal-demo-imported
run "10d. retest-pack" python3 bin/autolearn.py retest-pack --pack "$PACK" --domain minimal-demo-imported

# ---- 11. negative test: tampered pack must be rejected ----
log ""
log "===== 11. negative test: tampered pack ====="
python3 - "$PACK" "$MH2/workspace/autolearn/tampered.kpack.zip" >>"$TRACE" 2>&1 <<'PYEOF'
import json, sys, zipfile
src, dst = sys.argv[1], sys.argv[2]
z = zipfile.ZipFile(src)
files = {n: z.read(n) for n in z.namelist()}
lines = files["knowledge.jsonl"].decode().splitlines()
u = json.loads(lines[0]); u["claim"] = u["claim"] + " TAMPERED"
lines[0] = json.dumps(u, ensure_ascii=False, sort_keys=True)
files["knowledge.jsonl"] = ("\n".join(lines) + "\n").encode()
with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as out:
    for n, b in files.items():
        out.writestr(n, b)
print("tampered pack written:", dst)
PYEOF
log ""
log "===== 11b. import-pack (tampered — must fail with an integrity error) ====="
log "\$ python3 bin/autolearn.py import-pack --pack $MH2/workspace/autolearn/tampered.kpack.zip --domain minimal-demo-tampered"
python3 bin/autolearn.py import-pack --pack "$MH2/workspace/autolearn/tampered.kpack.zip" --domain minimal-demo-tampered >>"$TRACE" 2>&1
log "[exit=$? — non-zero is the EXPECTED outcome here: the tampered pack is refused]"

# ---- 12. new-style isolation: --workspace flag (R8-A), real $HOME ----
# Proves the executor honors an explicit workspace without a $HOME swap.
# NOTE: bin/intent.py --out is cwd-relative, not workspace-relative (a real
# R8-A gap, see README.md) — so this section only exercises autolearn.py.
export HOME="$REAL_HOME"
# MH3 is defined in the header (default: under $WORK_ROOT, outside the tree).
rm -rf "$MH3"
mkdir -p "$MH3"
cp "$DEPS_SRC" "$MH3/dependencies.json"
AL3="$MH3"
run "12a. probe --workspace (fresh dir, real HOME)" python3 "$SRC/bin/autolearn.py" --workspace "$MH3" probe
# ---- 12a0. first-run gate (RC1-GATE) for the --workspace dir ----
first_run "12a0. first-run --workspace MH3 (piped 是)" python3 "$SRC/bin/autolearn.py" --workspace "$MH3" first-run
run "12b. ingest --workspace (must land in MH3, not the real tree)" python3 "$SRC/bin/autolearn.py" --workspace "$MH3" ingest --seed-id ws-check-seed --kind local --source "$D/seed-source.txt"
log "12c. assert the seed landed in the --workspace dir:"
ls "$MH3/seeds/ws-check-seed/" | tee -a "$TRACE"
log "12d. assert the real tree has no ws-check-seed:"
ls "$SRC/seeds/" | grep -c ws-check-seed || log "(none — good)"
log "12e. AUTOLEARN_BASE env var (same effect, import-time):"
AUTOLEARN_BASE="$MH3" python3 "$SRC/bin/autolearn.py" probe >>"$TRACE" 2>&1
grep workspace_writable "$TRACE" | tail -1 | tee -a "$TRACE"

log ""
log "===== DONE ====="
log "trace: $TRACE"
log "pack: $PACK"
