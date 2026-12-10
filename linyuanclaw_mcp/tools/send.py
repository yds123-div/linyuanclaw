# -*- coding: utf-8 -*-
"""发送与收尾工具。"""

from __future__ import annotations

from ..backend import Backend
from ._common import backend_call


def register(mcp, backend: Backend) -> None:
    @mcp.tool(
        name="lc_send_reply",
        description=(
            "把一条文本真实打进当前/指定聊天窗口。会做会话核对、黑名单、"
            "违禁词、转人工检查。force=true 仅跳过会话核对，且必须给 reason。"
            "建议传稳定的 request_id，重复调用不会重复发送。"
        ),
    )
    def lc_send_reply(
        text: str,
        contact: str = "",
        is_group: bool = False,
        force: bool = False,
        reason: str = "",
        request_id: str = "",
        hwnd: int = 0,
    ) -> str:
        return backend_call(
            backend,
            "POST",
            "/api/ext/send",
            {
                "text": text,
                "contact": contact,
                "is_group": bool(is_group),
                "force": bool(force),
                "reason": reason,
                "request_id": request_id,
                "hwnd": int(hwnd),
            },
        )

    @mcp.tool(
        name="lc_disengage",
        description="网页平台：点一个已读会话行，取消当前会话选中，便于下一条新消息重新出现角标。",
    )
    def lc_disengage() -> str:
        return backend_call(backend, "POST", "/api/ext/disengage", {})

    @mcp.tool(
        name="lc_set_cooldown",
        description="让某个会话暂时进入冷却（不传 key/identity 时使用当前未读会话）。",
    )
    def lc_set_cooldown(
        key: str = "", identity: str = "", minutes: int = 10
    ) -> str:
        return backend_call(
            backend,
            "POST",
            "/api/ext/cooldown",
            {
                "key": key,
                "identity": identity,
                "minutes": int(minutes),
            },
        )