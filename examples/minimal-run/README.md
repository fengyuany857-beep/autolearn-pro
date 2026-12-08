# Minimal example — a complete learning run from scratch

A from-zero learning example that runs in about four minutes,
in three isolated workspaces, without touching any real AutoLearn state.
The `EXECUTION-TRACE.log` and `minimal-demo.kpack.zip` shipped here are
HISTORICAL artifacts of an earlier run (executor 1.1.0-r10, before the
RC1 hardening) — they are never overwritten; a new run writes its own
trace and pack inside its fresh work root.

## What it learns

Three facts from a 3-line local seed (`seed-source.txt`, written for
this example, public domain):

- The violin sounds from G3 to A7.
- The cello sounds from C2 to A5.
- The C major triad is spelled C, E, G.

Six steps (`steps/`): 3 `seed_claim` steps (recorded as CANDIDATE),
2 `fact_check` practices (keyword-mechanical), 1 `chord_spelling`
practice (checked against the jrpg adapter's chord table).

## How to run it

```bash
bash run.sh
```

`run.sh` is INTERACTIVE ONLY: it refuses to start without a TTY on
stdin (`Run this example interactively and answer each first-run
prompt yourself.`), and each `first-run` prompt is shown directly —
nothing is piped or answered for you; answer every prompt yourself,
each is a separate decision. Under the manual-only installer policy
a "Yes" installs nothing (every dependency is installed by the host
owner, never by the flow).

It builds the isolated homes inside a FRESH `mktemp -d` work root
(under `${TMPDIR:-/tmp}` by default; `MINIMAL_WORK_ROOT` chooses the
parent but must not be the source tree or inside it). `MINIMAL_MH` /
`MINIMAL_MH2` / `MINIMAL_MH3` are rejected if set — a caller can never
point a home at a pre-existing directory, and the script contains no
`rm -rf`. It clears inherited `AUTOLEARN_BASE` and `AUTOLEARN_WORKSPACE`
and pins each executor command with `--workspace`. All
output — `EXECUTION-TRACE.log` and `minimal-demo.kpack.zip` — lands in
the new work root, never next to this script. It takes its code from
the tree the script ships in (override with `AUTOLEARN_SRC`) and writes
nothing into that tree's state directories. It then:

1. `probe --no-live` in the isolated learning home (no egress is
   opened; `yt-dlp` missing on a fresh home).
1b. `first-run` in the same home — the gate prompts directly; answer
    yourself. Yes or No are both valid demo answers: under manual-only
    policy nothing is installed either way.
2. Ingests the seed (`ingest --kind local`).
3. Generates a contract with `bin/intent.py`, then confirms the DRAFT
   (see "findings" below).
4. `validate` → `create-run` → enqueues all 6 steps.
5. `run-loop --segment-steps 3` → pauses with `SEGMENT_END` after 3
   steps; `status`; `run-loop` again → resumes and drains the queue.
6. `finalize` → `GOAL_COVERED`; `report`; `knowledge`; `audit`.
7. `export-pack` → `$WORK_ROOT/minimal-demo.kpack.zip`.
8. In a second isolated home: `first-run` again (your answer), then
   `import-pack` → `knowledge` → `audit` → `retest-pack`.
9. Negative test: a tampered copy of the pack must be refused on
   import — the script aborts if it is unexpectedly accepted.
10. New-style isolation (§12): after offline probe and interactive
    first-run, ingest with an explicit workspace and a conflicting
    `AUTOLEARN_BASE` inside the scratch root. The script aborts unless
    the seed is in the explicit workspace and no seed directory was
    created in the conflicting one.

## Measured results (historical: 2026-12-08, executor 1.1.0-r10, pre-hardening)

The numbers below describe the shipped historical trace, not the
current hardening behaviour: since then, `first-run` no longer installs
anything (manual-only policy), imported units land as CANDIDATE /
UNVERIFIED instead of keeping packaged VALIDATED status, `retest-pack`
reports `skipped_untrusted_package_tests` rather than re-deriving
packaged tests, and the strict pack verifier rejects more malformed
shapes. Re-running the script today produces equivalent flow but these
specific claims differ accordingly.

- `finalize`: `GOAL_COVERED` — g-violin-range UNDERSTOOD,
  g-cello-range UNDERSTOOD, g-c-major VALIDATED (above its PRACTICED
  requirement, because the covering unit is VALIDATED).
- Domain after the run: 6 units (3 CANDIDATE + 3 VALIDATED), audit
  0 problems.
- Export: 6 units, 0 revoked, source revision 9, full pack
  (1 seed + 3 passed tests carried, no evidence gaps). Pack sha256:
  `791f2581be87ca6d4d7fe86523b3f9b5613f1e7539868e96411cd4c735208a43`
- Import into the second home: 6/6 imported, 0 conflicts,
  0 downgraded.
- Retest: `preserved: true`, blind bank perfect 100.0 / wrong 0.0,
  3/3 VALIDATED tests re-derived, `fresh_model_capability:
  not_measured` (no fresh answers supplied — correct, not a gap).
- Audit of the imported domain: `with_problems: 0` (total 6,
  validated 3, 6 warnings — the seed record and the passed-test
  attestations travelled with the full pack; the R8 run's 6 "missing
  seed record" problems are closed because this pack is a full pack,
  not a light pack). Segment 1 paused with state `PAUSED` /
  stop reason `SEGMENT_END` (RC1-D) and resumed to finish.
- Tampered pack: refused, exit 2 —
  `integrity failure: knowledge.jsonl hash mismatch (package tampered
  or corrupted); refusing import`.
- `--workspace` isolation (§12): `probe --workspace <fresh-dir>`
  reports `workspace_writable` as that directory; `ingest
  --workspace` lands its seed there; the real tree has no trace of it.
  `AUTOLEARN_BASE` probe on the same directory reports
  `workspace_writable` as that directory too, with 12 ok / 2 unknown /
  5 failed and `host_mode: multi-agent-slice` (host tooling detection
  still reads the real `$HOME`, so `yt-dlp` and dispatch tooling are
  found — only the workspace is redirected).
- The real AutoLearn tree was untouched: no `LEARN-MINIMAL` run,
  contract, or domain exists there after the run.

## Three findings (real, keep them in mind)

1. **Fresh hosts get a new domain from `intent.py`.** On a host with
   no existing domains, `intent.py generate` proposes a new domain
   (`playable-ranges-violin`) and leaves `seed_ids` empty. The first
   version of this example ran with that proposal: the run fell back
   to the `generic_research` adapter, the jrpg practice checks did
   not run, and `finalize` reported `GOAL_UNCOVERED` with all three
   goals stuck at COVERED. The shipped `run.sh` fixes this by
   confirming the DRAFT before validating: it sets
   `domain_id: jrpg-orchestration` and `seed_ids:
   ["seed-minimal-ranges"]`, because the material is orchestral ranges
   and a triad spelling, which that adapter can check mechanically.
   That edit is a normal draft confirmation, and it is the reason the
   shipped trace ends in `GOAL_COVERED`.
2. **A pack does not carry seeds.** The imported domain audits with
   "missing seed record" until the seed files are transferred too.
   The seed text for this example is `seed-source.txt` in this
   directory; copying it into the new home's `seeds/` and re-ingesting
   closes the evidence gap. `retest-pack` still reports
   `preserved: true` — the knowledge survived the move; only the
   seed-backed evidence check needs the seeds.
3. **`bin/intent.py --out` was cwd-relative, not workspace-relative —
   fixed in RC1-A.** Relative `--out` paths now resolve under the
   workspace (never the cwd), absolute paths are used as given, and a
   relative path escaping the workspace (e.g. `../x.json`) is refused
   with exit 2 and nothing written. `bin/intent.py generate` also
   accepts `--workspace` like the executor CLI.
4. **Adapter loading searched the workspace only — fixed in RC1-A.**
   `core/domain.py:load_adapter` now searches the workspace
   `adapters/` first (a workspace adapter always wins) and falls back
   to the install tree's `adapters/`, so `step`, `audit`, `promote`,
   `regress`, `retest-pack` and friends work in a code-less workspace
   instead of crashing with `ModuleNotFoundError: No module named
   'generic_research'`. Install directory, adapter directory and
   data workspace are three separate things now; see `INSTALL.md`.
