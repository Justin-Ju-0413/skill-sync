# skill-sync 打包发布 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将单文件 `sync.py` 封装为三平台（macOS/Windows/Linux）可下载可执行文件，通过 GitHub Actions 打 tag 自动构建并发布 GitHub Release，非技术用户双击即开仪表盘。

**Architecture:** `sync.py` 增改 4 处（REPO_DIR 打包适配、版本号、一键模式 + `--open`、窗口化日志重定向），新增 `.github/workflows/release.yml`（matrix 三平台 PyInstaller 打包 → 冒烟 → 上传资产），README 补下载与发布指南。

**Tech Stack:** PyInstaller（仅 CI/打包机依赖）、GitHub Actions（checkout@v4 / setup-python@v5 / softprops/action-gh-release@v2）、Python 3.12（CI 打包用），运行时仍零依赖。

## Global Constraints

- `sync.py` 保持单文件、Python 3.8+ 语法、零第三方运行时依赖
- REPO_DIR 解析优先级：环境变量 `SKILL_SYNC_REPO` > frozen 打包态 `~/skill-sync` > 开发态脚本目录
- 一键模式：`main()` 中 `len(sys.argv) == 1` → 等价 `serve --open`（端口 8765）
- `--version` 输出 `skill-sync X.Y.Z`；版本号优先级 `VERSION.txt`（`sys._MEIPASS` 或脚本目录）> `__version__ = "0.1.0"`
- 窗口化检测：`getattr(sys, "frozen", False) and sys.stderr is None`；窗口化下 `info()`/`warn()` 追加写 `REPO_DIR/serve.log`
- `--open`：serve 成功启动后 `webbrowser.open`；端口占用且 `--open` 时仍打开浏览器并返回 0（其余启动失败返回 1）
- 打包产物命名：`skill-sync-macos-v<ver>.zip`、`skill-sync-windows-v<ver>.exe`、`skill-sync-linux-v<ver>`
- macOS/Windows 用 `--windowed`，Linux 不用；`--add-data "VERSION.txt:."`
- workflow 触发：push tag `v*`；draft release（手动确认发布）
- `.gitignore` 追加：`build/`、`dist/`、`*.spec`、`VERSION.txt`
- 现有 50 个测试必须保持通过；所有现有函数行为在开发态不变

---

### Task 1: REPO_DIR 打包适配与版本号

**Files:**
- Modify: `/Users/gstar/skill-sync/sync.py`（顶部常量区 17-19 行；`main()` 之前新增函数）
- Test: `/Users/gstar/skill-sync/test_sync.py`（`if __name__ == "__main__":` 之前追加测试类）

**Interfaces:**
- Consumes: `os`、`sys`（已有）
- Produces:
  - `__version__ = "0.1.0"` — 模块级字符串常量
  - `def _resolve_repo_dir() -> str` — 按 Global Constraints 优先级返回仓库目录（绝对路径）
  - `def _read_version() -> str` — 读 `VERSION.txt`（strip 后非空则返回），否则返回 `__version__`
  - `REPO_DIR` 改为 `_resolve_repo_dir()` 的返回值

- [ ] **Step 1: 写失败测试**

在 `test_sync.py` 的 `if __name__ == "__main__":` 之前追加：

```python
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


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -8`
Expected: FAIL（`AttributeError: module 'sync' has no attribute '_resolve_repo_dir'`）

- [ ] **Step 3: 实现**

将 `sync.py` 17-19 行改为：

```python
__version__ = "0.1.0"

REPO_DIR = _resolve_repo_dir()
COMMON_DIR = os.path.join(REPO_DIR, "common")
METADATA_FILE = os.path.join(REPO_DIR, "metadata.json")
```

并在 `REPO_DIR` 赋值之前插入函数定义：

```python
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
```

- [ ] **Step 4: 运行测试确认通过**

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -5`
Expected: `OK`（50 + 5 = 55）

- [ ] **Step 5: Commit**

```bash
cd ~/skill-sync && git add sync.py test_sync.py && git commit -m "feat: REPO_DIR 打包适配与版本号解析"
```

---

### Task 2: 一键模式、--open 与窗口化日志

**Files:**
- Modify: `/Users/gstar/skill-sync/sync.py`（顶部 import 区、`info`/`warn`、`main()`、`cmd_serve`）
- Test: `/Users/gstar/skill-sync/test_sync.py`

**Interfaces:**
- Consumes: Task 1 的 `_read_version()`；`REPO_DIR`；既有 `cmd_serve`、`main`
- Produces:
  - `def _is_windowed() -> bool` — frozen 且 `sys.stderr is None`
  - `def _safe_print(msg, out) -> None` — 捕获 `AttributeError/OSError/ValueError` 的 print
  - `def _write_log(msg) -> None` — 窗口化时追加写 `REPO_DIR/serve.log`
  - `info(msg)` / `warn(msg)` — 保留签名，内部改走 `_safe_print` + `_write_log`
  - `main()` 一键模式与 `--version` 短路；argparse 增加 `--open`
  - `cmd_serve(args)` 支持 `args.open`（getattr 默认 False，兼容既有测试）

- [ ] **Step 1: 写失败测试**

在 `test_sync.py` 的 `if __name__ == "__main__":` 之前追加：

```python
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
```

并在 `TestServe` 类内追加（`test_serve_port_in_use` 之后）：

```python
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
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -8`
Expected: FAIL（`AttributeError: module 'sync' has no attribute '_is_windowed'`）

- [ ] **Step 3: 实现**

在 `sync.py` 顶部 import 区（`import sys` 之后）追加：

```python
import webbrowser
```

将 `sync.py` 34-39 行的 `warn`/`info` 替换为：

```python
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
```

将 `main()`（166-184 行）整体替换为：

```python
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
```

将 `cmd_serve`（761-781 行）整体替换为：

```python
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
```

- [ ] **Step 4: 运行测试确认通过**

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -5`
Expected: `OK`（55 + 7 = 62）

- [ ] **Step 5: CLI 冒烟测试**

Run:
```bash
cd ~/skill-sync && python3 sync.py --version && python3 sync.py --help 2>&1 | grep -- --open
```
Expected: 输出 `skill-sync 0.1.0`；`--help` 含 `--open`

- [ ] **Step 6: Commit**

```bash
cd ~/skill-sync && git add sync.py test_sync.py && git commit -m "feat: 一键模式、serve --open 与窗口化日志"
```

---

### Task 3: GitHub Actions 发布流水线

**Files:**
- Create: `/Users/gstar/skill-sync/.github/workflows/release.yml`
- Modify: `/Users/gstar/skill-sync/.gitignore`

**Interfaces:**
- Consumes: Task 1 的 `VERSION.txt` 注入约定与 `_read_version()`；Task 2 的 `--open`/`--version`/窗口化日志
- Produces: 打 tag `v*` → 三平台构建产物 → draft GitHub Release（三资产）

- [ ] **Step 1: 更新 .gitignore**

追加到 `.gitignore`：

```
build/
dist/
*.spec
VERSION.txt
```

- [ ] **Step 2: 写 workflow**

创建 `.github/workflows/release.yml`：

```yaml
name: release

on:
  push:
    tags: ['v*']

permissions:
  contents: write

jobs:
  build:
    strategy:
      fail-fast: false
      matrix:
        include:
          - os: macos-latest
            windowed: --windowed
            asset_name: skill-sync-macos
          - os: ubuntu-latest
            windowed: ""
            asset_name: skill-sync-linux
          - os: windows-latest
            windowed: --windowed
            asset_name: skill-sync-windows
    runs-on: ${{ matrix.os }}
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - name: 安装 PyInstaller
        run: pip install pyinstaller

      - name: 注入版本号
        shell: bash
        run: echo "${GITHUB_REF_NAME#v}" > VERSION.txt

      - name: PyInstaller 打包
        shell: bash
        run: pyinstaller sync.py --name skill-sync --onefile ${{ matrix.windowed }} --add-data "VERSION.txt:." --clean

      - name: 冒烟测试
        shell: bash
        run: |
          if [ "${{ runner.os }}" = "macOS" ]; then
            BIN=dist/skill-sync.app/Contents/MacOS/skill-sync
          elif [ "${{ runner.os }}" = "Windows" ]; then
            BIN=dist/skill-sync.exe
          else
            BIN=dist/skill-sync
          fi
          if [ "${{ runner.os }}" = "Windows" ]; then
            # windowed exe 无控制台输出，只验证退出码；版本内容由 mac/Linux 验证
            "$BIN" --version || exit 1
          else
            "$BIN" --version | grep -q "skill-sync ${GITHUB_REF_NAME#v}" || exit 1
          fi
          "$BIN" status || exit 1

      - name: macOS 产物打 zip
        if: runner.os == 'macOS'
        shell: bash
        run: ditto -c -k --keepParent dist/skill-sync.app "dist/${asset_name}-${GITHUB_REF_NAME}.zip"

      - name: 重命名 Windows 产物
        if: runner.os == 'Windows'
        shell: bash
        run: mv "dist/skill-sync.exe" "dist/${asset_name}-${GITHUB_REF_NAME}.exe"

      - name: 重命名 Linux 产物
        if: runner.os == 'Linux'
        shell: bash
        run: mv "dist/skill-sync" "dist/${asset_name}-${GITHUB_REF_NAME}"

      - name: 上传 Release
        uses: softprops/action-gh-release@v2
        with:
          draft: true
          files: dist/${{ matrix.asset_name }}-${{ github.ref_name }}*
          fail_on_unmatched_files: true
```

说明：
- Windows runner 的默认 shell 是 pwsh，步骤均显式 `shell: bash`（git bash 自带）
- Windows 产物 `skill-sync-windows-vX.Y.Z.exe` 由 `mv dist/skill-sync.exe` 重命名而来；
  `files` glob 匹配 `skill-sync-windows-v*`（含 .exe）与 mac zip、Linux 无后缀二进制
- `--version` 冒烟在 macOS 直跑 `.app` 内二进制时 stderr 有效、输出可见；
  Windows `--windowed` exe 无控制台输出（`sys.stdout is None`），只验证退出码
- `draft: true`：构建完成后需维护者在 Releases 页手动点发布

- [ ] **Step 3: YAML 语法校验**

Run: `cd ~/skill-sync && python3 - <<'EOF'
text = open(".github/workflows/release.yml").read()
assert text.count("[") == text.count("]"), "方括号不配对"
assert text.count("{") == text.count("}"), "花括号不配对"
print("粗校验通过")
EOF`
Expected: 无异常输出（无 pyyaml 依赖，仅做配对粗校验）

- [ ] **Step 4: Commit**

```bash
cd ~/skill-sync && git add .github/workflows/release.yml .gitignore && git commit -m "feat: GitHub Actions 三平台自动构建发布流水线"
```

---

### Task 4: README 文档与本地 macOS 打包验收

**Files:**
- Modify: `/Users/gstar/skill-sync/README.md`

**Interfaces:**
- Consumes: Task 1-3 全部
- Produces: README「下载与安装」「维护者发布指南」章节；本地真实验收产物

- [ ] **Step 1: 更新 README**

在 `## 使用` 章节之后插入「下载与安装」：

```markdown
## 下载与安装（非技术用户）

从 [Releases](https://github.com/Justin-Ju-0413/skill-sync/releases) 页面下载
对应平台的文件，无需安装 Python：

| 平台 | 下载 | 打开方式 |
|---|---|---|
| macOS | `skill-sync-macos-vX.Y.Z.zip` | 解压 → 右键点 `skill-sync.app` → 打开 |
| Windows | `skill-sync-windows-vX.Y.Z.exe` | 双击；如提示 SmartScreen，点「更多信息」→「仍要运行」 |
| Linux | `skill-sync-linux-vX.Y.Z` | 终端运行 `chmod +x skill-sync-linux-vX.Y.Z && ./skill-sync-linux-vX.Y.Z` |

双击后浏览器会自动打开仪表盘页面（http://127.0.0.1:8765）。
macOS 首次打开若提示「无法验证开发者」，右键 → 打开即可（应用未签名）。

- 数据存放于 `~/skill-sync/` 目录（技能清单与日志）
- 停止方式：macOS 活动监视器或 `pkill -f skill-sync`；Windows 任务管理器；
  Linux `pkill -f skill-sync`。再次使用只需重新双击
- 打不开或异常时查看 `~/skill-sync/serve.log`
```

在文件末尾追加：

```markdown
## 维护者发布指南

```bash
git tag v0.1.0 && git push origin v0.1.0
```

GitHub Actions 会自动构建三平台产物并创建 draft Release。
到 [Releases](https://github.com/Justin-Ju-0413/skill-sync/releases) 页面
确认产物无误后手动点「Publish release」。版本号递增：`v0.2.0`、`v1.0.0` 等。

本地打包（仅 macOS 验证用）：

```bash
pip install pyinstaller
echo "0.1.0" > VERSION.txt
pyinstaller sync.py --name skill-sync --onefile --windowed --add-data "VERSION.txt:." --clean
```
```

- [ ] **Step 2: 本地 macOS 打包验收**

Run（先停掉可能残留的 serve 进程）:
```bash
pkill -f "sync.py serve" 2>/dev/null; cd ~/skill-sync
pip3 install --user pyinstaller 2>&1 | tail -1
echo "0.1.0" > VERSION.txt
python3 -m PyInstaller sync.py --name skill-sync --onefile --windowed --add-data "VERSION.txt:." --clean 2>&1 | tail -2
```
Expected: PyInstaller 输出 `completed successfully`，生成 `dist/skill-sync.app`

- [ ] **Step 3: 打包产物冒烟测试**

Run:
```bash
cd ~/skill-sync && dist/skill-sync.app/Contents/MacOS/skill-sync --version
dist/skill-sync.app/Contents/MacOS/skill-sync status; echo "exit=$?"
```
Expected: 输出 `skill-sync 0.1.0`；status 正常打印四端状态且 `exit=0`

- [ ] **Step 4: 双击验收（人工）**

Run: `cd ~/skill-sync && open dist/skill-sync.app`

核对清单：
1. 无终端窗口弹出，浏览器自动打开仪表盘（73 技能 / 1 冲突 / 4 端）
2. 活动监视器中出现 `skill-sync` 进程
3. 再次双击 `skill-sync.app` → 浏览器直接打开既有实例（无报错）
4. 活动监视器强制退出进程

- [ ] **Step 5: 清理构建产物**

Run:
```bash
cd ~/skill-sync && rm -rf build dist skill-sync.spec VERSION.txt
```
Expected: 工作树干净（`git status` 无变化；VERSION.txt 已被 .gitignore 忽略）

- [ ] **Step 6: 全量测试与提交**

Run: `cd ~/skill-sync && python3 -m unittest test_sync 2>&1 | grep -E "Ran|OK|FAILED" && python3 sync.py selftest 2>&1 | tail -1`
Expected: `OK`（62 测试）；`selftest 通过: collect/push/冲突/幂等 全部正确`

```bash
cd ~/skill-sync && git add README.md && git commit -m "docs: 下载安装与维护者发布指南"
```

---

### Task 5: 最终验收

**Files:** 无新增（验证既有产物）

- [ ] **Step 1: 全量测试**

Run: `cd ~/skill-sync && python3 -m unittest test_sync -v 2>&1 | tail -3`
Expected: `OK`（62 测试）

- [ ] **Step 2: 工具自检**

Run: `cd ~/skill-sync && python3 sync.py selftest`
Expected: `selftest 通过: collect/push/冲突/幂等 全部正确`

- [ ] **Step 3: 开发态冒烟**

Run:
```bash
cd ~/skill-sync && python3 sync.py --version && python3 sync.py status | head -3
```
Expected: `skill-sync 0.1.0`；status 正常输出

- [ ] **Step 4: 提交确认**

Run: `cd ~/skill-sync && git log --oneline | head -8`
Expected: 包含本计划的 4 个功能提交（REPO_DIR 适配 / 一键模式 / Actions 流水线 / README）

- [ ] **Step 5: 推送与发布（需用户确认）**

```bash
cd ~/skill-sync && git push origin master && git tag v0.1.0 && git push origin v0.1.0
```
Expected: Actions 运行 → Releases 页出现 draft release 与三个资产（macOS zip / Windows exe / Linux 二进制）
