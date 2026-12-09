#!/bin/bash
# AutoLearn Pro minimal example — full driver script (RC1 hardening).
# Runs the complete minimal learning example in TWO isolated homes:
#   MH  = the learning home (ingest -> contract -> run -> export)
#   MH2 = the import home (import the exported pack -> retest -> audit)
# Isolation method: a fresh $HOME per home AND an explicit --workspace on
# every command (core/ioutil.py BASE resolves from --workspace /
# AUTOLEARN_BASE / $HOME; the belt-and-suspenders combination means a
# foreign inherited env can never redirect writes into a real workspace).
#
# First-run gate (RC1 hardening): every fresh workspace locks all write
# commands until its one-time first-run flow completes. This script is
# INTERACTIVE ONLY: it refuses to run without a TTY on stdin, and each
# first-run prompt is read directly ("$@") — nothing is piped, retried,
# or answered for you. Answer every prompt yourself; each is a separate
# decision. Under the manual-only installer policy a "Yes" installs
# nothing; it only records the decision.
#
# Paths (RC1-A: every path is parameterised; none is hard-coded):
#   AUTOLEARN_SRC — executor source tree to copy code from (default: the
#     tree this script ships in, derived from the script's own location,
#     canonicalised). There is no development-tree fallback: the
#     manifest must be $AUTOLEARN_SRC/dependencies.json.
#   MINIMAL_WORK_ROOT — directory under which the scratch work root is
#     mktemp'd (default: ${TMPDIR:-/tmp}). It must not be the source
#     tree or anywhere inside it.
#   MINIMAL_MH / MINIMAL_MH2 / MINIMAL_MH3 — REJECTED if set: the
#     isolated homes are always fresh children of the new mktemp root,
#     so a caller can never point a home at a pre-existing directory.
#
# Everything this script writes lands inside the fresh WORK_ROOT:
#   $WORK_ROOT/EXECUTION-TRACE.log   — the run trace
#   $WORK_ROOT/minimal-demo.kpack.zip — the exported pack
# The EXECUTION-TRACE.log and minimal-demo.kpack.zip that ship next to
# this script are HISTORICAL artifacts of an earlier run — they are
# never touched or overwritten. Nothing is written into the executor's
# state directories under $AUTOLEARN_SRC (runs/, seeds/, domains/,
# contracts/). PYTHONDONTWRITEBYTECODE=1 keeps __pycache__ out of the
# source tree. There is no `rm -rf` anywhere in this script: the work
# root is brand-new by construction, and nothing pre-existing is ever
# removed.
set -u
export PYTHONDONTWRITEBYTECODE=1

# Interactive only: each first-run prompt is a separate decision the
# operator answers personally.
[[ -t 0 ]] || { echo 'Run this example interactively and answer each first-run prompt yourself.' >&2; exit 2; }

# Never inherit a foreign workspace pointer: every command below also
# passes --workspace explicitly, so the homes are doubly pinned.
# Phase 12 goes further: it deliberately supplies a foreign
# AUTOLEARN_BASE pointer under WORK_ROOT to assert that --workspace
# wins over the inherited environment.
unset AUTOLEARN_BASE AUTOLEARN_WORKSPACE

REAL_HOME="$HOME"
D="$(cd -- "$(dirname -- "$0")" && pwd -P)" || exit 1
SRC="$(cd -- "${AUTOLEARN_SRC:-$D/../..}" && pwd -P)" || exit 1
# Manifest: the source tree's own dependencies.json only — no
# development-tree fallback, no env override.
if [ -f "$SRC/dependencies.json" ]; then
  DEPS_SRC="$SRC/dependencies.json"
else
  echo "ABORT: dependencies.json not found at $SRC/dependencies.json" >&2; exit 1
fi

# Caller-supplied home locations are refused outright: a set MINIMAL_MH*
# variable is a footgun, not a feature.
# Bash 3.2 compatible (macOS system bash): ${var+x} not [[ -v var ]].
if [[ -n "${MINIMAL_MH+x}" || -n "${MINIMAL_MH2+x}" || -n "${MINIMAL_MH3+x}" ]]; then
  echo "ABORT: MINIMAL_MH / MINIMAL_MH2 / MINIMAL_MH3 are set; home overrides are not allowed." >&2; exit 1
fi
WORK_PARENT="$(cd -- "${MINIMAL_WORK_ROOT:-${TMPDIR:-/tmp}}" && pwd -P)" || exit 1
case "$WORK_PARENT" in
  "$SRC"|"$SRC"/*) echo "ABORT: MINIMAL_WORK_ROOT ($WORK_PARENT) is the source tree or inside it" >&2; exit 1;;
esac
WORK_ROOT="$(mktemp -d -- "$WORK_PARENT/autolearn-minimal-XXXXXX")" || exit 1
MH="$WORK_ROOT/minimal-home"
MH2="$WORK_ROOT/minimal-home-2"
MH3="$WORK_ROOT/ws-isolation-check"
TRACE="$WORK_ROOT/EXECUTION-TRACE.log"
PACK="$WORK_ROOT/minimal-demo.kpack.zip"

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
first_run() { # first_run <label> <cmd...>: direct call, prompt on the tty, no pipe/retry
  # RC1 hardening: the first-run flow reads the operator's own answer
  # from the real stdin. Never pipe an answer in, never auto-retry — a
  # retried or pre-answered prompt would not be the operator's decision.
  local label="$1"; shift
  log ""
  log "===== $label ====="
  log "\$ $*"
  "$@" 2>>"$TRACE" | tee -a "$TRACE"
  local rc=${PIPESTATUS[0]}
  log "[exit=$rc]"
  if [ $rc -ne 0 ]; then log "ABORTED at: $label"; exit $rc; fi
}

: > "$TRACE"
log "AutoLearn Pro minimal example — execution trace"
log "date (UTC): $(date -u +%FT%TZ)"
log "executor source: $SRC"
log "work root (fresh): $WORK_ROOT"
log "isolated homes: MH=$MH  MH2=$MH2  MH3=$MH3"
log "NOTE: wall-clock budget for this whole script is well under 10 minutes."

# ---- 0. lay out the two isolated homes (code only, no state) ----
log ""
log "===== 0. lay out isolated homes ====="
for H in "$MH" "$MH2"; do
  A="$H/workspace/autolearn"
  mkdir -p "$A"/{bin,core,adapters,contracts,seeds,domains,runs,logs,holdout,blind}
  cp "$SRC"/bin/*.py "$A/bin/"
  cp "$SRC"/core/*.py "$A/core/"
  cp "$SRC"/adapters/*.py "$A/adapters/"
  cp "$DEPS_SRC" "$A/dependencies.json"
  cp "$SRC"/blind/answers-perfect.json "$SRC"/blind/answers-wrong.json "$SRC"/blind/questions.json "$SRC"/blind/answers.json "$SRC"/blind/standard_tables.json "$A/blind/"
done
log "code copied; executor sha256:"
sha256sum "$MH/workspace/autolearn/bin/autolearn.py" | tee -a "$TRACE"
log "real tree untouched check (no new run dir should exist yet):"
if [ -d "$SRC/runs" ]; then
  ls "$SRC/runs" | grep -c MINIMAL || true
  ls "$SRC/runs" | grep MINIMAL || log "(none — good)"
else
  log "(fresh clone has no runs/ dir — nothing to pollute, good)"
fi

AL="$MH/workspace/autolearn"
export HOME="$MH"
cd "$AL" || exit 1

# ---- 1. probe (offline — the demo never opens egress) ----
run "1. probe --no-live (isolated home)" python3 bin/autolearn.py --workspace "$AL" probe --no-live

# ---- 1b. first-run gate: answer the prompt yourself ----
first_run "1b. first-run (isolated home MH)" python3 bin/autolearn.py --workspace "$AL" first-run

# ---- 2. ingest the local seed ----
run "2. ingest local seed" python3 bin/autolearn.py --workspace "$AL" ingest --seed-id seed-minimal-ranges --kind local --source "$D/seed-source.txt"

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
run "3a. intent generate contract" python3 bin/intent.py generate --workspace "$AL" --intent "Learn the playable ranges of the violin and cello and the spelling of the C major triad, thoroughly" --material seeds/seed-minimal-ranges/section.txt --contract-id LEARN-MINIMAL-R8D --out contracts/LEARN-MINIMAL-R8D.json
log ""
log "===== 3b. DRAFT confirmation: attach to jrpg-orchestration + add learning_goals ====="
SRC_ENV="$SRC" python3 - "$AL/contracts/LEARN-MINIMAL-R8D.json" >>"$TRACE" 2>&1 <<'PYEOF'
import json, os, sys
sys.path.insert(0, os.environ["SRC_ENV"])
from core import ioutil as _ioutil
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
_ioutil.write_explicit_text(p, json.dumps(c, ensure_ascii=False, indent=2, sort_keys=True))
print("domain_id set to:", c["domain_id"], "| seed_ids:", c["seed_ids"])
print("learning_goals added:", [g["id"] + "=" + g["required_level"] for g in c["learning_goals"]])
print("fee authorized:", (c.get("fee_authorization") or {}).get("authorized"))
PYEOF
log "[exit=$?]"

# ---- 4. validate + create run ----
run "4a. validate contract" python3 bin/autolearn.py --workspace "$AL" validate contracts/LEARN-MINIMAL-R8D.json
run "4b. create-run" python3 bin/autolearn.py --workspace "$AL" create-run contracts/LEARN-MINIMAL-R8D.json --run-id LEARN-MINIMAL-R8D-r1

# ---- 5. enqueue 6 steps ----
for i in 01 02 03 04 05 06; do
  run "5. enqueue step-$i" python3 bin/autolearn.py --workspace "$AL" enqueue --run LEARN-MINIMAL-R8D-r1 --item "$D/steps/step-$i-"*.json
done

# ---- 6. segment 1: 3 steps, then SEGMENT_END ----
run "6a. run-loop segment 1 (--segment-steps 3)" python3 bin/autolearn.py --workspace "$AL" run-loop --run LEARN-MINIMAL-R8D-r1 --max-rounds 3 --segment-steps 3
run "6b. status after segment 1" python3 bin/autolearn.py --workspace "$AL" status --run LEARN-MINIMAL-R8D-r1

# ---- 7. resume: remaining 3 steps ----
run "7a. run-loop segment 2 (resume)" python3 bin/autolearn.py --workspace "$AL" run-loop --run LEARN-MINIMAL-R8D-r1 --max-rounds 3
run "7b. status after segment 2" python3 bin/autolearn.py --workspace "$AL" status --run LEARN-MINIMAL-R8D-r1

# ---- 8. finalize + report + knowledge + audit ----
run "8a. finalize" python3 bin/autolearn.py --workspace "$AL" finalize --run LEARN-MINIMAL-R8D-r1
run "8b. report" python3 bin/autolearn.py --workspace "$AL" report --run LEARN-MINIMAL-R8D-r1
run "8c. knowledge" python3 bin/autolearn.py --workspace "$AL" knowledge --domain jrpg-orchestration
run "8d. audit" python3 bin/autolearn.py --workspace "$AL" audit --domain jrpg-orchestration

# ---- 9. export the pack ----
run "9. export-pack" python3 bin/autolearn.py --workspace "$AL" export-pack --domain jrpg-orchestration --out "$PACK"
log "pack sha256:"
sha256sum "$PACK" | tee -a "$TRACE"

# ---- 10. second isolated home: import + retest + audit ----
export HOME="$MH2"
AL2="$MH2/workspace/autolearn"
cd "$AL2" || exit 1
# ---- 10. first-run gate for the second home: answer the prompt yourself ----
first_run "10. first-run (isolated home MH2)" python3 bin/autolearn.py --workspace "$AL2" first-run
run "10a. import-pack (fresh home)" python3 bin/autolearn.py --workspace "$AL2" import-pack --pack "$PACK" --domain minimal-demo-imported
run "10b. knowledge (imported domain)" python3 bin/autolearn.py --workspace "$AL2" knowledge --domain minimal-demo-imported
run "10c. audit (imported domain)" python3 bin/autolearn.py --workspace "$AL2" audit --domain minimal-demo-imported
run "10d. retest-pack" python3 bin/autolearn.py --workspace "$AL2" retest-pack --pack "$PACK" --domain minimal-demo-imported

# ---- 11. negative test: tampered pack MUST be rejected ----
# The script fails if the tampered import unexpectedly SUCCEEDS.
log ""
log "===== 11. negative test: tampered pack ====="
SRC_ENV="$SRC" python3 - "$PACK" "$MH2/workspace/autolearn/tampered.kpack.zip" >>"$TRACE" 2>&1 <<'PYEOF'
import io, json, os, sys, zipfile
sys.path.insert(0, os.environ["SRC_ENV"])
from core import ioutil as _ioutil
src, dst = sys.argv[1], sys.argv[2]
z = zipfile.ZipFile(src)
files = {n: z.read(n) for n in z.namelist()}
lines = files["knowledge.jsonl"].decode().splitlines()
u = json.loads(lines[0]); u["claim"] = u["claim"] + " TAMPERED"
lines[0] = json.dumps(u, ensure_ascii=False, sort_keys=True)
files["knowledge.jsonl"] = ("\n".join(lines) + "\n").encode()
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as out:
    for n, b in files.items():
        out.writestr(n, b)
_ioutil.write_explicit_bytes(dst, buf.getvalue())
print("tampered pack written:", dst)
PYEOF
log ""
log "===== 11b. import-pack (tampered — must fail with an integrity error) ====="
log "\$ python3 bin/autolearn.py --workspace $AL2 import-pack --pack $MH2/workspace/autolearn/tampered.kpack.zip --domain minimal-demo-tampered"
out=$(python3 bin/autolearn.py --workspace "$AL2" import-pack --pack "$MH2/workspace/autolearn/tampered.kpack.zip" --domain minimal-demo-tampered 2>&1)
rc=$?
printf '%s\n' "$out" | tee -a "$TRACE"
log "[exit=$rc — exit 2 + an integrity-failure message is the EXPECTED outcome]"
# A pass requires BOTH: exit code exactly 2 AND the verifier's integrity
# failure — any other non-zero exit (crash, wrong usage) does not count.
if [ $rc -ne 2 ]; then log "ABORTED: tampered import returned $rc, expected exactly 2"; exit 1; fi
if ! printf '%s' "$out" | grep -q '"ok": false'; then
  log "ABORTED: tampered import did not refuse (no ok:false report)"; exit 1
fi
if ! printf '%s' "$out" | grep -qi 'integrity\|hash mismatch'; then
  log "ABORTED: refusal was not an integrity failure — wrong check rejected it"; exit 1
fi

# ---- 12. new-style isolation: --workspace flag (R8-A), real $HOME ----
# Proves the executor honors an explicit workspace without a $HOME swap.
# NOTE: bin/intent.py --out is cwd-relative, not workspace-relative (a real
# R8-A gap, see README.md) — so this section only exercises autolearn.py.
export HOME="$REAL_HOME"
mkdir -p "$MH3"
cp "$DEPS_SRC" "$MH3/dependencies.json"
run "12a. probe --no-live --workspace (fresh dir, real HOME)" python3 "$SRC/bin/autolearn.py" --workspace "$MH3" probe --no-live
# ---- 12a0. first-run gate for the --workspace dir: answer the prompt yourself ----
first_run "12a0. first-run --workspace MH3" python3 "$SRC/bin/autolearn.py" --workspace "$MH3" first-run
DECOY="$WORK_ROOT/foreign-workspace"
mkdir -- "$DECOY" || exit 1
run "12b. ingest --workspace (must land in MH3, not the foreign workspace)" env AUTOLEARN_BASE="$DECOY" python3 "$SRC/bin/autolearn.py" --workspace "$MH3" ingest --seed-id ws-check-seed --kind local --source "$D/seed-source.txt"
if [[ ! -f "$MH3/seeds/ws-check-seed/seed.json" || -e "$DECOY/seeds" || -L "$DECOY/seeds" ]]; then
  log "ABORTED: explicit workspace isolation assertion failed"
  exit 1
fi
log "12c. confirmed the seed landed in the explicit workspace, not the foreign workspace"

log ""
log "===== DONE ====="
log "trace: $TRACE"
log "pack: $PACK"
