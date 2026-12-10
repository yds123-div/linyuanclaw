# Lin渊Claw MCP 适配层设计（v1）

- 日期：2026-12-10
- 状态：待评审
- 分支：`feat/mcp-server`
- 结论来源：grilling 五轮决策（2026-12-10）

## 实现状态（2026-12-10）

M0–M6 已实现：

- `linyuanclaw_mcp/`：stdio MCP server，默认 22 个工具；`LINYUANCLAW_MCP_ADMIN=1` 时额外注册 6 个管理工具。
- 后端新增 `python/api/routes_ext.py`（12 个 `/api/ext/*` 端点）与 `python/api/manual_send.py`（手机端与 MCP 共用的发送核心）。
- `linyuanclaw_mcp/route_manifest.json`：从 `python/api/routes_*.py` 生成，共 131 条（120 条原路由 + 11 条 ext），其中 32 条标记为 danger。
- MCP Prompt `mentor_skill` 已接入；`lc_api_call` 自动脱敏 `/api/config` 的 Key。
- 测试：`tests/test_mcp_backend.py`、`tests/test_mcp_tools.py`、`tests/test_ext_routes.py`；另做过 stub 后端 + 真 MCP 客户端的端到端验证。

与最初设计的偏差（有意为之）：

- 人工发送不套用自动回复的「回复概率 / 深夜 30% / 每小时上限」——这些是防刷屏的自动策略，不是人工操作权限。确定性的会话核对、黑名单、违禁词、转人工仍强制生效。
- 话术库（外部付费接口）v1 不注册工具，保留 `LINYUANCLAW_MCP_SCRIPT_LOOKUP` 开关位。
- v1 只支持「处理下一个未读」；按联系人名定位会话留待后续。

### 实机复盘补丁（2026-12-10）

- **hwnd 贯穿**：`scan`/`open-next`/`read-current`/`send` 都接受并传递 hwnd，多窗口时不再依赖全局 active window。
- **联系人回退**：`read-current` 记录 `last_read_contact`（60 秒窗口），`send` 在名称栏 OCR 为空且联系人匹配时回退。
- **截图路径**：`read-current` 默认返回 `screenshot_path`（`%TEMP%\linyuanclaw_chat.png`），不再内联 base64；需要时显式 `screenshot_mode="base64"`。
- **遮挡**：网页平台识别/截图优先 `prefer_background=True`（PrintWindow），窗口被终端遮挡也能读。
- **窗口过滤**：`find_all_im_windows` 按平台标题核心过滤，Docker/其他 Chromium 窗口不再混入。
- **护栏**：`scripts/check.py` 覆盖 `linyuanclaw_mcp`/`mcp_server.py`，增加 manifest `--check` 和 stub e2e；CI 安装 `fastapi/httpx/uvicorn/mcp`，并在所有分支运行。

---

## 1. 目标

让 **Claude Code / 任意 MCP 客户端**在同一台 Windows 上驱动 Lin渊Claw：

```
扫描未读 → 打开会话 → 读取当前聊天 → MCP 客户端生成回复 → 发送 → 脱钩
```

- 回复内容由 **MCP 客户端（Claude Code）生成**，不依赖项目内置模型。
- 覆盖项目全部 **120 个 HTTP 路由**：主链路用语义工具，冷门路由用逃生口。
- 保持现有「单机、单账号、个人自用」边界；不做远程托管、不多租户。

## 2. 非目标

- 不做远程共享服务（原 Q1-B，已明确排除）。
- 不让 MCP 客户端依赖后台常驻检测；检测由客户端按需触发。
- v1 不支持「按联系人名定位会话」，只支持「处理下一个未读」。
- 不改 Electron、打包链、Cython 安全模块。

## 3. 总体架构

```
Claude Code / MCP client
   │ stdio (JSON-RPC, MCP)
   ▼
linyuanclaw_mcp  （独立 Python 进程，纯 HTTP 客户端）
   │ HTTP 127.0.0.1:9527 + Bearer token
   ▼
FastAPI backend（现有进程）
   ├─ /api/ext/*     新增：外部编排端点
   ├─ /api/*         现有 120 个路由
   ▼
RPA / OCR / 窗口 / 打字 / 桌面
```

关键取舍：

- MCP server **不 import 后端代码**，只走 HTTP。进程隔离，MCP 崩溃不拖垮后端。
- 端口发现顺序：`python/logs/server.port` → `9527..9537` 探测。
- 后端未启动：返回结构化错误 `backend_unavailable`，**不自动拉起**（原 Q5-B 排除）。
- 打包版与开发版共用同一套契约；开发模式（`not frozen`）后端跳过鉴权。

## 4. 外部编排模式（无后台循环）

不新增常驻线程，也不调用 `/api/start`。改为「会话租约 + 按需调用」：

1. MCP 启动时 `POST /api/ext/session/start` 领取租约（默认 120 秒，心跳 30 秒）。
2. 若发现 `G.is_running`（自动回复循环开着），默认先 `stop`，并记录 `stopped_auto_reply=true`；可用 `stop_auto_reply=false` 改为直接返回 409。
3. 租约过期自动释放；所有 `/api/ext/*` 在无有效租约时返回 409 `external_session_required`。
4. 外部会话活跃期间，`POST /api/start` 返回 409 `external_session_active`，避免双回复。
5. 发送/打开/脱钩复用现有锁：
   - `G.processing_lock`（判断是否正在自动处理）
   - `_send_lock`（同一条发送串行）
   - `G.manual_send_active`（允许打字管道在停止状态下工作）
   - `G.monitor.pause/resume`
   - `G.rate_limiter.lock_messages/unlock_messages`

## 5. 新增后端端点 `/api/ext/*`

新增 `python/api/routes_ext.py`，在 `main.py` 中 `register_ext_routes(app)`。
所有端点位于 `/api/` 下，沿用现有访问控制中间件；非回环请求不在手机白名单内，直接 403。

### 5.1 会话

`POST /api/ext/session/start`

```json
{ "stop_auto_reply": true, "lease_seconds": 120 }
```

返回：

```json
{ "ok": true, "external_active": true, "lease_expires_at": 1760000000.0,
  "stopped_auto_reply": true }
```

`POST /api/ext/session/heartbeat` → `{ "ok": true, "lease_expires_at": ... }`

`POST /api/ext/session/end` → `{ "ok": true }`

`GET /api/ext/state` →

```json
{ "running": false, "processing": false, "external_active": true,
  "lease_expires_at": 1760000000.0,
  "current_unread": { "key": "", "row_y": 0, "identity": "", "contact": "" },
  "active_hwnd": 0, "windows": [] }
```

### 5.2 观察

`POST /api/ext/scan`

- body：`{ "allow_when_stopped": true }`
- 内部：`UnreadPoller.scan_once(allow_when_stopped=True, trigger=False)`
- 返回：现有扫描结果 + `has_unread`
- 注意：扫描可能滚动会话列表，但 `trigger=False` 不发送任何消息。

`POST /api/ext/open-next`

- 内部：`_open_first_unread_chat()`
- 返回：`{ "ok": true, "opened": true, "current_unread": {...}, "hwnd": 0 }`
- **此时还不知道联系人名**，联系人名要从下一步 OCR 得到。

`POST /api/ext/read-current`

- body：`{ "include_screenshot": false }`
- 内部：`_recognize_current_chat(c)`
- 返回：

```json
{ "ok": true, "contact_name": "张三", "is_group": false,
  "group_member_count": 0, "has_message": true,
  "messages": [{ "role": "other", "text": "在吗" },
               { "role": "self", "text": "在" }],
  "screenshot_b64": null }
```

- 识别失败返回 `{ "ok": false, "error": "recognition_failed" }`。

### 5.3 上下文与评审

`POST /api/ext/context`

- body：

```json
{ "contact": "张三", "is_group": false, "max_messages": 50,
  "include_knowledge": true, "include_state": true, "include_rhythm": true }
```

- 内部：
  - `ai.context_builder.build_reply_context`
  - `ai.contact_state.get_state`
  - `ai.rhythm.analyze_rhythm` / `build_rhythm_directive`
  - `ai.knowledge_retrieval.retrieve_for_mode`（群聊/未绑定知识库时为空）
- 返回：`transcript`、`latest_other`、`messages`、`dropped`、`state`、`identity`、`rhythm`、`knowledge`
- **不调用任何模型**。

`POST /api/ext/review`

- body：`{ "reply": "...", "contact": "张三", "latest_other": "...", "messages": [] }`
- 内部：`ai.reply_guard.check_reply` + `ai.reply_quality.analyze_reply`
- 返回：`{ "ok": true, "guard": {...}, "quality": {...} }`
- **不调用任何模型**。

### 5.4 发送与收尾

`POST /api/ext/send`

- body：

```json
{ "text": "...", "contact": "张三", "is_group": false,
  "force": false, "reason": "", "request_id": "uuid" }
```

- 返回：`{ "ok": true, "sent": "...", "current_contact": "张三",
  "verified": true, "memory_written": true }`
- 复用/抽取现有 `/api/mobile/send` 的核心为 `send_manual_reply()`，手机端与 ext 共用。
- 强制护栏（已确认全量复用）：
  - 当前会话核对（`_ocr_contact_name` + `_same_name`）
  - 黑名单
  - 转人工 / 人工接管
  - 群聊策略 / 白名单
  - 频率、冷却、免打扰
  - 违禁词
- `force=true` 只跳过「当前会话核对」，且 `reason` 必填；日志记 WARNING。
- `request_id` 幂等：120 秒内重复 request_id 直接返回上次结果，不重复发送。
- 发送成功才写记忆；失败不写。

`POST /api/ext/disengage`

- 内部：网页平台调用 `_disengage_web(c)`；桌面平台 no-op。
- 返回：`{ "ok": true }`

`POST /api/ext/cooldown`

- body：`{ "key": "...", "identity": "...", "minutes": 10 }`
- 内部：`core.conversation_cooldown`
- 返回：`{ "ok": true }`

## 6. MCP 工具面（门面 + 逃生口）

原则：主链路约 20 个语义工具；`lc_api_call` 一个逃生口覆盖全部 120 路由。
工具统一以 `lc_` 前缀命名。

### 6.1 默认工具（无需 admin）

| 工具 | 入参 | 返回 | 副作用 |
|---|---|---|---|
| `lc_status` | — | `/api/status` + `/api/ext/state` | 无 |
| `lc_windows` | — | 窗口列表 | 无 |
| `lc_switch_window` | `hwnd` | ok | 切前台 |
| `lc_scan_unread` | — | 扫描结果 + `has_unread` | 可能滚动列表 |
| `lc_open_next_unread` | — | `opened`、`current_unread` | 点击会话行、切前台 |
| `lc_read_current_chat` | `include_screenshot?` | 联系人、消息、`is_group` | 截图 + OCR |
| `lc_build_context` | `contact`、`is_group?`、`max_messages?` | `transcript`、`state`、`knowledge` | 读记忆/知识库 |
| `lc_get_mentor_skill` | — | 提示词全文 | 读 `mentor_skill_core.md` |
| `lc_review_reply` | `reply`、`contact`、`latest_other?` | guard + quality | 无 |
| `lc_send_reply` | `text`、`contact?`、`request_id?` | `sent`、`verified` | **真实打字发送** |
| `lc_disengage` | — | ok | 点已读行 |
| `lc_set_cooldown` | `key?`/`identity?`、`minutes?` | ok | 内存冷却 |
| `lc_memory_list` | — | 联系人与群列表 | 无 |
| `lc_memory_get` | `contact`、`is_group?` | 消息列表 | 敏感读 |
| `lc_knowledge_search` | `query`、`top_k?` | 章节块 | 无 |
| `lc_logs_tail` | `lines?` | 日志 | 敏感读 |
| `lc_traces_list` | `filters?` | 回合列表 | 敏感读 |
| `lc_trace_get` | `trace_id` | 单回合 | 敏感读 |
| `lc_api_call` | `path`、`method`、`body?` | `{status, json}` | 取决于路由 |

MCP Prompt：

- `mentor_skill` → `python/ai/prompts/mentor_skill_core.md` 全文。客户端可在会话里直接引用。

可选 MCP Resource：

- `linyuanclaw://status`（只读状态快照）

### 6.2 Admin 工具（仅 `LINYUANCLAW_MCP_ADMIN=1` 时注册）

- `lc_admin_config_get` / `lc_admin_config_patch`
- `lc_admin_start_autoreply` / `lc_admin_stop_autoreply`
- `lc_admin_quit`
- `lc_admin_memory_delete`（联系人 / 单条 / 全部 / 群）
- `lc_admin_identity_write` / `lc_admin_identity_delete`
- `lc_admin_stats_reset`、`lc_admin_traces_clear`
- `lc_admin_knowledge_upload` / `lc_admin_knowledge_delete`
- `lc_admin_modes_write` / `lc_admin_modes_delete`
- `lc_admin_platform_write` / `lc_admin_platform_delete`
- `lc_admin_mobile_access_set`、`lc_admin_device_revoke`

所有 admin 工具必须带：

```json
{ "confirm": true, "reason": "为什么执行" }
```

### 6.3 逃生口 `lc_api_call`

- `path` 必须在启动时生成的「路由清单」内（method + path 模板）；清单从 `python/api/routes_*.py` 解析生成。
- 🔴 路由（`quit`、删记忆、`PUT /api/config`、清链路等）在非 admin 模式下拒绝。
- `/api/config` 类响应默认脱敏 `vision_api_key` / `chat_api_key` / `multimodal_api_key`。
- 单次超时 60 秒；返回 `{ "status": 200, "json": {...} }`。
- 这是「所有东西都能调用」的兜底，不占主链路上下文。

## 7. 安全模型

| 项 | 决策 |
|---|---|
| 信任边界 | MCP server 是本机可信客户端；通过 `/api/auth/token` 获取 Bearer token |
| 鉴权 | 开发模式后端跳过；打包模式沿用现有中间件（本地回环 + Bearer） |
| 管理动作 | 启动开关 `LINYUANCLAW_MCP_ADMIN=1` + 每次 `confirm` + `reason` |
| API Key | 默认脱敏；`lc_admin_config_get(raw=true)` 才返回 |
| 聊天数据 | 按你的选择：记忆、截图、日志、链路可读；文档显著提示会发送给模型厂商 |
| 话术库 | 付费外部接口，默认不注册；`LINYUANCLAW_MCP_SCRIPT_LOOKUP=1` 才启用 |
| 网络 | 不监听公网；`/api/ext/*` 不在手机白名单 |

## 8. 并发、失败与幂等

| 场景 | 处理 |
|---|---|
| 自动回复正在处理 | `send` 返回 409 `processing` |
| 上一条还在发送 | `_send_lock` 非阻塞获取失败 → 409 `send_busy` |
| 会话已切换/识别不到 | 409 `contact_mismatch` + `current_contact`；`force+reason` 可强制 |
| OCR 失败 | `read-current` 返回 `recognition_failed`；建议 `disengage` 或 `cooldown` |
| 重复 request_id | 120 秒内返回缓存结果，不重复发送 |
| MCP 异常退出 | 租约 120 秒后自动过期；后端恢复可接受 `/api/start` |
| 后端崩溃 | MCP 返回 `backend_unavailable`；不自动拉起 |
| 长 OCR / 滚动 | 工具超时：scan 30s、read 60s、send 60s |

## 9. 验收闭环

```text
session_start(stop_auto_reply=true)
loop:
  r = scan_unread()
  if not r.has_unread: break
  open_next_unread()
  chat = read_current_chat()
  ctx  = build_context(chat.contact_name, chat.is_group)
  reply = <客户端使用 mentor_skill + ctx.transcript 生成>
  rev = review_reply(reply, chat.contact_name, ctx.latest_other)
  if not rev.ok:
      reply = <客户端改写>
      rev = review_reply(...)
  if not rev.ok:
      disengage(); set_cooldown(chat.contact_name); continue
  send_reply(reply, contact=chat.contact_name, request_id=...)
  disengage()
session_end()
```

验收标准（真机、测试联系人）：

1. 消息只发送一次，记忆里只多一条 `self`。
2. 自动回复循环关闭时也能完成整条链路。
3. 自动回复循环开着时，`session_start` 会先停掉它，不出现双回复。
4. 联系人核对失败时拒绝发送；`force+reason` 才允许。
5. `scripts/check.py` 全绿。

## 10. 代码位置与分发

```
linyuanclaw_mcp/            # 新顶层包（避免与 PyPI 的 mcp 包重名）
├── __main__.py             # python -m linyuanclaw_mcp
├── server.py               # MCP server 组装
├── backend.py              # HTTP client + 端口发现 + token
├── tools/
│   ├── observe.py          # status/scan/open/read
│   ├── context.py          # context/review/mentor
│   ├── send.py             # send/disengage/cooldown
│   ├── data.py             # memory/knowledge/logs/traces
│   ├── admin.py            # admin 工具（按 env 注册）
│   └── escape.py           # lc_api_call + 路由清单 + 脱敏
└── route_manifest.json     # 由脚本从 routes_*.py 生成

requirements-mcp.txt        # mcp>=1.0, httpx>=0.24
```

接入方式（Claude Code）：

```bash
claude mcp add linyuanclaw -- python -m linyuanclaw_mcp
```

环境变量：

| 变量 | 默认 | 说明 |
|---|---|---|
| `LINYUANCLAW_API` | `http://127.0.0.1:9527` | 后端地址 |
| `LINYUANCLAW_API_TOKEN` | 自动获取 | 打包模式可手动覆盖 |
| `LINYUANCLAW_MCP_ADMIN` | `0` | 是否注册 admin 工具 |
| `LINYUANCLAW_MCP_SCRIPT_LOOKUP` | `0` | 是否注册话术库工具 |

别人使用的前提：**先运行 Lin渊Claw 本体**（桌面 RPA 需要本机窗口、驱动、输入法），再让 Claude Code 连 MCP。

## 11. 工作分解

| 里程碑 | 内容 | 估时 |
|---|---|---|
| M0 | MCP SDK 起 server + `lc_status` + Claude Code 连上 | 0.5–1 天 |
| M1 | `/api/ext/*` 端点 + pytest（mock G，不碰真桌面） | 2–3 天 |
| M2 | `linyuanclaw_mcp` 包：端口发现、token、工具注册、`lc_api_call` | 2–2.5 天 |
| M3 | context / review / mentor prompt 接入 | 1.5–2 天 |
| M4 | 发送核心抽取 + 全量护栏 + 幂等 | 2–3 天 |
| M5 | admin 开关 + 脱敏 + 路由清单生成 | 1–2 天 |
| M6 | 文档、`claude mcp add` 流程、真机 e2e | 2 天 |
| **合计** | | **约 11–15 人日** |

## 12. 测试计划

- `pytest`：`/api/ext/*` 用 monkeypatch 注入假 `G`（window_helper / red_dot_detector / rpa_executor），不依赖真实桌面。
- 单元：脱敏、admin 门禁、路由清单、`request_id` 幂等、租约过期。
- 契约：工具清单快照（名称/入参），防止误改。
- 冒烟：用 MCP SDK 的 in-memory client 对 stub 后端调 `lc_status`。
- 真机：手动跑一遍验收闭环，确认无双回复、无错发。
- 持续：`python scripts/check.py` 必须全绿。

## 13. 风险与未决

| 编号 | 风险 | 缓解 |
|---|---|---|
| R-1 | 真机 OCR/点击时序抖动 | 真机调参；失败时 `cooldown` 而不是硬重试 |
| R-2 | 打包模式 token/license 获取 | M0 实测 `/api/auth/token`；失败则回退到本地配置文件 |
| R-3 | Claude Code 单轮工具调用上限 | 闭环分步；提供 `lc_status` 让客户端随时定位 |
| R-4 | 私聊内容进入模型厂商 | 文档显著提示；截图默认关闭 |
| R-5 | 只覆盖当前平台（Soul 网页/微信） | 其他平台单独回归，不做未验证承诺 |

**已决**：发送护栏全量复用（原 Q4-A）；管理动作默认锁（原 Q2-A）；话术库默认关（原 Q3-A）；v1 只做「下一个未读」（原 Q3-A）。