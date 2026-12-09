# AutoLearn Pro — User Manual (release 1.1.0-r10)

> Executor **1.1.0-r10**. Release status: CANDIDATE — PUBLISHED requires
> an independent examiner or a human approver.
>
> **Security-hardening note (this branch):** the executor never installs
> dependencies itself. `first-run` presents a MANUAL-ONLY plan and asks
> for your typed consent; answering "yes" records authorization of that
> plan, it does not install anything — install each item per
> `INSTALL.md`. `bootstrap --allow-install`/`--yes` are recognised but
> refuse early. Where older sections below describe automatic
> installation, `INSTALL.md` + the live `first-run` prompts are
> authoritative.
>
> This manual is written for a reader who has never seen this system
> before. Anything that depends on a particular host is marked as such.
> Worked commands are taken from the real example in
> `examples/minimal-run/` (trace: `EXECUTION-TRACE.log`).

## 1. What this is

AutoLearn Pro is a learning executor: you give it a learning contract
(what to learn, from which materials, under which budget), and it walks
through the steps — extracting claims from seed material, checking them
with mechanical practice, and writing verified content into a domain
knowledge package that can be exported and carried to another host.

It does not think for you, and it does not grade itself: what you learn
is recorded as a knowledge package, and how capable that package makes
you is measured only by sealed, independent testing — never by the
executor's own score.

## 2. Install

Requirements: Linux or macOS, Python 3.12, `ffmpeg`, `ffprobe`,
`pdftotext`, `curl`, `yt-dlp`, Python libraries PyYAML and `requests`.
No database, no service, no cron. Full detail, including the `yt-dlp`
virtualenv a clean install is missing: `INSTALL.md`.

**Isolation rule — read this first.** The executor anchors all state
at a workspace root resolved as: `--workspace <dir>` >
`AUTOLEARN_BASE` env var (alias `AUTOLEARN_WORKSPACE`) >
`$HOME/workspace/autolearn`. For an isolated copy, point it at a fresh
directory (no `$HOME` swap needed). Adapter modules resolve from the
workspace `adapters/` directory first (locally trusted overrides), then
the shipped `adapters/` tree, so a bare workspace without code still
works with stock adapters; copying the release in remains the simplest
setup.

```bash
# 1. Make a clean workspace and put the release inside it
mkdir -p /path/to/clean-ws
cp -r <this-release>/* /path/to/clean-ws/
cd /path/to/clean-ws

# 2. Every command from now on carries --workspace (or set AUTOLEARN_BASE once)
export WS=/path/to/clean-ws
python3 bin/autolearn.py --workspace $WS probe
# or: export AUTOLEARN_BASE=/path/to/clean-ws, then plain commands

# 3. Self-check: capability probe (real tools, real network, real state)
python3 bin/autolearn.py --workspace $WS probe
```

`probe` should print `executor_version: 1.1.0-r10` and a `host_mode`.
On a fresh workspace expect `persistent-slice` and one extra
`failed_or_absent` item (`tool:yt-dlp` — install it per `INSTALL.md`
or accept video-subtitle degradation). Any `failed_or_absent` item
only decides which features are unavailable; it does not block
installation. (The older `$HOME`-swap method still works and is what
the minimal example's main sections use; see `INSTALL.md` for both.)

One caveat: `bin/intent.py generate --out <relative-path>` writes
relative to the **current working directory**, not to the workspace —
pass an absolute `--out` path, or run from inside the workspace
directory, or the generated contract lands outside the workspace.

### 2.1 First run: the mandatory first-run gate (1.1.0-r10)

**Read this before §3.** Since 1.1.0-r10, a fresh workspace locks
every learning / research / practice / knowledge-writing command
until you complete the one-time first-run initialization for that
workspace. The lock is enforced by the runtime (`bin/autolearn.py
main()` dispatch layer — every command passes through it) and by
Bootstrap (`bin/bootstrap.py --first-run`, sharing the same core flow
`core/firstrun.py`); it is not a prompt suggestion and there is no
flag that skips it. `bin/autolearn.py first-run` is the authoritative
entry: `bootstrap --first-run` must behave identically (same
question, same state file, same exit codes); if the two ever disagree,
that is a product defect — report it, do not pick one yourself
(coordinator ruling G2, 2026-12-08). The shipped package is uninitialized by default:
it contains no pre-initialized state file.

Run it once per workspace, right after install:

```bash
python3 bin/autolearn.py --workspace $WS first-run
# or: python3 bin/bootstrap.py --source <this-release> --workspace $WS --first-run
```

What happens, in order: (1) the flow checks whether this workspace
already has a first-run state; (2) it shows you the dependency and
authorization list for this host — which components are present,
which are missing and installable, which need a manual step — built
from `dependencies.json` (manifest v1, 24 entries) and measured with
Doctor's functional probes (`bin/doctor.py`, reusing
`core/hostcap.snapshot()`), so a component counts as present only
after a real functional probe passes; each missing component is shown
with its source, purpose, and the permissions its install would need;
(3) it asks one question — install the missing dependencies in the
displayed scope? — and only “是” / “否” (or “Yes” / “No” in English,
`--lang en` or LANG starting with `en_`) count; case-insensitive,
surrounding whitespace tolerated, everything else invalid. In an
interactive terminal an invalid answer is re-asked up to 3 times (a
third invalid answer exits 2, state unchanged); non-interactively an
invalid answer exits 2 at once and the state is unchanged — the gate
never guesses, and a non-interactive caller must pipe an explicit
answer on stdin or run this step interactively.

- **Answer “是”:** only the missing dependencies inside the displayed,
  authorized scope are installed, then each is verified with a real
  functional probe (file-exists / import-ok / registered-ok do not
  count as verification). When every required item passes, the
  workspace is marked initialized with decision `yes` and the lock
  lifts. If any required install or verification fails, the workspace
  stays uninitialized, the failure is recorded, the lock stays on,
  and you can retry by running `first-run` again.
- **Answer “否”:** nothing is installed; the workspace is marked
  initialized with decision `no` (the flow is complete; the
  authorization is a refusal). You may then use only the features
  whose dependencies your environment already satisfies; a command
  whose required dependency is missing refuses to enter that run mode
  (exit 2, naming the missing dependency). Only a missing *required*
  dependency refuses entry: a missing *optional* dependency does not
  refuse — it degrades exactly as before, e.g. with `yt-dlp` missing,
  video ingest records `UNREAD` and names the missing `yt-dlp`
  instead of exiting 2, and local ingest works normally (coordinator
  ruling G3, 2026-12-08). Saying “no” does not
  uninstall or disable tools you already have.
- **What “yes” does NOT authorize:** paid services, system-level
  modifications, additional permissions, or transmission of private
  data. Paid / system-level components never appear as installable in
  the list (if listed at all, they are marked not installable). Those
  always need a separate authorization.

Locked while uninitialized (exit 2, stderr names the reason and
points at `first-run`): `ingest`, `create-run`, `step`, `run-loop`,
`expand`, `enqueue`, `commit`, `promote`, `revoke`, `quarantine`,
`publish`, `export-pack`, `import-pack`, `eval`, `compare`,
`grade-live`, `finalize`, `decision-request`, `submit-proposal`,
`transfer-check`, `apply`, `retest-pack`, `regress` (write),
`cancel` (write). `bin/intent.py` (contract generation is a learning
entry point) is gated the same way. Not locked — read-only commands
you can run before deciding: `probe`, `audit`, `status`,
`standards`, `knowledge` (read-only queries), `first-run`,
`first-run-status`. `first-run-status` is a read-only query: it never
triggers an install and never changes state.

The decision is stored per workspace in
`<workspace>/.autolearn/first-run.json` (`initialized`, `decision`,
`decided_at`, `installed`, `declined`, `failed_attempts`,
`executor_version`, `workspace`). The `workspace` field must match
the workspace you are actually using; a state file from another
workspace is not inherited — every new workspace needs its own first
run, and resuming a run (`--resume` / `run-loop` re-invocation) or
switching adapters never bypasses the gate. Deleting the state file
returns the workspace to uninitialized; it does not bypass the gate.
Full install-side detail is in `INSTALL.md` (“First run” section);
known gate limits are in `LIMITATIONS.md` §15.

## 3. Start: one real learning run

**Fresh workspace? Complete §2.1 first.** Until then every write
command below (`ingest`, `create-run`, `step`, `run-loop`, …) is
refused with exit 2.

One learning run = one contract + one run. A contract is a JSON file
under `contracts/`. The shortest form contains: `contract_id`,
`domain_id` (a new domain is created on first use), `goal`,
`expected_capabilities`, a budget (at least one of
`wall_time_limit_s` / `max_steps` / `cost_limit` must be finite),
`authorization_ref` (who authorized this, on what basis), and
`data_scope` (default `PUBLIC_ONLY`).

The easiest way to write one is the intent entry point
(`bin/intent.py`), which turns one sentence into a DRAFT contract
with zero fee authorization by default (`authorized: false,
usd_limit: 0`):

```bash
# 0. Ingest a seed first (local file shown; kinds: local | web | paper | video | audio)
python3 bin/autolearn.py --workspace $WS ingest --seed-id <seed-name> --kind local \
    --source <local-path>

# 0b. One sentence -> contract (identifies the domain automatically)
python3 bin/intent.py generate --intent "<what to learn, thoroughly>" \
    --material <material-path-or-link> --contract-id <contract-name> \
    --out $WS/contracts/<contract-name>.json
# --out is cwd-relative in this release: use an absolute path (as above)
# unless your current directory IS the workspace. See LIMITATIONS.md §9.
# The generated contract is a DRAFT: confirm it before use.
# Check the fee_authorization block: with no authorization in the
# intent it is authorized=false, usd_limit=0.
```

**Two draft-confirmation facts the example surfaced (not in older
manuals):**

- On a host with no existing domains, `intent.py` proposes a **new**
  domain and leaves `seed_ids` empty. If your material belongs to an
  existing adapter domain (e.g. orchestral ranges belong to
  `jrpg-orchestration`, whose adapter can check them mechanically),
  edit the draft before validating: set `domain_id` to that domain
  and `seed_ids` to the ingested seed. Without this edit the run falls
  back to the generic adapter and domain-specific practice checks do
  not run. This is a normal draft confirmation, not a workaround.
- If you want per-goal evidence levels, add `learning_goals` to the
  draft (each: `id`, `description`, `keywords`, `required_level` —
  one of COVERED / UNDERSTOOD / PRACTICED / VALIDATED / TRANSFERRED;
  default COVERED). See §6 for what the levels mean.

Then run it:

```bash
# 1. Validate the contract: frozen fields, budget, authorization.
#    Errors refuse activation and name the reason.
python3 bin/autolearn.py --workspace $WS validate contracts/<your-contract>.json

# 2. Create a run (run id must be unique)
python3 bin/autolearn.py --workspace $WS create-run contracts/<your-contract>.json --run-id <run-name>

# 3. Enqueue learning steps and advance. Initial steps must be enqueued
#    by you: expand only derives follow-ups from gaps / failures /
#    evaluation gaps / prerequisites, never the initial steps from a
#    seed. Running run-loop on an empty queue correctly returns
#    QUEUE_EMPTY — that is not a fault.
#    --item takes a step JSON file path.
python3 bin/autolearn.py --workspace $WS enqueue --run <run-name> --item <step-JSON-file>
python3 bin/autolearn.py --workspace $WS step --run <run-name>   # one step; repeat as needed

# ... or run a whole round automatically: expand -> drain queue -> expand
python3 bin/autolearn.py --workspace $WS run-loop --run <run-name> --max-rounds 3

# Segmented run: --segment-steps N runs at most N steps, then pauses
# with SEGMENT_END (not a terminal state). Re-invoking run-loop resumes
# under the same frozen contract and cumulative budget.
python3 bin/autolearn.py --workspace $WS run-loop --run <run-name> --max-rounds 3 --segment-steps 2

# 4. Status and close
python3 bin/autolearn.py --workspace $WS status --run <run-name>
python3 bin/autolearn.py --workspace $WS finalize --run <run-name>   # terminal state, see below
python3 bin/autolearn.py --workspace $WS report --run <run-name>
```

Step JSON (`seed_claim` example — the claim must be quoted from the
seed text):

```json
{"kind": "seed_claim", "knowledge_id": "k-xxx",
 "claim": "<a claim from the seed text>", "claim_type": "FACT",
 "evidence_ids": ["<seed-name>"], "source_lineage": ["<seed-name>"],
 "locator": "where in the seed text", "mechanism": "<why it holds>",
 "counterexamples": [], "prerequisites": [], "priority": 5}
```

`finalize` terminal states: `TARGET_MET` (goal reached),
`TARGET_PARTIAL` (partly reached), `BUDGET_EXHAUSTED` (budget spent),
`LOW_YIELD` (too little learned for the steps spent), `TOOL_BLOCKED`
(a required tool failed), `FAILED`, `CANCELLED`, `QUEUE_EMPTY`
(queue drained; only for contracts without `learning_goals`),
`ACTIVE` (still running). Contracts with `learning_goals` report
`GOAL_COVERED` (every goal at its required level) or `GOAL_UNCOVERED`
(queue empty but goals below required level — the run can be resumed).

Practice note: after a `practice` / `fact_check` step passes, the
executor records the verification as a separate VALIDATED test record
(id = base id + `::fact-check` or `::<task-type>`); the original
CANDIDATE unit does **not** flip automatically. To promote the original
unit, use `promote` (§5), which requires the admission gate to pass
(a passed bound test, or ≥2 independent sources — or, for a closed
system defined by a single normative document, the R7
single-authoritative-norm path: faithfulness + derivation, explicitly
recorded).

Inspect knowledge and audit a domain:

```bash
python3 bin/autolearn.py --workspace $WS knowledge --domain <domain>            # all units
python3 bin/autolearn.py --workspace $WS knowledge --domain <domain> --zone VALIDATED
python3 bin/autolearn.py --workspace $WS audit --domain <domain>                # seed / test / verification-kind checks
```

### Ingest: what each kind can read, and how a miss is recorded

Every `ingest` writes `seeds/<seed-id>/seed.json` with three fields
you should read before trusting the seed: `coverage` (what was
actually obtained), `observed_modalities` (what was read), and
`missing_modalities` (what was not read, and why). A missing modality
is recorded, never papered over and never filled in by guessing. The
table below is the whole policy; the executor never claims more than
the row allows.

| Kind | Read when it works | `coverage` | If a modality is missing |
|---|---|---|---|
| `local` (text/md/json) | full file text | `FULL_TEXT` | `UNREAD` + reason (e.g. file not found). No other modality exists for a text file. |
| `web` | page text (HTML stripped, 20 000 chars) | `PAGE_TEXT` | `UNREAD` + HTTP status or fetch error. Pages that need login, a click, or JS rendering are not read. |
| `paper` (local PDF) | text via `pdftotext` | `FULL_TEXT_NO_FIGURES` (or `EMPTY` if no text) | `UNREAD` + `pdftotext` error; figures and formula layout are always listed as missing — charts and images in a PDF are never OCRed. |
| `video` (YouTube URL) | subtitles (`--sub-langs en-orig --write-auto-subs`, one exact native track, VTT) + optionally downloaded frames and a 30 s audio sample | `TRANSCRIPT_ONLY`, or `TRANSCRIPT_PLUS_FRAMES` when the `134+140` download and frame extraction also succeed | Each miss is named: `yt-dlp missing`; `no subtitle track retrieved`; `video frames (download failed)`; `audio sample (download failed)`; `score notation in frames (not OCRed)`; `speech-to-text (subtitles only, no ASR)`. A video with no usable subtitle contributes no claims. |
| `audio` (local file) | `ffprobe` container/stream metadata + `ffmpeg volumedetect` levels | `METADATA_ONLY` | Always missing, by design: `speech-to-text (no ASR)`, `pitch/spectrum listening (no transcription)`, `listening judgement`. Audio is never listened to. |

Four degradation rules that follow from the table:

1. **Subtitles are the only video text.** Picture, on-screen
   notation, demonstrations, and music audio are recorded as missing
   modalities. If the fact you need lives in a picture or a sound,
   this system cannot get it for you — do not write a claim about it
   from the transcript alone.
2. **A cached subtitle is reused, not re-fetched.** The video ingest
   globs `*.vtt` in the seed directory *after* the `yt-dlp` call,
   whatever that call returned. Measured 2026-12-08: ingesting a
   bogus URL failed the fresh call (`status: ERROR`, 9.02 s) yet
   still parsed the previously retrieved subtitle file already in
   the seed directory (28 cues, `TRANSCRIPT_ONLY`). The rescue
   covers the text only — frames and the audio sample still fail,
   and the fresh call's timeout still applies.
3. **A failed download degrades the coverage, not the run.** A video
   ingest that cannot download frames still returns exit 0 with
   `TRANSCRIPT_ONLY` and the miss listed; only a seed with no text
   at all yields `UNREAD` and no claims. Nothing downstream treats
   `TRANSCRIPT_ONLY` as full video understanding.
4. **POT timeouts are one failure mode among several, not a
   separate ingest kind.** A `yt-dlp` call that stalls on a missing
   POT provider shows up as a failed tool call with its error tail
   in `seed.json` (`yt_dlp_tail` / `video_download_tail`). The
   one-time diagnostic (`YTDLP_NO_PLUGINS=1`, single command only)
   and the durable options are in `INSTALL.md` (POT subsection);
   the diagnostic is never written into a script or a profile.

## 4. Resume: continue after an interruption

There is no 10-hour uninterrupted session. Long learning is
slice + checkpoint + resume:

- Each `step` advances one step from the verified checkpoint and
  writes back with a readback hash.
- An interruption loses at most the uncommitted current step;
  committed steps are never redone.
- To resume, just run `step --run <run-name>` or `run-loop --run
  <run-name>` again — no separate recovery command exists. A lease
  (`runs/<run-name>/lease.json`, 10 minutes) prevents two drivers
  running the same run at once; it is deleted when the step ends, so
  its absence after a run is normal, and an expired lease never blocks
  recovery.
- A budget-exhausted or cancelled run cannot be resumed; a queue-empty
  run can (`enqueue` more steps, then `step` again).

Cross-session recovery (another machine, another session): hand the
other side the knowledge package (§5) and a checkpoint summary — not
the raw seeds and not the answers. The other side should be able to
continue answering or learning from the package alone.

## 5. Export: carry a knowledge package away

```bash
# Export (autolearn-kpack v1: manifest + sha256 list)
python3 bin/autolearn.py --workspace $WS export-pack --domain <domain> --out <package-file>

# Import into another home / domain (tampered or newer-version packs are refused)
python3 bin/autolearn.py --workspace $WS import-pack --pack <package-file> --domain <target-domain>

# Re-measure the imported pack
python3 bin/autolearn.py --workspace $WS retest-pack --pack <package-file> --domain <target-domain>
```

**Evidence state is preserved, not upgraded.** A CANDIDATE unit in the
pack stays CANDIDATE after import; VALIDATED stays VALIDATED; REVOKED
stays REVOKED and is never resurrected. Export, import, and retest
never certify a unit as expert — promotion from CANDIDATE to VALIDATED
goes only through `promote`, on passed test evidence, and PUBLISHED
requires `--approved` (independent examiner or human approver).

`retest-pack` keeps two measurements strictly separate: **package
integrity** (did the package survive the move — blind-bank sanity
perfect 100.0 / wrong 0.0, unit preservation, bound-test
re-derivation) and **fresh-model capability** (did the new model answer
the bank well — measured only from fresh answers you supply with
`--fresh-answers`; without them it honestly reports `not_measured`).
A 0.0 tag delta proves the package did not change; it does not prove
a new model answers as well.

**One portability limit to know:** a package carries knowledge units,
not seeds. An imported domain audits with "missing seed record" on
every unit whose seed is absent on the receiving host (zones, claims,
and bound tests still survive — retest reports `preserved: true`).
Copy the seed records (`seeds/<seed-id>/`) alongside the package, or
accept and record the evidence gap. See `KPACK.md`.

## 6. What "learned" means here: five evidence levels

Recording a claim is not learning it. Each learning goal has an
evidence level on a cumulative ladder — a higher rung never lifts a
goal past a missing lower one, and a cap is reported, not hidden:

- `COVERED` — a unit committed by this run contains a goal keyword
  (recorded, nothing more).
- `UNDERSTOOD` — COVERED + a PASSED practice step bound to the goal
  in this run (any type; a `fact_check` pass counts).
- `PRACTICED` — UNDERSTOOD + a PASSED *applied* practice step
  (any `task_type` other than `fact_check`).
- `VALIDATED` — PRACTICED + a covering unit committed by this run is
  `VALIDATED` in the domain file.
- `TRANSFERRED` — VALIDATED + a PASSED migration practice
  (`transfer=true`, with an explicit `transfer_context` naming the
  unseen material or new situation).

A contract that requires `PRACTICED` or above does not stop when every
goal is merely `COVERED`: `finalize` reports `GOAL_UNCOVERED` and the
model-driven loop keeps proposing practice.

## 7. Worked example (real run, not a sketch)

`examples/minimal-run/` contains a complete from-scratch example with
its real execution trace (`run.sh` + `EXECUTION-TRACE.log`, ~1 minute
wall time). It learns three facts from a 3-line local seed (violin
range G3–A7, cello range C2–A5, C major triad C–E–G) in the
`jrpg-orchestration` domain: 3 `seed_claim` steps, 2 `fact_check`
practices, 1 `chord_spelling` practice; segment 1 pauses after 3 steps
(`SEGMENT_END`), segment 2 resumes and finishes; `finalize` reports
`GOAL_COVERED` (violin UNDERSTOOD, cello UNDERSTOOD, C major
VALIDATED); the domain ends with 6 units (3 CANDIDATE + 3 VALIDATED),
audit 0 problems; the exported pack (6 units) imports cleanly into a
second isolated home and retests `preserved: true` with 3/3 tests
re-derived; a tampered copy of the pack is refused with an integrity
error. Run it yourself:

```bash
bash examples/minimal-run/run.sh
less examples/minimal-run/EXECUTION-TRACE.log
```

## 8. Host compatibility (summary)

Measured on the reference host, 2026-12-08 (full matrix:
`COMPATIBILITY.md`): Python 3.12.3, ffmpeg / ffprobe / pdftotext /
curl present, PyYAML 6.0.1, requests 2.31.0; no-key web search works
with occasional 0-hit flakiness; persistent-slice mode on a fresh
home; multi-agent dispatch is a host configuration, not part of the
executor. Degraded everywhere, by design: 10-hour single session,
independent examiner, audio transcription, live billing, cron
scheduling. Video is subtitles only (no picture, no score OCR, no
ASR); audio is ffprobe metadata only; papers are `pdftotext` text
only (no chart OCR).

## 9. Honest boundaries (read before you rely on this)

- Cost is always UNKNOWN (no live billing API); use the bill as the
  authority, never an estimate.
- Capability is measured only by sealed, independent testing; the same
  executor's self-assessment is not independent evidence.
- Video: subtitles only. Audio: metadata only, no transcription, no
  listening. Papers: text only, no chart OCR.
- Knowledge zones: RAW / CANDIDATE / VALIDATED / ARCHIVED (+ REVOKED).
  CANDIDATE is not usable for formal delivery.
- Auditory claims can never be promoted in this system (no listening
  capability exists, so no listening evidence can exist).
- Any new chargeable source, data scope, or external action needs a
  fresh authorization.
- Medical, legal, and other high-stakes domains: research assistance
  only — this system grants no qualification and replaces no
  professional judgement.
