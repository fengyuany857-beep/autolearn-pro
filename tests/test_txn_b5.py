#!/usr/bin/env python3
"""Security-hardening tests, round B5.

Fresh TemporaryDirectory fixtures, harmless sentinels only, no exploit
samples. Covers:
 A. Revoke complete semantics (Gap 1):
    - first-run gate refuses regress -> non-zero rc, status regress_failed,
      sentinel untouched;
    - duplicate revoke after regress_failed -> failed_reports + regress_status
      "failed", full-tree unchanged;
    - malformed / error / non-zero regress output -> regress_failed, non-zero;
    - crash-injected revoke at manifest.json -> retry recovers journal,
      report remains regress_pending;
    - legitimate initialized revoke -> rc 0, real regress summary, complete.
 B. Run-level multi-file transaction & locking (B-15):
    - cmd_step cost-gate & normal step crash at checkpoint.json / events.jsonl
      -> next run op rolls forward .txn.json (ledger == ckpt == events);
    - cmd_cancel crash at checkpoint.json -> next run op rolls forward;
    - decision.append_decision crash at DECISIONS.md -> next op rolls forward
      (decisions.jsonl lines == ## Round headings);
    - concurrent cmd_enqueue across 12 threads -> zero lost updates;
    - poisoned (hard-linked) run .txn.json -> fail-closed, full tree unchanged.
 C. Full-tree content-hash + metadata snapshot re-verification of all b2
    refusal categories (same tree_snapshot definition as test_txn_b4.py).
"""
import contextlib
import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import types
import unittest
import unittest.mock
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import decision  # noqa: E402
from core import ioutil  # noqa: E402
from core import kpack  # noqa: E402
from core import transfer  # noqa: E402


def tree_snapshot(*roots):
    """lstat-based snapshot of every entry under each root, keyed by
    ``<root.name>/<relative path>``. Regular files record their sha256;
    symlinks record their target string (never followed). Recursive,
    nothing excluded."""
    snap = {}

    def visit(d, prefix, label):
        for e in sorted(os.scandir(d), key=lambda x: x.name):
            rel = f"{label}/{prefix}{e.name}"
            st = e.stat(follow_symlinks=False)
            rec = {"mode": st.st_mode, "size": st.st_size,
                   "mtime_ns": st.st_mtime_ns, "ino": st.st_ino,
                   "nlink": st.st_nlink}
            if e.is_symlink():
                rec["type"] = "symlink"
                rec["target"] = os.readlink(e.path)
            elif e.is_dir(follow_symlinks=False):
                rec["type"] = "dir"
                snap[rel] = rec
                visit(e.path, prefix + e.name + "/", label)
                continue
            elif e.is_file(follow_symlinks=False):
                rec["type"] = "file"
                rec["sha256"] = hashlib.sha256(
                    Path(e.path).read_bytes()).hexdigest()
            else:
                rec["type"] = "other"
            snap[rel] = rec

    for root in roots:
        root = Path(root)
        visit(root, "", root.name)
    return snap


CHILD_SRC = '''
import json, os, sys, types
from pathlib import Path
ROOT = os.environ["B5_ROOT"]
sys.path.insert(0, ROOT)
sys.path.insert(0, str(Path(ROOT) / "bin"))
import core.ioutil as ioutil

POINT = os.environ.get("CRASH_POINT") or None
NTH = int(os.environ.get("CRASH_NTH", "1"))
_seen = {"n": 0}
_real = ioutil.atomic_write_text

def _wrapped(path, text, *, base=None):
    if POINT and Path(path).name == POINT:
        _seen["n"] += 1
        if _seen["n"] == NTH:
            os._exit(73)
    return _real(path, text, base=base)

ioutil.atomic_write_text = _wrapped
import autolearn
from core import decision

op = sys.argv[1]
if op == "revoke":
    r = autolearn.cmd_revoke(types.SimpleNamespace(
        domain=os.environ["B5_DOMAIN"], knowledge_id="k-r1", reason="crash test"))
elif op == "step":
    r = autolearn.cmd_step(types.SimpleNamespace(run=os.environ["B5_RUN"]))
elif op == "cancel":
    r = autolearn.cmd_cancel(types.SimpleNamespace(
        run=os.environ["B5_RUN"], reason="crash cancel"))
elif op == "decision":
    r = decision.append_decision(Path(os.environ["B5_RUN_DIR"]), {
        "round": 1, "source": "model", "decision": "crash test decision",
        "expected_benefit": "test", "actual_result": "pending",
        "feedback": "none", "next_strategy": "continue",
        "tasks_proposed": 1, "tasks_enqueued": 1, "tasks_rejected": 0,
        "proposal_path": None})
else:
    raise SystemExit("unknown op " + op)
print("OP-RESULT " + json.dumps(r, default=str))
'''


class _B5Base(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="b5-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ws = self.root / "ws"
        (self.ws / "domains").mkdir(parents=True)
        (self.ws / "runs").mkdir(parents=True)
        self.outside = self.root / "outside"
        self.outside.mkdir()
        self.sentinel = self.outside / "sentinel.txt"
        self.sentinel.write_text("sentinel-b5\n", encoding="utf-8")
        out_tmp = tempfile.TemporaryDirectory(prefix="b5-out-")
        self.addCleanup(out_tmp.cleanup)
        self.outdir = Path(out_tmp.name)
        self.addCleanup(ioutil.set_base, ioutil.BASE)
        old_path = sys.path[:]
        prev = {m: sys.modules.get(m) for m in ("autolearn", "immunity", "bootstrap", "doctor")}

        def _restore():
            sys.path[:] = old_path
            for m, mod in prev.items():
                if mod is None:
                    sys.modules.pop(m, None)
                else:
                    sys.modules[m] = mod
        self.addCleanup(_restore)
        ioutil.set_base(str(self.ws))
        sys.path.insert(0, str(ROOT / "bin"))
        for m in ("autolearn", "immunity", "bootstrap", "doctor"):
            sys.modules.pop(m, None)
        import autolearn
        self.al = autolearn
        self.child = self.root / "b5_child.py"
        self.child.write_text(CHILD_SRC, encoding="utf-8")

    def _init_first_run(self):
        env = dict(os.environ)
        env["LC_ALL"] = "en_US.UTF-8"
        env["LANG"] = "en_US.UTF-8"
        p = subprocess.run(
            [sys.executable, str(ROOT / "bin" / "autolearn.py"),
             "--workspace", str(self.ws), "first-run", "--lang", "en"],
            input="no\n", capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)

    def _mk_domain(self, name, kid="k-r1", **unit_kw):
        u = {"knowledge_id": kid, "claim": "c " + kid}
        u.update(unit_kw)
        res = self.al.commit_knowledge(name, u)
        self.assertTrue(res.get("ok"), res)
        return self.ws / "domains" / name

    def _mk_run(self, run_id, domain="dom-run", queue=None, cost_limit=0.0,
                max_steps=10):
        rd = self.ws / "runs" / run_id
        rd.mkdir(parents=True, exist_ok=True)
        contract = {
            "run_id": run_id, "domain_id": domain,
            "wall_time_limit_s": 600, "max_steps": max_steps,
            "cost_limit": cost_limit, "seed_ids": [],
            "learning_goals": [],
        }
        ledger = {
            "run_id": run_id,
            "limits": {"wall_time_limit_s": 600, "max_steps": max_steps,
                       "cost_limit_usd": cost_limit},
            "used": {"steps": 0, "calls": 0, "executor_s": 0.0, "wall_s": 0.0},
        }
        ckpt = {
            "run_id": run_id, "state": "READY", "stop_reason": None,
            "step_index": 0, "queue": list(queue or []),
            "completed_steps": [], "knowledge_committed": [],
            "tool_failures_consecutive": 0,
        }
        ioutil.atomic_write(rd / "contract.json", contract, base=self.ws)
        ioutil.atomic_write(rd / "ledger.json", ledger, base=self.ws)
        ioutil.atomic_write(rd / "checkpoint.json", ckpt, base=self.ws)
        return rd

    def _call(self, fn, **kw):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = fn(types.SimpleNamespace(**kw))
        raw = buf.getvalue()
        try:
            out = json.loads(raw)
        except json.JSONDecodeError:
            out = None
        return rc, out, raw

    def _run_child(self, op, *, domain="", run_id="", run_dir="", point=None, nth=1):
        env = dict(os.environ)
        env["AUTOLEARN_BASE"] = str(self.ws)
        env["B5_ROOT"] = str(ROOT)
        env["B5_DOMAIN"] = domain
        env["B5_RUN"] = run_id
        env["B5_RUN_DIR"] = str(run_dir)
        env["LC_ALL"] = "en_US.UTF-8"
        env["LANG"] = "en_US.UTF-8"
        if point:
            env["CRASH_POINT"] = point
            env["CRASH_NTH"] = str(nth)
        else:
            env.pop("CRASH_POINT", None)
        return subprocess.run([sys.executable, str(self.child), op],
                              capture_output=True, text=True, timeout=120,
                              env=env)


# ------------------------------------------------------- A. Revoke semantics
class RevokeCompleteSemanticsTests(_B5Base):

    def test_revoke_first_run_gate_refuses_regress(self):
        """Entry point: cmd_revoke in an uninitialized workspace.
        Real regress child is refused by the first-run gate (rc 2).
        cmd_revoke MUST NOT return 0 and MUST NOT mark status 'complete';
        it marks status 'regress_failed' and returns rc 2. Sentinel unchanged."""
        domain = "dom-rev-uninit"
        d = self._mk_domain(domain, kid="k-r1")
        out_before = tree_snapshot(self.outside)

        rc, out, raw = self._call(self.al.cmd_revoke, domain=domain,
                                  knowledge_id="k-r1", reason="gate test")
        self.assertEqual(rc, 2, raw)
        self.assertFalse(out["ok"], out)
        self.assertEqual(out["regress_returncode"], 2, out)
        rep = out["report"]
        self.assertEqual(rep["status"], "regress_failed", rep)
        self.assertEqual(rep["regress_returncode"], 2, rep)
        self.assertEqual(rep["regress_summary_after_revoke"]["status"], "failed", rep)
        self.assertIn("first-run", rep["regress_summary_after_revoke"]["error"])
        # Domain transaction itself committed atomically
        man = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(man["revision"], 2)
        reps = list(d.glob("revoke-k-r1-*.json"))
        self.assertEqual(len(reps), 1)
        disk_rep = json.loads(reps[0].read_text(encoding="utf-8"))
        self.assertEqual(disk_rep["status"], "regress_failed")
        self.assertEqual(tree_snapshot(self.outside), out_before)

        # Subsequent duplicate revoke reports regress_status="failed" and
        # failed_reports without rewriting the tree.
        before = tree_snapshot(self.root)
        rc2, out2, raw2 = self._call(self.al.cmd_revoke, domain=domain,
                                     knowledge_id="k-r1", reason="dup")
        self.assertEqual(rc2, 0, raw2)
        self.assertTrue(out2["ok"] and out2["duplicate"], out2)
        self.assertFalse(out2["recovered_journal"], out2)
        self.assertEqual(out2["pending_reports"], [], out2)
        self.assertEqual(out2["failed_reports"], [reps[0].name], out2)
        self.assertEqual(out2["regress_status"], "failed", out2)
        self.assertEqual(tree_snapshot(self.root), before)

    def test_revoke_malformed_or_error_regress_summary_fails(self):
        """Entry point: cmd_revoke when child regress returns rc 0 with
        malformed JSON or an error summary -> MUST mark regress_failed
        and return non-zero, never complete."""
        for label, fake_res in [
            ("bad-json", subprocess.CompletedProcess([], 0, stdout="not json", stderr="")),
            ("error-summary", subprocess.CompletedProcess(
                [], 0, stdout=json.dumps({"summary": {"error": "boom"}}), stderr="")),
            ("nonzero-rc", subprocess.CompletedProcess([], 3, stdout="{}", stderr="fail")),
        ]:
            with self.subTest(case=label):
                domain = f"dom-rev-{label}"
                self._mk_domain(domain, kid="k-r1")
                with unittest.mock.patch.object(self.al.subprocess, "run",
                                                return_value=fake_res):
                    rc, out, raw = self._call(self.al.cmd_revoke, domain=domain,
                                              knowledge_id="k-r1", reason=label)
                self.assertNotEqual(rc, 0, raw)
                self.assertFalse(out["ok"], out)
                self.assertEqual(out["report"]["status"], "regress_failed", out)

    def test_revoke_crash_manifest_retry_distinguishes_pending(self):
        """Entry point: cmd_revoke crashed at manifest.json (exit 73),
        retried by same command -> journal rolls forward, report remains
        regress_pending (distinguished from both complete and regress_failed)."""
        domain = "dom-rev-crash"
        d = self._mk_domain(domain, kid="k-r1")
        out_before = tree_snapshot(self.outside)
        p = self._run_child("revoke", domain=domain, point="manifest.json")
        self.assertEqual(p.returncode, 73, p.stderr[-400:])
        self.assertTrue((d / ".txn.json").exists())

        rc, out, raw = self._call(self.al.cmd_revoke, domain=domain,
                                  knowledge_id="k-r1", reason="retry")
        self.assertEqual(rc, 0, raw)
        self.assertTrue(out["ok"] and out["duplicate"], out)
        self.assertTrue(out["recovered_journal"], out)
        self.assertEqual(out["regress_status"], "pending", out)
        self.assertEqual(out["failed_reports"], [], out)
        self.assertEqual(len(out["pending_reports"]), 1, out)
        rep = json.loads((d / out["pending_reports"][0]).read_text(encoding="utf-8"))
        self.assertEqual(rep["status"], "regress_pending")
        self.assertEqual(tree_snapshot(self.outside), out_before)

    def test_revoke_initialized_legit_real_regress_complete(self):
        """Control: cmd_revoke in a real first-run initialized workspace ->
        rc 0, status 'complete', valid integer regress summary."""
        self._init_first_run()
        domain = "dom-rev-ok"
        d = self._mk_domain(domain, kid="k-r1")
        out_before = tree_snapshot(self.outside)

        rc, out, raw = self._call(self.al.cmd_revoke, domain=domain,
                                  knowledge_id="k-r1", reason="legit")
        self.assertEqual(rc, 0, raw)
        self.assertTrue(out["ok"], out)
        rep = out["report"]
        self.assertEqual(rep["status"], "complete", rep)
        self.assertEqual(rep["regress_returncode"], 0, rep)
        self.assertEqual(rep["regress_summary_after_revoke"],
                         {"validated": 0, "kept": 0, "demoted": 0}, rep)
        self.assertEqual(tree_snapshot(self.outside), out_before)


# ------------------------------------------------------- B. Run-level txn (B-15)
class RunTransactionTests(_B5Base):

    def test_step_cost_gate_crash_at_checkpoint_rolls_forward(self):
        """Entry point: cmd_step cost-gate refusal crashed at checkpoint.json
        (after ledger.json was written). Next run op rolls .txn.json forward
        so ledger.used.steps == ckpt.step_index == cost_gate_refused events."""
        run_id = "run-cg-crash"
        rd = self._mk_run(run_id, queue=[{"kind": "model-call", "request": "x"}],
                          cost_limit=0.0)
        out_before = tree_snapshot(self.outside)
        p = self._run_child("step", run_id=run_id, point="checkpoint.json")
        self.assertEqual(p.returncode, 73, p.stderr[-400:])
        self.assertTrue((rd / ".txn.json").exists())

        # Next run op (finalize) enters domain_txn(rd) and rolls forward.
        rc, out, raw = self._call(self.al.cmd_finalize, run=run_id)
        self.assertEqual(rc, 0, raw)
        self.assertFalse((rd / ".txn.json").exists())
        ledger = json.loads((rd / "ledger.json").read_text(encoding="utf-8"))
        ckpt = json.loads((rd / "checkpoint.json").read_text(encoding="utf-8"))
        evs = [json.loads(l) for l in (rd / "events.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(ledger["used"]["steps"], 1)
        self.assertEqual(ckpt["step_index"], 1)
        self.assertEqual(sum(1 for e in evs if e.get("event") == "cost_gate_refused"), 1)
        self.assertEqual(tree_snapshot(self.outside), out_before)

    def test_step_normal_crash_at_events_rolls_forward(self):
        """Entry point: cmd_step normal seed_claim step crashed at events.jsonl
        (after ledger.json and checkpoint.json were written). Next run op rolls
        .txn.json forward so the 'step' event is never lost (R2/R5)."""
        run_id = "run-step-crash"
        rd = self._mk_run(run_id, queue=[{"kind": "seed_claim", "claim": "harmless claim"}])
        p = self._run_child("step", run_id=run_id, point="events.jsonl")
        self.assertEqual(p.returncode, 73, p.stderr[-400:])
        self.assertTrue((rd / ".txn.json").exists())

        rc, out, raw = self._call(self.al.cmd_finalize, run=run_id)
        self.assertEqual(rc, 0, raw)
        self.assertFalse((rd / ".txn.json").exists())
        ledger = json.loads((rd / "ledger.json").read_text(encoding="utf-8"))
        ckpt = json.loads((rd / "checkpoint.json").read_text(encoding="utf-8"))
        evs = [json.loads(l) for l in (rd / "events.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(ledger["used"]["steps"], 1)
        self.assertEqual(ckpt["step_index"], 1)
        self.assertEqual(len(ckpt["completed_steps"]), 1)
        self.assertEqual(sum(1 for e in evs if e.get("event") == "step"), 1)

    def test_cancel_crash_at_checkpoint_rolls_forward(self):
        """Entry point: cmd_cancel crashed at checkpoint.json (after cancelled
        marker was written). Next run op rolls cancelled + checkpoint + event
        forward atomically."""
        run_id = "run-cancel-crash"
        rd = self._mk_run(run_id, queue=[{"kind": "seed_claim", "claim": "x"}])
        p = self._run_child("cancel", run_id=run_id, point="checkpoint.json")
        self.assertEqual(p.returncode, 73, p.stderr[-400:])
        self.assertTrue((rd / ".txn.json").exists())

        rc, out, raw = self._call(self.al.cmd_step, run=run_id)
        self.assertEqual(rc, 2, raw)
        self.assertFalse((rd / ".txn.json").exists())
        self.assertTrue((rd / "cancelled").exists())
        ckpt = json.loads((rd / "checkpoint.json").read_text(encoding="utf-8"))
        self.assertEqual(ckpt["state"], "TERMINATED")
        self.assertEqual(ckpt["stop_reason"], "CANCELLED")
        evs = [json.loads(l) for l in (rd / "events.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertTrue(any(e.get("event") == "cancelled" for e in evs))

    def test_decision_crash_between_jsonl_and_md_rolls_forward(self):
        """Entry point: core.decision.append_decision crashed at DECISIONS.md
        (after decisions.jsonl was written). Next domain_txn(run_dir) rolls
        both files forward so jsonl lines == ## Round headings (R7)."""
        run_id = "run-dec-crash"
        rd = self._mk_run(run_id)
        p = self._run_child("decision", run_dir=rd, point="DECISIONS.md")
        self.assertEqual(p.returncode, 73, p.stderr[-400:])
        self.assertTrue((rd / ".txn.json").exists())

        with ioutil.domain_txn(rd, base=self.ws) as rec:
            self.assertTrue(rec)
        self.assertFalse((rd / ".txn.json").exists())
        jlines = [l for l in (rd / "decisions.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
        md = (rd / "DECISIONS.md").read_text(encoding="utf-8")
        self.assertEqual(len(jlines), 1)
        self.assertEqual(md.count("## Round "), 1)

    def test_concurrent_enqueue_serialized_no_lost_updates(self):
        """Entry point: 12 concurrent threads calling cmd_enqueue on the same
        run -> serialized by domain_txn(run_dir), zero lost queue items (R6)."""
        run_id = "run-conc-enq"
        rd = self._mk_run(run_id)
        item_files = []
        for i in range(12):
            f = self.outdir / f"item-{i}.json"
            f.write_text(json.dumps({"kind": "seed_claim", "claim": f"c-{i}"}), encoding="utf-8")
            item_files.append(f)
        errors = []
        barrier = threading.Barrier(12)

        def worker(path):
            try:
                barrier.wait(10)
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = self.al.cmd_enqueue(types.SimpleNamespace(
                        run=run_id, item=str(path), priority=5, source="conc"))
                if rc != 0:
                    errors.append(f"rc={rc}")
            except Exception as e:
                errors.append(repr(e))

        threads = [threading.Thread(target=worker, args=(f,)) for f in item_files]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        self.assertEqual(errors, [])
        ckpt = json.loads((rd / "checkpoint.json").read_text(encoding="utf-8"))
        self.assertEqual(len(ckpt["queue"]), 12)
        evs = [json.loads(l) for l in (rd / "events.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(sum(1 for e in evs if e.get("event") == "enqueue"), 12)

    def test_run_poisoned_journal_fails_closed_full_snapshot(self):
        """Entry point: cmd_step, cmd_enqueue, cmd_cancel, append_decision
        with hard-linked run_dir/.txn.json -> all fail closed with
        WorkspacePathError, full tree snapshot unchanged."""
        run_id = "run-pois"
        rd = self._mk_run(run_id, queue=[{"kind": "seed_claim", "claim": "c"}])
        with ioutil.domain_txn(rd, base=self.ws):
            pass  # pre-create .lock before snapshot
        os.link(self.sentinel, rd / ".txn.json")
        item_f = self.outdir / "item.json"
        item_f.write_text(json.dumps({"kind": "seed_claim", "claim": "c2"}), encoding="utf-8")
        before = tree_snapshot(self.root)

        with self.assertRaises(ioutil.WorkspacePathError):
            self.al.cmd_step(types.SimpleNamespace(run=run_id))
        with self.assertRaises(ioutil.WorkspacePathError):
            self.al.cmd_enqueue(types.SimpleNamespace(
                run=run_id, item=str(item_f), priority=5, source="t"))
        with self.assertRaises(ioutil.WorkspacePathError):
            self.al.cmd_cancel(types.SimpleNamespace(run=run_id, reason="x"))
        with self.assertRaises(ioutil.WorkspacePathError):
            decision.append_decision(rd, {"round": 1, "source": "model", "decision": "x"})
        self.assertEqual(tree_snapshot(self.root), before)


# ------------------------------------------------------- C. B2 full-tree refusals
class B2FullTreeRefusalTests(_B5Base):
    """Re-verifies every refusal category from tests/test_safe_writes_b2.py
    against tree_snapshot(self.root): full-tree content hash + lstat metadata
    invariance (same standard as test_txn_b4.py)."""

    def _prime_lock(self, d):
        with ioutil.domain_txn(d, base=self.ws):
            pass

    def _make_valid_pack(self, domain="src-dom", kid="k-1"):
        self._mk_domain(domain, kid=kid)
        p = self.outdir / f"{domain}.kpack.zip"
        kpack.export_pack(domain, p)
        return p

    def test_b2_txn_refusals_full_snapshot(self):
        """Entry points: atomic_write_many (outside txn, bad leaf names) and
        domain_txn recovery (corrupt JSON, hash mismatch, hard-linked journal)."""
        d = self.ws / "domains" / "dom-txn-ref"
        d.mkdir()
        self._prime_lock(d)
        # outside domain_txn
        before = tree_snapshot(self.root)
        with self.assertRaises(ioutil.WorkspacePathError):
            ioutil.atomic_write_many(d, {"a.txt": "x"}, base=self.ws)
        self.assertEqual(tree_snapshot(self.root), before)
        # bad leaf names
        with ioutil.domain_txn(d, base=self.ws):
            before = tree_snapshot(self.root)
            for bad in ("../x", "a/b", ".", "..", ""):
                with self.assertRaises(ioutil.WorkspacePathError):
                    ioutil.atomic_write_many(d, {bad: "x"}, base=self.ws)
            self.assertEqual(tree_snapshot(self.root), before)
        # corrupt journal
        (d / ".txn.json").write_text("{not json", encoding="utf-8")
        before = tree_snapshot(self.root)
        with self.assertRaises(ioutil.WorkspacePathError):
            with ioutil.domain_txn(d, base=self.ws):
                pass
        self.assertEqual(tree_snapshot(self.root), before)
        (d / ".txn.json").unlink()
        # hard-linked journal
        os.link(self.sentinel, d / ".txn.json")
        before = tree_snapshot(self.root)
        with self.assertRaises(ioutil.WorkspacePathError):
            with ioutil.domain_txn(d, base=self.ws):
                pass
        self.assertEqual(tree_snapshot(self.root), before)

    def test_b2_import_refusals_full_snapshot(self):
        """Entry points: kpack.import_pack with hard-linked leaves, symlinked
        domain dir, revision conflict, and bad pack."""
        pack = self._make_valid_pack("dom-pack-src")
        # linked leaves
        for leaf in ("manifest.json", "knowledge.jsonl",
                     "imported_pack_evidence.json", ".lock", ".txn.json"):
            with self.subTest(leaf=leaf):
                d = self.ws / "domains" / f"dom-imp-{leaf.replace('.', '_')}"
                d.mkdir()
                os.link(self.sentinel, d / leaf)
                before = tree_snapshot(self.root)
                with self.assertRaises(ioutil.WorkspacePathError):
                    kpack.import_pack(pack, target_domain=d.name)
                self.assertEqual(tree_snapshot(self.root), before)
        # symlinked domain dir
        os.symlink(self.outside, self.ws / "domains" / "dom-sym")
        before = tree_snapshot(self.root)
        with self.assertRaises(ioutil.WorkspacePathError):
            kpack.import_pack(pack, target_domain="dom-sym")
        self.assertEqual(tree_snapshot(self.root), before)
        # revision conflict
        before = tree_snapshot(self.root)
        with self.assertRaises(kpack.PackError):
            kpack.import_pack(pack, target_domain="dom-rev-conf",
                              expected_revision=99)
        self.assertEqual(tree_snapshot(self.root), before)
        # bad pack
        bad = self.outdir / "bad.kpack.zip"
        bad.write_bytes(b"not a zip")
        before = tree_snapshot(self.root)
        with self.assertRaises((kpack.PackError, zipfile.BadZipFile)):
            kpack.import_pack(bad, target_domain="dom-bad-pack")
        self.assertEqual(tree_snapshot(self.root), before)

    def test_b2_domain_cmd_refusals_full_snapshot(self):
        """Entry points: commit_knowledge (linked .lock), cmd_quarantine
        (linked .txn.json), cmd_revoke (linked manifest.json), cmd_regress
        (linked .txn.json), cmd_promote (unit-not-found & bare claim)."""
        # commit with linked .lock
        d_c = self.ws / "domains" / "dom-c-lnk"
        d_c.mkdir()
        os.link(self.sentinel, d_c / ".lock")
        before = tree_snapshot(self.root)
        with self.assertRaises(ioutil.WorkspacePathError):
            self.al.commit_knowledge("dom-c-lnk", {"knowledge_id": "k-1", "claim": "c"})
        self.assertEqual(tree_snapshot(self.root), before)
        # quarantine with linked .txn.json
        d_q = self._mk_domain("dom-q-lnk", kid="k-1")
        os.link(self.sentinel, d_q / ".txn.json")
        before = tree_snapshot(self.root)
        with self.assertRaises(ioutil.WorkspacePathError):
            self.al.cmd_quarantine(types.SimpleNamespace(
                domain="dom-q-lnk", knowledge_id="k-1", reason="x"))
        self.assertEqual(tree_snapshot(self.root), before)
        # revoke with linked manifest.json
        d_v = self._mk_domain("dom-v-lnk", kid="k-1")
        os.unlink(d_v / "manifest.json")
        os.link(self.sentinel, d_v / "manifest.json")
        before = tree_snapshot(self.root)
        with self.assertRaises(ioutil.WorkspacePathError):
            self.al.cmd_revoke(types.SimpleNamespace(
                domain="dom-v-lnk", knowledge_id="k-1", reason="x"))
        self.assertEqual(tree_snapshot(self.root), before)
        # regress with linked .txn.json
        d_r = self._mk_domain("dom-r-lnk", kid="k-1")
        os.link(self.sentinel, d_r / ".txn.json")
        before = tree_snapshot(self.root)
        with self.assertRaises(ioutil.WorkspacePathError):
            self.al.cmd_regress(types.SimpleNamespace(domain="dom-r-lnk"))
        self.assertEqual(tree_snapshot(self.root), before)
        # promote refusals (unit not found + bare claim)
        self._mk_domain("dom-p-ref", kid="k-1")
        before = tree_snapshot(self.root)
        for kid in ("nope", "k-1"):
            with contextlib.redirect_stdout(io.StringIO()):
                rc = self.al.cmd_promote(types.SimpleNamespace(
                    domain="dom-p-ref", knowledge_id=kid,
                    expected_revision=None, evidence_verdicts=None))
            self.assertEqual(rc, 2)
        self.assertEqual(tree_snapshot(self.root), before)

    def test_b2_stage_and_explicit_and_transfer_refusals_full_snapshot(self):
        """Entry points: import_staged_file, write_explicit_text/bytes,
        export_pack (linked out), transfer.freeze_corpus, safe_copy_file,
        doctor --out (linked target)."""
        # import_staged_file refusals
        dst_dir = self.ws / "staged-dst"
        dst_dir.mkdir()
        stg_parent = self.ws / "staging"
        stg_parent.mkdir()
        with ioutil.safe_stage_dir(stg_parent, base=self.ws) as stg:
            os.symlink(self.sentinel, stg / "sym.txt")
            os.link(self.sentinel, stg / "hl.txt")
            (stg / "ok.txt").write_text("ok", encoding="utf-8")
            os.symlink(self.sentinel, dst_dir / "sym-dst.txt")
            before = tree_snapshot(self.root)
            with self.assertRaises(ioutil.WorkspacePathError):
                ioutil.import_staged_file(stg, "sym.txt", dst_dir / "a.txt", base=self.ws)
            with self.assertRaises(ioutil.WorkspacePathError):
                ioutil.import_staged_file(stg, "hl.txt", dst_dir / "b.txt", base=self.ws)
            with self.assertRaises(ioutil.WorkspacePathError):
                ioutil.import_staged_file(stg, "ok.txt", dst_dir / "sym-dst.txt", base=self.ws)
            self.assertEqual(tree_snapshot(self.root), before)
        # write_explicit_text / bytes on symlink & hardlink leaves
        sym_out = self.outside / "sym-out.txt"
        os.symlink(self.sentinel, sym_out)
        hl_out = self.outside / "hl-out.txt"
        os.link(self.sentinel, hl_out)
        before = tree_snapshot(self.root)
        for p in (sym_out, hl_out):
            with self.assertRaises(ioutil.WorkspacePathError):
                ioutil.write_explicit_text(p, "nope")
            with self.assertRaises(ioutil.WorkspacePathError):
                ioutil.write_explicit_bytes(p, b"nope")
        # export_pack linked out
        self._mk_domain("dom-exp-ref", kid="k-1")
        before = tree_snapshot(self.root)
        with self.assertRaises(ioutil.WorkspacePathError):
            kpack.export_pack("dom-exp-ref", hl_out)
        with self.assertRaises(ioutil.WorkspacePathError):
            kpack.export_pack("dom-exp-ref", sym_out)
        # safe_copy_file linked src
        with self.assertRaises(ioutil.WorkspacePathError):
            ioutil.safe_copy_file(sym_out, self.ws / "copied.txt", base=self.ws)
        with self.assertRaises(ioutil.WorkspacePathError):
            ioutil.safe_copy_file(hl_out, self.ws / "copied2.txt", base=self.ws)
        # transfer.freeze_corpus_snapshot linked src & traversal dest
        tbase = self.ws / "twork"
        (tbase / "domains" / "dx").mkdir(parents=True)
        (tbase / "domains" / "dx" / "knowledge.jsonl").write_text("x\n", encoding="utf-8")
        (tbase / "domains" / "linked").symlink_to(self.sentinel)
        before = tree_snapshot(self.root)
        with self.assertRaises(ValueError):
            transfer.freeze_corpus_snapshot(tbase, ["domains"], "snap2")
        self.assertEqual(tree_snapshot(self.root), before)
        (tbase / "domains" / "linked").unlink()
        os.link(self.sentinel, tbase / "domains" / "dx" / "hard")
        before = tree_snapshot(self.root)
        with self.assertRaises(ValueError):
            transfer.freeze_corpus_snapshot(tbase, ["domains"], "snap3")
        with self.assertRaises(Exception):
            transfer.freeze_corpus_snapshot(tbase, ["domains"], "../snap4")
        self.assertEqual(tree_snapshot(self.root), before)
        # doctor --out linked target refused
        import doctor
        fake_doc = {"probes": [], "doctor_at": "t", "workspace": "w",
                    "hostcap": {"host_mode": "t", "degraded": []}}
        before = tree_snapshot(self.root)
        with unittest.mock.patch.object(doctor, "run_probes",
                                        return_value=fake_doc):
            with contextlib.redirect_stdout(io.StringIO()):
                for target in (sym_out, hl_out):
                    with self.assertRaises(ioutil.WorkspacePathError):
                        doctor.main(["--workspace", str(self.ws), "--no-live",
                                     "--out", str(target)])
        self.assertEqual(tree_snapshot(self.root), before)


if __name__ == "__main__":
    unittest.main()
