# -*- coding: utf-8 -*-
"""数据读取工具：记忆、知识库、日志、链路。"""

from __future__ import annotations

import json
from urllib.parse import quote

from ..backend import Backend, BackendError, BackendUnavailable
from ._common import backend_call, err


def register(mcp, backend: Backend) -> None:
    @mcp.tool(
        name="lc_memory_list",
        description="列出有聊天记忆的联系人与群。",
    )
    def lc_memory_list() -> str:
        try:
            contacts = backend.get("/api/memory/contacts")
            groups = backend.get("/api/memory/groups")
        except BackendUnavailable as exc:
            return err("backend_unavailable", str(exc))
        except BackendError as exc:
            return err("backend_error", f"backend returned {exc.status}", detail=exc.detail)
        return json.dumps(
            {"ok": True, "contacts": contacts, "groups": groups},
            ensure_ascii=False,
        )

    @mcp.tool(
        name="lc_memory_get",
        description="读取某联系人（或群）的聊天记忆。",
    )
    def lc_memory_get(contact: str, is_group: bool = False) -> str:
        name = quote(contact, safe="")
        if is_group:
            return backend_call(backend, "GET", f"/api/memory/group/{name}")
        return backend_call(backend, "GET", f"/api/memory/contact/{name}")

    @mcp.tool(
        name="lc_knowledge_search",
        description="在知识库里按一句话检索最相关的章节块。",
    )
    def lc_knowledge_search(query: str, top_k: int = 3) -> str:
        return backend_call(
            backend,
            "POST",
            "/api/knowledge/retrieve",
            {"query": query, "top_k": int(top_k)},
        )

    @mcp.tool(
        name="lc_logs_tail",
        description="读取最近的运行日志（敏感数据）。",
    )
    def lc_logs_tail(lines: int = 200) -> str:
        try:
            data = backend.get("/api/logs")
        except BackendUnavailable as exc:
            return err("backend_unavailable", str(exc))
        except BackendError as exc:
            return err("backend_error", f"backend returned {exc.status}", detail=exc.detail)
        logs = data.get("logs") if isinstance(data, dict) else None
        if not isinstance(logs, list):
            return json.dumps({"ok": True, "data": data}, ensure_ascii=False)
        size = max(1, min(int(lines), 1000))
        return json.dumps(
            {"ok": True, "logs": logs[-size:], "total": len(logs)},
            ensure_ascii=False,
        )

    @mcp.tool(
        name="lc_traces_list",
        description="列出最近的回合链路记录。",
    )
    def lc_traces_list(page: int = 1, page_size: int = 20) -> str:
        size = max(1, min(int(page_size), 200))
        return backend_call(
            backend,
            "GET",
            f"/api/traces?page={int(page)}&page_size={size}",
        )

    @mcp.tool(
        name="lc_trace_get",
        description="读取单条回合链路（含完整提示词与聊天原文，敏感数据）。",
    )
    def lc_trace_get(trace_id: str) -> str:
        return backend_call(
            backend, "GET", f"/api/traces/{quote(trace_id, safe='')}"
        )