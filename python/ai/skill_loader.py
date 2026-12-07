# -*- coding: utf-8 -*-
"""恋爱军师提示词加载。

把 python/ai/prompts/mentor_skill_core.md 作为运行时内核，注入私聊回复生成。
只读本地文件，不发起网络请求。

设计：
- 单文件内核：上下文判断、硬聊判定、候选评分、换话题和边界规则都在内核里。
- 失败开放：文件缺失、读取异常或未启用时返回空，绝不阻断回复。
"""
import logging
import sys
from pathlib import Path
from typing import Dict, Optional

logger = logging.getLogger("mentor_skill")

CORE_FILE_NAME = "mentor_skill_core.md"


def _meipass() -> Optional[str]:
    return getattr(sys, "_MEIPASS", None)


def _core_path() -> Path:
    base = _meipass()
    if base:
        return Path(base) / "ai" / "prompts" / CORE_FILE_NAME
    return Path(__file__).resolve().parent / "prompts" / CORE_FILE_NAME


def load_core() -> str:
    """读取运行时恋爱军师提示词；失败返回空串。"""
    try:
        return _core_path().read_text(encoding="utf-8").strip()
    except Exception as exc:
        logger.warning("恋爱军师提示词读取失败: %s", exc)
        return ""


def build_skill_prompt(messages, is_group: bool = False) -> Dict[str, str]:
    """构建本轮回复的恋爱军师 prompt。

    返回 {"core": 常驻提示词, "reference": 空字符串}。
    群聊、未启用或读取失败时返回空字符串。
    """
    empty = {"core": "", "reference": ""}
    if is_group:
        return empty

    try:
        from ai.chat_modes import is_skill_enabled
        if not is_skill_enabled():
            return empty
    except Exception as exc:
        logger.debug("恋爱军师技能开关读取失败: %s", exc)
        return empty

    core = load_core()
    if not core:
        return empty
    return {"core": core, "reference": ""}