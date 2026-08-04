# skill-sync 仪表盘（serve 命令）设计文档

> 日期：2026-08-04
> 状态：已批准（用户确认）

## 1. 目标

为 skill-sync 工具新增 `serve` 命令：启动本地 HTTP 服务，提供只读状态仪表盘页面，实时展示技能库概况、各端分布、技能明细、冲突与端间差异。

## 2. 背景与约束

- 工具本体为单文件 `sync.py`，零第三方 Python 依赖（仅标准库），Python >= 3.8
- 已有可复用函数：`ENDPOINTS`、`scan_skills`、`dir_sha256`、`load_metadata`、`is_skill_dir`、`warn`、`info`
- 数据源：`metadata.json`（机器可读清单）、`common/`（技能本体）、四端 skills 目录（实时扫描）
- 用户已确认的技术选择：
  - 只读仪表盘（不做写操作）
  - 本地实时服务（`serve` 命令），非静态文件生成
  - 纯 Python 标准库 + 原生 JS；图表用 Chart.js CDN，无 CDN 时降级为 CSS 横条
  - 每次请求实时扫描四端目录（毫秒级，73 技能规模可接受）

## 3. 架构

### 3.1 命令接线

- `main()` 的 `choices` 与 handlers dict 新增 `serve`，分派到 `cmd_serve(args)`
- 参数：`--port`（默认 8765）、`--host`（默认 127.0.0.1）
- 启动成功打印 `仪表盘: http://<host>:<port>`；Ctrl+C 优雅退出（退出码 0）；端口占用 → 错误信息 + 退出码 1

### 3.2 HTTP 端点

| 端点 | 行为 |
|---|---|
| `GET /` | 返回内嵌 HTML 页面（自包含 HTML/CSS/JS，字符串常量内嵌于 sync.py） |
| `GET /api/state` | 返回实时聚合 JSON（见 §4） |
| `GET /favicon.ico` | 404（避免浏览器控制台噪音） |
| 其他路径 | 404 JSON |

- 使用 `http.server.ThreadingHTTPServer` + 自定义 `BaseHTTPRequestHandler`
- 响应均带 `Content-Type`（HTML: `text/html; charset=utf-8`；JSON: `application/json; charset=utf-8`）

### 3.3 数据流

```
浏览器 --GET /api/state--> handler
  ├─ load_metadata(METADATA_FILE)      # 复用
  ├─ scan_skills(每端路径)             # 复用（路径不存在返回 {}）
  ├─ dir_sha256(common/<name>)         # 复用，用于 same/different 判定
  └─ 聚合 diff → JSON
浏览器 --fetch + 渲染--> 仪表盘
```

## 4. `/api/state` JSON 结构

```json
{
  "generated_at": "2026-08-04T07:00:00+00:00",
  "summary": {
    "total_skills": 73,
    "conflict_count": 1,
    "endpoint_count": 4
  },
  "endpoints": {
    "opencode": {
      "path": "/Users/gstar/.config/opencode/skills",
      "exists": true,
      "count": 73,
      "diff": { "missing": 3, "same": 70, "different": 0, "extra": 2 }
    }
  },
  "skills": [
    {
      "name": "pdf",
      "sha256": "89b66cee...",
      "sha8": "89b66cee",
      "sources": ["opencode"],
      "updated_at": "2026-08-04T06:44:55+00:00",
      "conflicts": { "opencode": "89b66cee..." },
      "endpoint_state": { "opencode": "different", "claude": "missing" }
    }
  ],
  "conflicts": [
    {
      "name": "pdf",
      "versions": ["common/pdf", "common/pdf@opencode"],
      "sha256": ["89b66cee...", "a1b2c3d4..."],
      "endpoint": "opencode"
    }
  ]
}
```

### 4.1 diff 分类规则（端间差异视图）

对 common/ 中每个技能与每端 `scan_skills` 结果比较：

| 分类 | 条件 |
|---|---|
| `missing` | 技能在 common/ 中，该端没有 |
| `same` | 端上有且 `dir_sha256(端上目录) == common/ 目录校验和` |
| `different` | 端上有但内容不同（含冲突技能） |
| `extra` | 端上有但 common/ 中没有（该端本地独有，未收集） |

- `skills[].endpoint_state`：每端一个值（missing/same/different）；common/ 中不存在的端独有技能不进 skills 列表（extra 只体现在 endpoints diff 计数）
- `conflicts` 列表从 metadata 的 `conflicts` 键生成，附带 `versions`（主副本与 `name@来源端` 副本路径）与两版本 sha256

## 5. 页面布局（单页，中文，浅色主题）

```
┌─────────────────────────────────────────────┐
│ skill-sync 仪表盘        [刷新] [更新时间]   │
├─────────────────────────────────────────────┤
│ 概览卡片×4: 技能总数 | 冲突数 | 端数 | 同步度 │
├─────────────────────────────────────────────┤
│ 环形图: 四端技能分布（Chart.js CDN）         │
├──────────────┬──────────────────────────────┤
│ 冲突面板      │ 端间差异视图（4 端，每端      │
│ （冲突列表，  │  缺失/相同/不同/新增 数字）   │
│  高亮红色）   │                              │
├──────────────┴──────────────────────────────┤
│ 技能明细表：搜索框 + 来源筛选下拉            │
│ 列: 名称|来源|校验和8位|更新时间|端状态|冲突 │
└─────────────────────────────────────────────┘
```

### 5.1 视觉细节

- 冲突技能：表格行红色高亮；冲突面板条目含 `common/pdf` 与 `common/pdf@opencode` 两个版本路径
- 来源端徽章配色：opencode 蓝、claude 橙、codex 绿、hermes 紫
- 无冲突：冲突面板显示"无冲突"绿色提示
- 端路径不存在：该端卡片/图表区域显示"路径不存在"灰色提示，其余端不受影响
- Chart.js CDN 加载失败：环形图区域降级为 CSS 横条显示各端数量，其余功能不受影响
- 同步度 = `same 数 / common 技能总数` 百分比（四端平均）
- 页脚：`python3 sync.py serve` 提示与生成时间

## 6. 错误处理

| 场景 | 行为 |
|---|---|
| 某端路径不存在 | `exists: false, count: 0`，页面灰色提示，不中断 |
| metadata.json 缺失/损坏 | 复用 `load_metadata` 兜底（空清单），页面显示 0 技能 |
| 不可读目录 | `scan_skills` 返回 `{}`（已有行为），不中断 |
| 端口被占用 | 打印错误 + 退出码 1，提示换 `--port` |
| 未知请求路径 | 404 JSON |
| Ctrl+C | 优雅退出，退出码 0，无堆栈噪音 |

## 7. 测试（unittest + TDD）

- `test_serve_api_state_structure`：`--port 0` 启动服务线程 → `GET /api/state` 断言 JSON 键齐全（generated_at/summary/endpoints/skills/conflicts）→ 关闭服务
- `test_serve_html_page`：`GET /` 返回含 `<html>`、图表容器 id、`/api/state` 引用的 HTML
- `test_serve_diff_classification`：patch `sync.ENDPOINTS` 为临时目录，构造 missing/same/different/extra 四种技能 → 断言 endpoint diff 计数与 `endpoint_state` 正确
- `test_serve_missing_endpoint`：patch 一个不存在的端路径 → `exists: false`，其他端正常
- `test_serve_metadata_corrupt`：写坏 metadata.json → API 仍返回有效结构（空清单）
- `test_serve_port_in_use`：先占住端口 → `cmd_serve` 返回 1
- `test_serve_404`：未知路径 → 404
- 页面 JS 不做单元测试，由浏览器人工验收

## 8. 验收标准

1. `python3 sync.py serve --port 8765` → 浏览器打开 `http://127.0.0.1:8765`，五个模块全部呈现，73 技能、1 冲突（pdf）正确显示
2. 手动修改某端一个技能文件 → 刷新页面 → 该技能 `endpoint_state` 变 `different`，diff 数字更新
3. 断网刷新 → 页面正常显示，环形图降级为横条，无 JS 报错
4. Ctrl+C 优雅退出
5. `python3 -m unittest test_sync` 全部通过（含新增 serve 测试）

## 9. 文档

README 使用说明新增：

```bash
python3 sync.py serve --port 8765   # 启动仪表盘 http://127.0.0.1:8765
```

## 10. 非目标（YAGNI）

- 不做任何写操作（collect/push/conflicts 解决均不在页面内）
- 不做鉴权/远程访问（默认仅 127.0.0.1）
- 不做实时推送/WebSocket（手动刷新 + 刷新按钮）
- 不做分页（73 技能单表渲染，浏览器性能足够；搜索用于过滤）
