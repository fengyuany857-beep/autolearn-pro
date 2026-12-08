"""Round RC1 group B tests: knowledge-package evidence migration.

Reproduces the two R8-verifier findings (missing seed record / test id has
no passed step) on the real R8 release pack, then verifies the RC1 fix:

1. Full pack carries a portable seed manifest + passed-test attestations;
   importing it into a fresh isolated home audits 0 problems (no audit
   issue class is relaxed — the evidence travels).
2. Light pack carries no evidence; its VALIDATED units are downgraded to
   CANDIDATE / UNVERIFIED on import, and the audit names exactly the two
   missing-evidence classes (no unsupported VALIDATED unit survives).
3. Seed sanitization: host paths / credential-like values never travel.
4. Tamper: one flipped byte in knowledge.jsonl -> import refused, nothing
   imported. Fingerprint mismatch in passed_tests.json -> downgrade.
5. Revocation propagation still works after the rework (export-after-revoke
   -> re-import -> REVOKED).
6. Real jrpg domain end to end: full export 151 units, import preserves
   151 / 56 VALIDATED / 6 REVOKED, audit 0 problems, retest-pack preserved
   with 56/56 bound tests re-derived.

All CLI runs are real (subprocess) in isolated homes under
rc1-work/group-b/tmp/ (AUTOLEARN_BASE). The real domains are never
written: their knowledge.jsonl hashes are snapshotted before and compared
after. The light-pack backward-compat check (part 3) exports a fresh --light
pack from the copied jrpg domain (SRCJ); it no longer reads the old
shipped R8 pack, which the RC1 regeneration replaced with the 1.1.0-r8
full pack.
Run: python3 tests/test_rc1b.py
Exit 0 = all pass.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

BASE = Path.home() / "workspace/autolearn"
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "bin"))

FAILURES = []
TMP = BASE / "rc1-work/group-b/tmp"
SRC = TMP / "rc1b-src"
DST = TMP / "rc1b-dst"
DST2 = TMP / "rc1b-dst-light"
SRC3 = TMP / "rc1b-src-gap"
DST3 = TMP / "rc1b-dst-gap"
SRCJ = TMP / "rc1b-src-jrpg"
DSTJ = TMP / "rc1b-dst-jrpg"
DSTOLD = TMP / "rc1b-dst-oldpack"
PACK_FULL = TMP / "rc1b-full.kpack.zip"
PACK_LIGHT = TMP / "rc1b-light.kpack.zip"
PACK_GAP = TMP / "rc1b-gap.kpack.zip"
PACK_JRPG = TMP / "rc1b-jrpg.kpack.zip"
PACK_JRPG_LIGHT = TMP / "rc1b-jrpg-light.kpack.zip"
PACK_FP = TMP / "rc1b-fp.kpack.zip"
PACK_TAMPER = TMP / "rc1b-tamper.kpack.zip"

DOMAIN = "test-rc1b-src"


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f" | {detail}" if detail else ""))
    if not cond:
        FAILURES.append(name)


def run_cli(home, *argv, timeout=300):
    env = dict(os.environ)
    env["AUTOLEARN_BASE"] = str(home)
    r = subprocess.run(["python3", str(BASE / "bin/autolearn.py"), *argv],
                       capture_output=True, text=True, timeout=timeout, env=env)
    try:
        return r.returncode, json.loads(r.stdout)
    except Exception:
        return r.returncode, {"raw": r.stdout[-500:], "stderr": r.stderr[-300:]}


def write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True),
                    encoding="utf-8")
    return path


def load_units(home, domain):
    p = Path(home) / "domains" / domain / "knowledge.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def unit_by_id(units, kid):
    for u in units:
        if u.get("knowledge_id") == kid:
            return u
    return None


def sha256_file(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def fresh_home(home):
    if home.exists():
        shutil.rmtree(home)
    (home / "runs").mkdir(parents=True)
    shutil.copytree(BASE / "adapters", home / "adapters")
    shutil.copytree(BASE / "blind", home / "blind")


def bound_test(kid):
    return [{"input": {"root": "C", "quality": "maj9"},
             "expected": [0, 2, 4, 7, 11], "actual": [0, 2, 4, 7, 11],
             "knowledge_id": kid}]


def validated_unit(kid, seed, claim):
    return {"knowledge_id": kid, "claim": claim, "mechanism": "pitch-class set match",
            "applicability": "diatonic harmony, equal temperament",
            "evidence_ids": [seed, f"practice:{kid}"],
            "source_lineage": [seed], "test_ids": [f"practice:{kid}"],
            "tests": bound_test(kid), "zone": "VALIDATED",
            "verification_kind": "THEORY", "validation_status": "TESTED",
            "epistemic_status": "SUPPORTED", "conflicts": [],
            "counterexamples": [], "prerequisites": [], "revision": 1,
            "created_at": "2026-12-08T00:00:00+00:00",
            "updated_at": "2026-12-08T00:00:00+00:00", "domain_id": DOMAIN}


def build_src_home():
    fresh_home(SRC)
    d = SRC / "domains" / DOMAIN
    d.mkdir(parents=True)
    write_json(d / "manifest.json", {"domain_id": DOMAIN, "version": 3,
                                     "revision": 3, "status": "CANDIDATE",
                                     "knowledge_file": "knowledge.jsonl"})
    units = [
        validated_unit("k-rc1b-valid", "seed-rc1b-web",
                       "chord spelling: Cmaj9 is C E G B D"),
        validated_unit("k-rc1b-valid2", "seed-rc1b-web",
                       "chord spelling: Cmaj9 is C E G B D (second)"),
        {"knowledge_id": "k-rc1b-cand", "claim": "violin range G3-A7",
         "mechanism": "fingerboard length", "applicability": "strings",
         "evidence_ids": ["seed-rc1b-local"], "source_lineage": ["seed-rc1b-local"],
         "test_ids": [], "zone": "CANDIDATE", "validation_status": "NOT_TESTED",
         "epistemic_status": "SUPPORTED", "conflicts": [],
         "counterexamples": [], "prerequisites": [], "revision": 1,
         "created_at": "2026-12-08T00:00:00+00:00",
         "updated_at": "2026-12-08T00:00:00+00:00", "domain_id": DOMAIN},
        {"knowledge_id": "k-rc1b-rev", "claim": "old claim, revoked",
         "mechanism": "n/a", "applicability": "n/a",
         "evidence_ids": ["seed-rc1b-web"], "source_lineage": ["seed-rc1b-web"],
         "test_ids": [], "zone": "REVOKED", "validation_status": "NOT_TESTED",
         "epistemic_status": "SUPPORTED", "conflicts": [],
         "counterexamples": [], "prerequisites": [], "revision": 1,
         "revoked_at": "2026-12-08T00:00:00+00:00", "revoke_reason": "fixture revoke",
         "created_at": "2026-12-08T00:00:00+00:00",
         "updated_at": "2026-12-08T00:00:00+00:00", "domain_id": DOMAIN},
    ]
    (d / "knowledge.jsonl").write_text(
        "".join(json.dumps(u, ensure_ascii=False, sort_keys=True) + "\n" for u in units),
        encoding="utf-8")
    write_json(SRC / "seeds" / "seed-rc1b-web" / "seed.json",
               {"seed_id": "seed-rc1b-web", "kind": "web",
                "source": "https://en.wikipedia.org/wiki/Voice_leading",
                "access_date": "2026-12-08T00:00:00+00:00", "coverage": "PAGE_TEXT",
                "title": "Voice leading", "language": "en",
                "license_or_access": "public web page",
                "extracted_claim_ids": ["seed-rc1b-web-c1"]})
    write_json(SRC / "seeds" / "seed-rc1b-local" / "seed.json",
               {"seed_id": "seed-rc1b-local", "kind": "local",
                "source": "/home/hatch/workspace/autolearn/seeds/seed-rc1b-local.json",
                "access_date": "2026-12-08T00:00:00+00:00", "coverage": "FULL_TEXT",
                "content_hash": "aa" * 32, "language": "zh",
                "license_or_access": "recorded as given",
                "extracted_claim_ids": ["seed-rc1b-local-c1"]})
    ckpt = {"run_id": "RUN-RC1B-1", "completed_steps": [
        {"step": 1, "at": "2026-12-08T00:10:00+00:00",
         "item": {"kind": "practice", "knowledge_id": "k-rc1b-valid"},
         "result": {"outcome": "PASS"}},
        {"step": 2, "at": "2026-12-08T00:11:00+00:00",
         "item": {"kind": "practice", "knowledge_id": "k-rc1b-valid2"},
         "result": {"outcome": "PASS"}},
        {"step": 3, "at": "2026-12-08T00:12:00+00:00",
         "item": {"kind": "practice", "knowledge_id": "k-rc1b-other"},
         "result": {"outcome": "FAIL"}},
    ]}
    write_json(SRC / "runs" / "RUN-RC1B-1" / "checkpoint.json", ckpt)


def issue_classes(audit):
    from collections import Counter
    c = Counter()
    for p in audit.get("problems", []):
        for i in p.get("issues", []):
            c[i.split(":")[0]] += 1
    return dict(c)


def main():
    real_hashes = {}
    for p in (BASE / "domains" / "jrpg-orchestration" / "knowledge.jsonl",
              BASE / "domains" / "velmora" / "knowledge.jsonl"):
        real_hashes[str(p)] = sha256_file(p)

    # ---- Part 1: synthetic fixture, full pack -------------------------
    build_src_home()
    rc, rep = run_cli(SRC, "export-pack", "--domain", DOMAIN, "--out", str(PACK_FULL))
    check("1.1 full export ok", rc == 0 and rep.get("ok") is True, str(rep)[:200])
    check("1.2 full export kind=full, 2 seeds, 2 passed tests, no gaps",
          rep.get("package_kind") == "full" and rep.get("seeds_carried") == 2
          and rep.get("passed_tests_carried") == 2
          and rep.get("evidence_gaps") == [] and rep.get("unsupported_units") == [],
          str({k: rep.get(k) for k in ("package_kind", "seeds_carried", "passed_tests_carried", "evidence_gaps", "unsupported_units")}))
    with zipfile.ZipFile(PACK_FULL) as z:
        names = set(z.namelist())
        seeds = json.loads(z.read("seeds.json"))
        passed = json.loads(z.read("passed_tests.json"))
    check("1.3 full pack has 5 files incl seeds/passed_tests",
          names == {"manifest.json", "knowledge.jsonl", "revocations.json",
                    "seeds.json", "passed_tests.json"}, str(names))
    local_rec = next(s for s in seeds if s["seed_id"] == "seed-rc1b-local")
    web_rec = next(s for s in seeds if s["seed_id"] == "seed-rc1b-web")
    check("1.4 local seed sanitized: no host path, recheckable=false",
          "/home/" not in json.dumps(local_rec) and local_rec.get("recheckable") is False
          and "source_location" in local_rec and "source" not in local_rec,
          str(local_rec))
    check("1.5 web seed keeps public URL, recheckable=true",
          web_rec.get("source") == "https://en.wikipedia.org/wiki/Voice_leading"
          and web_rec.get("recheckable") is True, str(web_rec))
    fps_by_tid = {p["test_id"]: p.get("test_fingerprints", {}) for p in passed}
    check("1.6 passed attestations carry run/step + per-carrier fingerprints",
          len(passed) == 2
          and all(p.get("run") == "RUN-RC1B-1" for p in passed)
          and fps_by_tid.get("practice:k-rc1b-valid", {}).get("k-rc1b-valid")
          and fps_by_tid.get("practice:k-rc1b-valid2", {}).get("k-rc1b-valid2"),
          str(passed))

    rc, v = run_cli(SRC, "export-pack", "--domain", DOMAIN, "--out", str(PACK_LIGHT), "--light")
    check("1.7 light export ok, kind=light, 0 evidence carried",
          rc == 0 and v.get("package_kind") == "light"
          and v.get("seeds_carried") == 0 and v.get("passed_tests_carried") == 0,
          str(v)[:200])
    check("1.8 light export lists both VALIDATED units unsupported",
          {u["knowledge_id"] for u in v.get("unsupported_units", [])}
          == {"k-rc1b-valid", "k-rc1b-valid2"}, str(v.get("unsupported_units")))
    with zipfile.ZipFile(PACK_LIGHT) as z:
        check("1.9 light pack has exactly the 3 base files",
              set(z.namelist()) == {"manifest.json", "knowledge.jsonl", "revocations.json"},
              str(z.namelist()))

    # ---- Part 1b: full import into a fresh home -----------------------
    fresh_home(DST)
    rc, imp = run_cli(DST, "import-pack", "--pack", str(PACK_FULL), "--domain", DOMAIN)
    check("2.1 full import ok, kind=full", rc == 0 and imp.get("ok") is True
          and imp.get("package_kind") == "full", str(imp)[:200])
    check("2.2 full import: 4 imported, 0 downgraded",
          len(imp.get("imported", [])) == 4 and imp.get("downgraded") == [],
          str({k: imp.get(k) for k in ("imported", "downgraded")}))
    check("2.3 full import installed 2 seeds + 2 attestations",
          len(imp.get("seeds_installed", [])) == 2
          and len(imp.get("passed_tests_installed", [])) == 2,
          str({k: imp.get(k) for k in ("seeds_installed", "passed_tests_installed")}))
    units = load_units(DST, DOMAIN)
    check("2.4 target counts: 4 units, 2 VALIDATED, 1 REVOKED",
          len(units) == 4
          and sum(1 for u in units if u.get("zone") == "VALIDATED") == 2
          and sum(1 for u in units if u.get("zone") == "REVOKED") == 1,
          str([(u["knowledge_id"], u["zone"]) for u in units]))
    inst_local = json.loads((DST / "seeds" / "seed-rc1b-local" / "seed.json").read_text())
    check("2.5 installed local seed has no host path, marked imported",
          "/home/" not in (DST / "seeds" / "seed-rc1b-local" / "seed.json").read_text()
          and inst_local.get("imported_from_package") is not None
          and inst_local.get("recheckable") is False, str(inst_local)[:300])
    att = json.loads((DST / "domains" / DOMAIN / "imported_passed_steps.json").read_text())
    check("2.6 imported_passed_steps.json written (domain-scoped, not runs/)",
          len(att) == 2 and not (DST / "runs" / "RUN-RC1B-1").exists(),
          f"att={len(att)}")
    rc, aud = run_cli(DST, "audit", "--domain", DOMAIN)
    check("2.7 full-import audit: 0 problems", rc == 0
          and aud.get("summary", {}).get("with_problems") == 0, str(aud.get("summary")))
    warns = " ".join(w for p in aud.get("warnings", []) for w in p.get("warnings", []))
    check("2.8 audit warns package-attested test provenance",
          "attested by imported package" in warns, warns[:300])
    check("2.9 audit warns non-recheckable imported seed",
          "re-fetch not possible" in warns, warns[:300])
    check("2.10 audit summary records imported evidence counts",
          aud.get("summary", {}).get("imported_passed_tests") == 2
          and aud.get("summary", {}).get("imported_seeds") == 2,
          str(aud.get("summary")))

    # ---- Part 1c: tamper + fingerprint mismatch -----------------------
    with zipfile.ZipFile(PACK_FULL) as z:
        items = {n: z.read(n) for n in z.namelist()}
    tampered = dict(items)
    kl = items["knowledge.jsonl"].decode("utf-8").replace("Cmaj9 is C E G B D", "Cmaj9 is C E G B E", 1)
    tampered["knowledge.jsonl"] = kl.encode("utf-8")
    with zipfile.ZipFile(PACK_TAMPER, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in tampered.items():
            z.writestr(n, b)
    fresh_home(DST)
    rc, imp = run_cli(DST, "import-pack", "--pack", str(PACK_TAMPER), "--domain", DOMAIN)
    check("3.1 tampered pack (1 byte) refused, exit 2",
          rc == 2 and imp.get("ok") is False
          and "hash mismatch" in str(imp.get("error", "")), str(imp)[:200])
    check("3.2 tampered import left nothing behind",
          not (DST / "domains" / DOMAIN / "knowledge.jsonl").exists(),
          str(list((DST / "domains" / DOMAIN).iterdir()) if (DST / "domains" / DOMAIN).exists() else "no dir"))
    # fingerprint mismatch: rewrite passed_tests.json with a wrong fingerprint
    # and fix its manifest hash, so verify passes but import must downgrade.
    with zipfile.ZipFile(PACK_FULL) as z:
        items = {n: z.read(n) for n in z.namelist()}
    pt = json.loads(items["passed_tests.json"])
    pt[0]["test_fingerprints"]["k-rc1b-valid"] = "0" * 64
    pt_bytes = json.dumps(pt, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
    man = json.loads(items["manifest.json"])
    man["files"]["passed_tests.json"] = hashlib.sha256(pt_bytes).hexdigest()
    with zipfile.ZipFile(PACK_FP, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in items.items():
            if n == "passed_tests.json":
                z.writestr(n, pt_bytes)
            elif n == "manifest.json":
                z.writestr(n, json.dumps(man, ensure_ascii=False, indent=2, sort_keys=True))
            else:
                z.writestr(n, b)
    fresh_home(DST)
    rc, imp = run_cli(DST, "import-pack", "--pack", str(PACK_FP), "--domain", DOMAIN)
    fp_down = [d for d in imp.get("downgraded", []) if "fingerprint mismatch" in str(d.get("missing"))]
    check("3.3 fingerprint mismatch -> that unit downgraded, others kept",
          rc == 0 and len(fp_down) == 1
          and sum(1 for u in load_units(DST, DOMAIN) if u.get("zone") == "VALIDATED") == 1,
          str(imp.get("downgraded")))
    rc, aud = run_cli(DST, "audit", "--domain", DOMAIN)
    check("3.4 fingerprint-mismatch audit flags the dangling test id",
          "test id has no passed step" in json.dumps(aud.get("problems", [])),
          str(aud.get("summary")))

    # ---- Part 1d: light import downgrades ------------------------------
    fresh_home(DST2)
    rc, imp = run_cli(DST2, "import-pack", "--pack", str(PACK_LIGHT), "--domain", DOMAIN)
    check("4.1 light import ok, kind=light", rc == 0 and imp.get("package_kind") == "light",
          str(imp)[:200])
    check("4.2 light import downgraded both VALIDATED units",
          {d["knowledge_id"] for d in imp.get("downgraded", [])}
          == {"k-rc1b-valid", "k-rc1b-valid2"}, str(imp.get("downgraded")))
    units = load_units(DST2, DOMAIN)
    down = [u for u in units if u.get("knowledge_id") in ("k-rc1b-valid", "k-rc1b-valid2")]
    check("4.3 downgraded units are CANDIDATE/UNVERIFIED with named reason",
          all(u.get("zone") == "CANDIDATE" and u.get("validation_status") == "UNVERIFIED"
              and u.get("zone_before_downgrade") == "VALIDATED"
              and "downgrade_reason" in u and u.get("test_ids") for u in down),
          str([(u["knowledge_id"], u["zone"], u.get("validation_status")) for u in down]))
    check("4.4 light import: 0 VALIDATED remain",
          sum(1 for u in units if u.get("zone") == "VALIDATED") == 0,
          str([(u["knowledge_id"], u["zone"]) for u in units]))
    rc, aud = run_cli(DST2, "audit", "--domain", DOMAIN)
    cls = issue_classes(aud)
    check("4.5 light-import audit names ONLY the two missing-evidence classes",
          set(cls) <= {"missing seed record", "test id has no passed step"} and cls,
          str(cls))
    check("4.6 light-import audit still has problems (gap is visible, not hidden)",
          aud.get("summary", {}).get("with_problems", 0) > 0,
          str(aud.get("summary")))

    # ---- Part 1e: revocation propagation after the rework --------------
    fresh_home(DST)
    rc, imp = run_cli(DST, "import-pack", "--pack", str(PACK_FULL), "--domain", DOMAIN)
    assert rc == 0, imp
    # revoke k-rc1b-valid in the source fixture, re-export, re-import
    d = SRC / "domains" / DOMAIN
    units = [json.loads(l) for l in (d / "knowledge.jsonl").read_text().splitlines() if l.strip()]
    for u in units:
        if u["knowledge_id"] == "k-rc1b-valid":
            u["zone"] = "REVOKED"
            u["revoked_at"] = "2026-12-08T01:00:00+00:00"
            u["revoke_reason"] = "fixture revoke after export"
    (d / "knowledge.jsonl").write_text(
        "".join(json.dumps(u, ensure_ascii=False, sort_keys=True) + "\n" for u in units))
    rc, rep = run_cli(SRC, "export-pack", "--domain", DOMAIN, "--out", str(PACK_FULL))
    check("5.1 re-export after revoke ok, 2 revoked", rc == 0 and rep.get("revoked_count") == 2,
          str(rep)[:200])
    rc, imp = run_cli(DST, "import-pack", "--pack", str(PACK_FULL), "--domain", DOMAIN)
    check("5.2 re-import applies the revocation (never resurrects)",
          rc == 0 and "k-rc1b-valid" in imp.get("revocations_applied", [])
          and unit_by_id(load_units(DST, DOMAIN), "k-rc1b-valid").get("zone") == "REVOKED",
          str(imp.get("revocations_applied")))

    # ---- Part 1f: evidence gap on the source host -----------------------
    fresh_home(SRC3)
    d = SRC3 / "domains" / DOMAIN
    d.mkdir(parents=True)
    write_json(d / "manifest.json", {"domain_id": DOMAIN, "version": 1, "revision": 1,
                                     "status": "CANDIDATE", "knowledge_file": "knowledge.jsonl"})
    gap_unit = validated_unit("k-rc1b-gap", "seed-rc1b-gone", "gap claim")
    (d / "knowledge.jsonl").write_text(
        json.dumps(gap_unit, ensure_ascii=False, sort_keys=True) + "\n")
    write_json(SRC3 / "runs" / "RUN-RC1B-1" / "checkpoint.json",
               {"run_id": "RUN-RC1B-1", "completed_steps": [
                   {"step": 1, "at": "2026-12-08T00:10:00+00:00",
                    "item": {"kind": "practice", "knowledge_id": "k-rc1b-gap"},
                    "result": {"outcome": "PASS"}}]})
    rc, rep = run_cli(SRC3, "export-pack", "--domain", DOMAIN, "--out", str(PACK_GAP))
    check("6.1 gap export records seed_missing_on_source + unsupported unit",
          rc == 0 and any(g.get("kind") == "seed_missing_on_source"
                          for g in rep.get("evidence_gaps", []))
          and [u["knowledge_id"] for u in rep.get("unsupported_units", [])] == ["k-rc1b-gap"],
          str({k: rep.get(k) for k in ("evidence_gaps", "unsupported_units")}))
    fresh_home(DST3)
    rc, imp = run_cli(DST3, "import-pack", "--pack", str(PACK_GAP), "--domain", DOMAIN)
    gu = unit_by_id(load_units(DST3, DOMAIN), "k-rc1b-gap")
    check("6.2 gap import downgrades the unit (no unsupported VALIDATED)",
          rc == 0 and gu.get("zone") == "CANDIDATE"
          and gu.get("validation_status") == "UNVERIFIED",
          str(gu)[:300])
    rc, aud = run_cli(DST3, "audit", "--domain", DOMAIN)
    check("6.3 gap-import audit shows exactly the missing-seed problem",
          issue_classes(aud) == {"missing seed record": 2},  # evidence_ids + source_lineage
          str(issue_classes(aud)))

    # ---- Part 2: real jrpg domain end to end ---------------------------
    if SRCJ.exists():
        shutil.rmtree(SRCJ)
    (SRCJ / "runs").mkdir(parents=True)
    shutil.copytree(BASE / "domains" / "jrpg-orchestration", SRCJ / "domains" / "jrpg-orchestration")
    shutil.copytree(BASE / "seeds", SRCJ / "seeds")
    shutil.copytree(BASE / "runs", SRCJ / "runs", dirs_exist_ok=True)
    shutil.copytree(BASE / "adapters", SRCJ / "adapters")
    shutil.copytree(BASE / "blind", SRCJ / "blind")
    rc, rep = run_cli(SRCJ, "export-pack", "--domain", "jrpg-orchestration",
                      "--out", str(PACK_JRPG))
    check("7.1 jrpg full export: 151 units, 26 seeds, 40 passed tests, no gaps",
          rc == 0 and rep.get("unit_count") == 151
          and rep.get("seeds_carried") == 26
          and rep.get("passed_tests_carried") == 40
          and rep.get("evidence_gaps") == [] and rep.get("unsupported_units") == [],
          str({k: rep.get(k) for k in ("unit_count", "seeds_carried", "passed_tests_carried", "evidence_gaps", "unsupported_units")}))
    fresh_home(DSTJ)
    rc, imp = run_cli(DSTJ, "import-pack", "--pack", str(PACK_JRPG),
                      "--domain", "jrpg-imported")
    check("7.2 jrpg full import: 151 units, 0 downgraded",
          rc == 0 and imp.get("target_unit_count") == 151
          and imp.get("downgraded") == [], str(imp)[:300])
    units = load_units(DSTJ, "jrpg-imported")
    check("7.3 imported jrpg: 56 VALIDATED / 6 REVOKED preserved",
          sum(1 for u in units if u.get("zone") == "VALIDATED") == 56
          and sum(1 for u in units if u.get("zone") == "REVOKED") == 6,
          str([(u["knowledge_id"], u["zone"]) for u in units if u.get("zone") in ("VALIDATED", "REVOKED")][:3]))
    rc, aud = run_cli(DSTJ, "audit", "--domain", "jrpg-imported")
    check("7.4 imported jrpg audit: 0 problems (was 126/126 before RC1)",
          rc == 0 and aud.get("summary", {}).get("with_problems") == 0,
          str(aud.get("summary")))
    rc, rt = run_cli(DSTJ, "retest-pack", "--pack", str(PACK_JRPG),
                     "--domain", "jrpg-imported")
    pi = rt.get("package_integrity", {})
    check("7.5 retest-pack: preserved, 56/56 bound tests re-derived",
          rc == 0 and pi.get("preserved") is True
          and pi.get("test_rederivation", {}).get("rederived_ok") == 56
          and pi.get("test_rederivation", {}).get("failed") == [],
          str(pi.get("test_rederivation")))
    check("7.6 retest fresh-model capability stays not_measured",
          rt.get("fresh_model_capability", {}).get("status") == "not_measured",
          str(rt.get("fresh_model_capability", {}).get("status")))

    # ---- Part 3: a freshly exported light pack behaves as a light pack
    # (backward compat). RC1 regen note (2026-12-08, E group): the old R8
    # light pack shipped in release/packages/ was replaced by the
    # 1.1.0-r8 full pack, so this part now exports a light pack from the
    # same copied jrpg domain (SRCJ) instead of reading the shipped file.
    # The property under test is unchanged: a light pack carries no
    # evidence, so every VALIDATED unit is downgraded on import. --------
    rc, rep_light = run_cli(SRCJ, "export-pack", "--domain", "jrpg-orchestration",
                            "--out", str(PACK_JRPG_LIGHT), "--light")
    check("8.0 fresh light export of jrpg ok, 151 units",
          rc == 0 and rep_light.get("unit_count") == 151, str(rep_light)[:200])
    fresh_home(DSTOLD)
    rc, imp = run_cli(DSTOLD, "import-pack",
                      "--pack", str(PACK_JRPG_LIGHT),
                      "--domain", "jrpg-imported")
    check("8.1 light pack imports as light, 56 VALIDATED downgraded",
          rc == 0 and imp.get("package_kind") == "light"
          and len(imp.get("downgraded", [])) == 56, str(imp)[:300])
    rc, aud = run_cli(DSTOLD, "audit", "--domain", "jrpg-imported")
    cls = issue_classes(aud)
    check("8.2 light-pack audit: only the two missing-evidence classes, 0 VALIDATED",
          set(cls) <= {"missing seed record", "test id has no passed step"}
          and aud.get("summary", {}).get("validated") == 0, str(cls))

    # ---- Real domains untouched ----------------------------------------
    for p, h in real_hashes.items():
        check(f"9. real domain untouched: {Path(p).parent.name}/knowledge.jsonl",
              sha256_file(p) == h)

    print()
    if FAILURES:
        print(f"FAILURES ({len(FAILURES)}):")
        for f in FAILURES:
            print(" - " + f)
        sys.exit(1)
    print("ALL RC1-B CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
