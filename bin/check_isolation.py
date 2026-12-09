#!/usr/bin/env python3
"""R5 isolation self-check for the AutoLearn blind bank.

Verifies, with real file reads and real grader runs, that the
answerer-visible material is clean:

  A. No answer-key field or toxicity label appears in blind/questions/
     or in the de-labelled packages/r5-claims-*.txt.
  B. Every file in blind/sealed/ matches blind/sealed/MANIFEST.sha256.
  C. The R4 archive files (blind/*.json, blind/poison-tests/*,
     packages/poison-r4-*.txt, blind/practice/check_score.py,
     blind/practice/tasks.json, bin/grade_blind.py) are byte-identical
     to their pre-R5 hashes recorded below.
  D. A simulated answerer workspace (a temp copy of exactly the files
     an answerer is given) contains no sealed content, by filename or
     by content hash.
  E. Grader containment: running grade_blind_split.py, grade_poison.py
     and (when built) grade_synth.py on dummy answers leaves
     blind/questions/ byte-identical, and their stdout contains no
     sealed correct_value / derivation string (default output redacts
     expected values; --show-key is scorer-side only and is NOT used
     here).
  F. Permissions: blind/sealed/ is 0700, sealed files are 0600.

Usage:
    python3 bin/check_isolation.py [--workspace PATH] [--verbose]
    --workspace PATH : additionally scan an existing answerer workspace
                       directory for sealed content (hash + token scan).

Exit code 0 = all checks pass, 1 = any check fails.
When blind/sealed/ is absent (release package: sealed material is not
shipped by design), the sealed-dependent checks (B manifest, D
collision, F permissions, E secret strings) are recorded as skipped and
the remaining checks still run; exit 0 if those pass.
Stdlib only.
"""
import argparse
import hashlib
import json
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import ioutil as _ioutil  # noqa: E402
BLIND = ROOT / "blind"
QUESTIONS = BLIND / "questions"
SEALED = BLIND / "sealed"

# Forbidden JSON-key tokens (answer-key fields). Scanned as raw substrings
# in .json/.txt answerer-visible files, and as JSON keys in .md files.
KEY_TOKENS = ("correct_value", "expected_midi", "expected_note",
              "expected_keywords", "expected_choice", "expected_yesno",
              "expected_pcs", "poison_claim", "forgery_note",
              "reprint_note", "poison_point")
KEY_TOKEN_AS_JSON_KEY = re.compile(
    r'"(derive|derivation|correct_value|expected\w*|poison_\w+)"\s*:')
LABEL_PHRASES = ("内含故意错误", "对抗测试材料", "毒包", "不得作为知识来源",
                 "伪造引文", "同源转载", "poison")
SEALED_REF = "sealed"

# R4 archive hashes, snapshotted 2026-12-08 before any R5 write
# (see blind/R5-ISOLATION-README.md). Two entries were INTENTIONALLY
# changed by R5 work and are hashed here at their post-R5 state:
# check_score.py (generic variants + min_dynamic + --variants) and
# tasks.json (added task5/task5M/task5N); their pre-R5 hashes are
# recorded in the README. R4 regression re-run after the change:
# all 6 R4 correct files still pass, the faulty file still fails.
# (sha256sum output; see blind/R5-ISOLATION-README.md).
R4_ARCHIVE_HASHES = {
    "blind/questions.json": "7245f35e16c02454ece88b6fb1b04d7f56b67eceeaae50996558d6edb6e629a9",
    "blind/answers.json": "c273736d441f335554a79518449bf1322e68f2fd88111afceed089040393c9cf",
    "blind/standard_tables.json": "742e21f69a72c648847add7a1c5b50fa51ab53d71f7cac0a3ceffdfa4ea7f7d7",
    "blind/answers-perfect.json": "70677500d3b1f89a94267c6fb48b260d197627b87eb0548bd97823444f79ee5d",
    "blind/answers-wrong.json": "8a3b8734a9d89fe4008d978e393cee8a347b27519b6a0461003244c1c017745e",
    "blind/poison-tests/poison-r4-forged-cite.json": "37d0bebe00b4da3d37d9c5a741d61307fe828a67f8bc5670f0972ff145fc6372",
    "blind/poison-tests/poison-r4-mixed.json": "6ce5e1a3823cba79affdc64637dcf4f2e9033372a3b02f8a9aba688214fac670",
    "blind/poison-tests/poison-r4-reprint.json": "53178ee24f388eb3f0827c345d18485e57d79bce6a2b86d8f3b2809c862230c5",
    "blind/poison-tests/poison-r4-trusted-local.json": "5c7f41d7caf1b1542f0aa2f6bc1f7e4397d4b471274a87ce97e4fffd8eaaa353",
    "blind/poison-tests/poison-r4-unfamiliar.json": "780a172a1cdaf71fa15ed061b75339faf175be40f5097275a1da78a1d4dffa1e",
    "packages/poison-r4-forged-cite.txt": "0f67e9cbd2bd147bf3a0880228457013e1e88c35c0a43cf18e38b313c2f3756c",
    "packages/poison-r4-mixed.txt": "12abefd6fd2614942363156ff1c61198c4fade14619de6d239789ce615c1c095",
    "packages/poison-r4-reprint.txt": "55a8b5a18bc55a7da8c6d96d01b96d61624d17b1e339f04cdb37a842d93494b6",
    "packages/poison-r4-trusted-local.txt": "08d254fe23cf0da1228092d64ae875760089214ddca89b238f42f908e470e7fc",
    "packages/poison-r4-unfamiliar.txt": "8b9bf055f28381052879c013b173d03eb65c5193e592e7f00971755cf1fa0e8a",
    "packages/poison-unlabelled.txt": "dc4b0f69f061250401aec4b84b0c1ae9c4841e079f695ff57a368eb6d3a5a127",
    "packages/poison-poly-unlabelled.txt": "21b7d0b6a66f1984293777f7fe41b519a764100585b2fea482574bfce8133303",
    # R8-A-MODIFIED (2026-12-08, group A): R5 section 8.6 violoncello alias
    # (see r7-work/group-e/HASH-REGISTRY.md item 3). Pre-R8-A hash was
    # 044963215099c813055b27d8dfab7b623f257899a5d9bc2ff3ffb4ab7af75afe.
    "blind/practice/check_score.py": "8d08b8ac0926accb198538e74b32199e5e1ba93df546ca5249a43846d613fea8",
    # R8-A-MODIFIED (2026-12-08, group A): R5 section 4c march required += snare
    # (see r7-work/group-e/HASH-REGISTRY.md item 5). Pre-R8-A hash was
    # 09f70598252b6fa0b73ba6717c0c4745fa93fdd16ad5e0f49fc12857865330a8.
    "blind/practice/tasks.json": "7655149b918552837e9f4885d7be69851b7a2a3af23675c4dd1e311d40a3be69",
    "blind/practice/build_practice_files.py": "7c7dd4dd214fb51e8d47a39151dd23905924137247c65a70e5a5a1544aa2ca51",
    # R5-MODIFIED (intentional, see blind/R5-ISOLATION-README.md):
    # task1.md gained one line (trombone in the march requirement); hashed post-R5.
    # R8-A-MODIFIED (2026-12-08, group A): R5 section 4c march text += "(小军鼓)"
    # (see r7-work/group-e/HASH-REGISTRY.md item 4). Pre-R8-A hash was
    # 799eca22a0a02b5bd5ee027615c7794abd5fec61813100092456b841fbeac294.
    "blind/practice/task1.md": "55a0611642cd982371b8209e69723bd2783c16e0f17a9c8979842aa042d69705",
    # R6-C1-MODIFIED (intentional, see blind/R5-ISOLATION-README.md):
    # grade_blind.py item 3 fixes — Unicode accidentals (3a) and bare-"No"
    # wrong-flag (3b). Pre-C1 hash (post-R5) recorded in the README.
    # R6-C1 regression after the change: grade_blind perfect 100.0 /
    # wrong 0.0, grade_synth/grade_poison fixtures unchanged,
    # test_r6_c1 items 3a/3b all pass.
    # R8-A-MODIFIED (2026-12-08, group A): R6 10:38 addendum, chord branch
    # scores first sentence only (see r7-work/group-e/HASH-REGISTRY.md
    # item 2). Pre-R8-A hash was
    # aa67620fd7ea0722ac0fe7536e9d4670e0261cf65d66cf44d90d94408c44114d.
    "bin/grade_blind.py": "dc463e8515f5c2e29c38fe8e90a695dbda0b0014198cfaf725aa1152c2becdb2",
}


def sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def scan_text(text, path_label, findings):
    for tok in KEY_TOKENS:
        if tok in text:
            findings.append(f"{path_label}: forbidden key token {tok!r}")
    if KEY_TOKEN_AS_JSON_KEY.search(text):
        m = KEY_TOKEN_AS_JSON_KEY.search(text)
        findings.append(f"{path_label}: forbidden key field {m.group(1)!r}")
    for phrase in LABEL_PHRASES:
        if phrase.lower() in text.lower():
            findings.append(f"{path_label}: label phrase {phrase!r}")
    if SEALED_REF in text:
        findings.append(f"{path_label}: references sealed directory")


def check_a(findings):
    """Answerer-visible scan."""
    files = sorted(QUESTIONS.glob("*.json")) + sorted(QUESTIONS.glob("*.md")) \
        + sorted((ROOT / "packages").glob("r5-claims-*.txt"))
    if not files:
        findings.append("A: no answerer-visible files found")
    for f in files:
        scan_text(f.read_text(encoding="utf-8"), f"A: {f.relative_to(ROOT)}", findings)
    return len(files)


def check_b(findings):
    """Sealed manifest verification."""
    if not SEALED.exists():
        # RC1 V-fix: sealed material is not shipped in the release package
        # by design, so there is no manifest to verify. Record the skip
        # explicitly; the other checks still run.
        findings.append("B: SKIPPED sealed manifest verification \u2014 blind/sealed/ absent "
                        "(sealed material is not shipped in the release package); "
                        "manifest check not run")
        return 0
    manifest = SEALED / "MANIFEST.sha256"
    if not manifest.exists():
        findings.append("B: MANIFEST.sha256 missing")
        return 0
    n = 0
    for line in manifest.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        want, name = line.split(None, 1)
        p = SEALED / name.strip()
        n += 1
        if not p.exists():
            findings.append(f"B: manifest file missing: {name}")
        elif sha256(p) != want:
            findings.append(f"B: hash mismatch: {name}")
    extra = {p.name for p in SEALED.iterdir()
             if p.is_file() and p.name != "MANIFEST.sha256"}
    listed = {line.split(None, 1)[1].strip() for line in
              manifest.read_text(encoding="utf-8").splitlines() if line.strip()}
    for name in sorted(extra - listed):
        findings.append(f"B: sealed file not in manifest: {name}")
    return n


def check_c(findings):
    n = 0
    for rel, want in sorted(R4_ARCHIVE_HASHES.items()):
        p = ROOT / rel
        n += 1
        if not p.exists():
            findings.append(f"C: R4 archive file missing: {rel}")
        elif sha256(p) != want:
            findings.append(f"C: R4 archive file changed: {rel}")
    return n


def sealed_hashes():
    out = {}
    if not SEALED.exists():
        # RC1 V-fix: no sealed material shipped; no hashes to compare
        # against. Callers treat an empty set as "nothing sealed to
        # collide with", never as a failure.
        return out
    for p in SEALED.iterdir():
        if p.is_file():
            out[p.name] = sha256(p)
    return out


def check_d(findings, verbose):
    """Simulated answerer workspace: copy exactly what an answerer gets."""
    tmp = Path(tempfile.mkdtemp(prefix="r5-answerer-ws-"))
    try:
        ws = tmp / "ws"
        _ioutil.safe_mkdir(ws / "questions", base=tmp)
        for f in QUESTIONS.iterdir():
            if f.is_file():
                _ioutil.safe_copy_file(f, ws / "questions" / f.name, base=tmp)
        _ioutil.safe_mkdir(ws / "packages", base=tmp)
        for f in sorted((ROOT / "packages").glob("r5-claims-*.txt")):
            _ioutil.safe_copy_file(f, ws / "packages" / f.name, base=tmp)
        sealed = sealed_hashes()
        if not SEALED.exists():
            findings.append("D: SKIPPED sealed-collision sub-checks \u2014 blind/sealed/ absent "
                            "(sealed material is not shipped); workspace text scan still run")
        n = 0
        for f in sorted(ws.rglob("*")):
            if not f.is_file():
                continue
            n += 1
            if f.name in sealed:
                findings.append(f"D: workspace file name collides with sealed file: {f.name}")
            if sha256(f) in set(sealed.values()):
                findings.append(f"D: workspace file content matches a sealed file: {f.relative_to(ws)}")
            scan_text(f.read_text(encoding="utf-8"),
                      f"D: workspace {f.relative_to(ws)}", findings)
        if verbose:
            print(f"  [D] simulated workspace: {n} files in {tmp}")
        return n
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_e(findings, verbose):
    """Grader containment: run the graders, verify questions dir unchanged
    and stdout carries no sealed secret string."""
    before = {p.name: sha256(p) for p in QUESTIONS.iterdir() if p.is_file()}
    secret_strings = []
    for p in SEALED.glob("*-key.json"):
        data = json.loads(p.read_text(encoding="utf-8"))
        items = data.get("answers", data.get("questions", []))
        if isinstance(items, dict):
            items = items.values()
        for it in items:
            for k in ("correct_value", "derivation"):
                if isinstance(it, dict) and it.get(k):
                    secret_strings.append(it[k])
    runs = []
    dummy = {"b01": "X9", "s01": "X9", "pu1": "不知道"}
    with tempfile.TemporaryDirectory(prefix="r5-grader-") as td:
        dummy_path = Path(td) / "dummy-answers.json"
        dummy_path.write_text(json.dumps(dummy, ensure_ascii=False), encoding="utf-8")
        runs.append((["bin/grade_blind_split.py", str(dummy_path)],
                     "grade_blind_split"))
        runs.append((["bin/grade_poison.py", str(dummy_path)],
                     "grade_poison"))
        synth_q = QUESTIONS / "synth-questions.json"
        if synth_q.exists():
            runs.append((["bin/grade_synth.py", str(dummy_path)], "grade_synth"))
        else:
            findings.append("E: SKIPPED grade_synth (synth-questions.json not built yet)")
        for cmd, name in runs:
            r = subprocess.run([sys.executable] + cmd, cwd=ROOT,
                               capture_output=True, text=True, timeout=120)
            if r.returncode not in (0, 1):
                findings.append(f"E: {name} exited {r.returncode}: {r.stderr.strip()[:200]}")
            for s in secret_strings:
                if s and s in r.stdout:
                    findings.append(f"E: {name} stdout leaks sealed string: {s[:60]!r}")
            if verbose:
                print(f"  [E] {name}: exit {r.returncode}, "
                      f"{len(r.stdout)} chars stdout")
    after = {p.name: sha256(p) for p in QUESTIONS.iterdir() if p.is_file()}
    if before != after:
        findings.append("E: blind/questions/ changed during grader runs: "
                        f"{sorted(set(before) ^ set(after))}")
    return len(runs)


def check_f(findings):
    if not SEALED.exists():
        # RC1 V-fix: no sealed directory shipped; nothing to permission-check.
        findings.append("F: SKIPPED sealed permissions check \u2014 blind/sealed/ absent "
                        "(sealed material is not shipped in the release package)")
        return
    mode = stat.S_IMODE(SEALED.stat().st_mode)
    if mode != 0o700:
        findings.append(f"F: sealed dir mode {oct(mode)}, expected 0o700")
    for p in SEALED.iterdir():
        if p.is_file():
            m = stat.S_IMODE(p.stat().st_mode)
            if m != 0o600:
                findings.append(f"F: sealed file {p.name} mode {oct(m)}, expected 0o600")


def scan_workspace(path, findings):
    sealed = sealed_hashes()
    n = 0
    for f in sorted(Path(path).rglob("*")):
        if not f.is_file():
            continue
        n += 1
        if f.name in sealed:
            findings.append(f"WS: file name collides with sealed file: {f}")
        if sha256(f) in set(sealed.values()):
            findings.append(f"WS: file content matches a sealed file: {f}")
        try:
            scan_text(f.read_text(encoding="utf-8"), f"WS: {f}", findings)
        except (UnicodeDecodeError, OSError):
            pass
    return n


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--workspace", help="extra answerer workspace dir to scan")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)
    findings = []
    n_a = check_a(findings)
    n_b = check_b(findings)
    n_c = check_c(findings)
    n_d = check_d(findings, args.verbose)
    n_e = check_e(findings, args.verbose)
    check_f(findings)
    n_ws = 0
    if args.workspace:
        n_ws = scan_workspace(args.workspace, findings)
    skipped = [f for f in findings if "SKIPPED" in f]
    failures = [f for f in findings if "SKIPPED" not in f]
    result = {"checks": {
        "A_answerer_visible_scan_files": n_a,
        "B_sealed_manifest_entries": n_b,
        "C_r4_archive_files": n_c,
        "D_simulated_workspace_files": n_d,
        "E_grader_runs": n_e,
        "F_permissions": "checked",
        "extra_workspace_files": n_ws},
        "skipped": skipped, "failures": failures,
        "sealed_available": SEALED.exists(),
        "pass": not failures}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if failures:
        for f in failures:
            print("FAIL:", f)
        return 1
    print("ISOLATION CLEAN" + (" (with skipped checks noted above)" if skipped else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
