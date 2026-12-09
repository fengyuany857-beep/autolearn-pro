#!/usr/bin/env python3
"""Security-hardening tests, round B3.

Same ground rules as tests/test_safe_writes_b2.py: fresh
TemporaryDirectory fixtures, harmless sentinels only, no exploit
samples.

Covers:
 A. domain_txn re-entrancy is thread-bound: another thread blocks on
    the flock, same-thread nesting works, atomic_write_many from a
    non-holder thread is refused.
 B. Crash matrix: real child processes os._exit(73) at the journal
    point (".txn.json") and at the manifest point for every multi-file
    domain op (commit_knowledge, _link_passed_test_to_base,
    cmd_promote, cmd_regress, cmd_revoke + the revoke report rewrite).
    After the next domain op rolls the journal forward, no torn state
    survives: max row revision <= manifest revision.
 C. Stale admission: the promote decision is re-taken on the in-lock
    content (row swapped under the lock -> refused, nothing written).
 D. Locked readers: export_pack / cmd_apply roll a pending journal
    forward before reading.
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import ioutil  # noqa: E402
from core import kpack  # noqa: E402


def _listing(d):
    d = Path(d)
    if not d.exists():
        return None
    return sorted((p.name, "dir" if p.is_dir() and not p.is_symlink()
                   else ("link" if p.is_symlink() else "file"))
                  for p in d.iterdir())


def _rows(d):
    kp = Path(d) / "knowledge.jsonl"
    if not kp.exists():
        return []
    return [json.loads(l) for l in kp.read_text(encoding="utf-8").splitlines()
            if l.strip()]


def _manifest(d):
    return json.loads((Path(d) / "manifest.json").read_text(encoding="utf-8"))


def _fact_unit(kid="k-p1"):
    """A FACT unit that legitimately passes admission via two
    independent tier-2 sources (harmless fixture content)."""
    return {"knowledge_id": kid, "claim": "fixture claim for " + kid,
            "claim_type": "FACT",
            "evidence": [
                {"source": "src-a", "locator": "p.1",
                 "retrieved_at": "2026-01-01", "tier": 2,
                 "url": "https://a.example/x"},
                {"source": "src-b", "locator": "p.2",
                 "retrieved_at": "2026-01-01", "tier": 2,
                 "url": "https://b.example/y"}]}


# Child-process driver: wraps core.ioutil.atomic_write_text so that the
# Nth write whose leaf name matches CRASH_POINT (or any revoke-*.json
# report when CRASH_POINT == "REVOKE_REPORT") terminates the process
# with os._exit(73) BEFORE the write is performed. All prior writes are
# real, so the on-disk state is exactly a mid-transaction crash.
CHILD_SRC = '''
import json, os, sys, types
from pathlib import Path
ROOT = os.environ["B3_ROOT"]
sys.path.insert(0, ROOT)
sys.path.insert(0, str(Path(ROOT) / "bin"))
import core.ioutil as ioutil

POINT = os.environ.get("CRASH_POINT") or None
NTH = int(os.environ.get("CRASH_NTH", "1"))
_seen = {"n": 0}
_real = ioutil.atomic_write_text

def _match(name):
    if POINT == "REVOKE_REPORT":
        return name.startswith("revoke-") and name.endswith(".json")
    return name == POINT

def _wrapped(path, text, *, base=None):
    if POINT and _match(Path(path).name):
        _seen["n"] += 1
        if _seen["n"] == NTH:
            os._exit(73)
    return _real(path, text, base=base)

ioutil.atomic_write_text = _wrapped
import autolearn

dom = os.environ["B3_DOMAIN"]
op = sys.argv[1]
if op == "commit":
    r = autolearn.commit_knowledge(
        dom, {"knowledge_id": "k-c1", "claim": "crash-matrix commit"})
elif op == "link":
    r = autolearn._link_passed_test_to_base(
        dom, {"knowledge_id": "k-1"},
        {"knowledge_id_namespaced": "k-1::t1",
         "knowledge_unit": {"knowledge_id": "k-1::t1",
                            "tests": [{"knowledge_id": "k-1::t1",
                                       "assertion": "a"}]}})
elif op == "promote":
    r = autolearn.cmd_promote(types.SimpleNamespace(
        domain=dom, knowledge_id="k-p1", expected_revision=None,
        evidence_verdicts=None))
elif op == "regress":
    r = autolearn.cmd_regress(types.SimpleNamespace(domain=dom))
elif op == "revoke":
    r = autolearn.cmd_revoke(types.SimpleNamespace(
        domain=dom, knowledge_id="k-r1", reason="crash test"))
else:
    raise SystemExit("unknown op " + op)
print("OP-RESULT " + json.dumps(r))
'''


class _DomainBase(unittest.TestCase):
    """Same CLI-module fixture as test_safe_writes_b2.DomainCmdTests."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="dom-b3-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ws = self.root / "ws"
        (self.ws / "domains").mkdir(parents=True)
        self.addCleanup(ioutil.set_base, ioutil.BASE)
        old_path = sys.path[:]
        prev = {m: sys.modules.get(m) for m in ("autolearn", "immunity")}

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
        sys.modules.pop("autolearn", None)
        sys.modules.pop("immunity", None)
        import autolearn
        self.al = autolearn
        self.child = self.root / "b3_child.py"
        self.child.write_text(CHILD_SRC, encoding="utf-8")

    def _mk_domain(self, name, kid="k-1", **unit_kw):
        u = {"knowledge_id": kid, "claim": "c " + kid}
        u.update(unit_kw)
        res = self.al.commit_knowledge(name, u)
        self.assertTrue(res.get("ok"), res)
        return self.ws / "domains" / name

    def _run_child(self, op, domain, point=None, nth=1):
        env = dict(os.environ)
        env["AUTOLEARN_BASE"] = str(self.ws)
        env["B3_ROOT"] = str(ROOT)
        env["B3_DOMAIN"] = domain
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

    def _roll_forward(self, d):
        """Any domain op rolls a pending journal forward; a bare txn
        is the least mutating one."""
        with ioutil.domain_txn(d, base=self.ws):
            pass

    def _assert_consistent(self, d):
        """Invariant: every row revision <= manifest revision, and no
        journal / staging residue."""
        rows = _rows(d)
        man = _manifest(d)
        revs = [r.get("revision") for r in rows
                if isinstance(r.get("revision"), int)]
        if revs:
            self.assertLessEqual(max(revs), man["revision"],
                                 f"torn state in {d}")
        self.assertFalse((Path(d) / ".txn.json").exists())
        self.assertFalse(list(Path(d).glob(".autolearn-*")))


# ------------------------------------------------------------------ A. threads
class ThreadTxnTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="txn-b3-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir()
        self.d = self.ws / "dom"

    def _counter(self):
        return self.d / "counter.txt"

    def test_two_threads_serialized(self):
        self.d.mkdir()
        self._counter().write_text("0", encoding="utf-8")
        entered = threading.Event()
        res = {}

        def a():
            with ioutil.domain_txn(self.d, base=self.ws):
                res["a_enter"] = time.monotonic()
                entered.set()
                n = int(self._counter().read_text())
                time.sleep(0.3)
                ioutil.atomic_write_text(self._counter(), str(n + 1),
                                         base=self.ws)
                res["a_exit"] = time.monotonic()

        def b():
            self.assertTrue(entered.wait(10))
            with ioutil.domain_txn(self.d, base=self.ws):
                res["b_enter"] = time.monotonic()
                n = int(self._counter().read_text())
                time.sleep(0.05)
                ioutil.atomic_write_text(self._counter(), str(n + 1),
                                         base=self.ws)
                res["b_exit"] = time.monotonic()

        ta = threading.Thread(target=a)
        tb = threading.Thread(target=b)
        ta.start()
        tb.start()
        ta.join(15)
        tb.join(15)
        self.assertFalse(ta.is_alive() or tb.is_alive(), "thread deadlock")
        self.assertEqual(self._counter().read_text(), "2")
        self.assertGreaterEqual(res["b_enter"], res["a_exit"],
                                "B entered while A still held the txn")

    def test_eight_threads_200_increments(self):
        self.d.mkdir()
        self._counter().write_text("0", encoding="utf-8")

        def worker():
            for _ in range(25):
                with ioutil.domain_txn(self.d, base=self.ws):
                    n = int(self._counter().read_text())
                    ioutil.atomic_write_text(self._counter(), str(n + 1),
                                             base=self.ws)

        ts = [threading.Thread(target=worker) for _ in range(8)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(60)
        self.assertFalse(any(t.is_alive() for t in ts), "thread deadlock")
        self.assertEqual(self._counter().read_text(), "200")

    def test_same_thread_nested_txn_and_many(self):
        with ioutil.domain_txn(self.d, base=self.ws):
            with ioutil.domain_txn(self.d, base=self.ws):
                ioutil.atomic_write_many(
                    self.d, {"a.json": '{"n": 1}', "b.json": '{"n": 2}'},
                    base=self.ws)
        self.assertEqual(json.loads((self.d / "a.json").read_text()), {"n": 1})
        self.assertEqual(json.loads((self.d / "b.json").read_text()), {"n": 2})

    def test_many_from_non_holder_thread_refused(self):
        self.d.mkdir()
        f = self.d / "f.txt"
        f.write_text("orig", encoding="utf-8")
        inside = threading.Event()
        release = threading.Event()

        def holder():
            with ioutil.domain_txn(self.d, base=self.ws):
                inside.set()
                release.wait(15)

        t = threading.Thread(target=holder)
        t.start()
        try:
            self.assertTrue(inside.wait(10))
            with self.assertRaises(ioutil.WorkspacePathError):
                ioutil.atomic_write_many(self.d, {"f.txt": "new"},
                                         base=self.ws)
            self.assertEqual(f.read_text(), "orig")
        finally:
            release.set()
            t.join(15)
        self.assertFalse(t.is_alive())


# ------------------------------------------------------------- B. crash matrix
class CrashMatrixTests(_DomainBase):

    def _setup_op(self, op, domain):
        """Fixture rows each op needs, committed in-process."""
        d = self.ws / "domains" / domain
        if op == "commit":
            self._mk_domain(domain, kid="k-base")
        elif op == "link":
            self._mk_domain(domain, kid="k-1")
        elif op == "promote":
            res = self.al.commit_knowledge(domain, _fact_unit("k-p1"))
            self.assertTrue(res.get("ok"), res)
            d = self.ws / "domains" / domain
        elif op == "regress":
            self._mk_domain(domain, kid="k-v1", zone="VALIDATED")
        elif op == "revoke":
            self._mk_domain(domain, kid="k-r1")
        return d

    def _pre_state(self, d):
        return {"rows": _rows(d),
                "manifest": (_manifest(d)
                             if (d / "manifest.json").exists() else None),
                "listing": _listing(d)}

    def _crash(self, op, point, nth=1):
        domain = f"dom-{op}-{point.replace('.', 'd').replace('_', 'u')}-{nth}"
        d = self._setup_op(op, domain)
        before = self._pre_state(d)
        with contextlib.redirect_stdout(io.StringIO()):
            p = self._run_child(op, domain, point=point, nth=nth)
        return d, before, p

    def _check_journal_point(self, d, before, p):
        """Crash at the journal write: full old state, no journal."""
        self.assertEqual(p.returncode, 73, p.stderr[-500:])
        self.assertFalse((d / ".txn.json").exists())
        self.assertFalse(list(d.glob(".autolearn-*")))
        self.assertEqual(_rows(d), before["rows"])
        self.assertEqual(_manifest(d), before["manifest"])

    def _check_manifest_point(self, d, before, p):
        """Crash after journal + knowledge: journal present, torn
        mid-state; the next domain op rolls forward to the complete
        transaction."""
        self.assertEqual(p.returncode, 73, p.stderr[-500:])
        self.assertTrue((d / ".txn.json").exists(),
                        "journal missing after crash at manifest point")
        self._roll_forward(d)
        self._assert_consistent(d)

    # -- commit_knowledge
    def test_commit_crash_journal_point(self):
        d, before, p = self._crash("commit", ".txn.json")
        self._check_journal_point(d, before, p)

    def test_commit_crash_manifest_point(self):
        d, before, p = self._crash("commit", "manifest.json")
        self._check_manifest_point(d, before, p)
        rows = _rows(d)
        self.assertEqual(rows[-1].get("knowledge_id"), "k-c1")
        self.assertEqual(rows[-1].get("revision"),
                         _manifest(d)["revision"])

    def test_commit_duplicate_after_manifest_crash(self):
        """After a manifest-point crash, retrying the same commit is a
        duplicate at the rolled-forward revision; a following commit
        gets a revision strictly above every existing row."""
        domain = "dom-commitdup"
        d = self._setup_op("commit", domain)
        with contextlib.redirect_stdout(io.StringIO()):
            p = self._run_child("commit", domain, point="manifest.json")
        self.assertEqual(p.returncode, 73, p.stderr[-500:])
        self.assertTrue((d / ".txn.json").exists())
        # Retry same commit: the txn rolls forward first, then the
        # duplicate check fires at the recovered manifest revision.
        res = self.al.commit_knowledge(
            domain, {"knowledge_id": "k-c1", "claim": "crash-matrix commit"})
        self.assertTrue(res.get("ok") and res.get("duplicate"), res)
        man = _manifest(d)
        self.assertEqual(res["revision"], man["revision"])
        # A following commit must issue a revision strictly above every
        # existing row revision (no reuse of a consumed revision).
        res2 = self.al.commit_knowledge(
            domain, {"knowledge_id": "k-c2", "claim": "next"})
        self.assertTrue(res2.get("ok") and not res2.get("duplicate"), res2)
        revs = [r["revision"] for r in _rows(d)
                if isinstance(r.get("revision"), int)]
        self.assertGreater(res2["revision"], max(r for r in revs
                                                 if r != res2["revision"]))
        self._assert_consistent(d)

    def test_legacy_torn_reconcile(self):
        """Hand-crafted torn legacy state (rows rev 1,2; manifest rev 1;
        no journal): a same-id retry reports the duplicate at rev 2 and
        reconciles the manifest to 2; the next commit gets 3."""
        domain = "dom-torn"
        d = self.ws / "domains" / domain
        d.mkdir(parents=True)
        (d / "knowledge.jsonl").write_text(
            json.dumps({"knowledge_id": "k-1", "revision": 1,
                        "claim": "a"}) + "\n" +
            json.dumps({"knowledge_id": "k-2", "revision": 2,
                        "claim": "b"}) + "\n", encoding="utf-8")
        (d / "manifest.json").write_text(json.dumps(
            {"domain_id": domain, "version": 1, "revision": 1,
             "status": "CANDIDATE"}), encoding="utf-8")
        res = self.al.commit_knowledge(
            domain, {"knowledge_id": "k-2", "claim": "b"})
        self.assertTrue(res.get("ok") and res.get("duplicate"), res)
        self.assertEqual(res["revision"], 2)
        self.assertEqual(_manifest(d)["revision"], 2)
        res2 = self.al.commit_knowledge(
            domain, {"knowledge_id": "k-3", "claim": "c"})
        self.assertTrue(res2.get("ok") and not res2.get("duplicate"), res2)
        self.assertEqual(res2["revision"], 3)
        self._assert_consistent(d)

    def test_legacy_torn_reconcile_all_rows(self):
        """Rows [k-a rev1, k-b rev3] with manifest rev 2 and no journal:
        a duplicate retry of k-a (the FIRST row, before the highest
        revision row) must still reconcile the manifest to the max row
        revision over ALL rows (=3); the next new commit gets 4."""
        domain = "dom-torn2"
        d = self.ws / "domains" / domain
        d.mkdir(parents=True)
        (d / "knowledge.jsonl").write_text(
            json.dumps({"knowledge_id": "k-a", "revision": 1,
                        "claim": "a"}) + "\n" +
            json.dumps({"knowledge_id": "k-b", "revision": 3,
                        "claim": "b"}) + "\n", encoding="utf-8")
        (d / "manifest.json").write_text(json.dumps(
            {"domain_id": domain, "version": 2, "revision": 2,
             "status": "CANDIDATE"}), encoding="utf-8")
        res = self.al.commit_knowledge(
            domain, {"knowledge_id": "k-a", "claim": "a"})
        self.assertTrue(res.get("ok") and res.get("duplicate"), res)
        self.assertEqual(res["revision"], 1)
        self.assertEqual(_manifest(d)["revision"], 3)
        res2 = self.al.commit_knowledge(
            domain, {"knowledge_id": "k-4", "claim": "d"})
        self.assertTrue(res2.get("ok") and not res2.get("duplicate"), res2)
        self.assertEqual(res2["revision"], 4)
        self._assert_consistent(d)

    # -- _link_passed_test_to_base
    def test_link_crash_journal_point(self):
        d, before, p = self._crash("link", ".txn.json")
        self._check_journal_point(d, before, p)

    def test_link_crash_manifest_point(self):
        d, before, p = self._crash("link", "manifest.json")
        self._check_manifest_point(d, before, p)
        base = next(r for r in _rows(d)
                    if r.get("knowledge_id") == "k-1")
        self.assertIn("practice:k-1", base.get("test_ids") or [])
        self.assertEqual(base.get("validation_status"), "TESTED")

    # -- cmd_promote
    def test_promote_crash_journal_point(self):
        d, before, p = self._crash("promote", ".txn.json")
        self._check_journal_point(d, before, p)
        row = _rows(d)[-1]
        self.assertNotEqual(row.get("zone"), "VALIDATED")

    def test_promote_crash_manifest_point(self):
        d, before, p = self._crash("promote", "manifest.json")
        self._check_manifest_point(d, before, p)
        row = next(r for r in _rows(d)
                   if r.get("knowledge_id") == "k-p1")
        self.assertEqual(row.get("zone"), "VALIDATED")

    # -- cmd_regress
    def test_regress_crash_journal_point(self):
        d, before, p = self._crash("regress", ".txn.json")
        self._check_journal_point(d, before, p)
        self.assertFalse(list(d.glob("regress-*.json")))
        self.assertEqual(_rows(d)[-1].get("zone"), "VALIDATED")

    def test_regress_crash_manifest_point(self):
        d, before, p = self._crash("regress", "manifest.json")
        self._check_manifest_point(d, before, p)
        row = _rows(d)[-1]
        self.assertEqual(row.get("zone"), "CANDIDATE")
        reports = list(d.glob("regress-*.json"))
        self.assertEqual(len(reports), 1)
        rep = json.loads(reports[0].read_text())
        self.assertEqual(rep.get("manifest_revision"),
                         _manifest(d)["revision"])

    # -- cmd_revoke
    def test_revoke_crash_journal_point(self):
        d, before, p = self._crash("revoke", ".txn.json")
        self._check_journal_point(d, before, p)
        self.assertFalse(list(d.glob("revoke-*.json")))
        self.assertEqual(_rows(d)[-1].get("zone"), "CANDIDATE")

    def test_revoke_crash_manifest_point(self):
        d, before, p = self._crash("revoke", "manifest.json")
        self._check_manifest_point(d, before, p)
        row = _rows(d)[-1]
        self.assertEqual(row.get("zone"), "REVOKED")
        reports = list(d.glob("revoke-*.json"))
        self.assertEqual(len(reports), 1)
        rep = json.loads(reports[0].read_text())
        self.assertEqual(rep.get("status"), "regress_pending")
        self.assertEqual(rep.get("manifest_revision"),
                         _manifest(d)["revision"])

    def test_revoke_crash_report_rewrite(self):
        """Crash at the final report rewrite: the transaction already
        committed — report on disk is the pending form, rows+manifest
        are consistently REVOKED, no journal remains."""
        domain = "dom-revoke-rewrite"
        d = self._setup_op("revoke", domain)
        with contextlib.redirect_stdout(io.StringIO()):
            p = self._run_child("revoke", domain,
                                point="REVOKE_REPORT", nth=2)
        self.assertEqual(p.returncode, 73, p.stderr[-500:])
        self._assert_consistent(d)
        self.assertEqual(_rows(d)[-1].get("zone"), "REVOKED")
        reports = list(d.glob("revoke-*.json"))
        self.assertEqual(len(reports), 1)
        rep = json.loads(reports[0].read_text())
        self.assertEqual(rep.get("status"), "regress_pending")
        self.assertEqual(rep.get("regress_summary_after_revoke"),
                         {"status": "pending"})


# ------------------------------------------------------------- C. stale admission
class StaleAdmissionTests(_DomainBase):

    def _promote_args(self, domain):
        return types.SimpleNamespace(domain=domain, knowledge_id="k-p1",
                                     expected_revision=None,
                                     evidence_verdicts=None)

    def test_row_replaced_under_lock_refused(self):
        """The pre-lock evaluation admits the unit; a hook then swaps
        the CANDIDATE row for a harmless no-evidence claim inside the
        lock. The in-lock re-evaluation must refuse: non-zero rc, row
        stays non-VALIDATED with the replacement content, manifest
        revision unchanged, no journal."""
        d = self._mk_domain("dom-stale")
        res = self.al.commit_knowledge("dom-stale", _fact_unit("k-p1"))
        self.assertTrue(res.get("ok"), res)
        man_before = _manifest(d)
        real_txn = ioutil.domain_txn

        @contextlib.contextmanager
        def hooked(ddir, *, base):
            with real_txn(ddir, base=base):
                kp = Path(ddir) / "knowledge.jsonl"
                rows = [json.loads(l) for l in
                        kp.read_text(encoding="utf-8").splitlines()
                        if l.strip()]
                for r in rows:
                    if r.get("knowledge_id") == "k-p1":
                        r["evidence"] = []
                        r["claim"] = "harmless no-evidence replacement"
                kp.write_text("\n".join(json.dumps(r) for r in rows) + "\n",
                              encoding="utf-8")
                yield

        with unittest.mock.patch.object(self.al, "domain_txn", hooked):
            rc = self.al.cmd_promote(self._promote_args("dom-stale"))
        self.assertNotEqual(rc, 0)
        row = next(r for r in _rows(d)
                   if r.get("knowledge_id") == "k-p1")
        self.assertEqual(row.get("claim"), "harmless no-evidence replacement")
        self.assertNotEqual(row.get("zone"), "VALIDATED")
        self.assertEqual(_manifest(d)["revision"], man_before["revision"])
        self.assertFalse((d / ".txn.json").exists())

    def test_imported_from_inserted_under_lock_refused(self):
        d = self._mk_domain("dom-imp")
        res = self.al.commit_knowledge("dom-imp", _fact_unit("k-p1"))
        self.assertTrue(res.get("ok"), res)
        real_txn = ioutil.domain_txn

        @contextlib.contextmanager
        def hooked(ddir, *, base):
            with real_txn(ddir, base=base):
                kp = Path(ddir) / "knowledge.jsonl"
                rows = [json.loads(l) for l in
                        kp.read_text(encoding="utf-8").splitlines()
                        if l.strip()]
                for r in rows:
                    if r.get("knowledge_id") == "k-p1":
                        r["imported_from"] = "pack@1 via p.kpack.zip"
                kp.write_text("\n".join(json.dumps(r) for r in rows) + "\n",
                              encoding="utf-8")
                yield

        buf = io.StringIO()
        with unittest.mock.patch.object(self.al, "domain_txn", hooked):
            with contextlib.redirect_stdout(buf):
                rc = self.al.cmd_promote(self._promote_args("dom-imp"))
        self.assertNotEqual(rc, 0)
        self.assertIn("imported", buf.getvalue())
        row = next(r for r in _rows(d)
                   if r.get("knowledge_id") == "k-p1")
        self.assertNotEqual(row.get("zone"), "VALIDATED")
        self.assertFalse((d / ".txn.json").exists())

    def test_legit_promote_still_works(self):
        d = self._mk_domain("dom-legit")
        res = self.al.commit_knowledge("dom-legit", _fact_unit("k-p1"))
        self.assertTrue(res.get("ok"), res)
        rev_before = _manifest(d)["revision"]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = self.al.cmd_promote(self._promote_args("dom-legit"))
        self.assertEqual(rc, 0, buf.getvalue())
        out = json.loads(buf.getvalue())
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(out.get("revision"), rev_before + 1)
        row = next(r for r in _rows(d)
                   if r.get("knowledge_id") == "k-p1")
        self.assertEqual(row.get("zone"), "VALIDATED")
        self.assertEqual(_manifest(d)["revision"], rev_before + 1)
        self.assertFalse((d / ".txn.json").exists())


# ------------------------------------------------------------- D. locked readers
class LockedReaderTests(_DomainBase):

    def _crash_commit_at_manifest(self, domain="dom-reader"):
        d = self._setup_op_helper(domain)
        with contextlib.redirect_stdout(io.StringIO()):
            p = self._run_child("commit", domain, point="manifest.json")
        self.assertEqual(p.returncode, 73, p.stderr[-500:])
        self.assertTrue((d / ".txn.json").exists())
        return d

    def _setup_op_helper(self, domain):
        self._mk_domain(domain, kid="k-base")
        return self.ws / "domains" / domain

    def test_export_pack_rolls_forward(self):
        d = self._crash_commit_at_manifest("dom-reader-x")
        out = self.root / "x.kpack.zip"
        rep = kpack.export_pack("dom-reader-x", out)
        self._assert_consistent(d)
        import zipfile
        with zipfile.ZipFile(out) as z:
            rows = [json.loads(l) for l in
                    z.read("knowledge.jsonl").decode().splitlines() if l.strip()]
            man = json.loads(z.read("manifest.json").decode())
        self.assertEqual(rows[-1].get("knowledge_id"), "k-c1")
        self.assertEqual(man.get("source_revision"), _manifest(d)["revision"])
        self.assertEqual(rep.get("source_revision"), _manifest(d)["revision"])

    def test_cmd_apply_rolls_forward(self):
        d = self._crash_commit_at_manifest("dom-reader-a")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = self.al.cmd_apply(types.SimpleNamespace(
                domain="dom-reader-a", terms=["zzz-no-match"], task="t"))
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self._assert_consistent(d)
        self.assertEqual(out.get("revision"), _manifest(d)["revision"])

    def test_export_absent_domain_not_created(self):
        out = self.root / "ghost.kpack.zip"
        kpack.export_pack("dom-ghost", out)
        self.assertFalse((self.ws / "domains" / "dom-ghost").exists())

    def _recursive_listing(self, root):
        root = Path(root)
        return sorted(str(p.relative_to(root)) +
                      ("/" if p.is_dir() and not p.is_symlink()
                       else ("@" if p.is_symlink() else ""))
                      for p in root.rglob("*"))

    def test_export_pack_bad_domain_id_writes_nowhere(self):
        """An invalid / traversal domain id is refused before any lock
        or write — the whole temp tree is byte-for-byte unchanged."""
        before = self._recursive_listing(self.root)
        for bad in ("../x", "a/b", "a\\b", ".", "..", ""):
            with self.subTest(bad=bad):
                try:
                    kpack.export_pack(bad, self.root / "bad.kpack.zip")
                except Exception:
                    pass
        self.assertEqual(self._recursive_listing(self.root), before)


if __name__ == "__main__":
    unittest.main()
