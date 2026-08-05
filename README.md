<p align="center">
  <img src=".github/persona-banner.svg" width="100%" alt="skill-sync — Synchronize skills, keep truth local">
</p>

# skill-sync

> **已合并入 [AIHome](https://github.com/Justin-Ju-0413/aihome)**（2026-08-05）：本仓库冻结，不再发布新版本。
> 技能同步（collect/push/冲突管理）已并入 AIHome 工作台，数据自动迁移至 `~/.aihome/repo`。
> 已发布的 v0.1.0 三平台桌面版仍可使用，但建议改用 AIHome。

**Synchronize skills, keep truth local.**
**同步技能,真相留在本地。**

Cross-agent SKILL.md synchronization through a central local git repo — sync common skills across opencode / claude / codex / hermes.

跨 agent 的 SKILL.md 技能同步工具:通过中心 git 仓库在 opencode / claude / codex / hermes 四端 skills 目录间同步通用技能。

## Usage / 使用

```bash
python3 sync.py status                 # 查看各端与仓库状态
python3 sync.py collect                # 从四端收集技能到 common/(自动 git commit)
python3 sync.py collect --only opencode,codex
python3 sync.py push                   # 从 common/ 分发到四端(幂等)
python3 sync.py conflicts              # 查看冲突
python3 sync.py selftest               # 临时目录自检
python3 sync.py serve --port 8765   # 启动仪表盘 http://127.0.0.1:8765
```

所有变更命令支持 `--dry-run`。

## How it works / 工作原理

- 中心仓库 `~/skill-sync/`(git):`common/` 存技能本体,`metadata.json` 存机器可读清单,`MANIFEST.md` 为人类可读清单
- 技能判定:目录含 `SKILL.md`
- 冲突:同名不同内容 → 保留 `name` 与 `name@来源端` 两份,不静默覆盖
- 幂等:校验和相同跳过;目标端目录不存在自动创建
- push 会覆盖端上未收集的分歧版本(建议先 collect 再 push 以避免丢失);冲突标记技能不会被 push
- 无删除传播:不会删除任何端上的技能

## Download & install / 下载与安装

从 [Releases](https://github.com/Justin-Ju-0413/skill-sync/releases) 页面下载对应平台的文件,无需安装 Python:

| 平台 | 下载 | 打开方式 |
|---|---|---|
| macOS | `skill-sync-macos-vX.Y.Z.zip` | 解压 → 右键点 `skill-sync.app` → 打开 |
| Windows | `skill-sync-windows-vX.Y.Z.exe` | 双击;如提示 SmartScreen,点「更多信息」→「仍要运行」 |
| Linux | `skill-sync-linux-vX.Y.Z` | 终端运行 `chmod +x skill-sync-linux-vX.Y.Z && ./skill-sync-linux-vX.Y.Z` |

双击后浏览器会自动打开仪表盘页面(http://127.0.0.1:8765)。macOS 首次打开若提示「无法验证开发者」,右键 → 打开即可(应用未签名)。

- 数据存放于 `~/skill-sync/` 目录(技能清单与日志)
- 停止方式:macOS 活动监视器或 `pkill -f skill-sync`;Windows 任务管理器;Linux `pkill -f skill-sync`。再次使用只需重新双击
- 打不开或异常时查看 `~/skill-sync/serve.log`

## End paths / 端路径

| 端 | 路径 |
|---|---|
| opencode | `~/.config/opencode/skills` |
| claude | `~/.claude/skills` |
| codex | `~/.codex/skills` |
| hermes | `~/.hermes/skills` |

## Verification / 验证

```bash
python3 -m unittest test_sync -v
python3 sync.py selftest
```

## Maintainer release guide / 维护者发布指南

```bash
git tag v0.1.0 && git push origin v0.1.0
```

GitHub Actions 会自动构建三平台产物并创建 draft Release。到 [Releases](https://github.com/Justin-Ju-0413/skill-sync/releases) 页面确认产物无误后手动点「Publish release」。版本号递增:`v0.2.0`、`v1.0.0` 等。

本地打包(仅 macOS 验证用):

```bash
pip install pyinstaller
echo "0.1.0" > VERSION.txt
pyinstaller sync.py --name skill-sync --onefile --windowed --add-data "VERSION.txt:." --clean
```
