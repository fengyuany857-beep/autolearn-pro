#!/usr/bin/env python3
"""RC1 group A regression tests (tests/test_rc1a.py).

Covers all five RC1-A items with real execution (no mocks):
  1. run.sh paths parameterised (static checks + live header evaluation:
     defaults land outside the real tree, overrides honoured, the
     home-overlap guard aborts). The full clean-HOME run.sh execution
     is verified separately (see rc1-work/group-a/REPORT.md); it takes
     ~2.5 minutes and is not part of this fast regression file.
  2. audit tolerates a fresh workspace (no runs/ / contracts/ / seeds/):
     _passed_step_index() and _rebuild_tests_from_steps() return empty
     results, `audit` exits 0 with no traceback.
  3. bin/intent.py --out obeys the workspace boundary: relative paths
     land in the workspace (never cwd), absolute paths are used as
     given, ../ escapes are refused (exit 2, nothing written);
     --workspace flag works.
  4. install dir / adapter dir / data workspace decoupled: adapters
     load from the install tree in a code-less workspace
     (import-pack / knowledge / audit all exit 0), and a workspace
     adapter overrides the install one.
  5. zero cross-workspace contamination: workspace A writes
     seeds/contracts/runs, workspace B and the real tree's state dirs
     show zero new/changed files.
  6. run-loop --workspace (RC1-A follow-up, E group 12:53): the
     executor re-invokes itself only through _child_argv() (explicit
     --workspace passthrough), a full run-loop --workspace in a fresh
     workspace reaches GOAL_COVERED, and the drain guard (RC1-D,
     verified here) aborts to TOOL_BLOCKED after 3 consecutive failing
     step children instead of spinning.

Usage: python3 tests/test_rc1a.py
Exit 0 = all checks pass. Prints a per-check PASS/FAIL list and totals.
Wall time ~4-5 minutes (one full run-loop + one guard run + RC1-GATE first-run init per workspace, ~30s each). Stdlib only.
Cost UNKNOWN (no model calls).
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GROUP_A = ROOT / "rc1-work" / "group-a"
TMP = GROUP_A / "tmp" / "test-rc1a"
PY = sys.executable
REAL_TREE = ROOT
RUN_SH = ROOT / "release" / "examples" / "minimal-run" / "run.sh"
MINIMAL_PACK = ROOT / "release" / "examples" / "minimal-run" / "minimal-demo.kpack.zip"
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


def snapshot(d):
    """{relative path: sha256} for all files under d (missing dir -> {})."""
    d = Path(d)
    out = {}
    if not d.exists():
        return out
    for p in sorted(d.rglob("*")):
        if p.is_file():
            out[str(p.relative_to(d))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def init_ws(ws):
    """RC1-GATE: run `first-run` (answer yes) so the workspace is
    initialized before locked commands run. Real HOME here has every
    required dependency, so nothing is installed; the init only
    records decision=yes after the live requests check. A failure is
    recorded as its own check so the cause is visible instead of
    surfacing as a mysterious downstream return code."""
    ws = Path(ws)
    r = subprocess.run(
        [PY, str(ROOT / "bin" / "autolearn.py"), "--workspace", str(ws),
         "first-run"],
        input="是\n", capture_output=True, text=True, timeout=300,
        env={**os.environ, "AUTOLEARN_BASE": str(ws)})
    ok = r.returncode == 0
    last = (r.stdout.strip().splitlines() or [""])[-1][:160]
    check("gate first-run init " + ws.name, ok,
          "rc=" + str(r.returncode) + " " + last)
    return ok


def _build_minimal_run(ws, contract_id, run_id):
    """Build a 6-step minimal run in workspace ws (real CLI calls).
    Returns True when the run is queued and ready."""
    ws = Path(ws)
    init_ws(ws)
    env_a = {"AUTOLEARN_BASE": str(ws)}
    exe = str(ROOT / "bin" / "autolearn.py")
    r = run([PY, exe, "--workspace", str(ws), "ingest",
             "--seed-id", "seed-minimal-ranges", "--kind", "local",
             "--source", str(SEED_SOURCE)], cwd=str(TMP))
    if r.returncode != 0:
        return False
    r = run([PY, str(ROOT / "bin" / "intent.py"), "generate",
             "--intent", "Learn the playable ranges of the violin and cello "
             "and the spelling of the C major triad, thoroughly",
             "--material", "seeds/seed-minimal-ranges/section.txt",
             "--contract-id", contract_id,
             "--out", f"contracts/{contract_id}.json",
             "--workspace", str(ws)], cwd=str(TMP))
    if r.returncode != 0:
        return False
    cpath = ws / "contracts" / f"{contract_id}.json"
    c = json.loads(cpath.read_text(encoding="utf-8"))
    c["domain_id"] = "jrpg-orchestration"
    c["seed_ids"] = ["seed-minimal-ranges"]
    c["learning_goals"] = [
        {"id": "g-violin-range", "description": "violin range G3 to A7",
         "keywords": ["violin", "G3"], "required_level": "UNDERSTOOD"},
        {"id": "g-cello-range", "description": "cello range C2 to A5",
         "keywords": ["cello", "C2"], "required_level": "UNDERSTOOD"},
        {"id": "g-c-major", "description": "C major triad spelled C, E, G",
         "keywords": ["C major triad"], "required_level": "PRACTICED"},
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
    for f in sorted((ROOT / "release" / "examples" / "minimal-run" / "steps").glob("step-*.json")):
        r = run([PY, exe, "--workspace", str(ws), "enqueue",
                 "--run", run_id, "--item", str(f)], cwd=str(TMP))
        if r.returncode != 0:
            return False
    return True


def main():
    TMP.mkdir(parents=True, exist_ok=True)

    # ---- item 1: run.sh parameterisation -------------------------------
    sh_text = RUN_SH.read_text(encoding="utf-8")
    check("1a run.sh has no hard-coded real-tree home",
          "r8-work/group-d/tmp" not in sh_text
          and 'SRC="$HOME/workspace/autolearn"' not in sh_text
          and "MH=\"$HOME/workspace/autolearn" not in sh_text,
          "no r8-work/group-d/tmp, no $HOME/workspace/autolearn home")
    check("1b run.sh honours AUTOLEARN_SRC / MINIMAL_WORK_ROOT / MINIMAL_MH*",
          all(s in sh_text for s in ("AUTOLEARN_SRC", "MINIMAL_WORK_ROOT",
                                      "MINIMAL_MH", "MINIMAL_MH2", "MINIMAL_MH3")),
          "")
    check("1c run.sh comment no longer claims it writes nothing to the tree",
          "Nothing here writes to the real ~/workspace/autolearn" not in sh_text,
          "")
    r = run(["bash", "-n", str(RUN_SH)])
    check("1d run.sh passes bash -n", r.returncode == 0, r.stderr[-200:])
    # Live header evaluation: source only the header (through the safety
    # guard) with $0 set to run.sh, and inspect the resolved paths.
    lines = sh_text.splitlines()
    guard_done = next(i for i, ln in enumerate(lines)
                      if ln.strip() == "done" and i > 10)
    header = TMP / "run-header.sh"
    header.write_text("\n".join(lines[:guard_done + 1]) + "\n", encoding="utf-8")
    work_root = TMP / "work-root-default"
    # NOTE: the work root must live OUTSIDE the real tree — the run.sh
    # safety guard aborts otherwise (that is the intended behaviour).
    # Use the system temp dir for this probe, not the group-a tmp dir.
    sys_tmp = Path(tempfile.mkdtemp(prefix="rc1a-workroot-"))
    probe = ("source \"$1\"; printf 'SRC=%s\\nMH=%s\\nMH2=%s\\nMH3=%s\\nWORK_ROOT=%s\\n' "
             "\"$SRC\" \"$MH\" \"$MH2\" \"$MH3\" \"$WORK_ROOT\"")
    r = run(["bash", "-c", probe, str(RUN_SH), str(header)],
            env_extra={"TMPDIR": str(sys_tmp)})
    vals = dict(ln.split("=", 1) for ln in r.stdout.strip().splitlines() if "=" in ln)
    check("1e run.sh header defaults resolve outside the real tree",
          r.returncode == 0
          and vals.get("SRC") == str(REAL_TREE)
          and vals.get("WORK_ROOT", "").startswith(str(sys_tmp))
          and not vals.get("WORK_ROOT", "").startswith(str(REAL_TREE))
          and all(vals.get(k, "").startswith(vals.get("WORK_ROOT", "∅"))
                  for k in ("MH", "MH2", "MH3")),
          f"rc={r.returncode} SRC={vals.get('SRC')} WORK_ROOT={vals.get('WORK_ROOT')}")
    custom_root = sys_tmp / "custom-root"
    r = run(["bash", "-c", probe, str(RUN_SH), str(header)],
            env_extra={"MINIMAL_WORK_ROOT": str(custom_root)})
    vals = dict(ln.split("=", 1) for ln in r.stdout.strip().splitlines() if "=" in ln)
    check("1f MINIMAL_WORK_ROOT override honoured",
          r.returncode == 0 and vals.get("MH") == str(custom_root / "minimal-home"),
          f"MH={vals.get('MH')}")
    r = run(["bash", "-c", probe, str(RUN_SH), str(header)],
            env_extra={"MINIMAL_MH": str(REAL_TREE)})
    check("1g home-overlap guard aborts when MH points at the tree",
          r.returncode != 0, f"rc={r.returncode}")

    # ---- item 2: audit tolerates a fresh workspace ----------------------
    fresh = TMP / "fresh-ws"
    r = run([PY, "-c",
             "import sys; sys.path.insert(0, %r); sys.path.insert(0, %r); "
             "import autolearn; print(autolearn._passed_step_index()); "
             "print(autolearn._rebuild_tests_from_steps('x', {'knowledge_id': 'k-none', 'test_ids': []}))"
             % (str(ROOT), str(ROOT / "bin"))],
            env_extra={"AUTOLEARN_BASE": str(fresh)})
    check("2a _passed_step_index / _rebuild_tests_from_steps return empty on missing runs/",
          r.returncode == 0 and r.stdout.strip().endswith("([], ['no passed practice step found for this unit'])")
          and r.stdout.strip().startswith("{}"),
          f"rc={r.returncode} out={r.stdout.strip()[:120]!r} err={r.stderr[-200:]!r}")
    r = run([PY, str(ROOT / "bin" / "autolearn.py"), "audit", "--domain", "jrpg-orchestration"],
            env_extra={"AUTOLEARN_BASE": str(fresh)})
    ok = False
    try:
        rep = json.loads(r.stdout)
        ok = r.returncode == 0 and rep["summary"]["total"] == 0
    except Exception:
        ok = False
    check("2b audit on a fresh workspace exits 0, no traceback, empty report",
          ok and "Traceback" not in r.stderr,
          f"rc={r.returncode} err={r.stderr[-200:]!r}")

    # ---- item 4 (before 3: the code-less workspace it needs) ------------
    codeless = TMP / "codeless-ws"
    init_ws(codeless)
    r = run([PY, str(ROOT / "bin" / "autolearn.py"), "import-pack",
             "--pack", str(MINIMAL_PACK), "--domain", "minimal-demo-imported"],
            env_extra={"AUTOLEARN_BASE": str(codeless)})
    imp_ok = r.returncode == 0 and "Traceback" not in r.stderr
    check("4a import-pack works in a code-less workspace", imp_ok,
          f"rc={r.returncode} err={r.stderr[-200:]!r}")
    r = run([PY, str(ROOT / "bin" / "autolearn.py"), "knowledge",
             "--domain", "minimal-demo-imported"],
            env_extra={"AUTOLEARN_BASE": str(codeless)})
    try:
        k = json.loads(r.stdout)
        know_ok = r.returncode == 0 and k["count"] == 6
    except Exception:
        know_ok = False
    check("4b knowledge works in a code-less workspace (6 units)", know_ok,
          f"rc={r.returncode}")
    r = run([PY, str(ROOT / "bin" / "autolearn.py"), "audit",
             "--domain", "minimal-demo-imported"],
            env_extra={"AUTOLEARN_BASE": str(codeless)})
    try:
        rep = json.loads(r.stdout)
        aud_ok = r.returncode == 0 and rep["summary"]["total"] == 6
    except Exception:
        aud_ok = False
    check("4c audit works in a code-less workspace (no ModuleNotFoundError)",
          aud_ok and "ModuleNotFoundError" not in r.stderr
          and "Traceback" not in r.stderr,
          f"rc={r.returncode} err={r.stderr[-200:]!r}")
    # Adapter precedence: workspace adapter wins; install tree is fallback.
    ov_ws = TMP / "override-ws"
    (ov_ws / "adapters").mkdir(parents=True, exist_ok=True)
    src_ad = (ROOT / "adapters" / "generic_research.py").read_text(encoding="utf-8")
    (ov_ws / "adapters" / "generic_research.py").write_text(
        src_ad + "\n_RC1A_MARKER = 'workspace-override'\n", encoding="utf-8")
    code = ("import sys; sys.path.insert(0, %r); "
            "from core.domain import load_adapter; "
            "m = load_adapter('definitely-unknown-domain'); "
            "print(m.__file__); print(getattr(m, '_RC1A_MARKER', 'none'))" % str(ROOT))
    r = run([PY, "-c", code], env_extra={"AUTOLEARN_BASE": str(ov_ws)})
    check("4d workspace adapter overrides the install one",
          r.returncode == 0 and r.stdout.strip().endswith("workspace-override")
          and str(ov_ws) in r.stdout,
          f"rc={r.returncode} out={r.stdout.strip()!r} err={r.stderr[-200:]!r}")
    r = run([PY, "-c", code], env_extra={"AUTOLEARN_BASE": str(TMP / "no-adapters-ws")})
    check("4e install-tree adapter is the fallback (no workspace adapters)",
          r.returncode == 0 and r.stdout.strip().endswith("none")
          and str(ROOT / "adapters") in r.stdout,
          f"rc={r.returncode} out={r.stdout.strip()!r} err={r.stderr[-200:]!r}")

    # ---- item 3: intent --out workspace boundary ------------------------
    intent_ws = TMP / "intent-ws"
    init_ws(intent_ws)
    intent_cwd = TMP / "intent-cwd"
    intent_cwd.mkdir(parents=True, exist_ok=True)
    r = run([PY, str(ROOT / "bin" / "intent.py"), "generate",
             "--intent", "Learn violin range", "--material", "local file",
             "--contract-id", "RC1A-T1", "--out", "contracts/RC1A-T1.json"],
            env_extra={"AUTOLEARN_BASE": str(intent_ws)}, cwd=str(intent_cwd))
    check("3a relative --out lands in the workspace, not cwd",
          r.returncode == 0
          and (intent_ws / "contracts" / "RC1A-T1.json").exists()
          and not (intent_cwd / "contracts").exists(),
          f"rc={r.returncode}")
    abs_out = intent_cwd / "abs-out.json"
    r = run([PY, str(ROOT / "bin" / "intent.py"), "generate",
             "--intent", "Learn violin range", "--material", "local file",
             "--contract-id", "RC1A-T2", "--out", str(abs_out)],
            env_extra={"AUTOLEARN_BASE": str(intent_ws)}, cwd=str(intent_cwd))
    check("3b absolute --out is used as given",
          r.returncode == 0 and abs_out.exists(), f"rc={r.returncode}")
    r = run([PY, str(ROOT / "bin" / "intent.py"), "generate",
             "--intent", "Learn violin range", "--material", "local file",
             "--contract-id", "RC1A-T3", "--out", "../escape.json"],
            env_extra={"AUTOLEARN_BASE": str(intent_ws)}, cwd=str(intent_cwd))
    check("3c ../ escape refused (exit 2, nothing written)",
          r.returncode == 2
          and not (TMP / "escape.json").exists()
          and not (intent_cwd / "escape.json").exists()
          and not (intent_ws / "escape.json").exists(),
          f"rc={r.returncode} out={r.stdout.strip()[:160]!r}")
    r = run([PY, str(ROOT / "bin" / "intent.py"), "generate",
             "--intent", "Learn violin range", "--material", "local file",
             "--contract-id", "RC1A-T4", "--out", "contracts/RC1A-T4.json",
             "--workspace", str(intent_ws)], cwd=str(intent_cwd))
    check("3d --workspace flag selects the workspace",
          r.returncode == 0 and (intent_ws / "contracts" / "RC1A-T4.json").exists(),
          f"rc={r.returncode} err={r.stderr[-200:]!r}")

    # ---- item 5: zero cross-workspace contamination ---------------------
    import shutil
    ws_a = TMP / "ws-a"
    ws_b = TMP / "ws-b"
    # create-run refuses an existing run dir: start from a clean slate so
    # re-running this file is idempotent.
    shutil.rmtree(ws_a, ignore_errors=True)
    shutil.rmtree(ws_b, ignore_errors=True)
    (ws_b / "seeds").mkdir(parents=True, exist_ok=True)
    (ws_b / "seeds" / "marker.txt").write_text("b-marker", encoding="utf-8")
    before_b = snapshot(ws_b)
    before_real = {d: snapshot(REAL_TREE / d) for d in ("runs", "seeds", "contracts")}
    env_a = {"AUTOLEARN_BASE": str(ws_a)}
    neutral_cwd = str(TMP)
    init_ws(ws_a)
    r = run([PY, str(ROOT / "bin" / "autolearn.py"), "ingest",
             "--seed-id", "rc1a-seed", "--kind", "local", "--source", str(SEED_SOURCE)],
            env_extra=env_a, cwd=neutral_cwd)
    ing_ok = r.returncode == 0
    r = run([PY, str(ROOT / "bin" / "intent.py"), "generate",
             "--intent", "Learn violin range", "--material", "local file",
             "--contract-id", "RC1A-X", "--out", "contracts/RC1A-X.json"],
            env_extra=env_a, cwd=neutral_cwd)
    gen_ok = r.returncode == 0
    r = run([PY, str(ROOT / "bin" / "autolearn.py"), "validate",
             str(ws_a / "contracts" / "RC1A-X.json")],
            env_extra=env_a, cwd=neutral_cwd)
    val_ok = r.returncode == 0
    r = run([PY, str(ROOT / "bin" / "autolearn.py"), "create-run",
             str(ws_a / "contracts" / "RC1A-X.json"), "--run-id", "RC1A-X-r1"],
            env_extra=env_a, cwd=neutral_cwd)
    run_ok = r.returncode == 0
    check("5a workspace A records the writes (seed + contract + run)",
          ing_ok and gen_ok and val_ok and run_ok
          and (ws_a / "seeds" / "rc1a-seed" / "seed.json").exists()
          and (ws_a / "contracts" / "RC1A-X.json").exists()
          and (ws_a / "runs" / "RC1A-X-r1").exists(),
          f"ing={ing_ok} gen={gen_ok} val={val_ok} run={run_ok}")
    after_b = snapshot(ws_b)
    check("5b workspace B: zero new / changed files", after_b == before_b,
          f"diff={sorted(set(after_b) ^ set(before_b))}")
    after_real = {d: snapshot(REAL_TREE / d) for d in ("runs", "seeds", "contracts")}
    # Other RC1 groups run in parallel and may write their own runs into
    # the real tree (e.g. D-group fixtures); the assertion that matters
    # here is that NOTHING from this test leaked: no rc1a/RC1A path.
    full_diff = {d: sorted(set(after_real[d]) ^ set(before_real[d]))
                 for d in before_real if after_real[d] != before_real[d]}
    leaked = [p for d in full_diff for p in full_diff[d]
              if "rc1a" in p.lower()]
    check("5c real tree runs/ seeds/ contracts/: nothing from this test leaked",
          not leaked,
          f"full parallel-run diff={full_diff} leaked={leaked}")

    # ---- item 6: run-loop --workspace propagation + drain guard --------
    import shutil as _shutil
    import time as _time
    exe_text = (ROOT / "bin" / "autolearn.py").read_text(encoding="utf-8")
    bare = [ln for ln in exe_text.splitlines()
            if "sys.executable, __file__" in ln
            and "_child_argv" not in ln
            and '"--workspace"' not in ln]  # the helper's own return line
    check("6a no bare self-spawns left (all go through _child_argv)",
          not bare and "_child_argv" in exe_text,
          f"bare sites: {bare}")
    for site in ("expand", "step", "finalize", "regress", "audit", "grade-live"):
        check(f"6b _child_argv used for {site}",
              f'_child_argv("{site}"' in exe_text, "")
    ws_rl = TMP / "ws-rl"
    _shutil.rmtree(ws_rl, ignore_errors=True)
    built = _build_minimal_run(ws_rl, "RC1A-RL-T", "RC1A-RL-T-r1")
    check("6c run-loop fixture builds in a fresh workspace", built, "")
    t0 = _time.time()
    r = run([PY, str(ROOT / "bin" / "autolearn.py"), "--workspace", str(ws_rl),
             "run-loop", "--run", "RC1A-RL-T-r1", "--max-rounds", "5"],
            timeout=300)
    wall = round(_time.time() - t0, 1)
    rl_ok = False
    try:
        out = json.loads(r.stdout)
        rl_ok = (r.returncode == 0 and out.get("stop_reason") == "GOAL_COVERED"
                 and out.get("steps_this_invocation") == 6
                 and out.get("child_failure_abort") is None)
    except Exception:
        rl_ok = False
    check("6d run-loop --workspace reaches GOAL_COVERED (no spin)",
          rl_ok and wall < 120,
          f"rc={r.returncode} wall={wall}s out={r.stdout.strip()[:200]!r}")
    # Guard: a scratch executor copy whose step child always exits 1.
    sab = TMP / "sabotaged-executor"
    _shutil.rmtree(sab, ignore_errors=True)
    for d in ("bin", "core", "adapters", "blind"):
        _shutil.copytree(ROOT / d, sab / d)
    sab_exe = sab / "bin" / "autolearn.py"
    sab_text = sab_exe.read_text(encoding="utf-8")
    assert sab_text.count("def cmd_step(args):\n") == 1
    sab_exe.write_text(sab_text.replace(
        "def cmd_step(args):\n",
        "def cmd_step(args):\n    return 1  # RC1-A guard test sabotage (scratch copy only)\n", 1),
        encoding="utf-8")
    ws_g = TMP / "ws-guard"
    _shutil.rmtree(ws_g, ignore_errors=True)
    built = _build_minimal_run(ws_g, "RC1A-RL-G", "RC1A-RL-G-r1")
    check("6e guard fixture builds in a fresh workspace", built, "")
    t0 = _time.time()
    r = run([PY, str(sab_exe), "--workspace", str(ws_g),
             "run-loop", "--run", "RC1A-RL-G-r1", "--max-rounds", "5"],
            timeout=120)
    wall = round(_time.time() - t0, 1)
    g_ok = False
    try:
        out = json.loads(r.stdout)
        ab = out.get("child_failure_abort") or {}
        g_ok = (r.returncode == 0 and out.get("stop_reason") == "TOOL_BLOCKED"
                and ab.get("consecutive_failures") == 3
                and ab.get("last_returncode") == 1)
        ck = json.loads((ws_g / "runs" / "RC1A-RL-G-r1" / "checkpoint.json").read_text())
        g_ok = g_ok and ck.get("stop_reason") == "TOOL_BLOCKED" and ck.get("step_index") == 0
        evs = (ws_g / "runs" / "RC1A-RL-G-r1" / "events.jsonl").read_text()
        g_ok = g_ok and evs.count("step_subprocess_failed") == 3
    except Exception as e:
        g_ok = False
    check("6f drain guard aborts to TOOL_BLOCKED after 3 failing children (no spin)",
          g_ok and wall < 60,
          f"rc={r.returncode} wall={wall}s out={r.stdout.strip()[:200]!r}")

    print(f"\n{len(passed)} passed, {len(failed)} failed")
    if failed:
        print("FAILED:", *failed, sep="\n  - ")
        return 1
    print("ALL RC1A TESTS PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
