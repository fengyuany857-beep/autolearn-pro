#!/usr/bin/env python3
"""P0-02 b8 regression tests:
  A. V7-01: cmd_create_run --force (and domain_txn) with a corrupt, hardlinked,
     or symlinked .txn.json fails closed BEFORE creating .lock when .lock is
     absent, leaving the full workspace tree (including .lock absence, run_dir
     metadata, contracts/, outside/, and sentinel) unchanged; plus with-.lock
     control and legitimate --force recreate control (both with and without
     prior .lock).
  B. V7-02: cmd_decision_request no longer calls _load_run before domain_txn,
     so when a real create crashes (os._exit(73)) leaving a valid .txn.json
     and missing ledger.json, cmd_decision_request rolls forward the journal
     inside domain_txn and succeeds (rc 0) instead of failing with
     FileNotFoundError; plus poisoned-journal no-lock refusal control.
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
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "bin"))

from core import ioutil


def tree_snapshot(root):
    """Recursive full-tree snapshot: content sha256 + lstat metadata for
    every entry under `root` (does not follow symlinks)."""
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


class _B8Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="txn-b8-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir()
        for sub in ("runs", "domains", "contracts", "seeds", "holdout"):
            (self.ws / sub).mkdir()
        self.outside = self.root / "outside"
        self.outside.mkdir()
        self.sentinel = self.outside / "sentinel.txt"
        self.sentinel.write_text("HARMLESS-SENTINEL-B8\n", encoding="utf-8")
        self.outdir = self.root / "inputs"
        self.outdir.mkdir()

        self._prev_base = ioutil.BASE
        ioutil.set_base(self.ws)
        self.addCleanup(ioutil.set_base, self._prev_base)

        import autolearn as al
        self.al = al
        self._saved_al = {
            k: getattr(al, k)
            for k in ("BASE", "RUNS", "DOMAINS", "CONTRACTS", "SEEDS", "HOLDOUT")
        }
        al.BASE = self.ws
        al.RUNS = self.ws / "runs"
        al.DOMAINS = self.ws / "domains"
        al.CONTRACTS = self.ws / "contracts"
        al.SEEDS = self.ws / "seeds"
        al.HOLDOUT = self.ws / "holdout"
        self.addCleanup(self._restore_al)

    def _restore_al(self):
        for k, v in self._saved_al.items():
            setattr(self.al, k, v)

    def _write_contract(self, filename, *, contract_id="b8-contract",
                        domain_id="dom-b8", goal="harmless initial goal"):
        c = {
            "contract_id": contract_id,
            "intent": "LEARN",
            "goal": goal,
            "domain_id": domain_id,
            "scope_allow": ["*"],
            "scope_deny": ["none"],
            "expected_capabilities": ["basic"],
            "depth_policy": "standard",
            "deadline_mode": "soft",
            "publish_policy": "CANDIDATE",
            "evaluation_policy": "self",
            "resume_policy": "checkpoint",
            "cancellation_policy": "graceful",
            "authorization_ref": "auth-harmless-b8",
            "max_steps": 5,
            "cost_limit": 0,
            "wall_time_limit_s": 300,
        }
        p = self.outdir / filename
        p.write_text(json.dumps(c, indent=2), encoding="utf-8")
        return p, c


class V701NoLockPoisonJournalRefusalTests(_B8Base):

    def test_v701_poisoned_journal_without_lock_refuses_with_zero_tree_changes(self):
        """Replicates verify-clean-b7 journal-corrupt-no-lock (plus hardlink
        and symlink variants): when .lock is absent and .txn.json is corrupt or
        linked, cmd_create_run(force=True) MUST raise WorkspacePathError BEFORE
        creating .lock, leaving tree_snapshot(self.root) byte-and-metadata
        identical (with .lock still absent)."""
        cp, c = self._write_contract("v701.json", contract_id="v701-c",
                                     goal="original harmless goal")
        with contextlib.redirect_stdout(io.StringIO()):
            rc0 = self.al.cmd_create_run(
                types.SimpleNamespace(contract=str(cp), run_id="run-v701", force=False))
        self.assertEqual(rc0, 0)
        rd = self.ws / "runs" / "run-v701"
        lock_path = rd / ".lock"
        self.assertTrue(lock_path.exists())
        lock_path.unlink()
        self.assertFalse(lock_path.exists())

        c["goal"] = "changed harmless goal on refused no-lock force"
        cp.write_text(json.dumps(c, indent=2), encoding="utf-8")

        cases = [
            ("corrupt_json_no_lock", lambda p: p.write_text("{corrupt-b8", encoding="utf-8")),
            ("hardlink_no_lock", lambda p: os.link(self.sentinel, p)),
            ("symlink_no_lock", lambda p: os.symlink(self.sentinel, p)),
        ]
        for label, setup_fn in cases:
            with self.subTest(case=label):
                jpath = rd / ".txn.json"
                if jpath.exists() or jpath.is_symlink():
                    jpath.unlink()
                setup_fn(jpath)
                self.assertFalse(lock_path.exists())
                before = tree_snapshot(self.root)
                with self.assertRaises(ioutil.WorkspacePathError):
                    self.al.cmd_create_run(
                        types.SimpleNamespace(contract=str(cp), run_id="run-v701", force=True))
                after = tree_snapshot(self.root)
                self.assertFalse(lock_path.exists(), f".lock created on {label}")
                self.assertEqual(after, before, f"tree changed on {label}")
                self.assertEqual(
                    json.loads((self.ws / "contracts" / "v701-c.json").read_text(encoding="utf-8"))["goal"],
                    "original harmless goal",
                )
                self.assertEqual(self.sentinel.read_text(encoding="utf-8"), "HARMLESS-SENTINEL-B8\n")
                jpath.unlink()

    def test_v701_poisoned_journal_with_lock_control_and_legit_force_controls(self):
        """Control matrix: (1) existing .lock + corrupt journal refuses with
        zero tree changes; (2) clean --force WITHOUT .lock succeeds and updates
        both contracts/ and runs/; (3) clean --force WITH .lock succeeds."""
        cp, c = self._write_contract("v701-ctl.json", contract_id="v701-ctl",
                                     goal="initial control goal")
        with contextlib.redirect_stdout(io.StringIO()):
            rc0 = self.al.cmd_create_run(
                types.SimpleNamespace(contract=str(cp), run_id="run-v701-ctl", force=False))
        self.assertEqual(rc0, 0)
        rd = self.ws / "runs" / "run-v701-ctl"
        lock_path = rd / ".lock"
        self.assertTrue(lock_path.exists())

        # 1. Existing .lock + corrupt journal -> refused, zero tree changes
        c["goal"] = "refused with-lock goal"
        cp.write_text(json.dumps(c, indent=2), encoding="utf-8")
        jpath = rd / ".txn.json"
        jpath.write_text("{bad-with-lock", encoding="utf-8")
        before = tree_snapshot(self.root)
        with self.assertRaises(ioutil.WorkspacePathError):
            self.al.cmd_create_run(
                types.SimpleNamespace(contract=str(cp), run_id="run-v701-ctl", force=True))
        self.assertEqual(tree_snapshot(self.root), before)
        jpath.unlink()

        # 2. Legitimate --force with missing .lock succeeds
        lock_path.unlink()
        self.assertFalse(lock_path.exists())
        c["goal"] = "legit force without lock"
        cp.write_text(json.dumps(c, indent=2), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            rc1 = self.al.cmd_create_run(
                types.SimpleNamespace(contract=str(cp), run_id="run-v701-ctl", force=True))
        self.assertEqual(rc1, 0)
        self.assertTrue(lock_path.exists())
        self.assertEqual(
            json.loads((self.ws / "contracts" / "v701-ctl.json").read_text(encoding="utf-8"))["goal"],
            "legit force without lock",
        )
        self.assertEqual(
            json.loads((rd / "contract.json").read_text(encoding="utf-8"))["goal"],
            "legit force without lock",
        )

        # 3. Legitimate --force with existing .lock succeeds
        c["goal"] = "legit force with lock"
        cp.write_text(json.dumps(c, indent=2), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            rc2 = self.al.cmd_create_run(
                types.SimpleNamespace(contract=str(cp), run_id="run-v701-ctl", force=True))
        self.assertEqual(rc2, 0)
        self.assertEqual(
            json.loads((self.ws / "contracts" / "v701-ctl.json").read_text(encoding="utf-8"))["goal"],
            "legit force with lock",
        )
        self.assertEqual(self.sentinel.read_text(encoding="utf-8"), "HARMLESS-SENTINEL-B8\n")

    def test_v701_domain_txn_direct_corrupt_journal_no_lock_zero_writes(self):
        """Direct domain_txn(run_dir) on a directory with corrupt .txn.json and
        no .lock refuses before creating .lock."""
        d = self.ws / "runs" / "direct-corrupt"
        d.mkdir()
        (d / ".txn.json").write_text("not-valid-json", encoding="utf-8")
        before = tree_snapshot(self.root)
        with self.assertRaises(ioutil.WorkspacePathError):
            with ioutil.domain_txn(d, base=self.ws):
                pass
        self.assertFalse((d / ".lock").exists())
        self.assertEqual(tree_snapshot(self.root), before)


class V702DecisionRequestRecoveryRouteTests(_B8Base):

    def test_v702_decision_request_recovers_pending_journal_when_ledger_missing(self):
        """Replicates verify-clean-b7/prelock-reader-probe.py: real
        cmd_create_run crashes (os._exit(73)) before events.jsonl is written,
        leaving a valid .txn.json and missing ledger.json/events.jsonl.
        Immediate cmd_decision_request MUST enter domain_txn, roll forward the
        journal (creating ledger.json and events.jsonl), write
        decision-requests/round-1.json, and return rc 0 (never FileNotFoundError)."""
        cp, _ = self._write_contract("v702.json", contract_id="v702-c",
                                     goal="harmless v702 recovery goal")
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
al.cmd_create_run(types.SimpleNamespace(contract={str(cp)!r}, run_id='run-v702', force=False))
"""
        r = _run_crash_child(self.ws, code)
        self.assertEqual(r.returncode, 73, r.stderr)
        rd = self.ws / "runs" / "run-v702"
        self.assertTrue((rd / ".txn.json").exists())
        self.assertFalse((rd / "ledger.json").exists())
        self.assertFalse((rd / "events.jsonl").exists())

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = self.al.cmd_decision_request(
                types.SimpleNamespace(run="run-v702", round=None))
        self.assertEqual(rc, 0)
        self.assertFalse((rd / ".txn.json").exists())
        self.assertTrue((rd / "ledger.json").exists())
        self.assertTrue((rd / "contract.json").exists())
        self.assertTrue((rd / "checkpoint.json").exists())
        self.assertTrue((rd / "events.jsonl").exists())
        req_path = rd / "decision-requests" / "round-1.json"
        self.assertTrue(req_path.exists())
        out_doc = json.loads(buf.getvalue())
        self.assertTrue(out_doc["ok"])
        self.assertEqual(out_doc["round"], 1)
        evs = [
            json.loads(x)["event"]
            for x in (rd / "events.jsonl").read_text(encoding="utf-8").splitlines()
            if x.strip()
        ]
        self.assertEqual(evs, ["run_created", "decision_request"])
        self.assertEqual(self.sentinel.read_text(encoding="utf-8"), "HARMLESS-SENTINEL-B8\n")

    def test_v702_decision_request_corrupt_journal_no_lock_refuses_zero_writes(self):
        """When a run has a corrupt .txn.json and no .lock,
        cmd_decision_request fails closed without creating .lock or
        decision-requests/."""
        cp, _ = self._write_contract("v702-corrupt.json", contract_id="v702-corrupt",
                                     goal="harmless v702 corrupt goal")
        with contextlib.redirect_stdout(io.StringIO()):
            rc0 = self.al.cmd_create_run(
                types.SimpleNamespace(contract=str(cp), run_id="run-v702-corrupt", force=False))
        self.assertEqual(rc0, 0)
        rd = self.ws / "runs" / "run-v702-corrupt"
        (rd / ".lock").unlink()
        (rd / ".txn.json").write_text("{corrupt-v702", encoding="utf-8")
        before = tree_snapshot(self.root)
        with self.assertRaises(ioutil.WorkspacePathError):
            self.al.cmd_decision_request(
                types.SimpleNamespace(run="run-v702-corrupt", round=None))
        self.assertFalse((rd / ".lock").exists())
        self.assertFalse((rd / "decision-requests").exists())
        self.assertEqual(tree_snapshot(self.root), before)


if __name__ == "__main__":
    unittest.main()
