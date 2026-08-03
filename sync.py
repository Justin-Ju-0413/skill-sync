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
import subprocess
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
    handlers = {
        "collect": cmd_collect,
        "push": cmd_push,
        "status": cmd_status,
        "conflicts": cmd_conflicts,
    }
    return handlers[args.command](args)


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
                    entry = skills.setdefault(name, {})
                    entry["sha256"] = sha
                    sources = entry.setdefault("sources", [])
                    if endpoint not in sources:
                        sources.append(endpoint)
                    entry["updated_at"] = _now()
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


def _now():
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


if __name__ == "__main__":
    sys.exit(main())
