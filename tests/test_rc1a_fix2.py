#!/usr/bin/env python3
"""RC1 A-fix2 regression tests (tests/test_rc1a_fix2.py).

Scope: the zone-parameter defect in adapters/generic_research.py
(A-fix reproduction, coordinator-verified 2026-12-08): score_holdout()
called _package_units(domain_id, zone=zone) for zone != "__NONE__",
but the generic _package_units(domain_id) took no zone argument and
raised TypeError. eval and compare on any generic fallback domain
crashed; mode A (zone "__NONE__") worked because it never called it.

Fix (this group, via shared_edit, 2 edits):
  def _package_units(domain_id):  ->  def _package_units(domain_id, zone="VALIDATED"):
  ... u.get("zone") == "VALIDATED"  ->  ... u.get("zone") == zone
The fixed function body is now byte-identical to the jrpg adapter's
_package_units (verified in G1 by direct comparison).

Zone semantics (aligned with jrpg, documented here):
  - default zone="VALIDATED": units whose zone == "VALIDATED"
  - zone="CANDIDATE": units whose zone == "CANDIDATE"
  - zone="__NONE__": units whose zone == "__NONE__" (in practice none);
    score_holdout() guards this case and passes [] instead, exactly as
    the jrpg path does, so the caller's behaviour is identical.
  - any other zone value: literal equality filter, same as jrpg.

Known boundary (NOT fixed here, out of frozen scope): the generic
adapter has no score_live_answers(), so the `grade-live` CLI on a
generic domain exits 2 with "has no score_live_answers". That is a
pre-existing missing capability, not the TypeError defect: before
this fix grade-live failed the same way, and after it still does.
G5 pins only that grade-live no longer dies with the zone TypeError.
Adding score_live_answers would be new functionality and is left for
the coordinator to scope separately.

Usage: python3 tests/test_rc1a_fix2.py
Exit 0 = all checks pass. Stdlib only. Cost UNKNOWN (no model calls).
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GROUP = ROOT / "rc1-work" / "group-a-fix2"
TMP = GROUP / "tmp" / "test-rc1a-fix2"
PY = sys.executable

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


def unit(kid, zone, claim):
    return {"knowledge_id": kid, "claim": claim, "mechanism": "fixture",
            "evidence_ids": [], "locator": "fixture", "applicability": "",
            "prerequisites": [], "counterexamples": [], "conflicts": [],
            "source_lineage": [], "test_ids": [],
            "epistemic_status": "SUPPORTED", "validation_status": "TESTED",
            "zone": zone, "claim_type": "FACT"}


def build_ws(ws, domain, val_kw, cand_kw):
    """Isolated workspace with a generic domain holding one VALIDATED unit
    (keyword only in its claim) and one CANDIDATE unit (different keyword
    only in its claim), plus a one-item holdout set for each keyword."""
    ws = Path(ws)
    dom = ws / "domains" / domain
    dom.mkdir(parents=True)
    (dom / "knowledge.jsonl").write_text(
        json.dumps(unit("k-fix2-val", "VALIDATED",
                        f"validated claim about {val_kw}")) + "\n"
        + json.dumps(unit("k-fix2-cand", "CANDIDATE",
                          f"candidate claim about {cand_kw}")) + "\n",
        encoding="utf-8")
    ho = ws / "holdout" / domain
    ho.mkdir(parents=True)
    (ho / "fix2-set.json").write_text(json.dumps(
        {"items": [{"id": "h-val", "keyword": val_kw, "task": "probe validated claim"},
                   {"id": "h-cand", "keyword": cand_kw, "task": "probe candidate claim"}]},
        ensure_ascii=False), encoding="utf-8")
    return ws


def main():
    # RC1 integration: a previous run leaves TMP/ws behind; build_ws()
    # uses mkdir() without exist_ok, so a second run dies with
    # FileExistsError (hit in the 2026-12-08 14:0x integration regression).
    # The scratch tree is this test's own fixture \u2014 clear it first.
    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True, exist_ok=True)
    gen_src = (ROOT / "adapters" / "generic_research.py").read_text(encoding="utf-8")
    jrpg_src = (ROOT / "adapters" / "jrpg_orchestration.py").read_text(encoding="utf-8")

    # ---- G1: static — signature and body match jrpg --------------------
    def fn(src):
        m = re.search(r"def _package_units\(.*?\n(?=\ndef |\Z)", src, re.S)
        return m.group(0) if m else ""
    check("G1a generic _package_units body is byte-identical to jrpg's",
          fn(gen_src) == fn(jrpg_src), "")
    check("G1b signature carries zone=\"VALIDATED\" default",
          'def _package_units(domain_id, zone="VALIDATED"):' in gen_src, "")
    check("G1c filter uses the zone parameter (no hardcoded VALIDATED)",
          'u.get("zone") == zone' in fn(gen_src)
          and 'u.get("zone") == "VALIDATED"' not in fn(gen_src), "")

    # ---- G2: score_holdout zone filtering, direct driver ---------------
    ws = build_ws(TMP / "ws", "fix2-demo", "fix2valkey", "fix2candkey")
    code = (
        "import sys; sys.path.insert(0, %r)\n"
        "from core.domain import load_adapter\n"
        "m = load_adapter('fix2-demo')\n"
        "c = {'domain_id': 'fix2-demo'}\n"
        "iv = {'id': 'h-val', 'keyword': 'fix2valkey'}\n"
        "ic = {'id': 'h-cand', 'keyword': 'fix2candkey'}\n"
        "av = [m.score_holdout(iv, c, None, mode=x)['total'] for x in ('A', 'B', 'C')]\n"
        "ac = [m.score_holdout(ic, c, None, mode=x)['total'] for x in ('A', 'B', 'C')]\n"
        "dflt = m._package_units('fix2-demo')\n"
        "expl = m._package_units('fix2-demo', zone='VALIDATED')\n"
        "cand = m._package_units('fix2-demo', zone='CANDIDATE')\n"
        "none = m._package_units('fix2-demo', zone='__NONE__')\n"
        "other = m._package_units('fix2-demo', zone='QUARANTINED')\n"
        "print('VAL', av, 'CAND', ac)\n"
        "print('DFLT', [u['knowledge_id'] for u in dflt])\n"
        "print('CANDZ', [u['knowledge_id'] for u in cand])\n"
        "print('NONE', none, 'OTHER', other)\n"
        % str(ROOT))
    env = {"AUTOLEARN_BASE": str(ws)}
    r = run([PY, "-c", code], env_extra=env, cwd=str(TMP))
    out = r.stdout
    check("G2a driver runs without TypeError",
          r.returncode == 0 and "TypeError" not in r.stdout + r.stderr,
          f"rc={r.returncode} err={r.stderr[-200:]!r}")
    check("G2b VALIDATED keyword: A=8 B=8 C=82 (CANDIDATE package misses it)",
          "VAL [8, 8, 82]" in out, f"out={out.strip()!r}")
    check("G2c CANDIDATE keyword: A=8 B=82 C=8 (VALIDATED package misses it)",
          "CAND [8, 82, 8]" in out, f"out={out.strip()!r}")
    check("G2d default zone == explicit VALIDATED, returns only the VALIDATED unit",
          "DFLT ['k-fix2-val']" in out, f"out={out.strip()!r}")
    check("G2e zone=CANDIDATE returns only the CANDIDATE unit",
          "CANDZ ['k-fix2-cand']" in out, f"out={out.strip()!r}")
    check("G2f zone='__NONE__' and unknown zone return [] (jrpg literal-equality semantics)",
          "NONE []" in out and "OTHER []" in out, f"out={out.strip()!r}")

    # ---- G3: CLI compare on the generic domain -------------------------
    exe = str(ROOT / "bin" / "autolearn.py")
    r = run([PY, exe, "--workspace", str(ws), "compare",
             "--domain", "fix2-demo", "--set-id", "fix2-set"], cwd=str(TMP))
    try:
        cmp_out = json.loads(r.stdout)
        cmp_ok = (r.returncode == 0
                  and cmp_out["modes"]["A"]["average"] == 8.0
                  and cmp_out["modes"]["B"]["average"] == 45.0
                  and cmp_out["modes"]["C"]["average"] == 45.0
                  and cmp_out["deltas"]["C_minus_A"] == 37.0)
    except Exception:
        cmp_ok = False
    check("G3 CLI compare rc=0, A=8.0 B=45.0 C=45.0 C-A=37.0",
          cmp_ok, f"rc={r.returncode} out={r.stdout.strip()[-300:]!r} err={r.stderr[-200:]!r}")

    # ---- G4: CLI eval on a generic domain ------------------------------
    sys.path.insert(0, str(ROOT / "tests"))
    import test_rc1a_fix as _t
    _t.TMP = TMP
    ws_eval = TMP / "eval-ws"
    shutil.rmtree(ws_eval, ignore_errors=True)
    # holdout set under the eval run's contract domain (afix-generic-demo)
    ho2 = ws_eval / "holdout" / "afix-generic-demo"
    ho2.mkdir(parents=True)
    (ho2 / "fix2-set.json").write_text(json.dumps(
        {"items": [{"id": "h1", "keyword": "fix2valkey", "task": "probe"}]},
        ensure_ascii=False), encoding="utf-8")
    built = _t._build_generic_run(ws_eval, "FIX2-EVAL", "FIX2-EVAL-r1")
    check("G4a eval run builds (generic fallback domain)", built, "")
    if built:
        r = run([PY, exe, "--workspace", str(ws_eval), "eval",
                 "--run", "FIX2-EVAL-r1", "--set-id", "fix2-set", "--mode", "C"],
                cwd=str(TMP))
        try:
            ev = json.loads(r.stdout)
            ev_ok = (r.returncode == 0 and ev.get("average") == 8.0
                     and ev.get("grade") == "L1-CANDIDATE")
        except Exception:
            ev_ok = False
        check("G4b CLI eval rc=0, average 8.0 L1-CANDIDATE (empty package = GAP, correct)",
              ev_ok, f"rc={r.returncode} out={r.stdout.strip()[-240:]!r} err={r.stderr[-200:]!r}")
    else:
        check("G4b CLI eval rc=0 (skipped: run did not build)", False, "see G4a")

    # ---- G5: grade-live — pre-existing missing capability, pinned -------
    (TMP / "answers.json").write_text(json.dumps({"h-val": "some answer"}),
                                       encoding="utf-8")
    r = run([PY, exe, "--workspace", str(ws), "grade-live",
             "--domain", "fix2-demo", "--set-id", "fix2-set",
             "--answers", str(TMP / "answers.json")], cwd=str(TMP))
    check("G5 grade-live does NOT die with the zone TypeError (rc=2, "
          "known 'has no score_live_answers' — pre-existing gap, out of scope)",
          r.returncode == 2 and "TypeError" not in (r.stdout + r.stderr)
          and "has no score_live_answers" in r.stdout,
          f"rc={r.returncode} out={r.stdout.strip()[:200]!r} err={r.stderr[-200:]!r}")

    # ---- G6: nothing leaked into the real tree --------------------------
    check("G6 no fixture domain leaked into the real tree",
          not (ROOT / "domains" / "fix2-demo").exists()
          and not (ROOT / "domains" / "afix-generic-demo").exists(), "")

    print(f"\n{len(passed)} passed, {len(failed)} failed")
    if failed:
        print("FAILED:", *failed, sep="\n  - ")
        return 1
    print("ALL RC1A-FIX2 TESTS PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
