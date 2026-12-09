#!/usr/bin/env python3
"""Security-hardening tests, round B4.

Same ground rules as tests/test_txn_b3.py: fresh TemporaryDirectory
fixtures, harmless sentinels only, no exploit samples.

Covers the retry-after-crash window fixed in B4: cmd_promote and
cmd_revoke used to return a pre-lock duplicate verdict, so a retry of a
transaction that crashed at the manifest point reported success while
the journal stayed unrecovered and the manifest stayed torn. Every
duplicate verdict is now decided inside domain_txn — the retry rolls a
pending journal forward first, and the output reports
``recovered_journal`` and the committed manifest revision.

Cases:
 A. promote crash at the manifest point -> same-command retry recovers.
 B. revoke crash at the manifest point -> same-command retry recovers;
    the pending regress report is reported, never rewritten.
 C. promote/revoke crash at the journal point -> the retry outcome is
    recorded truthfully.
 D. Legit duplicates without any crash report recovered_journal false
    and write nothing.
 E. Legit first-time promote and revoke still work.
 F. A duplicate over a poisoned (linked) journal fails closed.
 G. Full-tree re-runs of the b3 rejection cases (b3 used only partial
    evidence) plus the b4 pre-lock refusals.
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
import time
import types
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import ioutil  # noqa: E402
from core import kpack  # noqa: E402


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


# Child-process driver (copied from test_txn_b3.py — test modules are
# never imported): wraps core.ioutil.atomic_write_text so that the Nth
# write whose leaf name matches CRASH_POINT terminates the process with
# os._exit(73) BEFORE the write is performed. All prior writes are real,
# so the on-disk state is exactly a mid-transaction crash.
CHILD_SRC = '''
import json, os, sys, types
from pathlib import Path
ROOT = os.environ["B4_ROOT"]
sys.path.insert(0, ROOT)
sys.path.insert(0, str(Path(ROOT) / "bin"))
import core.ioutil as ioutil

POINT = os.environ.get("CRASH_POINT") or None
NTH = int(os.environ.get("CRASH_NTH", "1"))
_seen = {"n": 0}
_real = ioutil.atomic_write_text

def _match(name):
    return name == POINT

def _wrapped(path, text, *, base=None):
    if POINT and _match(Path(path).name):
        _seen["n"] += 1
        if _seen["n"] == NTH:
            os._exit(73)
    return _real(path, text, base=base)

ioutil.atomic_write_text = _wrapped
import autolearn

dom = os.environ["B4_DOMAIN"]
op = sys.argv[1]
if op == "promote":
    r = autolearn.cmd_promote(types.SimpleNamespace(
        domain=dom, knowledge_id="k-p1", expected_revision=None,
        evidence_verdicts=None))
elif op == "revoke":
    r = autolearn.cmd_revoke(types.SimpleNamespace(
        domain=dom, knowledge_id="k-r1", reason="crash test"))
else:
    raise SystemExit("unknown op " + op)
print("OP-RESULT " + json.dumps(r))
'''


class _DomainBase(unittest.TestCase):
    """Same CLI-module fixture as test_txn_b3._DomainBase."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="dom-b4-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ws = self.root / "ws"
        (self.ws / "domains").mkdir(parents=True)
        self.outside = self.root / "outside"
        self.outside.mkdir()
        self.sentinel = self.outside / "sentinel.txt"
        self.sentinel.write_text("sentinel\n", encoding="utf-8")
        # Command output artifacts that a legitimately-executing code
        # path creates (e.g. an export zip for an absent domain) go here
        # — outside every snapshot root.
        out_tmp = tempfile.TemporaryDirectory(prefix="b4-out-")
        self.addCleanup(out_tmp.cleanup)
        self.outdir = Path(out_tmp.name)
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
        self.child = self.root / "b4_child.py"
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
        env["B4_ROOT"] = str(ROOT)
        env["B4_DOMAIN"] = domain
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

    def _call(self, fn, **kw):
        """Call a cmd_* in-process with captured stdout; returns
        (rc, parsed-first-JSON-line-or-None, raw)."""
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = fn(types.SimpleNamespace(**kw))
        raw = buf.getvalue()
        try:
            out = json.loads(raw)
        except json.JSONDecodeError:
            out = None
            for line in raw.splitlines():
                line = line.strip()
                if line.startswith("{"):
                    try:
                        out = json.loads(line)
                        break
                    except json.JSONDecodeError:
                        continue
        return rc, out, raw

    def _promote(self, domain):
        return self._call(self.al.cmd_promote, domain=domain,
                          knowledge_id="k-p1", expected_revision=None,
                          evidence_verdicts=None)

    def _revoke(self, domain, kid="k-r1"):
        return self._call(self.al.cmd_revoke, domain=domain,
                          knowledge_id=kid, reason="retry test")

    def _crash(self, op, domain, point):
        with contextlib.redirect_stdout(io.StringIO()):
            return self._run_child(op, domain, point=point)

    def _init_first_run(self):
        """Initialize self.ws through the real first-run gate (decision=no)
        so child `regress` invocations invoked by cmd_revoke can genuinely
        succeed rather than being refused by the first-run gate."""
        env = dict(os.environ)
        env["LC_ALL"] = "en_US.UTF-8"
        env["LANG"] = "en_US.UTF-8"
        p = subprocess.run(
            [sys.executable, str(ROOT / "bin" / "autolearn.py"),
             "--workspace", str(self.ws), "first-run", "--lang", "en"],
            input="no\n", capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)


# ------------------------------------------------------- A/B. retry recovery
class RetryRecoveryTests(_DomainBase):

    def test_promote_retry_after_manifest_crash(self):
        """Entry point: cmd_promote retried in-process after a real child
        crashed at the manifest write. State category: journal recovery
        completed by retry."""
        domain = "dom-p-retry"
        d = self.ws / "domains" / domain
        res = self.al.commit_knowledge(domain, _fact_unit("k-p1"))
        self.assertTrue(res.get("ok"), res)
        p = self._crash("promote", domain, "manifest.json")
        self.assertEqual(p.returncode, 73, p.stderr[-500:])
        self.assertTrue((d / ".txn.json").exists())
        self.assertEqual(_manifest(d)["revision"], 1)

        rc, out, raw = self._promote(domain)
        self.assertEqual(rc, 0, raw)
        self.assertTrue(out["ok"] and out["duplicate"], out)
        self.assertTrue(out["recovered_journal"], out)
        self.assertEqual(out["revision"], 2, out)
        self.assertEqual(_manifest(d)["revision"], 2)
        self.assertFalse((d / ".txn.json").exists())
        row = next(r for r in _rows(d) if r["knowledge_id"] == "k-p1")
        self.assertEqual(row["zone"], "VALIDATED")

        # A second retry is a plain duplicate: it must not touch the
        # tree at all (.lock is only flocked — metadata unchanged).
        before = tree_snapshot(self.root)
        rc, out, raw = self._promote(domain)
        self.assertEqual(rc, 0, raw)
        self.assertTrue(out["ok"] and out["duplicate"], out)
        self.assertFalse(out["recovered_journal"], out)
        self.assertEqual(out["revision"], 2, out)
        self.assertEqual(tree_snapshot(self.root), before)

    def test_revoke_retry_after_manifest_crash(self):
        """Entry point: cmd_revoke retried in-process after a real child
        crashed at the manifest write. State category: revoke
        post-regress pending (not completed by duplicate)."""
        domain = "dom-r-retry"
        d = self._mk_domain(domain, kid="k-r1")
        p = self._crash("revoke", domain, "manifest.json")
        self.assertEqual(p.returncode, 73, p.stderr[-500:])
        self.assertTrue((d / ".txn.json").exists())
        self.assertEqual(_manifest(d)["revision"], 1)

        rc, out, raw = self._revoke(domain)
        self.assertEqual(rc, 0, raw)
        self.assertTrue(out["ok"] and out["duplicate"], out)
        self.assertTrue(out["recovered_journal"], out)
        self.assertEqual(out["revision"], 2, out)
        self.assertEqual(_manifest(d)["revision"], 2)
        self.assertFalse((d / ".txn.json").exists())
        row = next(r for r in _rows(d) if r["knowledge_id"] == "k-r1")
        self.assertEqual(row["zone"], "REVOKED")
        reports = sorted(dd.name for dd in d.iterdir()
                         if dd.name.startswith("revoke-k-r1-")
                         and dd.name.endswith(".json"))
        self.assertEqual(len(reports), 1)
        self.assertEqual(out["pending_reports"], reports, out)
        self.assertEqual(out["regress_status"], "pending", out)
        self.assertEqual(out["unreadable_reports"], [], out)
        rep = json.loads((d / reports[0]).read_text(encoding="utf-8"))
        self.assertEqual(rep["status"], "regress_pending")

        # A second retry is a plain duplicate: the whole tree —
        # including the still-pending report — is byte-identical.
        before = tree_snapshot(self.root)
        rc, out, raw = self._revoke(domain)
        self.assertEqual(rc, 0, raw)
        self.assertTrue(out["ok"] and out["duplicate"], out)
        self.assertFalse(out["recovered_journal"], out)
        self.assertEqual(out["regress_status"], "pending", out)
        self.assertEqual(tree_snapshot(self.root), before)


# ------------------------------------------------------- C. journal-point retry
class JournalPointRetryTests(_DomainBase):
    """The b3 crash harness's ".txn.json" point exits BEFORE the journal
    write: the crash leaves full pre-transaction state (no journal, rows
    and manifest untouched). Recorded outcome: the same-command retry is
    NOT a duplicate — it completes the operation fresh, ok non-
    duplicate, and leaves the converged post-transaction state."""

    def test_promote_retry_after_journal_point_crash(self):
        """Entry point: cmd_promote retried after a child crashed at the
        journal write. State category: journal recovery completed by
        retry — recorded: no journal existed to recover (recovered_
        journal absent); the retry completed fresh, ok non-duplicate."""
        domain = "dom-p-jpt"
        d = self.ws / "domains" / domain
        res = self.al.commit_knowledge(domain, _fact_unit("k-p1"))
        self.assertTrue(res.get("ok"), res)
        p = self._crash("promote", domain, ".txn.json")
        self.assertEqual(p.returncode, 73, p.stderr[-500:])
        self.assertFalse((d / ".txn.json").exists())

        rc, out, raw = self._promote(domain)
        self.assertEqual(rc, 0, raw)
        self.assertTrue(out["ok"], out)
        self.assertFalse(out.get("duplicate"), out)
        self.assertEqual(_manifest(d)["revision"], 2)
        self.assertFalse((d / ".txn.json").exists())
        row = next(r for r in _rows(d) if r["knowledge_id"] == "k-p1")
        self.assertEqual(row["zone"], "VALIDATED")

    def test_revoke_retry_after_journal_point_crash(self):
        """Entry point: cmd_revoke retried after a child crashed at the
        journal write. State category: journal recovery completed by
        retry — recorded: no journal existed to recover; the retry
        completed fresh (ok non-duplicate, report completed by the
        real regress child)."""
        domain = "dom-r-jpt"
        self._init_first_run()
        d = self._mk_domain(domain, kid="k-r1")
        p = self._crash("revoke", domain, ".txn.json")
        self.assertEqual(p.returncode, 73, p.stderr[-500:])
        self.assertFalse((d / ".txn.json").exists())

        rc, out, raw = self._revoke(domain)
        self.assertEqual(rc, 0, raw)
        self.assertTrue(out["ok"], out)
        self.assertFalse(out.get("duplicate"), out)
        self.assertEqual(_manifest(d)["revision"], 2)
        self.assertFalse((d / ".txn.json").exists())
        row = next(r for r in _rows(d) if r["knowledge_id"] == "k-r1")
        self.assertEqual(row["zone"], "REVOKED")
        reps = list(d.glob("revoke-k-r1-*.json"))
        self.assertEqual(len(reps), 1)
        self.assertEqual(json.loads(reps[0].read_text())["status"],
                         "complete")


# ------------------------------------------------------- D/E. no-crash paths
class LegitDuplicateTests(_DomainBase):

    def test_promote_duplicate_no_crash(self):
        """Entry point: cmd_promote on an already-VALIDATED unit.
        State category: duplicate success (no recovery needed).
        The refusal-free duplicate legitimately acquires the domain
        lock, so .lock is already present from the first promote's
        transaction before the "before" snapshot is taken."""
        domain = "dom-p-dup"
        d = self.ws / "domains" / domain
        res = self.al.commit_knowledge(domain, _fact_unit("k-p1"))
        self.assertTrue(res.get("ok"), res)
        rc, out, raw = self._promote(domain)
        self.assertEqual(rc, 0, raw)
        self.assertTrue(out["ok"], out)

        before = tree_snapshot(self.root)
        rc, out, raw = self._promote(domain)
        self.assertEqual(rc, 0, raw)
        self.assertTrue(out["ok"] and out["duplicate"], out)
        self.assertFalse(out["recovered_journal"], out)
        self.assertEqual(out["revision"], _manifest(d)["revision"], out)
        self.assertEqual(tree_snapshot(self.root), before)

    def test_revoke_duplicate_no_crash(self):
        """Entry point: cmd_revoke on an already-REVOKED unit after a
        complete revoke (report status "complete"). State category:
        duplicate success (no recovery needed)."""
        domain = "dom-r-dup"
        self._init_first_run()
        d = self._mk_domain(domain, kid="k-r1")
        rc, out, raw = self._revoke(domain)
        self.assertEqual(rc, 0, raw)
        reps = list(d.glob("revoke-k-r1-*.json"))
        self.assertEqual(len(reps), 1)
        self.assertEqual(json.loads(reps[0].read_text())["status"],
                         "complete")

        before = tree_snapshot(self.root)
        rc, out, raw = self._revoke(domain)
        self.assertEqual(rc, 0, raw)
        self.assertTrue(out["ok"] and out["duplicate"], out)
        self.assertFalse(out["recovered_journal"], out)
        self.assertEqual(out["pending_reports"], [], out)
        self.assertEqual(out["regress_status"], "none_pending", out)
        self.assertEqual(out["revision"], _manifest(d)["revision"], out)
        self.assertEqual(tree_snapshot(self.root), before)

    def test_legit_first_time_promote_and_revoke(self):
        """Entry point: first-time cmd_promote and cmd_revoke (no prior
        state). State category: duplicate success (no recovery needed)
        — control: the ordinary path still works and increments the
        manifest revision; the revoke report is completed by regress."""
        domain = "dom-legit"
        d = self.ws / "domains" / domain
        res = self.al.commit_knowledge(domain, _fact_unit("k-p1"))
        self.assertTrue(res.get("ok"), res)
        rev_before = _manifest(d)["revision"]
        rc, out, raw = self._promote(domain)
        self.assertEqual(rc, 0, raw)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["revision"], rev_before + 1, out)

        domain2 = "dom-legit-r"
        self._init_first_run()
        d2 = self._mk_domain(domain2, kid="k-r1")
        rev_before = _manifest(d2)["revision"]
        rc, out, raw = self._revoke(domain2)
        self.assertEqual(rc, 0, raw)
        rep = out.get("report") or {}
        self.assertEqual(rep.get("status"), "complete", out)
        self.assertEqual(_manifest(d2)["revision"], rev_before + 1)


# ------------------------------------------------------- F. poisoned journal
class PoisonedJournalDuplicateTests(_DomainBase):

    def test_promote_duplicate_poisoned_journal_fails_closed(self):
        """Entry point: cmd_promote duplicate with a hard-linked
        .txn.json. State category: refusal unchanged — the duplicate
        verdict now needs the lock, recover_txn refuses the unverifiable
        journal, nothing is written, the sentinel is untouched."""
        domain = "dom-p-pois"
        d = self.ws / "domains" / domain
        res = self.al.commit_knowledge(domain, _fact_unit("k-p1"))
        self.assertTrue(res.get("ok"), res)
        rc, out, raw = self._promote(domain)
        self.assertEqual(rc, 0, raw)
        os.link(self.sentinel, d / ".txn.json")
        before = tree_snapshot(self.root)
        with self.assertRaises(ioutil.WorkspacePathError):
            self._promote(domain)
        self.assertEqual(tree_snapshot(self.root), before)

    def test_revoke_duplicate_poisoned_journal_fails_closed(self):
        """Entry point: cmd_revoke duplicate with a hard-linked
        .txn.json. State category: refusal unchanged — the journal
        preflight / recovery refuses, nothing is written, the sentinel
        is untouched."""
        domain = "dom-r-pois"
        self._init_first_run()
        d = self._mk_domain(domain, kid="k-r1")
        rc, out, raw = self._revoke(domain)
        self.assertEqual(rc, 0, raw)
        os.link(self.sentinel, d / ".txn.json")
        before = tree_snapshot(self.root)
        with self.assertRaises(ioutil.WorkspacePathError):
            self._revoke(domain)
        self.assertEqual(tree_snapshot(self.root), before)


# ------------------------------------------------------- G. full-snapshot refusals
class FullSnapshotRefusalTests(_DomainBase):
    """The b3 rejection cases re-run against tree_snapshot: b3 judged
    them on partial evidence (row content, manifest revision, journal
    absence); here the ENTIRE temp workspace must be lstat-identical."""

    def _prime_lock(self, d):
        """If a refused path legitimately acquires the domain lock the
        first flock creates .lock; open one empty domain_txn so the
        'before' snapshot already contains it."""
        with ioutil.domain_txn(d, base=self.ws):
            pass

    def test_row_replaced_under_lock_refused(self):
        """Entry point: cmd_promote whose in-lock row set was swapped by
        a hook. State category: refusal unchanged. Snapshot is taken
        right after the in-lock injection and compared at return —
        exactly like b3, but the whole tree."""
        d = self._mk_domain("dom-stale")
        res = self.al.commit_knowledge("dom-stale", _fact_unit("k-p1"))
        self.assertTrue(res.get("ok"), res)
        snap = {}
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
                snap["before"] = tree_snapshot(self.root)
                yield

        with unittest.mock.patch.object(self.al, "domain_txn", hooked):
            with contextlib.redirect_stdout(io.StringIO()):
                rc = self.al.cmd_promote(types.SimpleNamespace(
                    domain="dom-stale", knowledge_id="k-p1",
                    expected_revision=None, evidence_verdicts=None))
        self.assertNotEqual(rc, 0)
        self.assertEqual(tree_snapshot(self.root), snap["before"])

    def test_imported_from_inserted_under_lock_refused(self):
        """Entry point: cmd_promote whose in-lock row was marked
        imported_from by a hook. State category: refusal unchanged —
        snapshot after the in-lock injection equals the tree at return."""
        d = self._mk_domain("dom-imp")
        res = self.al.commit_knowledge("dom-imp", _fact_unit("k-p1"))
        self.assertTrue(res.get("ok"), res)
        snap = {}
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
                snap["before"] = tree_snapshot(self.root)
                yield

        with unittest.mock.patch.object(self.al, "domain_txn", hooked):
            with contextlib.redirect_stdout(io.StringIO()):
                rc = self.al.cmd_promote(types.SimpleNamespace(
                    domain="dom-imp", knowledge_id="k-p1",
                    expected_revision=None, evidence_verdicts=None))
        self.assertNotEqual(rc, 0)
        self.assertEqual(tree_snapshot(self.root), snap["before"])

    def test_many_from_non_holder_thread_refused(self):
        """Entry point: ioutil.atomic_write_many called from a thread
        that does not hold the domain transaction. State category:
        refusal unchanged — full tree snapshot identical."""
        d = self.ws / "dom-thread"
        d.mkdir()
        f = d / "f.txt"
        f.write_text("orig", encoding="utf-8")
        inside = threading.Event()
        release = threading.Event()

        def holder():
            with ioutil.domain_txn(d, base=self.ws):
                inside.set()
                release.wait(15)

        t = threading.Thread(target=holder)
        t.start()
        try:
            self.assertTrue(inside.wait(10))
            before = tree_snapshot(self.root)
            with self.assertRaises(ioutil.WorkspacePathError):
                ioutil.atomic_write_many(d, {"f.txt": "new"},
                                         base=self.ws)
            self.assertEqual(tree_snapshot(self.root), before)
        finally:
            release.set()
            t.join(15)
        self.assertFalse(t.is_alive())

    def test_export_pack_bad_domain_id_writes_nowhere(self):
        """Entry point: kpack.export_pack with each invalid/traversal
        domain id. State category: refusal unchanged — the whole temp
        tree is lstat-identical."""
        before = tree_snapshot(self.root)
        for bad in ("../x", "a/b", "a\\b", ".", "..", ""):
            with self.subTest(bad=bad):
                try:
                    kpack.export_pack(bad, self.root / "bad.kpack.zip")
                except Exception:
                    pass
        self.assertEqual(tree_snapshot(self.root), before)

    def test_export_absent_domain_not_created(self):
        """Entry point: kpack.export_pack for a domain that does not
        exist. Absent-domain export succeeds with an empty pack written
        to self.outdir (outside the snapshot roots); the protection
        verified here is that the missing domain directory is never
        created and the workspace tree is lstat-identical."""
        before = tree_snapshot(self.root)
        kpack.export_pack("dom-ghost", self.outdir / "ghost.kpack.zip")
        self.assertFalse((self.ws / "domains" / "dom-ghost").exists())
        self.assertEqual(tree_snapshot(self.root), before)

    def test_promote_prelock_refusal_full_snapshot(self):
        """Entry point: cmd_promote on a bare claim (admission refusal
        decided pre-lock). State category: refusal unchanged — no lock,
        no write; .lock already exists from the setup commit."""
        d = self._mk_domain("dom-pref")
        before = tree_snapshot(self.root)
        with contextlib.redirect_stdout(io.StringIO()):
            rc = self.al.cmd_promote(types.SimpleNamespace(
                domain="dom-pref", knowledge_id="k-1",
                expected_revision=None, evidence_verdicts=None))
        self.assertEqual(rc, 2)
        self.assertEqual(tree_snapshot(self.root), before)

    def test_revoke_unit_not_found_full_snapshot(self):
        """Entry point: cmd_revoke for a knowledge id that does not
        exist (pre-lock refusal). State category: refusal unchanged."""
        self._mk_domain("dom-rnf")
        before = tree_snapshot(self.root)
        with contextlib.redirect_stdout(io.StringIO()):
            rc = self.al.cmd_revoke(types.SimpleNamespace(
                domain="dom-rnf", knowledge_id="nope", reason="x"))
        self.assertEqual(rc, 2)
        self.assertEqual(tree_snapshot(self.root), before)


if __name__ == "__main__":
    unittest.main()
