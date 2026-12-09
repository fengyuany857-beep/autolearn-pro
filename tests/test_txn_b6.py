#!/usr/bin/env python3
"""P0-02 b6 regression tests:
  A. V5-01: log_event unified under domain_txn(run_dir) — barrier serialization
     against _save_run_txn, pre-commit visibility, re-entrancy, crash
     roll-forward, and poisoned-journal fail-closed.
  B. V5-02: _integrity_check, cmd_create_run, cmd_eval, cmd_decision_request,
     cmd_run_loop (frozen copies, rounds.jsonl + loop_round) locked/journaled
     with concurrency, crash injection, and fail-closed snapshot checks.
  C. V5-03: cmd_run_loop preserves all 6 initialization metadata fields in
     checkpoint.json across locked _load_run (exact b4/b5 comparison fixture).
  D. b2 full-tree rejection evidence across all 7 categories, each with its
     own dedicated method and immediate full-tree snapshot assertions.
"""
import contextlib
import hashlib
import importlib
import importlib.util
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
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "bin"))

from core import decision, ioutil, kpack


def tree_snapshot(root):
    """Recursive full-tree snapshot: content sha256 + lstat metadata for
    every entry under `root` (does not follow symlinks). Same standard as
    tests/test_txn_b4.py and tests/test_txn_b5.py."""
    root = Path(root)
    out = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        filenames.sort()
        dp = Path(dirpath)
        for name in list(dirnames) + list(filenames):
            p = dp / name
            rel = str(p.relative_to(root))
            st = os.lstat(p)
            mode = st.st_mode
            if stat.S_ISLNK(mode):
                kind = "symlink"
                digest = None
                target = os.readlink(p)
            elif stat.S_ISDIR(mode):
                kind = "dir"
                digest = None
                target = None
            elif stat.S_ISREG(mode):
                kind = "file"
                digest = hashlib.sha256(p.read_bytes()).hexdigest()
                target = None
            else:
                kind = "other"
                digest = None
                target = None
            out[rel] = (kind, digest, st.st_size, mode, st.st_mtime_ns,
                        st.st_ino, st.st_nlink, target)
    return out


def _run_crash_child(ws, code):
    """Run `code` in a fresh Python subprocess with AUTOLEARN_BASE=`ws`."""
    env = dict(os.environ, AUTOLEARN_BASE=str(ws),
               PYTHONPATH=f"{ROOT}:{ROOT / 'bin'}")
    return subprocess.run([sys.executable, "-c", code],
                          env=env, capture_output=True, text=True, timeout=60)


class _B6Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="txn-b6-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir()
        for sub in ("domains", "runs", "contracts", "seeds", "holdout", "logs"):
            (self.ws / sub).mkdir()
        self.outside = self.root / "outside"
        self.outside.mkdir()
        self.sentinel = self.outside / "sentinel.txt"
        self.sentinel.write_text("HARMLESS-SENTINEL-B6\n", encoding="utf-8")
        self.outdir = self.root / "out"
        self.outdir.mkdir()

        self._prev_base = ioutil.BASE
        self._prev_env = os.environ.get("AUTOLEARN_BASE")
        os.environ["AUTOLEARN_BASE"] = str(self.ws)
        ioutil.set_base(self.ws)
        import autolearn as al
        self.al = al
        self._rebind(self.ws)
        self.addCleanup(self._restore)

    def _rebind(self, ws):
        ioutil.set_base(ws)
        self.al.BASE = ws
        self.al.CONTRACTS = ws / "contracts"
        self.al.RUNS = ws / "runs"
        self.al.DOMAINS = ws / "domains"
        self.al.SEEDS = ws / "seeds"
        self.al.HOLDOUT = ws / "holdout"
        kpack.BASE = ws
        kpack.DOMAINS = ws / "domains"
        kpack.SEEDS = ws / "seeds"
        kpack.RUNS = ws / "runs"
        decision.BASE = ws

    def _restore(self):
        if self._prev_env is None:
            os.environ.pop("AUTOLEARN_BASE", None)
        else:
            os.environ["AUTOLEARN_BASE"] = self._prev_env
        self._rebind(self._prev_base)

    def _mk_run(self, run_id="run-b6", domain="dom-b6", max_steps=10,
                cost_limit=0, queue=None):
        rd = self.ws / "runs" / run_id
        rd.mkdir(parents=True, exist_ok=True)
        c = {
            "contract_id": run_id, "run_id": run_id, "domain_id": domain,
            "intent": "LEARN", "goal": "test goal",
            "scope_allow": ["*"], "scope_deny": [],
            "expected_capabilities": ["basic"], "depth_policy": "standard",
            "deadline_mode": "soft", "publish_policy": "CANDIDATE",
            "evaluation_policy": "self", "resume_policy": "checkpoint",
            "cancellation_policy": "graceful",
            "max_steps": max_steps, "cost_limit": cost_limit,
            "wall_time_limit_s": 600, "seed_ids": [], "learning_goals": [],
        }
        led = {
            "run_id": run_id, "contract_id": run_id,
            "limits": {"max_steps": max_steps, "cost_limit_usd": cost_limit,
                       "wall_time_limit_s": 600},
            "used": {"steps": 0, "calls": 0, "executor_s": 0.0, "wall_s": 0.0,
                     "tool_s": 0.0, "cost_usd_known": 0.0,
                     "cost_usd_unknown": True, "model_inference_s": None},
            "reserved": {"steps": 0}, "status": "OPEN",
        }
        ck = {
            "run_id": run_id, "domain_id": domain, "state": "READY",
            "stop_reason": None, "queue": list(queue or []),
            "completed_steps": [], "knowledge_committed": [], "step_index": 0,
        }
        ioutil.atomic_write(rd / "contract.json", c, base=self.ws)
        ioutil.atomic_write(rd / "ledger.json", led, base=self.ws)
        ioutil.atomic_write(rd / "checkpoint.json", ck, base=self.ws)
        ioutil.atomic_write_text(rd / "events.jsonl", "", base=self.ws)
        return rd

    def _mk_domain(self, domain="dom-b6", kid="k-1"):
        res = self.al.commit_knowledge(domain, {
            "knowledge_id": kid, "claim": f"harmless claim {kid}",
            "mechanism": "test", "evidence_ids": [], "locator": "test",
        })
        self.assertTrue(res["ok"], res)
        return self.ws / "domains" / domain


# ------------------------------------------------------- A. V5-01: log_event
class V501LogEventUnifiedTests(_B6Base):

    def test_v501_barrier_enqueue_vs_log_event_no_lost_sentinel(self):
        """Reuses the exact barrier setup from verify-clean-b5/independent-checks.py:
        (1) While cmd_enqueue holds domain_txn(run_dir) after reading events.jsonl,
            another thread calling log_event MUST block until enqueue releases
            the lock; once released, both events appear on disk.
        (2) When log_event writes a sentinel visible on disk BEFORE cmd_enqueue
            commits, cmd_enqueue preserves the sentinel after commit."""
        rd = self._mk_run("run-v501")
        item = self.outdir / "item.json"
        item.write_text(json.dumps({"kind": "seed_claim", "claim": "harmless"}),
                        encoding="utf-8")

        # Part 1: concurrent barrier during _save_run_txn read
        read_done = threading.Event()
        append_done = threading.Event()
        blocked_while_held = {}
        real_read = self.al._read_regular_text_if_exists

        def hooked(p):
            s = real_read(p)
            if Path(p).name == "events.jsonl":
                read_done.set()
                # Wait briefly; because log_event now takes domain_txn(rd),
                # it MUST NOT complete while cmd_enqueue still holds the lock.
                blocked_while_held["completed_during_lock"] = append_done.wait(0.35)
            return s

        def writer():
            self.assertTrue(read_done.wait(10))
            self.al.log_event(rd, "independent_sentinel_event",
                              note="harmless concurrent built-in logging path")
            append_done.set()

        t = threading.Thread(target=writer)
        t.start()
        with unittest.mock.patch.object(self.al, "_read_regular_text_if_exists", hooked), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = self.al.cmd_enqueue(types.SimpleNamespace(
                run="run-v501", item=str(item), priority=5, source="verify"))
        t.join(10)
        self.assertFalse(t.is_alive())
        self.assertEqual(rc, 0)
        self.assertFalse(blocked_while_held["completed_during_lock"])
        evs = [json.loads(x)["event"]
               for x in (rd / "events.jsonl").read_text(encoding="utf-8").splitlines()
               if x.strip()]
        self.assertIn("enqueue", evs)
        self.assertIn("independent_sentinel_event", evs)

        # Part 2: sentinel visible on disk BEFORE enqueue commits -> preserved after commit
        item2 = self.outdir / "item2.json"
        item2.write_text(json.dumps({"kind": "seed_claim", "claim": "harmless-2"}),
                         encoding="utf-8")
        self.al.log_event(rd, "pre_commit_sentinel_event", note="visible before txn")
        self.assertIn("pre_commit_sentinel_event",
                      (rd / "events.jsonl").read_text(encoding="utf-8"))
        with contextlib.redirect_stdout(io.StringIO()):
            rc2 = self.al.cmd_enqueue(types.SimpleNamespace(
                run="run-v501", item=str(item2), priority=4, source="verify2"))
        self.assertEqual(rc2, 0)
        evs2 = [json.loads(x)["event"]
                for x in (rd / "events.jsonl").read_text(encoding="utf-8").splitlines()
                if x.strip()]
        self.assertIn("pre_commit_sentinel_event", evs2)
        self.assertIn("independent_sentinel_event", evs2)
        self.assertEqual(evs2.count("enqueue"), 2)

    def test_v501_legit_log_event_and_reentrant_inside_txn(self):
        """Standalone log_event and re-entrant same-thread log_event inside
        domain_txn(run_dir) both succeed without deadlock and preserve order."""
        rd = self._mk_run("run-v501-re")
        self.al.log_event(rd, "standalone_ev", step=1)
        with ioutil.domain_txn(rd, base=self.ws):
            self.al.log_event(rd, "reentrant_ev", step=2)
            self.al._save_run_txn(rd, events=[("txn_ev", {"step": 3})])
        evs = [json.loads(x)["event"]
               for x in (rd / "events.jsonl").read_text(encoding="utf-8").splitlines()
               if x.strip()]
        self.assertEqual(evs, ["standalone_ev", "reentrant_ev", "txn_ev"])

    def test_v501_log_event_crash_rollforward_and_poisoned_journal_refusal(self):
        """(1) A crashed _save_run_txn leaves .txn.json; subsequent log_event
        rolls it forward and appends its own event cleanly.
        (2) A hard-linked .txn.json causes log_event to fail closed with full
        tree snapshot unchanged."""
        rd = self._mk_run("run-v501-crash")
        # Crash after writing .txn.json (before applying events.jsonl)
        code = f"""
import json, os, sys
from pathlib import Path
from core import ioutil
import autolearn as al
ws = Path({str(self.ws)!r})
ioutil.set_base(ws)
al.BASE = ws; al.RUNS = ws / 'runs'
rd = ws / 'runs' / 'run-v501-crash'
real = ioutil.atomic_write_text
def boom(path, text, *, base=None):
    if Path(path).name == 'events.jsonl':
        os._exit(73)
    return real(path, text, base=base)
ioutil.atomic_write_text = boom
with ioutil.domain_txn(rd, base=ws):
    ck = json.loads((rd / 'checkpoint.json').read_text())
    ck['marker'] = 'from-crashed-txn'
    al._save_run_txn(rd, ckpt=ck, events=[('crashed_txn_ev', {{}})])
"""
        r = _run_crash_child(self.ws, code)
        self.assertEqual(r.returncode, 73, r.stderr)
        self.assertTrue((rd / ".txn.json").exists())

        # Now log_event must roll forward the pending journal AND append its event
        self.al.log_event(rd, "after_recovery_ev", ok=True)
        self.assertFalse((rd / ".txn.json").exists())
        ck = json.loads((rd / "checkpoint.json").read_text(encoding="utf-8"))
        self.assertEqual(ck.get("marker"), "from-crashed-txn")
        evs = [json.loads(x)["event"]
               for x in (rd / "events.jsonl").read_text(encoding="utf-8").splitlines()
               if x.strip()]
        self.assertEqual(evs, ["crashed_txn_ev", "after_recovery_ev"])

        # Poisoned journal -> fail closed, full tree snapshot unchanged
        os.link(self.sentinel, rd / ".txn.json")
        before = tree_snapshot(self.root)
        with self.assertRaises(ioutil.WorkspacePathError):
            self.al.log_event(rd, "must_fail")
        self.assertEqual(tree_snapshot(self.root), before)


# ------------------------------------------------------- B. V5-02: run writers
class V502RunWritersUnifiedTests(_B6Base):

    def test_v502_integrity_check_blocks_while_lock_held_and_preserves_used(self):
        """Reuses the exact lock-contention test from verify-clean-b5/independent-checks.py:
        While main thread holds domain_txn(run_dir), _integrity_check MUST block
        (no write completes while lock is held). Main thread updates used.steps
        and releases lock; _integrity_check then restores limits while preserving
        used.steps and recording contract_tamper_refused."""
        rd = self._mk_run("run-v502-int", max_steps=10)
        orig_ledger = json.loads((rd / "ledger.json").read_text(encoding="utf-8"))
        frozen_contract = (rd / "contract.json").read_bytes()
        frozen_ledger = (rd / "ledger.json").read_bytes()
        fps = {
            "contract": ioutil.sha256_text(frozen_contract.decode("utf-8")),
            "ledger_limits": ioutil.sha256_text(json.dumps(
                orig_ledger["limits"], ensure_ascii=False, sort_keys=True)),
        }
        tampered = json.loads(frozen_ledger.decode("utf-8"))
        tampered["limits"]["max_steps"] = 999
        ioutil.atomic_write(rd / "ledger.json", tampered, base=self.ws)

        done = threading.Event()
        out = {}
        errors = []

        def restore():
            try:
                out["refusals"] = self.al._integrity_check(
                    rd, fps, frozen_contract, frozen_ledger, 1)
            except Exception as e:
                errors.append(repr(e))
            finally:
                done.set()

        with ioutil.domain_txn(rd, base=self.ws):
            t = threading.Thread(target=restore)
            t.start()
            completed_while_held = done.wait(0.35)
            # Simulate a legitimate concurrent step incrementing used.steps
            # before releasing the run lock.
            cur = json.loads((rd / "ledger.json").read_text(encoding="utf-8"))
            cur["used"]["steps"] = 3
            ioutil.atomic_write(rd / "ledger.json", cur, base=self.ws)
        t.join(10)
        self.assertFalse(t.is_alive())
        self.assertEqual(errors, [])
        self.assertFalse(completed_while_held)
        self.assertEqual(out["refusals"], 1)
        final_led = json.loads((rd / "ledger.json").read_text(encoding="utf-8"))
        self.assertEqual(final_led["limits"]["max_steps"], 10)
        self.assertEqual(final_led["used"]["steps"], 3)
        evs = [json.loads(x)["event"]
               for x in (rd / "events.jsonl").read_text(encoding="utf-8").splitlines()
               if x.strip()]
        self.assertEqual(evs, ["contract_tamper_refused"])

    def test_v502_integrity_check_crash_rollforward_and_corrupt_json(self):
        """Crash injection inside _integrity_check after journal write rolls
        forward both restored ledger/contract and tamper event; corrupt JSON
        branch restores frozen ledger under lock."""
        rd = self._mk_run("run-v502-int-crash", max_steps=10)
        frozen_c = (rd / "contract.json").read_bytes()
        frozen_l = (rd / "ledger.json").read_bytes()
        tampered_c = json.loads(frozen_c.decode("utf-8"))
        tampered_c["max_steps"] = 999
        ioutil.atomic_write(rd / "contract.json", tampered_c, base=self.ws)
        ioutil.atomic_write_text(rd / "ledger.json", "{corrupt", base=self.ws)

        code = f"""
import json, os
from pathlib import Path
from core import ioutil
import autolearn as al
ws = Path({str(self.ws)!r})
ioutil.set_base(ws)
al.BASE = ws; al.RUNS = ws / 'runs'
rd = ws / 'runs' / 'run-v502-int-crash'
fc = {frozen_c!r}
fl = {frozen_l!r}
fps = {{
    'contract': ioutil.sha256_text(fc.decode('utf-8')),
    'ledger_limits': ioutil.sha256_text(json.dumps(json.loads(fl.decode('utf-8'))['limits'], ensure_ascii=False, sort_keys=True)),
}}
real = ioutil.atomic_write_text
def boom(path, text, *, base=None):
    if Path(path).name == 'events.jsonl':
        os._exit(73)
    return real(path, text, base=base)
ioutil.atomic_write_text = boom
al._integrity_check(rd, fps, fc, fl, 2)
"""
        r = _run_crash_child(self.ws, code)
        self.assertEqual(r.returncode, 73, r.stderr)
        self.assertTrue((rd / ".txn.json").exists())
        with ioutil.domain_txn(rd, base=self.ws) as recovered:
            self.assertTrue(recovered)
        self.assertFalse((rd / ".txn.json").exists())
        self.assertEqual(json.loads((rd / "contract.json").read_text())["max_steps"], 10)
        self.assertEqual(json.loads((rd / "ledger.json").read_text())["limits"]["max_steps"], 10)
        evs = [json.loads(x) for x in (rd / "events.jsonl").read_text().splitlines() if x.strip()]
        self.assertEqual(len(evs), 2)
        self.assertEqual({e["file"] for e in evs}, {"contract.json", "ledger.json"})

    def test_v502_create_run_journaled_crash_rollforward_and_poisoned_force(self):
        """cmd_create_run commits contract/ledger/checkpoint/events jointly via
        _save_run_txn; crash after journal write rolls forward all 4 files;
        --force with poisoned .txn.json fails closed."""
        cpath = self.outdir / "c.json"
        contract = {
            "contract_id": "c-v502", "intent": "LEARN", "goal": "test",
            "domain_id": "dom-v502", "scope_allow": ["*"], "scope_deny": ["none"],
            "expected_capabilities": ["basic"], "depth_policy": "standard",
            "deadline_mode": "soft", "publish_policy": "CANDIDATE",
            "evaluation_policy": "self", "resume_policy": "checkpoint",
            "cancellation_policy": "graceful",
            "authorization_ref": "auth-test-b6",
            "max_steps": 5, "cost_limit": 0, "wall_time_limit_s": 300,
        }
        cpath.write_text(json.dumps(contract), encoding="utf-8")

        code = f"""
import os, types
from pathlib import Path
from core import ioutil
import autolearn as al
ws = Path({str(self.ws)!r})
ioutil.set_base(ws)
al.BASE = ws; al.RUNS = ws / 'runs'; al.CONTRACTS = ws / 'contracts'; al.DOMAINS = ws / 'domains'
real = ioutil.atomic_write_text
def boom(path, text, *, base=None):
    if Path(path).name == 'events.jsonl':
        os._exit(73)
    return real(path, text, base=base)
ioutil.atomic_write_text = boom
al.cmd_create_run(types.SimpleNamespace(contract={str(cpath)!r}, run_id='run-c502', force=False))
"""
        r = _run_crash_child(self.ws, code)
        self.assertEqual(r.returncode, 73, r.stderr)
        rd = self.ws / "runs" / "run-c502"
        self.assertTrue((rd / ".txn.json").exists())
        with ioutil.domain_txn(rd, base=self.ws) as recovered:
            self.assertTrue(recovered)
        for name in ("contract.json", "ledger.json", "checkpoint.json", "events.jsonl"):
            self.assertTrue((rd / name).exists(), name)
        evs = [json.loads(x)["event"] for x in (rd / "events.jsonl").read_text().splitlines() if x.strip()]
        self.assertEqual(evs, ["run_created"])

        # --force with poisoned .txn.json fails closed
        os.link(self.sentinel, rd / ".txn.json")
        before_rd = tree_snapshot(rd)
        before_out = tree_snapshot(self.outside)
        with self.assertRaises(ioutil.WorkspacePathError):
            self.al.cmd_create_run(types.SimpleNamespace(
                contract=str(cpath), run_id="run-c502", force=True))
        self.assertEqual(tree_snapshot(rd), before_rd)
        self.assertEqual(tree_snapshot(self.outside), before_out)

    def test_v502_decision_request_locked_and_poisoned_refusal(self):
        """cmd_decision_request serializes under domain_txn(run_dir) and fails
        closed on a poisoned .txn.json with full tree snapshot unchanged."""
        rd = self._mk_run("run-v502-dr")
        done = threading.Event()
        errors = []

        def worker():
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = self.al.cmd_decision_request(types.SimpleNamespace(
                        run="run-v502-dr", round=None))
                if rc != 0:
                    errors.append(f"rc={rc}")
            except Exception as e:
                errors.append(repr(e))
            finally:
                done.set()

        with ioutil.domain_txn(rd, base=self.ws):
            t = threading.Thread(target=worker)
            t.start()
            completed_while_held = done.wait(0.35)
        t.join(10)
        self.assertFalse(completed_while_held)
        self.assertEqual(errors, [])
        self.assertTrue((rd / "decision-requests" / "round-1.json").exists())
        evs = [json.loads(x)["event"] for x in (rd / "events.jsonl").read_text().splitlines() if x.strip()]
        self.assertEqual(evs, ["decision_request"])

        # Poisoned .txn.json -> fails closed, snapshot unchanged
        os.link(self.sentinel, rd / ".txn.json")
        before = tree_snapshot(self.root)
        with self.assertRaises(ioutil.WorkspacePathError):
            self.al.cmd_decision_request(types.SimpleNamespace(
                run="run-v502-dr", round=2))
        self.assertEqual(tree_snapshot(self.root), before)

    def test_v502_eval_journaled_crash_rollforward_and_poisoned_refusal(self):
        """cmd_eval commits eval-<set>-<stamp>.json + eval event jointly via
        _save_run_txn; crash after journal rolls forward both; poisoned journal
        fails closed."""
        rd = self._mk_run("run-v502-eval", domain="dom-eval")
        hdir = self.ws / "holdout" / "dom-eval"
        hdir.mkdir(parents=True)
        (hdir / "set1.json").write_text(json.dumps({
            "set_id": "set1", "items": [],
        }), encoding="utf-8")

        code = f"""
import os, types
from pathlib import Path
from core import ioutil
import autolearn as al
ws = Path({str(self.ws)!r})
ioutil.set_base(ws)
al.BASE = ws; al.RUNS = ws / 'runs'; al.DOMAINS = ws / 'domains'; al.HOLDOUT = ws / 'holdout'
real = ioutil.atomic_write_text
def boom(path, text, *, base=None):
    if Path(path).name == 'events.jsonl':
        os._exit(73)
    return real(path, text, base=base)
ioutil.atomic_write_text = boom
al.cmd_eval(types.SimpleNamespace(run='run-v502-eval', set_id='set1', mode='self'))
"""
        r = _run_crash_child(self.ws, code)
        self.assertEqual(r.returncode, 73, r.stderr)
        self.assertTrue((rd / ".txn.json").exists())
        with ioutil.domain_txn(rd, base=self.ws) as recovered:
            self.assertTrue(recovered)
        eval_files = list(rd.glob("eval-set1-*.json"))
        self.assertEqual(len(eval_files), 1)
        evs = [json.loads(x)["event"] for x in (rd / "events.jsonl").read_text().splitlines() if x.strip()]
        self.assertEqual(evs, ["eval"])

        os.link(self.sentinel, rd / ".txn.json")
        before = tree_snapshot(self.root)
        with self.assertRaises(ioutil.WorkspacePathError):
            self.al.cmd_eval(types.SimpleNamespace(
                run="run-v502-eval", set_id="set1", mode="self"))
        self.assertEqual(tree_snapshot(self.root), before)


# ------------------------------------------------------- C. V5-03: run-loop metadata
class V503RunLoopMetadataTests(_B6Base):

    def test_v503_run_loop_init_metadata_preserved_in_checkpoint(self):
        """Reuses the exact verify-clean-b5/run-loop-metadata.py fixture:
        max_rounds=0, fixed hostcap snapshot, no-op finalize subprocess.
        Verifies rc=0, all 6 initialization metadata fields present in
        checkpoint.json (not inferred from loop_start event), and frozen
        copies committed under domain_txn."""
        rd = self._mk_run("r-meta", domain="d-meta", max_steps=10, cost_limit=0)
        args = types.SimpleNamespace(
            run="r-meta", segment_steps=None, strategy_note=[],
            model_label="verifier-model", max_rounds=0)
        host = {"host_mode": "verifier-sentinel", "degraded": ["net"],
                "probed_at": "synthetic-time"}
        with unittest.mock.patch.object(self.al.hostcap_api, "snapshot", return_value=host), \
                unittest.mock.patch.object(subprocess, "run",
                                           return_value=subprocess.CompletedProcess([], 0, stdout="{}", stderr="")), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = self.al.cmd_run_loop(args)
        self.assertEqual(rc, 0)
        ck = json.loads((rd / "checkpoint.json").read_text(encoding="utf-8"))
        fields = ["contract_fingerprint", "executor_version", "model_label",
                  "host_mode", "host_degraded", "hostcap_probed_at"]
        missing = [k for k in fields if k not in ck]
        self.assertEqual(missing, [], f"missing checkpoint metadata: {missing}")
        self.assertEqual(ck["model_label"], "verifier-model")
        self.assertEqual(ck["host_mode"], "verifier-sentinel")
        self.assertEqual(ck["host_degraded"], ["net"])
        self.assertEqual(ck["hostcap_probed_at"], "synthetic-time")
        self.assertEqual(ck["executor_version"], self.al.EXECUTOR_VERSION)
        self.assertIn("contract", ck["contract_fingerprint"])
        self.assertIn("ledger_limits", ck["contract_fingerprint"])
        self.assertTrue((rd / "frozen-contract.json").exists())
        self.assertTrue((rd / "frozen-ledger.json").exists())

    def test_v503_run_loop_one_round_rounds_jsonl_and_event_jointly_committed(self):
        """One round of cmd_run_loop with mocked child subprocesses commits
        rounds.jsonl and loop_round event jointly under domain_txn; poisoned
        .txn.json fails closed with full tree snapshot unchanged."""
        rd = self._mk_run("r-round", domain="d-round", max_steps=10, cost_limit=0)
        args = types.SimpleNamespace(
            run="r-round", segment_steps=None, strategy_note=[],
            model_label="verifier-model", max_rounds=1, model_driven=False)
        host = {"host_mode": "local", "degraded": [], "probed_at": "t0"}

        def fake_sub(cmd, **kw):
            if "expand" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"generated": 0}), stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="{}", stderr="")

        with unittest.mock.patch.object(self.al.hostcap_api, "snapshot", return_value=host), \
                unittest.mock.patch.object(subprocess, "run", side_effect=fake_sub), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = self.al.cmd_run_loop(args)
        self.assertEqual(rc, 0)
        rounds = [json.loads(x) for x in (rd / "rounds.jsonl").read_text().splitlines() if x.strip()]
        self.assertEqual(len(rounds), 1)
        self.assertEqual(rounds[0]["round"], 1)
        evs = [json.loads(x)["event"] for x in (rd / "events.jsonl").read_text().splitlines() if x.strip()]
        self.assertIn("loop_start", evs)
        self.assertIn("loop_round", evs)

        # Poisoned .txn.json fails closed before any write
        os.link(self.sentinel, rd / ".txn.json")
        before = tree_snapshot(self.root)
        with unittest.mock.patch.object(self.al.hostcap_api, "snapshot", return_value=host):
            with self.assertRaises(ioutil.WorkspacePathError):
                self.al.cmd_run_loop(args)
        self.assertEqual(tree_snapshot(self.root), before)


# ------------------------------------------------------- D. b2 7-category full-tree refusals
class B2SevenCategoryFullTreeRefusalTests(_B6Base):
    """Per-category full-tree snapshot refusal evidence covering all 7 gaps
    identified in INDEPENDENT-VERIFICATION-b5.md §6."""

    def _prime_lock(self, d):
        with ioutil.domain_txn(d, base=self.ws):
            pass

    def _make_valid_pack(self, domain="src-b6", kid="k-1"):
        self._mk_domain(domain, kid=kid)
        p = self.outdir / f"{domain}.kpack.zip"
        kpack.export_pack(domain, p)
        return p

    # Category 1: Corrupt journal (hash mismatch, version 2, bad JSON, bad entry name)
    def test_b2_cat1_corrupt_journal_hash_mismatch_and_version2_full_snapshot(self):
        d = self.ws / "domains" / "dom-cat1"
        d.mkdir()
        self._prime_lock(d)
        bad_payloads = {
            "bad_json": "{not valid json",
            "hash_mismatch": json.dumps({
                "version": 1,
                "entries": [{"name": "a.txt", "text": "hello",
                             "sha256": "0" * 64}],
            }),
            "version2": json.dumps({
                "version": 2,
                "entries": [{"name": "a.txt", "text": "hello",
                             "sha256": ioutil.sha256_text("hello")}],
            }),
            "bad_entry_name": json.dumps({
                "version": 1,
                "entries": [{"name": "../escape", "text": "hello",
                             "sha256": ioutil.sha256_text("hello")}],
            }),
        }
        for case, payload in bad_payloads.items():
            with self.subTest(case=case):
                (d / ".txn.json").write_text(payload, encoding="utf-8")
                before = tree_snapshot(self.root)
                with self.assertRaises(ioutil.WorkspacePathError):
                    with ioutil.domain_txn(d, base=self.ws):
                        pass
                self.assertEqual(tree_snapshot(self.root), before)
                (d / ".txn.json").unlink()

    # Category 2: Linked journal (symlink & hardlink) + import 5-leaf symlink & hardlink matrix
    def test_b2_cat2_symlink_journal_and_import_five_leaves_symlink_matrix_full_snapshot(self):
        # 2a. Symlinked & hardlinked .txn.json on domain_txn
        for kind in ("symlink", "hardlink"):
            with self.subTest(journal_kind=kind):
                d = self.ws / "domains" / f"dom-j-{kind}"
                d.mkdir()
                self._prime_lock(d)
                if kind == "symlink":
                    (d / ".txn.json").symlink_to(self.sentinel)
                else:
                    os.link(self.sentinel, d / ".txn.json")
                before = tree_snapshot(self.root)
                with self.assertRaises(ioutil.WorkspacePathError):
                    with ioutil.domain_txn(d, base=self.ws):
                        pass
                self.assertEqual(tree_snapshot(self.root), before)

        # 2b. kpack.import_pack 5-leaf symlink AND hardlink matrix
        pack = self._make_valid_pack("dom-cat2-src")
        leaves = ("manifest.json", "knowledge.jsonl",
                  "imported_pack_evidence.json", ".lock", ".txn.json")
        for kind in ("symlink", "hardlink"):
            for leaf in leaves:
                with self.subTest(kind=kind, leaf=leaf):
                    d = self.ws / "domains" / f"dom-imp-{kind}-{leaf.replace('.', '_')}"
                    d.mkdir()
                    if kind == "symlink":
                        (d / leaf).symlink_to(self.sentinel)
                    else:
                        os.link(self.sentinel, d / leaf)
                    before = tree_snapshot(self.root)
                    with self.assertRaises(ioutil.WorkspacePathError):
                        kpack.import_pack(pack, target_domain=d.name)
                    self.assertEqual(tree_snapshot(self.root), before)

    # Category 3: Explicit outputs (symlink, dangling symlink, hardlink) with immediate assert
    def test_b2_cat3_explicit_write_dangling_symlink_hardlink_immediate_full_snapshot(self):
        for kind in ("symlink", "dangling", "hardlink"):
            with self.subTest(kind=kind):
                leaf_t = self.outdir / f"exp-text-{kind}.json"
                leaf_b = self.outdir / f"exp-bytes-{kind}.bin"
                for leaf in (leaf_t, leaf_b):
                    if kind == "symlink":
                        leaf.symlink_to(self.sentinel)
                    elif kind == "dangling":
                        leaf.symlink_to(self.outside / f"missing-{leaf.name}")
                    else:
                        os.link(self.sentinel, leaf)
                before = tree_snapshot(self.root)
                with self.assertRaises(ioutil.WorkspacePathError):
                    ioutil.write_explicit_text(leaf_t, '{"ok": true}')
                self.assertEqual(tree_snapshot(self.root), before)
                with self.assertRaises(ioutil.WorkspacePathError):
                    ioutil.write_explicit_bytes(leaf_b, b"payload")
                self.assertEqual(tree_snapshot(self.root), before)

    # Category 4: export_pack and safe_copy_file refusals with immediate before/after assert
    def test_b2_cat4_export_pack_and_safe_copy_refusals_immediate_full_snapshot(self):
        self._mk_domain("dom-cat4")
        # 4a. export_pack refused on symlink, dangling symlink, hardlink output
        for kind in ("symlink", "dangling", "hardlink"):
            with self.subTest(export_kind=kind):
                out = self.outdir / f"exp-{kind}.kpack.zip"
                if kind == "symlink":
                    out.symlink_to(self.sentinel)
                elif kind == "dangling":
                    out.symlink_to(self.outside / "missing-pack.zip")
                else:
                    os.link(self.sentinel, out)
                before = tree_snapshot(self.root)
                with self.assertRaises(ioutil.WorkspacePathError):
                    kpack.export_pack("dom-cat4", out)
                self.assertEqual(tree_snapshot(self.root), before)

        # 4b. safe_copy_file refused on linked source and linked destination
        good_src = self.ws / "good-src.txt"
        good_src.write_text("clean\n", encoding="utf-8")
        for kind in ("symlink", "hardlink"):
            with self.subTest(copy_src_kind=kind):
                bad_src = self.ws / f"bad-src-{kind}.txt"
                dst = self.ws / f"dst-from-{kind}.txt"
                if kind == "symlink":
                    bad_src.symlink_to(self.sentinel)
                else:
                    os.link(self.sentinel, bad_src)
                before = tree_snapshot(self.root)
                with self.assertRaises(ioutil.WorkspacePathError):
                    ioutil.safe_copy_file(bad_src, dst, base=self.ws)
                self.assertEqual(tree_snapshot(self.root), before)

            with self.subTest(copy_dst_kind=kind):
                bad_dst = self.ws / f"bad-dst-{kind}.txt"
                if kind == "symlink":
                    bad_dst.symlink_to(self.sentinel)
                else:
                    os.link(self.sentinel, bad_dst)
                before = tree_snapshot(self.root)
                with self.assertRaises(ioutil.WorkspacePathError):
                    ioutil.safe_copy_file(good_src, bad_dst, base=self.ws)
                self.assertEqual(tree_snapshot(self.root), before)

    # Category 5: bootstrap.layout_workspace linked dir refusal with zero artifacts
    def test_b2_cat5_bootstrap_layout_linked_dir_refusal_full_snapshot(self):
        import bootstrap
        src = self.root / "boot-src"
        (src / "core").mkdir(parents=True)
        (src / "core" / "sample.py").write_text("# harmless\n", encoding="utf-8")

        for linked_sub in ("core", "runs"):
            with self.subTest(linked_sub=linked_sub):
                target_ws = self.ws / f"boot-bad-{linked_sub}"
                target_ws.mkdir()
                (target_ws / linked_sub).symlink_to(self.outside)
                before = tree_snapshot(self.root)
                with self.assertRaises(ioutil.WorkspacePathError):
                    bootstrap.layout_workspace(str(src), str(target_ws))
                self.assertEqual(tree_snapshot(self.root), before)

        # Legitimate control
        good_ws = self.ws / "boot-good"
        ws2, copied, _ = bootstrap.layout_workspace(str(src), str(good_ws))
        self.assertTrue((ws2 / "core" / "sample.py").exists())
        self.assertTrue((ws2 / "domains").is_dir())

    # Category 6: ingest paper/video symlinked products degrade to UNREAD;
    # protected areas (outside sentinel + non-seed workspace) remain bit-identical.
    def test_b2_cat6_ingest_symlinked_paper_and_video_products_scoped_snapshot(self):
        protected_dirs = [self.outside, self.ws / "domains", self.ws / "runs",
                          self.ws / "contracts", self.ws / "holdout"]

        def _protected_snap():
            return {str(p): tree_snapshot(p) for p in protected_dirs}

        # 6a. Paper ingest with symlinked pdftotext output
        pdf = self.outdir / "paper.pdf"
        pdf.write_bytes(b"%PDF-1.4 fake")

        def evil_pdf(cmd, **kw):
            if cmd[0] == "pdftotext":
                os.symlink(self.sentinel, cmd[-1])
            return subprocess.CompletedProcess(cmd, 0, "", "")

        before_prot = _protected_snap()
        args_p = types.SimpleNamespace(
            seed_id="seed-paper-b6", kind="paper", source=str(pdf),
            deadline_epoch=None)
        with unittest.mock.patch.object(self.al.subprocess, "run", evil_pdf), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = self.al.cmd_ingest(args_p)
        self.assertEqual(rc, 0)
        self.assertEqual(_protected_snap(), before_prot)
        sdir_p = self.ws / "seeds" / "seed-paper-b6"
        self.assertFalse((sdir_p / "paper.txt").exists())
        self.assertFalse(list(sdir_p.glob(".stage-*")))
        self.assertEqual(json.loads((sdir_p / "seed.json").read_text())["coverage"], "UNREAD")

        # 6b. Video ingest with symlinked yt-dlp subtitle output
        fake_home = self.root / "fake-home"
        yt = fake_home / "workspace/tools/yt-venv/bin/yt-dlp"
        yt.parent.mkdir(parents=True)
        yt.write_text("#!/bin/sh\n", encoding="utf-8")

        def evil_vid(cmd, timeout, label):
            res = {"status": "ok", "wall_s": 0.0, "returncode": 0,
                   "stdout": "", "stderr": ""}
            if label == "yt-dlp-subtitles":
                out = Path(cmd[cmd.index("-o") + 1].replace("%(ext)s", "vtt"))
                os.symlink(self.sentinel, out)
            elif label == "ffprobe":
                res["stdout"] = json.dumps({"format": {"duration": "5.0"}, "streams": []})
            return res

        before_prot2 = _protected_snap()
        args_v = types.SimpleNamespace(
            seed_id="seed-video-b6", kind="video",
            source="https://example.invalid/v", deadline_epoch=None)
        with unittest.mock.patch.object(Path, "home", return_value=fake_home), \
                unittest.mock.patch.object(self.al.immunity, "run_tool", evil_vid), \
                contextlib.redirect_stdout(io.StringIO()):
            rc_v = self.al.cmd_ingest(args_v)
        self.assertEqual(rc_v, 0)
        self.assertEqual(_protected_snap(), before_prot2)
        sdir_v = self.ws / "seeds" / "seed-video-b6"
        self.assertFalse(list(sdir_v.glob("*.vtt")))
        self.assertFalse(list(sdir_v.glob(".stage-*")))
        self.assertEqual(json.loads((sdir_v / "seed.json").read_text())["coverage"], "UNREAD")

    # Category 7: XML helper linked target refusals with immediate full-tree snapshot
    def test_b2_cat7_xml_helper_linked_target_refusal_full_snapshot(self):
        for rel in ("blind/practice/build_practice_files.py",
                    "blind/practice/build_task5.py"):
            spec = importlib.util.spec_from_file_location("xmlmod_b6", ROOT / rel)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            el = ET.Element("score-partwise")
            ET.SubElement(el, "part", {"id": "P1"}).text = "harmless"

            for kind in ("symlink", "dangling", "hardlink"):
                with self.subTest(module=rel, kind=kind):
                    bad = self.outdir / f"{Path(rel).stem}-{kind}.xml"
                    if kind == "symlink":
                        bad.symlink_to(self.sentinel)
                    elif kind == "dangling":
                        bad.symlink_to(self.outside / f"gone-{kind}.xml")
                    else:
                        os.link(self.sentinel, bad)
                    before = tree_snapshot(self.root)
                    with self.assertRaises(ioutil.WorkspacePathError):
                        mod._write_xml(el, bad, base=self.outdir)
                    self.assertEqual(tree_snapshot(self.root), before)

            # Legit control
            good = self.ws / f"{Path(rel).stem}-good.xml"
            mod._write_xml(el, good, base=self.ws)
            self.assertTrue(good.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
