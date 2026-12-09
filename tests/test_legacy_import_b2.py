#!/usr/bin/env python3
"""Legacy/malformed pack import regression (B2).

In a tempdir scratch, builds harmless legacy packs with zipfile —
format_version 0 / missing; a v1 pack whose units claim VALIDATED +
passed tests and whose seed ids look path-like ("../x", absolute-looking
strings); an unexpected member with a traversal-looking name — and
asserts: unsupported versions rejected with no artifacts; v1 imports
only as CANDIDATE/downgraded with evidence archived domain-scoped; bad
seed ids/members rejected or neutralized; nothing is ever extracted by
name (nothing under seeds/ or runs/); sentinels outside the workspace
unchanged.
"""
import hashlib
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import ioutil, kpack  # noqa: E402


def _snap(path):
    st = path.stat()
    return {"bytes": path.read_bytes(), "ino": st.st_ino,
            "nlink": st.st_nlink, "mtime_ns": st.st_mtime_ns}


def _tree(root):
    root = Path(root)
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


def _pack(dirpath, manifest_extra=None, manifest_overrides=None,
          members=None, units=(), name="p.zip"):
    m = {"knowledge.jsonl": "".join(json.dumps(u) + "\n"
                                    for u in units).encode(),
         "revocations.json": b"[]"}
    if members:
        m.update(members)
    manifest = {"format": "autolearn-kpack", "format_version": 1,
                "package_kind": "light", "domain_id": "src-dom",
                "source_revision": 1, "unit_count": len(units),
                "revoked_ids": [],
                "files": {n: hashlib.sha256(b).hexdigest()
                          for n, b in m.items()}}
    if manifest_overrides:
        manifest.update(manifest_overrides)
    if manifest_extra:
        manifest.update(manifest_extra)
    m["manifest.json"] = json.dumps(manifest).encode()
    p = Path(dirpath) / name
    with zipfile.ZipFile(p, "w") as z:
        for n, b in m.items():
            z.writestr(n, b)
    return p


class LegacyImportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="legacy-b2-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ws = self.root / "ws"
        for sub in ("domains", "seeds", "runs"):
            (self.ws / sub).mkdir(parents=True)
        self.sentinel = self.root / "outside" / "victim"
        self.sentinel.parent.mkdir()
        self.sentinel.write_text("sentinel\n", encoding="utf-8")
        self.addCleanup(ioutil.set_base, ioutil.BASE)
        ioutil.set_base(str(self.ws))

    def _assert_clean(self, snap, before_domains):
        self.assertEqual(_snap(self.sentinel), snap)
        self.assertEqual(_tree(self.ws / "seeds"), [])
        self.assertEqual(_tree(self.ws / "runs"), [])
        dom = self.ws / "domains"
        for extra in set(_tree(dom)) - set(before_domains):
            self.assertNotIn(".txn.json", extra)
            self.assertNotIn(".autolearn-", extra)

    def test_format_version_0_rejected(self):
        pack = _pack(self.root,
                     manifest_overrides={"format_version": 0},
                     units=[{"knowledge_id": "k-1", "claim": "c"}])
        snap = _snap(self.sentinel)
        before = _tree(self.ws / "domains")
        with self.assertRaises(kpack.PackError):
            kpack.import_pack(str(pack), "dom")
        self._assert_clean(snap, before)
        self.assertFalse((self.ws / "domains" / "dom").exists())

    def test_missing_format_version_rejected(self):
        pack = _pack(self.root,
                     manifest_overrides={"format_version": None},
                     units=[{"knowledge_id": "k-1", "claim": "c"}])
        snap = _snap(self.sentinel)
        before = _tree(self.ws / "domains")
        with self.assertRaises(kpack.PackError):
            kpack.import_pack(str(pack), "dom")
        self._assert_clean(snap, before)

    def test_v1_validated_downgraded_to_candidate(self):
        units = [{"knowledge_id": "k-v1", "claim": "c", "zone": "VALIDATED",
                  "domain_id": "src-dom",
                  "test_ids": ["practice:t1"],
                  "tests": [{"test_id": "practice:t1",
                             "steps": [{"op": "x"}]}],
                  "evidence_ids": ["e1"]}]
        pack = _pack(self.root, units=units)
        rep = kpack.import_pack(str(pack), "dom-v1")
        self.assertTrue(rep["ok"])
        d = self.ws / "domains" / "dom-v1"
        rows = [json.loads(l) for l in
                (d / "knowledge.jsonl").read_text().splitlines()]
        self.assertEqual(rows[0]["zone"], "CANDIDATE")
        self.assertTrue(rows[0]["imported_from"].startswith("src-dom@"))
        ev = json.loads((d / "imported_pack_evidence.json").read_text())
        self.assertTrue(ev)  # archived domain-scoped, not installed
        self.assertEqual(_tree(self.ws / "seeds"), [])
        self.assertEqual(_tree(self.ws / "runs"), [])

    def test_path_like_seed_ids_never_extracted_by_name(self):
        # A full pack whose seed ids look like paths: identifiers are
        # validated and such records are rejected outright.
        bad_seed_ids = ["../x", "/abs/x", "a/b", "..\\win"]
        for sid in bad_seed_ids:
            seeds = [{"seed_id": sid, "title": "t", "kind": "local"}]
            units = [{"knowledge_id": "k-s", "claim": "c", "zone": "CANDIDATE",
                      "domain_id": "src-dom", "evidence_ids": [sid],
                      "test_ids": []}]
            pack = _pack(self.root, units=units,
                         members={"seeds.json": json.dumps(seeds).encode(),
                                  "passed_tests.json": b"[]"},
                         manifest_overrides={"package_kind": "full"},
                         name=f"pk-{bad_seed_ids.index(sid)}.zip")
            snap = _snap(self.sentinel)
            before = _tree(self.ws / "domains")
            with self.subTest(sid=sid), self.assertRaises(kpack.PackError):
                kpack.import_pack(str(pack), f"dom-{bad_seed_ids.index(sid)}")
            self._assert_clean(snap, before)

    def test_traversal_member_name_rejected(self):
        pack = _pack(self.root, units=[{"knowledge_id": "k-1", "claim": "c"}],
                     members={"../evil.txt": b"x"})
        snap = _snap(self.sentinel)
        before = _tree(self.ws / "domains")
        with self.assertRaises(kpack.PackError):
            kpack.import_pack(str(pack), "dom-trav")
        self._assert_clean(snap, before)
        self.assertFalse((self.root / "evil.txt").exists())
        self.assertFalse((self.ws / "evil.txt").exists())

    def test_path_like_knowledge_id_rejected(self):
        for kid in ("../escape", "/abs", "a/b"):
            pack = _pack(self.root, name=f"pk-{abs(hash(kid))}.zip",
                         units=[{"knowledge_id": kid, "claim": "c"}])
            snap = _snap(self.sentinel)
            before = _tree(self.ws / "domains")
            with self.subTest(kid=kid), self.assertRaises(kpack.PackError):
                kpack.import_pack(str(pack), f"dom-{abs(hash(kid))}")
            self._assert_clean(snap, before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
