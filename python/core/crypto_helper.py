# -*- coding: utf-8 -*-
"""
Lin渊Claw - 前端 JS 加密/解密模块（AES-256-GCM）
用途: 打包时将 auth_client.js 加密为 .enc 文件，运行时由后端解密返回给浏览器
密钥: 从 _security_core._derive_key() 派生，Cython 编译后无法提取
"""
import os
import sys
import hashlib
import hmac


# 加密文件头标识（区分加密文件和普通文件）
_ENC_MAGIC = b"LC1\x01"


def _get_encryption_key() -> bytes:
    """派生 AES-256 加密密钥（从 _security_core 内部参数派生）"""
    try:
        from _security_core import _derive_key
        return _derive_key("frontend_js", "aes256_encryption")[:32]
    except ImportError:
        # 开发模式回退
        return hashlib.sha256(b"linyuanclaw-dev-aes-key").digest()


def _get_build_id():
    """获取构建 ID（用于密钥派生）"""
    try:
        from _security_core import _CORE_BUILD_ID
        return _CORE_BUILD_ID
    except ImportError:
        return "dev"


def encrypt_js(plaintext: bytes) -> bytes:
    """AES-256-GCM 加密 JS 内容

    返回格式: magic(4) + nonce(12) + ciphertext + tag(16)
    """
    key = _get_encryption_key()
    nonce = os.urandom(12)

    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        aesgcm = AESGCM(key)
        ct_and_tag = aesgcm.encrypt(nonce, plaintext, None)
        # cryptography 库的 encrypt 返回 ciphertext + tag 拼接
        return _ENC_MAGIC + nonce + ct_and_tag
    except ImportError:
        # 回退到 Python 内置实现（仅用于构建脚本，运行时应有 cryptography）
        return _encrypt_fallback(key, nonce, plaintext)


def _encrypt_fallback(key: bytes, nonce: bytes, plaintext: bytes) -> bytes:
    """AES-256-GCM 纯 Python 回退实现（不依赖第三方库）"""
    # 使用 hashlib 模拟（生产环境不应走这里）
    # 实际会依赖 cryptography 库
    raise RuntimeError(
        "cryptography library required for AES-256-GCM encryption. "
        "Install with: pip install cryptography"
    )


def decrypt_js(ciphertext: bytes) -> bytes:
    """AES-256-GCM 解密 JS 内容

    输入格式: magic(4) + nonce(12) + ciphertext + tag(16)
    返回: 原始 JS 明文
    """
    if len(ciphertext) < 32:  # 4 magic + 12 nonce + 16 tag (minimum)
        raise ValueError("Invalid encrypted data: too short")

    # 验证文件头
    if ciphertext[:4] != _ENC_MAGIC:
        raise ValueError(f"Invalid encrypted data: bad magic header")

    nonce = ciphertext[4:16]
    ct_and_tag = ciphertext[16:]

    key = _get_encryption_key()

    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        aesgcm = AESGCM(key)
        return aesgcm.decrypt(nonce, ct_and_tag, None)
    except ImportError:
        raise RuntimeError(
            "cryptography library required for decryption. "
            "This should never happen in a properly built package."
        )


def is_encrypted(data: bytes) -> bool:
    """检查数据是否为加密格式"""
    return len(data) >= 4 and data[:4] == _ENC_MAGIC


def encrypt_js_for_build(js_path: str, output_path: str) -> bool:
    """构建时加密 JS 文件（供 build 脚本调用）

    Args:
        js_path: 原始 JS 文件路径
        output_path: 加密后的 .enc 文件输出路径

    Returns:
        True=成功, False=失败
    """
    try:
        with open(js_path, "rb") as f:
            plaintext = f.read()
        if not plaintext.strip():
            print(f"  [WARN] Empty JS file: {js_path}")
            return False

        encrypted = encrypt_js(plaintext)

        with open(output_path, "wb") as f:
            f.write(encrypted)

        ratio = len(encrypted) / len(plaintext) * 100
        print(f"  [OK] {os.path.basename(js_path)}: {len(plaintext)} -> {len(encrypted)} bytes ({ratio:.0f}%)")
        return True
    except Exception as e:
        print(f"  [FAIL] Encrypt {js_path}: {e}")
        return False
