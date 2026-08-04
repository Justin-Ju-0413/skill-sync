#!/usr/bin/env python3
"""skill-sync — 跨 agent 通用 SKILL.md 技能同步工具。

零第三方依赖。通过 ~/skill-sync 中心 git 仓库在 opencode / claude /
codex / hermes 四端 skills 目录间同步通用技能。
"""
import argparse
import datetime
import hashlib
import http.server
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
import sync  # noqa: F811 — 自身以 "sync" 名注册后绑定，供 cmd_selftest 引用


def warn(msg):
    print(f"\033[33mWARN: {msg}\033[0m", file=sys.stderr)


def info(msg):
    print(msg)


def is_skill_dir(path):
    name = os.path.basename(path)
    if name.startswith(".") or name.lower().endswith(".zip"):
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
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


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
    parser.add_argument("command", choices=["collect", "push", "status", "conflicts", "selftest", "serve"])
    parser.add_argument("--only", help="逗号分隔的端名，如 opencode,codex")
    parser.add_argument("--dry-run", action="store_true", help="只打印将要执行的操作")
    parser.add_argument("--port", type=int, help="serve 端口（默认 8765）")
    parser.add_argument("--host", help="serve 监听地址（默认 127.0.0.1）")
    args = parser.parse_args()
    if args.command == "selftest":
        from sync import cmd_selftest
        return cmd_selftest(args)
    handlers = {
        "collect": cmd_collect,
        "push": cmd_push,
        "status": cmd_status,
        "conflicts": cmd_conflicts,
        "serve": cmd_serve,
    }
    return handlers[args.command](args)


def parse_only(args):
    """返回端名列表或 None（全部）。非法或空列表 → 报错并退出。"""
    if not args.only:
        return None
    names = [n.strip() for n in args.only.split(",") if n.strip()]
    invalid = [n for n in names if n not in ENDPOINTS]
    if invalid:
        print(f"error: 未知端名: {', '.join(invalid)}（可用: {', '.join(ENDPOINTS)}）", file=sys.stderr)
        sys.exit(1)
    if not names:
        print(f"error: --only 未指定有效端名（可用: {', '.join(ENDPOINTS)}）", file=sys.stderr)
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
        try:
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
        except OSError as e:
            warn(f"端 {endpoint} 处理失败: {e}")
            continue

    for a in actions:
        info(a)
    info(f"collect 完成: {stats['new']} 新增, {stats['updated']} 更新, {stats['conflict']} 冲突, {stats['skipped']} 跳过")
    if args.dry_run:
        return 0
    save_metadata(METADATA_FILE, meta)
    manifest_path = os.path.join(os.path.dirname(METADATA_FILE), "MANIFEST.md")
    tmp_path = manifest_path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        f.write(render_manifest(meta))
    os.replace(tmp_path, manifest_path)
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
        try:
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
                if name in remote:
                    warn(f"{endpoint}:{name} 将被 common/ 版本覆盖（端上版本不同）")
                actions.append(f"push {name} -> {endpoint}/")
                stats["updated"] += 1
                if not args.dry_run:
                    atomic_copy(src, dst)
        except OSError as e:
            warn(f"端 {endpoint} 处理失败: {e}")
            continue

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
    common_names = sorted(
        n for n in os.listdir(COMMON_DIR)
        if is_skill_dir(os.path.join(COMMON_DIR, n)) and "@" not in n
    ) if os.path.isdir(COMMON_DIR) else []
    common_count = len(common_names)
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


def build_state():
    """聚合 /api/state JSON：metadata 快照 + 四端实时扫描 + diff 分类。

    common/ 中每个技能（含 SKILL.md、非隐藏、非 .zip、无 @ 后缀）为一行；
    每端 diff 分 missing/same/different/extra 四类；端独有技能只计入 extra。
    """
    meta = load_metadata(METADATA_FILE)
    skills_meta = meta.get("skills", {})
    common_names = sorted(
        n for n in os.listdir(COMMON_DIR)
        if is_skill_dir(os.path.join(COMMON_DIR, n)) and "@" not in n
    ) if os.path.isdir(COMMON_DIR) else []
    common_sha = {}
    for name in common_names:
        try:
            common_sha[name] = dir_sha256(os.path.join(COMMON_DIR, name))
        except OSError:
            common_sha[name] = None

    skills = []
    for name in common_names:
        entry = skills_meta.get(name, {})
        sha = entry.get("sha256", "")
        skills.append({
            "name": name,
            "sha256": sha,
            "sha8": sha[:8],
            "sources": entry.get("sources", []),
            "updated_at": entry.get("updated_at", ""),
            "conflicts": entry.get("conflicts", {}),
            "endpoint_state": {},
        })

    endpoints = {}
    for endpoint, path in sorted(ENDPOINTS.items()):
        exists = os.path.isdir(path)
        remote = scan_skills(path) if exists else {}
        diff = {"missing": 0, "same": 0, "different": 0, "extra": 0}
        for name in common_names:
            state = "missing"
            if name in remote:
                state = "same" if remote[name] == common_sha.get(name) else "different"
            diff[state] += 1
        for name in remote:
            if name not in common_sha:
                diff["extra"] += 1
        endpoints[endpoint] = {"path": path, "exists": exists, "count": len(remote), "diff": diff}
        for name in common_names:
            for s in skills:
                if s["name"] == name:
                    s["endpoint_state"][endpoint] = (
                        "same" if name in remote and remote[name] == common_sha.get(name)
                        else "different" if name in remote else "missing"
                    )
                    break

    conflicts = []
    for name in sorted(skills_meta):
        entry = skills_meta[name]
        cfl = entry.get("conflicts", {})
        if cfl:
            conflicts.append({
                "name": name,
                "versions": ["common/" + name] + ["common/%s@%s" % (name, ep) for ep in cfl],
                "sha256": [entry.get("sha256", "")] + list(cfl.values()),
                "endpoint": next(iter(cfl)),
            })

    return {
        "generated_at": _now(),
        "summary": {
            "total_skills": len(common_names),
            "conflict_count": len(conflicts),
            "endpoint_count": len(ENDPOINTS),
        },
        "endpoints": endpoints,
        "skills": skills,
        "conflicts": conflicts,
    }


_serve_httpd = None


class _DashboardHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/":
            body = PAGE_HTML.encode("utf-8")
            self._respond(200, "text/html; charset=utf-8", body)
        elif self.path == "/api/state":
            body = json.dumps(build_state(), ensure_ascii=False).encode("utf-8")
            self._respond(200, "application/json; charset=utf-8", body)
        else:
            self._respond(404, "application/json; charset=utf-8", b'{"error": "not found"}')

    def _respond(self, code, ctype, body):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass  # 静默请求日志，避免噪音


PAGE_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>skill-sync 仪表盘</title>
</head>
<body>
<h1>skill-sync 仪表盘（占位页 — Task 3 替换）</h1>
<div id="chart-container"></div>
<script>
fetch('/api/state').then(r => r.json()).then(s => {
  document.body.innerHTML += '<pre>' + JSON.stringify(s.summary) + '</pre>';
});
</script>
</body>
</html>
"""


def cmd_serve(args):
    host = getattr(args, "host", None) or "127.0.0.1"
    port = getattr(args, "port", None)
    if port is None:
        port = 8765
    global _serve_httpd
    try:
        httpd = http.server.ThreadingHTTPServer((host, port), _DashboardHandler)
    except OSError as e:
        print(f"error: 启动失败（{e}）——端口 {port} 可能被占用，试试 --port 8766", file=sys.stderr)
        return 1
    _serve_httpd = httpd
    info(f"仪表盘: http://{host}:{httpd.server_address[1]}")
    info("Ctrl+C 退出")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


def cmd_selftest(args):
    """在临时目录模拟完整流程：collect → push → 冲突 → 幂等。"""
    import tempfile as _tf
    base = _tf.mkdtemp(prefix="skill-sync-selftest-")
    try:
        repo = os.path.join(base, "repo")
        common = os.path.join(repo, "common")
        os.makedirs(common)
        endpoints = {
            "alpha": os.path.join(base, "alpha"),
            "beta": os.path.join(base, "beta"),
            "gamma": os.path.join(base, "gamma"),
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
            # 同步到空端 gamma（push 必须真正创建并安装技能）
            target = endpoints["gamma"]
            assert sync.cmd_push(ns) == 0, "push 失败"
            # beta 原有内容保持不变（对 beta 而言 push 只做跳过）
            assert os.path.isfile(os.path.join(endpoints["beta"], "bar", "SKILL.md")), "beta/bar 应保留"
            assert os.path.isfile(os.path.join(endpoints["beta"], "foo", "SKILL.md")), "beta/foo 应保留"
            with open(os.path.join(endpoints["beta"], "foo", "SKILL.md")) as f:
                assert "v2-different" in f.read(), "beta/foo 内容不应被覆盖"
            # gamma 收到无冲突的 bar，内容与 common/bar 一致（真实安装验证）
            assert os.path.isfile(os.path.join(target, "bar", "SKILL.md")), "bar 未安装到 gamma"
            with open(os.path.join(common, "bar", "SKILL.md")) as f:
                common_bar = f.read()
            with open(os.path.join(target, "bar", "SKILL.md")) as f:
                assert f.read() == common_bar, "gamma/bar 内容应与 common/bar 一致"
            # foo 带冲突标记，按设计不向任何端分发
            assert not os.path.exists(os.path.join(target, "foo")), "冲突标记技能不应分发到 gamma"
            assert not os.path.exists(os.path.join(target, "foo@beta")), "冲突副本不应推送"
            assert not os.path.exists(os.path.join(target, "junk.zip")), "zip 不应推送"
            # 幂等
            before = dict(sync.scan_skills(target))
            sync.cmd_push(ns)
            after = dict(sync.scan_skills(target))
            assert before == after, "第二次 push 不应改变内容"

        info("selftest 通过: collect/push/冲突/幂等 全部正确")
        return 0
    finally:
        import shutil as _sh
        _sh.rmtree(base, ignore_errors=True)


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


if __name__ == "__main__":
    sys.exit(main())
