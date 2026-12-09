#!/usr/bin/env python3
"""P0-02 b7 regression tests:
  A. V6-01: cmd_create_run without --force re-checks run non-existence inside
     domain_txn(run_dir) so a concurrent creator cannot overwrite a completed
     run + enqueue or a crashed-then-recovered run.
  B. V6-02: cmd_create_run --force with a poisoned run journal (.txn.json
     hardlink/symlink/corrupt) or poisoned target leaf fails closed without
     mutating contracts/<cid>.json or any other entry in the workspace tree;
     plus legitimate --force recreate control.
"""
import contextlib
import hashlib
import importlib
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
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "bin"))

from core import ioutil


def tree_snapshot(root):
    """Recursive full-tree snapshot: content sha256 + lstat metadata for
    every entry under `root` (does not follow symlinks). Same standard as
    tests/test_txn_b4.py, test_txn_b5.py, and test_txn_b6.py."""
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


class _B7Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="txn-b7-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir()
        for sub in ("runs", "domains", "contracts", "seeds", "holdout"):
            (self.ws / sub).mkdir()
        self.outside = self.root / "outside"
        self.outside.mkdir()
        self.sentinel = self.outside / "sentinel.txt"
        self.sentinel.write_text("HARMLESS-SENTINEL-B7\n", encoding="utf-8")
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

    def _write_contract(self, filename, *, contract_id="race-contract",
                        domain_id="dom-b7", goal="harmless initial goal"):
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
            "authorization_ref": "auth-harmless-b7",
            "max_steps": 5,
            "cost_limit": 0,
            "wall_time_limit_s": 300,
        }
        p = self.outdir / filename
        p.write_text(json.dumps(c, indent=2), encoding="utf-8")
        return p, c


class V601CreateRunNoForceRaceTests(_B7Base):

    def test_v601_concurrent_create_without_force_preserves_enqueue(self):
        """Reuses the exact verify-clean-b6/create-race.py barrier on safe_mkdir:
        creator-a and creator-b both pass the pre-lock run_dir.exists() check
        with force=False. creator-a creates the run and enqueues a harmless
        item; when creator-b is released, creator-b MUST fail (rc=2) and
        preserve creator-a's queue, events, and contract."""
        cp_a, _ = self._write_contract("contract-a.json", goal="goal from creator A")
        cp_b, _ = self._write_contract("contract-b.json", goal="goal from creator B")
        item = self.outdir / "item.json"
        item.write_text(json.dumps({
            "kind": "seed_claim",
            "claim": "harmless concurrent queue item",
        }), encoding="utf-8")

        rd = self.ws / "runs" / "race"
        a_at = threading.Event()
        b_at = threading.Event()
        a_done = threading.Event()
        real_mkdir = self.al.safe_mkdir
        out = {}
        errors = []

        def hook(path, **kw):
            if Path(path) == rd:
                if threading.current_thread().name == "creator-a":
                    a_at.set()
                    assert b_at.wait(10)
                elif threading.current_thread().name == "creator-b":
                    b_at.set()
                    assert a_done.wait(10)
            return real_mkdir(path, **kw)

        def creator_a():
            try:
                out["a_create_rc"] = self.al.cmd_create_run(
                    types.SimpleNamespace(contract=str(cp_a), run_id="race", force=False))
                out["a_enqueue_rc"] = self.al.cmd_enqueue(
                    types.SimpleNamespace(run="race", item=str(item), priority=5, source="b7-race"))
                out["queue_before_b"] = json.loads(
                    (rd / "checkpoint.json").read_text(encoding="utf-8"))["queue"]
                out["snap_before_b"] = tree_snapshot(self.root)
            except Exception as e:
                errors.append(repr(e))
            finally:
                a_done.set()

        def creator_b():
            try:
                assert a_at.wait(10)
                out["b_create_rc"] = self.al.cmd_create_run(
                    types.SimpleNamespace(contract=str(cp_b), run_id="race", force=False))
            except Exception as e:
                errors.append(repr(e))

        with unittest.mock.patch.object(self.al, "safe_mkdir", hook), \
                contextlib.redirect_stdout(io.StringIO()):
            ta = threading.Thread(target=creator_a, name="creator-a")
            tb = threading.Thread(target=creator_b, name="creator-b")
            ta.start()
            tb.start()
            ta.join(15)
            tb.join(15)

        self.assertFalse(ta.is_alive())
        self.assertFalse(tb.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(out["a_create_rc"], 0)
        self.assertEqual(out["a_enqueue_rc"], 0)
        self.assertEqual(out["b_create_rc"], 2)

        queue_after_b = json.loads(
            (rd / "checkpoint.json").read_text(encoding="utf-8"))["queue"]
        events_after = [
            json.loads(x)["event"]
            for x in (rd / "events.jsonl").read_text(encoding="utf-8").splitlines()
            if x.strip()
        ]
        self.assertEqual(queue_after_b, out["queue_before_b"])
        self.assertEqual(len(queue_after_b), 1)
        self.assertEqual(events_after, ["run_created", "enqueue"])
        self.assertEqual(
            json.loads((self.ws / "contracts" / "race-contract.json").read_text(encoding="utf-8"))["goal"],
            "goal from creator A",
        )
        self.assertEqual(tree_snapshot(self.root), out["snap_before_b"])

    def test_v601_crash_during_create_then_second_no_force_recovers_and_refuses(self):
        """If creator A crashes (os._exit(73)) after staging .txn.json, a
        subsequent cmd_create_run(force=False) that raced past run_dir.exists()
        must roll forward A's journal inside domain_txn and then refuse (rc=2)
        instead of overwriting A's recovered run."""
        cp_a, _ = self._write_contract("crash-a.json", contract_id="crash-c", goal="creator A crashed goal")
        cp_b, _ = self._write_contract("crash-b.json", contract_id="crash-c", goal="creator B overwrite attempt")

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
al.cmd_create_run(types.SimpleNamespace(contract={str(cp_a)!r}, run_id='race-crash', force=False))
"""
        r = _run_crash_child(self.ws, code)
        self.assertEqual(r.returncode, 73, r.stderr)
        rd = self.ws / "runs" / "race-crash"
        self.assertTrue((rd / ".txn.json").exists())

        # Simulate B having already passed the pre-lock exists check by
        # directly entering the lock-internal check via a patched Path.exists
        # only on the first pre-lock check for rd.
        orig_exists = Path.exists
        seen_precheck = {"done": False}

        def fake_exists(p):
            if p == rd and not seen_precheck["done"]:
                seen_precheck["done"] = True
                return False
            return orig_exists(p)

        with unittest.mock.patch.object(Path, "exists", fake_exists), \
                contextlib.redirect_stdout(io.StringIO()):
            rc_b = self.al.cmd_create_run(
                types.SimpleNamespace(contract=str(cp_b), run_id="race-crash", force=False))

        self.assertEqual(rc_b, 2)
        self.assertFalse((rd / ".txn.json").exists())
        self.assertEqual(
            json.loads((rd / "contract.json").read_text(encoding="utf-8"))["goal"],
            "creator A crashed goal",
        )
        self.assertEqual(
            json.loads((self.ws / "contracts" / "crash-c.json").read_text(encoding="utf-8"))["goal"],
            "creator A crashed goal",
        )
        evs = [
            json.loads(x)["event"]
            for x in (rd / "events.jsonl").read_text(encoding="utf-8").splitlines()
            if x.strip()
        ]
        self.assertEqual(evs, ["run_created"])


class V602CreateRunForcePoisonRefusalTests(_B7Base):

    def test_v602_poisoned_journal_force_refusal_leaves_full_tree_including_contracts_unchanged(self):
        """Reuses verify-clean-b6/create-race.py's poisoned force check:
        hardlink, symlink, and corrupt .txn.json in run_dir must all fail
        closed on cmd_create_run(force=True) with ZERO changes to contracts/,
        runs/, outside/, or sentinel."""
        cp, c = self._write_contract("v602.json", contract_id="v602-c", goal="original harmless goal")
        with contextlib.redirect_stdout(io.StringIO()):
            rc0 = self.al.cmd_create_run(
                types.SimpleNamespace(contract=str(cp), run_id="run-v602", force=False))
        self.assertEqual(rc0, 0)
        rd = self.ws / "runs" / "run-v602"

        c["goal"] = "changed harmless goal on refused force call"
        cp.write_text(json.dumps(c, indent=2), encoding="utf-8")

        cases = [
            ("hardlink", lambda p: os.link(self.sentinel, p), ioutil.WorkspacePathError),
            ("symlink", lambda p: os.symlink(self.sentinel, p), ioutil.WorkspacePathError),
            ("corrupt_json", lambda p: p.write_text("{bad-json", encoding="utf-8"), ioutil.WorkspacePathError),
        ]
        for label, setup_fn, exc_type in cases:
            with self.subTest(case=label):
                jpath = rd / ".txn.json"
                if jpath.exists() or jpath.is_symlink():
                    jpath.unlink()
                setup_fn(jpath)
                before = tree_snapshot(self.root)
                with self.assertRaises(exc_type):
                    self.al.cmd_create_run(
                        types.SimpleNamespace(contract=str(cp), run_id="run-v602", force=True))
                after = tree_snapshot(self.root)
                self.assertEqual(after, before, f"tree changed on {label}")
                self.assertEqual(
                    json.loads((self.ws / "contracts" / "v602-c.json").read_text(encoding="utf-8"))["goal"],
                    "original harmless goal",
                )
                jpath.unlink()

    def test_v602_poisoned_contract_or_run_leaf_preflight_refusal_and_legit_force_control(self):
        """Hardlinked contracts/<cid>.json or run leaf is refused before any
        write with full tree unchanged; clean --force succeeds and updates both
        contracts/<cid>.json and runs/<run_id>/."""
        cp, c = self._write_contract("v602-leaf.json", contract_id="v602-leaf", goal="initial leaf goal")
        with contextlib.redirect_stdout(io.StringIO()):
            rc0 = self.al.cmd_create_run(
                types.SimpleNamespace(contract=str(cp), run_id="run-v602-leaf", force=False))
        self.assertEqual(rc0, 0)
        rd = self.ws / "runs" / "run-v602-leaf"

        # 1. Hardlinked run checkpoint.json -> refused before contracts/ write
        c["goal"] = "goal on hardlinked checkpoint"
        cp.write_text(json.dumps(c, indent=2), encoding="utf-8")
        ck_backup = (rd / "checkpoint.json").read_bytes()
        (rd / "checkpoint.json").unlink()
        os.link(self.sentinel, rd / "checkpoint.json")
        before = tree_snapshot(self.root)
        with self.assertRaises(ioutil.WorkspacePathError):
            self.al.cmd_create_run(
                types.SimpleNamespace(contract=str(cp), run_id="run-v602-leaf", force=True))
        self.assertEqual(tree_snapshot(self.root), before)
        (rd / "checkpoint.json").unlink()
        (rd / "checkpoint.json").write_bytes(ck_backup)

        # 2. Hardlinked contracts/<cid>.json -> refused before any write
        cpath_ws = self.ws / "contracts" / "v602-leaf.json"
        c_backup = cpath_ws.read_bytes()
        cpath_ws.unlink()
        os.link(self.sentinel, cpath_ws)
        before2 = tree_snapshot(self.root)
        with self.assertRaises(ioutil.WorkspacePathError):
            self.al.cmd_create_run(
                types.SimpleNamespace(contract=str(cp), run_id="run-v602-leaf", force=True))
        self.assertEqual(tree_snapshot(self.root), before2)
        cpath_ws.unlink()
        cpath_ws.write_bytes(c_backup)

        # 3. Legitimate --force recreate control succeeds
        c["goal"] = "legitimate forced goal"
        cp.write_text(json.dumps(c, indent=2), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            rc_ok = self.al.cmd_create_run(
                types.SimpleNamespace(contract=str(cp), run_id="run-v602-leaf", force=True))
        self.assertEqual(rc_ok, 0)
        self.assertEqual(
            json.loads(cpath_ws.read_text(encoding="utf-8"))["goal"],
            "legitimate forced goal",
        )
        self.assertEqual(
            json.loads((rd / "contract.json").read_text(encoding="utf-8"))["goal"],
            "legitimate forced goal",
        )
        self.assertEqual(self.sentinel.read_text(encoding="utf-8"), "HARMLESS-SENTINEL-B7\n")


if __name__ == "__main__":
    unittest.main()
