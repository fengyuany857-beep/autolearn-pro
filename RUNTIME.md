# Runtime — `bin/autolearn.py` (1.1.0-r10)

The runtime is one deterministic Python program (stdlib + PyYAML +
requests). It does not call any model itself: interpretive work is done
by the driving agent, and the executor records, checks, budgets, and
persists that work.

## Invocation

```bash
cd <install>   # directory containing bin/, core/, adapters/
python3 bin/autolearn.py <command> [options]
python3 bin/autolearn.py --help
python3 bin/autolearn.py <command> --help
```

All state lives under a workspace root resolved in priority order
(`core/ioutil.py:resolve_base()`, R8-A): `--workspace <dir>` >
`AUTOLEARN_BASE` env var (alias `AUTOLEARN_WORKSPACE`) >
`$HOME/workspace/autolearn`. Run from any working directory; the
executor ignores the current directory for state (but see the
`bin/intent.py --out` note in `LIMITATIONS.md` §9 — that flag is
cwd-relative). **The workspace directory must contain the code**
(`bin/`, `core/`, `adapters/`): adapter modules load from the
workspace only, so install the release inside the workspace (see
`INSTALL.md`); a code-less workspace breaks every adapter-dependent
command with a traceback.

```bash
# Examples of workspace selection (all three verified 2026-12-08)
python3 bin/autolearn.py --workspace /path/to/ws probe
AUTOLEARN_BASE=/path/to/ws python3 bin/autolearn.py probe
python3 bin/autolearn.py probe   # default: $HOME/workspace/autolearn
```

## Command reference

| Command | Purpose | Key options |
|---|---|---|
| `probe` | Measure host tools/libraries/network and derive `host_mode` / `degraded`. Prints JSON. | — |
| `standards` | Print the claim-admission standards (claim types, source tiers, promotion requirements). | — |
| `validate <contract>` | Check a contract (required fields, finite budget, authorization, per-goal `required_level`). Exit 0 = activatable, 2 = errors. | — |
| `create-run <contract>` | Freeze the contract into a run (ledger + checkpoint). | `--run-id <id>` (default `<contract_id>-r1`), `--force` |
| `ingest` | Ingest one seed. Kinds: `local`, `web`, `paper`, `video`, `audio`. Records observed vs missing modalities; refuses holdout paths. | `--seed-id`, `--kind`, `--source`, `--deadline-epoch` |
| `enqueue` | Add one step JSON file to a run's queue. | `--run`, `--item <path>`, `--priority N` (default 5), `--source` |
| `step` | Execute one queued step (the highest-priority one), commit its result, advance the checkpoint. Repeatable; this is the resume primitive. | `--run` |
| `expand` | Derive follow-up items from gaps / failures / eval gaps / prerequisites. Never generates the initial steps — those must be enqueued by the driver. | `--run` |
| `run-loop` | Expand → drain the queue → expand again, until a stop condition. | `--run`, `--max-rounds N` (default 5), `--model-driven`, `--segment-steps N` |
| `decision-request` | Write the end-of-round decision request (model-driven runs). | `--run` |
| `submit-proposal` | Submit a driver proposal (task list with goal/rationale/benefit); schema-checked before anything is enqueued. | `--run`, `--proposal <file>` |
| `status` | Print run state, step index, stop reason, goal levels. | `--run` |
| `finalize` | Close a run with a terminal state (see below). | `--run` |
| `report` | Print the run report (steps, ledger, host mode, goal levels). | `--run` |
| `cancel` | Cancel a run (no new steps; late results are quarantined). | `--run`, `--reason` |
| `eval` | Score a run against a sealed holdout set. | `--run`, `--set-id` |
| `compare` | A/B/C comparison: native vs research-package vs AutoLearn-package answers. | `--domain`, `--set-id` |
| `grade-live` | Grade live answers to a holdout set from first principles (adapter tables). | `--set-id`, `--answers <file>`, `--group` |
| `knowledge` | List a domain's units. | `--domain`, `--zone VALIDATED` (optional) |
| `audit` | Audit a domain: seed existence, test traceability, verification kinds, auditory-claim check. | `--domain` |
| `promote` | Promote CANDIDATE → VALIDATED on passed test evidence (CAS-guarded). | `--domain`, `--knowledge-id` |
| `regress` | Re-verify a domain's stored evidence from checkpoints; demote what no longer reproduces. | `--domain` |
| `quarantine` / `revoke` | Quarantine a suspect unit / revoke a unit (with dependency tracking and downgrade). Revocation is permanent. | `--domain`, `--knowledge-id`, `--reason` |
| `publish` | Set a domain's publish status. CANDIDATE is the default; PUBLISHED requires `--approved` (independent examiner or human approver). | `--domain`, `--status`, `--approved` |
| `apply` | Route a task to already-mastered capability (domain + version match, minimal VALIDATED units + evidence). | `--domain`, `--task`, `--terms ...` |
| `export-pack` | Export a domain to an `autolearn-kpack` v1 zip. Source domain is never modified. | `--domain`, `--out <path>` |
| `import-pack` | Verify and import a pack into a target domain. Refuses tampered / newer-version packs. | `--pack`, `--domain`, `--expected-revision` |
| `retest-pack` | Import a pack and re-measure it: package integrity (tag re-measurement) and, only with `--fresh-answers`, fresh-model capability. | `--pack`, `--domain`, `--set-id`, `--fresh-answers <file>` |

## How a run works

1. **Contract.** A JSON file under `contracts/`. `validate` checks
   required fields, a finite budget (at least one of
   `wall_time_limit_s`, `max_steps`, `cost_limit` / `token_limit`),
   and `authorization_ref`. A contract with errors cannot be activated.
2. **Run creation.** `create-run` copies the contract into
   `runs/<run>/contract.json`, writes `ledger.json` (budget limits and
   usage: steps, wall seconds, calls, `cost_usd_known` / `cost_usd_unknown`,
   `executor_s` / `tool_s` / `model_inference_s: null`) and an empty
   `checkpoint.json`. The contract is frozen from here on.
3. **Steps.** The driver enqueues step JSON files. A step is one of:
   - `seed_claim` — a claim quoted verbatim from a seed (becomes a
     CANDIDATE unit);
   - `practice` — a check the adapter can score mechanically
     (`task_type`: `fact_check`, `chord_spelling`, `transposition`,
     `voicing_range`, …). A PASS commits a namespaced VALIDATED test
     record (`k-x::fact-check`, `k-x::<task_type>`);
   - `research` — an external-source lookup (LOCAL vs EXTERNAL
     recorded separately);
   - `review`, `gap` — review and gap items.
   `step` executes one queued item, commits its result atomically
   (write + readback hash), and advances the checkpoint. An interrupted
   run loses at most the uncommitted current step.
4. **Expansion.** `expand` derives follow-up items only from gaps,
   failures, evaluation gaps, and prerequisites. It never invents the
   initial steps: on an empty queue `run-loop` correctly stops with
   `QUEUE_EMPTY`.
5. **Segments.** `run-loop --segment-steps N` runs at most N steps in
   this invocation, then pauses with `SEGMENT_END` (a pause, not a
   terminal state; `segment_history` records the boundary). Re-invoking
   `run-loop` on the same run resumes under the same frozen contract
   and cumulative budget. A run that hit its budget or was cancelled
   cannot be resumed; a queue-empty run can (enqueue more steps first).
6. **Leases and locks.** Each step holds a 10-minute lease
   (`runs/<run>/lease.json`, deleted when the step ends) and an
   exclusive file lock, so two drivers cannot run the same run
   concurrently. An expired lease does not block recovery.
7. **Finalization.** `finalize` assigns one terminal state:

   | State | Meaning |
   |---|---|
   | `TARGET_MET` / `TARGET_PARTIAL` | goal reached / partly reached |
   | `GOAL_COVERED` / `GOAL_UNCOVERED` | (contracts with `learning_goals`) all goals at required level / queue empty but goals below required level; the run can be resumed |
   | `BUDGET_EXHAUSTED` | step / wall-time / cost budget spent |
   | `LOW_YIELD` | too little was learned for the steps spent |
   | `TOOL_BLOCKED` | a required tool failed |
   | `QUEUE_EMPTY` | (contracts without `learning_goals`) queue drained |
   | `FAILED` / `CANCELLED` / `ACTIVE` | failed / cancelled / still running |

## Five-level evidence ladder (R7)

Each `learning_goals` entry declares a `required_level` (default
`COVERED`). Levels are cumulative — a goal sits at the longest
satisfied prefix, and a higher rung evidenced but not reached is
reported as `capped_by`, not hidden:

- `COVERED` — a unit committed by this run contains a goal keyword
  (recorded, nothing more).
- `UNDERSTOOD` — COVERED + a PASSED practice step bound to the goal
  in this run (any `task_type`; a `fact_check` pass counts).
- `PRACTICED` — UNDERSTOOD + a PASSED *applied* practice step
  (`task_type` other than `fact_check`; in adapters without applied
  tasks, a passed corroborating practice counts).
- `VALIDATED` — PRACTICED + a covering unit committed by this run is
  `VALIDATED` in the domain file.
- `TRANSFERRED` — VALIDATED + a PASSED migration practice
  (`transfer=true`, with an explicit `transfer_context` naming the
  unseen material or new situation it was applied to).

A contract that requires `PRACTICED` or above does **not** stop when
every goal is merely `COVERED`: `finalize` reports `GOAL_UNCOVERED`
and the model-driven loop keeps proposing practice. (R6 lesson: a run
once stopped at 12/12 `COVERED` before its `fact_check` probes ran.)

## Model-driven loop (R6)

`run-loop --model-driven` ends each round by writing a decision
request (`runs/<run>/decisions.jsonl` + `DECISIONS.md`): checkpoint
summary, covered/uncovered goals, practice failures, evidence
conflicts, remaining budget. It contains no answers and no sealed
material. The driving model answers with `submit-proposal` (a task
list, each item with goal, rationale, expected benefit), which
`core/decision.py:validate_proposal()` schema-checks before anything
is enqueued. If no proposal arrives within 30 seconds, rule-based
expansion takes over and the round is recorded as
`source=rule-fallback`. Every round's decision — model proposal, rule
fallback, or refusal — is recorded with expected benefit, actual
result, feedback, and next-round strategy.

## Exit codes and failure behaviour

- `0` — command succeeded.
- `2` — refused (contract errors, tampered/newer pack, revision
  conflict, missing file). The refusal message names the reason;
  nothing was written.
- A crash mid-step (`SIGKILL` included) is recoverable: the lease
  expires, the checkpoint still holds the last committed step, and
  re-invoking `step` / `run-loop` resumes from there. Committed steps
  are never redone; a byte-identical re-commit of the same step type
  is a duplicate by design (idempotency).
