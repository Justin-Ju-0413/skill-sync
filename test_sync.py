import hashlib
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sync


def make_skill(root, name, extra="content"):
    d = os.path.join(root, name)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "SKILL.md"), "w") as f:
        f.write(f"---\ndescription: {name}\n---\n\n{extra}\n")
    return d


class TestUtils(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_is_skill_dir_true(self):
        d = make_skill(self.tmp, "foo")
        self.assertTrue(sync.is_skill_dir(d))

    def test_is_skill_dir_no_skill_md(self):
        d = os.path.join(self.tmp, "foo")
        os.makedirs(d)
        self.assertFalse(sync.is_skill_dir(d))

    def test_is_skill_dir_hidden(self):
        d = make_skill(self.tmp, ".hidden")
        self.assertFalse(sync.is_skill_dir(d))

    def test_is_skill_dir_zip(self):
        d = make_skill(self.tmp, "foo.zip")
        self.assertFalse(sync.is_skill_dir(d))

    def test_dir_sha256_deterministic(self):
        d = make_skill(self.tmp, "foo")
        h1 = sync.dir_sha256(d)
        h2 = sync.dir_sha256(d)
        self.assertEqual(h1, h2)
        self.assertEqual(len(h1), 64)

    def test_dir_sha256_changes_with_content(self):
        d = make_skill(self.tmp, "foo")
        h1 = sync.dir_sha256(d)
        with open(os.path.join(d, "SKILL.md"), "a") as f:
            f.write("more")
        self.assertNotEqual(h1, sync.dir_sha256(d))

    def test_dir_sha256_ignores_hidden(self):
        d = make_skill(self.tmp, "foo")
        h1 = sync.dir_sha256(d)
        with open(os.path.join(d, ".cache"), "w") as f:
            f.write("junk")
        self.assertEqual(h1, sync.dir_sha256(d))

    def test_scan_skills_finds_names(self):
        make_skill(self.tmp, "alpha")
        make_skill(self.tmp, "beta")
        result = sync.scan_skills(self.tmp)
        self.assertEqual(set(result.keys()), {"alpha", "beta"})
        self.assertEqual(len(result["alpha"]), 64)

    def test_scan_skills_skips_zip_and_non_skills(self):
        make_skill(self.tmp, "real")
        os.makedirs(os.path.join(self.tmp, "foo.zip"))
        os.makedirs(os.path.join(self.tmp, "no_skill_md"))
        result = sync.scan_skills(self.tmp)
        self.assertEqual(set(result.keys()), {"real"})

    def test_scan_skills_missing_root(self):
        self.assertEqual(sync.scan_skills(os.path.join(self.tmp, "nope")), {})

    def test_copy_tree(self):
        src = make_skill(self.tmp, "foo")
        dst = os.path.join(self.tmp, "out", "foo")
        sync.copy_tree(src, dst)
        self.assertTrue(os.path.exists(os.path.join(dst, "SKILL.md")))
        with open(os.path.join(dst, "SKILL.md")) as f:
            self.assertEqual(f.read().strip().splitlines()[-1], "content")


class TestMetadata(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_load_missing_returns_empty(self):
        data = sync.load_metadata(os.path.join(self.tmp, "nope.json"))
        self.assertEqual(data, sync.empty_metadata())

    def test_save_and_load_roundtrip(self):
        path = os.path.join(self.tmp, "meta.json")
        data = {"version": 1, "skills": {"foo": {"sha256": "ab" * 32, "sources": ["codex"], "updated_at": "t"}}}
        sync.save_metadata(path, data)
        self.assertEqual(sync.load_metadata(path), data)

    def test_load_corrupt_returns_empty(self):
        path = os.path.join(self.tmp, "meta.json")
        with open(path, "w") as f:
            f.write("{broken")
        self.assertEqual(sync.load_metadata(path), sync.empty_metadata())

    def test_compare_new_and_same(self):
        remote = {"a": "h1", "b": "h2"}
        manifest = {"a": {"sha256": "h1"}}
        r = sync.compare_skills(remote, manifest)
        self.assertEqual([n for n, _ in r["new"]], ["b"])
        self.assertEqual([n for n, _ in r["same"]], ["a"])
        self.assertEqual(r["changed"], [])
        self.assertEqual(r["conflict"], [])

    def test_compare_changed_and_conflict(self):
        remote = {"a": "h2", "c": "h3"}
        manifest = {
            "a": {"sha256": "h1"},
            "c": {"sha256": "h3", "conflicts": {"codex": "h9"}},
        }
        r = sync.compare_skills(remote, manifest)
        self.assertEqual([n for n, _ in r["changed"]], ["a"])
        self.assertEqual([n for n, _ in r["conflict"]], ["c"])


if __name__ == "__main__":
    unittest.main()
