# -*- coding: utf-8 -*-
"""回复质量分析：风格与候选采用度。

全部为本地启发式，不调用模型；结果写入链路，供排查使用。
"""
from __future__ import annotations

import re
from typing import Iterable, Optional

MAX_CHARS_HINT = 20

# 表达要求里明确不要的词，以及常见 AI 腔
AI_FLAVOR_TERMS = (
    "其实", "不过", "总之", "总的来说", "首先", "其次", "作为AI",
    "作为一个", "建议你", "不妨", "值得一提的是", "需要注意的是",
    "希望对你有帮助", "希望能帮到你", "希望对你", "当然可以", "综上",
)


def style_check(reply: str) -> dict:
    """检查最终回复是否满足「短、少问句、无 AI 腔」。"""
    text = str(reply or "")
    chars = len(text)
    chinese_chars = len(re.findall(r"[一-鿿]", text))
    questions = text.count("？") + text.count("?")
    ai_terms = [term for term in AI_FLAVOR_TERMS if term in text]
    ends_question = text.rstrip().endswith(("？", "?"))
    ok = chars <= MAX_CHARS_HINT and questions <= 1 and not ai_terms
    return {
        "chars": chars,
        "chinese_chars": chinese_chars,
        "questions": questions,
        "ai_terms": ai_terms,
        "ends_question": ends_question,
        "max_chars_hint": MAX_CHARS_HINT,
        "ok": ok,
    }


def _bigrams(text: str) -> set:
    text = str(text or "")
    return {text[i:i + 2] for i in range(max(0, len(text) - 1))}


def _overlap(reply: str, candidate_text: str) -> float:
    """候选文本覆盖了最终回复多少（字符二元组）。"""
    reply_grams = _bigrams(reply)
    if not reply_grams:
        return 0.0
    cand_grams = _bigrams(candidate_text)
    if not cand_grams:
        return 0.0
    return len(reply_grams & cand_grams) / len(reply_grams)


def adoption_check(reply: str, selected_candidates: Optional[Iterable[dict]]) -> dict:
    """估算最终回复采用了哪条候选；0.30 以上视为「明显采用」。"""
    candidates = list(selected_candidates or [])
    if not candidates:
        return {"selected_count": 0, "best_index": -1, "best_overlap": 0.0,
                "adopted": None, "per_candidate": []}

    per = []
    best_index, best_overlap = -1, 0.0
    for index, candidate in enumerate(candidates):
        text = "".join(str(line) for line in (candidate.get("lines") or []))
        score = _overlap(reply, text)
        per.append({"index": index, "overlap": round(score, 3)})
        if score > best_overlap:
            best_index, best_overlap = index, score
    return {
        "selected_count": len(candidates),
        "best_index": best_index,
        "best_overlap": round(best_overlap, 3),
        "adopted": best_overlap >= 0.30,
        "per_candidate": per,
    }


_QUESTION_ENDINGS = ("？", "?", "呀", "呢", "吗", "啊")


def _question_like(text: str) -> bool:
    return str(text or "").strip().endswith(_QUESTION_ENDINGS)


def chat_rhythm(messages, reply: str) -> dict:
    """按聊天记录数自己最近连续问了几句，并判断本轮是否遵守了 3 连问上限。"""
    history_question_turns = 0
    self_messages = [
        m for m in (messages or [])
        if str(m.get("role") or "").strip() == "self"
    ]
    for message in reversed(self_messages):
        if _question_like(message.get("content")):
            history_question_turns += 1
        else:
            break
    reply_is_question = _question_like(reply)
    forced = history_question_turns >= 3
    return {
        "history_question_turns": history_question_turns,
        "reply_is_question": reply_is_question,
        "forced_statement": bool(forced and not reply_is_question),
        "violation": "question_cap_exceeded" if forced and reply_is_question else None,
    }


def analyze_reply(reply: str, selected_candidates, messages) -> dict:
    """一次性生成链路需要的风格、采用度和聊天节奏结果。"""
    return {
        "style": style_check(reply),
        "adoption": adoption_check(reply, selected_candidates),
        "chat_rhythm": chat_rhythm(messages, reply),
    }