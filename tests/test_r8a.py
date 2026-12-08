#!/usr/bin/env python3
"""R8 group A regression tests (tests/test_r8a.py).

Covers all four R8-A items with real execution (no mocks):
  1. BASE configurable (env var / --workspace / set_base), default unchanged,
     workspaces A/B isolated (delegates to tools/verify_workspace.py).
  2. check_isolation passes after the R8-A registry update.
  3. Shared-file flow: old-flow interference reproduced, new flow blocks
     one writer + retry succeeds + rollback works (delegates to
     tools/repro_parallel.py), and the edit log shows the R8-A edits.
  4. grade_d accepts hyphenated AND unhyphenated P3 filenames; grade_blind
     fixtures 100.0/0.0; check_score march passes, wrong variant fails.

Usage: python3 tests/test_r8a.py
Exit 0 = all checks pass. Prints a per-check PASS/FAIL list and totals.
Wall time ~1 minute (dominated by two probe calls in verify_workspace).
Stdlib only. Cost UNKNOWN (no model calls).
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GROUP_A = ROOT / "r8-work" / "group-a"
TMP = GROUP_A / "tmp"
PY = sys.executable

passed = []
failed = []


def check(name, cond, detail=""):
    (passed if cond else failed).append(name)
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {detail}")


def run(cmd, env_extra=None, timeout=180):
    env = dict(os.environ)
    env.pop("AUTOLEARN_BASE", None)
    env.pop("AUTOLEARN_WORKSPACE", None)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)


def main():
    sys.path.insert(0, str(ROOT))

    # ---- item 1: BASE configuration -------------------------------------
    r = run([PY, "-c", "import sys; sys.path.insert(0, %r); from core.ioutil import BASE; print(BASE)" % str(ROOT)])
    check("1a default BASE unchanged", r.stdout.strip() == "/home/hatch/workspace/autolearn", r.stdout.strip())
    r = run([PY, "-c", "import sys; sys.path.insert(0, %r); from core.ioutil import BASE; print(BASE)" % str(ROOT)],
            env_extra={"AUTOLEARN_BASE": str(TMP / "ws-a")})
    check("1b AUTOLEARN_BASE redirects BASE", r.stdout.strip() == str(TMP / "ws-a"), r.stdout.strip())
    import core.ioutil as ioutil
    old = ioutil.BASE
    new = ioutil.set_base(TMP / "ws-b")
    check("1c set_base rebinds ioutil constants",
          new == (TMP / "ws-b").resolve() and ioutil.RUNS == new / "runs"
          and ioutil.SEEDS == new / "seeds", str(new))
    ioutil.set_base(old)
    check("1d set_base restores default", str(ioutil.BASE) == "/home/hatch/workspace/autolearn", str(ioutil.BASE))
    r = run([PY, str(ROOT / "bin" / "autolearn.py"), "--help"])
    check("1e --workspace flag exists", "--workspace" in r.stdout, "")
    r = run([PY, str(GROUP_A / "tools" / "verify_workspace.py")], timeout=300)
    try:
        v = json.loads((TMP / "verify-workspace-result.json").read_text())
        check("1f workspace isolation end-to-end (A writes, B zero-change, live canonical unchanged)",
              v["overall"] == "PASS" and not v["b_diff"] and not v["live_diff"],
              f"overall={v['overall']} b_diff={v['b_diff']} live_diff={v['live_diff']}")
    except Exception as e:
        check("1f workspace isolation end-to-end", False, f"verify script rc={r.returncode}: {e}; {r.stdout[-300:]}")

    # ---- item 2: isolation registry --------------------------------------
    r = run([PY, str(ROOT / "bin" / "check_isolation.py")])
    try:
        # check_isolation prints one JSON object followed by a plain-text
        # "ISOLATION CLEAN" / "FAIL: ..." line; decode only the JSON part.
        dec = json.JSONDecoder()
        rep, _ = dec.raw_decode(r.stdout[r.stdout.index("{"):])
        check("2a check_isolation passes (0 failures)", rep["pass"] is True and rep["failures"] == [],
              f"failures={rep['failures']}")
    except Exception as e:
        check("2a check_isolation passes (0 failures)", False, f"rc={r.returncode}: {e}; {r.stdout[-300:]}")
    check("2b MANIFEST mode restored to 0600",
          (ROOT / "blind" / "sealed" / "MANIFEST.sha256").stat().st_mode & 0o777 == 0o600, "")
    for f, want in (("blind/sealed/synth-answers.json", "2a73ce003c0f81bc68381c1156b81e9c200e6e25a3d0172d4b8f93a723b6f6d3"),
                    ("bin/grade_blind.py", "dc463e8515f5c2e29c38fe8e90a695dbda0b0014198cfaf725aa1152c2becdb2"),
                    ("blind/practice/check_score.py", "8d08b8ac0926accb198538e74b32199e5e1ba93df546ca5249a43846d613fea8"),
                    ("blind/practice/task1.md", "55a0611642cd982371b8209e69723bd2783c16e0f17a9c8979842aa042d69705"),
                    ("blind/practice/tasks.json", "7655149b918552837e9f4885d7be69851b7a2a3af23675c4dd1e311d40a3be69")):
        import hashlib
        got = hashlib.sha256((ROOT / f).read_bytes()).hexdigest()
        check(f"2c registry hash current: {f}", got == want, got[:12])

    # ---- item 3: shared-file flow ----------------------------------------
    r = run([PY, str(GROUP_A / "tools" / "repro_parallel.py")], timeout=180)
    try:
        rp = json.loads((TMP / "repro-parallel-result.json").read_text())
        check("3a old flow interference reproduced", rp["old_flow"]["verdict"] == "INTERFERENCE REPRODUCED", "")
        check("3b new flow holds (one applied, one blocked, retry applies)",
              rp["new_flow"]["verdict"] == "NEW FLOW HOLDS", "")
        check("3c rollback on failed test works", rp["rollback"]["verdict"] == "ROLLBACK WORKS", "")
        check("3d repro overall PASS", rp["overall"] == "PASS", "")
    except Exception as e:
        check("3a-d repro_parallel", False, f"rc={r.returncode}: {e}; {r.stdout[-300:]}")
    log = (GROUP_A / "tools" / "edit-log.jsonl").read_text(encoding="utf-8")
    for f in ("core/ioutil.py", "core/intent.py", "bin/autolearn.py",
              "blind/sealed/MANIFEST.sha256", "bin/check_isolation.py",
              "r7-work/group-d/app/grade_d.py"):
        check(f"3e edit log records shared edit: {f}",
              any(json.loads(l).get("rel") == f and json.loads(l).get("outcome") == "APPLIED"
                  for l in log.splitlines() if l.strip()), "")

    # ---- item 4: naming + grader contracts -------------------------------
    import shutil
    for g in ("A", "B", "C"):
        r = run([PY, str(ROOT / "r7-work" / "group-d" / "app" / "grade_d.py"),
                 str(ROOT / "r7-work" / "group-d" / "app" / "answers" / g)])
        d = json.loads(r.stdout)
        check(f"4a grade_d group {g} sees hyphenated P3, both pass",
              sorted(d["mechanical"]["p3"]) == ["d-p3-a-spec.json", "d-p3-b-spec.json"]
              and d["mechanical"]["p3_both_pass"] is True, "")
    uh = TMP / "grade-d-unhyph"
    if uh.exists():
        shutil.rmtree(uh)
    uh.mkdir(parents=True)
    src = ROOT / "r7-work" / "group-d" / "app" / "answers" / "A"
    shutil.copy(src / "d-p1-spec.json", uh / "d-p1-spec.json")
    shutil.copy(src / "d-p2-spec.json", uh / "d-p2-spec.json")
    shutil.copy(src / "d-p3-a-spec.json", uh / "d-p3a-spec.json")
    shutil.copy(src / "d-p3-b-spec.json", uh / "d-p3b-spec.json")
    r = run([PY, str(ROOT / "r7-work" / "group-d" / "app" / "grade_d.py"), str(uh)])
    d = json.loads(r.stdout)
    check("4b grade_d still accepts unhyphenated P3",
          sorted(d["mechanical"]["p3"]) == ["d-p3a-spec.json", "d-p3b-spec.json"]
          and d["mechanical"]["p3_both_pass"] is True, "")
    r = run([PY, str(ROOT / "bin" / "grade_blind.py"), str(ROOT / "blind" / "answers-perfect.json")])
    check("4c grade_blind perfect 100.0", json.loads(r.stdout)["total"] == 100.0, "")
    r = run([PY, str(ROOT / "bin" / "grade_blind.py"), str(ROOT / "blind" / "answers-wrong.json")])
    check("4d grade_blind wrong 0.0", json.loads(r.stdout)["total"] == 0.0, "")
    r = run([PY, str(ROOT / "blind" / "practice" / "check_score.py"), "--score",
             str(ROOT / "blind" / "practice" / "task1_correct_march.musicxml"),
             "--task", "task1", "--variant", "march"])
    check("4e check_score march passes", json.loads(r.stdout)["overall_pass"] is True and r.returncode == 0, "")
    r = run([PY, str(ROOT / "blind" / "practice" / "check_score.py"), "--score",
             str(ROOT / "blind" / "practice" / "task1_correct_march.musicxml"),
             "--task", "task1", "--variant", "lullaby"])
    check("4f check_score wrong variant exits 1", r.returncode == 1, f"rc={r.returncode}")
    from core import kpack
    rep = kpack.verify_pack(str(TMP / "r8a-jrpg-pack.zip"))
    check("4g kpack verify_pack all checks pass",
          rep["ok"] is True and all(c["pass"] for c in rep["checks"])
          and rep["manifest"]["unit_count"] == 104,
          f"unit_count={rep['manifest']['unit_count']}")
    check("4h CONTRACTS.md exists and covers all five items",
          (GROUP_A / "CONTRACTS.md").exists()
          and all(s in (GROUP_A / "CONTRACTS.md").read_text(encoding="utf-8")
                   for s in ("grade_blind.py", "grade_d.py", "check_score.py",
                             "kpack", "run-loop")), "")

    print(f"\n{len(passed)} passed, {len(failed)} failed")
    if failed:
        print("FAILED:", *failed, sep="\n  - ")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
