# -*- mode: python ; coding: utf-8 -*-
"""
LinYuanClaw v1.0.0 - PyInstaller 打包配置
策略: 全量打包 — 所有依赖包的子模块、数据文件、C 扩展全部包含
用法: pyinstaller main.spec
输出: dist/main.exe
"""
import os
import sys
from PyInstaller.utils.hooks import collect_all, collect_submodules

# 注意: PyInstaller 6.x 已移除字节码加密功能 (PyInstaller #6999)
# 项目已通过 Cython(.pyd) 编译为机器码提供保护，无需此层加密
block_cipher = None

# 项目根目录（spec 文件所在位置）
SPEC_DIR = SPECPATH
PYTHON_DIR = SPEC_DIR  # python 目录就是 spec 所在目录

# ====== RapidOCR 模型文件路径 ======
# chat_recognizer.py 用 RapidOCR 识别聊天窗口顶部名称栏（联系人/群名）
# 必须将 .onnx 模型和配置一起打包，否则打包后 OCR 会报 FileExistsError
import rapidocr_onnxruntime
_rapidocr_dir = os.path.dirname(rapidocr_onnxruntime.__file__)

# ====== 全量打包: 对所有第三方依赖收集全部子模块 + 数据 + 二进制 ======
# 这样 PyInstaller 不会漏掉任何动态加载的模块
_full_collect_packages = [
    # Web 框架
    'httpx', 'httpcore', 'h11', 'anyio', 'sniffio', 'certifi', 'idna',
    'uvicorn', 'fastapi', 'pydantic', 'starlette', 'sse_starlette',
    # AI / 图像 / OCR
    'cv2', 'numpy', 'PIL', 'Pillow',
    'rapidocr_onnxruntime', 'onnxruntime',
    'pyclipper', 'cnstd', 'cnocr',
    # 文档处理
    'PyPDF2', 'docx', 'python_docx', 'jieba',
    # 输入模拟
    'pyclick', 'interception',
    # 数据库 / 认证
    'sqlalchemy', 'jwt', 'PyJWT',
    # HTTP / 网络
    'urllib3', 'requests', 'charset_normalizer',
    # 依赖链 (确保间接依赖也全量打包)
    'annotated_types', 'typing_extensions', 'typing_inspect',
    'mypy_extensions', 'click', 'toml', 'filelock',
    'packaging', 'markupsafe', 'jinja2',
    # 加密（前端 JS AES-256-GCM 加密/解密）
    'cryptography', 'cffi',
]

datas = [
    # 前端静态文件（FastAPI 挂载用）
    (os.path.join(PYTHON_DIR, '..', 'frontend'), 'frontend'),
    # 恋爱军师技能资料（运行时按需读取）
    (os.path.join(PYTHON_DIR, '..', 'skills', 'goutoujunshi'), 'skills/goutoujunshi'),
    # 配置文件模板
    (os.path.join(PYTHON_DIR, '..', 'config', 'config.json'), 'config'),
    # 五笔码表（RPA 输入用）
    (os.path.join(PYTHON_DIR, 'rpa', 'wubi86.json'), 'rpa'),
    # RapidOCR ONNX 模型文件（名称栏 OCR 识别必需）
    (os.path.join(_rapidocr_dir, 'models'), 'rapidocr_onnxruntime/models'),
    (os.path.join(_rapidocr_dir, 'config.yaml'), 'rapidocr_onnxruntime'),
    # ch_ppocr 子目录名因版本不同可能带 v2/v3 前缀，动态检测
    *(lambda d: [(os.path.join(d, e), 'rapidocr_onnxruntime/' + e)
                for e in os.listdir(d)
                if os.path.isdir(os.path.join(d, e)) and 'ppocr' in e.lower()])(os.path.dirname(rapidocr_onnxruntime.__file__)),
    # 项目自身模块（确保 .py 源码全部打入包内，作为 datas 打入以便运行时 import）
    (os.path.join(PYTHON_DIR, 'core'), 'core'),
    (os.path.join(PYTHON_DIR, 'detection'), 'detection'),
    (os.path.join(PYTHON_DIR, 'ai'), 'ai'),
    (os.path.join(PYTHON_DIR, 'api'), 'api'),
    (os.path.join(PYTHON_DIR, 'rpa'), 'rpa'),
    (os.path.join(PYTHON_DIR, 'utils'), 'utils'),
    (os.path.join(PYTHON_DIR, 'ocr'), 'ocr'),
    (os.path.join(PYTHON_DIR, 'auth.py'), '.'),
    (os.path.join(PYTHON_DIR, 'auth_proxy.py'), '.'),
    (os.path.join(PYTHON_DIR, 'business_api.py'), '.'),
    (os.path.join(PYTHON_DIR, 'config_manager.py'), '.'),
]

# 全量收集所有第三方包的数据文件和二进制
binaries = []
for pkg in _full_collect_packages:
    try:
        d, b, _ = collect_all(pkg)
        datas.extend(d)
        binaries.extend(b)
    except Exception:
        pass  # 某些包可能不完整，跳过即可

# Interception 驱动 DLL（RPA 键鼠模拟核心）
binaries.append(
    (os.path.join(PYTHON_DIR, 'rpa', 'interception.dll'), '.')
)

# ====== 隐式导入: 项目自身模块 + 标准库 + 全量子模块 ======
hiddenimports = []

# 收集所有第三方包的全部子模块（防止动态 import 漏装）
for pkg in _full_collect_packages:
    try:
        hiddenimports.extend(collect_submodules(pkg))
    except Exception:
        pass

# 标准库（PyInstaller 常漏）
hiddenimports.extend([
    'winsound',       # human_transfer.py 提示音
    'argparse', 'base64', 'csv', 'queue', 'socket',
    'struct', 'tempfile', 'urllib', 'urllib.request', 'urllib.error',
    'setuptools',
    # 项目自身模块
    'core', 'core.globals', 'core.app_helpers',
    'core.security', 'core.app_init', 'core.crypto_helper',
    'core.chat_recognizer', 'core.chat_replier',
    'api', 'api.routes_core', 'api.routes_memory', 'api.routes_features', 'api.routes_report',
    'api.auth_middleware',
    'ai', 'ai.vision_analyzer', 'ai.reply_generator', 'ai.chat_memory',
    'ai.human_transfer', 'ai.chat_modes', 'ai.knowledge_base',
    'ai.script_lookup', 'ai.skill_loader', 'ai.token_stats_storage',
    'detection', 'detection.message_monitor', 'detection.red_dot_detector',
    'detection.rate_limiter', 'detection.bubble_verifier',
    'detection.debug_recorder',
    'rpa', 'rpa.executor', 'rpa.windinput_rpc',
    'utils', 'utils.window_helper',
    'auth', 'auth_proxy', 'config_manager',
    'ocr', 'ocr.ocr_engine',
    'business_api',
])

# ====== 排除不需要的模块（减小体积）======
excludes = [
    'tkinter', 'matplotlib', 'scipy', 'pandas', 'polars',
    'notebook', 'ipython', 'jupyter',
    'pytest', 'pip',
    'torch', 'torchvision', 'wandb', 'pytorch_lightning',
    'lightning_fabric', 'lightning_utilities', 'torchmetrics',
]

a = Analysis(
    [os.path.join(PYTHON_DIR, 'main.py')],
    pathex=[PYTHON_DIR],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='main',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,           # UPX 压缩（需要安装 UPX）
    console=True,       # 必须用 console 模式，否则 PyInstaller GUI 子系统 exe 被 spawn 时 stdin 重定向会崩溃
    icon=os.path.join(PYTHON_DIR, '..', 'electron', 'assets', 'icon.ico'),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    name='linyuanclaw_backend',
)
