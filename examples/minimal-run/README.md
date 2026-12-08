# Minimal example — a complete learning run from scratch

A from-zero learning example that runs in about four minutes,
in three isolated workspaces, without touching any real AutoLearn state.
Everything it does is recorded in `EXECUTION-TRACE.log` (2534 lines,
every command and its full output).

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

`run.sh` builds two isolated homes under a fresh temporary work root
(`mktemp -d` under `${TMPDIR:-/tmp}` by default; override with
`MINIMAL_WORK_ROOT`, or individual homes with `MINIMAL_MH` /
`MINIMAL_MH2` / `MINIMAL_MH3`). It takes its code from the tree the
script ships in (override with `AUTOLEARN_SRC`) and writes nothing
into that tree's state directories (RC1-A: no path is hard-coded to
the real tree any more). It then:

1. `probe` in the isolated learning home (expect 11 ok / 2 unknown /
   6 failed — `yt-dlp` missing on a fresh home — and
   `host_mode: persistent-slice`).
1b. `first-run` in the same home (RC1-GATE, 1.1.0-r10): an explicit
    “是” piped on stdin installs the missing `yt-dlp` into the
    home-local venv and verifies it; retried once if the live check
    fails on egress.
2. Ingests the seed (`ingest --kind local`).
3. Generates a contract with `bin/intent.py`, then confirms the DRAFT
   (see "Two findings" below).
4. `validate` → `create-run` → enqueues all 6 steps.
5. `run-loop --segment-steps 3` → pauses with `SEGMENT_END` after 3
   steps; `status`; `run-loop` again → resumes and drains the queue.
6. `finalize` → `GOAL_COVERED`; `report`; `knowledge`; `audit`.
7. `export-pack` → `minimal-demo.kpack.zip` (also shipped as
   `../packages/minimal-demo-1.1.0-r10.kpack.zip`).
8. In a second isolated home: `first-run` again (piped “是”), then
   `import-pack` → `knowledge` → `audit` → `retest-pack`.
9. Negative test: a tampered copy of the pack is refused on import.
10. New-style isolation (§12): `probe` and `ingest` under
    `--workspace` (fresh directory, real `$HOME`) and under
    `AUTOLEARN_BASE`, asserting the seed lands in the given workspace
    and not in the real tree; `first-run --workspace` (piped “是”)
    precedes the `ingest` there.

## Measured results (2026-12-08, executor 1.1.0-r10; RC1-GATE regeneration re-run, wall 3m55s)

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
