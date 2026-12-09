# Known limitations — AutoLearn Pro 1.1.0-r10

Honest list. Nothing here is a roadmap promise; each item states what
is missing, what it costs you, and what to do instead.

## 1. No independent examiner

There is no independent examiner connected to this system. The same
executor (and the same driving agent) that runs a learning task cannot
independently certify that the learning worked. Self-evaluation is not
independent evidence. Consequence: the publication ceiling is
CANDIDATE, and PUBLISHED requires `--approved` from an independent
examiner or a human approver. Do not present a CANDIDATE package as
verified expertise.

## 2. No listening evaluation

There is no listening capability: no ASR, no pitch transcription, no
music-notation OCR, no audio-to-score comparison. Audio ingest is
`ffprobe` metadata only (duration, format, volume statistics). A claim
about what something sounds like can never be promoted in this system
— AUDITORY claims are permanently unpromotable by design
(`bin/autolearn.py standards`). Any applied test that would need
listening is downgraded and reported as such.

## 3. No ASR / OCR

Video is subtitles only (TRANSCRIPT_ONLY): picture, on-screen notation,
and demonstrations are recorded as missing modalities, never inferred.
Papers are `pdftotext` text only: charts, figures, and tables in images
are not read. If the fact you need lives in a picture or a chart, this
system cannot get it for you.

## 4. Cost and inference time are UNKNOWN

There is no live billing API and the executor cannot measure a model's
thinking time. The ledger records steps, wall time, call counts, and
`cost_usd_known` (a real number only when a price was actually read);
otherwise cost is UNKNOWN. Never quote an estimate as an actual cost,
and never treat "0 steps charged" as "0 dollars spent" — the driver's
own model cost is invisible to the executor. Zero-new-cost is the
default; any metered call needs a separate authorization.

## 5. No continuous scheduling

There is no 10-hour uninterrupted session and no scheduler inside the
executor. Long learning is slice + checkpoint + re-invoke
(`--segment-steps N`, then run again). The executor never creates a
cron job; any recurring run is created and owned outside it, with its
own domain, budget, and stop conditions. A run that exhausts its
budget or is cancelled cannot be resumed.

## 6. External search is unstable

The built-in no-key search (Bing → Wikipedia → DuckDuckGo, 3 retries)
sometimes returns 0 hits on a live endpoint, and free search endpoints
are rate-limited. A 0-hit result is recorded as 0 hits, never papered
over — which means research steps can legitimately come back empty and
a run can stall on external evidence. Local-seed contracts do not
depend on search and are the reliable path.

## 7. A knowledge package does not carry seeds

`autolearn-kpack` v1 carries knowledge units, not the seed files their
evidence points to. An imported domain audits with "missing seed
record" on every unit whose seed is absent on the receiving host
(measured: 6/6 in the minimal demo, 126/126 in the jrpg pack). Zones,
claims, and bound tests survive; the evidence check does not. Copy
`seeds/<seed-id>/` alongside the pack, or accept and record the gap.
See `KPACK.md`.

## 8. Fresh hosts get a new domain from `intent.py`

On a host with no existing domains, `bin/intent.py generate` proposes
a new domain and leaves `seed_ids` empty. The generated contract is a
DRAFT: confirm it (attach to an existing adapter domain when the
material belongs to one; name the ingested seed) before validating.
Skipping that confirmation runs the generic fallback adapter, and
domain-specific practice checks silently do not run. See
`USER-MANUAL.md` §3 and `examples/minimal-run/README.md`.

## 9. The workspace root is configurable — the two known holes are fixed in RC1

**Landed during R8 (group A) and fixed in RC1 (group A, verified by E
group 2026-12-08 during the package regeneration):** the workspace root
is resolved as `--workspace <dir>` > `AUTOLEARN_BASE` (alias
`AUTOLEARN_WORKSPACE`) > `$HOME/workspace/autolearn`. Copying the
tree still does not isolate a run by itself — you must pass one of the
first two. Do not hand-edit the workspace constant; every module
derives its paths from `core/ioutil.py:resolve_base()`.

**What was fixed in RC1 (the two holes this section used to list):**

1. **`bin/intent.py --out` now honors the workspace boundary (fixed in
   RC1-A).** `bin/intent.py generate --out <relative-path>` resolves
   relative to the workspace root, not the cwd; absolute paths are used
   as given; `../` escapes are refused (exit 2, nothing written).
   Verified in `tests/test_rc1a.py` 3a–3d (relative path lands in the
   workspace's `contracts/`, absolute path honored, escape refused,
   `--workspace` flag honored). The old workaround (absolute `--out`,
   or run from inside the workspace) is no longer needed.
2. **Adapter loading falls back to the install tree (fixed in RC1-A).**
   `core/domain.py:load_adapter` searches the workspace `adapters/`
   first (a workspace-installed adapter always wins), then the install
   tree's `adapters/` (the tree `core/domain.py` itself lives in). A
   code-less workspace no longer crashes adapter-dependent commands
   with `ModuleNotFoundError`: verified in `tests/test_rc1a.py` 4a–4e
   (import-pack 6/6, knowledge 6 units, audit total 6 in a code-less
   workspace) and by E group during the RC1 regeneration (the shipped
   jrpg pack imported 151/151 and audited 0 problems in a workspace
   containing no code at all). Installing the release inside the
   workspace is no longer required. Do not work around this by
   hand-editing `sys.path` or the workspace constant.
3. **Generic fallback domains do not support `grade-live`.**
   `grade-live` calls `adapter.score_live_answers()`, which the
   generic fallback adapter never implemented. On a generic domain it
   exits cleanly with rc=2 and `{"ok": false, "error": "domain
   adapter for <domain> has no score_live_answers"}` — a clean refusal,
   not a crash (verified by A-fix2 on a scratch generic domain and
   re-verified by E group 2026-12-08 the same way). Adding
   `score_live_answers` to the generic adapter would be a new feature
   and is out of RC1's frozen scope; do not cite a grade-live score for
   a generic domain.

## 10. Evaluation tools are at ceiling for easy tests

The blind bank (15 questions) and several holdout sets are easy enough
that multiple approaches score 100.0. A 100.0 on these sets proves the
tools work, not that one approach is better than another — and the
R6/R7 comparisons repeatedly failed to distinguish groups (C−B = 0,
D−C = 0). Do not cite a ceiling score as evidence of capability
growth; use harder, unseen, applied tests instead.

## 11. Test-suite results are last-measured, not re-run for this release

The numbers in `CHANGELOG.md` (`test_r7a` 35/35, `test_r6_c1` 55/55,
`test_r5` 68/68, immunity 66/66, runtime 29/29, remediation 16/16)
were measured in their respective rounds, not re-run by the R8
D-group. The `tests/` directory ships in this release as the
development regression suite, not as a self-contained re-runnable
package: an independent run of the frozen package (V group,
2026-12-08) found only 4 of its 18 files runnable as shipped --
`test_rc1a_fix.py` (23/23), `test_rc1a_fix2.py` (14/14),
`test_rc1f.py` (15/15) and `test_rc1f_fix.py` (7/7) -- because the
other files depend on fixtures that are not shipped. 12 files fail
at startup or mid-run for missing fixtures (live-domain
`knowledge.jsonl`, the TEST-RUNTIME contract, seed-web extracted
text, the sealed manifest, and the in-tree `release/` subdirectory):
`test_immunity_r4.py`, `test_r5.py`, `test_r6_c1.py`, `test_r6a.py`,
`test_r7a.py`, `test_r8a.py`, `test_r8b.py`, `test_rc1a.py`,
`test_rc1c.py`, `test_rc1d.py`, `test_remediation.py`,
`test_runtime_r4.py`. 2 more files cannot be run by an independent
verifier because they hardcode absolute paths into the development
tree: `test_r7b.py`, `test_rc1b.py`. The V-fix regression file
`test_rc1v_fix.py` is likewise a development-tree test: it builds
its fixture trees from the development tree. Sealed fixtures are
never shipped by design, so full regression re-verification is done
in the development tree, not from the package. If a shipped test
fails on your host, that is a real finding -- report it, do not
adjust the tests to pass.

## 12. Open defects carried from earlier rounds

- `check_isolation` has 5 failing items (registry lag from
  2026-12-07; the registry was deliberately not rebuilt to avoid
  fabricating history).
- Practice PASS test evidence is not linked back to the original
  CANDIDATE unit (`test_ids` empty on the original unit) — the
  verification lives on the namespaced test record instead. R8 group B
  owns the fix.
- The Velmora seed's Tarn example (+13) conflicts with its +14 rule;
  recorded UNRESOLVED, not decided. Do not use Tarn examples as
  ground truth.
- The R5/R6 live-search probe and the `test_r5` live-search item are
  environmentally flaky (see §6).
- Parallel edits to shared files can overwrite each other; the R8
  shared-file protocol is copy → syntax-check → test → atomic replace,
  with rollback on failure.
- Video ingest from a clean workspace was retested 2026-12-08
  (RC1 group E, existing `yt-dlp` venv 2026.10.26, no workaround):
  full executor video ingest of `aqz-KE-bpKQ` finished in 73 s,
  coverage `TRANSCRIPT_PLUS_FRAMES`, subtitles OK, `134+140`
  download OK, 8 frames, audio sample OK; a bogus-URL ingest also
  proved the cached-subtitle rescue (fresh call ERROR, cached VTT
  still parsed, `TRANSCRIPT_ONLY`). Update 2026-12-08 (RC1 group E, regeneration): the from-zero retest
  has now been run — fresh venv at the canonical path, `pip install
  yt-dlp` 2026.12.6 in 18.5 s (venv creation 25.3 s), `--list-subs`
  7.2 s rc=0, full executor video ingest of `aqz-KE-bpKQ` 55.7 s,
  coverage `TRANSCRIPT_PLUS_FRAMES`, 28 cues, 8 frames, audio sample
  OK. The fresh venv carries no POT provider plugin and the POT server
  is still dead (4416 no listener), and ingest worked anyway with no
  POT failure — the clean-install path does not depend on the POT
  plugin for this video. The old venv (2026.10.26) was replaced by the
  fresh install. Update 2026-12-08 (RC1 group E, r9 regeneration): the
  minimal example was re-run on the r9 package (1m32s, `GOAL_COVERED`);
  the subtitle-fallback video `J7C-U9tVuL0` was ingested from the r9
  package in a clean workspace in 134 s — `TRANSCRIPT_PLUS_FRAMES`,
  `subtitle_track: en-auto`, `subtitle_fallback: true`, 78 cues,
  27 claims (the same video was UNREAD with 0 claims before the
  en-orig → bare-en fallback). The `aqz-KE-bpKQ` from-zero retest
  above was not repeated in r9; the ingest pipeline is unchanged
  since that retest. Update 2026-12-08 (RC1-GATE group D, r10
  regeneration): the `aqz-KE-bpKQ` from-zero retest WAS repeated on
  the r10 package — fresh venv at the canonical path under a clean
  HOME, `pip install yt-dlp` 32 s (venv creation 33 s), `--list-subs`
  11 s rc=0 (no manual subtitles listed; auto-subs fetched by
  ingest), full executor video ingest 91 s, coverage
  `TRANSCRIPT_PLUS_FRAMES`, `subtitle_track: en-orig`, no fallback,
  28 cues, 8 frames, audio sample OK, 0 extracted claims (the cues
  carry no speech to claim from); no POT failure. The `J7C-U9tVuL0`
  subtitle-fallback video was not repeated in r10; the ingest
  pipeline is unchanged since the r9 retest. The r10 minimal example
  was re-run on the r10 package (3m55s, `GOAL_COVERED`; `run.sh` now
  performs its own first-run step per workspace, piped “是”).

## 13. Transfer evidence cannot prove the driver never saw the material

No check in this system can prove that the driving model itself had
never seen the transfer material before the attempt. The three
checkable forms in `core/transfer.py` prove strictly less than that,
and the difference is not a wording subtlety:

- sealed proves the material existed in exactly this form at the
  recorded time (file + sha256 + full-precision `sealed_at`);
- retrieval-zero-hit proves the task's distinctive terms are absent
  from the recorded corpus as frozen before the attempt (pre-attempt
  snapshot; the live corpus for legacy records without one);
- generation proves the task was produced by a recorded script at a
  recorded time.

None of them reaches into the driver's own memory, training data, or
anything outside the recorded corpus. A TRANSFERRED level therefore
means "the transfer was applied to material that is unseen in the
recorded corpus and timeline, with checkable evidence" — never "the
driver had never encountered this material". A self-asserted
`transfer_context` alone is a claim, not evidence: since RC1 it does
not lift a goal to TRANSFERRED unless the contract explicitly opts
out (`require_verified_transfer=false`), and even then the goal record
labels it `self-asserted-only`. Do not present a TRANSFERRED goal, a
verified `transfer_evidence_status`, or a §10 "unseen, applied test"
as proof about what the driver knew; §10's "unseen" means unseen in
the recorded corpus, nothing more.

## 13. YouTube POT (proof-of-origin) timeouts are intermittent

Video ingest sometimes needs a YouTube proof-of-origin token. The
shipped `yt-dlp` venv carries the plugin
`bgutil-ytdlp-pot-provider` 2.0.2, which mints the token through a
server that normally listens on `127.0.0.1:4416`; on the reference
host that server is not running (verified 2026-12-08: nothing
listening on 4416), and an R8 run of the `yt_fetch` helper failed on
a POT timeout for that reason. The failure is intermittent — it
depends on whether the provider server is up and whether the
operation needs a token — and the same operations worked without any
workaround on 2026-12-08 (subtitle listing 13 s; full executor video
ingest 73 s, `TRANSCRIPT_PLUS_FRAMES`). `YTDLP_NO_PLUGINS=1` is a
one-time, single-command diagnostic only: never exported, never
written into a script, a profile, or `run.sh`, never presented as a
fix — it disables all `yt-dlp` plugins and only masks the dead
server. Durable options and the full measured record are in
`INSTALL.md` (POT subsection) and `USER-MANUAL.md` §3 (ingest
degradation rules). A POT failure is recorded in `seed.json` as a
failed tool call with its error tail, and the run degrades instead of
inventing claims.

## 14. `run-loop` under `--workspace` propagates the workspace to its children (fixed in RC1)

**Fixed in RC1 (2026-12-08; group A `_child_argv` + group D drain
guard; verified by E group during the RC1 package regeneration).**
`run-loop --workspace <ws>` now passes `--workspace <ws>` explicitly
to every child it spawns (`expand`, `step`, model-driven `expand`,
`finalize`, plus the same defect class in `revoke`'s `regress` and
`retest-pack`'s `audit`/`grade-live`). The phase-1 failure mode —
children resolving the default workspace, `run not found` (rc=1), and
the parent looping until the wall budget (measured: 9 minutes,
`step_index` stuck at 0, no step events, parent CPU 1 s) — no longer
occurs: E group's regeneration re-ran the minimal-adapter example with
`run-loop --workspace` alone and it finished in 22 seconds with
`GOAL_COVERED` and `child_failure_abort: null`. Re-verified
2026-12-08 (RC1 group E, r9 regeneration): the minimal-adapter
re-run finished in 16 seconds with `GOAL_COVERED` and
`child_failure_abort: null`. Re-verified again 2026-12-08 (RC1-GATE
group D, r10 regeneration): the minimal-adapter re-run finished in
12 seconds with `GOAL_COVERED` and `child_failure_abort: null`
(first-run step added before the run; gate re-check on children
passed). As a second layer,
the drain loop now aborts after 3 consecutive child failures
(`TOOL_BLOCKED`, or `FAILED` if a step recorded a fatal error)
instead of looping until the budget; see `tests/test_rc1d.py` §7 and
`tests/test_rc1a.py` §6. Segment ends still pause, not terminate:
`status` shows `PAUSED` with stop reason `SEGMENT_END` (RC1-D);
re-invoking `run-loop` resumes. The `AUTOLEARN_BASE` pairing from
the old workaround is no longer needed (the `$HOME`-swap isolation
method was never affected).

## 15. First-run gate: known limitations (1.1.0-r10)

The gate (contract: `rc1-gate-work/TASK-BOOK.md`; flow:
`INSTALL.md`, `USER-MANUAL.md` §2.1) is a misuse / bypass guard, not
a security boundary. These limits are part of its design; the
10-scenario verification is complete (`tests/test_rc1gate.py`, 11/11,
C group + coordinator re-run 2026-12-08 — see `CHANGELOG.md`
1.1.0-r10).

1. **No prompting in a non-interactive environment — the caller must
   supply an explicit choice.** When stdin is not a TTY there is no
   interactive question and no re-asking: an invalid answer exits 2
   at once, the state is unchanged, and the gate never guesses. A
   non-interactive caller must pipe an explicit “是” / “否” (or
   Yes/No) on stdin, or run `first-run` in an interactive terminal.
   There is no flag that answers on the caller's behalf and no
   default; a scripted run that cannot provide an explicit answer
   cannot initialize a workspace. (Wording follows the contract; the
   exact stdin behaviour is A-group implementation, verified by C
   group 11/11.)
2. **A fresh workspace stops scripted examples at the first write
   command — unless the script does first-run itself.**
   `examples/minimal-run/run.sh` starts with write commands in a
   fresh workspace, so it would exit 2 at the first one until
   `first-run` has completed for that workspace. The shipped `run.sh`
   performs that step itself (one piped “是” per workspace, retried
   once), so it no longer stops; any other automation that used to
   start from a bare copy still needs the extra step. This is the gate
   working as specified, not a defect in the example.
3. **“No” discovers unavailability one command at a time.** After a
   refusal (`decision=no`) the gate does not publish a full list of
   which commands will work and which will not: each command refuses
   only when it is actually invoked and its required dependency is
   missing (exit 2, naming the dependency). Only a missing *required*
   dependency refuses entry — a missing *optional* dependency does
   not: with `yt-dlp` missing, video ingest records `UNREAD` and
   names the missing `yt-dlp` instead of exiting 2 (the r9
   degradation, coordinator ruling G3, 2026-12-08), and local ingest
   works normally. Expect to learn the usable subset incrementally.
4. **Every new workspace asks again.** The decision is per workspace
   (`<workspace>/.autolearn/first-run.json`); a decision in one
   workspace is never inherited by another, and there is no global
   “already initialized”. Workspaces created for isolation or testing
   each need their own first run. Deleting the state file returns the
   workspace to uninitialized (the flow must be run again); it does
   not bypass the gate.
5. **The state file is plain JSON with no tamper protection.** Anyone
   who can write inside the workspace can rewrite
   `.autolearn/first-run.json` (including `decision` and
   `executor_version`). The gate stops accidental use, scripted
   bypasses through the CLI, and forgotten authorization — it does
   not defend against deliberate local modification of the state
   file. Treat the file as a record of a decision, not as proof that
   the decision was honestly made; the `decided_at` / `installed` /
   `declined` / `failed_attempts` fields are only as trustworthy as
   the workspace itself.
6. **The gate does not change what Bootstrap will install.** It
   reuses Bootstrap's install path, so system packages
   (poppler-utils, ffmpeg) are still manual-only, and a “yes” that
   cannot satisfy a required manual dependency still ends with the
   workspace uninitialized and the lock on (retry after the manual
   step). The gate also does not make a missing optional dependency
   appear: video / paper / multimodal features degrade exactly as
   before (§2, §3, §13) once the gate is passed.
7. **The gate's question is one question.** It asks only whether to
   install the missing dependencies in the displayed scope. It does
   not ask per-component, and it does not collect any other
   authorization (fees, data scope, external actions still need their
   own authorization, as before).

## 16. Duplicate promote/revoke, crash recovery, run transactions, and reader boundaries (P0-02 b4/b5/b6/b7/b8)

- **Three revoke states are strictly separated (`complete` vs `regress_pending` vs `regress_failed`, updated in b5/b6).**
  - `complete`: the original `revoke` ran the child `regress` subprocess, which exited `0` and returned a valid summary (`validated`, `kept`, `demoted` all integers, no `error` key). Only then does `cmd_revoke` write `status: "complete"` and return rc `0`.
  - `regress_pending`: written atomically inside `domain_txn` before `regress` runs; if the process exits before a regress result is written back to the report, the report stays `regress_pending`. This proves only that **no regress outcome was recorded** (not that `regress` never started or ran).
  - `regress_failed`: `regress` was refused (e.g. first-run gate rc `2`), exited non-zero, timed out, or returned malformed/error output. The domain revocation itself is already committed atomically, but `cmd_revoke` writes `status: "regress_failed"` (with `regress_returncode` and error detail), outputs `ok: false`, and returns a non-zero exit code — never `complete` and never rc `0`.
  - **Duplicate promote/revoke:** re-running `promote` on an already-VALIDATED unit or `revoke` on an already-REVOKED unit enters `domain_txn` (rolling forward any pending `.txn.json` first) and prints `duplicate:true` with `recovered_journal` (`true` iff this call rolled a journal forward). A duplicate `revoke` never re-runs `regress` and never rewrites a report; it reports `pending_reports`, `failed_reports`, `unreadable_reports`, and `regress_status` (`"pending"` | `"failed"` | `"none_pending"`). To re-validate after `regress_pending` or `regress_failed`, run `autolearn regress --domain <d>` yourself (it writes its own `regress-*.json` report and does not rewrite the revoke report).
- **Pre-lock refusals and which domain operations recover pending journals.** A pre-lock refusal (rc `2`: unit not found, admission refusal, QUARANTINED/REVOKED/imported) is decided before the domain lock so it still answers when the journal leaf is poisoned — it writes nothing and may reflect pre-recovery state. **Not every domain command triggers journal recovery, and the DO list below is conditional on actually reaching `domain_txn` on an existing domain directory (not an unconditional guarantee):**
  - **Commands that DO enter `domain_txn` and roll forward `.txn.json` (when they reach the lock):** `export-pack` (only when the domain directory already exists), `apply` (only when the domain directory already exists), `commit`, `regress`, `import-pack`, `publish` (`CANDIDATE` without `--approved`, or `PUBLISHED` with `--approved`), and `promote` / `revoke` / `quarantine` — **provided no pre-lock early return fires first**.
  - **Early returns / commands that do NOT enter `domain_txn` (will NOT roll forward `.txn.json`):** unlocked readers (`knowledge`, `audit`, `retest-pack`, `expand`, `report`, `intent` scan); first-run gate refusals (rc `2`) on any gated command; `import-pack` bad-pack or pre-lock `expected_revision` refusals; `publish PUBLISHED` without `--approved` (`publish CANDIDATE` does enter `domain_txn` without `--approved`); `export-pack` / `apply` on a missing domain directory; and any `promote` / `revoke` / `quarantine` call that short-circuits on a pre-lock refusal.
  If a unit should exist but `promote` says "unit not found", run a command that reaches `domain_txn` on that existing domain (for example `export-pack` on an existing domain or `regress` in an initialized workspace) to roll forward any pending journal, then retry.
- **Run-level transactions and remaining residuals (B-15, hardened in b5/b6/b7/b8).** Built-in run writers acquire `domain_txn(run_dir)` (`run_dir/.lock` + `run_dir/.txn.json` roll-forward). In b8, `core/ioutil.check_txn_journal` preflights `.txn.json` read-only before `safe_mkdir` in `cmd_create_run` and before `safe_lock` in `domain_txn`, so a static corrupt/hardlinked/symlinked `.txn.json` fails closed without creating `.lock` even when `.lock` is absent (under concurrent poisoning between preflight and `safe_lock` when `.lock` was absent, `safe_lock` may still create `.lock` before lock-internal `recover_txn` rejects; hostile same-UID peers are out of scope). Also in b8, `cmd_decision_request` resolves `run_dir` via `_run_dir(args.run)` instead of a pre-lock `_load_run`, so a valid pending `.txn.json` with missing `ledger.json` rolls forward inside `domain_txn` instead of failing with `FileNotFoundError`:
  - **Multi-file journaled writes (`_save_run_txn` / `atomic_write_many`):** `contract.json` + `ledger.json` + `checkpoint.json` + `events.jsonl` (`cmd_create_run`, which in b7 also re-checks non-existence inside `domain_txn` when not `--force` and preflights all target leaves, and in b8 preflights `.txn.json` before `safe_mkdir`/`safe_lock`), `ledger.json` + `checkpoint.json` + `events.jsonl` (`cmd_step` normal/cost-gate), `cancelled` + `checkpoint.json` + `events.jsonl` (`cmd_cancel`), `backlog.md` + `checkpoint.json` + `events.jsonl` (`cmd_expand`), `checkpoint.json` + `events.jsonl` + `frozen-contract.json` + `frozen-ledger.json` (`cmd_run_loop` init), `rounds.jsonl` + `events.jsonl` (`cmd_run_loop` round), `eval-<set>-<stamp>.json` + `events.jsonl` (`cmd_eval`), restored `contract.json`/`ledger.json` + `events.jsonl` (`_integrity_check`), `checkpoint.json` + `events.jsonl` (`cmd_enqueue`/`_apply_proposal`/`cmd_finalize`/`cmd_run_loop` stop/fatal/recover/resume/terminate), and `decisions.jsonl` + `DECISIONS.md` (`core/decision.append_decision`).
  - **Single-file locked atomic replaces (serialized under `domain_txn(run_dir)`, not multi-file journaled):** single-file `_save_checkpoint` updates inside `domain_txn` (`cmd_step` cancelled/queue-empty/in-progress, `cmd_run_loop` wall-exhausted/low-yield-streak), `lease.json` (inside `cmd_step` `domain_txn`), `contracts/<cid>.json` (cross-namespace `atomic_write` inside `cmd_create_run`'s `domain_txn` after the lock-internal existence check), and `decision-requests/round-N.json` (in `cmd_decision_request` / `cmd_run_loop`, followed by `log_event` inside `domain_txn`).
  - **Single-file locked append (NOT atomic rename / NOT journaled):** standalone `log_event` (`append_jsonl` → `core/ioutil.py:326–334::append_text`, using `O_APPEND` + file `flock` + `write`/`flush`/`fsync` inside `domain_txn(run_dir)`). The run lock eliminates concurrent full-file-replacement event loss against `_save_run_txn`, but does not convert standalone append into rename or journal replay; a forced kill mid-write can still truncate an appended line.
  - **Still not atomic (residuals, no risk-owner sign-off):**
    - R1/R3: a crash after an adapter executes (potentially with external side effects) and before the final `domain_txn` commit re-queues `in_progress` (at-least-once; signalled by a `recovered` event, and if the first attempt committed to a domain, `commit_duplicate` on retry) and can under-count that single crashed execution in `ledger.used`.
    - R4: a crash after `commit_knowledge` (under `domains/<d>/.lock`) and before the run checkpoint commit (under `runs/<r>/.lock`) can omit the unit from `knowledge_committed` when retry hits duplicate.
    - R8: `lease.json` PID reuse can block stepping up to 600 s (cooperating live steps are also serialized by `run_dir/.lock`).
    - Subdirectory decision request: a crash between `decision-requests/round-N.json` and the `decision_request` event leaves the request file without the event (confirmed by independent exit73 injection in b6 and re-confirmed in b7).
    - Cross-namespace `cmd_create_run`: `contracts/<cid>.json` and `runs/<id>/` are in two different directories; a crash between `atomic_write(contracts/<cid>.json)` and `_save_run_txn` staging `.txn.json` leaves `contracts/<cid>.json` updated without the run journal staged yet (dynamically confirmed by exit73 in `INDEPENDENT-VERIFICATION-b7.md` §3; do not extrapolate V6-02/V7-01 poison refusal to this crash window).
    - Lockless run readers: `cmd_status`, `cmd_report` (`_load_run`, `eval-*.json`, `rounds.jsonl`), `_passed_step_index`, `core/kpack._collect_passed_steps`, `_rebuild_tests_for_unit`, `cmd_run_loop` pre-lock/loop `_load_run`, `cmd_eval` / `cmd_submit_proposal` pre-lock `_load_run`, and `core/transfer.freeze_corpus_snapshot` (when `runs` is a corpus root) may observe single-file states mid-transaction or fail before recovery when a pending journal has not yet materialized a missing file. (`cmd_decision_request`'s pre-lock `_load_run` was removed in b8.) Partial in-lock re-reads on write-back avoid lost updates, but do not turn earlier lock-free computations into consistent reads.
  Guidance: prefer one driver per run; after any crash with a `recovered` event, check for R1/R3/R4 before assuming exact external-call counts or goal coverage.
- **Reader boundary (B-14).** Only single-file atomic replace is guaranteed.
  - **In-lock domain readers** (roll pending `.txn.json` forward, then read `knowledge.jsonl` + `manifest.json` under `domain_txn`): `export-pack` (when the domain dir exists), `apply`, and the in-lock re-reads of `commit`/`link`/`promote`/`quarantine`/`regress`/`revoke`/`import`/`counterexample`/`publish`.
  - **Unlocked built-in domain readers** (single-file atomicity only; may observe `[new,old]` mid-transaction or post-crash until an in-lock `domain_txn` runs): `cmd_knowledge`, `cmd_expand` (domain prereq scan), `cmd_audit`, `cmd_retest_pack`, `cmd_report` (via `decision.load_committed_units`), `decision.load_committed_units`, `cmd_step` practice id-naming read, `promote`/`revoke`/`quarantine` pre-lock refusal filters, `core/kpack.import_pack` pre-lock `_read_manifest` (`expected_revision` early refusal), `core/domain.load_adapter` (lockless manifest read for stock adapter hint), `adapters/generic_research._package_units` and `adapters/jrpg_orchestration._package_units` (lockless knowledge read via eval/compare/grading), `core/kpack.imported_passed_steps` (lockless knowledge read via audit/retest-pack), `core/kpack.imported_passed_attestations` (`core/kpack.py:318–335`, lockless read of legacy `imported_passed_steps.json` via `imported_passed_steps` and `imported_test_ok` — legacy compatibility read boundary; current `import_pack` writes evidence to `imported_pack_evidence.json`), `core/intent.scan_domains` (via `identify_domain`/`generate`, lockless `knowledge.jsonl` scan), `core/transfer.freeze_corpus_snapshot` (when `domains` is a corpus root, copies files one-by-one without a domain-wide snapshot lock — corpus capture boundary, not an atomic domain snapshot), and external tools. (`cmd_status` is a lockless *run* reader, not a direct domain reader.)
  - **Cross-namespace & lock side effects:** `export-pack`'s in-lock knowledge+manifest snapshot is not a cross-namespace snapshot of `runs/` or `seeds/`; absent-domain `export-pack` succeeds with an empty pack without creating the missing domain dir. Taking the domain lock can create `.lock` and roll a journal forward, so "export writes nothing" means it adds no content of its own to the domain, not that the filesystem is untouched.
