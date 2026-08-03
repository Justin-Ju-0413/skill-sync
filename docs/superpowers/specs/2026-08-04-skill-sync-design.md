# skill-sync 通用技能同步工具 — 设计文档

日期：2026-08-04
状态：已批准（用户确认方案 B）

## 背景

本机同时使用 Opencode、Claude Code、Codex CLI、Hermes 四种 agent，各自维护独立的 skills 目录。通用 SKILL.md 格式技能（Anthropic 官方、Vercel、Cloudflare、superpowers 等）在四端重复存储且不一致，维护成本高。

现状（2026-08-04 实测）：

| 端 | 路径 | 技能数 |
|---|---|---|
| opencode | `~/.config/opencode/skills/` | 36 |
| claude | `~/.claude/skills/` | 0 |
| codex | `~/.codex/skills/` | 36 |
| hermes | `~/.hermes/skills/` | 27 |

## 目标

提供一个零依赖 Python 单文件工具，通过中心 git 仓库同步四端通用 SKILL.md 技能，支持来源追溯、冲突检测、幂等分发、自动提交。

## 架构

```
~/skill-sync/                  ← git 仓库（唯一事实源）
├── MANIFEST.md                ← 技能清单（人类可读）
├── common/                    ← 通用 SKILL.md 技能本体（按名存储）
│   ├── frontend-design/
│   ├── pdf/
│   └── ...
├── metadata.json              ← 机器可读清单（脚本用）
└── sync.py                    ← 工具本体（Python 单文件，零依赖）
```

端映射：

| 端 | 路径 |
|---|---|
| opencode | `~/.config/opencode/skills/` |
| claude | `~/.claude/skills/` |
| codex | `~/.codex/skills/` |
| hermes | `~/.hermes/skills/` |

## 命令

```
python3 sync.py collect [--only opencode,codex]   # 从各端收集技能 → common/ + 更新清单
python3 sync.py push    [--only ...]              # 从 common/ 分发到各端
python3 sync.py status                            # 显示四端技能数量/差异/冲突
python3 sync.py conflicts                         # 只显示冲突
python3 sync.py selftest                          # 临时目录模拟四端自检
```

所有变更类命令支持 `--dry-run`（只打印不执行）。

## 核心逻辑

### collect（收集）

1. 遍历每端 `*/SKILL.md`（递归子目录），提取技能名（目录名）
2. 对每个技能目录整体计算 SHA-256（对目录内所有文件按路径排序后级联计算）
3. 与 `metadata.json` 中已有条目比较：
   - 同名同校验和 → 跳过
   - 同名不同校验和 → 冲突：保留两份（`name` + `name@来源端`），清单标记 `conflict: true`
   - 新技能 → 复制到 `common/`，入清单
4. 更新 MANIFEST.md 与 metadata.json

### push（分发）

1. 读取 metadata.json 清单
2. 对每端：遍历 `common/` 中每个技能，比较目标端校验和
   - 相同 → 跳过（幂等）
   - 不同/缺失 → 复制（先写临时目录再原子替换，避免半写）
3. 目标端目录不存在 → 自动创建
4. 冲突标记条目：不自动覆盖，仅在 status 中提示

### 冲突规则

- 不静默覆盖
- 冲突项在 `status`/`conflicts` 中列出（来源端、双方校验和、路径）
- 用户手动处理（删除 `name@来源端` 目录后重跑 collect 即消除冲突）

### git 集成

- 仓库无 `.git` → 自动 `git init`
- collect/push 成功后自动提交：`git add -A && git commit -m "sync: collect 3 new, 1 conflict (codex)"`
- 无变更（全部幂等跳过）→ 不提交
- git commit 失败 → 警告但不影响文件同步

### 忽略规则

- 无 `SKILL.md` 的目录（如 `.zip` 文件、缓存目录）→ 跳过
- 以 `.` 开头的隐藏文件/目录 → 跳过

## 错误处理

| 场景 | 行为 |
|---|---|
| 某端目录不可写 | 报错该端，继续其他端（不中断全流程） |
| 校验和计算失败（权限/损坏） | 跳过该技能并警告 |
| 无 git 可执行 | 警告并跳过自动提交 |
| 目标端已存在同名技能（push 冲突标记项） | 跳过并提示 |

## 测试策略

- `selftest`：在 `$TMPDIR` 创建模拟四端目录（各含样本技能），验证：
  1. collect 正确收集 + 生成清单
  2. push 幂等（第二次执行零变更）
  3. 同名不同内容正确标记冲突并保留两份
  4. 忽略规则生效（zip/无 SKILL.md）
- 手动验收：真实四端跑 `status` + `collect` + `push --dry-run`

## 非目标（YAGNI）

- 不做守护进程/自动监听
- 不做平台特有格式同步（.js 插件、MCP 配置）
- 不做跨机器同步（依赖 git 远程，用户可自行添加 remote）
- 不做删除传播（某端删除技能不会导致其他端删除）
