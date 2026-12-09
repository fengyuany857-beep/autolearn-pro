#!/usr/bin/env python3
"""Security-hardening tests, round B2 (domain transaction + staged writes).

Same ground rules as tests/test_safe_writes.py: every fixture is a fresh
TemporaryDirectory, every sentinel lives OUTSIDE the workspace, refusal is
judged by sentinel bytes+sha256+(mode,size,mtime_ns,ino,nlink) unchanged
AND the directory listing unchanged — never by exit code alone.

Covers:
 1. atomic_write_many journal roll-forward after an injected failure at
    each commit point; corrupt journal fails closed; entries outside
    domain_txn are refused.
 2. Real multiprocess mixing of import_pack and commit_knowledge on one
    domain: every committed unit present, revision == successful ops,
    no stray .txn.json / .autolearn-*.
 3. Rejected import_pack leaves sentinel + domain listing identical for
    linked manifest/knowledge/evidence/.lock/.txn.json, symlinked
    domain dir, revision conflict and malformed pack.
 4. Per-entry regression matrix: ingest (local/paper/video/audio with
    fake tools), bootstrap layout, export_pack, freeze_corpus_snapshot,
    intent output, doctor --out + knowledge probe, json_out writers,
    XML helper, check_isolation copy, and the domain cmd paths.
"""
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import types
import unittest
import unittest.mock
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import ioutil  # noqa: E402
from core import kpack  # noqa: E402


def _snap(path):
    st = path.stat()
    data = path.read_bytes()
    return {"bytes": data, "sha256": hashlib.sha256(data).hexdigest(),
            "st_mode": st.st_mode, "st_size": st.st_size,
            "st_mtime_ns": st.st_mtime_ns, "st_ino": st.st_ino,
            "st_nlink": st.st_nlink}


def _lsnap(path):
    """Link-aware snapshot: a symlink's metadata is its own (lstat) plus
    its target string — the sentinel behind it is snapshotted by _snap
    separately."""
    st = path.lstat()
    return {"mode": st.st_mode, "is_link": path.is_symlink(),
            "target": os.readlink(path) if path.is_symlink() else None}


def _listing(d):
    """Sorted names of a directory's entries (type-tagged)."""
    d = Path(d)
    if not d.exists():
        return None
    return sorted((p.name, "dir" if p.is_dir() and not p.is_symlink()
                   else ("link" if p.is_symlink() else "file"))
                  for p in d.iterdir())


def _pack(dirpath, units=(), revocations=(), kind="light", name="p.kpack.zip"):
    members = {
        "knowledge.jsonl": "".join(json.dumps(u, ensure_ascii=False) + "\n"
                                   for u in units).encode(),
        "revocations.json": json.dumps(list(revocations)).encode(),
    }
    if kind == "full":
        members["seeds.json"] = b"[]"
        members["passed_tests.json"] = b"[]"
    manifest = {"format": "autolearn-kpack", "format_version": 1,
                "package_kind": kind, "domain_id": "src-domain",
                "source_revision": 1, "unit_count": len(units),
                "revoked_ids": [r["knowledge_id"] for r in revocations],
                "files": {n: hashlib.sha256(b).hexdigest()
                          for n, b in members.items()}}
    members["manifest.json"] = json.dumps(manifest, sort_keys=True).encode()
    p = Path(dirpath) / name
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in members.items():
            z.writestr(n, b)
    return p


def _unit(kid, zone="CANDIDATE", **kw):
    u = {"knowledge_id": kid, "domain_id": "src-domain",
         "claim": f"claim {kid}", "zone": zone,
         "evidence_ids": [], "test_ids": []}
    u.update(kw)
    return u


class TxnTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="txn-b2-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir()
        self.d = self.ws / "dom"
        self.sentinel = self.root / "sentinel.txt"
        self.sentinel.write_text("sentinel\n", encoding="utf-8")

    def _entries(self):
        return {"manifest.json": '{"revision": 9}\n',
                "knowledge.jsonl": '{"knowledge_id": "k-1"}\n',
                "imported_pack_evidence.json": '{"seeds": []}\n'}

    def test_many_requires_txn(self):
        with self.assertRaises(ioutil.WorkspacePathError):
            ioutil.atomic_write_many(self.d, self._entries(), base=self.ws)
        self.assertFalse(self.d.exists())

    def test_many_rejects_bad_leaf_names(self):
        for bad in ("../x", "a/b", ".", "..", "", "x\x00y"):
            with self.subTest(bad=bad), self.assertRaises(ioutil.WorkspacePathError):
                with ioutil.domain_txn(self.d, base=self.ws):
                    ioutil.atomic_write_many(self.d, {bad: "x"}, base=self.ws)

    def test_commit_then_no_journal(self):
        with ioutil.domain_txn(self.d, base=self.ws):
            ioutil.atomic_write_many(self.d, self._entries(), base=self.ws)
        self.assertEqual(_listing(self.d),
                         [(".lock", "file"), ("imported_pack_evidence.json", "file"),
                          ("knowledge.jsonl", "file"), ("manifest.json", "file")])

    def _crash_during_apply(self, fail_after_entries=None, fail_unlink=False):
        """Run atomic_write_many with a failure injected: after
        `fail_after_entries` applied entries (0 = right after the journal
        write), or in the final journal unlink when fail_unlink."""
        if fail_after_entries is None:
            fail_after_entries = 1000
        calls = {"n": 0}
        real_write = ioutil.atomic_write_text

        def flaky_write(path, text, *, base=None):
            calls["n"] += 1
            if calls["n"] > 1 + fail_after_entries:
                raise OSError("injected apply failure")
            return real_write(path, text, base=base)

        def flaky_unlink(path, *, base=None):
            raise OSError("injected unlink failure")

        target, fn = ("safe_unlink", flaky_unlink) if fail_unlink \
            else ("atomic_write_text", flaky_write)
        with unittest.mock.patch.object(ioutil, target, fn):
            with self.assertRaises(OSError):
                with ioutil.domain_txn(self.d, base=self.ws):
                    ioutil.atomic_write_many(self.d, self._entries(),
                                             base=self.ws)
        self.assertTrue((self.d / ".txn.json").exists())

    def test_roll_forward_after_each_crash_point(self):
        for label, kw in (("after journal", dict(fail_after_entries=0)),
                          ("after first entry", dict(fail_after_entries=1)),
                          ("before journal unlink", dict(fail_unlink=True))):
            with self.subTest(point=label):
                self.d.mkdir(exist_ok=True)
                for p in self.d.iterdir():
                    p.unlink()
                self._crash_during_apply(**kw)
                # Next domain op recovers: files converge, journal gone.
                with ioutil.domain_txn(self.d, base=self.ws):
                    pass
                for name, want in self._entries().items():
                    self.assertEqual((self.d / name).read_text(), want, label)
                self.assertFalse((self.d / ".txn.json").exists())
                self.assertEqual(list(self.d.glob(".autolearn-*")), [])

    def test_corrupt_journal_fails_closed(self):
        self.d.mkdir()
        (self.d / "knowledge.jsonl").write_text("orig\n", encoding="utf-8")
        ksnap = _snap(self.d / "knowledge.jsonl")
        for bad in (b"not json", b'{"version":1,"entries":[{"name":"../x","sha256":"x","text":"x"}]}',
                    b'{"version":1,"entries":[{"name":"a.txt","sha256":"deadbeef","text":"x"}]}',
                    b'{"version":2,"entries":[]}'):
            (self.d / ".txn.json").write_bytes(bad)
            with self.subTest(bad=bad[:30]), self.assertRaises(ioutil.WorkspacePathError):
                with ioutil.domain_txn(self.d, base=self.ws):
                    pass
            self.assertEqual(_snap(self.d / "knowledge.jsonl"), ksnap)
            self.assertTrue((self.d / ".txn.json").exists())  # left for review
        (self.d / ".txn.json").unlink()
        with ioutil.domain_txn(self.d, base=self.ws):
            pass
        self.assertFalse((self.d / ".txn.json").exists())

    def test_linked_journal_fails_closed(self):
        self.d.mkdir()
        (self.d / ".txn.json").symlink_to(self.sentinel)
        snap = _snap(self.sentinel)
        with self.assertRaises(ioutil.WorkspacePathError):
            with ioutil.domain_txn(self.d, base=self.ws):
                pass
        self.assertEqual(_snap(self.sentinel), snap)
        self.assertTrue((self.d / ".txn.json").is_symlink())

    def test_reentrant_txn_no_deadlock(self):
        with ioutil.domain_txn(self.d, base=self.ws):
            with ioutil.domain_txn(self.d, base=self.ws):
                ioutil.atomic_write_many(self.d, {"a.txt": "x"}, base=self.ws)
        self.assertEqual((self.d / "a.txt").read_text(), "x")


class ImportRejectionTests(unittest.TestCase):
    """Rejected import_pack: sentinel + domain listing byte-identical."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="imp-b2-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ws = self.root / "ws"
        (self.ws / "domains").mkdir(parents=True)
        (self.ws / "seeds").mkdir()
        self.sibling = self.root / "outside"
        self.sibling.mkdir()
        self.sentinel = self.sibling / "sentinel"
        self.sentinel.write_text("sentinel\n", encoding="utf-8")
        self.addCleanup(ioutil.set_base, ioutil.BASE)
        ioutil.set_base(str(self.ws))
        self.pack = _pack(self.root, units=[_unit("k-imp-1")])

    def _domain_with(self, leaf, how):
        d = self.ws / "domains" / "dom-x"
        d.mkdir()
        link = d / leaf
        if how == "symlink":
            link.symlink_to(self.sentinel)
        else:
            os.link(self.sentinel, link)
        return d, link

    def test_linked_leaves_refused(self):
        for leaf in ("manifest.json", "knowledge.jsonl",
                     "imported_pack_evidence.json", ".lock", ".txn.json"):
            for how in ("symlink", "hardlink"):
                with self.subTest(leaf=leaf, how=how):
                    dd = self.ws / "domains" / f"d-{leaf.replace('.', '_')}-{how}"
                    dd.mkdir()
                    link = dd / leaf
                    if how == "symlink":
                        link.symlink_to(self.sentinel)
                    else:
                        os.link(self.sentinel, link)
                    snap = _snap(self.sentinel)
                    before = _listing(dd)
                    with self.assertRaises((ioutil.WorkspacePathError, kpack.PackError)):
                        kpack.import_pack(str(self.pack), dd.name)
                    self.assertEqual(_snap(self.sentinel), snap)
                    self.assertEqual(_listing(dd), before)

    def test_symlinked_domain_dir_refused(self):
        real = self.ws / "domains" / "real-target"
        real.mkdir()
        (self.ws / "domains" / "linked-dom").symlink_to(real)
        snap = _snap(self.sentinel)
        with self.assertRaises(ioutil.WorkspacePathError):
            kpack.import_pack(str(self.pack), "linked-dom")
        self.assertEqual(_snap(self.sentinel), snap)
        self.assertEqual(_listing(real), [])
        self.assertTrue((self.ws / "domains" / "linked-dom").is_symlink())

    def test_revision_conflict_no_artifacts(self):
        rep = kpack.import_pack(str(self.pack), "dom-rev")
        self.assertTrue(rep["ok"])
        d = self.ws / "domains" / "dom-rev"
        before = _listing(d)
        with self.assertRaises(kpack.PackError):
            kpack.import_pack(str(self.pack), "dom-rev", expected_revision=999)
        self.assertEqual(_listing(d), before)

    def test_bad_pack_no_artifacts(self):
        bad = self.root / "bad.zip"
        bad.write_bytes(b"not a zip")
        before = _listing(self.ws / "domains")
        with self.assertRaises(Exception):
            kpack.import_pack(str(bad), "dom-bad")
        self.assertEqual(_listing(self.ws / "domains"), before)
        self.assertFalse((self.ws / "domains" / "dom-bad").exists())

    def test_legit_import(self):
        rep = kpack.import_pack(str(self.pack), "dom-ok")
        self.assertTrue(rep["ok"])
        d = self.ws / "domains" / "dom-ok"
        rows = (d / "knowledge.jsonl").read_text().splitlines()
        self.assertEqual([json.loads(l)["knowledge_id"] for l in rows],
                         ["k-imp-1"])
        self.assertFalse((d / ".txn.json").exists())


class ConcurrentDomainTests(unittest.TestCase):
    def test_mixed_import_and_commit(self):
        tmp = tempfile.TemporaryDirectory(prefix="conc-b2-")
        self.addCleanup(tmp.cleanup)
        ws = Path(tmp.name) / "ws"
        (ws / "domains").mkdir(parents=True)
        (ws / "seeds").mkdir()
        pack = _pack(Path(tmp.name), units=[_unit("k-P-imp")])
        worker = textwrap.dedent(f"""
            import sys
            sys.path.insert(0, {str(ROOT)!r})
            sys.path.insert(0, {str(ROOT / 'bin')!r})
            import autolearn
            from core import kpack
            n = sys.argv[1]
            kpack.import_pack(sys.argv[2], "dom")
            res = autolearn.commit_knowledge(
                "dom", {{"knowledge_id": "k-com-" + n, "claim": "c"}})
            sys.exit(0 if res.get("ok") else 3)
        """)
        env = dict(os.environ, AUTOLEARN_BASE=str(ws))
        procs = [subprocess.Popen([sys.executable, "-c", worker,
                                   str(n), str(pack)], env=env)
                 for n in range(4)]
        for p in procs:
            self.assertEqual(p.wait(timeout=120), 0)
        d = ws / "domains" / "dom"
        rows = [json.loads(l) for l in
                (d / "knowledge.jsonl").read_text().splitlines() if l.strip()]
        kids = {u["knowledge_id"] for u in rows}
        self.assertIn("k-P-imp", kids)
        for n in range(4):
            self.assertIn(f"k-com-{n}", kids)
        man = json.loads((d / "manifest.json").read_text())
        self.assertEqual(man["revision"], 8)  # 4 imports + 4 commits
        self.assertFalse((d / ".txn.json").exists())
        self.assertEqual(list(d.glob(".autolearn-*")), [])


class DomainCmdTests(unittest.TestCase):
    """commit/promote/regress/revoke/quarantine/publish/finalize under the
    domain transaction — refusals and legit writes."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="dom-b2-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ws = self.root / "ws"
        (self.ws / "domains").mkdir(parents=True)
        self.sibling = self.root / "outside"
        self.sibling.mkdir()
        self.sentinel = self.sibling / "sentinel.jsonl"
        self.sentinel.write_text('{"knowledge_id": "keep"}\n',
                                 encoding="utf-8")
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

    def _mk_domain(self, name, kid="k-1"):
        res = self.al.commit_knowledge(
            name, {"knowledge_id": kid, "claim": "c " + kid})
        self.assertTrue(res.get("ok"), res)
        return self.ws / "domains" / name

    def test_commit_linked_lock_refused(self):
        d = self.ws / "domains" / "dom-l"
        d.mkdir()
        os.link(self.sentinel, d / ".lock")
        snap = _snap(self.sentinel)
        before = _listing(d)
        with self.assertRaises(ioutil.WorkspacePathError):
            self.al.commit_knowledge("dom-l", {"knowledge_id": "k", "claim": "c"})
        self.assertEqual(_snap(self.sentinel), snap)
        self.assertEqual(_listing(d), before)

    def test_commit_legit(self):
        d = self._mk_domain("dom-c")
        self.assertTrue((d / "knowledge.jsonl").exists())
        self.assertFalse((d / ".txn.json").exists())

    def test_quarantine_legit_and_linked(self):
        d = self._mk_domain("dom-q")
        args = types.SimpleNamespace(domain="dom-q", knowledge_id="k-1",
                                     reason="test quarantine")
        self.al.cmd_quarantine(args)
        rows = [json.loads(l) for l in
                (d / "knowledge.jsonl").read_text().splitlines()]
        self.assertEqual(rows[0]["zone"], "QUARANTINED")
        # linked journal: transaction refuses to run, sentinel untouched
        d2 = self._mk_domain("dom-q2")
        os.link(self.sentinel, d2 / ".txn.json")
        snap = _snap(self.sentinel)
        args2 = types.SimpleNamespace(domain="dom-q2", knowledge_id="k-1",
                                      reason="x")
        with self.assertRaises(ioutil.WorkspacePathError):
            self.al.cmd_quarantine(args2)
        self.assertEqual(_snap(self.sentinel), snap)
        self.assertEqual((d2 / ".txn.json").stat().st_ino, snap["st_ino"])

    def test_revoke_legit_and_linked(self):
        d = self._mk_domain("dom-v")
        args = types.SimpleNamespace(domain="dom-v", knowledge_id="k-1",
                                     reason="withdrawn")
        self.al.cmd_revoke(args)
        rows = [json.loads(l) for l in
                (d / "knowledge.jsonl").read_text().splitlines()]
        self.assertEqual(rows[0]["zone"], "REVOKED")
        self.assertFalse(list(d.glob(".autolearn-*")))
        d2 = self._mk_domain("dom-v2")
        os.unlink(d2 / "manifest.json")
        os.link(self.sentinel, d2 / "manifest.json")
        snap = _snap(self.sentinel)
        args2 = types.SimpleNamespace(domain="dom-v2", knowledge_id="k-1",
                                      reason="x")
        with self.assertRaises(ioutil.WorkspacePathError):
            self.al.cmd_revoke(args2)
        self.assertEqual(_snap(self.sentinel), snap)

    def test_regress_legit_and_linked(self):
        d = self._mk_domain("dom-r")
        rc = self.al.cmd_regress(types.SimpleNamespace(domain="dom-r"))
        self.assertEqual(rc, 0)
        self.assertTrue(list(d.glob("regress-*.json")))
        d2 = self._mk_domain("dom-r2")
        os.link(self.sentinel, d2 / ".txn.json")
        snap = _snap(self.sentinel)
        with self.assertRaises(ioutil.WorkspacePathError):
            self.al.cmd_regress(types.SimpleNamespace(domain="dom-r2"))
        self.assertEqual(_snap(self.sentinel), snap)
        self.assertFalse(list(d2.glob("regress-*.json")))

    def test_publish_legit(self):
        d = self._mk_domain("dom-p")
        rc = self.al.cmd_publish(types.SimpleNamespace(
            domain="dom-p", status="CANDIDATE", approved=False))
        self.assertEqual(rc, 0)
        man = json.loads((d / "manifest.json").read_text())
        self.assertEqual(man["status"], "CANDIDATE")

    def test_promote_refusal_paths(self):
        # unit-not-found: rc 2, zero artifacts
        d = self._mk_domain("dom-pr")
        before = _listing(d)
        rc = self.al.cmd_promote(types.SimpleNamespace(
            domain="dom-pr", knowledge_id="nope", expected_revision=None,
            evidence_verdicts=None))
        self.assertEqual(rc, 2)
        self.assertEqual(_listing(d), before)
        # admission-gate refusal (a bare claim cannot promote): rc 2 and
        # the domain file set unchanged, even with a poisoned journal
        # leaf present (the refusal happens before the transaction opens)
        d2 = self._mk_domain("dom-pr2")
        os.link(self.sentinel, d2 / ".txn.json")
        snap = _snap(self.sentinel)
        before = _listing(d2)
        ksnap = _snap(d2 / "knowledge.jsonl")
        rc = self.al.cmd_promote(types.SimpleNamespace(
            domain="dom-pr2", knowledge_id="k-1",
            expected_revision=None, evidence_verdicts=None))
        self.assertEqual(rc, 2)
        self.assertEqual(_snap(self.sentinel), snap)
        self.assertEqual(_snap(d2 / "knowledge.jsonl"), ksnap)
        self.assertEqual(_listing(d2), before)

    def test_finalize_legit(self):
        run_dir = self.ws / "runs" / "run-f"
        run_dir.mkdir(parents=True)
        (run_dir / "contract.json").write_text(json.dumps(
            {"contract_id": "c", "domain_id": "dom-x", "limits": {}}))
        (run_dir / "ledger.json").write_text(json.dumps(
            {"limits": {}, "used": {"steps": 0}}))
        (run_dir / "checkpoint.json").write_text(json.dumps(
            {"state": "ACTIVE", "queue": [], "completed_steps": []}))
        rc = self.al.cmd_finalize(types.SimpleNamespace(run="run-f"))
        self.assertEqual(rc, 0)
        self.assertFalse(list(run_dir.glob(".txn.json")))


class StageDirTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="stage-b2-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir()
        self.sentinel = self.root / "victim"
        self.sentinel.write_text("sentinel\n", encoding="utf-8")

    def test_stage_lifecycle(self):
        with ioutil.safe_stage_dir(self.ws / "seed", base=self.ws) as st:
            (st / "tool-out.bin").write_bytes(b"x")
            (st / "subdir").mkdir()
            (st / "subdir" / "f").write_bytes(b"y")
            (st / "link").symlink_to(self.sentinel)
            self.assertTrue(st.exists())
        self.assertFalse(st.exists())
        self.assertFalse(list(self.ws.glob("**/.stage-*")))
        self.assertEqual(_snap(self.sentinel)["bytes"], b"sentinel\n")

    def test_import_staged_legit_and_refusals(self):
        dest = self.ws / "out" / "paper.txt"
        cases = []
        with ioutil.safe_stage_dir(self.ws / "seed", base=self.ws) as st:
            (st / "real.txt").write_bytes(b"paper text")
            (st / "link.txt").symlink_to(self.sentinel)
            os.link(self.sentinel, st / "hard.txt")
            cases = ["real.txt", "link.txt", "hard.txt", "../x", "a/b"]
            ioutil.import_staged_file(st, "real.txt", dest, base=self.ws)
            self.assertEqual(dest.read_bytes(), b"paper text")
            snap = _snap(self.sentinel)
            for name in cases[1:]:
                with self.subTest(name=name):
                    with self.assertRaises(ioutil.WorkspacePathError):
                        ioutil.import_staged_file(st, name,
                                                  self.ws / "out" / "n", base=self.ws)
            self.assertEqual(_snap(self.sentinel), snap)


class IngestTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="ing-b2-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ws = self.root / "ws"
        for sub in ("seeds", "domains"):
            (self.ws / sub).mkdir(parents=True)
        self.sibling = self.root / "outside"
        self.sibling.mkdir()
        self.sentinel = self.sibling / "victim"
        self.sentinel.write_text("sentinel\n", encoding="utf-8")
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

    def _args(self, kind, source):
        return types.SimpleNamespace(seed_id="seed-t1", kind=kind,
                                     source=str(source), deadline_epoch=None)

    def test_local_ingest(self):
        src = self.root / "doc.txt"
        src.write_text("The flute plays softly. Ranges matter.", encoding="utf-8")
        rc = self.al.cmd_ingest(self._args("local", src))
        self.assertEqual(rc, 0)
        d = self.ws / "seeds" / "seed-t1"
        self.assertTrue((d / "seed.json").exists())
        self.assertTrue((d / "extracted.txt").exists())
        self.assertFalse(list(d.glob(".stage-*")))

    def test_paper_ingest_fake_pdftotext(self):
        pdf = self.root / "paper.pdf"
        pdf.write_bytes(b"%PDF-1.4 fake")

        def fake_run(cmd, **kw):
            out = subprocess.CompletedProcess(cmd, 0, "", "")
            if cmd[0] == "pdftotext":
                Path(cmd[-1]).write_text("extracted paper text")
            elif cmd[0] == "pdfinfo":
                out.stdout = "Pages: 1"
            return out

        with unittest.mock.patch.object(self.al.subprocess, "run", fake_run):
            rc = self.al.cmd_ingest(self._args("paper", pdf))
        self.assertEqual(rc, 0)
        d = self.ws / "seeds" / "seed-t1"
        self.assertEqual((d / "paper.txt").read_text(), "extracted paper text")
        rec = json.loads((d / "seed.json").read_text())
        self.assertEqual(rec["coverage"], "FULL_TEXT_NO_FIGURES")
        self.assertFalse(list(d.glob(".stage-*")))

    def test_paper_ingest_symlinked_product_refused(self):
        pdf = self.root / "paper.pdf"
        pdf.write_bytes(b"%PDF-1.4 fake")

        def evil_run(cmd, **kw):
            out = subprocess.CompletedProcess(cmd, 0, "", "")
            if cmd[0] == "pdftotext":
                os.symlink(self.sentinel, cmd[-1])
            return out

        snap = _snap(self.sentinel)
        with unittest.mock.patch.object(self.al.subprocess, "run", evil_run):
            rc = self.al.cmd_ingest(self._args("paper", pdf))
        self.assertEqual(rc, 0)
        d = self.ws / "seeds" / "seed-t1"
        self.assertEqual(_snap(self.sentinel), snap)
        self.assertFalse((d / "paper.txt").exists())
        self.assertFalse(list(d.glob(".stage-*")))
        rec = json.loads((d / "seed.json").read_text())
        self.assertEqual(rec["coverage"], "UNREAD")

    def _fake_home(self):
        home = self.root / "home"
        yt = home / "workspace/tools/yt-venv/bin/yt-dlp"
        yt.parent.mkdir(parents=True)
        yt.write_text("#!/bin/sh\n")
        return home

    def _run_tool_ok(self, symlink_vtt=False):
        def fake(cmd, timeout, label):
            res = {"status": "ok", "wall_s": 0.0, "returncode": 0,
                   "stdout": "", "stderr": ""}
            if label == "yt-dlp-subtitles":
                out = Path(cmd[cmd.index("-o") + 1].replace("%(ext)s", "vtt"))
                if symlink_vtt:
                    os.symlink(self.sentinel, out)
                else:
                    out.write_text("WEBVTT\n\n00:00.000 --> 00:01.000\nhello world\n")
            elif label == "ffprobe":
                res["stdout"] = json.dumps({"format": {"duration": "5.0"},
                                            "streams": []})
            elif label.startswith("ffmpeg"):
                out = Path(cmd[-1]) if cmd[-1].endswith((".jpg", ".wav")) else None
                if out and "null" not in cmd:
                    out.write_bytes(b"DATA")
                if "volumedetect" in cmd:
                    res["stderr"] = "mean_volume: -20.0 dB\nmax_volume: -5.0 dB"
            elif label == "yt-dlp-download":
                out = Path(cmd[cmd.index("-o") + 1].replace("%(ext)s", "mp4"))
                out.write_bytes(b"VID")
            return res
        return fake

    def test_video_ingest_fake_tools(self):
        home = self._fake_home()
        with unittest.mock.patch.object(Path, "home", return_value=home), \
                unittest.mock.patch.object(self.al.immunity, "run_tool",
                                           self._run_tool_ok()):
            rc = self.al.cmd_ingest(self._args("video", "https://x/v"))
        self.assertEqual(rc, 0)
        d = self.ws / "seeds" / "seed-t1"
        self.assertTrue((d / "cues.json").exists())
        self.assertTrue(list(d.glob("sub-*.vtt")))
        self.assertFalse(list(d.glob(".stage-*")))
        self.assertFalse(list(d.glob("video.*")))  # video never imported

    def test_video_ingest_symlinked_subtitle_refused(self):
        home = self._fake_home()
        snap = _snap(self.sentinel)
        with unittest.mock.patch.object(Path, "home", return_value=home), \
                unittest.mock.patch.object(self.al.immunity, "run_tool",
                                           self._run_tool_ok(symlink_vtt=True)):
            rc = self.al.cmd_ingest(self._args("video", "https://x/v"))
        self.assertEqual(rc, 0)
        d = self.ws / "seeds" / "seed-t1"
        self.assertEqual(_snap(self.sentinel), snap)
        self.assertFalse(list(d.glob("*.vtt")))
        self.assertFalse(list(d.glob(".stage-*")))
        rec = json.loads((d / "seed.json").read_text())
        self.assertEqual(rec["coverage"], "UNREAD")

    def test_audio_ingest_fake_tools(self):
        with unittest.mock.patch.object(self.al.immunity, "run_tool",
                                        self._run_tool_ok()):
            rc = self.al.cmd_ingest(self._args("audio", str(self.sentinel)))
        self.assertEqual(rc, 0)
        d = self.ws / "seeds" / "seed-t1"
        rec = json.loads((d / "seed.json").read_text())
        self.assertEqual(rec["coverage"], "METADATA_ONLY")


class WriterMigrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="wm-b2-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir()
        self.sibling = self.root / "outside"
        self.sibling.mkdir()
        self.sentinel = self.sibling / "victim"
        self.sentinel.write_text("sentinel\n", encoding="utf-8")

    # -- write_explicit_* (shared by intent/doctor --out/json_out) ----
    def test_explicit_write_legit_and_leaf_refusals(self):
        out = self.root / "sub" / "out.json"
        ioutil.write_explicit_text(out, '{"a": 1}')
        self.assertEqual(json.loads(out.read_text()), {"a": 1})
        for how in ("symlink", "dangling", "hardlink"):
            leaf = self.sibling / f"out-{how}.json"
            if how == "hardlink":
                os.link(self.sentinel, leaf)
            elif how == "dangling":
                leaf.symlink_to(self.sibling / "gone")
            else:
                leaf.symlink_to(self.sentinel)
            snap = _snap(self.sentinel)
            with self.subTest(how=how), self.assertRaises(ioutil.WorkspacePathError):
                ioutil.write_explicit_text(leaf, "x")
            self.assertEqual(_snap(self.sentinel), snap)
        # operator-chosen symlinked parent dir is honoured (policy).
        linkdir = self.root / "linkdir"
        linkdir.symlink_to(self.sibling)
        ioutil.write_explicit_text(linkdir / "fine.json", "y")
        self.assertEqual((self.sibling / "fine.json").read_text(), "y")

    # -- bootstrap layout -------------------------------------------------
    def test_bootstrap_layout(self):
        sys.path.insert(0, str(ROOT / "bin"))
        try:
            import bootstrap
        finally:
            sys.path.remove(str(ROOT / "bin"))
        src = self.root / "src"
        (src / "core").mkdir(parents=True)
        (src / "core" / "x.py").write_text("# code")
        ws = self.ws / "wsroot"
        ws2, copied, skipped = bootstrap.layout_workspace(str(src), str(ws))
        self.assertTrue((ws2 / "core" / "x.py").exists())
        self.assertTrue((ws2 / "domains").is_dir())
        # second run: existing target skipped
        ws2, copied2, skipped2 = bootstrap.layout_workspace(str(src), str(ws))
        self.assertIn(str(ws / "core" / "x.py"), skipped2)
        # symlinked parent dir -> refused, sentinel untouched
        ws3 = self.ws / "bad"
        (ws3).mkdir()
        (ws3 / "core").symlink_to(self.sibling)
        snap = _snap(self.sentinel)
        with self.assertRaises(ioutil.WorkspacePathError):
            bootstrap.layout_workspace(str(src), str(ws3))
        self.assertEqual(_snap(self.sentinel), snap)
        self.assertFalse((self.sibling / "x.py").exists())

    # -- export_pack ------------------------------------------------------
    def test_export_pack_legit_and_linked_out(self):
        self.addCleanup(ioutil.set_base, ioutil.BASE)
        (self.ws / "domains").mkdir()
        ioutil.set_base(str(self.ws))
        d = self.ws / "domains" / "dom-e"
        d.mkdir()
        (d / "knowledge.jsonl").write_text(
            json.dumps(_unit("k-e1")) + "\n", encoding="utf-8")
        (d / "manifest.json").write_text(json.dumps(
            {"domain_id": "dom-e", "revision": 1, "version": 1}))
        out = self.sibling / "pack.zip"
        rep = kpack.export_pack("dom-e", out)
        self.assertTrue(rep["ok"])
        self.assertTrue(zipfile.is_zipfile(out))
        bad_out = self.sibling / "bad.zip"
        bad_out.symlink_to(self.sentinel)
        snap = _snap(self.sentinel)
        with self.assertRaises(ioutil.WorkspacePathError):
            kpack.export_pack("dom-e", bad_out)
        self.assertEqual(_snap(self.sentinel), snap)

    # -- freeze_corpus_snapshot -------------------------------------------
    def test_freeze_legit_and_refusals(self):
        from core import transfer
        base = self.ws / "work"
        (base / "domains" / "dx").mkdir(parents=True)
        (base / "domains" / "dx" / "knowledge.jsonl").write_text("x\n")
        dest, man = transfer.freeze_corpus_snapshot(
            base, ["domains"], "snap", label="t")
        self.assertTrue((dest / "manifest.json").exists())
        self.assertTrue((dest / "domains" / "dx" / "knowledge.jsonl").exists())
        # symlinked corpus file -> refused, sentinel untouched
        (base / "domains" / "linked").symlink_to(self.sentinel)
        snap = _snap(self.sentinel)
        with self.assertRaises(ValueError):
            transfer.freeze_corpus_snapshot(base, ["domains"], "snap2")
        self.assertEqual(_snap(self.sentinel), snap)
        # hardlinked corpus file -> refused
        os.link(self.sentinel, base / "domains" / "dx" / "hard")
        snap = _snap(self.sentinel)
        with self.assertRaises(ValueError):
            transfer.freeze_corpus_snapshot(base, ["domains"], "snap3")
        self.assertEqual(_snap(self.sentinel), snap)
        # '..' in dest stays out
        with self.assertRaises(Exception):
            transfer.freeze_corpus_snapshot(base, ["domains"], "../snap4")

    # -- safe_copy_file ----------------------------------------------------
    def test_safe_copy_legit_and_linked_src(self):
        src = self.root / "srcfile"
        src.write_bytes(b"payload")
        dst = self.ws / "dst" / "f"
        ioutil.safe_copy_file(src, dst, base=self.ws)
        self.assertEqual(dst.read_bytes(), b"payload")
        bad = self.root / "linksrc"
        bad.symlink_to(self.sentinel)
        snap = _snap(self.sentinel)
        with self.assertRaises(ioutil.WorkspacePathError):
            ioutil.safe_copy_file(bad, self.ws / "dst2", base=self.ws)
        self.assertEqual(_snap(self.sentinel), snap)

    # -- check_isolation copy ----------------------------------------------
    def test_check_isolation_copy_uses_safe_copy(self):
        # QUESTIONS dir is absent in this environment; exercise the copy
        # helper indirectly via safe_copy_file semantics already covered,
        # and assert the module imports the hardened helper.
        sys.path.insert(0, str(ROOT / "bin"))
        try:
            src = (ROOT / "bin" / "check_isolation.py").read_text()
            self.assertIn("safe_copy_file", src)
            self.assertNotIn("shutil.copy2", src)
        finally:
            sys.path.remove(str(ROOT / "bin"))

    # -- doctor --out + probe ----------------------------------------------
    def test_doctor_out_refused_and_legit(self):
        sys.path.insert(0, str(ROOT / "bin"))
        try:
            import doctor
        finally:
            sys.path.remove(str(ROOT / "bin"))
        fake = {"probes": [], "doctor_at": "t", "workspace": "w",
                "hostcap": {"host_mode": "t", "degraded": []}}
        out = self.sibling / "doc.json"
        with unittest.mock.patch.object(doctor, "run_probes",
                                        return_value=fake):
            rc = doctor.main(["--workspace", str(self.ws), "--no-live",
                              "--out", str(out)])
        self.assertEqual(rc, 0)
        self.assertTrue(out.exists())
        bad = self.sibling / "docbad.json"
        bad.symlink_to(self.sentinel)
        snap = _snap(self.sentinel)
        with unittest.mock.patch.object(doctor, "run_probes",
                                        return_value=fake):
            with self.assertRaises(ioutil.WorkspacePathError):
                doctor.main(["--workspace", str(self.ws), "--no-live",
                             "--out", str(bad)])
        self.assertEqual(_snap(self.sentinel), snap)

    # -- XML writer byte-identity ------------------------------------------
    def test_xml_writer_byte_identical(self):
        import importlib.util
        for rel in ("blind/practice/build_practice_files.py",
                    "blind/practice/build_task5.py"):
            spec = importlib.util.spec_from_file_location("bmod", ROOT / rel)
            m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(m)
            root = ET.Element("score-partwise")
            ET.SubElement(root, "part", {"id": "P1"}).text = "x"
            buf = io.BytesIO()
            ET.ElementTree(root).write(buf, encoding="utf-8",
                                       xml_declaration=True)
            dest = self.ws / "t" / "x.xml"
            m._write_xml(root, dest, base=self.ws)
            self.assertEqual(dest.read_bytes(), buf.getvalue(), rel)
            # linked leaf refused
            bad = self.sibling / ("x-%s.xml" % Path(rel).stem)
            bad.symlink_to(self.sentinel)
            snap = _snap(self.sentinel)
            with self.assertRaises(ioutil.WorkspacePathError):
                m._write_xml(root, bad, base=self.sibling)
            self.assertEqual(_snap(self.sentinel), snap)


if __name__ == "__main__":
    unittest.main(verbosity=2)
