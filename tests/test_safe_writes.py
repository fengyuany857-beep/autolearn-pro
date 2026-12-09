#!/usr/bin/env python3
"""Security-hardening tests for the safe-write layer (RC1 hardening).

Covers ONLY the new guarded code in core/ioutil.py and the repaired
callers — every fixture is a fresh TemporaryDirectory; nothing
pre-existing is touched, no old code path is exercised against a
redirected file.

1. check_write_target / atomic_write_* refuse a leaf link (symlink and
   hard link) and a parent symlink; the file the link points at is
   byte-identical after the refusal (bytes/hash plus
   st_mode/size/mtime_ns/ino/nlink snapshot — atime excluded).
2. safe_lock refuses a linked lock file before any append.
3. Allowed operations: create through missing parents, replace, append;
   sequential flock-locked sections never truncate.
4. Lexical rejection: '..' components and writes escaping `base` — all
   inside the test's own root.
5. A failed os.rename leaves the old file intact, leaves no
   .autolearn-* staging file, and the next attempt succeeds; a
   pre-existing file at the staged name is never clobbered
   (O_EXCL -> FileExistsError); missing fcntl fails closed.
6. Cooperating concurrent processes appending under the lock produce
   the full record count with unique values.
7. The repaired commit_knowledge refuses a linked knowledge.jsonl and a
   linked .lock (sentinel unchanged, no manifest mutation) and performs
   a legitimate commit; cmd_regress refuses a linked manifest before
   any mutation.
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import ioutil  # noqa: E402


def _snap(path):
    st = path.stat()
    data = path.read_bytes()
    return {"bytes": data, "sha256": hashlib.sha256(data).hexdigest(),
            "st_mode": st.st_mode, "st_size": st.st_size,
            "st_mtime_ns": st.st_mtime_ns, "st_ino": st.st_ino,
            "st_nlink": st.st_nlink}


class SafeWriteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="safewrite-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.root = root
        self.ws = root / "workspace"
        self.sibling = root / "outside"
        self.ws.mkdir()
        self.sibling.mkdir()
        self.victim = self.sibling / "victim.txt"
        self.victim.write_text("sentinel\n", encoding="utf-8")
        (self.ws / "dir").mkdir()

    def test_allowed_create_replace_append(self):
        f = self.ws / "new" / "nested" / "f.txt"
        ioutil.atomic_write_text(f, "v1", base=self.ws)
        self.assertEqual(f.read_text(), "v1")
        ioutil.atomic_write_text(f, "v2-longer", base=self.ws)
        self.assertEqual(f.read_text(), "v2-longer")
        ioutil.append_text(f, "+a", base=self.ws)
        self.assertEqual(f.read_text(), "v2-longer+a")

    def test_leaf_symlink_refused(self):
        leaf = self.ws / "dir" / "leaf.txt"
        leaf.symlink_to(self.victim)
        snap = _snap(self.victim)
        for fn in (lambda: ioutil.atomic_write_text(leaf, "x", base=self.ws),
                   lambda: ioutil.append_text(leaf, "x", base=self.ws),
                   lambda: ioutil.safe_unlink(leaf, base=self.ws)):
            with self.subTest(fn=fn):
                with self.assertRaises(ioutil.WorkspacePathError):
                    fn()
        self.assertEqual(_snap(self.victim), snap)
        self.assertTrue(leaf.is_symlink())

    def test_parent_symlink_refused(self):
        linkdir = self.ws / "linkdir"
        linkdir.symlink_to(self.sibling)
        snap = _snap(self.victim)
        with self.assertRaises(ioutil.WorkspacePathError):
            ioutil.atomic_write_text(linkdir / "victim.txt", "x", base=self.ws)
        with self.assertRaises(ioutil.WorkspacePathError):
            ioutil.atomic_write_text(linkdir / "new.txt", "x", base=self.ws)
        self.assertEqual(_snap(self.victim), snap)
        self.assertFalse((self.sibling / "new.txt").exists())

    def test_hardlink_refused(self):
        target = self.ws / "dir" / "knowledge.jsonl"
        os.link(self.victim, target)
        snap = _snap(self.victim)
        self.assertEqual(snap["st_nlink"], 2)
        with self.assertRaises(ioutil.WorkspacePathError):
            ioutil.atomic_write_text(target, "x", base=self.ws)
        with self.assertRaises(ioutil.WorkspacePathError):
            ioutil.check_write_target(target, base=self.ws)
        with self.assertRaises(ioutil.WorkspacePathError):
            ioutil.safe_unlink(target, base=self.ws)
        self.assertEqual(_snap(self.victim), snap)

    def test_linked_lock_refused_before_append(self):
        lock = self.ws / "dir" / ".lock"
        os.link(self.victim, lock)
        snap = _snap(self.victim)
        with self.assertRaises(ioutil.WorkspacePathError):
            with ioutil.safe_lock(lock, base=self.ws):
                pass
        with self.assertRaises(ioutil.WorkspacePathError):
            ioutil.append_text(lock, "x", base=self.ws)
        self.assertEqual(_snap(self.victim), snap)

    def test_sequential_locks_do_not_truncate(self):
        f = self.ws / "dir" / "seq.txt"
        lock = self.ws / "dir" / ".lock"
        for i in range(5):
            with ioutil.safe_lock(lock, base=self.ws):
                ioutil.append_text(f, f"line-{i}\n", base=self.ws)
        self.assertEqual(f.read_text(),
                         "".join(f"line-{i}\n" for i in range(5)))

    def test_lexical_rejections(self):
        # '..' is rejected at the lexical layer, inside this test's root.
        with self.assertRaises(ioutil.WorkspacePathError):
            ioutil.atomic_write_text(self.ws / ".." / "escape.txt", "x",
                                     base=self.ws)
        self.assertFalse((self.root / "escape.txt").exists())
        # A well-formed path outside `base` is refused by the base check.
        outside = self.sibling / "new.txt"
        with self.assertRaises(ioutil.WorkspacePathError):
            ioutil.atomic_write_text(outside, "x", base=self.ws)
        self.assertFalse(outside.exists())

    def test_rename_failure_leaves_no_staging(self):
        f = self.ws / "dir" / "ledger.json"
        ioutil.atomic_write_text(f, "old", base=self.ws)
        before = _snap(f)
        # The patched name must stay a member of os.supports_dir_fd or
        # the fail-closed capability check in _parent would refuse first.
        bad = unittest.mock.Mock(
            side_effect=OSError(5, "injected rename failure"))
        with unittest.mock.patch.object(ioutil.os, "rename", bad), \
                unittest.mock.patch.object(
                    ioutil.os, "supports_dir_fd",
                    ioutil.os.supports_dir_fd | {bad}):
            with self.assertRaises(OSError):
                ioutil.atomic_write_text(f, "new", base=self.ws)
        self.assertEqual(_snap(f), before)
        self.assertEqual(list(self.ws.glob("**/.autolearn-*")), [])
        ioutil.atomic_write_text(f, "new", base=self.ws)
        self.assertEqual(f.read_text(), "new")

    def test_staging_name_collision_never_clobbers(self):
        target = self.ws / "dir" / "target.txt"
        staging = self.ws / "dir" / ".autolearn-fixed"
        staging.write_text("staged-sentinel\n", encoding="utf-8")
        snap = _snap(staging)
        with unittest.mock.patch.object(
                ioutil.secrets, "token_hex", return_value="fixed"):
            with self.assertRaises(FileExistsError):
                ioutil.atomic_write_text(target, "x", base=self.ws)
        self.assertEqual(_snap(staging), snap)
        self.assertFalse(target.exists())

    def test_fails_closed_without_fcntl(self):
        target = self.ws / "dir" / "f.txt"
        with unittest.mock.patch.object(ioutil, "fcntl", None):
            with self.assertRaises(ioutil.WorkspacePathError):
                ioutil.atomic_write_text(target, "x", base=self.ws)
            with self.assertRaises(ioutil.WorkspacePathError):
                ioutil.check_write_target(target, base=self.ws)
        self.assertFalse(target.exists())
        self.assertEqual(list(self.ws.glob("**/.autolearn-*")), [])

    def test_concurrent_appends(self):
        f = self.ws / "dir" / "events.jsonl"
        code = ("import sys; sys.path.insert(0, %r);"
                "from core.ioutil import append_text;"
                "p,b,t=sys.argv[1:4];"
                "[append_text(p, t+'-'+str(i)+'\\n', base=b) for i in range(20)]"
                % str(ROOT))
        procs = [subprocess.Popen(
                    [sys.executable, "-c", code, str(f), str(self.ws), f"p{n}"])
                 for n in range(4)]
        for p in procs:
            self.assertEqual(p.wait(), 0)
        lines = f.read_text().splitlines()
        self.assertEqual(len(lines), 80)
        self.assertEqual(len(set(lines)), 80)


class CommitHardeningTests(unittest.TestCase):
    """Repaired executor paths only — never the old code path.
    autolearn is imported AFTER set_base so its bound BASE/DOMAINS point
    at the temp workspace; global state is restored on cleanup."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="safewrite-commit-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.root = root
        self.ws = root / "workspace"
        self.sibling = root / "outside"
        self.ws.mkdir()
        self.sibling.mkdir()
        (self.ws / "domains").mkdir()
        self.sentinel = self.sibling / "sentinel.jsonl"
        self.sentinel.write_text('{"knowledge_id": "keep"}\n',
                                 encoding="utf-8")
        # Global-state save/restore: prior BASE, sys.path, and any
        # already-imported copies of autolearn/immunity.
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

    def _unit(self):
        return {"knowledge_id": "k-safe-1", "claim": "hardening probe claim"}

    def test_commit_refuses_linked_knowledge(self):
        for i, link in enumerate((Path.symlink_to,
                                  lambda p, target: os.link(target, p))):
            with self.subTest(link=link):
                d = self.ws / "domains" / f"dom-link-{i}"
                d.mkdir()
                link(d / "knowledge.jsonl", self.sentinel)
                snap = _snap(self.sentinel)
                with self.assertRaises(ioutil.WorkspacePathError):
                    self.al.commit_knowledge(d.name, self._unit())
                self.assertEqual(_snap(self.sentinel), snap)
        self.assertFalse(list(self.ws.glob("**/manifest.json")))
        self.assertFalse(list(self.ws.glob("**/.lock")))

    def test_commit_refuses_linked_lock(self):
        d = self.ws / "domains" / "dom-lock"
        d.mkdir()
        os.link(self.sentinel, d / ".lock")
        snap = _snap(self.sentinel)
        with self.assertRaises(ioutil.WorkspacePathError):
            self.al.commit_knowledge("dom-lock", self._unit())
        self.assertEqual(_snap(self.sentinel), snap)
        self.assertFalse((d / "manifest.json").exists())
        self.assertFalse((d / "knowledge.jsonl").exists())

    def test_commit_legitimate_write(self):
        res = self.al.commit_knowledge("dom3", self._unit())
        self.assertTrue(res.get("ok"), res)
        d = self.ws / "domains" / "dom3"
        rows = [json.loads(l) for l in
                (d / "knowledge.jsonl").read_text().splitlines() if l.strip()]
        self.assertEqual([r["knowledge_id"] for r in rows], ["k-safe-1"])
        man = json.loads((d / "manifest.json").read_text())
        self.assertEqual(man["revision"], 1)

    def test_regress_refuses_linked_manifest(self):
        # Valid, harmless domain contents but manifest.json is a hard
        # link to an outside sentinel: regress must refuse BEFORE any
        # read or mutation — knowledge stays, sentinel stays, no report.
        d = self.ws / "domains" / "dom-reg"
        d.mkdir()
        (d / "knowledge.jsonl").write_text(
            json.dumps({"knowledge_id": "k-r1", "claim": "c",
                        "zone": "CANDIDATE"}) + "\n", encoding="utf-8")
        os.link(self.sentinel, d / "manifest.json")
        ksnap = _snap(d / "knowledge.jsonl")
        snap = _snap(self.sentinel)
        args = types.SimpleNamespace(domain="dom-reg")
        with self.assertRaises(ioutil.WorkspacePathError):
            self.al.cmd_regress(args)
        self.assertEqual(_snap(self.sentinel), snap)
        self.assertEqual(_snap(d / "knowledge.jsonl"), ksnap)
        self.assertFalse(list(d.glob("regress-*.json")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
