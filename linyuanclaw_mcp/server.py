# -*- coding: utf-8 -*-
"""Lin渊Claw MCP server（stdio，mcp 2.x MCPServer）。"""

from __future__ import annotations

import json
from typing import Any

from mcp.server import MCPServer

from . import __version__
from .backend import Backend, BackendError, BackendUnavailable

INSTRUCTIONS = """\
Lin渊Claw 是同机运行的 Windows 聊天自动回复工具。这个 MCP server 把它暴露给 AI 客户端。

当前阶段（M0）只提供只读状态工具 lc_status。后续会加入：
扫描未读 → 打开会话 → 读取当前聊天 → 客户端生成回复 → 发送 → 脱钩。

使用前提：Lin渊Claw 后端必须已经启动。若返回 backend_unavailable，请先启动程序。
"""

mcp = MCPServer(
    name="linyuanclaw",
    title="Lin渊Claw",
    version=__version__,
    instructions=INSTRUCTIONS,
)

_backend = Backend()


def _ok(**payload: Any) -> str:
    return json.dumps({"ok": True, **payload}, ensure_ascii=False)


def _error(code: str, message: str, **extra: Any) -> str:
    return json.dumps(
        {"ok": False, "error": code, "message": message, **extra},
        ensure_ascii=False,
    )


@mcp.tool(
    name="lc_status",
    description=(
        "读取 Lin渊Claw 运行状态：是否在自动回复、AI 是否就绪、"
        "当前可见的聊天窗口、限流统计。先用它确认后端是否在运行。"
    ),
)
def lc_status() -> str:
    try:
        return _ok(status=_backend.status())
    except BackendUnavailable as exc:
        return _error("backend_unavailable", str(exc))
    except BackendError as exc:
        return _error(
            "backend_error",
            str(exc),
            status=exc.status,
            detail=exc.detail,
        )


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()