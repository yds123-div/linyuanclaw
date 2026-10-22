# -*- mode: python ; coding: utf-8 -*-
"""
type_helper 独立打包配置 — 全量打包模式
输出: dist/type_helper/type_helper.exe

与 main.spec 分开打包，因为 type_helper 是独立子进程，
不能作为 main.exe 的参数执行（PyInstaller 不支持）。
"""
import os
from PyInstaller.utils.hooks import collect_all, collect_submodules

block_cipher = None
SPEC_DIR = SPECPATH
RPA_DIR = os.path.join(SPEC_DIR, 'rpa')

# ====== 全量打包 type_helper 需要的依赖 ======
_full_collect_packages = [
    'interception', 'pyclick',
    'PIL', 'Pillow', 'numpy',
]

# 数据文件：五笔码表 + 候选排序表 + 频率排名表
datas = [
    (os.path.join(RPA_DIR, 'wubi86.json'), 'rpa'),
    (os.path.join(RPA_DIR, 'wubi_candidates.json'), 'rpa'),
    (os.path.join(RPA_DIR, 'char_freq_rank.json'), 'rpa'),
]

# 全量收集二进制
binaries = []
for pkg in _full_collect_packages:
    try:
        d, b, _ = collect_all(pkg)
        datas.extend(d)
        binaries.extend(b)
    except Exception:
        pass

# Interception 驱动 DLL
binaries.append(
    (os.path.join(RPA_DIR, 'interception.dll'), '.')
)

# WindInput RPC 客户端（Cython 编译后的 .pyd 会被自动注入 binaries，
# 但作为双保险也加入 datas 确保子进程能 import）
_windinput_rpc_pyd = os.path.join(RPA_DIR, 'windinput_rpc.cp313-win_amd64.pyd')
if os.path.exists(_windinput_rpc_pyd):
    binaries.append((_windinput_rpc_pyd, 'rpa'))
else:
    # 开发环境只有 .py，作为 fallback
    datas.append((os.path.join(RPA_DIR, 'windinput_rpc.py'), 'rpa'))

# 全量子模块
hiddenimports = []
for pkg in _full_collect_packages:
    try:
        hiddenimports.extend(collect_submodules(pkg))
    except Exception:
        pass

hiddenimports.extend([
    'win32clipboard',
    'win32con',
    'ctypes',  # WindInput RPC 用 ctypes 连接命名管道
    'windinput_rpc',  # WindInput RPC 客户端
])

excludes = [
    'tkinter', 'matplotlib', 'scipy', 'pandas',
    'torch', 'torchvision',
]

a = Analysis(
    [os.path.join(RPA_DIR, 'type_helper.py')],
    pathex=[SPEC_DIR],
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
    name='type_helper',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    name='type_helper',
)
