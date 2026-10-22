# -*- coding: utf-8 -*-
"""
LinYuanClaw - 授权代理模块
将前端的所有授权请求统一代理到远程授权服务器。
授权服务器地址、心跳逻辑等敏感信息从 JS 前端移到 Python 后端，
由 Cython 编译为 .pyd 后无法被反编译查看。

安全机制：
  1. 服务器地址隐藏在 Cython 编译的 .pyd 中
  2. 走 HTTPS 加密通信，防止中间人抓包
  3. 响应签名验证：每个 API 响应带 HMAC-SHA256 签名，
     客户端验证签名合法性，防止假服务器伪造响应

被代理的 API 路径白名单：
  POST: login, register, activate, device/login, heartbeat,
        heartbeat_sync_ack, auto_generate_code,
        request_password_reset, check_reset_approved,
        user/reset_password
  GET:  check_license, user/info, user/auto_login_policy,
        announcements, security/config,
        heartbeat_sync_flag
"""
import hmac
import hashlib
import json
import logging
import os

logger = logging.getLogger(__name__)

# 远程授权服务器地址：开源版不内置，部署时由环境变量 LYCLAW_AUTH_SERVER 提供
_AUTH_SERVER_URL = os.environ.get("LYCLAW_AUTH_SERVER", "").rstrip("/")

# HMAC 响应签名密钥：开源版不内置，由环境变量 LYCLAW_HMAC_SECRET 提供
_HMAC_SECRET = os.environ.get("LYCLAW_HMAC_SECRET", "")

# 允许代理的 API 路径白名单
_ALLOWED_PATHS = {
    # POST endpoints
    "POST": {
        "/api/login",
        "/api/register",
        "/api/activate",
        "/api/device/login",
        "/api/heartbeat",
        "/api/heartbeat_sync_ack",
        "/api/auto_generate_code",
        "/api/request_password_reset",
        "/api/check_reset_approved",
        "/api/user/reset_password",
        "/api/user/redeem_invite",
        "/api/user/change_password",
    },
    # GET endpoints
    "GET": {
        "/api/check_license",
        "/api/user/info",
        "/api/user/auto_login_policy",
        "/api/user/invite_info",
        "/api/announcements",
        "/api/security/config",
        "/api/heartbeat_sync_flag",
        "/api/version/check",
    },
}

# 需要传递请求体的路径（POST）
_BODY_REQUIRED = {
    "/api/login",
    "/api/register",
    "/api/activate",
    "/api/device/login",
    "/api/heartbeat",
    "/api/heartbeat_sync_ack",
    "/api/auto_generate_code",
    "/api/request_password_reset",
    "/api/check_reset_approved",
    "/api/user/reset_password",
    "/api/user/redeem_invite",
    "/api/user/change_password",
}


def get_auth_server_url():
    """获取授权服务器地址"""
    return _AUTH_SERVER_URL


def is_allowed(method: str, path: str) -> bool:
    """检查请求路径是否在白名单中"""
    allowed = _ALLOWED_PATHS.get(method.upper(), set())
    return path in allowed


async def proxy_request(method: str, path: str, headers: dict = None, body: bytes = None):
    """
    代理授权请求到远程服务器

    Args:
        method: HTTP 方法 (GET/POST)
        path: API 路径 (如 /api/login)
        headers: 请求头（包含 Authorization 等）
        body: 请求体（POST 请求）

    Returns:
        dict: {"status_code": int, "content": dict}
    """
    if not is_allowed(method, path):
        logger.warning(f"Auth proxy blocked unauthorized path: {method} {path}")
        return {"status_code": 403, "content": {"code": -1, "detail": "Unauthorized path"}}

    try:
        import httpx

        proxy_headers = {}
        if headers:
            # 只转发 Authorization 和 Content-Type
            auth = headers.get("authorization") or headers.get("Authorization")
            if auth:
                proxy_headers["Authorization"] = auth

        if body is not None:
            proxy_headers["Content-Type"] = "application/json"

        timeout = 15.0

        async with httpx.AsyncClient(timeout=timeout) as client:
            if method.upper() == "GET":
                resp = await client.get(
                    f"{_AUTH_SERVER_URL}{path}",
                    headers=proxy_headers,
                )
            else:
                resp = await client.post(
                    f"{_AUTH_SERVER_URL}{path}",
                    headers=proxy_headers,
                    content=body,
                )

            try:
                content = resp.json()
            except Exception:
                content = {"raw_status": resp.status_code}

            # 验证 HMAC 响应签名
            if not _verify_signature(content):
                logger.error(
                    f"Auth proxy signature verification failed: {method} {path} "
                    f"-> 可能连接了非授权服务器"
                )
                return {
                    "status_code": 403,
                    "content": {
                        "code": -1,
                        "detail": "Response signature verification failed"
                    }
                }

            return {"status_code": resp.status_code, "content": content}

    except Exception as e:
        logger.warning(f"Auth proxy request failed: {method} {path} -> {e}")
        return {"status_code": 502, "content": {"code": -1, "detail": "Unable to connect to auth server"}}


def _verify_signature(response_data: dict) -> bool:
    """
    验证服务器响应的 HMAC-SHA256 签名

    服务器返回格式: { ...原有字段..., "_sig": "hmac_sha256_hex" }
    验证步骤：
      1. 提取 _sig 字段
      2. 对不含 _sig 的原始 JSON 做签名
      3. 比对签名是否一致
    """
    if not isinstance(response_data, dict):
        return False

    sig = response_data.pop("_sig", None)
    if sig is None:
        # 无签名 = 拒绝（防止假服务器伪造响应）
        logger.error("No signature in response, rejected")
        return False

    # 重建原始响应 JSON（不含 _sig 字段）并计算签名
    # 必须与服务端使用完全相同的序列化格式：紧凑 + key 排序
    original_json = json.dumps(response_data, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    expected_sig = hmac.new(
        _HMAC_SECRET.encode("utf-8"),
        original_json.encode("utf-8"),
        hashlib.sha256
    ).hexdigest()

    # 签名比对使用恒定时间比较，防止时序攻击
    return hmac.compare_digest(sig, expected_sig)
