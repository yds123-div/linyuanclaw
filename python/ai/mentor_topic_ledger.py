# -*- coding: utf-8 -*-
"""恋爱军师话题账本。

按联系人记录：
- 上一轮自己用的是哪一类：她 / 我 / 我们 / 其他
- 同一类连续说了几条
- 当前具体话题是什么，连续说了几条

回复生成前把账本注入提示词；发送成功后更新。
只做轻量启发式判断，最终取舍仍由模型结合上下文决定。
"""
import json
import logging
from pathlib import Path
from typing import Dict

logger = logging.getLogger("mentor_topic_ledger")

STATE_FILE = "mentor_topic_state.json"
CATEGORY_ORDER = ("her", "me", "us", "other")
CATEGORY_LABELS = {"her": "她", "me": "我", "us": "我们", "other": "其他"}
RECENT_LIMIT = 6
TOPIC_WINDOW = 4

# 话题关键词：命中第一个词作为当前话题；同义词归并
TOPIC_KEYWORDS = (
    "洗漱", "洗澡", "刷牙", "洗脸",
    "早餐", "早饭", "午餐", "午饭", "晚餐", "晚饭",
    "夜宵", "宵夜", "吃饭", "外卖", "馄饨", "烧烤", "火锅", "奶茶", "咖啡",
    "上班", "下班", "加班", "工作", "开会", "上课", "下课", "学习", "考试",
    "睡觉", "午睡", "躺平", "躺床上", "起床",
    "刷手机", "短视频", "抖音", "游戏", "打游戏", "追剧", "看剧", "电影",
    "出门", "回家", "路上", "地铁", "公交", "开车",
    "健身", "跑步", "运动", "天气", "下雨", "下雪", "月亮", "星星",
)
TOPIC_ALIASES = {
    "洗澡": "洗漱", "刷牙": "洗漱", "洗脸": "洗漱",
    "早饭": "早餐", "午饭": "午餐", "晚饭": "晚餐", "宵夜": "夜宵",
    "躺床上": "躺平", "短视频": "刷手机", "抖音": "刷手机",
    "打游戏": "游戏", "追剧": "看剧",
    "下雨": "天气", "下雪": "天气",
}


def _state_path() -> Path:
    from config_manager import get_user_data_dir
    return get_user_data_dir() / STATE_FILE


def _load_all() -> Dict[str, dict]:
    try:
        raw = _state_path().read_text(encoding="utf-8")
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as exc:
        logger.warning("话题账本读取失败: %s", exc)
        return {}


def _save_all(state: Dict[str, dict]) -> None:
    try:
        path = _state_path()
        path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.warning("话题账本保存失败: %s", exc)


def classify_category(text: str) -> str:
    """粗略判断这句话属于 她/我/我们/其他 哪一类。"""
    text = str(text or "")
    if any(word in text for word in ("我们", "咱们", "咱俩", "一起")):
        return "us"
    if "你" in text or "您" in text:
        return "her"
    if "我" in text or "咱" in text:
        return "me"
    return "other"


def extract_topic(text: str) -> str:
    text = str(text or "")
    for keyword in TOPIC_KEYWORDS:
        if keyword in text:
            return TOPIC_ALIASES.get(keyword, keyword)
    return ""


def record_reply(contact_name: str, text: str) -> dict:
    """记录一条已发送的自己消息，返回更新后的状态。"""
    if not contact_name or not str(text or "").strip():
        return {}
    state = _load_all()
    item = dict(state.get(contact_name) or {})

    category = classify_category(text)
    topic = extract_topic(text)

    recent = list(item.get("recent") or [])
    recent.append({
        "category": category,
        "topic": topic,
        "text": str(text)[:80],
    })
    recent = recent[-RECENT_LIMIT:]

    # 同类别连续条数：从最后一条往前数
    category_turns = 0
    for entry in reversed(recent):
        if entry.get("category") == category:
            category_turns += 1
        else:
            break

    # 同一话题看最近 TOPIC_WINDOW 条，不要求严格连续
    current_topic = topic or item.get("current_topic", "")
    if current_topic:
        window = recent[-TOPIC_WINDOW:]
        topic_turns = sum(
            1 for entry in window if entry.get("topic") == current_topic
        )
    else:
        topic_turns = 0

    item.update({
        "last_category": category,
        "category_turns": category_turns,
        "current_topic": current_topic,
        "topic_turns": topic_turns,
        "recent": recent,
        "last_text": str(text)[:80],
    })
    state[contact_name] = item
    _save_all(state)
    return item


def _next_category(category: str) -> str:
    if category not in CATEGORY_ORDER:
        return "her"
    idx = CATEGORY_ORDER.index(category)
    return CATEGORY_ORDER[(idx + 1) % len(CATEGORY_ORDER)]


def build_hint(contact_name: str) -> str:
    """生成注入提示词的【本轮话题状态】。"""
    item = _load_all().get(contact_name) or {}
    if not item:
        return (
            "【本轮话题状态】暂无记录。\n"
            "按 她→我→我们→其他 的节奏，每类 1–2 条后换；"
            "同一件具体话题最多连续说 3 条。"
        )

    category = item.get("last_category", "")
    category_turns = int(item.get("category_turns", 0) or 0)
    topic = item.get("current_topic", "")
    topic_turns = int(item.get("topic_turns", 0) or 0)

    lines = ["【本轮话题状态】"]
    if category in CATEGORY_LABELS:
        lines.append(
            f"上一类：{CATEGORY_LABELS[category]}，已连续 {category_turns} 条。"
        )
        if category_turns >= 2:
            lines.append(
                f"本轮换到下一类：{CATEGORY_LABELS[_next_category(category)]}，"
                "不要再用同一类。"
            )
    if topic:
        lines.append(f"当前话题：{topic}，已连续 {topic_turns} 条。")
        if topic_turns >= 3:
            lines.append(f"本轮必须换话题，禁止再提“{topic}”。")
        elif topic_turns == 2:
            lines.append("这个话题最多再一条，下一条要换。")
    lines.append("先回答她最后一句，再按轮换开新话题；不要输出这段状态。")
    return "\n".join(lines)