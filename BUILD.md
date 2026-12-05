# 从源码构建

> 只想用的话不用看这份文档——去 Releases 下载 `Setup.exe` 双击安装就行。
> 这份文档写给想自己编译、想改代码、或者想搞清楚这堆东西怎么组装起来的人。

**一句话版本**：装好 **Python 3.13** 和 **Node.js 20+**，双击 `start_dev.bat` 就能跑；
想打成安装包，再双击 `build_all.bat`。下面是每一步在干什么，以及会踩的坑。

> 开发模式（而非安装包）的运行、五笔/TSF、暗色模式、DPI/窗口适配和常见失败签名
> 见 **[DEV.md](DEV.md)**。开始前建议先跑 `python scripts\dev_doctor.py --check`。

---

## 1. 环境要求

| 组件 | 版本 | 为什么必须是这个版本 |
|---|---|---|
| Windows | 10 / 11，**64 位** | 只支持 x64，用到了 x64 内核驱动 |
| Python | **3.13.x** | 仓库里有 `cp313` ABI 编译的 `.pyd`，3.12 / 3.14 都加载不了 |
| Node.js | **20 以上**（实测 24.19.0 / npm 11.17.0） | Electron 38 要求 |
| Visual Studio Build Tools | 2019 或 2022，勾选「使用 C++ 的桌面开发」 | 构建时 Cython 要把 `.py` 编译成 `.pyd`，需要 MSVC |
| 管理员权限 | 仅安装驱动时需要 | 见第 3 节 |

Electron 实际安装版本 38.8.6（`package.json` 写的是 `^38.0.0-beta.6`），
由 `electron/package-lock.json` 锁定。

---

## 2. 开发模式：最快跑起来

双击根目录的 **`start_dev.bat`**。它会自动：

1. 找 Python 3.13（`..\_tools` 便携版 → `py -3.13` → PATH）
2. 没有 `python\venv` 就创建，然后 `pip install -r python\requirements.txt`
3. 找 Node.js，在 `electron\` 里 `npm install`
4. `npx electron .` 启动

启动后 Electron 会自动拉起 Python 后端，后端监听 `127.0.0.1:9527`。

> 首次运行要装几百 MB 依赖，等几分钟。

---

## 3. ⚠️ 必须手动做的一步：装 Interception 驱动

> **这一步不做，程序能启动、能识别消息、能生成回复，但一个字也打不出去。**

打字功能依赖 [Interception](https://github.com/oblitum/Interception) 内核驱动
（键鼠事件在驱动层模拟，绕开大部分软件检测）。

以**管理员身份**打开命令行：

```bat
cd python\rpa
install-interception.exe /install
```

**装完必须重启电脑。** 重启后验证：

```bat
check-driver.exe check
```

---

## 4. 完整打包：生成 Setup.exe

### 4.1 装构建期依赖

```bat
python -m pip install -r python\requirements-build.txt
```

（`cython` + `pyinstaller`。只在编译时用，运行时不需要。）

### 4.2 一键构建

双击根目录 **`build_all.bat`**，它按顺序做三件事：

| 步骤 | 干什么 | 产物 |
|---|---|---|
| `[1/3]` | Cython 把业务模块编译成 `.pyd`，PyInstaller 打包成独立后端 | `python\dist\linyuanclaw_backend\main.exe` |
| `[2/3]` | PyInstaller 打包驱动检测工具 | `python\rpa\dist\check-driver.exe` |
| `[3/3]` | electron-builder 打成 NSIS 安装程序 | `electron\dist\Lin渊Claw 智能助手 Setup 1.0.0.exe` |

安装包约 **310 MB**，装完占用约 **1 GB**（构成见第 5 节）。

### 4.3 想手动分步

```bat
:: 后端
cd python
python build_secure.py

:: 驱动检测工具
cd rpa
python -m PyInstaller check-driver.spec --noconfirm

:: 安装程序
cd ..\..\electron
npm install
npm run build
```

---

## 4.4 图标

仓库里不带品牌图标。`build_all.bat` 和 `start_dev.bat` 在发现
`electron/assets/icon.ico` 不存在时，会自动跑 `generate_icons.py` 生成一个
中性占位图（深色圆角方块 + 空心框），保证构建不中断。

换成自己的图标：

1. 准备一张 256x256 或更大的正方形 PNG
2. 命名为 `icon_source.png` 放进 `electron/assets/`
3. 运行 `python electron\assets\generate_icons.py`

生成物（`icon.ico`、`icon.png`、`icon_<size>.png`）都在 `.gitignore` 里，不会进仓库。

## 5. 体积是怎么来的

源码只有约 80 MB，装完 1 GB，差额全是运行时和第三方库：

| 组成 | 大小 |
|---|---|
| `resources\python\`（OpenCV 109 MB + onnxruntime 38 MB + numpy 42 MB + jieba 37 MB + OCR 模型 14 MB …） | 576 MB |
| `Lin渊Claw 智能助手.exe`（Electron / Chromium 本体） | 201 MB |
| `resources\windinput\`（第三方输入法 + VC 运行库） | 48 MB |
| Chromium 语言包 / dll / pak | ~110 MB |
| **你自己的代码（`app.asar`）** | **1.7 MB** |

---

## 6. 开源版和发行版的区别

**授权体系没配。** `python/auth_proxy.py` 里的授权服务器地址和 HMAC 密钥
已改为从环境变量读取：

| 环境变量 | 作用 |
|---|---|
| `LYCLAW_AUTH_SERVER` | 授权服务器地址，例如 `https://your-server.example.com` |
| `LYCLAW_HMAC_SECRET` | 响应签名校验密钥 |

不设置的话，登录 / 注册 / 激活 / 心跳这些功能不可用，其余功能正常。

**自动更新没配。** `electron/package.json` 里的 `build.publish.url`
是占位地址 `https://example.com/updates/`，改成你自己的更新服务器即可。

---

## 7. 常见问题

### `pip install interception-python==1.13.6` 失败

项目用的是 **`interception-python`**（提供 `key_down/key_up/beziercurve`）。
PyPI 上另一个同名的 `interception` 是 cffi bindings，API 不兼容，**不要装**。

先确认 Python 是 3.13.x：

```bat
python --version
```

还不行就升级 pip 再试：

```bat
python -m pip install --upgrade pip
python -m pip install interception-python==1.13.6
```

### 程序起来了但打不出字

没装 Interception 驱动，回到第 3 节。

### `build_secure.py` 报 MSVC compiler not found

没装 Visual Studio Build Tools，或装的时候没勾「使用 C++ 的桌面开发」。
没有 MSVC 时 Cython 编译会被跳过，打出来的包没有 `.pyd` 保护，但功能能用。

### `electron-builder` 报找不到 `check-driver.exe`

先单独跑一遍第 2 步：

```bat
cd python\rpa
python -m PyInstaller check-driver.spec --noconfirm
```

### `ModuleNotFoundError: No module named 'xxx'`

八成是没走 venv。`build_all.bat` 和 `start_dev.bat` 都固定用
`python\venv\Scripts\python.exe`，手动敲命令时记得用同一个解释器。

---

## 8. 目录结构

```
linyuanclaw/
├── start_dev.bat             开发模式启动（自动装依赖）
├── build_all.bat             一键打包
├── config/                   默认配置（首次运行复制到用户目录）
├── data/                     运行时数据模板
├── electron/                 Electron 主进程 + 打包配置
│   ├── main-loader.js        入口（package.json 的 main）
│   ├── main.js               主进程逻辑，负责拉起 Python 后端
│   ├── preload.js
│   ├── installer.nsh         NSIS 安装脚本（含驱动安装逻辑）
│   └── package.json          electron-builder 配置
├── frontend/                 界面（index.html + i18n + 授权客户端）
├── python/                   Python 后端
│   ├── main.py               FastAPI 服务入口（端口 9527）
│   ├── build_secure.py       Cython + PyInstaller 构建脚本
│   ├── requirements.txt      运行时依赖
│   ├── requirements-build.txt 构建期依赖
│   ├── api/                  路由
│   ├── ai/                   AI 调用、记忆、回复生成
│   ├── detection/            消息检测（红点 / 气泡 / OCR）
│   ├── rpa/                  键鼠模拟、五笔输入法
│   └── utils/                窗口操作
└── windinput/                第三方输入法（WindInput, MIT, 见 THIRD_PARTY_NOTICES.txt）
```