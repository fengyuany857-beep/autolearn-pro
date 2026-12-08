# AutoLearn Core — module map (1.1.0-r10)

The executor is split into a **generic core** (`core/`) that knows
nothing about any subject, and **domain plugins** (`adapters/`) that
own subject knowledge. The CLI (`bin/autolearn.py`) orchestrates; it
never contains subject logic. The split landed in R5; before that the
executor imported the JRPG adapter directly.

## Layout

```
bin/
  autolearn.py      the CLI + run engine (contracts, ledger, checkpoint,
                    queue, expand, finalize, kpack commands)
  immunity.py       claim admission, source tiers, conflict/quarantine/
                    revoke (R4); EXECUTOR_VERSION lives here (1.1.0-r10)
  intent.py         thin CLI wrapper over core/intent.py
  grade_blind.py    blind-bank grader (R4 bank; needs blind/*.json)
  grade_blind_split.py / grade_poison.py / grade_synth.py
                    graders for specific holdout sets (see holdout/; not shipped)
  build_r5_split.py check_isolation.py verify_synth.py
                    build / isolation tooling
core/               generic core — no domain imports, no model names
adapters/           domain plugins — one module per domain
tests/              regression suite (see CHANGELOG.md for last measured results)
blind/              blind-bank grader fixtures (no sealed material)
```

## Core modules (generic)

| Module | What it owns | Domain-free? |
|---|---|---|
| `core/ioutil.py` | Filesystem layout (`BASE`, `RUNS`, `DOMAINS`, `CONTRACTS`, `SEEDS`, `HOLDOUT`, `LOGS`, `ADAPTERS`), sha256 helpers, `atomic_write` (temp + replace + readback hash), `append_jsonl`. **R8-A (2026-12-08):** `BASE` is now resolved by `resolve_base()` — priority: explicit `--workspace` / `set_base()` argument > `AUTOLEARN_BASE` (alias `AUTOLEARN_WORKSPACE`) env var > historical default `$HOME/workspace/autolearn`. With neither set, the value is byte-identical to the old hard-coded one. | Yes. |
| `core/transfer.py` | Checkable "unseen material" evidence for transfer tasks (R8-B): three forms — `sealed` (file + sha256 + mtime), `retrieval-zero-hit` (re-run search over the corpus), `generation` (script + output + hash). A transfer claim counts as independently checkable only when `validate_unseen_evidence()` passes at least one form. What each form does NOT prove is stated in the module docstring. | Yes. |
| `core/domain.py` | Domain-adapter registry and interface. `load_adapter(domain_id)`: convention (`domain_id` with `-` → `_`), explicit registry, `generic_research` fallback; also honours the `adapter_from_domain` manifest hint left by an imported package. Never raises for an unknown domain. | Yes (loads plugins, contains none). |
| `core/model_adapter.py` | `ModelAdapter` ABC + `select_model_adapter(contract, domain_adapter, model_label)`. `complete(request)` → `{"status", "answer", "model", "local", "cost_usd_known", "note"}`. See `ADAPTERS.md`. | Yes. |
| `core/hostcap.py` | Five-tier host capability probing (`conversation`, `web_search`, `code_execution`, `persistent_run`, `multi_agent`) + known-absent extras; `snapshot()` stamps `host_mode` / `degraded` into run reports. A capability it cannot measure is reported degraded, never assumed. | Yes. |
| `core/kpack.py` | `autolearn-kpack` v1 export / verify / import. Pure filesystem + zip; never imports the executor or any adapter. See `KPACK.md`. | Yes. |
| `core/research_tools.py` | No-key web search (Bing → Wikipedia → DuckDuckGo, retries), URL fetch + text extraction, generic claim-sentence extraction, boilerplate/chrome filtering (R6-C1). Generic keyword set only; domain vocabulary comes from the adapter's `claim_keywords()` hook. | Yes. |
| `core/naming.py` | Knowledge-id namespacing (R5): a step that tests an existing claim must not reuse the claim's id (`k-x` → `k-x::fact-check` → `k-x::<task-type>`), so a tested VALIDATED record is not lost to commit dedup. `derived_from` records the base id. | Yes. |
| `core/decision.py` | Model-driven loop seam (R6/R7): `build_decision_request()`, `validate_proposal()`, `append_decision()`, goal coverage (`assess_goals`) and the five-level evidence ladder (`assess_goal_levels`). Keyword-mechanical coverage so any reader can re-derive it. | Yes. |
| `core/evidence.py` | Four evidence kinds and the single-authoritative-norm promotion path (R7): `faithfulness`, `factuality`, `derivation`, `application`. A record of one kind never substitutes for another. | Yes. |
| `core/intent.py` | Natural-language intent → DRAFT contract (`detect_material`, `identify_domain`, `parse_intent`, `generate_contract`). Reads domain manifests/knowledge only; writes only the contract file asked for; never invents a fee authorization. | Yes. |

## Domain plugins (subject-specific)

| Adapter | Domain | What it owns |
|---|---|---|
| `adapters/jrpg_orchestration.py` | `jrpg-orchestration` | String ranges, transposition tables, chord spelling (pitch-class sets), doubling/omission rules, voicing checks, `fact_check` (keyword-mechanical), `score_holdout` (A/B/C modes), `verify_test_evidence` (re-derives bound tests from current tables). Style and emotion are NOT scored here. |
| `adapters/generic_research.py` | fallback for any unknown domain | Objective corroboration only: SUPPORTED needs ≥2 independent sources; single source stays UNVERIFIED; conflicts stay CONFLICTED, never merged. |
| `adapters/programming.py` | `programming` | Official docs + sandbox tests + unseen test cases, version-pinned. |

## Which parts are generic, which are plugins

- **Generic (reuse as-is on any host):** everything in `core/`,
  `bin/autolearn.py`, `bin/immunity.py`, `bin/intent.py`, the CLI
  contract/ledger/checkpoint machinery, the kpack format, the probe.
- **Plugin (replace per subject):** exactly one module under
  `adapters/` per domain, plus that domain's `domains/<id>/` data.
  The core never imports an adapter; adapters import only `core.*`.
- **Host-specific (not part of the portable core):** multi-agent
  dispatch entry points (`devin-cli`, `codex`), cron scheduling,
  the `yt-dlp` venv location, and any API credentials. `hostcap.py`
  measures these and degrades gracefully when they are absent.

## Design invariants (do not break when adapting)

1. **The executor never fakes a model answer.** The default model
   adapter defers to the driver and records the request; the local
   table adapter answers only table lookups and returns `unsupported`
   for anything else.
2. **Cost is UNKNOWN unless measured.** `cost_usd_known` is `None`
   (not 0) whenever no price was actually read.
3. **A test id alone never promotes.** Promotion re-derives bound
   tests from the *current* adapter tables (`verify_test_evidence`).
4. **Revocation is forever.** A revoked unit is never resurrected by
   import, re-export, or re-run.
5. **Sealed material is never read by learning code.** `ingest`
   refuses holdout paths; adapters never open `holdout/` or
   `blind/sealed/`.
6. **State is files, nothing else.** No database, no service, no
   background process. Every write is atomic with a readback hash.
