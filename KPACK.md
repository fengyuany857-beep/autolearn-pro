# Portable knowledge packages — `autolearn-kpack` v1

A knowledge package is how learned knowledge travels between hosts.
It carries **knowledge units, not seeds and not answers**: the units,
their evidence zones, and the revocation list — with hashes so the
receiving host can verify nothing was altered in transit. A **full**
package additionally carries portable evidence (a sanitized seed
manifest and passed-test attestations) so the receiving host can audit
the import clean; a **light** package carries no evidence and its
VALIDATED units are downgraded on import instead of being trusted
without support.

## Format

A **full** package (the default export, `package_kind: "full"`) is a zip
containing five files:

| File | Contents |
|---|---|
| `manifest.json` | `{format, format_version, package_kind, domain_id, source_revision, exported_at, executor_version, unit_count, revoked_ids, evidence: {seeds_carried, passed_tests_carried, evidence_gaps, unsupported_units}, files: {name: sha256}}` |
| `knowledge.jsonl` | One knowledge unit per line (all zones, including REVOKED rows). Each unit keeps its `knowledge_id`, `claim`, `mechanism`, `evidence_ids`, `locator`, `test_ids`, `tests`, `zone`, `validation_status`, `claim_type`. |
| `revocations.json` | `[{knowledge_id, revoked_at, reason}]` (may be empty). |
| `seeds.json` | Portable seed manifest: one sanitized record per `seed-…` id referenced by the exported units. Allowlisted locator fields only (`seed_id`, `kind`, `source`, `access_date`, `coverage`, `content_hash`, `language`, `license_or_access`, `title`, `extracted_claim_ids`, `claims_authored`). A source that is not a public http(s) URL (local file path, `/tmp` path, relative host path, or a URL carrying a credential hint) is replaced by `source_location: "local file on exporting host (path not portable)"` with `recheckable: false` — the path itself never travels. Each record is marked `portable_seed_record: true`. A record written without a `seed_id` field keeps its directory name as its id, recorded as `seed_id_from: "directory_name"` (the directory name is the same identity the audit resolves). |
| `passed_tests.json` | Passed-test attestations: one record per `practice:<knowledge_id>` test id referenced by the exported units, copied from the source host's real run checkpoints (`run`, `step`, `passed_at`, `outcome: "PASS"`) plus `test_fingerprints`, one sha256 per carrier unit of that unit's stored bound tests. A test id is often carried by several units (the base unit and its `::fact-check` / `::transposition` derived rows), each with its own bound tests, so the binding is per carrier, not per id. |

A **light** package (`package_kind: "light"`, export with `--light`) is a
zip containing only the three base files (`manifest.json`,
`knowledge.jsonl`, `revocations.json`): units, zones and revocations, no
`seeds.json`, no `passed_tests.json`. Its manifest `evidence` section
records `seeds_carried: 0`, `passed_tests_carried: 0`, and every
VALIDATED unit in `unsupported_units`. Old v1 packs with no
`package_kind` field are treated as light.

- `format` is always `"autolearn-kpack"`, `format_version` is `1`.
- The manifest lists the sha256 of every other file; import recomputes
  and rejects on any mismatch. A full package must also list and contain
  `seeds.json` and `passed_tests.json`, each parseable as a JSON list.
- Version rule: `format_version` newer than the executor supports →
  refuse; older than 1 → refuse. Both are discovered by reading the
  manifest, not by guessing.

## Kinds at a glance

| | Light pack | Full pack |
|---|---|---|
| Files | 3 base files | 3 base files + `seeds.json` + `passed_tests.json` |
| Use | Move units, zones and revocations when evidence cannot or must not travel | Move a verifiable knowledge set to a new host |
| Import audit | Flags the missing evidence (see below) | 0 problems when all evidence is carried |
| VALIDATED units on import | Downgraded to CANDIDATE / UNVERIFIED with a named reason | Kept only when every seed and practice test is carried and the per-carrier test fingerprint matches; otherwise downgraded the same way |
| How to tell | `manifest.package_kind == "light"` | `manifest.package_kind == "full"` |

## Commands

```bash
# Export a full package (default; source domain is never modified)
python3 bin/autolearn.py export-pack --domain <domain> --out <pack.zip>

# Export a light package instead (units/zones/revocations only)
python3 bin/autolearn.py export-pack --domain <domain> --out <pack.zip> --light

# Verify WITHOUT importing (reports per-check pass/fail)
python3 -c "from core import kpack; import json; print(json.dumps(kpack.verify_pack('<pack.zip>'), indent=2))"

# Import into a target domain (verifies first; refuses on failure)
python3 bin/autolearn.py import-pack --pack <pack.zip> --domain <target-domain>
# Optional CAS guard: --expected-revision N refuses when the target's
# manifest revision is not N.

# Re-measure an imported pack (see below)
python3 bin/autolearn.py retest-pack --pack <pack.zip> --domain <target-domain>
```

## Import semantics (exact)

- **Verification first.** A pack that fails `verify_pack` (missing
  file, wrong format, unsupported version, hash mismatch) imports
  **nothing**; the error names the reason.
- **Target wins on conflict.** A unit id that already exists in the
  target with *different* content is kept as-is and recorded as a
  conflict; identical content is skipped as already-present. Nothing
  is silently overwritten.
- **Revocation propagates and never resurrects.** Every id in
  `revocations.json` is forced to REVOKED in the target — an active
  unit imported from an older package is demoted with reason
  "revocation propagated from package …", and a revoked row in
  `knowledge.jsonl` is never re-activated.
- **Evidence state is preserved — or honestly downgraded.** A full pack
  keeps a VALIDATED unit VALIDATED only when its evidence is fully
  carried: every `seed-…` id it names is in `seeds.json` and every
  `practice:…` test it names is in `passed_tests.json` with a fingerprint
  matching that unit's own stored bound tests. Otherwise — and for every
  VALIDATED unit in a light pack — the unit is downgraded on import to
  zone CANDIDATE, `validation_status` UNVERIFIED, `verification_kind`
  UNKNOWN, with `zone_before_downgrade: "VALIDATED"`, a `downgrade_reason`
  naming the missing evidence, and `downgraded_on_import` provenance.
  Its `test_ids` are kept, so the receiving host's audit still shows the
  gap instead of hiding it. CANDIDATE, QUARANTINED and REVOKED units are
  never upgraded by an import. Export, import, and retest never promote
  a unit and never certify expertise. Promotion is only via `promote`,
  on passed test evidence.
- **Imported evidence stays marked as imported.** Import installs the
  portable seed records into the receiving host's `seeds/` (a real local
  record is never overwritten — an identical `content_hash` counts as
  already present, anything else keeps the local record and is reported
  as a `seed_conflict`) and the attestations into the domain-scoped
  `imported_passed_steps.json` (never into `runs/` — no fake run history
  is ever created). The audit resolves test ids against those
  attestations per carrier unit, and records the provenance as warnings,
  not problems: a test resolved only via an imported attestation, and a
  seed whose source is local-only on the exporting host (`recheckable:
  false`). The audit summary reports `imported_passed_tests`,
  `imported_seeds` and `imported_nonrecheckable_seeds`.
- **Revision bumps by CAS.** The target manifest revision increments
  by 1 on import; the source revision is recorded on each imported
  unit (`imported_from`, `imported_at`).
- **Adapter hint.** Import records `adapter_from_domain` on the target
  manifest so the ported domain can be audited / regressed / promoted
  with the source domain's adapter when the target has no adapter of
  its own. A domain's own adapter module always wins over the hint.

## Retest semantics (two measurements, kept separate)

`retest-pack` imports the pack and reports:

- **(A) package_integrity** — did the package survive the move,
  measured deterministically from the stored package (tag
  re-measurement, not fresh answers):
  1. blind-bank sanity: `grade_blind.py` on the perfect answers
     (expect 100.0) and the wrong answers (expect 0.0);
  2. unit preservation: target unit + VALIDATED counts equal the
     package's counts;
  3. test re-derivation: every VALIDATED unit's bound tests are
     re-derived with the **source** domain's adapter tables.
  A 0.0 delta here is a measured result: the package's stored
  capability is unchanged by the move — the package stores verified
  facts, not model weights.
- **(B) fresh_model_capability** — did the NEW model answer the bank
  well, measured **only** from fresh answers the new model actually
  produced (`--fresh-answers <grade-live answers file>` for `--set-id`;
  `--baseline-answers` gives the old model's answers for the delta).
  Without `--fresh-answers` this section reports `not_measured` and
  no fresh delta is claimed. A 0.0 tag delta in (A) is NOT a
  fresh-model result.

## What a pack does NOT carry (read this before you rely on one)

- **No raw seed material.** A full pack carries a *manifest* of seed
  records (locator metadata), not the seed files themselves
  (`seeds/<seed-id>/` with extracted text, subtitles, frames, audio).
  A light pack carries no seed records at all. Consequence, measured
  2026-12-08 on the pre-RC1 light packs: an imported domain audited with
  `evidence_ok: false` / "missing seed record" on every unit whose seed
  was absent on the receiving host (minimal 6/6, jrpg 126/126). With a
  full pack the manifest travels and the import audits clean; with a
  light pack the gap is reported and the affected VALIDATED units are
  downgraded (see above) — never silently trusted.
- **No run checkpoints.** Passed steps are attested, not copied: a full
  pack carries one minimal record per practice test id (run, step, time,
  per-carrier test fingerprint). The receiving host never receives the
  source host's `runs/` directory, its model answers, or its prompts.
  A test id with no attestation — light pack, missing passed step on the
  source host, or a fingerprint that does not match the received bound
  tests — audits as "test id has no passed step" and cannot support a
  VALIDATED zone.
- **No holdout / sealed material.** A pack never contains test
  questions or answer keys. It cannot be used to cheat a capability
  test — and it cannot substitute for one.
- **No model, no weights, no host configuration, no private paths, no
  credentials.** The receiving host supplies its own model adapter,
  tools, and credentials. Seed sanitization drops absolute host paths
  and credential-like values; a local-only source is recorded as
  non-portable, never as a path.

## Example packs shipped in `packages/`

### 1. `minimal-demo-1.1.0-r10.kpack.zip` — the minimal example

- sha256: `791f2581be87ca6d4d7fe86523b3f9b5613f1e7539868e96411cd4c735208a43`
- Source domain: `jrpg-orchestration` (isolated home, 2026-12-08),
  source revision 9, 6 units, 0 revoked. This is a **full pack**
  (`package_kind: full`): 1 seed carried, 3 passed tests carried, no
  evidence gaps, no unsupported units.
- Contents: 3 CANDIDATE seed claims (violin range G3–A7, cello range
  C2–A5, C major triad C–E–G) + 3 VALIDATED test records
  (`k-min-violin-range::fact-check`, `k-min-cello-range::fact-check`,
  `k-min-c-major::chord-spelling`).
- Verified 2026-12-08 in a second isolated home (RC1-GATE regeneration,
  r10 re-run of `examples/minimal-run/run.sh`, 3m55s): import 6/6,
  0 conflicts, 0 downgraded; retest `preserved: true`, blind bank
  perfect 100.0 / wrong 0.0, 3/3 VALIDATED tests re-derived;
  `fresh_model_capability: not_measured` (no fresh answers supplied —
  correct, not a gap in the pack). Audit on the import host shows
  `with_problems: 0` (total 6, validated 3, 6 warnings — the seed
  record and the passed-test attestations travelled with the pack; the
  warnings note the seed is local-only on the exporting host and the
  tests were attested, not re-run, on the import host). The previous
  release's pack was a pre-RC1 light pack whose import audited 6
  "missing seed record" problems; that gap is closed by the full-pack
  export (the r8 pack was already a full pack; this r10 pack is a fresh
  export of the same run, as was the r9 pack).
  The seed text is in `examples/minimal-run/seed-source.txt`. A
  light-pack import of the same domain (freshly exported
  `--light`, 151 units) downgrades all 56 VALIDATED units to
  CANDIDATE / UNVERIFIED and audits only the two missing-evidence
  classes (measured in `tests/test_rc1b.py` §8).
- Full trace: `examples/minimal-run/EXECUTION-TRACE.log`.

### 2. `jrpg-orchestration-1.1.0-r10.kpack.zip` — the real domain

- sha256: `74ca663ae814a4597121c4bbbde2d985d63fbd4740e78d39b069c7c0a109b11a`
- Source domain: `jrpg-orchestration`, source revision 187,
  exported 2026-12-08 10:30:42 UTC, **151 units (56 VALIDATED,
  89 CANDIDATE, 6 REVOKED)**. This is a **full pack**: 26 seeds
  carried, 40 passed tests carried, no evidence gaps, no unsupported
  units. The r8 pack was already a fresh full-pack export at the same
  151 units / 56 VALIDATED; this r10 pack is a fresh export of the
  unchanged domain (source revision 187) — the numbers in this
  paragraph are the export-time numbers.
- Verified 2026-12-08 in a code-less workspace (RC1-GATE regeneration, r10 re-run):
  import 151/151, 6 revocations applied, 0 conflicts, 0 downgraded;
  audit of the imported domain: total 151 / validated 56 / revoked 6 /
  with_problems 0 (107 warnings — imported seed records and attested
  tests, not re-run on the import host). The same numbers were
  independently measured in `tests/test_rc1b.py` §7 on a freshly
  exported full pack (import 151/151, 0 downgraded, audit 0 problems,
  retest-pack preserved with 56/56 bound tests re-derived).
  Do not cite this pack as "151 units verified" — 56 are VALIDATED,
  89 are CANDIDATE, 6 are REVOKED.

## Negative test (measured)

A tampered copy of the minimal pack (one claim edited inside
`knowledge.jsonl`, manifest untouched) was refused on import:

```
{"ok": false, "error": "integrity failure: knowledge.jsonl hash mismatch
 (package tampered or corrupted); refusing import"}
```

Exit code 2, nothing imported. Trace: `examples/minimal-run/EXECUTION-TRACE.log` §11.
