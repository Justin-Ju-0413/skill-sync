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
import webbrowser

__version__ = "0.1.0"


def _resolve_repo_dir():
    """中心仓库目录：SKILL_SYNC_REPO > 打包态 ~/skill-sync > 脚本所在目录。"""
    env = os.environ.get("SKILL_SYNC_REPO")
    if env:
        return os.path.abspath(env)
    if getattr(sys, "frozen", False):
        return os.path.expanduser("~/skill-sync")
    return os.path.dirname(os.path.abspath(__file__))


def _read_version():
    """版本号：VERSION.txt（CI 注入）优先，否则内置 __version__。"""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    try:
        with open(os.path.join(base, "VERSION.txt"), encoding="utf-8") as f:
            v = f.read().strip()
        if v:
            return v
    except OSError:
        pass
    return __version__


REPO_DIR = _resolve_repo_dir()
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


def _is_windowed():
    """PyInstaller --windowed 态：frozen 且 stderr 不可见。"""
    return getattr(sys, "frozen", False) and sys.stderr is None


def _safe_print(msg, out):
    try:
        print(msg, file=out)
    except (AttributeError, OSError, ValueError):
        pass


def _write_log(msg):
    if not _is_windowed():
        return
    try:
        with open(os.path.join(REPO_DIR, "serve.log"), "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    except OSError:
        pass


def warn(msg):
    text = f"\033[33mWARN: {msg}\033[0m"
    _safe_print(text, sys.stderr)
    _write_log(text)


def info(msg):
    _safe_print(msg, sys.stdout)
    _write_log(msg)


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
    if len(sys.argv) == 1:
        return cmd_serve(argparse.Namespace(
            command="serve", only=None, dry_run=False,
            port=None, host=None, open=True))
    if "--version" in sys.argv[1:]:
        info(f"skill-sync {_read_version()}")
        return 0
    parser = argparse.ArgumentParser(description="skill-sync 跨 agent 技能同步")
    parser.add_argument("command", choices=["collect", "push", "status", "conflicts", "selftest", "serve"])
    parser.add_argument("--only", help="逗号分隔的端名，如 opencode,codex")
    parser.add_argument("--dry-run", action="store_true", help="只打印将要执行的操作")
    parser.add_argument("--port", type=int, help="serve 端口（默认 8765）")
    parser.add_argument("--host", help="serve 监听地址（默认 127.0.0.1）")
    parser.add_argument("--open", action="store_true", help="serve 启动后自动打开浏览器")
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
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>skill-sync 仪表盘</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"></script>
<style>
  :root { --blue:#2f6fed; --orange:#e8823a; --green:#3aa655; --purple:#8b5cf6;
          --red:#e5484d; --bg:#f6f7f9; --card:#fff; --line:#e3e6eb; --text:#1c2330; }
  * { box-sizing: border-box; }
  body { margin:0; font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;
         background: var(--bg); color: var(--text); }
  header { background: var(--card); border-bottom: 1px solid var(--line);
           padding: 14px 24px; display: flex; align-items: center; gap: 16px; }
  header h1 { font-size: 18px; margin: 0; }
  #updated { color:#6b7480; font-size: 13px; margin-left: auto; }
  button { background: var(--blue); color:#fff; border:0; border-radius:6px;
           padding: 6px 14px; cursor: pointer; font-size: 13px; }
  main { padding: 20px 24px; max-width: 1200px; margin: 0 auto; }
  .cards { display:grid; grid-template-columns: repeat(4, 1fr); gap: 14px; }
  .card { background: var(--card); border:1px solid var(--line); border-radius:10px;
          padding: 16px 18px; }
  .card .num { font-size: 28px; font-weight: 700; }
  .card .lbl { font-size: 13px; color:#6b7480; margin-top: 4px; }
  .card.red .num { color: var(--red); }
  .row { display:grid; grid-template-columns: 380px 1fr; gap: 14px; margin-top: 14px; }
  .panel { background: var(--card); border:1px solid var(--line); border-radius:10px;
           padding: 16px 18px; }
  .panel h2 { font-size: 15px; margin: 0 0 12px; }
  .badge { display:inline-block; padding: 2px 8px; border-radius: 10px;
           font-size: 12px; color:#fff; margin-right: 4px; }
  .b-opencode { background: var(--blue); } .b-claude { background: var(--orange); }
  .b-codex { background: var(--green); } .b-hermes { background: var(--purple); }
  .conflict-item { border:1px solid #f5c2c4; background:#fef2f2; border-radius:8px;
                   padding: 10px 12px; margin-bottom: 8px; font-size: 13px; }
  .conflict-item .name { font-weight: 600; color: var(--red); }
  .code { font-family: Menlo, Consolas, monospace; font-size: 12px; color:#4a5462; }
  .ep-row { display:flex; align-items:center; gap:10px; padding: 8px 0;
            border-bottom: 1px solid var(--line); }
  .ep-row .ep-name { width: 90px; font-weight: 600; }
  .ep-bar { flex:1; height: 14px; background:#eef0f3; border-radius: 7px; overflow:hidden;
            display:flex; }
  .ep-bar div { height: 100%; }
  .seg-same { background: var(--green); } .seg-missing { background: #c9ced6; }
  .seg-different { background: var(--orange); } .seg-extra { background: var(--purple); }
  .ep-count { width: 210px; font-size: 12px; color:#6b7480; text-align:right; }
  .filters { display:flex; gap: 10px; margin-bottom: 10px; }
  .filters input, .filters select { border:1px solid var(--line); border-radius:6px;
                                    padding: 6px 10px; font-size: 13px; }
  .filters input { flex:1; }
  table { width:100%; border-collapse: collapse; font-size: 13px; }
  th, td { text-align:left; padding: 7px 10px; border-bottom: 1px solid var(--line); }
  th { background:#fafbfc; font-weight: 600; color:#4a5462; }
  tr.conflict-row td { background:#fef2f2; }
  tr.conflict-row td:first-child { color: var(--red); font-weight:600; }
  .state-tag { font-size: 12px; padding: 1px 8px; border-radius: 8px; }
  .st-same { background:#e4f4e7; color:#1f7a3a; }
  .st-missing { background:#eceff3; color:#5b6673; }
  .st-different { background:#fdeee0; color:#b35c16; }
  .st-extra { background:#f0e9fd; color:#6d3fd6; }
  .ok { color: var(--green); font-weight: 600; }
  .missing-path { color:#9aa3ad; }
  #bars-fallback { display:none; }
  footer { text-align:center; color:#9aa3ad; font-size: 12px; padding: 20px; }
</style>
</head>
<body>
<header>
  <h1>skill-sync 仪表盘</h1>
  <button onclick="load()">刷新</button>
  <span id="updated"></span>
</header>
<main>
  <h2 style="margin:0 0 12px;font-size:15px;">概览</h2>
  <section class="cards" id="cards"></section>

  <section class="row">
    <div class="panel">
      <h2>各端技能分布</h2>
      <div style="position:relative; height:220px;"><canvas id="chart-container"></canvas></div>
      <div id="bars-fallback">Chart.js 加载失败，已降级为横条视图</div>
    </div>
    <div class="panel">
      <h2>冲突面板</h2>
      <div id="conflicts"></div>
    </div>
  </section>

  <section class="panel" style="margin-top:14px;">
    <h2>端间差异视图</h2>
    <div id="endpoint-diff"></div>
  </section>

  <section class="panel" style="margin-top:14px;">
    <h2>技能明细表</h2>
    <div class="filters">
      <input id="search" placeholder="搜索技能名称…" oninput="renderTable()">
      <select id="src-filter" onchange="renderTable()">
        <option value="">全部来源</option>
        <option value="opencode">opencode</option>
        <option value="claude">claude</option>
        <option value="codex">codex</option>
        <option value="hermes">hermes</option>
      </select>
      <select id="state-filter" onchange="renderTable()">
        <option value="">全部状态</option>
        <option value="same">一致</option>
        <option value="different">不同</option>
        <option value="missing">缺失</option>
      </select>
    </div>
    <table id="table">
      <thead><tr>
        <th>名称</th><th>来源</th><th>校验和(8位)</th>
        <th>更新时间</th><th>端状态</th><th>冲突</th>
      </tr></thead>
      <tbody></tbody>
    </table>
  </section>
</main>
<footer>skill-sync · python3 sync.py serve · 数据实时扫描自四端目录</footer>
<script>
let STATE = null;

function esc(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;")
    .replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

function epBadges(sources) {
  return (sources || []).map(s => `<span class="badge b-${esc(s)}">${esc(s)}</span>`).join("");
}

function card(label, num, cls) {
  return `<div class="card ${cls || ''}"><div class="num">${num}</div><div class="lbl">${label}</div></div>`;
}

function syncRate(s) {
  const n = s.summary.total_skills;
  if (!n) return "—";
  let same = 0;
  Object.values(s.endpoints).forEach(e => { same += e.diff.same; });
  return Math.round(same / (n * Object.keys(s.endpoints).length) * 100) + "%";
}

function renderCards(s) {
  document.getElementById("cards").innerHTML =
    card("技能总数", s.summary.total_skills) +
    card("冲突数", s.summary.conflict_count, s.summary.conflict_count ? "red" : "") +
    card("端数量", s.summary.endpoint_count) +
    card("同步度", syncRate(s));
}

function renderChart(s) {
  const labels = Object.keys(s.endpoints);
  const counts = labels.map(k => s.endpoints[k].count);
  const el = document.getElementById("chart-container");
  const fb = document.getElementById("bars-fallback");
  if (typeof Chart === "undefined") {
    el.style.display = "none";
    fb.style.display = "block";
    fb.innerHTML = labels.map((k, i) =>
      `<div class="ep-row"><span class="ep-name">${esc(k)}</span>
       <div class="ep-bar"><div style="width:${Math.max(2, counts[i] / Math.max.apply(null, counts) * 100)}%;background:#2f6fed"></div></div>
       <span class="ep-count">${counts[i]} 技能</span></div>`).join("");
    return;
  }
  if (window._chart) { window._chart.destroy(); }
  window._chart = new Chart(el, { type: "doughnut",
    data: { labels, datasets: [{ data: counts,
      backgroundColor: ["#2f6fed", "#e8823a", "#3aa655", "#8b5cf6"] }] },
    options: { plugins: { legend: { position: "bottom" } } } });
}

function renderConflicts(s) {
  const box = document.getElementById("conflicts");
  if (!s.conflicts.length) { box.innerHTML = '<span class="ok">无冲突</span>'; return; }
  box.innerHTML = s.conflicts.map(c => {
    const rows = c.versions.map((v, i) =>
      `<div class="code">${esc(v)} · ${c.sha256[i].slice(0, 8)}</div>`).join("");
    return `<div class="conflict-item"><span class="name">${esc(c.name)}</span> — 来自 ${esc(c.endpoint)}
      <div style="margin-top:6px;">${rows}</div></div>`;
  }).join("");
}

function renderEndpointDiff(s) {
  const box = document.getElementById("endpoint-diff");
  const maxN = Math.max.apply(null, Object.values(s.endpoints).map(e => e.count), 1);
  box.innerHTML = Object.entries(s.endpoints).map(([name, e]) => {
    const d = e.diff;
    const pct = n => Math.round(n / maxN * 100) || 0;
    const seg = (n, cls) => n ? `<div class="seg-${cls}" style="width:${pct(n)}%" title="${cls}:${n}"></div>` : "";
    const pathInfo = e.exists ? `${e.count} 技能` : `<span class="missing-path">路径不存在</span>`;
    return `<div class="ep-row">
      <span class="ep-name">${esc(name)}</span>
      <div class="ep-bar">${seg(d.same, "same")}${seg(d.different, "different")}${seg(d.missing, "missing")}${seg(d.extra, "extra")}</div>
      <span class="ep-count">${pathInfo} · 一致${d.same} 不同${d.different} 缺失${d.missing} 独有${d.extra}</span>
    </div>`;
  }).join("");
}

function stateTag(state) {
  const map = { same: "一致", different: "不同", missing: "缺失", extra: "独有" };
  return `<span class="state-tag st-${esc(state)}">${map[state] || esc(state)}</span>`;
}

function renderTable() {
  if (!STATE) return;
  const q = document.getElementById("search").value.toLowerCase();
  const src = document.getElementById("src-filter").value;
  const st = document.getElementById("state-filter").value;
  const tbody = document.querySelector("#table tbody");
  const rows = STATE.skills
    .filter(s => !q || s.name.toLowerCase().includes(q))
    .filter(s => !src || (s.sources || []).includes(src))
    .filter(s => !st || Object.values(s.endpoint_state).includes(st))
    .map(s => {
      const sts = Object.entries(s.endpoint_state).map(([ep, v]) =>
        `<span class="state-tag st-${v}">${esc(ep)}:${esc(v)}</span>`).join(" ");
      const conflict = Object.keys(s.conflicts || {}).length ? "冲突" : "—";
      return `<tr class="${conflict === "冲突" ? "conflict-row" : ""}">
        <td>${esc(s.name)}</td>
        <td>${epBadges(s.sources)}</td>
        <td class="code">${s.sha8}</td>
        <td>${(s.updated_at || "").replace("T", " ").slice(0, 19)}</td>
        <td>${sts || "—"}</td>
        <td>${conflict}</td>
      </tr>`;
    }).join("");
  tbody.innerHTML = rows || '<tr><td colspan="6">无匹配技能</td></tr>';
}

function load() {
  fetch('/api/state').then(r => r.json()).then(s => {
    STATE = s;
    document.getElementById("updated").textContent = "更新于 " + s.generated_at.replace("T", " ").slice(0, 19);
    renderCards(s);
    renderChart(s);
    renderConflicts(s);
    renderEndpointDiff(s);
    renderTable();
  }).catch(e => {
    document.getElementById("cards").innerHTML =
      `<div class="card red"><div class="num">!</div><div class="lbl">加载失败: ${esc(e)}</div></div>`;
  });
}

document.addEventListener("DOMContentLoaded", load);
</script>
</body>
</html>
"""


def cmd_serve(args):
    host = getattr(args, "host", None) or "127.0.0.1"
    port = getattr(args, "port", None)
    if port is None:
        port = 8765
    open_browser = getattr(args, "open", False)
    global _serve_httpd
    try:
        httpd = http.server.ThreadingHTTPServer((host, port), _DashboardHandler)
    except OSError as e:
        if open_browser:
            webbrowser.open(f"http://127.0.0.1:{port}")
            return 0
        warn(f"启动失败（{e}）——端口 {port} 可能被占用，试试 --port 8766")
        return 1
    _serve_httpd = httpd
    info(f"仪表盘: http://{host}:{httpd.server_address[1]}")
    info("Ctrl+C 退出")
    if open_browser:
        webbrowser.open(f"http://127.0.0.1:{httpd.server_address[1]}")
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
