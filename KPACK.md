# Portable knowledge packages — `autolearn-kpack` v1

A knowledge package is how learned knowledge travels between hosts.
It carries **knowledge units, not seeds and not answers**: the units,
their evidence zones, and the revocation list — with hashes so the
receiving host can verify nothing was altered in transit. A **full**
package additionally carries portable evidence records (a sanitized
seed manifest and passed-test attestations) kept as a domain-scoped
diagnostic archive; a **light** package carries no evidence.

**Trust boundary (RC1 hardening).** A package is UNTRUSTED input.
Verification proves package integrity — that the bytes match the
manifest the package carries — not the truth of the knowledge in it.
The source host's identity and the correctness of packaged claims are
never attested by this format. On import, every unit that is not
REVOKED/QUARANTINED lands as CANDIDATE with `epistemic_status`
UNVERIFIED, `validation_status` NOT_TESTED and `verification_kind`
UNKNOWN; the original packaged descriptors are preserved under
`imported_original_status` as informational context. Packaged test
assertions are never executed or trusted, and imported evidence
records are never installed into the globally trusted `seeds/` or
`runs/` namespaces — they are archived in the domain's
`imported_pack_evidence.json` for diagnostics. Validation must be
re-earned locally through fresh practice; `promote` refuses imported
units outright (`imported_from` set) and directs the operator to
create independent local evidence.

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
| Use | Move units, zones and revocations when evidence cannot or must not travel | Move units plus portable evidence *records* (diagnostic archive only) |
| VALIDATED units on import | Downgraded to CANDIDATE / UNVERIFIED / NOT_TESTED / UNKNOWN | Downgraded exactly the same — a packaged VALIDATED is a claim, never evidence |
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

- **Strict verification first.** `verify_pack`/`import_pack` parse the
  archive once, defensively: a single open file descriptor (the final
  path component must be a regular file, not a symlink), compressed
  size ≤ 16 MiB checked *before* the central directory is read, ≤ 5
  members, an exact required/allowed name set per package kind (no
  directories, extras, renamed entries, symlinks/special unix modes,
  encryption, or compression methods other than STORED/DEFLATED), a
  manifest `files{}` table whose keys match the member set exactly,
  sha256 of every member verified against the manifest *before* its
  JSON is interpreted, per-member/total/manifest size caps and record
  count caps, strict JSON (duplicate keys and non-finite literals
  rejected, strict UTF-8), and semantic checks (unique ids, zones in
  the known set, `revoked_ids` consistent with `revocations.json`,
  every packaged REVOKED unit backed by a revocation entry, tombstone
  revocations allowed). Any failure records the failed check and
  returns `ok: false`; import then writes **nothing** (all identifier
  and managed-path checks happen before the first mkdir/write).
- **Target wins on conflict.** A unit id that already exists in the
  target with *different* content is kept as-is — including locally
  VALIDATED rows — and recorded as a conflict; identical content is
  skipped as already-present. Nothing is silently overwritten, except
  by a packaged revocation (next point).
- **Revocation propagates and never resurrects.** Every id in
  `revocations.json` is forced to REVOKED in the target — an active
  unit imported from an older package is demoted with reason
  "revocation propagated from package …" — and a *tombstone*
  revocation (an id absent from the target) is preserved as a minimal
  REVOKED row so a later import or commit cannot re-animate it.
  Packaged revocations are untrusted in the sense that they demote,
  never promote: they can only move a unit toward REVOKED.
- **Everything else lands unverified.** A non-REVOKED/non-QUARANTINED
  unit is imported as zone CANDIDATE with `epistemic_status`
  UNVERIFIED, `validation_status` NOT_TESTED, `verification_kind`
  UNKNOWN; the packaged descriptors are copied into
  `imported_original_status` (informational only). A packaged
  VALIDATED means "the source host claims it passed tests" — the
  receiving host treats that as hearsay and re-validates locally.
- **Evidence stays domain-scoped.** Portable seed records and
  passed-test attestations are archived in
  `domains/<target>/imported_pack_evidence.json` marked
  `imported_from_package` — nothing enters `seeds/` or `runs/`, no fake
  run history is created, and the archived records are diagnostics,
  not evidence.
- **Import is not promotion.** `promote` refuses any unit carrying
  `imported_from` (exit 2, directing the operator to fresh local
  practice); export, import and retest never certify expertise.
- **Revision bumps by CAS.** The target manifest revision increments
  by 1 on import; the source revision is recorded on each imported
  unit (`imported_from`, `imported_at`). `--expected-revision` is
  checked before any directory is created.
- **Adapter hint.** Import records `adapter_from_domain` only when the
  package's source domain names a stock adapter
  (`core.domain.STOCK_DOMAIN_ADAPTERS`); package metadata can never
  steer adapter loading to arbitrary code. A domain's own adapter
  module always wins over the hint.
- **Not fully atomic.** Writes are ordered (paths validated, all
  outgoing data serialized, then `knowledge.jsonl` /
  `imported_pack_evidence.json` / `manifest.json` written atomically
  one file at a time), but a crash mid-import or a concurrent writer
  can leave a partial state; the single-writer domain lock mitigates,
  it does not transact.

## Retest semantics (measurement kept separate from the package)

`retest-pack` consumes the import report (it never re-opens or re-verifies
the pack) and reports:

- **(A) package_integrity** — deterministic, from the import report:
  1. blind-bank sanity: `grade_blind.py` on the perfect answers
     (expect 100.0) and the wrong answers (expect 0.0) — strictly a
     public grader smoke test, not a capability claim;
  2. coverage: the imported unit ids are compared against the report's
     imported/skipped/conflict lists;
  3. `test_rederivation: {"status": "skipped_untrusted_package_tests",
     "validated_checked": 0, "rederived_ok": 0, "failed": []}` — no
     verifier is ever run on untrusted imported test inputs;
  `score_delta_model_change` is `null` (no deterministic capability
  number is available; it is never claimed 0.0).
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

These fixture ZIPs are FROZEN historical artifacts (their recorded
hashes remain the baseline, not a new snapshot). They are valid input
for exercising the strict verifier — and must NOT be read as "these
units are verified": the verification measured below predates the RC1
hardening, so an import today lands every non-REVOKED unit as
CANDIDATE/UNVERIFIED, archives evidence domain-scoped, and the retest
reports `skipped_untrusted_package_tests` rather than the quoted
re-derivation numbers.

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
