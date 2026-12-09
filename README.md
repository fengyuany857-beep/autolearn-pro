# AutoLearn Pro — Portable Release 1.1.0-r10

A self-contained release of the AutoLearn Pro learning executor ("release
candidate", 2026-12-08). It is a **learning executor**, not a teacher: you
give it a learning contract (what to learn, from which materials, under
which budget), and it extracts claims from seed material, checks them with
mechanical practice, records verified content into a domain knowledge
package, and can export that package to another host. It does not think for
you and it does not grade itself: capability is measured only by sealed,
independent testing, never by the executor's own score.

**Release status: CANDIDATE.** Publication of knowledge as PUBLISHED
requires an independent examiner or a human approver; this release has
neither connected. See `LIMITATIONS.md` before relying on anything here.

## What is in this package

| File / directory | Contents |
|---|---|
| `SKILL.md` | Driver Skill (authoritative source: the Muse-side `autolearn-pro` Skill, shipped verbatim) + a generic-host playbook appendix carried over from the previous release: what this is, what it can do, how to call it, inputs/outputs, limits. Includes the mandatory first-run gate section (1.1.0-r10). |
| `CORE.md` | AutoLearn Core: module map, what is generic vs what is a domain plugin. |
| `RUNTIME.md` | The runtime: `bin/autolearn.py` CLI reference and how a run works. |
| `ADAPTERS.md` | Model / Host / Domain adapter interfaces: the exact contracts and how to add a new adapter, with a minimal example. |
| `KPACK.md` | Portable knowledge packages (`autolearn-kpack` v1): format, verification, and the two real example packs in `packages/`. |
| `INSTALL.md` | Installation dependencies and host probing (`probe`), including the `yt-dlp` virtualenv that a clean install is missing. |
| `USER-MANUAL.md` | User manual: install, start one real learning run, pause/resume, export a package. |
| `COMPATIBILITY.md` | Compatibility matrix: host / model / domain combinations actually measured, and what is NOT verified. |
| `dependencies.json` | Machine-readable dependency manifest (RC1-F): 24 entries, each with install, alternative, permissions, and a functional verify probe. |
| `bin/bootstrap.py`, `bin/doctor.py` | Bootstrap (workspace layout + MANUAL-ONLY install plan; installs nothing — `--allow-install`/`--yes` are recognised but fail early; use `first-run`) and Doctor (functional dependency probes, not presence checks). |
| `CHANGELOG.md` | Version and change record, v1.0 → 1.1.0-r10, per round. |
| `LIMITATIONS.md` | Honest limits: no independent examiner, no listening evaluation, no ASR/OCR, cost UNKNOWN, no continuous scheduling, flaky external search. |
| `bin/`, `core/`, `adapters/` | The executor code itself (snapshot, see hashes below). |
| `tests/` | The regression test suite (last measured results in `CHANGELOG.md`; not re-run for this release). |
| `blind/` | The blind-bank grader fixtures (`grade_blind.py` needs `questions.json`, `answers.json`, `standard_tables.json`). Sealed capability material (`holdout/`, `blind/sealed/`) is intentionally NOT shipped. |
| `packages/` | Two real exported knowledge packs (see `KPACK.md`) plus the 12 R4/R5 test-fixture text files (`poison-*.txt`, `r5-claims-*.txt`) that `bin/check_isolation.py` verifies as the R4 archive. |
| `examples/minimal-run/` | A from-scratch learning example with its real execution trace (`run.sh` + `EXECUTION-TRACE.log`). |

## Quick start (10 minutes)

```bash
# From a stock clone of this repository — no need to move the tree into
# your HOME first; run.sh creates its own fresh workspace under $TMPDIR.
# 1. Self-check (offline)
python3 bin/autolearn.py probe --no-live
# 2. Run the minimal example interactively (it refuses a non-TTY stdin;
#    answer each first-run prompt yourself — it installs nothing)
bash examples/minimal-run/run.sh
# 3. Read the trace it prints at the end (a NEW trace under its fresh
#    work root, e.g. $TMPDIR/autolearn-minimal-*/EXECUTION-TRACE.log —
#    the shipped EXECUTION-TRACE.log is a historical artifact, not this run)
```

Full instructions: `USER-MANUAL.md`. Installation detail: `INSTALL.md`.

## Snapshot identity

- Executor version: **1.1.0-r10** (`bin/immunity.py:54`).
- `bin/autolearn.py` sha256:
  `97379302345bc6b47095852a22be504cfbdac5cfe07efc9534b1c7e0c89cc34a`
- Minimal-demo pack sha256:
  `791f2581be87ca6d4d7fe86523b3f9b5613f1e7539868e96411cd4c735208a43`
- jrpg-orchestration pack sha256:
  `74ca663ae814a4597121c4bbbde2d985d63fbd4740e78d39b069c7c0a109b11a`
- Package hash list: `HASHES.sha256` covers the files of the **original
  snapshot** only — a baseline. Files changed after that snapshot (the
  security-hardening edits on this branch) intentionally do not match;
  it is a tamper-evidence baseline, not a manifest of this checkout.

## The one rule that changed during this release

The executor anchors all state at a workspace root that **used to be**
hardcoded to `$HOME/workspace/autolearn` (`core/ioutil.py:14` in
the version current as of the R7 manual). During this release round (R8, group A)
that became configurable — verified by this group on 2026-12-08:

- `--workspace <dir>` (CLI flag on `bin/autolearn.py`), or
- `AUTOLEARN_BASE=<dir>` (environment variable; `AUTOLEARN_WORKSPACE`
  is accepted as an alias), or
- the historical default `$HOME/workspace/autolearn` when neither is
  given (byte-identical to the old behaviour).

Priority: explicit flag > environment variable > default. Both new
routes were measured: `probe --workspace <fresh-dir>` reports
`workspace_writable` as that directory, and an `ingest` under
`--workspace` lands its seed there, not in the real tree (trace:
`examples/minimal-run/EXECUTION-TRACE.log` §12). The `$HOME` swap
still works and is what the minimal example's main sections use.

One hole remains (R8-A gaps, found by this group, not fixed here):
`bin/intent.py generate --out <relative-path>` writes relative to the
**current working directory**, not to the workspace — so with
`AUTOLEARN_BASE` set but a different cwd, the generated contract lands
outside the workspace. Pass an absolute `--out` path, or run from
inside the workspace directory. Second hole (fixed on this branch):
adapter modules used to load from the workspace only; they now resolve
the workspace `adapters/` override first, then the shipped `adapters/`
tree (see `ADAPTERS.md`).
