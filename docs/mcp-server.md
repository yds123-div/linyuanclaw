# MCP 适配层使用说明

把 Lin渊Claw 暴露给 Claude Code / 任意 MCP 客户端，让 AI 客户端**按需驱动**：

```
扫描未读 → 打开下一个未读 → 读取当前聊天 → 客户端生成回复 → 评审 → 发送 → 脱钩
```

回复内容由 MCP 客户端生成，项目内置模型不参与主链路。

> 设计稿与决策记录见 [mcp-server-design.md](mcp-server-design.md)。

---

## 1. 前提

- Windows 10/11，Lin渊Claw 本体已安装或可从源码启动。
- 后端必须在运行（`start_dev.bat` 或已安装的应用）。
- 只有本机可用：MCP 适配层是 stdio 进程，不做远程托管。

## 2. 安装

```bash
python/venv/Scripts/python.exe -m pip install -r requirements-mcp.txt
```

`mcp` 是独立依赖，不影响后端运行时；不装它也能正常跑本体。

## 3. 接入 Claude Code

```bash
claude mcp add linyuanclaw -- "D:\project\linyuanclaw\python\venv\Scripts\python.exe" "D:\project\linyuanclaw\mcp_server.py"
claude mcp list
```

说明：

- `mcp_server.py` 自带 `sys.path` 处理，不依赖启动时的工作目录。
- 不想改全局配置时加 `--scope project`，会在当前项目写 `.mcp.json`。
- 后端端口默认从 `python/logs/server.port` 读取，找不到再探测 `9527..9537`。

### 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `LINYUANCLAW_API` | 自动发现 | 后端地址，例如 `http://127.0.0.1:9527` |
| `LINYUANCLAW_API_TOKEN` | 自动获取 | 打包模式可手动覆盖 Bearer token |
| `LINYUANCLAW_MCP_ADMIN` | `0` | 设为 `1` 才注册管理工具 |
| `LINYUANCLAW_MCP_SCRIPT_LOOKUP` | `0` | 预留；v1 不注册话术库工具 |
| `LINYUANCLAW_TIMEOUT` | `30` | 单次 HTTP 超时（秒） |

## 4. 推荐闭环

```text
1. lc_start_session(stop_auto_reply=true)   领取租约；默认先停自动回复
2. lc_scan_unread(hwnd?)                    has_unread?
3. lc_open_next_unread(hwnd?)               打开下一个未读，返回 hwnd
4. lc_read_current_chat(hwnd=...)           联系人 + 消息
5. lc_build_context(contact)                 记忆/状态/节奏/知识库
6. 客户端生成回复（用 mentor_skill prompt 或 lc_get_mentor_skill）
7. lc_review_reply(reply, contact)           passed=false 就改写
8. lc_send_reply(..., hwnd=...)              真实发送
9. lc_disengage()                            回到第 2 步
10. lc_end_session()
```

**把 `hwnd` 一路传下去**：`open-next` 返回的 `hwnd` 用于后续 `read-current` 和 `send`。多窗口下有多个 `Chrome_WidgetWin_1`，不要依赖全局 active window 猜测。

截图默认写到 `%TEMP%\linyuanclaw_chat.png` 并返回 `screenshot_path`；需要内联 base64 时显式传 `screenshot_mode="base64"`。

租约默认 120 秒；长流程每 30–60 秒调用 `lc_heartbeat_session`。租约过期后所有 `/api/ext/*` 返回 409。

## 5. 工具清单

### 默认（22 个）

| 工具 | 作用 |
|---|---|
| `lc_status` | 运行状态 + 外部租约 |
| `lc_windows` / `lc_switch_window` | 列出/切换聊天窗口 |
| `lc_start_session` / `lc_heartbeat_session` / `lc_end_session` | 编排租约 |
| `lc_scan_unread` | 扫描未读角标（可传 hwnd） |
| `lc_open_next_unread` | 打开下一个未读，返回 hwnd |
| `lc_read_current_chat` | 识别当前会话；`include_screenshot=true` 返回 `screenshot_path` |
| `lc_build_context` | 记忆 + 状态 + 节奏 + 知识库 |
| `lc_get_mentor_skill` | 军师提示词全文 |
| `lc_review_reply` | 发送前评审 |
| `lc_send_reply` | 真实发送（带护栏；传 hwnd） |
| `lc_disengage` | 网页平台脱钩 |
| `lc_set_cooldown` | 会话冷却 |
| `lc_memory_list` / `lc_memory_get` | 读记忆 |
| `lc_knowledge_search` | 知识库检索 |
| `lc_logs_tail` | 读日志 |
| `lc_traces_list` / `lc_trace_get` | 读回合链路 |
| `lc_api_call` | 逃生口：调用任意 131 个路由 |

MCP Prompt：`mentor_skill`。

### 管理（`LINYUANCLAW_MCP_ADMIN=1`，6 个）

| 工具 | 作用 |
|---|---|
| `lc_admin_api` | 调用任意危险路由 |
| `lc_admin_config_get` | 读配置（默认脱敏 Key） |
| `lc_admin_quit` | 退出程序 |
| `lc_admin_start_autoreply` / `lc_admin_stop_autoreply` | 控制自动回复 |
| `lc_admin_memory_delete` | 删联系人/全部/群记忆 |

所有管理工具必须带 `confirm=true` 和 `reason`。

## 6. 后端新增端点

| 端点 | 说明 |
|---|---|
| `POST /api/ext/session/start` | 领取租约；`stop_auto_reply` 默认 true |
| `POST /api/ext/session/heartbeat` | 续期 |
| `POST /api/ext/session/end` | 结束 |
| `GET /api/ext/state` | 租约 + 窗口 + 当前未读 |
| `POST /api/ext/scan` | 扫描一次（不发送） |
| `POST /api/ext/open-next` | 打开下一个未读 |
| `POST /api/ext/read-current` | 识别当前会话 |
| `POST /api/ext/context` | 上下文（不调模型） |
| `POST /api/ext/review` | 评审（不调模型） |
| `POST /api/ext/send` | 真实发送 |
| `POST /api/ext/disengage` | 脱钩 |
| `POST /api/ext/cooldown` | 冷却 |

发送核心在 `python/api/manual_send.py`，与手机端 `/api/mobile/send` 共用同一把发送锁。

## 7. 安全与边界

- **管理动作默认关闭**：不设置 `LINYUANCLAW_MCP_ADMIN=1` 时，危险工具根本不出现在工具列表里。
- **API Key 默认脱敏**：`/api/config` 和 `lc_admin_config_get(raw=false)` 都把 `*_api_key` 替换为 `***`。
- **聊天数据可读**：你选择了「所有数据都能读」，包括记忆、日志、链路；这些内容会进入模型提供商。截图默认关闭。
- **话术库默认不调用**：恋爱话术88 是外部付费会员接口，避免再分发。
- **不监听公网**：`/api/ext/*` 不在手机端白名单内，非回环请求 403。
- **AGPL-3.0**：如果将来改成对外托管，必须向使用者提供源码。

## 8. 排障

| 现象 | 原因/处理 |
|---|---|
| `backend_unavailable` | 本体没启动，或端口不是 9527–9537；先启动程序，或设 `LINYUANCLAW_API` |
| `external_session_required` | 先调用 `lc_start_session` |
| `external_session_expired` | 租约过期；重新 `lc_start_session`，长流程加 heartbeat |
| `contact_mismatch` | 当前打开的会话不是目标联系人；先 `lc_read_current_chat` 确认，或 `force=true` + `reason` |
| `contact_unverified` | 名称栏 OCR 为空；`read-current` 会记录 60 秒内的联系人，`send` 会回退。仍失败时用 `force=true` + `reason` |
| `open-next` 点击被中断 | 后端需包含 `_allow_rpa_clicks` 修复（提交 47160d2 之后）；确认后端代码是最新的 |
| `open-next` 点击无效 / 识别到别的窗口 | 目标聊天窗口被其他窗口遮挡；`read-current` 已优先 PrintWindow，仍建议把窗口置前 |
| `window_disabled` | 该窗口停用了；启用窗口或 `force=true` |
| `admin_required` | 危险路由需要 `LINYUANCLAW_MCP_ADMIN=1` + `lc_admin_api` |
| `blacklist` / `banned_words` / `human_transfer` | 发送护栏拦截；换人/改文案/先处理转人工 |
| 工具列表里没有 `lc_admin_*` | 启动 MCP server 时没设置 `LINYUANCLAW_MCP_ADMIN=1`，需要重启 server |

## 9. 验证

```bash
# 单测（不碰真实桌面）
python/venv/Scripts/python.exe -m pytest tests/test_ext_routes.py tests/test_mcp_tools.py tests/test_mcp_backend.py tests/test_manual_send.py -q

# stub 端到端（stub 后端 + 真 MCP 客户端）
python/venv/Scripts/python.exe scripts/mcp_e2e_stub.py

# 全仓检查（包含上面的 stub e2e 和 manifest 漂移检查）
python scripts/check.py
```

端到端验证覆盖：`initialize → tools/list → prompts/get → session/start → scan → open → read → context → review → send → disengage → end`，以及 admin 开关、Key 脱敏、危险路由拦截。

## 10. v1 限制

- 只支持「处理下一个未读」，不支持按联系人名定位会话。
- 不做后台常驻：Claude Code 不会因为服务端通知自动开一轮，需要用户或外部循环触发。
- 自动回复的「回复概率 / 深夜 30% / 每小时上限」不适用于人工发送——那是防刷屏的自动策略，不是人工操作的权限。确定性的黑名单、违禁词、转人工、会话核对仍强制生效。
- `read-current` 默认返回截图文件路径；需要内联 base64 时显式传 `screenshot_mode="base64"`。
- 没有真实桌面时只能验证到 HTTP/MCP 层；真实打字发送需要目标聊天窗口和驱动。