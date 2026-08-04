# skill-sync 打包发布设计（v0.1.0）

> 日期: 2026-08-05
> 状态: 已批准（brainstorming 会话确认）
> 目标仓库: https://github.com/Justin-Ju-0413/skill-sync

## 目标

把单文件零依赖的 `sync.py`（CLI + 仪表盘）封装为三平台可下载可执行文件，通过
GitHub Releases 发布。非技术用户下载后双击即可打开仪表盘，无需安装 Python。

## 非目标

- 代码签名/公证（macOS Gatekeeper、Windows SmartScreen 警告用文档说明）
- 自动更新机制
- 图形化配置界面
- AppImage / Homebrew / 包管理器分发

## 1. sync.py 代码改造

### 1.1 REPO_DIR 打包适配

现状: `REPO_DIR = os.path.dirname(os.path.abspath(__file__))`。
PyInstaller onefile 模式下 `__file__` 指向每次运行都不同的临时解压目录
（`sys._MEIPASS`），仓库会随进程消失。

改造后优先级（高→低）:

1. 环境变量 `SKILL_SYNC_REPO`（开发与打包态均生效，便于测试）
2. `getattr(sys, "frozen", False)` 为真（打包态）→ `os.path.expanduser("~/skill-sync")`
3. 开发态 → 脚本所在目录（现状不变）

`REPO_DIR` 仍为模块级常量，其余函数（`COMMON_DIR`/`METADATA_FILE` 派生）不变。

### 1.2 一键模式（无参数双击）

`main()` 中 `len(sys.argv) == 1`（无命令参数）→ 进入一键模式：
等价执行 `serve --open`（端口 8765）。带参数运行时全部 CLI 命令不变。

### 1.3 cmd_serve 新增 --open 标志

- 服务成功启动后：`webbrowser.open(f"http://127.0.0.1:{port}")`
- 端口被占用（OSError）时：若 `--open`，仍 `webbrowser.open` 该端口
  （服务已运行，浏览器直接打开既有实例；天然支持"再双击一次"场景），随后返回 0；
  非 `--open` 保持现有行为（报错返回 1）
- 其它启动失败（如权限）：保持现有行为（错误信息 + 返回 1）

`main()` 增加 `--open` 参数（`action="store_true"`）。

### 1.4 窗口化输出重定向（serve.log）

PyInstaller `--windowed`（macOS .app / Windows exe）下 stdout/stderr 不可见
（`sys.stderr is None`）。改造:

- 检测：`getattr(sys, "frozen", False) and sys.stderr is None` → 窗口化态
- 窗口化态下 `info()` / `warn()` 输出同时追加写
  `REPO_DIR/serve.log`（`print(..., file=sys.stderr)` 不可用时的兜底通道）
- 启动失败等错误信息在窗口化态下同样写入 serve.log 后退出；
  README 说明"打不开就查 ~/skill-sync/serve.log"

### 1.5 版本号

- `sync.py` 新增模块级 `__version__ = "0.1.0"`
- `--version` 参数输出 `skill-sync X.Y.Z`（`sys.exit(0)`）
- 运行时版本号优先级：`VERSION.txt`（同目录，存在时读取并 strip）> 内置 `__version__`。
  CI 打包前把 tag（去 v 前缀）写入 VERSION.txt，PyInstaller `--add-data` 注入
- `main()` 中 `--version` 优先于命令解析（`parser.parse_args` 前短路处理）

## 2. 打包形态

工具链：PyInstaller（仅打包机依赖，用户端零依赖）。三平台产物：

| 平台 | 产物 | 打包标志 | 用户行为 |
|---|---|---|---|
| macOS | `skill-sync.app`（zip 发布） | `--onefile --windowed` | 双击 → 浏览器打开仪表盘，无终端窗口 |
| Windows | `skill-sync.exe` | `--onefile --windowed` | 双击 → 浏览器打开仪表盘 |
| Linux | `skill-sync` 二进制 | `--onefile`（无 windowed） | 运行 → 同上 |

产物命名：`skill-sync-macos-<ver>.zip`、`skill-sync-windows-<ver>.exe`、
`skill-sync-linux-<ver>`。

停止方式（README 写明）：macOS 活动监视器/`pkill -f skill-sync`；
Windows 任务管理器；Linux `pkill -f skill-sync`。重新打开只需再双击。

`.gitignore` 增加构建产物：`build/`、`dist/`、`*.spec`。

## 3. GitHub Actions 发布流水线

文件：`.github/workflows/release.yml`

- 触发器：`on: push: tags: ['v*']`
- 单个 job + matrix `[macos-latest, ubuntu-latest, windows-latest]`：
  1. `actions/checkout@v4`
  2. `actions/setup-python@v5`（python-version: 3.12）
  3. `pip install pyinstaller`
  4. 版本注入：tag 去 `v` 前缀 → 写 `VERSION.txt`
  5. `pyinstaller sync.py --name skill-sync --onefile [--windowed] --add-data VERSION.txt:.`
     （macOS/Windows 加 `--windowed`，Linux 不加）
  6. macOS 产物为 .app 目录 → `ditto -c -k --keepParent` 打成 zip；
     Windows/Linux 直接使用二进制
  7. 产物冒烟测试：
     - `./dist/skill-sync --version` 输出包含 tag 版本号
     - `./dist/skill-sync status` 退出码 0（无真实 skills 目录时各端警告不中断）
     - Windows 冒烟在 PowerShell 中执行；Linux 需要 `chmod +x`
  8. `softprops/action-gh-release@v2` 上传资产（`permissions: contents: write`，
     使用内置 `GITHUB_TOKEN`），自动创建/更新 Release（`--draft` 可选）
- 仓库为 public，Actions 免费

维护者发布流程：`git tag v0.1.0 && git push origin v0.1.0` →
Actions 自动构建 → 手动在 GitHub Releases 页确认/发布 draft。

## 4. 测试

### 单元测试（test_sync.py 追加）

- `TestFrozen`：patch `sys.frozen=True` + 环境变量 → REPO_DIR 指向 `~/skill-sync`；
  `SKILL_SYNC_REPO` 优先；开发态回退脚本目录
- `TestVersion`：`VERSION.txt` 存在时 `--version` 输出文件内容；缺失时输出内置常量
- `TestOneClick`：patch `sys.argv = ["sync.py"]` → main 走 serve --open 路径
  （断言调用 `cmd_serve` 且 args.open 为 True；不真实启动端口——用 patch）
- `TestWindowed`：patch frozen + `sys.stderr=None` → `info()` 写 serve.log

### 本地 macOS 验收

- `pip install pyinstaller` → 按 CI 命令本地打包 → 双击 `dist/skill-sync.app`
  → 浏览器自动打开仪表盘 → 活动监视器停止 → 再双击（端口占用 → 打开既有实例）
- `--version` / `--help` / `status` 在打包产物上可用

### CI 验收

- 三平台产物冒烟测试通过（见 §3 第 7 步）
- Release 页面出现三个资产

## 5. 文档

- README 新增「下载与安装」章节：
  - Releases 页面三平台下载链接
  - macOS：首次双击需右键 → 打开（未签名 Gatekeeper）
  - Windows：首次运行需「更多信息 → 仍要运行」（SmartScreen）
  - 数据位置 `~/skill-sync`；停止方式；打不开查 `~/skill-sync/serve.log`
- README 新增「维护者发布指南」：`git tag vX.Y.Z && git push origin vX.Y.Z`
  → Actions 自动构建 → 确认 Release

## 兼容性

- Python 3.8+ 语法保持（PyInstaller 打包 Python 3.12 运行库，用户端无需 Python）
- `webbrowser` / `http.server` / `json` 均标准库，打包无隐藏依赖
- `--add-data VERSION.txt:.` 在 onefile 模式下运行时位于 `sys._MEIPASS`，
  版本读取逻辑用 `getattr(sys, "_MEIPASS", 脚本目录)` 定位
