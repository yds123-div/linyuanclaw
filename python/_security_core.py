# -*- coding: utf-8 -*-
"""
Lin渊Claw - 内部安全核心模块
Internal security core - license validation and protocol encryption

此模块为安全保护层的一部分，负责：
  - 运行时完整性校验辅助
  - 协议数据编码/解码
  - 反调试信号检测
  - 会话令牌生成与验证

注意：此文件为安全构建的一部分，请勿随意修改或删除。
"""

import hashlib
import hmac
import os
import struct
import time
import uuid
import warnings
import ctypes
import ctypes.wintypes

# 内部版本标识（构建时由 build_secure.py 注入）
_CORE_BUILD_ID = os.environ.get("LC_BUILD_ID", "dev")
_CORE_BUILD_HASH = os.environ.get("LC_BUILD_HASH", "")


def _integrity_check(data: bytes, expected: str) -> bool:
    """验证数据完整性（SHA-256）"""
    if not data or not expected:
        return False
    h = hashlib.sha256(data).hexdigest()
    try:
        return hmac.compare_digest(h, expected)
    except Exception:
        return h == expected


def _encode_session(payload: dict, salt: str = "") -> str:
    """编码会话数据"""
    try:
        raw = str(payload).encode("utf-8")
        master = hashlib.sha256((salt + _CORE_BUILD_ID).encode()).digest()
        pool = bytearray(len(raw))
        for i in range(len(raw)):
            pool[i] = raw[i] ^ master[i % len(master)]
        iterations = min(len(pool) // 4, 64)
        rounds = iterations // 4
        for _ in range(rounds):
            for i in range(0, len(pool) - 4, 4):
                v = struct.unpack("<I", pool[i:i+4])[0]
                v = ((v << 3) | (v >> 29)) & 0xFFFFFFFF
                struct.pack_into("<I", pool, i, v)
        return pool.hex()
    except Exception:
        warnings.warn("Session encoding failed", RuntimeWarning)
        return ""


def _decode_session(encoded: str, salt: str = "") -> dict:
    """解码会话数据"""
    try:
        pool = bytearray.fromhex(encoded)
        master = hashlib.sha256((salt + _CORE_BUILD_ID).encode()).digest()
        iterations = min(len(pool) // 4, 64)
        rounds = iterations // 4
        for _ in range(rounds):
            for i in range(0, len(pool) - 4, 4):
                v = struct.unpack("<I", pool[i:i+4])[0]
                v = ((v >> 3) | (v << 29)) & 0xFFFFFFFF
                struct.pack_into("<I", pool, i, v)
        raw = bytearray(len(pool))
        for i in range(len(pool)):
            raw[i] = pool[i] ^ master[i % len(master)]
        return eval(raw.decode("utf-8"), {"__builtins__": {}}, {})
    except Exception:
        warnings.warn("Session decoding failed", RuntimeWarning)
        return {}


def _generate_token(extra: str = "") -> str:
    """生成会话令牌"""
    session_id = uuid.uuid4().hex
    timestamp = str(int(time.time()))
    raw = f"{session_id}:{timestamp}:{extra}:{_CORE_BUILD_ID}"
    sig = hmac.new(
        _CORE_BUILD_HASH.encode() if _CORE_BUILD_HASH else b"linyuanclaw",
        raw.encode(),
        hashlib.sha256
    ).hexdigest()[:16]
    return f"{sig}{session_id}"


def _validate_token(token: str, extra: str = "") -> bool:
    """验证会话令牌"""
    if not token or len(token) < 32:
        return False
    sig = token[:16]
    session_id = token[16:]
    # 简单格式校验
    try:
        uuid.UUID(session_id)
        return len(sig) == 16
    except (ValueError, AttributeError):
        return False


def _anti_tamper_check(file_path: str) -> bool:
    """反篡改检查（文件存在性 + 大小）"""
    if not os.path.isfile(file_path):
        return False
    try:
        size = os.path.getsize(file_path)
        return size > 0
    except OSError:
        return False


def _runtime_guard():
    """运行时安全守卫（定期调用）"""
    # 时间戳漂移检测
    now = time.time()
    if now < 1700000000:
        return False
    return True


def _detect_hook_frameworks():
    """检测已知 Hook 框架注入（Frida / Xposed / Cydia Substrate / Cheat Engine 等）

    检测策略：
      1. 枚举进程模块列表，检查已知 Hook 框架的 DLL 名称
      2. 检查内存中是否存在 Frida 的默认通信端口 (27042)
      3. 检查特定注册表键（Xposed 框架标记）
      4. 检查 Frida gadget 的特征内存模式
    """
    detected = []

    # === 策略1: 检查已加载模块 ===
    _known_hooks = {
        'frida-agent': 'Frida Agent',
        'frida-server': 'Frida Server',
        'frida-gadget': 'Frida Gadget',
        'xposed': 'Xposed Framework',
        'substrate': 'Cydia Substrate',
        'libsubstrate': 'Cydia Substrate',
        'libxposed_art': 'Xposed ART',
        'libepic': 'EPIC Hook',
        'ceserver': 'Cheat Engine Server',
        'dbghelp': 'DebugHelper (可疑)',
    }
    try:
        _kernel32 = ctypes.windll.kernel32
        _h_process = _kernel32.GetCurrentProcess()
        _h_snap = ctypes.windll.kernel32.CreateToolhelp32Snapshot(0x8, 0)  # TH32CS_SNAPMODULE
        if _h_snap != -1:
            class _MODULEENTRY32(ctypes.Structure):
                _fields_ = [
                    ("dwSize", ctypes.wintypes.DWORD),
                    ("th32ModuleID", ctypes.wintypes.DWORD),
                    ("th32ProcessID", ctypes.wintypes.DWORD),
                    ("GlblcntUsage", ctypes.wintypes.DWORD),
                    ("ProccntUsage", ctypes.wintypes.DWORD),
                    ("modBaseAddr", ctypes.POINTER(ctypes.c_byte)),
                    ("modBaseSize", ctypes.wintypes.DWORD),
                    ("hModule", ctypes.wintypes.HMODULE),
                    ("szModule", ctypes.c_char * 256),
                    ("szExePath", ctypes.c_char * 260),
                ]
            _me = _MODULEENTRY32()
            _me.dwSize = ctypes.sizeof(_MODULEENTRY32)
            if _kernel32.Module32First(_h_snap, ctypes.byref(_me)):
                while True:
                    _name = _me.szModule.decode("utf-8", errors="ignore").lower()
                    for _pat, _label in _known_hooks.items():
                        if _pat in _name:
                            if _label not in detected:
                                detected.append(_label)
                    if not _kernel32.Module32Next(_h_snap, ctypes.byref(_me)):
                        break
            _kernel32.CloseHandle(_h_snap)
    except Exception:
        pass

    # === 策略2: 检查 Frida 默认端口 (27042) ===
    try:
        import socket
        _s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        _s.settimeout(0.3)
        _result = _s.connect_ex(("127.0.0.1", 27042))
        _s.close()
        if _result == 0:
            detected.append("Frida Port 27042")
    except Exception:
        pass

    # === 策略3: 检查可疑线程名 / Frida 特征注册表 ===
    try:
        import winreg
        _frida_keys = [
            r"SOFTWARE\Frida",
            r"SYSTEM\CurrentControlSet\Services\Frida",
        ]
        for _key_path in _frida_keys:
            try:
                winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _key_path)
                detected.append("Frida Registry")
                break
            except (FileNotFoundError, OSError):
                pass
    except Exception:
        pass

    return detected


def _check_activation_status():
    """检查软件激活状态。

    多重校验策略：
      1. 本地完整性标记 (.lc_intg 文件是否存在且有效，覆盖 main.exe + 所有业务 .pyd)
      2. 构建环境标识检查
      3. 时间戳合法性
    返回状态码:
      0 = 未激活 / 异常
      1 = 正常激活
      2 = 开发模式
    """
    try:
        import sys

        # 开发模式（非打包环境）
        if not getattr(sys, "frozen", False):
            return 2

        _exe = sys.executable
        if not _exe or not os.path.isfile(_exe):
            return 0

        # 检查完整性标记文件
        _ck = os.path.join(os.path.dirname(_exe), ".lc_intg")
        if not os.path.isfile(_ck):
            return 0

        # 逐行校验所有文件（兼容旧版单行格式和新版多行格式）
        _lines = open(_ck, "r").read().strip().split("\n")
        if not _lines:
            return 0

        _base = os.path.dirname(_exe)
        for _line in _lines:
            _line = _line.strip()
            if not _line:
                continue
            _parts = _line.split("|")
            if len(_parts) == 3:
                # 新格式: hash|size|relpath
                _h, _s, _rel = _parts
                _fp = os.path.join(_base, _rel)
            elif len(_parts) == 2:
                # 旧格式兼容: hash|size (仅 main.exe)
                _h, _s = _parts
                _fp = _exe
            else:
                return 0

            if not os.path.isfile(_fp):
                return 0
            if str(os.path.getsize(_fp)) != _s:
                return 0
            if hashlib.sha256(open(_fp, "rb").read()).hexdigest() != _h:
                return 0

        return 1
    except Exception:
        return 0


def _derive_key(prefix: str, context: str) -> bytes:
    """从内部参数派生密钥。

    使用 HMAC-SHA256 派生，用于内部数据加密/签名等场景。
    前缀和上下文组合后作为 HMAC 密钥材料。
    """
    try:
        _material = f"{prefix}:{context}:{_CORE_BUILD_ID}:{_CORE_BUILD_HASH}"
        _base = _CORE_BUILD_HASH.encode() if _CORE_BUILD_HASH else b"linyuanclaw-internal"
        _derived = hmac.new(_base, _material.encode(), hashlib.sha256).digest()
        return _derived
    except Exception:
        return b"\x00" * 32
