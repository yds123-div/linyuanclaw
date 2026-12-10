# -*- coding: utf-8 -*-
"""MCP 适配层的运行时配置：后端地址、令牌、功能开关。"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

_TRUTHY = {"1", "true", "yes", "on"}
_DEFAULT_PORT = 9527
_PORT_RANGE = 11


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in _TRUTHY


def _port_from_file() -> int | None:
    """读取后端启动时写下的实际端口（python/logs/server.port）。"""
    path = ROOT / "python" / "logs" / "server.port"
    try:
        port = int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    return port if 0 < port < 65536 else None


def candidate_bases() -> list[str]:
    """按优先级返回可能的后端地址：显式 env → 端口文件 → 9527..9537。"""
    explicit = os.environ.get("LINYUANCLAW_API", "").strip()
    bases: list[str] = []
    if explicit:
        bases.append(explicit.rstrip("/"))

    port = _port_from_file()
    if port:
        bases.append(f"http://127.0.0.1:{port}")

    bases.extend(
        f"http://127.0.0.1:{_DEFAULT_PORT + offset}"
        for offset in range(_PORT_RANGE)
    )

    seen: set[str] = set()
    ordered: list[str] = []
    for base in bases:
        if base not in seen:
            seen.add(base)
            ordered.append(base)
    return ordered


def api_token() -> str | None:
    """显式配置的 Bearer token；未配置时由 Backend 自动向后端申请。"""
    raw = os.environ.get("LINYUANCLAW_API_TOKEN", "").strip()
    return raw or None


def request_timeout() -> float:
    raw = os.environ.get("LINYUANCLAW_TIMEOUT", "").strip()
    try:
        value = float(raw)
    except ValueError:
        return 30.0
    return value if value > 0 else 30.0


def admin_enabled() -> bool:
    """是否注册 🔴 管理工具。默认关闭。"""
    return _env_flag("LINYUANCLAW_MCP_ADMIN", False)


def script_lookup_enabled() -> bool:
    """是否注册恋爱话术库工具。默认关闭（外部付费服务）。"""
    return _env_flag("LINYUANCLAW_MCP_SCRIPT_LOOKUP", False)