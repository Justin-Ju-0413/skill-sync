# skill-sync 通用技能同步工具 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 实现一个零依赖 Python 单文件工具，通过中心 git 仓库同步本机四种 agent（opencode/claude/codex/hermes）的通用 SKILL.md 技能。

**Architecture:** `~/skill-sync/sync.py` 单文件实现全部命令（collect/push/status/conflicts/selftest），以 `~/skill-sync/metadata.json` 为机器可读清单、`common/` 为技能本体存储。所有目录扫描/校验和/复制用 Python 标准库（os/shutil/hashlib/json/tempfile/subprocess），测试用标准库 unittest（独立 `test_sync.py`）。

**Tech Stack:** Python 3.8+（仅标准库）、git CLI（自动提交）

## Global Constraints

- 工具本体必须是单个 `sync.py` 文件，零第三方依赖
- Python 版本 >= 3.8
- 端映射（硬编码，见 spec）：
  - opencode → `~/.config/opencode/skills`
  - claude → `~/.claude/skills`
  - codex → `~/.codex/skills`
  - hermes → `~/.hermes/skills`
- 技能目录判定：目录内存在 `SKILL.md` 文件
- 忽略规则：无 `SKILL.md` 的目录、以 `.` 开头的目录、任何 `.zip`/`.zip/` 内容
- 校验和：目录内所有文件按相对路径排序后逐个级联计算 SHA-256（`sha256(relpath + b"\x00" + 文件内容)` 顺序级联）
- 冲突命名：`name`（先见者）+ `name@来源端`（后见者）
- 所有变更命令支持 `--only opencode,codex` 和 `--dry-run`
- 每端路径不可用时跳过该端并警告（不中断）
- 自动 git commit 失败仅警告，不影响文件操作
- 不自动删除任何端上的技能文件（无删除传播）

---

### Task 1: CLI 骨架、端配置与核心工具函数

**Files:**
- Create: `/Users/gstar/skill-sync/sync.py`
- Test: `/Users/gstar/skill-sync/test_sync.py`

**Interfaces:**
- Consumes: 无（首个任务）
- Produces:
  - `ENDPOINTS: dict[str, str]` — 四端名称→路径
  - `REPO_DIR: str` — 仓库根目录（脚本自身所在目录）
  - `COMMON_DIR: str` — `REPO_DIR/common`
  - `METADATA_FILE: str` — `REPO_DIR/metadata.json`
  - `def dir_sha256(path: str) -> str` — 目录内容级联 SHA-256，返回 64 位 hex
  - `def is_skill_dir(path: str) -> bool` — 目录含 SKILL.md 且不以 `.` 开头
  - `def scan_skills(root: str) -> dict[str, str]` — 返回 `{技能名: sha256}`（root 不存在或不可读返回 `{}`）
  - `def copy_tree(src: str, dst: str) -> None` — 递归复制，跳过目标 `.git`
  - `def warn(msg: str) -> None` — 黄色 stderr 警告
  - `def info(msg: str) -> None` — 普通 stdout 信息

- [ ] **Step 1: 写失败测试**

创建 `test_sync.py`：

```python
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
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -5`
Expected: `ModuleNotFoundError: No module named 'sync'`

- [ ] **Step 3: 实现最小代码**

创建 `sync.py`：

```python
#!/usr/bin/env python3
"""skill-sync — 跨 agent 通用 SKILL.md 技能同步工具。

零第三方依赖。通过 ~/skill-sync 中心 git 仓库在 opencode / claude /
codex / hermes 四端 skills 目录间同步通用技能。
"""
import argparse
import hashlib
import os
import shutil
import sys

REPO_DIR = os.path.dirname(os.path.abspath(__file__))
COMMON_DIR = os.path.join(REPO_DIR, "common")
METADATA_FILE = os.path.join(REPO_DIR, "metadata.json")

ENDPOINTS = {
    "opencode": os.path.expanduser("~/.config/opencode/skills"),
    "claude": os.path.expanduser("~/.claude/skills"),
    "codex": os.path.expanduser("~/.codex/skills"),
    "hermes": os.path.expanduser("~/.hermes/skills"),
}

# 使 `python3 sync.py` 直接运行时也能以 `import sync` / patch.multiple("sync")
# 方式被 selftest 与单元测试引用（模块名统一为 "sync"）。
sys.modules.setdefault("sync", sys.modules[__name__])


def warn(msg):
    print(f"\033[33mWARN: {msg}\033[0m", file=sys.stderr)


def info(msg):
    print(msg)


def is_skill_dir(path):
    if os.path.basename(path).startswith("."):
        return False
    if not os.path.isdir(path):
        return False
    return os.path.isfile(os.path.join(path, "SKILL.md"))


def dir_sha256(path):
    """对目录内所有文件按相对路径排序后级联计算 SHA-256。

    跳过以 . 开头的文件/目录。空目录返回空串的哈希（有定义，可复现）。
    """
    h = hashlib.sha256()
    for rel, files in _walk_sorted(path):
        for fname in sorted(files):
            if fname.startswith("."):
                continue
            fpath = os.path.join(path, rel, fname)
            relpath = os.path.join(rel, fname) if rel else fname
            h.update(relpath.encode("utf-8"))
            h.update(b"\x00")
            with open(fpath, "rb") as f:
                h.update(f.read())
    return h.hexdigest()


def _walk_sorted(root):
    """生成 (相对目录, [文件名])，按名字排序，跳过隐藏项。"""
    items = sorted(os.listdir(root))
    yield ("", [i for i in items if not i.startswith(".") and os.path.isfile(os.path.join(root, i))])
    for item in items:
        if item.startswith("."):
            continue
        full = os.path.join(root, item)
        if os.path.isdir(full):
            yield from _walk_sorted_inner(root, full, item)


def _walk_sorted_inner(root, full, rel):
    yield (rel, [i for i in sorted(os.listdir(full)) if not i.startswith(".") and os.path.isfile(os.path.join(full, i))])
    for item in sorted(os.listdir(full)):
        if item.startswith("."):
            continue
        sub = os.path.join(full, item)
        if os.path.isdir(sub):
            yield from _walk_sorted_inner(root, sub, os.path.join(rel, item))


def scan_skills(root):
    """返回 {技能名: sha256}。root 不存在或不可读返回 {}。"""
    if not os.path.isdir(root):
        return {}
    result = {}
    try:
        for name in sorted(os.listdir(root)):
            path = os.path.join(root, name)
            if is_skill_dir(path):
                result[name] = dir_sha256(path)
    except OSError:
        return {}
    return result


def copy_tree(src, dst):
    os.makedirs(dst, exist_ok=True)
    for item in os.listdir(src):
        if item == ".git" or item.startswith("."):
            continue
        s = os.path.join(src, item)
        d = os.path.join(dst, item)
        if os.path.isdir(s):
            shutil.copytree(s, d, dirs_exist_ok=True)
        else:
            shutil.copy2(s, d)


def main():
    parser = argparse.ArgumentParser(description="skill-sync 跨 agent 技能同步")
    parser.add_argument("command", choices=["collect", "push", "status", "conflicts", "selftest"])
    parser.add_argument("--only", help="逗号分隔的端名，如 opencode,codex")
    parser.add_argument("--dry-run", action="store_true", help="只打印将要执行的操作")
    args = parser.parse_args()
    if args.command == "selftest":
        from sync import cmd_selftest
        return cmd_selftest(args)
    return parser.error(f"command {args.command} not implemented yet")


if __name__ == "__main__":
    sys.exit(main())
```

（`cmd_selftest` 在 Task 6 实现；此处的 `from sync import cmd_selftest` 会在 Task 6 前永远不会被真实调用——`main()` 仅在本任务用于 `--help` 冒烟测试。）

- [ ] **Step 4: 运行测试确认通过**

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -5`
Expected: `OK`（全部通过）

- [ ] **Step 5: CLI 冒烟测试**

Run: `cd ~/skill-sync && python3 sync.py --help && python3 sync.py collect --dry-run`
Expected: `--help` 正常输出；`collect --dry-run` 打印 usage 错误（未实现，预期行为）

- [ ] **Step 6: Commit**

```bash
cd ~/skill-sync && git add sync.py test_sync.py && git commit -m "feat: CLI 骨架、端配置与核心工具函数"
```

---

### Task 2: metadata 读写与技能差异对比

**Files:**
- Modify: `/Users/gstar/skill-sync/sync.py`
- Modify: `/Users/gstar/skill-sync/test_sync.py`

**Interfaces:**
- Consumes: Task 1 的 `REPO_DIR`、`COMMON_DIR`、`METADATA_FILE`、`dir_sha256`、`scan_skills`、`warn`、`info`
- Produces:
  - `def load_metadata(path: str) -> dict` — 文件不存在或损坏返回 `{"version": 1, "skills": {}}`
  - `def save_metadata(path: str, data: dict) -> None` — JSON 格式化写入
  - `def compare_skills(remote: dict[str, str], manifest: dict[str, dict]) -> dict` — 返回 `{"new": [...], "same": [...], "changed": [...], "conflict": [...]}`，每项为 `(name, sha)` 元组列表
  - `def empty_metadata() -> dict` — `{"version": 1, "skills": {}}`

metadata.json 结构（Task 2 引入）：

```json
{
  "version": 1,
  "skills": {
    "frontend-design": {
      "sha256": "abc123...",
      "sources": ["opencode"],
      "updated_at": "2026-08-04T00:00:00Z"
    }
  }
}
```

- [ ] **Step 1: 写失败测试**

在 `test_sync.py` 追加：

```python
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
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -8`
Expected: FAIL（`AttributeError: module 'sync' has no attribute 'load_metadata'`）

- [ ] **Step 3: 实现**

在 `sync.py` 追加：

```python
import datetime
import json


def empty_metadata():
    return {"version": 1, "skills": {}}


def load_metadata(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or "skills" not in data:
            return empty_metadata()
        return data
    except (OSError, ValueError):
        return empty_metadata()


def save_metadata(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def compare_skills(remote, manifest):
    """remote: {name: sha}；manifest: {name: {sha256, conflicts?...}}。

    返回四类列表，每项 (name, sha)：
      new      远程有、清单无
      same     校验和一致
      changed  校验和不同且非冲突项
      conflict 清单中标记过冲突的项（远程侧）
    """
    result = {"new": [], "same": [], "changed": [], "conflict": []}
    for name, sha in sorted(remote.items()):
        entry = manifest.get(name)
        if entry is None:
            result["new"].append((name, sha))
        elif entry.get("sha256") == sha:
            result["same"].append((name, sha))
        elif "conflicts" in entry:
            result["conflict"].append((name, sha))
        else:
            result["changed"].append((name, sha))
    return result
```

（`datetime` 供后续任务使用。）

- [ ] **Step 4: 运行测试确认通过**

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -5`
Expected: `OK`

- [ ] **Step 5: Commit**

```bash
cd ~/skill-sync && git add sync.py test_sync.py && git commit -m "feat: metadata 读写与技能差异对比"
```

---

### Task 3: collect 命令（收集到中心仓库）

**Files:**
- Modify: `/Users/gstar/skill-sync/sync.py`
- Modify: `/Users/gstar/skill-sync/test_sync.py`

**Interfaces:**
- Consumes: Task 1-2 的 `ENDPOINTS`、`COMMON_DIR`、`METADATA_FILE`、`scan_skills`、`copy_tree`、`load_metadata`、`save_metadata`、`compare_skills`、`warn`、`info`、`dir_sha256`、`is_skill_dir`
- Produces:
  - `def parse_only(args) -> list[str] | None` — 解析 `--only`，非法端名报错退出；None 表示全部
  - `def cmd_collect(args) -> int` — 返回 0（成功）或 1
  - `def git_commit(repo_dir: str, message: str) -> bool` — 仓库无 `.git` 先 `git init`；提交成功返回 True
  - `def atomic_copy(src: str, dst: str) -> None` — 复制到 `dst.tmp-<pid>` 后原子 rename

collect 算法（与 spec 一致）：
1. 对每个启用的端：`scan_skills` 得到远程技能
2. 以 `common/` 实际内容为基准逐技能判断（不依赖 manifest 的 changed 覆盖逻辑）：
   - `common/name` 存在且内容一致 → 跳过
   - `common/name` 存在但内容不同 → 冲突：复制为 `name@来源端`，`conflicts[来源端]=sha` 入清单（绝不覆盖主副本）
   - `common/name` 不存在 → 新增：复制为 `name`，`sources` 合并来源端
3. 更新清单 `sources` 合并、`updated_at`、`sha256`
4. 非 dry-run：保存 metadata + git commit；dry-run 只打印

- [ ] **Step 1: 写失败测试**

在 `test_sync.py` 追加：

```python
class TestCollect(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.repo = os.path.join(self.tmp, "repo")
        self.common = os.path.join(self.repo, "common")
        os.makedirs(self.common)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_remote(self, skill, sha_overwrite=None, conflicts=None):
        """构造一个临时"端"，返回路径。"""
        d = os.path.join(self.tmp, "remote_" + skill)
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


if __name__ == "__main__":
    unittest.main()
```

注意：测试中 `argparse` 需在 test_sync.py 顶部 `import argparse`。

- [ ] **Step 2: 运行测试确认失败**

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -8`
Expected: FAIL（`AttributeError: module 'sync' has no attribute 'cmd_collect'`）

- [ ] **Step 3: 实现**

在 `sync.py` 追加：

```python
import subprocess
import tempfile


def parse_only(args):
    """返回端名列表或 None（全部）。非法端名 → 报错并退出。"""
    if not args.only:
        return None
    names = [n.strip() for n in args.only.split(",") if n.strip()]
    invalid = [n for n in names if n not in ENDPOINTS]
    if invalid:
        print(f"error: 未知端名: {', '.join(invalid)}（可用: {', '.join(ENDPOINTS)}）", file=sys.stderr)
        sys.exit(1)
    return names


def git_commit(repo_dir, message):
    """仓库无 .git 先 init；提交成功返回 True。"""
    try:
        if not os.path.isdir(os.path.join(repo_dir, ".git")):
            subprocess.run(["git", "init"], cwd=repo_dir, check=True, capture_output=True)
        subprocess.run(["git", "add", "-A"], cwd=repo_dir, check=True, capture_output=True)
        result = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=repo_dir, capture_output=True)
        if result.returncode == 0:
            return True  # 无变更
        subprocess.run(["git", "commit", "-m", message], cwd=repo_dir, check=True, capture_output=True)
        return True
    except (OSError, subprocess.CalledProcessError):
        warn(f"git 提交失败（{message}）")
        return False


def atomic_copy(src, dst):
    """复制 src 目录到 dst.tmp-<pid>，成功后原子替换 dst。"""
    tmp = f"{dst}.tmp-{os.getpid()}"
    if os.path.exists(tmp):
        shutil.rmtree(tmp)
    shutil.copytree(src, tmp)
    if os.path.exists(dst):
        shutil.rmtree(dst)
    os.rename(tmp, dst)


def cmd_collect(args):
    endpoints = ENDPOINTS if parse_only(args) is None else {n: ENDPOINTS[n] for n in parse_only(args)}
    meta = load_metadata(METADATA_FILE)
    skills = meta.setdefault("skills", {})
    os.makedirs(COMMON_DIR, exist_ok=True)
    stats = {"new": 0, "updated": 0, "conflict": 0, "skipped": 0}
    actions = []

    for endpoint, path in sorted(endpoints.items()):
        remote = scan_skills(path)
        if not remote:
            if not os.path.isdir(path):
                warn(f"端 {endpoint} 路径不存在: {path}")
            continue
        for name, sha in sorted(remote.items()):
            src = os.path.join(path, name)
            existing = os.path.join(COMMON_DIR, name)
            if os.path.isdir(existing):
                if dir_sha256(existing) == sha:
                    stats["skipped"] += 1
                    continue
                dest_name = f"{name}@{endpoint}"
                entry = skills.setdefault(name, {})
                conflicts = entry.setdefault("conflicts", {})
                conflicts[endpoint] = sha
                stats["conflict"] += 1
            else:
                entry = skills.setdefault(name, {"sha256": sha, "sources": [], "updated_at": _now()})
                entry["sha256"] = sha
                sources = entry.setdefault("sources", [])
                if endpoint not in sources:
                    sources.append(endpoint)
                entry["updated_at"] = _now()
                stats["new"] += 1
                dest_name = name
            dst = os.path.join(COMMON_DIR, dest_name)
            actions.append(f"collect {endpoint}:{name} -> common/{dest_name}")
            if not args.dry_run:
                atomic_copy(src, dst)

    for a in actions:
        info(a)
    info(f"collect 完成: {stats['new']} 新增, {stats['updated']} 更新, {stats['conflict']} 冲突, {stats['skipped']} 跳过")
    if args.dry_run:
        return 0
    save_metadata(METADATA_FILE, meta)
    git_commit(REPO_DIR, f"sync: collect {stats['new']} new, {stats['updated']} updated, {stats['conflict']} conflict")
    return 0


def _now():
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
```

（`import subprocess` 用于 git_commit；`import tempfile` 本任务未使用，无害保留或删除均可。）

- [ ] **Step 4: 运行测试确认通过**

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -5`
Expected: `OK`

- [ ] **Step 5: Commit**

```bash
cd ~/skill-sync && git add sync.py test_sync.py && git commit -m "feat: collect 命令收集技能到中心仓库"
```

---

### Task 4: push 命令（分发到各端）

**Files:**
- Modify: `/Users/gstar/skill-sync/sync.py`
- Modify: `/Users/gstar/skill-sync/test_sync.py`

**Interfaces:**
- Consumes: Task 1-3 的 `ENDPOINTS`、`COMMON_DIR`、`METADATA_FILE`、`scan_skills`、`atomic_copy`、`load_metadata`、`save_metadata`、`warn`、`info`、`parse_only`、`git_commit`、`dir_sha256`
- Produces:
  - `def cmd_push(args) -> int`

push 算法：
1. 对每端：`scan_skills` 当前状态
2. 对 `common/` 中每个技能（跳过 `name@来源端` 冲突副本）：比较目标端校验和 → 不同/缺失则 `atomic_copy` 到目标端（目录不存在自动创建）
3. 冲突副本（`name@来源端`）不推送；冲突项在输出中提示
4. 统计 updated/skipped；dry-run 只打印

- [ ] **Step 1: 写失败测试**

在 `test_sync.py` 追加：

```python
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


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -8`
Expected: FAIL（`AttributeError: module 'sync' has no attribute 'cmd_push'`）

- [ ] **Step 3: 实现**

在 `sync.py` 追加：

```python
def cmd_push(args):
    endpoints = ENDPOINTS if parse_only(args) is None else {n: ENDPOINTS[n] for n in parse_only(args)}
    meta = load_metadata(METADATA_FILE)
    skills = meta.get("skills", {})
    stats = {"updated": 0, "skipped": 0}
    actions = []

    common_names = sorted(
        n for n in os.listdir(COMMON_DIR)
        if os.path.isdir(os.path.join(COMMON_DIR, n)) and not n.startswith(".") and "@" not in n
    ) if os.path.isdir(COMMON_DIR) else []

    for endpoint, path in sorted(endpoints.items()):
        os.makedirs(path, exist_ok=True)
        remote = scan_skills(path)
        for name in common_names:
            src = os.path.join(COMMON_DIR, name)
            if "@" in name:
                continue
            entry = skills.get(name)
            if entry and "conflicts" in entry:
                info(f"skip {endpoint}:{name}（存在冲突副本，请手动处理: conflicts 命令）")
                continue
            dst = os.path.join(path, name)
            if remote.get(name) == dir_sha256(src):
                stats["skipped"] += 1
                continue
            actions.append(f"push {name} -> {endpoint}/")
            stats["updated"] += 1
            if not args.dry_run:
                atomic_copy(src, dst)

    for a in actions:
        info(a)
    info(f"push 完成: {stats['updated']} 更新, {stats['skipped']} 跳过")
    if not args.dry_run:
        git_commit(REPO_DIR, f"sync: push {stats['updated']} updated, {stats['skipped']} skipped")
    return 0
```

- [ ] **Step 4: 运行测试确认通过**

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -5`
Expected: `OK`

- [ ] **Step 5: Commit**

```bash
cd ~/skill-sync && git add sync.py test_sync.py && git commit -m "feat: push 命令分发技能到各端"
```

---

### Task 5: status / conflicts 命令与 MANIFEST.md

**Files:**
- Modify: `/Users/gstar/skill-sync/sync.py`
- Modify: `/Users/gstar/skill-sync/test_sync.py`

**Interfaces:**
- Consumes: Task 1-4 的 `ENDPOINTS`、`COMMON_DIR`、`METADATA_FILE`、`scan_skills`、`load_metadata`、`save_metadata`、`compare_skills`、`info`、`warn`、`dir_sha256`
- Produces:
  - `def render_manifest(meta: dict) -> str` — 渲染 MANIFEST.md 文本
  - `def cmd_status(args) -> int` — 打印各端数量/差异摘要
  - `def cmd_conflicts(args) -> int` — 打印所有冲突详情

MANIFEST.md 格式：

```markdown
# Skill Manifest
生成时间: 2026-08-04T12:00:00Z
技能总数: 5 | 冲突: 1

| 技能 | 校验和(8位) | 来源 | 冲突 |
|---|---|---|---|
| foo | ab12cd34 | opencode,codex | - |
| bar | 5566aabb | codex | codex(不同) |
```

- [ ] **Step 1: 写失败测试**

在 `test_sync.py` 追加：

```python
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

    def test_status_missing_endpoint_warns(self):
        from unittest.mock import patch
        with patch("sync.ENDPOINTS", {"ghost": os.path.join(self.tmp, "nope")}), \
             patch("sync.METADATA_FILE", os.path.join(self.tmp, "meta.json")), \
             patch("sync.COMMON_DIR", os.path.join(self.tmp, "common")), \
             patch("sync.info"), patch("sync.warn") as w:
            code = sync.cmd_status(argparse.Namespace(only=None))
        self.assertEqual(code, 0)
        self.assertTrue(any("ghost" in str(c.args[0]) for c in w.call_args_list))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -8`
Expected: FAIL（`AttributeError: module 'sync' has no attribute 'render_manifest'`）

- [ ] **Step 3: 实现**

在 `sync.py` 追加：

```python
def render_manifest(meta):
    skills = meta.get("skills", {})
    conflicts = sum(1 for e in skills.values() if "conflicts" in e)
    lines = [
        "# Skill Manifest",
        f"生成时间: {_now()}",
        f"技能总数: {len(skills)} | 冲突: {conflicts}",
        "",
        "| 技能 | 校验和(8位) | 来源 | 冲突 |",
        "|---|---|---|---|",
    ]
    for name in sorted(skills):
        entry = skills[name]
        sha = entry.get("sha256", "?" )[:8]
        sources = ",".join(entry.get("sources", [])) or "-"
        cfl = ",".join(entry.get("conflicts", {}).keys()) or "-"
        lines.append(f"| {name} | {sha} | {sources} | {cfl} |")
    return "\n".join(lines) + "\n"


def cmd_status(args):
    meta = load_metadata(METADATA_FILE)
    skills = meta.get("skills", {})
    common_count = len(os.listdir(COMMON_DIR)) if os.path.isdir(COMMON_DIR) else 0
    info(f"中心仓库: {common_count} 技能, {sum(1 for e in skills.values() if 'conflicts' in e)} 冲突")
    endpoints = ENDPOINTS if parse_only(args) is None else {n: ENDPOINTS[n] for n in parse_only(args)}
    for endpoint, path in sorted(endpoints.items()):
        if not os.path.isdir(path):
            warn(f"端 {endpoint} 路径不存在: {path}")
            continue
        remote = scan_skills(path)
        diff = compare_skills(remote, skills)
        info(f"{endpoint}: {len(remote)} 技能 | 新: {len(diff['new'])} 不同: {len(diff['changed'])} 冲突: {len(diff['conflict'])}")
    return 0


def cmd_conflicts(args):
    meta = load_metadata(METADATA_FILE)
    skills = meta.get("skills", {})
    found = False
    for name in sorted(skills):
        entry = skills[name]
        conflicts = entry.get("conflicts", {})
        if conflicts:
            found = True
            info(f"冲突: {name} (common/{name} 与 common/{name}@{','.join(conflicts)})")
    if not found:
        info("无冲突")
    return 0
```

- [ ] **Step 4: 更新 main() 接线并运行测试**

将 `main()` 中的命令分派改为：

```python
    if args.command == "selftest":
        from sync import cmd_selftest
        return cmd_selftest(args)
    handlers = {
        "collect": cmd_collect,
        "push": cmd_push,
        "status": cmd_status,
        "conflicts": cmd_conflicts,
    }
    return handlers[args.command](args)
```

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -5`
Expected: `OK`

- [ ] **Step 5: 冒烟测试 status**

Run: `cd ~/skill-sync && python3 sync.py status`
Expected: 打印中心仓库与四端状态（各端行），无异常

- [ ] **Step 6: Commit**

```bash
cd ~/skill-sync && git add sync.py test_sync.py && git commit -m "feat: status/conflicts 命令与 MANIFEST 渲染"
```

---

### Task 6: selftest 自检与真实四端验收

**Files:**
- Modify: `/Users/gstar/skill-sync/sync.py`

**Interfaces:**
- Consumes: Task 1-5 全部函数
- Produces:
  - `def cmd_selftest(args) -> int` — 在 $TMPDIR 模拟四端跑完整 collect→push→冲突→幂等流程

- [ ] **Step 1: 写失败测试（selftest 用 patch 验证主流程可调用）**

在 `test_sync.py` 追加：

```python
class TestSelftest(unittest.TestCase):
    def test_selftest_returns_zero(self):
        from unittest.mock import patch
        with patch("sync.REPO_DIR", tempfile.mkdtemp()), \
             patch("sync.ENDPOINTS", {}):
            code = sync.cmd_selftest(argparse.Namespace(only=None, dry_run=False))
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -8`
Expected: FAIL（`AttributeError: module 'sync' has no attribute 'cmd_selftest'`）

- [ ] **Step 3: 实现**

在 `sync.py` 追加：

```python
def cmd_selftest(args):
    """在临时目录模拟完整流程：collect → push → 冲突 → 幂等。"""
    import tempfile as _tf
    base = _tf.mkdtemp(prefix="skill-sync-selftest-")
    repo = os.path.join(base, "repo")
    common = os.path.join(repo, "common")
    os.makedirs(common)
    endpoints = {
        "alpha": os.path.join(base, "alpha"),
        "beta": os.path.join(base, "beta"),
    }
    # alpha 有 foo, beta 有 foo(不同) + bar
    _mk_skill(endpoints["alpha"], "foo", extra="v1")
    _mk_skill(endpoints["beta"], "foo", extra="v2-different")
    _mk_skill(endpoints["beta"], "bar", extra="unique")
    # 干扰项：zip、无 SKILL.md、隐藏目录
    os.makedirs(os.path.join(endpoints["alpha"], "junk.zip"))
    os.makedirs(os.path.join(endpoints["alpha"], "plain"))
    os.makedirs(os.path.join(endpoints["alpha"], ".hidden"))

    ns = argparse.Namespace(only=None, dry_run=False)
    with _patched(repo, common, endpoints):
        assert sync.cmd_collect(ns) == 0, "collect 失败"
        meta = sync.load_metadata(os.path.join(repo, "metadata.json"))
        assert "foo" in meta["skills"], "foo 未入清单"
        assert "bar" in meta["skills"], "bar 未入清单"
        assert "beta" in meta["skills"]["foo"]["conflicts"], "foo 冲突未记录"
        assert os.path.isdir(os.path.join(common, "foo@beta")), "冲突副本缺失"
        assert not os.path.exists(os.path.join(common, "junk.zip")), "zip 不应入仓库"
        assert not os.path.exists(os.path.join(common, "plain")), "无 SKILL.md 不应入仓库"
        # 同步到无任何技能的 beta
        target = endpoints["beta"]
        assert sync.cmd_push(ns) == 0, "push 失败"
        assert os.path.isfile(os.path.join(target, "bar", "SKILL.md")), "bar 未推送"
        assert os.path.isfile(os.path.join(target, "foo", "SKILL.md")), "foo 主副本已推送（覆盖 beta 的旧版本）"
        assert not os.path.exists(os.path.join(target, "foo@beta")), "冲突副本不应推送"
        assert not os.path.exists(os.path.join(target, "junk.zip")), "zip 不应推送"
        # 幂等
        before = dict(sync.scan_skills(target))
        sync.cmd_push(ns)
        after = dict(sync.scan_skills(target))
        assert before == after, "第二次 push 不应改变内容"

    import shutil as _sh
    _sh.rmtree(base, ignore_errors=True)
    info("selftest 通过: collect/push/冲突/幂等 全部正确")
    return 0


def _mk_skill(root, name, extra="content"):
    """selftest 用：创建一个最小 SKILL.md 技能目录。"""
    d = os.path.join(root, name)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "SKILL.md"), "w") as f:
        f.write(f"---\ndescription: {name}\n---\n\n{extra}\n")


def _patched(repo, common, endpoints):
    """上下文管理器：临时替换全局路径常量。

    依赖 sync.py 顶部的 `sys.modules.setdefault("sync", ...)` 注册，
    直接运行 `python3 sync.py selftest` 时同样生效。
    """
    from unittest.mock import patch
    return patch.multiple(
        "sync",
        REPO_DIR=repo,
        COMMON_DIR=common,
        METADATA_FILE=os.path.join(repo, "metadata.json"),
        ENDPOINTS=endpoints,
    )
```

- [ ] **Step 4: 运行全部测试**

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -5`
Expected: `OK`

- [ ] **Step 5: 运行 selftest 命令**

Run: `cd ~/skill-sync && python3 sync.py selftest`
Expected: `selftest 通过: collect/push/冲突/幂等 全部正确`

- [ ] **Step 6: 真实四端验收**

Run:
```bash
cd ~/skill-sync && python3 sync.py status && python3 sync.py collect --dry-run
```
Expected: status 显示四端技能数；collect --dry-run 列出将收集的技能（opencode 36、codex 36、hermes 27 中与 common 有差异的），无错误

- [ ] **Step 7: Commit**

```bash
cd ~/skill-sync && git add sync.py test_sync.py && git commit -m "feat: selftest 自检命令与真实四端验收"
```

---

### Task 7: 文档与收尾

**Files:**
- Create: `/Users/gstar/skill-sync/README.md`

- [ ] **Step 1: 写 README**

```markdown
# skill-sync

跨 agent 通用 SKILL.md 技能同步工具。通过中心 git 仓库在
opencode / claude / codex / hermes 四端 skills 目录间同步通用技能。

## 使用

```bash
python3 sync.py status                 # 查看各端与仓库状态
python3 sync.py collect                # 从四端收集技能到 common/（自动 git commit）
python3 sync.py collect --only opencode,codex
python3 sync.py push                   # 从 common/ 分发到四端（幂等）
python3 sync.py conflicts              # 查看冲突
python3 sync.py selftest               # 临时目录自检
```

所有变更命令支持 `--dry-run`。

## 工作原理

- 中心仓库 `~/skill-sync/`（git）：`common/` 存技能本体，`metadata.json` 存机器可读清单，`MANIFEST.md` 为人类可读清单
- 技能判定：目录含 `SKILL.md`
- 冲突：同名不同内容 → 保留 `name` 与 `name@来源端` 两份，不静默覆盖
- 幂等：校验和相同跳过；目标端目录不存在自动创建
- 无删除传播：不会删除任何端上的技能

## 端路径

| 端 | 路径 |
|---|---|
| opencode | ~/.config/opencode/skills |
| claude | ~/.claude/skills |
| codex | ~/.codex/skills |
| hermes | ~/.hermes/skills |

## 测试

```bash
python3 -m unittest test_sync -v
python3 sync.py selftest
```
```

- [ ] **Step 2: 验证 README 中的命令全部可用**

Run:
```bash
cd ~/skill-sync && python3 sync.py status && python3 sync.py conflicts && python3 -m unittest test_sync 2>&1 | tail -3
```
Expected: 全部正常

- [ ] **Step 3: Commit**

```bash
cd ~/skill-sync && git add README.md && git commit -m "docs: 使用说明"
```

- [ ] **Step 4: 最终验收**

Run: `cd ~/skill-sync && python3 sync.py selftest && git log --oneline | head -10`
Expected: selftest 通过；git log 显示 7 次提交（Task 1-7 各一次）
