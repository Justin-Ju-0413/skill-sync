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


if __name__ == "__main__":
    unittest.main()
