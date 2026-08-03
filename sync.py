#!/usr/bin/env python3
"""skill-sync — 跨 agent 通用 SKILL.md 技能同步工具。

零第三方依赖。通过 ~/skill-sync 中心 git 仓库在 opencode / claude /
codex / hermes 四端 skills 目录间同步通用技能。
"""
import argparse
import datetime
import hashlib
import json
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
    name = os.path.basename(path)
    if name.startswith(".") or name.endswith(".zip"):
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
        elif "conflicts" in entry:
            result["conflict"].append((name, sha))
        elif entry.get("sha256") == sha:
            result["same"].append((name, sha))
        else:
            result["changed"].append((name, sha))
    return result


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
