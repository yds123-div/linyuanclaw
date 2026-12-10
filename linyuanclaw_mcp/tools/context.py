# -*- coding: utf-8 -*-
"""上下文与回复评审工具。"""

from __future__ import annotations

from .. import config
from ..backend import Backend
from ._common import backend_call, err, ok

_MENTOR_PROMPT = config.ROOT / "python" / "ai" / "prompts" / "mentor_skill_core.md"


def _mentor_text() -> str:
    try:
        return _MENTOR_PROMPT.read_text(encoding="utf-8")
    except OSError:
        return ""


def register(mcp, backend: Backend) -> None:
    @mcp.tool(
        name="lc_build_context",
        description=(
            "读取某联系人的回复上下文：最近消息 transcript、联系人状态、"
            "聊天节奏、知识库片段（可选）。不调用任何模型。"
        ),
    )
    def lc_build_context(
        contact: str,
        is_group: bool = False,
        max_messages: int = 50,
        include_knowledge: bool = True,
    ) -> str:
        return backend_call(
            backend,
            "POST",
            "/api/ext/context",
            {
                "contact": contact,
                "is_group": bool(is_group),
                "max_messages": int(max_messages),
                "include_knowledge": bool(include_knowledge),
            },
        )

    @mcp.tool(
        name="lc_get_mentor_skill",
        description="读取恋爱军师运行时提示词全文（mentor_skill_core.md）。",
    )
    def lc_get_mentor_skill() -> str:
        text = _mentor_text()
        if not text:
            return err("mentor_prompt_missing", f"找不到提示词文件: {_MENTOR_PROMPT}")
        return ok(text=text)

    @mcp.tool(
        name="lc_review_reply",
        description=(
            "发送前评审一条回复：阶段门禁、事实冲突、重复自己、风格/采用度/节奏。"
            "返回 passed=true 才建议发送。不调用任何模型。"
        ),
    )
    def lc_review_reply(
        reply: str,
        contact: str = "",
        is_group: bool = False,
        latest_other: str = "",
    ) -> str:
        return backend_call(
            backend,
            "POST",
            "/api/ext/review",
            {
                "reply": reply,
                "contact": contact,
                "is_group": bool(is_group),
                "latest_other": latest_other,
            },
        )

    @mcp.prompt(
        name="mentor_skill",
        description="恋爱军师运行时提示词；需要按军师规则写回复时加载。",
    )
    def mentor_skill_prompt() -> str:
        return _mentor_text() or "（提示词文件缺失）"