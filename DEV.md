# 开发模式指南

> 面向从源码运行（`start_dev.bat`）的开发者。安装包用户不需要看这份。
> 构建/打包见 [BUILD.md](BUILD.md)。

## 快速开始

```bat
:: 1. 自检（Python/venv/依赖/驱动/TSF/窗口/日志）
python scripts\dev_doctor.py --check

:: 2. 检查（ruff / pytest / compileall / 前端语法，自动用 venv）
python scripts\check.py

:: 3. 启动（自动处理 Python 3.13 PATH、等待 :9527 就绪）
python scripts\dev_run.py start
python scripts\dev_run.py status

:: 4. 重启并冒烟（/api/status、/api/traces、/api/config）
python scripts\dev_smoke.py

:: 5. 停止
python scripts\dev_run.py stop

:: 6. 读日志（按 UTF-8，支持过滤）
python scripts\tail_log.py app --tail 200 --grep "ERROR|WARN"

:: 7. 在交互桌面会话运行脚本（需要已登录桌面）
powershell -NoProfile -File scripts\dev_session_run.ps1 -Script <脚本> -LogPath <日志>
```

如果不想用启动器，仍然可以双击 `start_dev.bat`。

只改 `frontend/*` 时刷新窗口即可；改 `python/*` 才需要 `dev_run.py restart`。

## 开发模式与安装包的差异

安装器会帮你做下面这些事，**开发模式不会自动做**：

| 事项 | 开发模式需要做什么 |
|---|---|
| Interception 内核驱动 | 管理员运行 `python\rpa\dist\check-driver.exe install`（自动查找同目录上级的 `install-interception.exe`），**重启**，再 `check-driver.exe check` |
| WindInput 进程 | 手动启动 `windinput\wind_input.exe`（开发模式 Electron 会跳过） |
| WindInput TSF 注册 | `regsvr32 windinput\wind_tsf.dll`（x64）和 `windinput\wind_tsf_x86.dll`（SysWOW64），再调用 `InstallLayoutOrTip`，然后重新登录/重启 |
| 微信窗口适配 | 保持**双栏宽窗口**（逻辑宽 ≥ 600），窄单栏布局会让 `chat_area` 截到空白 |
| 暗色模式 | 关闭 OpenCV 气泡检测，走视觉模型直读截图 |

### 五笔 / TSF

- 五笔逐字输入依赖 WindInput 的 TSF 输入法。
- TSF 注册后，Windows 的 CTF 加载器通常要**重新登录或重启**才会识别。
- 如果日志出现 `切换Lin渊五笔失败` 或 `ActivateLanguageProfile E_FAIL`，先确认：
  - `HKLM\SOFTWARE\Microsoft\CTF\TIP\{99C2EE30-5C57-45A2-9C63-FB54B34FD90A}` 存在
  - `wind_input.exe` 正在运行
- 想先验证发送链路，可把配置里的 `input_mode` 改成 `clipboard`（不依赖输入法）。

### DPI

后端 `python/main.py` 和 `python/rpa/type_helper.py` 都会设置 **Per-Monitor DPI Aware**。
不要移除这两处声明：系统缩放 200% 时，`GetWindowRect` 会返回逻辑坐标，而截图和
Interception 注入使用物理像素，混用会导致截图截错窗口、点击偏移。

### 暗色模式

`python/detection/bubble_verifier.py` 的气泡检测按浅色主题二值化（`gray > 240`）。
微信暗色模式下会检测不到气泡，应设置：

```json
"opencv_bubble_enabled": false
```

此时 `_recognize_current_chat()` 会把原始聊天截图交给视觉模型识别。

## 日志与状态

| 内容 | 位置/命令 |
|---|---|
| 后端日志 | `python/logs/app.log` |
| 输入子进程日志 | `python/logs/type_helper.log` |
| 日志读取（UTF-8） | `python scripts/tail_log.py app --tail 200 [--grep ...]` |
| 交互桌面会话运行 | `scripts/dev_session_run.ps1 -Script <脚本> -LogPath <日志>` |
| 状态面板 | `python scripts/dev_status.py` |
| 等待下一次消息流程 | `python scripts/dev_status.py --watch-flow` |
| 开发启动器日志 | `%TEMP%\linyuan_dev.log` |

## 授权与 Pro（仅源码运行）

源码运行且没有配置授权服务器时，`frontend/auth_client.js` 会：

- 跳过登录层
- 本地写入 `feature_tier: "premium"`，用于调试 Pro 功能

这是**本地开发绕过，不是真实授权**。打包版（frozen）仍由授权服务器决定等级。
如果要连真实授权服务：

```bat
set LYCLAW_AUTH_SERVER=https://your-server.example.com
set LYCLAW_HMAC_SECRET=...
```

## 常见失败签名

| 日志/现象 | 原因 | 处理 |
|---|---|---|
| `Interception 鼠标驱动不可用` | 装成了同名 `interception` 包，或驱动未挂载 | `requirements.txt` 用 `interception-python==1.13.6`；装完驱动重启；跑 `dev_doctor.py` |
| `激活窗口异常: name 'SW_SHOW' is not defined` | 旧代码 | 更新 `python/utils/window_helper.py` |
| `OpenCV 未检测到任何气泡` | 暗色模式，或窗口是窄单栏布局 | `opencv_bubble_enabled=false`；把微信拉宽 |
| `红点检测完成: 发现 0 个` 但有未读 | 消息已被读掉/聊天是打开状态；服务号/公众号小点按设计忽略 | 切到别的会话再让联系人发；保持双栏 |
| `刷屏检测触发 ... 冷却 120s` | 120 秒内同一内容重复 5 次 | 换不同内容或等冷却 |
| `切换Lin渊五笔失败` | TSF 未注册/未重新登录 | 注册 TSF + 重新登录；或先用 `clipboard` |
| 接口 503 / `Exceeded concurrency limit` | 同时开着 Electron 和第二个浏览器前端，轮询占满 `limit_concurrency=10` | 关掉一个前端客户端；或开发模式调高 `python/main.py` 的 `limit_concurrency` |

## 检查与测试

```bat
python scripts\check.py
```

`check.py` 会自动使用 `python/venv` 的解释器，依次跑 ruff、compileall、pytest 和前端内联 JS 语法检查。CI 也调用同一个脚本。

只想跑单项时：

```bat
python scripts\check_frontend.py
python -m pytest -q
python -m ruff check --select E9,F63,F7,F82 python scripts tests
```

CI（`.github/workflows/ci.yml`）在 `windows-latest` 上跑同样的检查。