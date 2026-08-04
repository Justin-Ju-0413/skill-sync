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
python3 sync.py serve --port 8765   # 启动仪表盘 http://127.0.0.1:8765
```

所有变更命令支持 `--dry-run`。

## 工作原理

- 中心仓库 `~/skill-sync/`（git）：`common/` 存技能本体，`metadata.json` 存机器可读清单，`MANIFEST.md` 为人类可读清单
- 技能判定：目录含 `SKILL.md`
- 冲突：同名不同内容 → 保留 `name` 与 `name@来源端` 两份，不静默覆盖
- 幂等：校验和相同跳过；目标端目录不存在自动创建
- push 会覆盖端上未收集的分歧版本（建议先 collect 再 push 以避免丢失）；冲突标记技能不会被 push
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
