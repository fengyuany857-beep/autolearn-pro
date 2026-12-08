# Compatibility matrix — AutoLearn Pro 1.1.0-r10 + RC1-F dependency update

> RC1-F addition (2026-12-08, group F): a clean-HOME Bootstrap row, a
> Dependency Management section, and updated domain counts (jrpg 151/56).
> Nothing else in this file was changed. This copy lives in
> rc1-work/group-f/ for E group to merge into release/COMPATIBILITY.md
> during the RC1 package regeneration. Executor version is now 1.1.0-r10
> (bumped by the RC1-GATE patch, 2026-12-08; merged into the release by D group
> during the RC1-GATE package regeneration).

Date: 2026-12-08. All rows below are measured, not assumed. Anything
not listed here is **unverified** — do not read it as compatible.

## Hosts (measured with `probe` + `core/hostcap.py`)

| Host | Python | Tools | Probe ok / unknown / failed | host_mode | Degraded (in addition to the five always-degraded items) |
|---|---|---|---|---|---|
| Reference Linux host (full tooling, `yt-dlp` venv present, dispatch tooling present) | 3.12.3 | ffmpeg, ffprobe, pdftotext, curl present; PyYAML 6.0.1, requests 2.31.0 | 12 / 2 / 5 | `multi-agent-slice` | — |
| Fresh isolated `$HOME` on the same machine (R8 D-group minimal example, 2026-12-08, re-run after R8-A/B landed) | 3.12.3 | same, except `yt-dlp` absent | 11 / 2 / 6 | `persistent-slice` | `multi_agent` (no dispatch entry points under the new `$HOME`) |
| Same machine, real `$HOME`, `--workspace <fresh-dir>` (R8 D-group, 2026-12-08) | 3.12.3 | `yt-dlp` present (real `$HOME` venv), dispatch tooling present | 12 / 2 / 5 | `multi-agent-slice` | — (`AUTOLEARN_BASE` probe on the same dir: identical 12/2/5; only the workspace is redirected, host tooling detection still reads the real `$HOME`) |
| Fresh isolated `$HOME`, R7 clean install (2026-12-08) | 3.12.3 | same as above | 11 / 2 / 6 | `persistent-slice` | `multi_agent` |
| Clean `$HOME` via RC1-F Bootstrap (2026-12-08, group F acceptance) | 3.12.3 | ffmpeg, ffprobe, pdftotext, pdfinfo, curl present (base OS image); PyYAML 6.0.1, requests 2.31.0, numpy 1.26.4 present; `yt-dlp` 2026.12.06 installed by Bootstrap into `$HOME/workspace/tools/yt-venv` (the canonical path ingest reads); NO custom-skills, NO Muse history, NO dispatch tooling | Doctor 15 ok / 2 unknown / 2 optional-failed (the 2 failures are the two Muse-side Skills reported absent — explicitly NOT blockers) | `persistent-slice` | `multi_agent` (no dispatch entry points under the new `$HOME`) + the five always-degraded items |

**Always degraded, on every host measured (by design, not a defect):**
`long_run:single_session_10h`, `examiner:independent`,
`audio:transcription`, `billing:live` (UNKNOWN), `scheduler:cron`
(UNKNOWN). `lib:pypdf` / `lib:fitz` absent everywhere measured;
paper parsing uses `pdftotext`.

**Not verified:** Windows; macOS (the code is POSIX Python and
should run, but no macOS probe has been recorded); any host without
network access (the no-key search tier would report unavailable and
`web_search` would degrade — the executor would still run
seed-only contracts).

## Models (measured with the same blind task, blind-001 b01–b15)

Same 15 questions, one identical prompt, scored with
`bin/grade_blind.py` (R4 grader, unchanged). Reference point (R4,
local driver): native / research / validated / ablation live-answer
groups all scored **100.0** — a ceiling effect of 15 easy questions,
not proof of superiority. Nothing below should be read as "model X is
better than the package".

| # | Model / host | Call route | Result | Blind-001 grade |
|---|---|---|---|---|
| 1 | local-table / jrpg-orchestration (R5 core, offline, deterministic) | `core/model_adapter.py`, contract `model_adapter: local-table` | 6/11 answered locally, all 6 correct; 5 correctly `unsupported` (alto sax, bass clarinet, trumpet in D, flute range, glockenspiel — not in adapter tables) | n/a (subset). 10/10 verdictable cases incl. correctly-unsupported. (R5 update: adapter cello range unified to the blind standard (36,81); b03 now scores as a normal correct case, 11/11.) |
| 2 | qwen/qwen3.5-flash:free via xKiro gateway | gateway chat client, max-tokens 4096 | HTTP 200, twice. **Deterministically garbled output**: two answer streams interleaved mid-token; a retry returned byte-identical text. Unusable as returned. | **33.3** measured (per-item attribution fails on garbled text). Manual de-interleaved read suggests ~66.7 — reconstruction only, NOT a measured score. |
| 3 | cohere/command-a-reasoning via xKiro gateway | gateway chat client, max-tokens 8192 | HTTP 200, clean complete output. Wrong answers are genuine knowledge misses (b01, b02, b03, b05, b08, b15). | **53.3** (8/15) |
| 4 | deepseek-flash via api.deepseek.com | direct call, max_tokens 8192 | Full 15-q call FAILED (`finish=length`, reasoning consumed all 8192 tokens, empty content). 5-q batches mostly OK; the batch with the two refuse questions needed single-question calls. b12 alone completed but **guessed "120 BPM"** instead of refusing. | **60.0** measured; **80.0** after mechanical Unicode normalization only (♯/♭ → #/b). Genuine misses: b03, b08, b12. |

**Grader findings (grade_blind.py, R4 version):** Unicode accidentals
are not parsed (♯/♭ scores 0 even when the note is right); a bare "No"
is not a wrong-flag; b08 expects flute top D7 (blind standard table)
while C7 — the commonly cited practical top — scores 0.

**xKiro free roster** (live check 2026-12-08 ~02:57 Asia/Shanghai):
43 free models; Mistral models are NO LONGER in the free roster
(they were free on 2026-11-18), so the routine tier's free Mistral
lead currently has no free lead model.

## Domains

| Domain | Adapter | Units (measured) | Verified (VALIDATED) | Audit problems | Notes |
|---|---|---|---|---|---|
| `jrpg-orchestration` | `jrpg_orchestration` | 151 at 2026-12-08 (measured by RC1-F: `audit --domain jrpg-orchestration` → 151 units, 56 VALIDATED, 6 REVOKED, 0 problems) | 56 | 0 | 6 revoked. Full pack in `packages/`, freshly exported for 1.1.0-r10 at 151 units / 56 VALIDATED / 6 REVOKED (source revision 187; import 151/151, 0 downgraded, audit 0 problems — RC1-GATE regeneration by D group; pack re-exported for r10). NOTE: test_r8a item 4g, which asserts unit_count == 104, still fails on the live tree — pre-existing drift (the domain grew 104 → 151 during R8), not an RC1 regression. |
| `velmora` | `jrpg_orchestration` tables do not apply; learned via generic + model-driven loop, seed-only | 12 | 0 | 0 | Closed fictional system; single-source, so 0 promotions by design (R7 single-norm path judged 11/12 promotable, not yet promoted). One internal seed discrepancy (Tarn +14 vs example +13) recorded UNRESOLVED, not decided. |
| `playable-ranges-violin` (minimal example, first run) | generic fallback (fresh home, no jrpg domain yet) | 6 (3 CANDIDATE + 3 namespaced test records) | 0 | — | Intent-proposed new domain; the corrected example attaches to `jrpg-orchestration` instead — see `examples/minimal-run/README.md`. |
| any other `domain_id` | `generic_research` fallback | — | — | — | Objective corroboration only (≥2 independent sources). No mechanical practice checks beyond the generic ones. |

## Capability evidence (last measured, per round)

| Measurement | Result | When |
|---|---|---|
| E2E small-domain trial (baseline → learned) | L1 avg 2.5 → L4-CANDIDATE avg 94.0, sealed holdout 4 questions, 0 leakage | v1.0 acceptance |
| Kirby holdout-002 (9 q, 7 types) | C 100.0, no regression | R3 |
| Kirby holdout-003 (7 video-specific facts) | C 0 → 71.4 (+71.4), C−B = −28.6 (verified pack covered only 4/7 facts; B research pack covered all) | R3 |
| Kethran novelty baseline | 14.3, PASS | R5 |
| Kethran live comparison | A 14.3, B 92.9, C 92.9, D 100.0; C−B 0.0 | R5 |
| Velmora from-zero learning | 12/20 steps, 9.4 s wall, GOAL_COVERED 12/12, 0 interventions, 12 CANDIDATE, 0 VALIDATED | R6 |
| Velmora comparison (after 10:38 re-test + grader fix) | A 14.3, B 100.0, C 100.0, D 100.0 — test at ceiling, cannot distinguish groups; C−B = 0, D−C = 0 | R6 (corrected) |
| Brass migration (real domain) | written test 1/8 → 7/8; wrong-score repair FAIL → PASS | R6 |
| Inner-voice writing (SATB, real) | diagnosis 6/8 → learned 8/8; applied test A 10 / B 9 / C 10 (C−B +1, weak discrimination) | R7 |
| Cross-session recovery (new agent, pack + checkpoint summary only) | 3/3 passed | R6 and R7 |
| kpack round-trip (jrpg, R7 clean install) | 95 units exported → imported, zone + validation_status diff 0, 4 revocations applied, retest preserved, 31/31 validated tests re-derived, delta 0.0, fresh not_measured, audit 0 problems | R7 |
| kpack round-trip (minimal demo, R8 D-group) | 6 units, import 6/6, retest preserved, blind bank 100.0/0.0, 3/3 tests re-derived, fresh not_measured; tampered copy refused (integrity error) | R8 |

## Dependency management (RC1-F, 2026-12-08)

- Machine-readable manifest: `dependencies.json` (manifest_version 1,
  24 entries + a `muse_host_only_assumptions` list + a `not_dependencies`
  list). Every entry carries name, purpose, source, version constraint,
  category, install method, alternative, permissions, verify probe and
  an evidence field naming the code location / run record it was read
  from. No entry without evidence.
- Categories: `required` (CPython, POSIX stdlib incl. fcntl, requests,
  writable workspace), `optional` (yt-dlp, poppler-utils, ffmpeg/ffprobe,
  curl, PyYAML, numpy, pypdf/fitz, dispatch tooling, the two Muse-side
  Skills), `host_native` (scheduler/cron UNKNOWN, model driver,
  long-run single session NOT available, live billing UNKNOWN) and
  `external_service` (public web search, example.com fetch, YouTube,
  PyPI install source, independent examiner absent, ASR absent).
  Nothing is blanket-required.
- Bootstrap: `bin/bootstrap.py` — lays out a fresh workspace (code copy,
  never overwrites existing files), runs Doctor before/after, prints an
  install plan, and installs NOTHING without `--allow-install --yes`.
  Only user-local installs are ever performed (yt-dlp venv at
  `$HOME/workspace/tools/yt-venv`, `pip install --user` for
  requests/PyYAML/numpy). System packages are never auto-installed
  (exact manual command printed); no paid service is ever installed or
  configured; no global config is modified; no private data is sent.
- Doctor: `bin/doctor.py` — reuses `core/hostcap.snapshot()` verbatim
  for tiers/mode and adds real functional probes (see
  rc1-work/group-f/REPORT.md req 8 for the probe list). A required probe
  failure exits 2 with the failure named; an optional failure only
  degrades that task. Presence-only rows (curl, pypdf/fitz, Skills) are
  labelled as such and are never presented as functional proof.
- Muse-host-only assumptions found by scan (req 5): the yt-dlp venv
  path + youtube-transcript helper path hardcoded in bin/autolearn.py
  (NOT fixed — bin/autolearn.py is shared with RC1 groups A/D; Bootstrap
  installs yt-dlp into exactly that canonical path instead); the
  `~/workspace/autolearn` hardcodes in adapters/generic_research.py,
  adapters/jrpg_orchestration.py and core/evidence.py (FIXED via
  shared_edit — all sites now resolve through core.ioutil BASE or a path
  relative to the adapter file); dispatch-tooling paths in
  core/hostcap.py (labelled; absence already degrades to
  persistent-slice); the `persistence_scope` contract string and the
  default workspace path (labelled; defaults, not requirements).
- Skills are NOT prerequisites: `autolearn-pro` and `youtube-transcript`
  have no public source, repository or version (local-only Muse Skills)
  and are recorded UNVERIFIED in the manifest. The executor runs
  standalone: the full 7-function clean-home acceptance (video ingest,
  paper parse, network research, code execution, knowledge persistence,
  learning loop, kpack migration) passed with NO Skill present. The
  youtube-transcript helper path is assigned at bin/autolearn.py:510 and
  never called — ingest calls yt-dlp directly.
- Clean-home acceptance (2026-12-08, rc1-work/group-f/ACCEPTANCE.log):
  Bootstrap installed yt-dlp 2026.12.06; Doctor --live-video 15 ok / 2
  unknown / 0 required failures, host_mode persistent-slice; video
  ingest TRANSCRIPT_PLUS_FRAMES (875 cues); paper ingest
  FULL_TEXT_NO_FIGURES (1 page); network research 2 hits/query + 500-char
  fetch (after two time-varying shared-egress failures: 0 hits, then a
  RemoteDisconnected — same home, same code, minutes later: PASS);
  code execution tier available; learning loop finalize GOAL_COVERED
  (6 units, 3 VALIDATED); kpack migration 6/6 units, retest 6/6,
  tampered pack refused with an integrity error; audit 0 problems in
  both homes. Negative tests: yt-dlp hidden → local ingest still works,
  video ingest records UNREAD (not silent); Doctor --simulate-missing
  on a required probe exits 2 with the failure named.
- Residual findings (not fixed — out of F scope, for the coordinator):
  (a) with pdftotext absent from PATH, paper ingest crashes with an
  uncaught FileNotFoundError traceback and writes no seed record
  (explicit, not silent, but no UNREAD record); (b) the video-ingest
  code still attempts a download after yt-dlp is reported missing and
  records the resulting FileNotFoundError string; (c)
  core/research_tools.py `_web_search_once` has no try/except around
  the DuckDuckGo provider, so a DDG disconnect aborts that attempt
  instead of returning [] (observed as RemoteDisconnected escaping
  web_search after all retries).

## First-run gate (RC1-GATE, 2026-12-08) — how the gate reuses Doctor, Bootstrap and dependencies.json

The mandatory first-run gate (1.1.0-r10; contract:
`rc1-gate-work/TASK-BOOK.md`; user-facing flow: `INSTALL.md`,
`USER-MANUAL.md` §2.1; Skill rule: `SKILL.md` “强制首次启动门禁”)
builds no new dependency-detection system. It reuses the RC1-F
assets, in three roles:

- **Detection — Doctor (`bin/doctor.py`) + `core/hostcap.snapshot()`.**
  The gate's present/missing verdicts come from Doctor's functional
  probes (a real subprocess run, a real parse, a real fetch, a real
  subtitle fetch — never a presence/import check), with the hostcap
  tiers and degraded list reused verbatim from
  `core/hostcap.snapshot()`. The gate shows the same per-dependency
  verdicts Doctor prints; a component counts as present only after
  its functional probe passes. Presence-only rows (curl, pypdf/fitz,
  the two Muse-side Skills) stay labelled as such inside the gate
  display and are never presented as functional proof.
- **Display + install — Bootstrap (`bin/bootstrap.py`) + `dependencies.json`.**
  The gate's component list is the manifest itself
  (`dependencies.json`, manifest v1, 24 entries): each entry's `id`
  is the component key recorded in the state file's `installed` /
  `declined` lists, and each entry's `source`, `purpose`,
  `version_constraint`, `category`, `install` and `permissions`
  fields are what the gate displays for a missing component — source
  (where it comes from), purpose (what it is for), and permissions
  (what the install would need) — so the user judges the
  authorization from the manifest's own evidence-backed fields, not
  from a paraphrase. Installs go through Bootstrap's existing path
  only: user-local installs (yt-dlp venv at the canonical path,
  `pip install --user` for requests / PyYAML / numpy) behind
  `--allow-install --yes`; system packages are never auto-installed
  (exact manual command printed, component stays missing-manual);
  no paid service is ever installed or configured; no global config
  is modified; no private data is sent. Nothing in the manifest is a
  paid service and nothing in it requires a Muse Skill to be present,
  so the gate's installable set contains no paid or system-level item
  by construction — any such item, if it ever appeared in the list,
  must be marked not installable per the contract.
- **State — `<workspace>/.autolearn/first-run.json`.** The gate
  writes its decision per workspace (`initialized`, `decision`,
  `decided_at`, `installed`, `declined`, `failed_attempts`,
  `executor_version`, `workspace`). The `installed` / `declined`
  lists use manifest component keys (`id`), so a later reader can
  resolve every key back to its manifest entry. `executor_version`
  records the executor that took the decision (1.1.0-r10 for this
  release).

`dependencies.json` content is unchanged by the gate patch except
`executor_version`, which A group bumps from 1.1.0-r9 to 1.1.0-r10
alongside the code bump; the 24 entries, the manifest version, the
`muse_host_only_assumptions` list and the `not_dependencies` list are
untouched. Authority and refusal scope (coordinator rulings G2/G3,
2026-12-08): the authoritative entry is `bin/autolearn.py first-run`;
`bootstrap --first-run` must behave identically, and any divergence
is a product defect, not a choice between entries. Only a missing
*required* dependency hard-refuses a run mode; a missing *optional*
dependency (e.g. `yt-dlp`) degrades as before instead of refusing —
video ingest records `UNREAD` naming the missing `yt-dlp`, local
ingest works.
The gate's 10-scenario verification is complete (C
group, `tests/test_rc1gate.py`, 11/11, coordinator re-run 2026-12-08);
see `CHANGELOG.md` 1.1.0-r10.

## UNVERIFIED (do not read as compatible)

- Claude Code dispatch tiers (`dispatch_claude.py`): not tested in
  R5–R8. Routine tier's free Mistral lead models are absent from the
  current free roster; standard/critical tiers are paid and out of
  scope (no paid authorization).
- OpenAI/GPT lane via xKiro, and any other xKiro model not listed
  above.
- Multi-turn context, tool calling, streaming, image inputs via the
  xKiro helper.
- Independent examiner, live listening verification, ASR, OCR:
  still absent (hostcap degraded / probe failed_or_absent), as in R4.
- Any model/host/domain not named in the matrix above.
- macOS and Windows hosts; offline hosts (no network).
- `retest-pack` fresh-model capability for any pack (no
  `--fresh-answers` measurement has been run for the shipped packs;
  the sections honestly report `not_measured`).
