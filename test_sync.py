import argparse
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

    def test_is_skill_dir_zip_uppercase(self):
        d = make_skill(self.tmp, "FOO.ZIP")
        self.assertFalse(sync.is_skill_dir(d))

    def test_parse_only_valid_names(self):
        from unittest.mock import patch
        ns = argparse.Namespace(only="opencode, codex")
        with patch("sync.ENDPOINTS", {"opencode": "a", "codex": "b", "claude": "c"}):
            self.assertEqual(sync.parse_only(ns), ["opencode", "codex"])

    def test_parse_only_empty_errors(self):
        ns = argparse.Namespace(only=" , ")
        with self.assertRaises(SystemExit):
            sync.parse_only(ns)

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


class TestCollect(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.repo = os.path.join(self.tmp, "repo")
        self.common = os.path.join(self.repo, "common")
        os.makedirs(self.common)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_remote(self, skill, sha_overwrite=None, conflicts=None):
        """构造一个临时"端"，返回路径。多次调用返回不同目录。"""
        self._remote_n = getattr(self, "_remote_n", 0) + 1
        d = os.path.join(self.tmp, "remote_%s_%d" % (skill, self._remote_n))
        make_skill(d, skill)
        return d

    def test_collect_new_skill(self):
        d = self.make_remote("foo")
        from unittest.mock import patch
        with patch("sync.ENDPOINTS", {"test": d}), patch("sync.METADATA_FILE", os.path.join(self.repo, "meta.json")), \
             patch("sync.COMMON_DIR", self.common), patch("sync.git_commit", return_value=True):
            code = sync.cmd_collect(argparse.Namespace(only=None, dry_run=False))
        self.assertEqual(code, 0)
        self.assertTrue(os.path.isfile(os.path.join(self.common, "foo", "SKILL.md")))
        meta = sync.load_metadata(os.path.join(self.repo, "meta.json"))
        self.assertIn("foo", meta["skills"])
        self.assertEqual(meta["skills"]["foo"]["sources"], ["test"])

    def test_collect_duplicate_is_skipped(self):
        d = self.make_remote("foo")
        meta = {"version": 1, "skills": {"foo": {"sha256": sync.scan_skills(d)["foo"], "sources": ["other"], "updated_at": "x"}}}
        sync.save_metadata(os.path.join(self.repo, "meta.json"), meta)
        from unittest.mock import patch
        with patch("sync.ENDPOINTS", {"test": d}), patch("sync.METADATA_FILE", os.path.join(self.repo, "meta.json")), \
             patch("sync.COMMON_DIR", self.common), patch("sync.git_commit", return_value=True):
            code = sync.cmd_collect(argparse.Namespace(only=None, dry_run=False))
        self.assertEqual(code, 0)
        meta2 = sync.load_metadata(os.path.join(self.repo, "meta.json"))
        self.assertEqual(meta2["skills"]["foo"]["sha256"], meta["skills"]["foo"]["sha256"])
        self.assertEqual(meta2["skills"]["foo"]["sources"], ["other", "test"])  # 新来源端追加，不覆盖

    def test_collect_same_remote_skipped_when_common_has_it(self):
        d = self.make_remote("foo")
        make_skill(self.common, "foo")
        from unittest.mock import patch
        with patch("sync.ENDPOINTS", {"test": d}), patch("sync.METADATA_FILE", os.path.join(self.repo, "meta.json")), \
             patch("sync.COMMON_DIR", self.common), patch("sync.git_commit", return_value=True):
            code = sync.cmd_collect(argparse.Namespace(only=None, dry_run=False))
        self.assertEqual(code, 0)
        meta2 = sync.load_metadata(os.path.join(self.repo, "meta.json"))
        self.assertIn("foo", meta2["skills"])
        self.assertNotIn("conflicts", meta2["skills"]["foo"])

    def test_collect_conflict_keeps_both(self):
        d1 = self.make_remote("bar")
        d2 = self.make_remote("bar")
        with open(os.path.join(d2, "bar", "SKILL.md"), "a") as f:
            f.write("\ndifferent")
        from unittest.mock import patch
        with patch("sync.ENDPOINTS", {"first": d1, "second": d2}), patch("sync.METADATA_FILE", os.path.join(self.repo, "meta.json")), \
             patch("sync.COMMON_DIR", self.common), patch("sync.git_commit", return_value=True):
            code = sync.cmd_collect(argparse.Namespace(only=None, dry_run=False))
        self.assertEqual(code, 0)
        self.assertTrue(os.path.isfile(os.path.join(self.common, "bar", "SKILL.md")))
        self.assertTrue(os.path.isfile(os.path.join(self.common, "bar@second", "SKILL.md")))
        meta = sync.load_metadata(os.path.join(self.repo, "meta.json"))
        self.assertIn("conflicts", meta["skills"]["bar"])
        self.assertIn("second", meta["skills"]["bar"]["conflicts"])

    def test_collect_dry_run_writes_nothing(self):
        d = self.make_remote("baz")
        from unittest.mock import patch
        with patch("sync.ENDPOINTS", {"test": d}), patch("sync.METADATA_FILE", os.path.join(self.repo, "meta.json")), \
             patch("sync.COMMON_DIR", self.common), patch("sync.git_commit", return_value=True):
            code = sync.cmd_collect(argparse.Namespace(only=None, dry_run=True))
        self.assertEqual(code, 0)
        self.assertFalse(os.path.exists(os.path.join(self.repo, "meta.json")))
        self.assertEqual(os.listdir(self.common), [])

    def test_collect_oserror_endpoint_skips_and_continues(self):
        d1 = self.make_remote("foo")
        d2 = self.make_remote("bar")
        from unittest.mock import patch
        orig = sync.atomic_copy

        def flaky(src, dst):
            if "foo" in dst:
                raise OSError("boom")
            return orig(src, dst)

        with patch("sync.ENDPOINTS", {"first": d1, "second": d2}), \
             patch("sync.METADATA_FILE", os.path.join(self.repo, "meta.json")), \
             patch("sync.COMMON_DIR", self.common), patch("sync.git_commit", return_value=True), \
             patch("sync.atomic_copy", side_effect=flaky), patch("sync.warn") as w:
            code = sync.cmd_collect(argparse.Namespace(only=None, dry_run=False))
        self.assertEqual(code, 0)
        self.assertTrue(os.path.isfile(os.path.join(self.common, "bar", "SKILL.md")))
        self.assertFalse(os.path.exists(os.path.join(self.common, "foo")))
        self.assertTrue(any("first" in str(c.args[0]) and "处理失败" in str(c.args[0]) for c in w.call_args_list))

    def test_collect_writes_manifest(self):
        d = self.make_remote("qux")
        from unittest.mock import patch
        with patch("sync.ENDPOINTS", {"test": d}), patch("sync.METADATA_FILE", os.path.join(self.repo, "meta.json")), \
             patch("sync.COMMON_DIR", self.common), patch("sync.git_commit", return_value=True):
            code = sync.cmd_collect(argparse.Namespace(only=None, dry_run=False))
        self.assertEqual(code, 0)
        manifest = os.path.join(self.repo, "MANIFEST.md")
        self.assertTrue(os.path.isfile(manifest))
        with open(manifest, encoding="utf-8") as f:
            content = f.read()
        self.assertIn("# Skill Manifest", content)
        self.assertIn("| qux |", content)

    def test_collect_dry_run_no_manifest(self):
        d = self.make_remote("quux")
        from unittest.mock import patch
        with patch("sync.ENDPOINTS", {"test": d}), patch("sync.METADATA_FILE", os.path.join(self.repo, "meta.json")), \
             patch("sync.COMMON_DIR", self.common), patch("sync.git_commit", return_value=True):
            code = sync.cmd_collect(argparse.Namespace(only=None, dry_run=True))
        self.assertEqual(code, 0)
        self.assertFalse(os.path.exists(os.path.join(self.repo, "MANIFEST.md")))


class TestPush(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.repo = os.path.join(self.tmp, "repo")
        self.common = os.path.join(self.repo, "common")
        os.makedirs(self.common)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_push_copies_missing_skill(self):
        make_skill(self.common, "foo")
        target = os.path.join(self.tmp, "target")
        from unittest.mock import patch
        with patch("sync.ENDPOINTS", {"test": target}), patch("sync.METADATA_FILE", os.path.join(self.repo, "meta.json")), \
             patch("sync.COMMON_DIR", self.common), patch("sync.git_commit", return_value=True):
            code = sync.cmd_push(argparse.Namespace(only=None, dry_run=False))
        self.assertEqual(code, 0)
        self.assertTrue(os.path.isfile(os.path.join(target, "foo", "SKILL.md")))

    def test_push_is_idempotent(self):
        make_skill(self.common, "foo")
        target = os.path.join(self.tmp, "target")
        from unittest.mock import patch
        with patch("sync.ENDPOINTS", {"test": target}), patch("sync.METADATA_FILE", os.path.join(self.repo, "meta.json")), \
             patch("sync.COMMON_DIR", self.common), patch("sync.git_commit", return_value=True):
            sync.cmd_push(argparse.Namespace(only=None, dry_run=False))
            code = sync.cmd_push(argparse.Namespace(only=None, dry_run=False))
        self.assertEqual(code, 0)
        self.assertTrue(os.path.isfile(os.path.join(target, "foo", "SKILL.md")))

    def test_push_creates_target_dir(self):
        make_skill(self.common, "foo")
        target = os.path.join(self.tmp, "nonexistent", "skills")
        from unittest.mock import patch
        with patch("sync.ENDPOINTS", {"test": target}), patch("sync.METADATA_FILE", os.path.join(self.repo, "meta.json")), \
             patch("sync.COMMON_DIR", self.common), patch("sync.git_commit", return_value=True):
            code = sync.cmd_push(argparse.Namespace(only=None, dry_run=False))
        self.assertEqual(code, 0)
        self.assertTrue(os.path.isfile(os.path.join(target, "foo", "SKILL.md")))

    def test_push_skips_conflict_copies(self):
        make_skill(self.common, "bar")
        make_skill(self.common, "bar@codex")
        with open(os.path.join(self.common, "bar@codex", "SKILL.md"), "a") as f:
            f.write("conflict version")
        target = os.path.join(self.tmp, "target")
        from unittest.mock import patch
        with patch("sync.ENDPOINTS", {"test": target}), patch("sync.METADATA_FILE", os.path.join(self.repo, "meta.json")), \
             patch("sync.COMMON_DIR", self.common), patch("sync.git_commit", return_value=True):
            code = sync.cmd_push(argparse.Namespace(only=None, dry_run=False))
        self.assertEqual(code, 0)
        names = os.listdir(target)
        self.assertIn("bar", names)
        self.assertNotIn("bar@codex", names)

    def test_push_oserror_endpoint_skips_and_continues(self):
        make_skill(self.common, "foo")
        make_skill(self.common, "bar")
        t1 = os.path.join(self.tmp, "t1")
        t2 = os.path.join(self.tmp, "t2")
        from unittest.mock import patch
        orig = sync.atomic_copy

        def flaky(src, dst):
            if "foo" in dst:
                raise OSError("boom")
            return orig(src, dst)

        with patch("sync.ENDPOINTS", {"first": t1, "second": t2}), \
             patch("sync.METADATA_FILE", os.path.join(self.repo, "meta.json")), \
             patch("sync.COMMON_DIR", self.common), patch("sync.git_commit", return_value=True), \
             patch("sync.atomic_copy", side_effect=flaky), patch("sync.warn") as w:
            code = sync.cmd_push(argparse.Namespace(only=None, dry_run=False))
        self.assertEqual(code, 0)
        self.assertTrue(os.path.isfile(os.path.join(t2, "bar", "SKILL.md")))
        self.assertFalse(os.path.exists(os.path.join(t2, "foo")))
        self.assertTrue(any("first" in str(c.args[0]) and "处理失败" in str(c.args[0]) for c in w.call_args_list))

    def test_push_overwrites_changed(self):
        make_skill(self.common, "foo", extra="v1")
        target = os.path.join(self.tmp, "target")
        os.makedirs(target, exist_ok=True)
        make_skill(target, "foo", extra="old version")
        from unittest.mock import patch
        with patch("sync.ENDPOINTS", {"test": target}), patch("sync.METADATA_FILE", os.path.join(self.repo, "meta.json")), \
             patch("sync.COMMON_DIR", self.common), patch("sync.git_commit", return_value=True):
            code = sync.cmd_push(argparse.Namespace(only=None, dry_run=False))
        self.assertEqual(code, 0)
        with open(os.path.join(target, "foo", "SKILL.md")) as f:
            content = f.read()
        self.assertIn("v1", content)


class TestStatus(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_render_manifest_contains_rows(self):
        meta = {
            "version": 1,
            "skills": {
                "foo": {"sha256": "ab" * 32, "sources": ["opencode", "codex"], "updated_at": "t1"},
                "bar": {"sha256": "cd" * 32, "sources": ["codex"], "updated_at": "t2", "conflicts": {"codex": "ef" * 32}},
            },
        }
        text = sync.render_manifest(meta)
        self.assertIn("| foo |", text)
        self.assertIn("abababab", text)
        self.assertIn("| bar |", text)
        self.assertIn("冲突", text)

    def test_render_manifest_empty(self):
        text = sync.render_manifest(sync.empty_metadata())
        self.assertIn("技能总数: 0", text)

    def test_status_counts_only_skill_dirs(self):
        common = os.path.join(self.tmp, "common")
        os.makedirs(common)
        make_skill(common, "real")
        make_skill(common, "real@codex")
        os.makedirs(os.path.join(common, "notes"))
        from unittest.mock import patch
        with patch("sync.ENDPOINTS", {}), \
             patch("sync.METADATA_FILE", os.path.join(self.tmp, "meta.json")), \
             patch("sync.COMMON_DIR", common), patch("sync.info") as i:
            code = sync.cmd_status(argparse.Namespace(only=None))
        self.assertEqual(code, 0)
        self.assertTrue(any("1 技能" in str(c.args[0]) for c in i.call_args_list))

    def test_status_missing_endpoint_warns(self):
        from unittest.mock import patch
        with patch("sync.ENDPOINTS", {"ghost": os.path.join(self.tmp, "nope")}), \
             patch("sync.METADATA_FILE", os.path.join(self.tmp, "meta.json")), \
             patch("sync.COMMON_DIR", os.path.join(self.tmp, "common")), \
             patch("sync.info"), patch("sync.warn") as w:
            code = sync.cmd_status(argparse.Namespace(only=None))
        self.assertEqual(code, 0)
        self.assertTrue(any("ghost" in str(c.args[0]) for c in w.call_args_list))


class TestSelftest(unittest.TestCase):
    def test_selftest_returns_zero(self):
        from unittest.mock import patch
        with patch("sync.REPO_DIR", tempfile.mkdtemp()), \
             patch("sync.ENDPOINTS", {}):
            code = sync.cmd_selftest(argparse.Namespace(only=None, dry_run=False))
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
