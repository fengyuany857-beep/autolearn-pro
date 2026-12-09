# Version and change record — v1.0 → 1.1.1

Executor version is a single constant: `bin/immunity.py:54`
(`EXECUTOR_VERSION`), mirrored in the `bin/autolearn.py` module
comment. The executor in this directory reports **1.1.1**;
tag **v1.1.1** is the merged security-hardening release with the
first-run gate fix (PR #1, 2026-12-09; gatefix branch `r11-gatefix`,
2026-12-09/10).

## 1.1.1 — merged security hardening + first-run gate fix (2026-12-10)

Merge of `security-hardening-rc1` (PR #1): source audit of the 1.1.0-r10
frozen release plus eight remediation rounds (b1–b8) against the P0-02
knowledge-package path-boundary residual. Independent Codex verification
concluded PARTIAL through b8: V7-01 (missing-lock corrupt-journal refusal
creating `.lock`) and V7-02 (`cmd_decision_request` pre-lock `_load_run`
blocking recovery) confirmed fixed in scope; ten regression suites 205
items passing, old suite 14/0. The merged release then failed its
first-run gate (7/11: S04 genuine regression, S05 test outdated after the
audit removed the dependency-override path, S07/S09 missing donor
fixtures), so the release was held and the gate was fixed on branch
`r11-gatefix` (commit `0febce6`, merged as `d5fed77`): S04 restores the
missing-required-dependency hard refusal (run-loop/step exit 2 naming
requests, as in r10); S05 rewrites the install-failure test to the
hardened manual-only behaviour. Gatefix verification: Devin self-check
11/11 gate, 205 regression items, 14/0 old suite; Codex independent
re-verification reported FAIL (gate 10/11, old suite 10/4), both failures
traced to the verifier sandbox (no egress: live probes all ProxyError;
Chinese locale with the legacy harness feeding English `no`, which
first-run correctly rejects by design) — Muse re-verified the same fixed
commit in a networked environment with correct locale: gate 11/11, old
suite 14/0 (evidence: `MUSE-REVERIFY-r11-gatefix.md` in
`security-audit-work/`; the Codex FAIL is recorded, not hidden). Known
unrepaired: V8-01 (top-level valid JSON non-object in `.txn.json` raises
unnormalized `AttributeError` instead of `WorkspacePathError`;
zero-write evidence, no out-of-bounds write found). Accepted residuals:
R1/R3/R4/R8, crash windows, unlocked run readers. Still OPEN: GP-002
formal audit, LICENSE / third-party rights, blind-test sealing, remote
install acceptance. P0-02 is not claimed fixed; normal single-user
successful operation is unaffected. Example knowledge packs renamed from
`*-1.1.0-r10.kpack.zip` to `*-1.1.1.kpack.zip` (inner manifests keep the
r10 export provenance). Frozen manifest regenerated for this tag (see
`HASHES.sha256`).

## 1.1.0-r10 — mandatory first-run gate (2026-12-08)

Install-experience and dependency-authorization patch, not a new
research round. No other learning feature changed; no knowledge base
rebuilt; frozen scope otherwise. Executor code changes are the gate
(A group: `core/firstrun.py`, `main()` dispatch-layer gate,
`bin/bootstrap.py --first-run`, `bin/intent.py` gate, `run-loop`
child `--workspace` pass-through + re-check, version bump).

- **Gate (three places, one contract):** the rule lands in
  `SKILL.md` (“强制首次启动门禁”), in Bootstrap
  (`bin/bootstrap.py --first-run`, sharing the core flow
  `core/firstrun.py` with the `first-run` command — no second
  implementation), and in the runtime entry
  (`bin/autolearn.py first-run` / `first-run-status`). A fresh
  workspace locks all learning / research / practice /
  knowledge-writing commands until the one-time first-run flow
  completes (locked: `ingest`, `create-run`, `step`, `run-loop`,
  `expand`, `enqueue`, `commit`, `promote`, `revoke`, `quarantine`,
  `publish`, `export-pack`, `import-pack`, `eval`, `compare`,
  `grade-live`, `finalize`, `decision-request`, `submit-proposal`,
  `transfer-check`, `apply`, `retest-pack`, `regress` (write),
  `cancel` (write); `bin/intent.py` gated the same way; read-only
  `probe`, `audit`, `status`, `standards`, `knowledge`,
  `first-run`, `first-run-status` not locked). Locked commands exit
  2 with the reason and the `first-run` pointer. The gate check sits
  in `main()` dispatch, so direct CLI invocation cannot bypass it;
  `run-loop` children re-check with `--workspace` passed through;
  resume and adapter switching cannot bypass it either.
- **Question and the two paths:** only an explicit “是” / “否”
  (or “Yes” / “No” in English) counts; anything else is invalid
  (interactive: re-asked up to 3 times, then exit 2, state
  unchanged; non-interactive: exit 2 at once, state unchanged, no
  guessing). “Yes” installs only the missing dependencies inside
  the displayed, authorized scope, then verifies each with a real
  functional probe; all required items passing writes
  `initialized=true, decision=yes`. Any required failure leaves
  `initialized` false, records the failure, keeps the lock, and
  allows retry. “No” installs nothing and writes
  `initialized=true, decision=no`; only features whose dependencies
  the environment already satisfies may be used, and a command whose
  required dependency is missing refuses that run mode (exit 2,
  naming the dependency).
- **Consent scope:** install consent does not authorize paid
  services, system-level modifications, additional permissions, or
  transmission of private data. Paid / system-level components never
  appear as installable in the list.
- **State persistence:** `<workspace>/.autolearn/first-run.json`
  (`initialized`, `decision`, `decided_at`, `installed`,
  `declined`, `failed_attempts`, `executor_version`, `workspace`),
  per workspace, never inherited across workspaces. The shipped
  package is uninitialized by default (no pre-initialized state
  file inside).
- **Dependency reuse, no new detection system:** the gate reuses
  `core/hostcap.snapshot()`, `bin/doctor.py` functional probes and
  `dependencies.json` (manifest v1, 24 entries — content unchanged
  except `executor_version`, bumped by A group); missing components
  are displayed with their manifest source / purpose / permissions.
  See `COMPATIBILITY.md` (“First-run gate”).
- **Docs:** `SKILL.md` gate section (real tree
  `~/workspace/custom-skills/autolearn-pro/SKILL.md`); new first-run
  sections in `INSTALL.md` and `USER-MANUAL.md` §2.1; gate limits in
  `LIMITATIONS.md` §15; this entry.
- **Verification — VERIFIED 11/11:** the 10-scenario
  gate suite (`tests/test_rc1gate.py`, C group: first run, invalid
  answer, consent install, refusal, install failure, repeat run,
  direct-CLI bypass, cross-workspace authorization isolation, plus
  resume bypass and adapter-switch bypass) passed 11/11 (10 scenarios
  + regression) in C group's run and again in the coordinator's
  independent re-run (2026-12-08 18:25, ~830 s, exit 0). Coordinator rulings recorded
  2026-12-08 17:06 (see `RC1-GATE-PROGRESS.md`): G1 — test-manifest
  override hook `AUTOLEARN_DEPENDENCIES_JSON` (A group to implement,
  test-only; V-group independent verification must not use it to
  fake results); G2 — the Runtime entry `bin/autolearn.py first-run`
  is authoritative, `bootstrap --first-run` must behave identically,
  divergence is a product defect; G3 — only a missing *required*
  dependency hard-refuses a run mode, `yt-dlp` missing degrades video
  ingest to `UNREAD` instead of exiting 2. Package regeneration (D group, new
  HASHES + new fingerprint — the r9 fingerprint must not be reused)
  follows A+B+C completion and coordinator verification.
- **Known limits carried into this release (see `LIMITATIONS.md`
  §15):** no prompting in non-interactive environments (caller must
  supply an explicit choice); `examples/minimal-run/run.sh` performs
  its own first-run step (piped “是”, retried once) per workspace, so
  a bare copy no longer stops at the first write command;
  “no” discovers unavailability one command at a time; every new
  workspace asks again; the state file is plain JSON with no tamper
  protection; publication ceiling still CANDIDATE; cost and
  inference time UNKNOWN; no independent examiner; no graduation
  declared.

## 1.1.0-r9 — RC1 V-fix + package regeneration (2026-12-08)

No new features: RC1 targeted close-out, frozen scope. Executor code
changes are the V-fix (RC1-V) three items, verified by full regression
(coordinator, 2026-12-08: 19 test files pass except the known
pre-existing `test_r8a` 4g — a hardcoded `unit_count == 104`
expectation vs the live 151-unit domain; two-domain audit 0 problems;
`regress` jrpg 56 kept / 0 demoted; `check_isolation` on the real tree
CLEAN):

- **RC1-V (isolation + subtitle fallback + §11 honesty):**
  `bin/check_isolation.py` no longer crashes when `blind/sealed/` is
  absent (sealed-dependent checks B/D/F recorded as skipped, not
  failed); `retest-pack` on a workspace without a blind bank reports
  `preserved: true` with the blind bank skipped instead of a misleading
  `preserved: false`; video subtitle fetch falls back from `en-orig`
  to bare `en` auto subtitles (`subtitle_track: en-auto`,
  `subtitle_fallback: true`); `LIMITATIONS.md` §11 now states honestly
  that `tests/` ships as the development regression suite, not a
  self-contained re-runnable package (V group: 4 of 18 files runnable
  as shipped).
- **RC1-E (this regeneration):** package regenerated with fresh
  kpacks (below); the 12 R4/R5 test-fixture text files
  (`packages/poison-*.txt`, `packages/r5-claims-*.txt`) now ship with
  the package, so the shipped `bin/check_isolation.py` runs clean on
  the package itself.
- **Known limits carried into this release (see `LIMITATIONS.md`):**
  generic fallback domains do not support `grade-live` (clean rc=2);
  `test_r8a` 4g (see r8 entry); no independent examiner; cost and
  inference time UNKNOWN; publication ceiling still CANDIDATE; no
  graduation declared.

**Regenerated package (E group, 2026-12-08):** code snapshot
re-copied from the live tree; both kpacks freshly exported —
`minimal-demo-1.1.0-r9.kpack.zip` (6 units, full pack, source
revision 9, seeds 1, passed tests 3) from the re-run minimal example
(1m32s, `GOAL_COVERED`, import 6/6, audit 0 problems, retest
preserved, tampered pack refused) and
`jrpg-orchestration-1.1.0-r9.kpack.zip` (151 units / 56 VALIDATED /
6 REVOKED, source revision 187, seeds 26, passed tests 40; import
151/151, 0 downgraded, audit 0 problems in a code-less workspace).
Clean-environment re-verification: minimal example as shipped,
minimal-adapter example (16 s `run-loop --workspace`,
`GOAL_COVERED`, audit 0 problems, wrong-answer FAIL),
subtitle-fallback video ingest `J7C-U9tVuL0` (134 s,
`TRANSCRIPT_PLUS_FRAMES`, `subtitle_track: en-auto`, 78 cues,
27 claims — previously UNREAD, 0 claims), shipped-package
`check_isolation` rc=0 `pass: true` (C checks 22/22, B/D/F skipped
as designed). Full evidence:
`rc1-work/group-e/REPORT-PHASE3.md` (not shipped).

## 1.1.0-r8 — RC1 targeted fixes + package regeneration (2026-12-08)

No new features: RC1 is a targeted close-out of the R8 release, frozen
scope. Executor code changes, all verified by full regression
(coordinator, 2026-12-08: 17 of 18 test files pass; `test_r8a` 32/1
with the single failure the known pre-existing 4g — a hardcoded
`unit_count == 104` expectation vs the live 151-unit domain, present
before RC1; two-domain audit 0 problems; `check_isolation` CLEAN;
regress jrpg 56 kept / 0 demoted):

- **RC1-A (install / workspace decoupling):** `bin/intent.py --out`
  resolves relative to the workspace (absolute honored, `../` escape
  refused, new `--workspace` flag); `core/domain.py:load_adapter`
  falls back to the install tree's `adapters/` (workspace adapters
  still win); `run-loop` children inherit `--workspace` explicitly
  (`_child_argv`, 8 spawn sites); `run.sh` fully parameterised
  (`AUTOLEARN_SRC` / `MINIMAL_WORK_ROOT` / per-home overrides, no
  hard-coded real-tree path); empty-workspace `audit` no longer
  crashes.
- **RC1-B (kpack evidence migration):** full packs carry the seed
  manifest + passed-test attestations; light packs still downgrade
  VALIDATED units on import (now verified against a freshly exported
  light pack, 56 downgraded).
- **RC1-C (transfer evidence):** `TRANSFERRED` requires verified
  evidence (or an explicit contract opt-out, labelled
  self-asserted-only).
- **RC1-D (unified run state):** `SEGMENT_END` now reports `PAUSED`
  (resumable), not `TERMINATED`; `finalize` no longer rewrites a
  pause record; drain loop aborts after 3 consecutive child failures
  (`TOOL_BLOCKED` / `FAILED`).
- **RC1-E (this regeneration):** dependency install notes (POT
  subsection, from-zero verification status), ingest degradation rules,
  minimal-adapter example now a real file (`adapters/interval_check.py`),
  package regenerated with fresh kpacks (below).
- **RC1-F (dependency management + universal bootstrap):** machine-readable
  `dependencies.json` (24 entries), `bin/bootstrap.py` +
  `bin/doctor.py` (functional probes, not presence checks), updated
  `COMPATIBILITY.md` (clean-HOME Bootstrap row, Dependency Management
  section), `tests/test_rc1f.py` (15/15).
- **RC1-A-fix / A-fix2 / F-fix:** adapter hard-coded workspace paths
  now resolve through `core.ioutil.BASE`; generic `_package_units`
  zone filtering fixed; missing-dependency degradation (pdftotext /
  pdfinfo guarded to UNREAD, yt-dlp missing skips the download attempt,
  DuckDuckGo branch guarded); two test-harness non-idempotence defects
  fixed (`test_r8b` run cleanup, `test_rc1a_fix2` tmp cleanup).
- **Known limits carried into this release (see `LIMITATIONS.md`):**
  generic fallback domains do not support `grade-live` (clean rc=2,
  `has no score_live_answers` — a missing feature, not a crash);
  `test_r8a` 4g (see above); no independent examiner; cost and
  inference time UNKNOWN; publication ceiling still CANDIDATE; no
  graduation declared.

**Regenerated package (E group, 2026-12-08):** code snapshot
re-copied from the live tree; both kpacks freshly exported —
`minimal-demo-1.1.0-r8.kpack.zip` (6 units, full pack, source
revision 9, seeds 1, passed tests 3) from the re-run minimal example
(1m37s, `GOAL_COVERED`, import 6/6, audit 0 problems, retest
preserved, tampered pack refused) and
`jrpg-orchestration-1.1.0-r8.kpack.zip` (151 units / 56 VALIDATED /
6 REVOKED, source revision 187, seeds 26, passed tests 40; import
151/151, 0 downgraded, audit 0 problems in a code-less workspace).
Clean-environment re-verification: minimal example as shipped,
minimal-adapter example (22 s `run-loop --workspace`,
`GOAL_COVERED`, audit 0 problems, wrong-answer FAIL),
`pip install yt-dlp` from zero (2026.12.6, 18.5 s) + video ingest
55.7 s `TRANSCRIPT_PLUS_FRAMES`. Full evidence:
`rc1-work/group-e/REPORT-PHASE2.md` (not shipped).

## v1.0 — initial acceptance (2026-12-07)

First working executor: contract validation, run/ledger/checkpoint,
seed ingest (video subtitles, paper, audio metadata), step execution,
holdout blind evaluation, knowledge packages (four zones), publish
gate (CANDIDATE by default, PUBLISHED needs approval). End-to-end
small-domain trial: baseline L1 average 2.5 → learned L4-CANDIDATE
average 94.0 on a sealed 4-question holdout, 0 leakage. Budgets,
cancellation, leases, and idempotency verified. Publication ceiling
CANDIDATE; no independent examiner; cost and inference time UNKNOWN.

## 1.1.0-r4 — learning quality and knowledge immunity (2026-12-08, round 4)

- `bin/immunity.py`: four claim-type admission gates (FACT / THEORY /
  METHOD / AUDITORY — auditory claims can never be promoted), five
  source tiers, lineage normalization and reprint folding, conflict
  detection into quarantine, `quarantine` / `revoke` with dependency
  tracking and downgrade, `standards` command.
- Run-loop quality: `expand` only from the current contract's scope;
  per-round ledger records expected vs actual gain, failures, resource
  use, model label, strategy/weight changes; tampered budgets or
  standards are refused and recorded.
- Evaluation rebuild: seven-dimension rubric (`eval/DIMENSIONS.md`),
  blind bank (15 questions) + independent standard table
  (`blind/standard_tables.json`) + grader (`bin/grade_blind.py`),
  4 orchestration practice tasks + MusicXML objective checker.
- Tests: `test_immunity_r4.py` 65/65, `test_runtime_r4.py` 28/28
  (including real SIGKILL recovery, scope isolation, tool timeout
  process-group kill, duplicate-submit idempotency, cost gate).
- Headline (honest): blind six groups 100.0, one 93.3; practice checks
  42/42; the evaluation tools are at ceiling and did not distinguish
  groups — no superiority claimed, no graduation declared.

## 1.1.0-r5 — decoupling, host probing, portable knowledge packages (2026-12-08, round 5)

- **Decoupling:** generic core extracted to `core/` (`ioutil`,
  `research_tools`, `domain` registry, `model_adapter`, `naming`,
  `hostcap`, `kpack`); the JRPG adapter became a domain plugin; the
  core no longer imports it; model calls go through the
  `ModelAdapter` interface (local table + driver implementations; no
  model name hard-coded in core).
- **Host probing:** `core/hostcap.py`, five measured tiers
  (conversation / web search / code execution / persistent run /
  multi-agent) deriving `host_mode` / `degraded`, stamped into run
  reports. This host: `multi-agent-slice`.
- **Portable knowledge packages:** `autolearn-kpack` v1
  (`export-pack` / `import-pack` / `retest-pack`): manifest + sha256,
  old-version and tamper refusal, revocation propagation, import
  records `adapter_from_domain` on the target manifest. Verified 9/9.
- Fixes: practice-commit namespacing (`k-x::fact-check`, R4 harp
  loss fixed); ledger `new_units` counts real deduped new units;
  range tables unified with the blind standard (viola C3–E6, cello
  C2–A5); bilingual (EN/中文) grader keyword sets.
- Blind isolation: `bin/check_isolation.py` reports ISOLATION CLEAN;
  poison packages de-labelled, questions/keys separated.
- Stranger system Kethran: seed + 14 questions + first-principles
  grader; novelty baseline 14.3 PASS; live A 14.3 / B 92.9 / C 92.9 /
  D 100.0; C−B 0.0.
- Tests: immunity 66/66, runtime 29/29, remediation 16/16,
  `test_r5.py` 68/68.
- Compatibility matrix first published (`COMPATIBILITY-R5.md`) — see
  `COMPATIBILITY.md` for the updated matrix.

## 1.1.0-r6a — autonomous cognitive learning (2026-12-08, round 6)

- Model-driven loop: `core/decision.py` + `decision-request` /
  `submit-proposal` + `run-loop --model-driven` (proposal timeout 30 s
  → rule fallback recorded as `source=rule-fallback`); `finalize`
  gains `GOAL_UNCOVERED` / `GOAL_COVERED` (only for contracts with
  `learning_goals`); decisions recorded in `runs/<run>/decisions.jsonl`
  + `DECISIONS.md`.
- New stranger system Velmora (no Kethran reuse): naming rule,
  five transposing instruments, weave V1–V4, Rill/Tarn chords; seed,
  14 questions, sealed rule table, grader.
- From-zero learning LEARN-VELMORA-001-r1: 12/20 steps, 9.4 s wall,
  GOAL_COVERED 12/12, 0 interventions, 12 CANDIDATE, 0 VALIDATED
  (single seed cannot meet the ≥2-independent-sources practice rule).
  Tarn seed example (+13) conflicts with the +14 rule — recorded
  UNRESOLVED, not decided.
- Real-domain migration (brass stopped notes): written test 1/8 →
  7/8; wrong-score repair FAIL → PASS. Multi-step transposition
  derivation still weak (d04 wrong after learning).
- Cross-session recovery: a fresh agent, given only the knowledge
  package + checkpoint summary, passed 3/3.
- Defect fixes: boilerplate filtering, structured conflict detection,
  three grader bugs (Unicode accidentals, bare "No", yesno_range
  substring), poison partial credit, kpack retest test separation.
- Tests: `test_r6a.py` 31/31, `test_r6_c1.py` 55/55.
- Known issues carried forward: `check_isolation` 4 items failing on
  2026-12-07 registry lag (not rebuilt); `test_r5` live-search probe
  environmentally flaky; parallel edits to shared files risk
  overwriting each other.
- Correction (2026-12-08 10:38, after the R6 record was written): the
  Velmora comparison was completed by re-test — A 14.3, B/C/D all
  100.0. The test is at ceiling and cannot distinguish the groups;
  C−B and D−C are both 0. The R6 record's "C and D did not answer"
  paragraph is superseded by this correction.

## 1.1.0-r7 — real-world learning and productization (2026-12-08, round 7)

- **Learning-completion semantics:** five-level evidence ladder
  COVERED / UNDERSTOOD / PRACTICED / VALIDATED / TRANSFERRED
  (`core/decision.py`); contracts requiring PRACTICED or above no
  longer stop at full COVERED (`finalize` reports `GOAL_UNCOVERED`,
  the model-driven loop keeps proposing practice). Segmented runs:
  `run-loop --segment-steps N` (SEGMENT_END pause, resume under the
  same frozen contract and cumulative budget — never presented as a
  10-hour background run). Demo: 3 rounds, 5 steps, GOAL_COVERED, two
  goals VALIDATED at PRACTICED requirement, 0 interventions.
  Tests: `test_r7a.py` 35/35.
- **Evidence mechanism:** four evidence kinds (`core/evidence.py`:
  faithfulness / factuality / derivation / application); a
  single-source promotion path for closed normative systems
  (source-located quote + independent re-derivation, explicitly
  recorded — faithful quotation alone never promotes). Velmora 12
  units judged 11/12 promotable, 1/12 refused; Tarn stays UNRESOLVED.
  Fact-overlap false positives fixed (Jaccard ≥ 0.8; 20 false alarms
  → 0).
- **Minimal entry:** `core/intent.py` + `bin/intent.py`
  (`generate` / `identify`): natural-language intent → DRAFT contract
  (domain identification with auditable rationale, zero fee
  authorization by default). Two real end-to-end inputs passed
  (YouTube video → jrpg, local score → jrpg); domains unpolluted.
- **Real specialism — inner-voice writing (SATB):** diagnosis 6/8 →
  learned 8/8; learning run 13 steps, 0 interventions; domain 79/26
  → 92/30. Applied test on an unseen 8-bar melody: A 10 / B 9 / C 10
  (C−B +1 — weak discrimination, honestly reported); 16-bar SATB
  MusicXML generated in one pass via a compact spec + generator
  script; no listening evaluation exists, so the result is downgraded
  accordingly.
- **Cross-session recovery:** 3/3 (same protocol as R6).
- **Candidate usable version:** user manual finalized (1.1.0-r7);
  two clean-install runs passed (1.1.0-r6a+patch and 1.1.0-r7):
  probe 11/2/6 in a clean home, learning, SEGMENT_END recovery,
  export diff 0, retest preserved. Key finding: `cp -r` does not
  isolate (`core/ioutil.py:14` hardcodes BASE) — clean `$HOME`
  isolation is the method. Video ingest was NOT retested in the
  clean install (yt-dlp missing there) — see `INSTALL.md` for the fix
  this release adds.
- **Known issues carried into R8:** `check_isolation` 5 items failing
  (registry lag, not rebuilt); practice PASS test evidence not linked
  back to the original CANDIDATE unit (`test_ids` empty); Tarn
  undecided; applied-test discrimination weak; no independent
  examiner; no listening evaluation; cost and inference time UNKNOWN;
  publication ceiling still CANDIDATE; no graduation declared.

## 1.1.0-r7 (this release — R8 group D, 2026-12-08)

No executor code changes by this group. This release is the **portable
package** of 1.1.0-r7: generic SKILL.md, core/runtime/adapter
documentation, kpack format + two real example packs, installation +
host-probe documentation (including the `yt-dlp` venv acquisition
method missing from the R7 manual, actually run and measured), a
revised user manual with host-specific history removed, a compatibility
matrix, a minimal from-scratch example with a real execution trace,
this changelog, and an honest limitations list. Two real findings from
the minimal example are recorded in the manual and in
`examples/minimal-run/README.md`: (1) on a fresh host `intent.py`
proposes a new domain — attaching the draft to an existing adapter
domain is a normal confirmation edit; (2) a kpack does not carry seeds,
so an imported domain audits with "missing seed record" until the
seeds are transferred alongside it.

**Code that changed under this release while it was being built
(R8 groups A and B, landed 2026-12-08 ~11:46 +08, after this group's
first snapshot):** this release re-snapshotted the code and re-ran the
minimal example against the new code, so the shipped tree matches the
executor as it stands — the version string is still 1.1.0-r7, but the
following R8 changes are IN the shipped code:

- **R8-A (workspace selection):** `core/ioutil.py` gains
  `resolve_base()` / `set_base()`: `--workspace <dir>` >
  `AUTOLEARN_BASE` (alias `AUTOLEARN_WORKSPACE`) >
  `$HOME/workspace/autolearn`; `bin/autolearn.py` takes `--workspace`;
  `core/intent.py` also reads the env var. Verified by this group:
  `probe --workspace` and `ingest --workspace` land in the given
  directory with the real `$HOME` untouched (trace §12). The R7
  `$HOME`-swap method still works.
- **R8-A (isolation-check registry):** `bin/check_isolation.py`
  registry entries updated for R5 §4c / §8.6 / R6 10:38 items (hashes
  changed to the corrected files, with pre-R8-A hashes noted in
  comments).
- **R8-B (transfer evidence):** new `core/transfer.py` — checkable
  "unseen material" evidence (`sealed` / `retrieval-zero-hit` /
  `generation`); `promote` stamps `verification_kind` from the admitted
  claim type when the unit carries none (records how the unit was
  verified; changes no admission decision).
- **R8-A gaps found by this group (not fixed):** (a) `bin/intent.py
  generate --out <relative-path>` writes relative to the cwd, not to
  the workspace — see `LIMITATIONS.md` §9. (b) Adapter loading
  searches the workspace only: `core/domain.py:load_adapter` puts
  only the workspace root and the workspace's `adapters/` on the
  import path, so install ≠ workspace breaks every adapter-dependent
  command with a bare traceback (measured: `audit` raised
  `ModuleNotFoundError` from `core/domain.py:95` on a code-less
  workspace; works once the release is copied into the workspace).
  Reported here for A group; the release docs require installing the
  release inside the workspace.

**Not in this release (R8 B/C work, separate groups):**
knowledge-lifecycle fixes incl. practice-evidence link-back (B),
long-term multi-seed use verification (C), and the end-to-end
user-experience run on user-supplied material (E, waiting on
material). The independent verification run of this manual from a
clean state is done by a separate agent appointed by the R8
coordinator — not by this group.
