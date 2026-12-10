# 网页平台发送与窗口适配（Soul 等）

适用：`active_platform` 对应平台的 `window.class` 以 `Chrome` / `Mozilla` 开头（例如 Soul 网页）。
微信（Qt）仍走原有键盘输入路径，不受本文影响。

## 发送流程

实现：`python/rpa/executor.py` 的 `_send_message_web()`。

1. 点击 `input_box` 区域中心，获取输入框焦点。
2. 把文本写入系统剪贴板。
3. 在输入框上右键，点击右键菜单里的「粘贴」（偏移见 `web_paste_menu_dx/dy`）。
4. 截取输入框区域做**像素差校验**；文字没进去就重试（`verify_retry`），仍失败则**不发送**。
5. 点击发送按钮：输入框右缘 + `web_send_button_offset`。
6. 再次校验输入框已清空；仍有内容则返回失败，不误报成功。

纯函数在 `python/rpa/input_verify.py`；回归测试在 `tests/test_input_verify.py`、`tests/test_web_send.py`。

## 配置

运行时配置：`python/config/config.json`（不是根目录 `config/config.json`）。

| 键 | 默认 | 说明 |
|---|---|---|
| `web_send_verify` | `true` | 是否启用发送前后校验 |
| `verify_diff_threshold` | `0.01` | 输入框像素差阈值（比例） |
| `verify_retry` | `1` | 粘贴失败后的重试次数 |
| `web_paste_menu_dx` | `39` | 右键菜单「粘贴」相对输入框中心的 x 偏移 |
| `web_paste_menu_dy` | `-305` | 右键菜单「粘贴」相对输入框中心的 y 偏移 |
| `web_send_button_offset` | `44` | 发送按钮相对输入框右缘的 x 偏移 |

平台区域：`platforms.<name>.window.regions.input_box`。当前校准为 `x=585, y=748, w=740, h=50`（点击点约 `y=650`）。

## 校准步骤

1. 打开网页对话，保持窗口最大化、网页 UI 与目标网页在**两个独立窗口**。
2. 截图：`GET /api/mobile/screenshot?hwnd=<hwnd>`（本机回环无需令牌），确认输入框和发送按钮位置。
3. 右键输入框，确认出现「粘贴」编辑菜单；按实际位置调整 `web_paste_menu_dx/dy`。
4. 用 `/api/mobile/send` 发一条测试消息，确认输入框出现文字、聊天里出现消息。
5. 布局变化后先跑 `python scripts/check.py`，再重复第 2–4 步。

## 未读滚动

未读会话不在可视列表时，由左侧「消息」图标的全局角标触发 `unread_poller._scroll_scan`：

- 角标由 `chat_button` 区域检测；该区域必须完整覆盖「消息」图标，否则 `nav_badge=false`，滚动永远不会触发。
- 当前校准（基准 1453x865）：`chat_button x=35, y=350, w=75, h=80`；`contact_list` 高度补到 `h=655`，覆盖完整列表。
- `nav_badge=true` 时先向上滚到顶，再向下扫描；滚轮走 Interception，已用独立脚本验证可滚动。
- 调试：`POST /api/platform-debug/poll-scan`（不触发自动回复，临时允许在停止状态滚动）。

## 日志与失败语义

- 日志：`python scripts/tail_log.py app --tail 200 --grep "网页发送|ERROR|WARN"`。
- 校验失败只记录错误并返回 `False`，不点击发送；不会静默误报成功。