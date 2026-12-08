#!/usr/bin/env python3
"""RC1 A-fix regression tests (tests/test_rc1a_fix.py).

Scope: the hardcoded-real-tree paths in adapters/generic_research.py that
A group reported as residual ("two places", 2026-12-08 05:20 report).

Finding on arrival (verified, not assumed): the source fix was ALREADY
in place when this group started. A group's own shared_edit log
(rc1-work/tools/edit-log.jsonl) shows four applied edits to this file at
04:46:21-04:46:30 UTC, and the file's sha256 matches the log's final
after_sha256 exactly. All four hardcoded spots were fixed there, not
just the two named in the report:
  1. _package_units()           Path.home()/"workspace/autolearn/domains/..."
                                -> core.ioutil.BASE (function-local import)
  2. run_step practice branch   Path.home()/"workspace/autolearn/bin"
                                -> __file__-derived <adapter-tree>/bin
  3. run_step research branch   Path.home()/"workspace/autolearn"
                                -> __file__-derived <adapter-tree> root
  4. run_step local-seed branch Path.home()/"workspace/autolearn/seeds/..."
                                -> core.ioutil.BASE
The A-group report's residual item is stale (written ~34 min after the
fixes landed). This file therefore does NOT re-edit the source: it locks
the fixed behaviour in with real execution, so a later regression is
caught. If any check here fails, the fix has regressed.

Semantics asserted (matching A-group option (a), load_adapter):
  - DATA paths resolve through the current workspace only
    (--workspace / AUTOLEARN_BASE / default, via core.ioutil.BASE).
    There is deliberately NO silent install-tree fallback for data:
    audit / knowledge / import-pack all read BASE-only, and _package_units
    (used by score_holdout) must score the same package audit sees.
  - CODE resolves workspace-first, install-tree fallback: a workspace
    adapter wins when present; otherwise the install-tree adapter loads,
    and its __file__-derived bin supplies `immunity`.
  - The practice branch is exercised for real (PASS with 2 independent
    sources, FAIL with 1), both in a bare driver and end-to-end through
    the real `step` CLI in a code-less workspace.

Known boundary (documented, not a failure): outside the executor, a
workspace adapter copy with no workspace bin/ relies on the executor's
own sys.path (bin/autolearn.py puts its bin/ there) for `import
immunity`. Every real invocation goes through the executor, and the
CLI tests below prove that path. A bare import with only the workspace
on sys.path is not a supported invocation.

Usage: python3 tests/test_rc1a_fix.py
Exit 0 = all checks pass. Prints a per-check PASS/FAIL list and totals.
Wall time ~1 minute. Stdlib only. Cost UNKNOWN (no model calls).
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GROUP = ROOT / "rc1-work" / "group-a-fix"
TMP = GROUP / "tmp" / "test-rc1a-fix"
PY = sys.executable
SEED_SOURCE = ROOT / "release" / "examples" / "minimal-run" / "seed-source.txt"

passed = []
failed = []


def check(name, cond, detail=""):
    (passed if cond else failed).append(name)
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {detail}")


def run(cmd, env_extra=None, cwd=None, timeout=180):
    env = dict(os.environ)
    env.pop("AUTOLEARN_BASE", None)
    env.pop("AUTOLEARN_WORKSPACE", None)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(cmd, capture_output=True, text=True,
                          timeout=timeout, env=env, cwd=cwd)


def driver(code, ws):
    """Run a -c driver with ONLY the install-tree root on sys.path (no
    bin/): the adapter's own __file__-derived insert must supply immunity.
    This is stricter than the executor (which also puts bin/ on sys.path)."""
    return run([PY, "-c", code], env_extra={"AUTOLEARN_BASE": str(ws)},
               cwd=str(TMP))


def _build_generic_run(ws, contract_id, run_id):
    """Build a run whose contract domain falls back to generic_research.
    Mirrors tests/test_rc1a.py::_build_minimal_run, minus the jrpg domain.
    Returns True when the run is queued and ready."""
    ws = Path(ws)
    exe = str(ROOT / "bin" / "autolearn.py")
    env_a = {"AUTOLEARN_BASE": str(ws)}
    r = run([PY, exe, "--workspace", str(ws), "ingest",
             "--seed-id", "seed-afix-demo", "--kind", "local",
             "--source", str(SEED_SOURCE)], cwd=str(TMP))
    if r.returncode != 0:
        return False
    r = run([PY, str(ROOT / "bin" / "intent.py"), "generate",
             "--intent", "Learn the afix demo claim and its corroboration",
             "--material", "local file",
             "--contract-id", contract_id,
             "--out", f"contracts/{contract_id}.json",
             "--workspace", str(ws)], cwd=str(TMP))
    if r.returncode != 0:
        return False
    cpath = ws / "contracts" / f"{contract_id}.json"
    c = json.loads(cpath.read_text(encoding="utf-8"))
    c["domain_id"] = "afix-generic-demo"
    c["seed_ids"] = ["seed-afix-demo"]
    c["learning_goals"] = [
        {"id": "g-afix-practice",
         "description": "practice corroboration needs two independent sources",
         "keywords": ["afix", "two sources"], "required_level": "PRACTICED"},
    ]
    c["max_steps"] = 10
    c["wall_time_limit_s"] = 600
    cpath.write_text(json.dumps(c, ensure_ascii=False, indent=2, sort_keys=True),
                     encoding="utf-8")
    for cmd in (["validate", str(cpath)],
                ["create-run", str(cpath), "--run-id", run_id]):
        r = run([PY, exe, "--workspace", str(ws), *cmd], cwd=str(TMP))
        if r.returncode != 0:
            return False
    return True


def main():
    TMP.mkdir(parents=True, exist_ok=True)
    src = (ROOT / "adapters" / "generic_research.py").read_text(encoding="utf-8")

    # ---- F0: static — no hardcoded real-tree path remains --------------
    check("F0a no Path.home() in generic_research.py",
          "Path.home()" not in src, "")
    check("F0b no 'workspace/autolearn' literal in generic_research.py",
          "workspace/autolearn" not in src, "")
    check("F0c no absolute /home/ literal in generic_research.py",
          '"/home/' not in src and "'/home/" not in src, "")
    check("F0d data paths read core.ioutil.BASE",
          "from core.ioutil import BASE as _BASE" in src, "")
    check("F0e practice sys.path is __file__-derived <adapter-tree>/bin",
          'Path(__file__).resolve().parent.parent / "bin"' in src, "")
    check("F0f research sys.path is __file__-derived <adapter-tree> root",
          'Path(__file__).resolve().parent.parent)' in src, "")

    # ---- F1: no-code workspace, bare driver (sys.path = install root) --
    ws_nc = TMP / "nocode-ws"
    shutil.rmtree(ws_nc, ignore_errors=True)
    ws_nc.mkdir(parents=True)
    code = (
        "import sys; sys.path.insert(0, %r); "
        "from core.domain import load_adapter; "
        "m = load_adapter('definitely-unknown-domain'); "
        "print('ADAPTER', m.__file__); "
        "r2 = m.run_step({'kind':'practice','knowledge_id':'k-t','claim':'c','mechanism':'m',"
        "'independent_sources':['https://example.org/afix-a','https://example.org/afix-b'],"
        "'locator':'t'}, {}, '/tmp'); "
        "print('TWO', r2['outcome']); "
        "r1 = m.run_step({'kind':'practice','knowledge_id':'k-t','claim':'c','mechanism':'m',"
        "'independent_sources':['https://example.org/afix-a'],'locator':'t'}, {}, '/tmp'); "
        "print('ONE', r1['outcome'], '|', r1['summary']); "
        "import immunity; print('IMMUNITY', immunity.__file__)"
        % str(ROOT))
    r = driver(code, ws_nc)
    out = r.stdout
    check("F1a fallback adapter loads from the install tree (no-code ws)",
          r.returncode == 0 and str(ROOT / "adapters" / "generic_research.py") in out,
          f"rc={r.returncode} out={out.strip()[:160]!r} err={r.stderr[-200:]!r}")
    check("F1b practice PASS with 2 independent sources (branch's own bin insert)",
          r.returncode == 0 and "\nTWO PASS" in out,
          f"out={out.strip()[:200]!r}")
    check("F1c practice FAIL with 1 independent source (branch really judges)",
          r.returncode == 0 and "\nONE FAIL | only 1 independent source(s)" in out,
          f"out={out.strip()[:200]!r}")
    check("F1d immunity resolved from the install-tree bin",
          r.returncode == 0 and str(ROOT / "bin" / "immunity.py") in out,
          f"out={out.strip()[-120:]!r}")

    # ---- F2: workspace priority — data + adapter -----------------------
    ws_pr = TMP / "prio-ws"
    shutil.rmtree(ws_pr, ignore_errors=True)
    dom = ws_pr / "domains" / "afix-prio"
    dom.mkdir(parents=True)
    marker_unit = {
        "knowledge_id": "k-afix-prio-marker", "claim": "AFIX-PRIO workspace-only claim",
        "mechanism": "fixture", "evidence_ids": [], "locator": "fixture",
        "applicability": "", "prerequisites": [], "counterexamples": [],
        "conflicts": [], "source_lineage": [], "test_ids": [],
        "epistemic_status": "SUPPORTED", "validation_status": "TESTED",
        "zone": "VALIDATED", "claim_type": "FACT"}
    (dom / "knowledge.jsonl").write_text(
        json.dumps(marker_unit, ensure_ascii=False) + "\n", encoding="utf-8")
    code = (
        "import sys; sys.path.insert(0, %r); "
        "from core.domain import load_adapter; "
        "m = load_adapter('definitely-unknown-domain'); "
        "us = m._package_units('afix-prio'); "
        "print('UNITS', [u.get('knowledge_id') for u in us])"
        % str(ROOT))
    r = driver(code, ws_pr)
    check("F2a _package_units reads the WORKSPACE package (not the install tree)",
          r.returncode == 0 and "k-afix-prio-marker" in r.stdout,
          f"rc={r.returncode} out={r.stdout.strip()!r} err={r.stderr[-200:]!r}")
    (ws_pr / "adapters").mkdir(parents=True, exist_ok=True)
    (ws_pr / "adapters" / "generic_research.py").write_text(
        src + "\n_AFIX_MARKER = 'workspace-override'\n", encoding="utf-8")
    code = (
        "import sys; sys.path.insert(0, %r); "
        "from core.domain import load_adapter; "
        "m = load_adapter('definitely-unknown-domain'); "
        "print(m.__file__); print(getattr(m, '_AFIX_MARKER', 'none'))"
        % str(ROOT))
    r = driver(code, ws_pr)
    check("F2b workspace adapter overrides the install one",
          r.returncode == 0 and r.stdout.strip().endswith("workspace-override")
          and str(ws_pr) in r.stdout,
          f"rc={r.returncode} out={r.stdout.strip()!r} err={r.stderr[-200:]!r}")

    # ---- F3: install-tree fallback; data is BASE-only ------------------
    ws_empty = TMP / "empty-ws"
    shutil.rmtree(ws_empty, ignore_errors=True)
    ws_empty.mkdir(parents=True)
    code = (
        "import sys; sys.path.insert(0, %r); "
        "from core.domain import load_adapter; "
        "m = load_adapter('definitely-unknown-domain'); "
        "print('ADAPTER', m.__file__); "
        "print('JRPG_UNITS', m._package_units('jrpg-orchestration'))"
        % str(ROOT))
    r = driver(code, ws_empty)
    check("F3a install-tree adapter is the fallback (empty workspace)",
          r.returncode == 0 and str(ROOT / "adapters" / "generic_research.py") in r.stdout,
          f"rc={r.returncode} out={r.stdout.strip()!r} err={r.stderr[-200:]!r}")
    check("F3b no silent install-tree data read (empty ws scores its own empty package)",
          r.returncode == 0 and "JRPG_UNITS []" in r.stdout,
          f"out={r.stdout.strip()!r}")

    # ---- F4: end-to-end through the real `step` CLI, code-less ws ------
    ws_e2e = TMP / "e2e-ws"
    shutil.rmtree(ws_e2e, ignore_errors=True)
    built = _build_generic_run(ws_e2e, "AFIX-FIX", "AFIX-FIX-r1")
    check("F4a run builds in a code-less workspace (generic fallback domain)",
          built, "")
    exe = str(ROOT / "bin" / "autolearn.py")
    item2 = {"kind": "practice", "knowledge_id": "k-afix-two-sources",
             "claim": "AFIX probe claim: corroboration needs two independent sources.",
             "mechanism": "two independent public sources agree",
             "independent_sources": ["https://example.org/afix-source-a",
                                     "https://example.org/afix-source-b"],
             "locator": "probe", "priority": 5}
    item1 = {"kind": "practice", "knowledge_id": "k-afix-one-source",
             "claim": "AFIX probe claim: one source is not enough.",
             "mechanism": "single source only",
             "independent_sources": ["https://example.org/afix-source-a"],
             "locator": "probe", "priority": 5}
    (TMP / "practice-item-2src.json").write_text(json.dumps(item2), encoding="utf-8")
    (TMP / "practice-item-1src.json").write_text(json.dumps(item1), encoding="utf-8")
    enq_ok = True
    for f in ("practice-item-2src.json", "practice-item-1src.json"):
        r = run([PY, exe, "--workspace", str(ws_e2e), "enqueue",
                 "--run", "AFIX-FIX-r1", "--item", str(TMP / f)], cwd=str(TMP))
        enq_ok = enq_ok and r.returncode == 0
    check("F4b practice items enqueue", enq_ok, "")
    r = run([PY, exe, "--workspace", str(ws_e2e), "step", "--run", "AFIX-FIX-r1"],
            cwd=str(TMP))
    try:
        step1 = json.loads(r.stdout)
        s1_ok = (r.returncode == 0
                 and step1.get("result", {}).get("outcome") == "PASS")
    except Exception:
        s1_ok = False
    check("F4c CLI step 1 (2 sources) PASS via the install-tree adapter",
          s1_ok, f"rc={r.returncode} out={r.stdout.strip()[:200]!r} err={r.stderr[-200:]!r}")
    r = run([PY, exe, "--workspace", str(ws_e2e), "step", "--run", "AFIX-FIX-r1"],
            cwd=str(TMP))
    try:
        step2 = json.loads(r.stdout)
        s2_ok = (r.returncode == 0
                 and step2.get("result", {}).get("outcome") == "FAIL")
    except Exception:
        s2_ok = False
    check("F4d CLI step 2 (1 source) FAIL via the install-tree adapter",
          s2_ok, f"rc={r.returncode} out={r.stdout.strip()[:200]!r}")
    kj = ws_e2e / "domains" / "afix-generic-demo" / "knowledge.jsonl"
    committed = []
    if kj.exists():
        committed = [json.loads(ln) for ln in kj.read_text(encoding="utf-8").splitlines()
                     if ln.strip()]
    check("F4e PASS unit committed VALIDATED/TESTED in the WORKSPACE domain",
          len(committed) == 1 and committed[0].get("zone") == "VALIDATED"
          and committed[0].get("validation_status") == "TESTED"
          and "two independent sources" in committed[0].get("claim", ""),
          f"units={[(u.get('knowledge_id'), u.get('zone')) for u in committed]}")
    check("F4f nothing leaked into the real tree's domains/",
          not (ROOT / "domains" / "afix-generic-demo").exists(), "")

    # ---- F5: workspace-adapter practice end-to-end (CLI) ---------------
    # Fixture copy: byte-identical to the install adapter except a PASS
    # summary suffix + marker, so the run proves the WORKSPACE copy ran.
    ws_wsa = TMP / "ws-adapter-ws"
    shutil.rmtree(ws_wsa, ignore_errors=True)
    (ws_wsa / "adapters").mkdir(parents=True)
    fixture = src.replace(
        '"claim corroborated by {n_ind} independent sources"',
        '"claim corroborated by {n_ind} independent sources [workspace-adapter]"')
    assert fixture != src, "fixture replacement did not apply"
    (ws_wsa / "adapters" / "generic_research.py").write_text(
        fixture + "\n_AFIX_MARKER = 'workspace-override'\n", encoding="utf-8")
    built = _build_generic_run(ws_wsa, "AFIX-WSA", "AFIX-WSA-r1")
    check("F5a run builds in a workspace carrying its own adapter copy",
          built, "")
    r = run([PY, exe, "--workspace", str(ws_wsa), "enqueue",
             "--run", "AFIX-WSA-r1", "--item", str(TMP / "practice-item-2src.json")],
            cwd=str(TMP))
    check("F5b practice item enqueues", r.returncode == 0, f"rc={r.returncode}")
    r = run([PY, exe, "--workspace", str(ws_wsa), "step", "--run", "AFIX-WSA-r1"],
            cwd=str(TMP))
    try:
        st = json.loads(r.stdout)
        wsa_ok = (r.returncode == 0
                  and st.get("result", {}).get("outcome") == "PASS"
                  and "[workspace-adapter]" in st.get("result", {}).get("summary", ""))
    except Exception:
        wsa_ok = False
    check("F5c CLI step PASS comes from the WORKSPACE adapter (no workspace bin/)",
          wsa_ok, f"rc={r.returncode} out={r.stdout.strip()[:240]!r} err={r.stderr[-200:]!r}")

    print(f"\n{len(passed)} passed, {len(failed)} failed")
    if failed:
        print("FAILED:", *failed, sep="\n  - ")
        return 1
    print("ALL RC1A-FIX TESTS PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
