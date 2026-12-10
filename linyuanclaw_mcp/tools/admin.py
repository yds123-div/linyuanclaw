# -*- coding: utf-8 -*-
"""管理工具（仅 LINYUANCLAW_MCP_ADMIN=1 时注册）。"""

from __future__ import annotations

from urllib.parse import quote

from ..backend import Backend
from ._common import backend_call, err
from .escape import match_route


def _confirmation_error(confirm: bool, reason: str) -> str | None:
    if not confirm:
        return err("confirmation_required", "管理操作必须传 confirm=true")
    if not str(reason or "").strip():
        return err("reason_required", "管理操作必须填写 reason")
    return None


def register(mcp, backend: Backend) -> None:
    @mcp.tool(
        name="lc_admin_api",
        description=(
            "调用任意危险路由（quit/删记忆/改配置/清链路等）。"
            "必须传 confirm=true 和 reason；只接受清单中 danger=true 的路由。"
        ),
    )
    def lc_admin_api(
        path: str,
        method: str = "POST",
        body: dict | None = None,
        confirm: bool = False,
        reason: str = "",
    ) -> str:
        problem = _confirmation_error(confirm, reason)
        if problem:
            return problem
        entry = match_route(method, path)
        if not entry:
            return err("unknown_route", f"没有匹配的路由: {method.upper()} {path}")
        if not entry.get("danger"):
            return err(
                "not_an_admin_route",
                "该路由不是危险操作，请用 lc_api_call",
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

    @mcp.tool(
        name="lc_admin_config_get",
        description="读取完整配置。raw=false（默认）时脱敏 API Key；raw=true 才返回明文。",
    )
    def lc_admin_config_get(
        raw: bool = False, confirm: bool = False, reason: str = ""
    ) -> str:
        problem = _confirmation_error(confirm, reason)
        if problem:
            return problem
        return backend_call(
            backend, "GET", "/api/config", redact_response=not raw
        )

    @mcp.tool(
        name="lc_admin_quit",
        description="退出 Lin渊Claw 程序。必须传 confirm=true 和 reason。",
    )
    def lc_admin_quit(confirm: bool = False, reason: str = "") -> str:
        problem = _confirmation_error(confirm, reason)
        if problem:
            return problem
        return backend_call(backend, "POST", "/api/quit", {})

    @mcp.tool(
        name="lc_admin_start_autoreply",
        description="启动自动回复循环。外部编排租约活跃时会被拒绝。",
    )
    def lc_admin_start_autoreply(confirm: bool = False, reason: str = "") -> str:
        problem = _confirmation_error(confirm, reason)
        if problem:
            return problem
        return backend_call(backend, "POST", "/api/start", {})

    @mcp.tool(
        name="lc_admin_stop_autoreply",
        description="停止自动回复循环并清理当前操作。",
    )
    def lc_admin_stop_autoreply(confirm: bool = False, reason: str = "") -> str:
        problem = _confirmation_error(confirm, reason)
        if problem:
            return problem
        return backend_call(backend, "POST", "/api/stop", {})

    @mcp.tool(
        name="lc_admin_memory_delete",
        description=(
            "删除记忆：contact 指定联系人单人的；clear_all=true 清空私聊；"
            "groups=true 清空群聊。必须传 confirm=true 和 reason。"
        ),
    )
    def lc_admin_memory_delete(
        contact: str = "",
        clear_all: bool = False,
        groups: bool = False,
        confirm: bool = False,
        reason: str = "",
    ) -> str:
        problem = _confirmation_error(confirm, reason)
        if problem:
            return problem
        if clear_all:
            path = "/api/memory/all"
        elif groups:
            path = "/api/memory/groups/all"
        elif contact.strip():
            path = f"/api/memory/contact/{quote(contact.strip(), safe='')}"
        else:
            return err("target_required", "需要 contact 或 clear_all/groups")
        return backend_call(backend, "DELETE", path)