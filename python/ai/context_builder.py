# -*- coding: utf-8 -*-
"""统一的回复上下文构造。

两条生成路径（分离模式 generate_reply / 全模态 generate_unified_reply）
都从这里取上下文，避免预算、截断、锚定逻辑各写一份。

- 默认行为与旧版一致：取最近 N 条，按时间顺序格式化。
- `context_char_budget` > 0 时从最旧的消息开始丢弃，始终保留最近 `_MIN_KEEP` 条。
- 返回覆盖范围（covers_until_ts / covers_until_msg_id），供账本与截图分界使用。
"""
from __future__ import annotations

import logging
from typing import List, Optional

from ai.chat_memory import format_transcript, get_messages_for_contact

logger = logging.getLogger("context_builder")

_MIN_KEEP = 6

CONTEXT_HEADER = (
    "【以下是与该联系人的历史聊天记录，按时间顺序排列】\n"
    "- 带「【我的回复】」的是你之前发出去的消息——这是你说过的话，仅供参考，不要重复自己的话\n"
    "- 带人名前缀的是对方发的消息\n"
    "- 时间戳表示消息发生的实际时间，越早的消息越靠前\n"
    "---\n"
)


def _config_int(name: str, default: int = 0) -> int:
    try:
        from config_manager import get_config
        return int((get_config() or {}).get(name, default) or 0)
    except Exception:
        return default


def _config_bool(name: str, default: bool = False) -> bool:
    try:
        from config_manager import get_config
        value = (get_config() or {}).get(name, default)
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)
    except Exception:
        return default


def context_char_budget() -> int:
    return max(0, _config_int("context_char_budget", 0))


def rhythm_from_code_enabled() -> bool:
    return _config_bool("context_rhythm_from_code", False)


def unified_history_boundary_enabled() -> bool:
    return _config_bool("unified_history_boundary", False)


def fact_guard_enabled() -> bool:
    return _config_bool("context_fact_guard", False)


def trim_to_budget(messages: List[dict], char_budget: int = 0,
                   min_keep: int = _MIN_KEEP) -> tuple:
    """按字符预算从最旧开始截断；返回 (保留的消息, 丢弃条数)。"""
    keep = list(messages or [])
    if not char_budget or len(keep) <= min_keep:
        return keep, 0
    if len(format_transcript(keep)) <= char_budget:
        return keep, 0
    dropped = 0
    while len(keep) > min_keep:
        keep.pop(0)
        dropped += 1
        if len(format_transcript(keep)) <= char_budget:
            break
    return keep, dropped


def _coverage(messages: List[dict]) -> tuple:
    covers_ts = ""
    covers_id = ""
    for msg in messages or []:
        ts = str(msg.get("timestamp") or "")
        if ts:
            covers_ts = ts
        msg_id = str(msg.get("id") or "")
        if msg_id:
            covers_id = msg_id
    return covers_ts, covers_id


def _latest_other(messages: List[dict]) -> str:
    for msg in reversed(messages or []):
        if str(msg.get("role", "other")) != "self":
            content = str(msg.get("content", "")).strip()
            if content:
                return content
    return ""


def build_reply_context(
    contact: Optional[str],
    *,
    is_group: bool = False,
    max_messages: int = 50,
    char_budget: Optional[int] = None,
    messages: Optional[List[dict]] = None,
) -> dict:
    """构造一次回复所需的权威上下文。

    `messages` 传入时直接使用（预览/模拟）；否则从联系人记忆读取。
    返回的 `transcript` 用于分离模式，`context_text` 用于全模态模式（带旧版表头）。
    """
    if messages is None:
        if contact:
            messages = get_messages_for_contact(
                contact, limit=max(1, int(max_messages or 50)), is_group=is_group)
        else:
            messages = []

    budget = context_char_budget() if char_budget is None else max(0, int(char_budget))
    kept, dropped = trim_to_budget(messages, budget)
    transcript = format_transcript(kept, is_group=is_group).strip()
    covers_ts, covers_id = _coverage(kept)

    if dropped:
        logger.info("上下文预算截断: 联系人=%s, 丢弃最早 %d 条, 保留 %d 条",
                    contact or "-", dropped, len(kept))

    return {
        "messages": kept,
        "transcript": transcript,
        "context_text": (CONTEXT_HEADER + transcript) if transcript else "",
        "latest_other": _latest_other(kept),
        "covers_until_ts": covers_ts,
        "covers_until_msg_id": covers_id,
        "dropped": dropped,
    }