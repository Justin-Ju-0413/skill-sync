# serve 仪表盘 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为 skill-sync 新增 `serve` 命令：本地 HTTP 服务提供只读仪表盘，实时展示技能概况、各端分布、明细、冲突与端间差异。

**Architecture:** `sync.py` 新增 `cmd_serve`（`http.server.ThreadingHTTPServer` + 自定义 handler）+ `build_state()`（复用 load_metadata/scan_skills/dir_sha256 聚合 JSON）+ 内嵌 `PAGE_HTML` 常量（自包含 HTML/CSS/JS）。两个端点：`GET /` 返回页面，`GET /api/state` 返回实时 JSON。

**Tech Stack:** Python 3.8+（仅标准库 http.server/json/urllib.request 测试用）、原生 JS、Chart.js CDN（可降级）。

## Global Constraints

- 工具本体必须是单个 `sync.py` 文件，零第三方 Python 依赖
- Python 版本 >= 3.8
- 复用既有函数：`ENDPOINTS`、`scan_skills(root) -> {name: sha256}`、`dir_sha256(path) -> str`、`load_metadata(path) -> dict`、`is_skill_dir(path) -> bool`、`warn`、`info`
- 端映射（硬编码）：opencode → `~/.config/opencode/skills`，claude → `~/.claude/skills`，codex → `~/.codex/skills`，hermes → `~/.hermes/skills`
- `/api/state` 每次请求实时扫描四端（不缓存）
- 端点：`GET /`（HTML）、`GET /api/state`（JSON）、`GET /favicon.ico` 与其他路径 → 404
- diff 分类：`missing`（common 有、端无）、`same`（校验和一致）、`different`（端有但内容不同）、`extra`（端有、common 无）
- 某端路径不存在 → `exists: false, count: 0`，不中断；metadata 损坏 → 空清单兜底
- 端口被占用 → 错误信息 + 退出码 1；Ctrl+C 优雅退出（退出码 0）
- `--port` 默认 8765、`--host` 默认 127.0.0.1；支持 `--port 0`（随机端口，测试用）
- 页面中文、浅色主题、只读；无 CDN 时环形图降级为 CSS 横条
- 所有新增代码追加到 sync.py 既有函数之后，不修改既有函数

---

### Task 1: build_state 数据聚合

**Files:**
- Modify: `/Users/gstar/skill-sync/sync.py`
- Modify: `/Users/gstar/skill-sync/test_sync.py`

**Interfaces:**
- Consumes: `ENDPOINTS`、`load_metadata`、`scan_skills`、`dir_sha256`、`is_skill_dir`、`_now`（均已有）
- Produces:
  - `def build_state() -> dict` — 完整 `/api/state` JSON（结构见下方代码与 spec §4）

- [ ] **Step 1: 写失败测试**

在 `test_sync.py` 末尾（`if __name__ == "__main__":` 之前）追加：

```python
class TestBuildState(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.repo = os.path.join(self.tmp, "repo")
        self.common = os.path.join(self.repo, "common")
        os.makedirs(self.common)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def setup_env(self, endpoints, meta=None):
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
```

注意：`make_skill` 与 `patch` 在文件顶部已导入（`from unittest.mock import patch` 需在测试方法内或顶部 import——既有测试均在方法内 `from unittest.mock import patch`，本测试类的 `setup_env` 方法内使用 `patch.multiple`，需在 `setup_env` 内 `from unittest.mock import patch`）。

- [ ] **Step 2: 运行测试确认失败**

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -8`
Expected: FAIL（`AttributeError: module 'sync' has no attribute 'build_state'`）

- [ ] **Step 3: 实现 build_state**

在 `sync.py` 的 `cmd_selftest` 之前追加：

```python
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
```

（`common_sha.get(name)` 可能为 None——端上有同名但 common 哈希失败时判 different；`remote[name]` 恒为字符串，`None == str` 为 False，安全。）

- [ ] **Step 4: 运行测试确认通过**

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -5`
Expected: `OK`（38 既有 + 6 新增 = 44）

- [ ] **Step 5: Commit**

```bash
cd ~/skill-sync && git add sync.py test_sync.py && git commit -m "feat: build_state 实时聚合 /api/state 数据"
```

---

### Task 2: cmd_serve HTTP 服务

**Files:**
- Modify: `/Users/gstar/skill-sync/sync.py`
- Modify: `/Users/gstar/skill-sync/test_sync.py`

**Interfaces:**
- Consumes: Task 1 的 `build_state() -> dict`；`info`、`warn`、`ENDPOINTS`
- Produces:
  - `def cmd_serve(args) -> int` — 启动服务；`args.port`、`args.host`；端口占用返回 1
  - `class _DashboardHandler(http.server.BaseHTTPRequestHandler)` — `/`、`/api/state`、其他 404
  - `PAGE_HTML` 占位常量（Task 3 填充完整页面；本任务先放最小可渲染占位页，保证 HTML 测试通过）

- [ ] **Step 1: 写失败测试**

在 `test_sync.py` 末尾追加：

```python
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
        code = sync.cmd_serve(args)
        self.assertEqual(code, 0)
        return sync._serve_httpd  # 由 cmd_serve 记录，测试关闭用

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
            httpd.shutdown(); httpd.server_close()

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
            httpd.shutdown(); httpd.server_close()

    def test_serve_404(self):
        httpd = self.start_server()
        try:
            import urllib.error
            with self.assertRaises(urllib.error.HTTPError) as cm:
                self.request(httpd, "/nope")
            self.assertEqual(cm.exception.code, 404)
        finally:
            httpd.shutdown(); httpd.server_close()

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
```

注意：`cmd_serve` 内部需在成功启动后把 httpd 记录到模块级 `_serve_httpd` 变量供测试使用，并在 Ctrl+C/异常时清理（测试线程需 `shutdown()` + `server_close()`）。

- [ ] **Step 2: 运行测试确认失败**

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -8`
Expected: FAIL（`AttributeError: module 'sync' has no attribute 'cmd_serve'`）

- [ ] **Step 3: 实现 cmd_serve、_DashboardHandler、PAGE_HTML 占位**

在 `sync.py` 顶部 import 区追加 `import http.server`（与 `import argparse` 相邻）：

```python
import http.server
```

在 `build_state()` 之后追加：

```python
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
    host = getattr(args, "host", "127.0.0.1")
    port = getattr(args, "port", 8765)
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
```

- [ ] **Step 4: 更新 main() 接线**

将 `main()` 改为（追加 serve 到 choices、加 `--port`/`--host` 参数、handlers 加 serve）：

```python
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
```

- [ ] **Step 5: 运行测试确认通过**

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -5`
Expected: `OK`（44 + 4 = 48）

- [ ] **Step 6: CLI 冒烟测试**

Run: `cd ~/skill-sync && timeout 3 python3 sync.py serve --port 8766; echo "exit=$?"`
Expected: 打印 `仪表盘: http://127.0.0.1:8766` 与 `Ctrl+C 退出`，timeout 终止后 exit 非 0（timeout 发 SIGTERM，服务未捕获——仅验证启动路径，Ctrl+C 优雅退出由人工验收覆盖）

- [ ] **Step 7: Commit**

```bash
cd ~/skill-sync && git add sync.py test_sync.py && git commit -m "feat: serve 命令启动本地 HTTP 仪表盘服务"
```

---

### Task 3: 完整仪表盘页面与 README

**Files:**
- Modify: `/Users/gstar/skill-sync/sync.py`（替换 PAGE_HTML 为完整页面）
- Modify: `/Users/gstar/skill-sync/test_sync.py`
- Modify: `/Users/gstar/skill-sync/README.md`

**Interfaces:**
- Consumes: Task 1-2 的 `build_state()`、`cmd_serve`、`_DashboardHandler`、`PAGE_HTML`
- Produces: 完整 `PAGE_HTML`（五个模块、Chart.js CDN 降级、搜索筛选）

- [ ] **Step 1: 写测试（页面内容断言）**

在 `test_sync.py` 追加：

```python
class TestPageHTML(unittest.TestCase):
    def test_page_contains_all_modules(self):
        html = sync.PAGE_HTML
        for marker in ["概览", "chart-container", "冲突面板", "端间差异", "明细表",
                       "endpoint_state", "fetch('/api/state')", "chart.js", "降级"]:
            self.assertIn(marker, html, f"缺少标记: {marker}")

    def test_page_no_placeholder(self):
        self.assertNotIn("占位页", sync.PAGE_HTML)
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -8`
Expected: FAIL（占位页含"占位页"标记）

- [ ] **Step 3: 实现完整 PAGE_HTML**

将 `PAGE_HTML` 常量整体替换为（保留 `"""` 定界，注意 HTML 内不得出现连续三个双引号）：

```python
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
  <section class="cards" id="cards"></section>

  <section class="row">
    <div class="panel">
      <h2>各端技能分布</h2>
      <div style="position:relative; height:220px;"><canvas id="chart-container"></canvas></div>
      <div id="bars-fallback"></div>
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

function epBadges(sources) {
  return (sources || []).map(s => `<span class="badge b-${s}">${s}</span>`).join("");
}

function card(label, num, cls) {
  return `<div class="card ${cls || ''}"><div class="num">${num}</div><div class="lbl">${label}</div></div>`;
}

function syncRate(s) {
  const n = s.total_skills;
  if (!n) return "—";
  let same = 0;
  Object.values(s.endpoints).forEach(e => { same += e.diff.same; });
  return Math.round(same / (n * Object.keys(s.endpoints).length) * 100) + "%";
}

function renderCards(s) {
  document.getElementById("cards").innerHTML =
    card("技能总数", s.total_skills) +
    card("冲突数", s.conflict_count, s.conflict_count ? "red" : "") +
    card("端数量", s.endpoint_count) +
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
      `<div class="ep-row"><span class="ep-name">${k}</span>
       <div class="ep-bar"><div style="width:${Math.max(2, counts[i] / Math.max.apply(null, counts) * 100)}%;background:#2f6fed"></div></div>
       <span class="ep-count">${counts[i]} 技能</span></div>`).join("");
    return;
  }
  new Chart(el, { type: "doughnut",
    data: { labels, datasets: [{ data: counts,
      backgroundColor: ["#2f6fed", "#e8823a", "#3aa655", "#8b5cf6"] }] },
    options: { plugins: { legend: { position: "bottom" } } } });
}

function renderConflicts(s) {
  const box = document.getElementById("conflicts");
  if (!s.conflicts.length) { box.innerHTML = '<span class="ok">无冲突</span>'; return; }
  box.innerHTML = s.conflicts.map(c => {
    const rows = c.versions.map((v, i) =>
      `<div class="code">${v} · ${c.sha256[i].slice(0, 8)}</div>`).join("");
    return `<div class="conflict-item"><span class="name">${c.name}</span> — 来自 ${c.endpoint}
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
      <span class="ep-name">${name}</span>
      <div class="ep-bar">${seg(d.same, "same")}${seg(d.different, "different")}${seg(d.missing, "missing")}${seg(d.extra, "extra")}</div>
      <span class="ep-count">${pathInfo} · 一致${d.same} 不同${d.different} 缺失${d.missing} 独有${d.extra}</span>
    </div>`;
  }).join("");
}

function stateTag(state) {
  const map = { same: "一致", different: "不同", missing: "缺失", extra: "独有" };
  return `<span class="state-tag st-${state}">${map[state] || state}</span>`;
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
        `<span class="state-tag st-${v}">${ep}:${v}</span>`).join(" ");
      const conflict = Object.keys(s.conflicts || {}).length ? "冲突" : "—";
      return `<tr class="${conflict === "冲突" ? "conflict-row" : ""}">
        <td>${s.name}</td>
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
      `<div class="card red"><div class="num">!</div><div class="lbl">加载失败: ${e}</div></div>`;
  });
}

document.addEventListener("DOMContentLoaded", load);
</script>
</body>
</html>
```

注意：
- 页面降级路径：`Chart` 未定义（CDN 失败）→ 隐藏 canvas、显示 `#bars-fallback` CSS 横条
- `renderChart` 中 `new Chart` 每次刷新会叠加实例——刷新按钮连点多次会重复创建；用 `window._chart && window._chart.destroy()` 清理（实现时在 `new Chart` 前加：`if (window._chart) { window._chart.destroy(); } window._chart = ...`，或在 load 内重建前清空 canvas 父节点；由实现者保证刷新不叠加）
- 图表容器 `<canvas id="chart-container">` 与测试断言一致

- [ ] **Step 4: 运行测试确认通过**

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -5`
Expected: `OK`（48 + 2 = 50）

- [ ] **Step 5: README 更新**

在 README 的 `## 使用` 代码块末尾（`python3 sync.py selftest` 行之后）追加：

```bash
python3 sync.py serve --port 8765   # 启动仪表盘 http://127.0.0.1:8765
```

- [ ] **Step 6: 人工浏览器验收（服务在后台运行，逐个核对）**

Run: `cd ~/skill-sync && python3 sync.py serve --port 8765 &` 然后浏览器打开 `http://127.0.0.1:8765`

核对清单（记录到报告）：
1. 五个模块全部渲染：概览卡片（技能总数 73、冲突 1）、环形图、冲突面板（pdf 冲突）、端间差异视图（四端条）、明细表（73 行）
2. 搜索"pdf"过滤出 pdf 且行高亮；来源筛选 codex 生效；状态筛选"缺失"生效
3. 手动修改某端一个技能文件 → 点刷新 → 该技能 `endpoint_state` 变 different、diff 数字更新
4. 断网刷新 → 页面不崩溃，环形图降级为 CSS 横条
5. Ctrl+C 优雅退出，无堆栈

- [ ] **Step 7: Commit**

```bash
cd ~/skill-sync && git add sync.py test_sync.py README.md && git commit -m "feat: 完整仪表盘页面与 README 说明"
```

---

### Task 4: 最终验收与自检

**Files:** 无新增（验证既有产物）

- [ ] **Step 1: 全量测试**

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -3`
Expected: `OK`（50 测试）

- [ ] **Step 2: 工具自检**

Run: `cd ~/skill-sync && python3 sync.py selftest`
Expected: `selftest 通过: collect/push/冲突/幂等 全部正确`

- [ ] **Step 3: 真实服务验收**

Run: `cd ~/skill-sync && python3 sync.py serve --port 8765`，浏览器打开 http://127.0.0.1:8765
Expected: 与 Task 3 Step 6 相同清单通过（73 技能、pdf 冲突、刷新实时更新）

- [ ] **Step 4: 最终提交确认**

Run: `cd ~/skill-sync && git log --oneline | head -6`
Expected: 包含 `feat: serve 命令…`、`feat: build_state…`、`feat: 完整仪表盘页面…` 三个提交
