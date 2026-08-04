import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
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


class TestBuildState(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.repo = os.path.join(self.tmp, "repo")
        self.common = os.path.join(self.repo, "common")
        os.makedirs(self.common)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def setup_env(self, endpoints, meta=None):
        from unittest.mock import patch
        self.ep = endpoints
        if meta is not None:
            sync.save_metadata(os.path.join(self.repo, "meta.json"), meta)
        return patch.multiple("sync", COMMON_DIR=self.common,
                              METADATA_FILE=os.path.join(self.repo, "meta.json"),
                              ENDPOINTS=self.ep)

    def test_state_structure(self):
        make_skill(self.common, "foo")
        d = os.path.join(self.tmp, "opencode")
        make_skill(d, "foo")
        with self.setup_env({"opencode": d}):
            state = sync.build_state()
        self.assertEqual(state["summary"]["total_skills"], 1)
        self.assertEqual(state["summary"]["conflict_count"], 0)
        self.assertEqual(state["summary"]["endpoint_count"], 1)
        self.assertIn("generated_at", state)
        self.assertEqual(len(state["skills"]), 1)
        self.assertEqual(state["skills"][0]["name"], "foo")
        self.assertEqual(state["skills"][0]["endpoint_state"]["opencode"], "same")
        self.assertEqual(state["endpoints"]["opencode"]["diff"]["same"], 1)

    def test_state_diff_classification(self):
        # common: foo(same), bar(different), baz(missing); endpoint extra: qux
        make_skill(self.common, "foo", extra="v1")
        make_skill(self.common, "bar", extra="v1")
        make_skill(self.common, "baz", extra="v1")
        d = os.path.join(self.tmp, "ep")
        make_skill(d, "foo", extra="v1")
        make_skill(d, "bar", extra="v2-different")
        make_skill(d, "qux", extra="local-only")
        with self.setup_env({"ep": d}):
            state = sync.build_state()
        diff = state["endpoints"]["ep"]["diff"]
        self.assertEqual(diff["same"], 1)          # foo
        self.assertEqual(diff["different"], 1)     # bar
        self.assertEqual(diff["missing"], 1)       # baz
        self.assertEqual(diff["extra"], 1)         # qux
        by_name = {s["name"]: s for s in state["skills"]}
        self.assertEqual(by_name["foo"]["endpoint_state"]["ep"], "same")
        self.assertEqual(by_name["bar"]["endpoint_state"]["ep"], "different")
        self.assertEqual(by_name["baz"]["endpoint_state"]["ep"], "missing")

    def test_state_conflict_entry(self):
        make_skill(self.common, "pdf")
        make_skill(self.common, "pdf@opencode")
        meta = {"version": 1, "skills": {"pdf": {
            "sha256": "ab" * 32, "sources": ["codex"], "updated_at": "t",
            "conflicts": {"opencode": "cd" * 32}}}}
        d = os.path.join(self.tmp, "opencode")
        make_skill(d, "pdf")
        with self.setup_env({"opencode": d}, meta=meta):
            state = sync.build_state()
        self.assertEqual(state["summary"]["conflict_count"], 1)
        c = state["conflicts"][0]
        self.assertEqual(c["name"], "pdf")
        self.assertEqual(c["endpoint"], "opencode")
        self.assertEqual(c["versions"], ["common/pdf", "common/pdf@opencode"])
        self.assertEqual(c["sha256"], ["ab" * 32, "cd" * 32])

    def test_state_missing_endpoint(self):
        make_skill(self.common, "foo")
        with self.setup_env({"ghost": os.path.join(self.tmp, "nope")}):
            state = sync.build_state()
        self.assertFalse(state["endpoints"]["ghost"]["exists"])
        self.assertEqual(state["endpoints"]["ghost"]["count"], 0)
        self.assertEqual(state["endpoints"]["ghost"]["diff"],
                         {"missing": 1, "same": 0, "different": 0, "extra": 0})

    def test_state_corrupt_metadata(self):
        make_skill(self.common, "foo")
        with open(os.path.join(self.repo, "meta.json"), "w") as f:
            f.write("{broken")
        d = os.path.join(self.tmp, "ep")
        make_skill(d, "foo")
        with self.setup_env({"ep": d}):
            state = sync.build_state()
        self.assertEqual(state["summary"]["total_skills"], 1)
        self.assertEqual(state["summary"]["conflict_count"], 0)
        self.assertEqual(state["skills"][0]["sha8"], "")  # 无清单条目时校验和为空

    def test_state_sha8_and_sources(self):
        make_skill(self.common, "foo")
        d = os.path.join(self.tmp, "ep")
        make_skill(d, "foo")
        meta = {"version": 1, "skills": {"foo": {
            "sha256": "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d8e9f0a1b2",
            "sources": ["ep"], "updated_at": "2026-08-04T00:00:00+00:00"}}}
        with self.setup_env({"ep": d}, meta=meta):
            state = sync.build_state()
        s = state["skills"][0]
        self.assertEqual(s["sha8"], "a1b2c3d4")
        self.assertEqual(s["sources"], ["ep"])
        self.assertEqual(s["updated_at"], "2026-08-04T00:00:00+00:00")


class TestServe(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.repo = os.path.join(self.tmp, "repo")
        self.common = os.path.join(self.repo, "common")
        os.makedirs(self.common)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def start_server(self, port=0, endpoints=None, meta=None):
        from unittest.mock import patch
        eps = endpoints or {"ep": os.path.join(self.tmp, "ep")}
        p = patch.multiple("sync", COMMON_DIR=self.common,
                           METADATA_FILE=os.path.join(self.repo, "meta.json"),
                           ENDPOINTS=eps)
        p.start()
        self.addCleanup(p.stop)
        args = argparse.Namespace(port=port, host="127.0.0.1")
        sync._serve_httpd = None
        self.serve_result = []
        self.serve_thread = threading.Thread(
            target=lambda: self.serve_result.append(sync.cmd_serve(args)),
            daemon=True)
        self.serve_thread.start()
        deadline = time.time() + 10
        while sync._serve_httpd is None and time.time() < deadline:
            time.sleep(0.05)
        self.assertIsNotNone(sync._serve_httpd, "服务器未在 10s 内就绪")
        return sync._serve_httpd

    def stop_server(self, httpd):
        httpd.shutdown()
        httpd.server_close()
        self.serve_thread.join(timeout=5)
        self.assertEqual(self.serve_result, [0])

    def request(self, httpd, path):
        import urllib.request
        port = httpd.server_address[1]
        return urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5)

    def test_serve_api_state(self):
        make_skill(self.common, "foo")
        make_skill(os.path.join(self.tmp, "ep"), "foo")
        httpd = self.start_server()
        try:
            with self.request(httpd, "/api/state") as r:
                self.assertEqual(r.status, 200)
                self.assertIn("application/json", r.headers["Content-Type"])
                data = json.load(r)
            self.assertEqual(data["summary"]["total_skills"], 1)
            self.assertEqual(data["endpoints"]["ep"]["diff"]["same"], 1)
        finally:
            self.stop_server(httpd)

    def test_serve_html_page(self):
        make_skill(self.common, "foo")
        httpd = self.start_server()
        try:
            with self.request(httpd, "/") as r:
                self.assertEqual(r.status, 200)
                self.assertIn("text/html", r.headers["Content-Type"])
                body = r.read().decode("utf-8")
            self.assertIn("<html", body)
            self.assertIn("skill-sync", body)
            self.assertIn("/api/state", body)
            self.assertIn("chart-container", body)
        finally:
            self.stop_server(httpd)

    def test_serve_404(self):
        httpd = self.start_server()
        try:
            import urllib.error
            with self.assertRaises(urllib.error.HTTPError) as cm:
                self.request(httpd, "/nope")
            self.assertEqual(cm.exception.code, 404)
        finally:
            self.stop_server(httpd)

    def test_serve_port_in_use(self):
        import socket
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        port = s.getsockname()[1]
        try:
            args = argparse.Namespace(port=port, host="127.0.0.1")
            self.assertEqual(sync.cmd_serve(args), 1)
        finally:
            s.close()

    def test_serve_open_port_in_use_opens_browser(self):
        from unittest.mock import patch
        import socket
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        port = s.getsockname()[1]
        try:
            with patch("sync.webbrowser") as wb:
                args = argparse.Namespace(port=port, host="127.0.0.1", open=True)
                self.assertEqual(sync.cmd_serve(args), 0)
            wb.open.assert_called_once()
        finally:
            s.close()


class TestPageHTML(unittest.TestCase):
    def test_page_contains_all_modules(self):
        html = sync.PAGE_HTML
        for marker in ["概览", "chart-container", "冲突面板", "端间差异", "明细表",
                       "endpoint_state", "fetch('/api/state')", "chart.js", "降级"]:
            self.assertIn(marker, html, f"缺少标记: {marker}")

    def test_page_no_placeholder(self):
        self.assertNotIn("占位页", sync.PAGE_HTML)


class TestRepoDir(unittest.TestCase):
    def setUp(self):
        os.environ.pop("SKILL_SYNC_REPO", None)

    def test_env_priority(self):
        from unittest.mock import patch
        with patch.dict(os.environ, {"SKILL_SYNC_REPO": "/tmp/custom"}):
            self.assertEqual(sync._resolve_repo_dir(), "/tmp/custom")

    def test_frozen_uses_home(self):
        from unittest.mock import patch
        with patch.object(sys, "frozen", True, create=True):
            self.assertEqual(sync._resolve_repo_dir(), os.path.expanduser("~/skill-sync"))

    def test_dev_uses_script_dir(self):
        self.assertEqual(sync._resolve_repo_dir(), os.path.dirname(os.path.abspath(sync.__file__)))


class TestVersion(unittest.TestCase):
    def test_version_file_priority(self):
        from unittest.mock import patch
        tmp = tempfile.mkdtemp()
        try:
            with open(os.path.join(tmp, "VERSION.txt"), "w") as f:
                f.write("1.2.3\n")
            with patch.object(sys, "_MEIPASS", tmp, create=True):
                self.assertEqual(sync._read_version(), "1.2.3")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_version_fallback(self):
        from unittest.mock import patch
        with patch.object(sys, "_MEIPASS", "/nonexistent", create=True):
            self.assertEqual(sync._read_version(), sync.__version__)


class TestWindowed(unittest.TestCase):
    def test_is_windowed_true(self):
        from unittest.mock import patch
        with patch.object(sys, "frozen", True, create=True), patch.object(sys, "stderr", None):
            self.assertTrue(sync._is_windowed())

    def test_is_windowed_false_when_stderr_valid(self):
        from unittest.mock import patch
        with patch.object(sys, "frozen", True, create=True):
            self.assertFalse(sync._is_windowed())

    def test_info_writes_serve_log_when_windowed(self):
        from unittest.mock import patch
        tmp = tempfile.mkdtemp()
        try:
            with patch.object(sys, "frozen", True, create=True), \
                 patch.object(sys, "stderr", None), \
                 patch.multiple("sync", REPO_DIR=tmp):
                sync.info("hello windowed")
            with open(os.path.join(tmp, "serve.log"), encoding="utf-8") as f:
                self.assertIn("hello windowed", f.read())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_info_no_log_when_not_windowed(self):
        from unittest.mock import patch
        tmp = tempfile.mkdtemp()
        try:
            with patch.multiple("sync", REPO_DIR=tmp), patch("sync._safe_print") as sp:
                sync.info("normal")
            sp.assert_called_once()
            self.assertFalse(os.path.exists(os.path.join(tmp, "serve.log")))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestOneClick(unittest.TestCase):
    def test_no_args_runs_serve_with_open(self):
        from unittest.mock import patch
        calls = []

        def fake_serve(args):
            calls.append(args)
            return 0

        with patch.object(sys, "argv", ["sync.py"]), patch("sync.cmd_serve", side_effect=fake_serve):
            code = sync.main()
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0].open)
        self.assertEqual(calls[0].command, "serve")

    def test_version_flag_prints(self):
        from unittest.mock import patch
        with patch.object(sys, "argv", ["sync.py", "--version"]), patch("sync.info") as inf:
            code = sync.main()
        self.assertEqual(code, 0)
        inf.assert_called_once()
        self.assertIn("skill-sync", inf.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
