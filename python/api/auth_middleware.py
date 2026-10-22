# -*- coding: utf-8 -*-
"""
Lin渊Claw - API 请求校验中间件
双重防护:
  1. Token 校验: 所有业务 API 需要携带有效 Authorization: Bearer <token>
  2. 签名校验: 所有业务 API 需要携带 X-LC-Sign 签名 (HMAC-SHA256)
     签名密钥(shared_secret)由后端运行时动态生成，前端无法静态获取

白名单接口（登录、激活、状态等）不需要 token 和签名

用法: 在 FastAPI app 上使用 Depends(require_auth)
"""
import sys
import os
import hmac
import hashlib
import time


# ====== 运行时共享密钥（每次启动随机生成） ======
_SHARED_SECRET = None
_SECRET_CREATED_AT = 0


def get_shared_secret() -> str:
    """获取当前运行的共享密钥（懒生成，每次启动唯一）"""
    global _SHARED_SECRET, _SECRET_CREATED_AT
    if _SHARED_SECRET is None:
        try:
            from _security_core import _derive_key
            # 从安全核心派生密钥，Cython 编译后无法提取
            _derived = _derive_key("api_sign", "hmac_sha256_request")[:32]
            # _derive_key 返回 bytes，需转为 hex 字符串（截取32字符与开发模式一致）
            _SHARED_SECRET = _derived.hex()[:32] if isinstance(_derived, bytes) else str(_derived)[:32]
        except ImportError:
            # 开发模式：随机生成
            _SHARED_SECRET = hashlib.sha256(os.urandom(32)).hexdigest()[:32]
        _SECRET_CREATED_AT = time.time()
    return _SHARED_SECRET


def rotate_shared_secret() -> str:
    """轮换共享密钥（当前保留接口，未来可用于定期轮换）"""
    global _SHARED_SECRET, _SECRET_CREATED_AT
    _SHARED_SECRET = hashlib.sha256(os.urandom(32)).hexdigest()[:32]
    _SECRET_CREATED_AT = time.time()
    return _SHARED_SECRET


# ====== 白名单路径 ======
# 白名单路径前缀（这些接口不需要 token 和签名）
# 注意：不要在末尾加斜杠，否则 path.startswith(prefix + "/") 会变成双斜杠匹配失败
_PUBLIC_PREFIXES = (
    "/api/auth",
    "/api/status",
    "/api/hardware_id",
    "/api/opencv-preview",
    "/api/dry-run",
    "/api/simulate-message",
    "/docs",
    "/openapi.json",
)

# 签名校验白名单（这些路径需要 token 但不需要签名，因为前端获取签名密钥本身就要走这些路径）
_SIGN_WHITELIST = (
    "/api/auth/token",
)


def is_public_path(path: str) -> bool:
    """检查路径是否在白名单中"""
    for prefix in _PUBLIC_PREFIXES:
        # 精确匹配 或 前缀匹配（带 / 分隔符，避免 /api/auth 匹配 /api/authxyz）
        if path == prefix or path.startswith(prefix + "/"):
            return True
        # 兼容：prefix 本身以 / 结尾时，直接用 startswith
        if prefix.endswith("/") and path.startswith(prefix):
            return True
    return False


def is_sign_whitelisted(path: str) -> bool:
    """检查路径是否在签名白名单中（需要 token 但不需要签名）"""
    for prefix in _SIGN_WHITELIST:
        if path == prefix or path.startswith(prefix + "/"):
            return True
    return False


def get_token_from_request(request) -> str:
    """从请求中提取 Bearer token"""
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header[7:].strip()
    return ""


def verify_token(token: str) -> bool:
    """验证 token 格式和签名

    Token 格式: signature(16) + session_id(32)  (由 _security_core._generate_token 生成)
    这里只做基本格式校验，不做服务端状态校验（无状态设计）
    """
    if not token or len(token) < 32:
        return False

    try:
        import uuid
        sig = token[:16]
        session_id = token[16:]
        # 验证 session_id 是合法的 UUID hex
        uuid.UUID(session_id)
        # 验证签名是十六进制
        if not all(c in '0123456789abcdef' for c in sig):
            return False
        return True
    except (ValueError, AttributeError):
        return False


def verify_request_signature(request, body: bytes = b"") -> bool:
    """验证请求的 HMAC-SHA256 签名

    签名格式: X-LC-Sign = hmac_sha256(shared_secret, method + path + body_hash + timestamp + nonce)
    请求头:
      X-LC-Sign: <hmac_hex>
      X-LC-Ts: <unix_timestamp_ms>
      X-LC-Nonce: <8位随机hex>

    校验规则:
      1. 签名计算正确
      2. 时间戳在 ±5 分钟内（防重放）
    """
    sign_header = request.headers.get("X-LC-Sign", "")
    ts_header = request.headers.get("X-LC-Ts", "")
    nonce_header = request.headers.get("X-LC-Nonce", "")

    if not sign_header or not ts_header or not nonce_header:
        return False

    # 时间戳校验：±5 分钟
    try:
        req_ts = int(ts_header)
        now_ms = int(time.time() * 1000)
        if abs(now_ms - req_ts) > 300000:  # 5 分钟
            return False
    except (ValueError, TypeError):
        return False

    # 计算预期签名
    method = request.method
    path = request.url.path
    body_hash = hashlib.sha256(body).hexdigest()[:16] if body else ""

    # 签名消息: METHOD + PATH + BODY_HASH + TIMESTAMP + NONCE
    message = f"{method}\n{path}\n{body_hash}\n{ts_header}\n{nonce_header}"

    secret = get_shared_secret()
    expected = hmac.new(
        secret.encode("utf-8"),
        message.encode("utf-8"),
        hashlib.sha256
    ).hexdigest()

    return hmac.compare_digest(sign_header, expected)


async def require_auth(request):
    """FastAPI 依赖注入：校验请求是否携带有效 token 和签名

    用法:
        @app.get("/api/config")
        async def get_config(auth=Depends(require_auth)):
            ...

    开发模式（非 frozen）自动跳过校验
    """
    # 开发模式跳过
    if not getattr(sys, "frozen", False):
        return True

    path = request.url.path

    # 白名单放行（不需要 token 也不需要签名）
    if is_public_path(path):
        return True

    # 校验 token
    token = get_token_from_request(request)
    if not token:
        from fastapi import HTTPException
        raise HTTPException(status_code=401, detail="Unauthorized: missing token")

    if not verify_token(token):
        from fastapi import HTTPException
        raise HTTPException(status_code=401, detail="Unauthorized: invalid token")

    # 签名校验（签名白名单路径跳过，比如获取 token 本身不需要签名）
    if not is_sign_whitelisted(path):
        # 读取请求体用于签名校验
        body = await request.body()
        if not verify_request_signature(request, body):
            from fastapi import HTTPException
            raise HTTPException(status_code=401, detail="Unauthorized: invalid signature")

    return True
