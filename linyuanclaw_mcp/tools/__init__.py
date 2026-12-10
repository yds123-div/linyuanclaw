# -*- coding: utf-8 -*-
"""MCP 工具注册入口。"""

from __future__ import annotations

from ..backend import Backend
from ..config import admin_enabled
from . import admin, context, data, escape, observe, send


def register_all(mcp, backend: Backend) -> None:
    observe.register(mcp, backend)
    context.register(mcp, backend)
    send.register(mcp, backend)
    data.register(mcp, backend)
    escape.register(mcp, backend)
    if admin_enabled():
        admin.register(mcp, backend)