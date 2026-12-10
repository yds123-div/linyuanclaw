# -*- coding: utf-8 -*-
"""观察类工具：状态、窗口、扫描、打开、读取。"""

from __future__ import annotations

import json
from typing import Any

from ..backend import Backend, BackendError, BackendUnavailable
from ._common import backend_call, err


def register(mcp, backend: Backend) -> None:
    @mcp.tool(
        name="lc_status",
        description=(
            "读取 Lin渊Claw 运行状态：是否在自动回复、AI 是否就绪、"
            "可见聊天窗口、限流统计、外部编排租约。先用它确认后端是否在运行。"
        ),
    )
    def lc_status() -> str:
        try:
            status = backend.get("/api/status")
        except BackendUnavailable as exc:
            return err("backend_unavailable", str(exc))
        except BackendError as exc:
            return err(
                "backend_error",
                f"backend returned {exc.status}",
                status=exc.status,
                detail=exc.detail,
            )
        external: Any = None
        try:
            external = backend.get("/api/ext/state")
        except (BackendUnavailable, BackendError):
            external = None
        return json.dumps(
            {"ok": True, "status": status, "external": external},
            ensure_ascii=False,
        )

    @mcp.tool(
        name="lc_windows",
        description="列出当前可见的聊天窗口与当前激活窗口。",
    )
    def lc_windows() -> str:
        return backend_call(backend, "GET", "/api/wechat-windows")

    @mcp.tool(
        name="lc_switch_window",
        description="把指定 hwnd 的聊天窗口弹到前台并锁定；hwnd=0 表示全部窗口模式。",
    )
    def lc_switch_window(hwnd: int = 0) -> str:
        return backend_call(backend, "POST", "/api/switch-wechat-window", {"hwnd": int(hwnd)})

    @mcp.tool(
        name="lc_start_session",
        description=(
            "领取外部编排租约。默认会先停掉自动回复循环，避免双回复。"
            "之后才能调用 scan/open/read/send 等编排工具。"
        ),
    )
    def lc_start_session(
        stop_auto_reply: bool = True, lease_seconds: int = 120
    ) -> str:
        return backend_call(
            backend,
            "POST",
            "/api/ext/session/start",
            {
                "stop_auto_reply": bool(stop_auto_reply),
                "lease_seconds": int(lease_seconds),
            },
        )

    @mcp.tool(
        name="lc_heartbeat_session",
        description="续期外部编排租约；长流程中每 30–60 秒调用一次。",
    )
    def lc_heartbeat_session(lease_seconds: int = 120) -> str:
        return backend_call(
            backend,
            "POST",
            "/api/ext/session/heartbeat",
            {"lease_seconds": int(lease_seconds)},
        )

    @mcp.tool(
        name="lc_end_session",
        description="结束外部编排租约。结束后不会自动恢复自动回复。",
    )
    def lc_end_session() -> str:
        return backend_call(backend, "POST", "/api/ext/session/end", {})

    @mcp.tool(
        name="lc_scan_unread",
        description=(
            "扫描一次未读角标。不发送任何消息；可能滚动会话列表，结束后会尽量恢复位置。"
            "返回 has_unread 与红点坐标。多窗口时传 hwnd 指定窗口。"
        ),
    )
    def lc_scan_unread(hwnd: int = 0) -> str:
        return backend_call(backend, "POST", "/api/ext/scan", {"hwnd": int(hwnd)})

    @mcp.tool(
        name="lc_open_next_unread",
        description=(
            "打开列表中的下一个未读会话（v1 不支持按联系人名定位）。"
            "打开后必须调用 lc_read_current_chat 才知道联系人是谁；"
            "把返回的 hwnd 继续传给 read-current / send。"
        ),
    )
    def lc_open_next_unread(hwnd: int = 0) -> str:
        return backend_call(backend, "POST", "/api/ext/open-next", {"hwnd": int(hwnd)})

    @mcp.tool(
        name="lc_read_current_chat",
        description=(
            "识别当前已打开的聊天区：联系人名、是否群聊、消息列表。"
            "hwnd 传 open-next 返回的窗口句柄，避免多窗口时读错。"
            "include_screenshot=true 时返回截图文件路径（screenshot_path），默认不内联 base64。"
        ),
    )
    def lc_read_current_chat(
        include_screenshot: bool = False,
        hwnd: int = 0,
        screenshot_mode: str = "path",
    ) -> str:
        return backend_call(
            backend,
            "POST",
            "/api/ext/read-current",
            {
                "include_screenshot": bool(include_screenshot),
                "hwnd": int(hwnd),
                "screenshot_mode": screenshot_mode,
            },
        )