# -*- coding: utf-8 -*-
"""发送前门禁与候选过滤（本地启发式，不调用模型）。

解决的问题：
- 未线下见面就提“一起做饭 / 来我家 / 被窝”等私密场景；
- 对方刚说生病、不想出门、软拒绝，候选/回复仍在推进邀约；
- 对方直接问“你是不是 AI”，继续自动回复会越描越黑。
"""
from __future__ import annotations

import re
from typing import Iterable, Optional

# 私密空间 / 高亲密度暗示：未见面阶段一律不主动提。
_PRIVATE_SPACE_RE = re.compile(
    r"(一起做饭|来我家|去我家|我家|你家|来我房间|到我房间|被窝|开门|"
    r"抱抱|抱一下|亲一个|亲亲|宝贝|老婆|老公|同居)"
)

# 邀约/推进类表达，用于“对方刚软拒绝/生病时不要继续推”的判断。
_INVITE_RE = re.compile(
    r"(下次一起|一起去|一起吃|一起玩|一起做|一起出去|一起约|约你|约会|"
    r"出来玩|见面|周末见|带你吃|请你吃)"
)

_AI_SUSPICION_RE = re.compile(
    r"(人工智能|AI\b|机器人|是不是真人|是真人吗|你是真人|你是不是人|"
    r"chatgpt|gpt|大模型|自动回复|语音助手)",
    re.IGNORECASE,
)

_SOFT_REFUSAL_RE = re.compile(
    r"(那个…|那个\.\.\.|再说吧|再看看|最近不行|最近不能|不太想|不想出门|"
    r"等以后|有缘|到时候再说|不方便|算了|改天吧)"
)

_ILLNESS_RE = re.compile(r"(感冒|发烧|生病|不舒服|头疼|喉咙|咳嗽|难受|来例假|姨妈)")

_QUESTION_HINT_RE = re.compile(
    r"(？|\?|吗|呢|什么|哪|怎么|为什么|多少|谁|几点|几个|多久|多远|要不要|是不是|有没有)"
)

_GENERIC_ACK_RE = re.compile(
    r"^(嗯+|好+|哈+|行|是啊|哦+|好吧|可以|知道了|收到)[。！!，,、…\s]*$"
)

_AGE_RE = re.compile(r"(\d{1,2})\s*岁")
_CITY_STATEMENT_RE = re.compile(r"我(?:住在|家在|来自)([一-鿿]{2,4})")
_CITY_PERSON_RE = re.compile(r"我是([一-鿿]{2,4})人")


def _bigrams(text: str) -> set:
    text = str(text or "")
    return {text[i:i + 2] for i in range(max(0, len(text) - 1))}


def _overlap(reply: str, other: str) -> float:
    a = _bigrams(reply)
    if not a:
        return 0.0
    b = _bigrams(other)
    if not b:
        return 0.0
    return len(a & b) / len(a)


def detect_ai_suspicion(text: str) -> bool:
    """对方是否在试探“你是不是 AI/机器人/真人”。"""
    return bool(_AI_SUSPICION_RE.search(str(text or "")))


def _met(state: dict) -> Optional[bool]:
    stage = (state or {}).get("stage") or {}
    met = stage.get("met")
    return met if isinstance(met, bool) else None


def _recent_soft_refusal(state: dict, latest_other: str) -> bool:
    if _SOFT_REFUSAL_RE.search(str(latest_other or "")):
        return True
    # 状态里记录过边界/软拒绝，且最近一次邀约回应是迟疑/拒绝
    stage = (state or {}).get("stage") or {}
    resp = str(stage.get("last_invite_response") or "")
    if _SOFT_REFUSAL_RE.search(resp):
        return True
    return bool((state or {}).get("boundaries"))


def _illness(state: dict, latest_other: str) -> bool:
    if _ILLNESS_RE.search(str(latest_other or "")):
        return True
    for fact in (state or {}).get("facts") or []:
        if fact.get("key") == "health" and _ILLNESS_RE.search(str(fact.get("value") or "")):
            return True
    return False


def detect_fact_conflict(reply: str, state: dict) -> list:
    """检查回复是否与账本里 explicit 的事实/自我声明冲突。

    保守规则：只认“我住在X / 我家在X / 我是X人 / 我N岁”这类明确表述，
    以及“不是/没有 + 已声明内容”的否定；宁可漏报，不误杀。
    """
    text = str(reply or "")
    reasons = []
    facts = {
        str(f.get("key")): f
        for f in (state or {}).get("facts") or []
        if isinstance(f, dict) and f.get("confidence") == "explicit"
    }

    age = facts.get("age")
    if age:
        said = _AGE_RE.search(text)
        known = re.search(r"\d{1,2}", str(age.get("value") or ""))
        if said and known and said.group(1) != known.group(0):
            reasons.append("fact_conflict_age")

    city = facts.get("city")
    if city:
        known = re.sub(r"(市|人|的)$", "", str(city.get("value") or "").strip())
        for pattern in (_CITY_STATEMENT_RE, _CITY_PERSON_RE):
            said = pattern.search(text)
            if said:
                got = re.sub(r"(市|人|的)$", "", said.group(1))
                if known and got and got not in known and known not in got:
                    reasons.append("fact_conflict_city")
                break

    for claim in (state or {}).get("self_claims") or []:
        value = str((claim or {}).get("value") or "").strip()
        if len(value) < 2:
            continue
        if value in text and re.search(r"(没有|没|不是|不)\s*" + re.escape(value), text):
            reasons.append("fact_self_claim_denied")
            break

    return reasons


def check_reply(reply: str, state: dict, latest_other: str = "",
                recent_self: Optional[list] = None) -> dict:
    """检查最终回复是否可以发送。返回 {ok, reasons, ...}。"""
    text = str(reply or "")
    reasons = []
    met = _met(state)

    if _PRIVATE_SPACE_RE.search(text) and met is not True:
        reasons.append("private_space_before_meeting")

    if _INVITE_RE.search(text) and _recent_soft_refusal(state, latest_other):
        reasons.append("invite_after_soft_refusal")

    if _INVITE_RE.search(text) and _illness(state, latest_other):
        reasons.append("invite_while_sick")

    # G1：对方明确在问，却只回了一个“嗯/好/哈哈”这类空反应。
    if (latest_other and _QUESTION_HINT_RE.search(str(latest_other))
            and _GENERIC_ACK_RE.match(text.strip())):
        reasons.append("latest_question_unanswered")

    # G2：复读自己最近说过的话（二元组重叠 >= 0.85）。
    repeat_score = 0.0
    for prev in (recent_self or [])[-3:]:
        repeat_score = max(repeat_score, _overlap(text, str(prev or "")))
        if repeat_score >= 0.85:
            break
    if len(re.sub(r"\s+", "", text)) >= 2 and repeat_score >= 0.85:
        reasons.append("repeat_self")

    # G3（开关控制）：与账本 explicit 事实/自我声明冲突。
    try:
        from ai.context_builder import fact_guard_enabled
        if fact_guard_enabled():
            reasons.extend(detect_fact_conflict(text, state))
    except Exception:
        pass

    return {
        "ok": not reasons,
        "reasons": reasons,
        "met": met,
        "private_space": bool(_PRIVATE_SPACE_RE.search(text)),
        "invite": bool(_INVITE_RE.search(text)),
        "repeat_score": round(repeat_score, 3),
        "latest_is_question": bool(latest_other and _QUESTION_HINT_RE.search(str(latest_other))),
    }


def filter_candidates(candidates: Iterable[dict], state: dict,
                      latest_other: str = "") -> tuple:
    """按阶段/边界过滤候选；返回 (kept, dropped)。

    候选结构：{"lines": [...], "score": 0.86, ...}
    """
    kept, dropped = [], []
    met = _met(state)
    soft_refusal = _recent_soft_refusal(state, latest_other)
    sick = _illness(state, latest_other)

    for cand in candidates or []:
        lines = [str(x or "") for x in (cand.get("lines") or [])]
        text = "".join(lines)
        reasons = []
        if _PRIVATE_SPACE_RE.search(text) and met is not True:
            reasons.append("private_space_before_meeting")
        if _INVITE_RE.search(text) and soft_refusal:
            reasons.append("invite_after_soft_refusal")
        if _INVITE_RE.search(text) and sick:
            reasons.append("invite_while_sick")
        if reasons:
            item = dict(cand)
            item["gate_dropped"] = reasons
            dropped.append(item)
        else:
            kept.append(cand)

    return kept, dropped


def stage_warning_for_prompt(state: dict, latest_other: str = "") -> str:
    """生成一段“本轮硬性约束”，在不满足发送条件时追加到 system prompt。"""
    warnings = []
    met = _met(state)
    if met is not True:
        warnings.append("你们还没有线下见过面：不要提“一起做饭 / 来我家 / 去你家 / 被窝 / 开门 / 抱抱 / 亲亲 / 宝贝”等私密或高亲密度内容。")
    if _recent_soft_refusal(state, latest_other):
        warnings.append("对方最近表达过迟疑或软拒绝：本轮不要再次邀约、不要追问她哪天有空；先接住她的话，必要时给退路。")
    if _illness(state, latest_other):
        warnings.append("对方正在生病或身体不舒服：先关心，不要约她出门或做需要她配合的事。")
    if not warnings:
        return ""
    return "【本轮硬性约束】\n" + "\n".join(f"- {w}" for w in warnings) + "\n请在不违反这些约束的前提下回复。"