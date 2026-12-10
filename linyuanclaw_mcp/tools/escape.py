# -*- coding: utf-8 -*-
"""逃生口：按路由清单调用任意 HTTP 路由。"""

from __future__ import annotations

import json
import re
from typing import Any

from .. import config
from ..backend import Backend
from ..config import admin_enabled
from ._common import backend_call, err

_MANIFEST_PATH = config.ROOT / "linyuanclaw_mcp" / "route_manifest.json"
_manifest_cache: list[dict[str, Any]] | None = None


def load_manifest() -> list[dict[str, Any]]:
    global _manifest_cache
    if _manifest_cache is None:
        try:
            data = json.loads(_MANIFEST_PATH.read_text(encoding="utf-8"))
            _manifest_cache = data if isinstance(data, list) else []
        except (OSError, ValueError):
            _manifest_cache = []
    return _manifest_cache


def _compile(path: str) -> re.Pattern[str]:
    parts: list[str] = []
    index = 0
    while index < len(path):
        char = path[index]
        if char == "{":
            end = path.find("}", index)
            if end < 0:
                parts.append(re.escape(path[index:]))
                break
            token = path[index + 1 : end]
            parts.append(".*" if token.endswith(":path") else "[^/]+")
            index = end + 1
        else:
            parts.append(re.escape(char))
            index += 1
    return re.compile("^" + "".join(parts) + "$")


def match_route(method: str, path: str) -> dict[str, Any] | None:
    method = str(method or "").upper()
    for entry in load_manifest():
        if entry.get("method") != method:
            continue
        if _compile(str(entry.get("path") or "")).match(path):
            return entry
    return None


def register(mcp, backend: Backend) -> None:
    @mcp.tool(
        name="lc_api_call",
        description=(
            "调用任意 Lin渊Claw HTTP 路由（覆盖 120 个端点）。"
            "危险路由需要 LINYUANCLAW_MCP_ADMIN=1 并用 lc_admin_api。"
            "/api/config 响应会自动脱敏 API Key。"
        ),
    )
    def lc_api_call(
        path: str, method: str = "GET", body: dict | None = None
    ) -> str:
        entry = match_route(method, path)
        if not entry:
            return err("unknown_route", f"没有匹配的路由: {method.upper()} {path}")
        if entry.get("danger") and not admin_enabled():
            return err(
                "admin_required",
                "该路由是危险操作；设置 LINYUANCLAW_MCP_ADMIN=1 后使用 lc_admin_api",
                route=entry.get("path"),
            )
        payload = None if method.upper() == "GET" else body
        return backend_call(
            backend,
            method,
            path,
            payload,
            redact_response=path.startswith("/api/config"),
        )