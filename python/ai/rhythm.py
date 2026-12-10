# -*- coding: utf-8 -*-
"""本地节奏统计。

把“连续追问几条 / 同一话题说了几条”从模型自己数，改成代码统计后
以确定结论注入提示词。默认关闭（`context_rhythm_from_code`）。
"""
from __future__ import annotations

import re
from typing import List

_STOP_BIGRAMS = {
    "哈哈", "什么", "怎么", "今天", "感觉", "我们", "你们", "你是", "我是",
    "不是", "这个", "那个", "可以", "真的", "就是", "还是", "有点", "没有",
    "一个", "现在", "时候", "知道", "觉得", "因为", "所以", "但是", "如果",
    "这么", "那么", "其实", "不过", "然后", "已经", "自己", "一下", "一点",
}

_QUESTION_RE = re.compile(
    r"(？|\?|吗|呢|什么|怎么|为什么|哪|多少|谁|几点|多久|"
    r"要不要|是不是|有没有|好不好|行不行|对吧|是吧)"
)


def _bigrams(text: str) -> set:
    clean = re.sub(r"[^一-鿿A-Za-z0-9]", "", str(text or ""))
    return {clean[i:i + 2] for i in range(max(0, len(clean) - 1))} - _STOP_BIGRAMS


def _is_question(text: str) -> bool:
    return bool(_QUESTION_RE.search(str(text or "")))


def analyze_rhythm(messages: List[dict], window: int = 6) -> dict:
    """统计最近自己发言的连续提问数与话题重复度。"""
    self_texts = [
        str(m.get("content") or "").strip()
        for m in (messages or [])
        if str(m.get("role", "")) == "self" and str(m.get("content") or "").strip()
    ][-window:]

    consecutive_questions = 0
    for text in reversed(self_texts):
        if _is_question(text):
            consecutive_questions += 1
        else:
            break

    topic_streak = 0
    topic_keywords: List[str] = []
    last3 = self_texts[-3:]
    if len(last3) == 3:
        sets = [_bigrams(t) for t in last3]
        common = set.intersection(*sets)
        if len(common) >= 2:
            topic_streak = 3
            topic_keywords = sorted(common)[:3]
        else:
            common2 = sets[1] & sets[2]
            if len(common2) >= 2:
                topic_streak = 2
                topic_keywords = sorted(common2)[:3]

    return {
        "recent_self_count": len(self_texts),
        "consecutive_questions": consecutive_questions,
        "topic_streak": topic_streak,
        "topic_keywords": topic_keywords,
    }


def build_rhythm_directive(analysis: dict) -> str:
    """把统计结论写成直接可执行的指令。"""
    questions = int((analysis or {}).get("consecutive_questions") or 0)
    streak = int((analysis or {}).get("topic_streak") or 0)
    keywords = "、".join((analysis or {}).get("topic_keywords") or []) or "无"
    return "\n".join([
        "【话题节奏（系统已统计，不要自行重数）】",
        f"- 你最近连续提问 {questions} 条；同一话题连续 {streak} 条（关键词：{keywords}）。",
        "- 连续提问 ≥3 → 本轮必须用陈述句，一条消息最多一个问号。",
        "- 同一话题 ≥3 → 本轮必须换话题：从她最后一句的关键词、你们刚聊过的事"
        "或当前场景里找桥，一次只换一个，不要凭空跳。",
        "【聊天节奏】",
        "- 如果最近 2 条以上都在聊她的事，下一条切到聊我这边"
        "（你自己的具体小事/状态/看法），再下一条聊你们（共同点/一起做的事/计划）。",
        "- 按 她→我→我们 轮换，每类 1–2 条；没有共同上下文时不要硬聊“你们”。",
    ])