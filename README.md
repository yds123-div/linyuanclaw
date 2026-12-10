# Lin渊Claw 智能助手 v2

> Windows 桌面聊天软件的 AI 自动回复助手 —— RPA + AI 视觉识别 + 五笔输入法打字
>
> 注：文中 **WX** 指某款 Windows 桌面聊天软件，此处不点名。

> **用途与边界**
>
> 本项目面向**单机、单账号的个人自用**场景，目的是减少重复的手工回复，不做对外服务、不代运营。
> 自动化操作很可能违反你所操作软件的服务条款，**是否使用、在哪个账号上使用、如何使用，
> 由使用者自行判断并承担全部后果**。本项目不针对任何平台的风控机制做专门规避，
> 也不对因使用本工具导致的账号限制或封禁承担责任。

---

## 这是什么

一个跑在 Windows 上的桌面自动化工具。它截屏识别聊天窗口里的新消息，交给 AI 生成回复，再用驱动层模拟的键盘输入把回复"打"进输入框——整个过程不注入、不修改聊天软件本身，纯外部 RPA。

**技术路线**：Electron 做界面 → Python 后端做识别与 AI → Interception 驱动做键鼠注入 → 内置五笔输入法做中文上屏。

---

## 功能范围

这个工具做三件事：**看屏幕认出有新消息 → 调模型生成回复 → 把回复输入到输入框**。具体实现：

- **消息检测**：HSV 阈值找未读红点；监控窗口句柄数变化；OpenCV 模板匹配校验气泡位置；RapidOCR 识别气泡内文字
- **回复生成**：任意 OpenAI 兼容接口的视觉模型或对话模型，Base URL + API Key + 模型名自行配置
- **恋爱军师提示词**：启用「恋爱军师」模式后，回复时加载内置提示词（硬聊判定 + 候选评分），并可选接入「恋爱话术88」候选话术作为参考素材
- **文本输入**：通过 Interception 驱动发送键鼠事件，或写剪贴板后 Ctrl+V；中文可用内置五笔86码表逐字输入
- **运行控制**：回复概率、每小时 / 每天上限、冷却时间、免打扰时段、按联系人的上下文记忆

界面与全部配置项见 `frontend/index.html` 和下面「配置说明」一节。

---

## 工作原理

```
┌─────────────────────────────────────────────┐
│  Electron 主进程 (main.js)                   │
│  · 窗口管理 · 拉起后端 · 进程守护              │
└───────────────┬─────────────────────────────┘
                │ HTTP 127.0.0.1:9527
┌───────────────▼─────────────────────────────┐
│  Python 后端 (FastAPI)                       │
│  ┌─────────────┐  ┌──────────────┐          │
│  │ detection   │  │ ai           │          │
│  │ 红点/气泡/OCR│→ │ 视觉识别/生成 │          │
│  └─────────────┘  └──────┬───────┘          │
│  ┌──────────────────────▼────────┐          │
│  │ rpa (executor)                 │          │
│  │ 窗口操作 / 编码查询 / 调度       │          │
│  └──────────────┬────────────────┘          │
└─────────────────┼───────────────────────────┘
                  │ stdin/stdout JSON
┌─────────────────▼───────────────────────────┐
│  type_helper 子进程                          │
│  · 五笔编码查询 (WindInput RPC)              │
│  · 键鼠注入 (Interception 驱动)              │
│  · 剪贴板粘贴                                │
└─────────────────┬───────────────────────────┘
                  │ 内核驱动
              ┌───▼───────────────────────────┐
              │  Windows 输入子系统            │
              └───────────────────────────────┘
```

后端和 `type_helper` 是**两个进程**：主后端负责识别和 AI，`type_helper` 专职键鼠注入。这样打字卡死不会拖垮整个后端。

---

## 环境要求

| 组件 | 版本 | 说明 |
|---|---|---|
| Windows | 10 / 11，64 位 | 仅 x64 |
| Python | **3.13.x** | 仓库有 `cp313` 编译的 `.pyd` |
| Node.js | 20 以上 | Electron 38 要求 |
| Visual Studio Build Tools | 2019 / 2022 | 仅编译 `.pyd` 时需要 |
| 管理员权限 | 装驱动时需要 | 一次性 |

---

## 安装使用（普通用户）

1. 下载 `Lin渊Claw 智能助手 Setup.exe`
2. 运行安装程序（建议管理员身份，装输入法码表需要写权限）
3. 安装过程会自动装 Interception 驱动，**装完需要重启**
4. 首次启动到「设置」里填 AI 的 Base URL、API Key、模型名
5. 开始使用

---

## 从源码构建（开发者）

**最快路径**：装好 Python 3.13 和 Node.js 20+，双击 `start_dev.bat`，它会自动建 venv、装依赖、启动。

> 开发模式的前置条件、五笔/TSF、暗色模式、DPI/窗口适配和常见失败签名见 **[DEV.md](DEV.md)**。
> 建议先跑 `python scripts\dev_doctor.py --check` 自检。

**打安装包**：双击 `build_all.bat`，三步走完后产物在 `electron\dist\`。

> ⚠️ 打字功能依赖 Interception 内核驱动，需要手动装一次并重启：
> ```bat
> cd python\rpa
> install-interception.exe /install
> ```

完整步骤、依赖版本、常见报错处理见 **[BUILD.md](BUILD.md)**。

---

## 配置说明

配置文件在 `%APPDATA%\LinYuanClaw\config\config.json`，也可以在界面「设置」里改。

填模型时只要满足下面三点，任何厂商、任何模型都能用：

- **Base URL** 填 OpenAI 兼容地址。写成 `https://你的服务商/v1` 或完整的 `https://你的服务商/v1/chat/completions` 都可以，程序发现缺 `/chat/completions` 会自动补上
- **视觉模型**必须支持图片输入（多模态）。纯文本模型只能填在「对话模型」里
- **模型名**照服务商给的原文填，不要改写

本项目不绑定、不推荐任何模型厂商，选哪家完全由你自己决定。

主要分组：

| 分组 | 内容 |
|---|---|
| 模型 | 视觉 / 对话 / 多模态三套 provider、base_url、api_key、model |
| 回复 | 系统提示词、温度、回复语言、长度上限、回复概率 |
| 频率 | 每小时上限、每天上限、冷却、夜间免打扰时间段 |
| 输入 | 输入模式、混合阈值、打字速度、错字率 |
| 记忆 | 开关、上下文条数、存储上限 |
| 群聊 | 开关、策略、回复率、白名单 |
| 违禁词 | 开关、词表、匹配模式、替换方式 |
| 人工接管 | 开关、关键词、情绪分析、提示音、冷却 |
| 话术库 | 开关、参考条数（默认 3）、超时、群聊开关、缓存时长 |
| 窗口 | 平台区域、DPI 缩放、窗口类名/标题 |

### 恋爱话术库 + 恋爱军师提示词（可选）

按对方最新消息，从「恋爱话术88」会员接口检索候选话术，默认取 3 组（其中 1 组来自「AI智聊导师」）。候选只作参考素材，不再原话发送；最终回复由生成模型按恋爱军师提示词逐条评分后取舍。候选里和自己最近说过的话重复、凭空引入的词、以及打压/服从性测试/索要钱财等操控红线会自动丢弃。

在「聊天模式」里启用「恋爱军师」模式（或编辑任意模式并勾选「恋爱军师技能」）后，每次回复会加载内置提示词 `python/ai/prompts/mentor_skill_core.md`：先判断对方最后一句在说什么，再对候选话术按话题、意图、语气、上下文四项评分；6–8 分才采用，0–5 分改用陈述句或收线。技能只对私聊生效，群聊不生效；启用技能的模式会强制走文本生成，不使用全模态统一调用。

1. 复制 `config/script_lookup.example.json` 为 `config/script_lookup.json`，填入账号密码。打包版放在 `%APPDATA%\LinYuanClaw\config\script_lookup.json`。该文件已被 `.gitignore` 忽略，不会入库
2. 在 `config.json` 中设置 `"script_lookup_enabled": true`
3. 默认只对私聊生效；需要群聊参考时把 `"script_lookup_apply_group"` 设为 `true`

接口超时或异常时会自动跳过，不影响正常自动回复。

---

## 手机遥控（可选）

同一 WiFi 下，可以用手机浏览器查看运行状态、启停自动回复、人工接管和代发消息。

**开启步骤**

1. 电脑端打开「设置 → 手机遥控 → 打开手机遥控设置」
2. 打开「局域网访问」，按提示重启程序
3. 重启后页面会显示 `http://电脑IP:9527/mobile.html` 和 6 位配对码
4. 手机连接同一 WiFi，用浏览器打开地址，输入配对码
5. 浏览器菜单「添加到主屏幕」可创建快捷方式

**手机端可以做什么**

- 查看运行状态、今日收到/已回复/待回复、AI 是否就绪
- 按微信窗口单独启停、切换当前窗口
- 查看待接管/转人工记录和最近会话
- 按需抓一张电脑当前窗口截图
- 输入文字代发（走电脑上的打字管道，发送前校验当前会话）
- 手动触发一次“检查新消息”
- 修改常用配置：提示词、频率、群聊策略、违禁词开关等；模型 Key、窗口区域、DPI 等危险项只能在电脑改

**前提与限制**

- 电脑必须保持解锁、程序保持运行；锁屏或睡眠期间自动回复会停摆
- 仅限同一局域网，不做内网穿透
- 页面使用 HTTP 明文传输，只在自己的 WiFi 下开启；Windows 防火墙需要允许专用网络访问
- 手机页面完全关闭后收不到后台推送；HTTP 下 Android 浏览器通常也不提供系统通知，页面打开时有横幅和提示音
- 手机端只用配对码接入，不复用激活码授权；如需对外分发请自行补授权校验
- 打包版默认开机自启，可在配置中设 `auto_launch: false` 关闭；后端异常退出会自动拉起（最多连续 5 次）

---

## MCP 适配层（可选）

同机运行的 AI 客户端（Claude Code 等）可以通过 MCP 驱动本项目：扫描未读、读取当前会话、由客户端生成回复、评审后真实发送。回复由客户端生成，项目内置模型不参与主链路。

- 默认只开放读取与编排；危险操作（退出/删记忆/改配置）需要 `LINYUANCLAW_MCP_ADMIN=1` 显式解锁
- 发送默认执行会话核对、黑名单、违禁词、转人工检查
- 不监听公网，不做远程托管

使用说明见 [docs/mcp-server.md](docs/mcp-server.md)，设计稿见 [docs/mcp-server-design.md](docs/mcp-server-design.md)。

安装适配层依赖：

```bash
python/venv/Scripts/python.exe -m pip install -r requirements-mcp.txt
claude mcp add linyuanclaw -- "D:\project\linyuanclaw\python\venv\Scripts\python.exe" "D:\project\linyuanclaw\mcp_server.py"
```

---

## 目录结构

```
linyuanclaw/
├── start_dev.bat             开发模式启动（自动装依赖）
├── build_all.bat             一键打包
├── DEV.md                    开发模式指南（前置条件/排障）
├── AGENTS.md                 agent 导航指针
├── BUILD.md                  构建文档
├── scripts/                  开发自检 / 启动 / 状态脚本
├── tests/                    pytest 回归测试
├── TRADEMARK.md              商标与品牌使用说明
├── NOTICES                   第三方组件许可
├── config/                   默认配置
│   ├── config.json
│   ├── keyboard_layout.json
│   └── message_icon_template.png
├── data/                     运行时数据模板
├── electron/                 Electron 主进程
│   ├── main-loader.js        入口
│   ├── main.js               主进程逻辑
│   ├── preload.js
│   ├── installer.nsh         NSIS 安装脚本（含驱动安装）
│   ├── uninstaller.nsh
│   ├── assets/               图标（中性占位图，可替换）
│   └── package.json          electron-builder 配置
├── frontend/                 界面
│   ├── index.html            桌面端单页应用
│   ├── mobile.html           手机遥控页面
│   ├── pair.html             手机配对/设备管理页（仅本机）
│   ├── manifest.webmanifest  手机页 PWA 清单
│   ├── sw.js                 手机页 Service Worker
│   ├── assets/               图标（含手机页图标）
│   ├── i18n_strings.js       四语言文案
│   └── auth_client.js        授权客户端
├── python/                   Python 后端
│   ├── main.py               FastAPI 入口（:9527）
│   ├── build_secure.py       Cython + PyInstaller 构建脚本
│   ├── requirements.txt      运行时依赖
│   ├── requirements-build.txt 构建期依赖
│   ├── api/                  路由（core / platform / preview / features / report / memory / mobile）
│   ├── ai/                   视觉分析、回复生成、记忆、模式、人工接管（含 prompts/mentor_skill_core.md）
│   ├── detection/            红点、气泡、消息监控、限流、调试录制
│   ├── rpa/                  键鼠执行、五笔编码、WindInput RPC、驱动检测
│   ├── core/                 应用初始化、安全、加密
│   └── utils/                窗口操作
└── windinput/                第三方输入法（WindInput, MIT）
    ├── wind_input.exe
    ├── wind_tsf.dll / wind_tsf_x86.dll
    ├── data/                 码表、词库、主题、简繁转换
    └── THIRD_PARTY_NOTICES.txt
```

---

## 技术栈

| 层 | 用的什么 |
|---|---|
| 界面 | Electron 38 + 原生 JS 单页应用，无前端框架 |
| 后端 | Python 3.13 + FastAPI + Uvicorn |
| 视觉 | OpenCV（红点/气泡检测）、RapidOCR + ONNX Runtime（文字识别） |
| 输入 | Interception 内核驱动 + WindInput TSF 输入法 |
| 存储 | JSON 文件（无数据库） |
| 打包 | Cython（.py→.pyd）+ PyInstaller + electron-builder / NSIS |

---

## 常见问题

**Q：这样做符合所操作软件的服务条款吗？**
不一定。自动化操作通常会被平台条款限制，可能导致账号被限制或封禁。本项目**不针对任何平台的风控机制做专门规避**，是否使用、在哪个账号上使用、如何使用，由使用者自行判断并承担全部后果。

**Q：支持 macOS / Linux 吗？**
不支持。依赖 Windows 内核驱动和 TSF 输入法框架。

**Q：需要一直开着电脑吗？**
需要。它是本地 RPA，不是云端服务。

**Q：AI 的 Key 会传到哪？**
只在你配置的 Base URL 和你填的模型服务商之间传输，不经过本项目任何服务器。

---

## 商标与图标

代码采用 **AGPL-3.0** 许可，但 **该许可只授权代码，不授权名称和图标**。

- **「Lin渊Claw」名称与图标为作者所有**，未经许可不得在衍生作品或商业产品中使用
- 本仓库**不含作者的品牌图标**：`electron/assets/` 里的图标是中性占位图
- 二次分发请换成你自己的产品名称和图标

完整条款见 **[TRADEMARK.md](TRADEMARK.md)**。

---

## 免责声明

本项目仅供技术学习与个人研究使用。使用者需自行确保其使用方式符合当地法律法规及所操作软件的服务条款。因使用本项目产生的一切后果由使用者自行承担。

---

## 开源许可

本项目采用 **[GNU Affero General Public License v3.0](LICENSE)（AGPL-3.0）**。

这意味着：

- ✅ 可以自由使用、修改、分发
- ✅ 可以商用
- ⚠️ **修改后分发必须同样以 AGPL-3.0 开源**
- ⚠️ **即使只通过网络提供服务，也必须向使用者提供完整源码**

也就是说，任何人基于本项目做出的衍生作品，都不能闭源。

### 第三方组件

- 五笔86码表：基于 [cof86](https://github.com/limaofu/cof86)（MIT）
- 码表格式：参考 [wubi-lex](https://github.com/aardio/wubi-lex)（MIT）
- 输入法：基于 [WindInput](https://github.com/huanfeng/WindInput)（MIT）
- 键盘驱动：基于 [oblitum/Interception](https://github.com/oblitum/Interception)

这些第三方组件各自保留原许可，与 AGPL-3.0 兼容。完整清单见 [NOTICES](NOTICES)。