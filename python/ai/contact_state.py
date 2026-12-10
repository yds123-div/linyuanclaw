# -*- coding: utf-8 -*-
"""联系人长期记忆 / 事实账本（P1）。

目标不是保存整份聊天，而是把“会影响后续回复”的少量事实固化下来：
- 对方明确说过的稳定信息（城市、学生/上班、健康、作息、重要日期）
- 未解决的问题 / 未答复的邀约 / 软拒绝
- 双方承诺
- 关系阶段（是否线下见过、最近一次邀约及回应）
- 机器人自己已经说过的具体事实（避免前后矛盾）
- 一份很短的滚动摘要

每 N 轮由小模型更新一次；更新失败时保留旧状态，不影响主流程。
"""

import json
import logging
import re
import ssl
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib import request, error

from config_manager import get_user_data_dir

logger = logging.getLogger("contact_state")

_STATE_FILE = get_user_data_dir() / "contact_states.json"
_LOCK = threading.RLock()
_STATES = {}
_LOADED = False

_MAX_FACTS = 24
_MAX_LOOPS = 12
_MAX_BOUNDARIES = 12
_MAX_COMMITMENTS = 12
_MAX_SELF_CLAIMS = 16

_EXTRACT_SYSTEM = (
    "你是长期聊天记忆抽取器。只输出 JSON，不要输出解释、markdown 或代码块。"
    "你的任务是把最近对话里“以后还会用到”的事实压缩成结构化状态。"
)

_EXTRACT_USER = """【已有状态（JSON）】
{state}

【最近对话（按时间顺序；【我的回复】= 机器人自己说的话，其余=对方说的话）】
{transcript}

请输出一个 JSON 对象，字段如下：
{{
  "facts": [
    {{"key": "city|occupation|student|health|availability|age|name|schedule|other",
      "value": "简短事实", "confidence": "explicit|inferred", "source": "对话原话"}}
  ],
  "self_claims": [
    {{"key": "occupation|city|schedule|plan|other",
      "value": "机器人自己在对话里说过的具体事实", "source": "对话原话"}}
  ],
  "open_loops": [
    {{"type": "question|invitation|promise", "text": "尚未解决的事",
      "status": "open|declined|resolved"}}
  ],
  "boundaries": ["对方明确或半明确表达的边界/软拒绝/不适"],
  "commitments": ["双方明确答应过的事"],
  "topics": {{"话题": 次数}},
  "stage": {{"met": true|false|null, "last_invite": "最近一次邀约", "last_invite_response": "对方的回应"}},
  "summary": "1-2 句关系状态摘要，只写有依据的内容"
}}

抽取规则（必须遵守）：
1. 只写对话里有依据的内容；没有依据就留空，不要猜。
2. 对方明确说过的 confidence=explicit；从上下文合理推出的 confidence=inferred。
3. facts 只记录“对方”的信息；self_claims 只记录“我（机器人）”说过的事实。
4. 不要编造姓名、住址、单位、年龄、收入、家庭等隐私信息。
5. open_loops 只记录仍可能影响下一轮的事：她问了但没答的问题、邀约、承诺。
6. 对方说“那个…”“再看看”“最近不行”“不太想出门”这类话，优先记入 boundaries，不要当成明确拒绝或明确同意。
7. 不要因为对方礼貌就推断“met=true”；没有明确线下见面就写 false 或 null。
"""


def _ensure_loaded():
    global _LOADED
    if _LOADED:
        return
    with _LOCK:
        if _LOADED:
            return
        try:
            if _STATE_FILE.exists():
                data = json.loads(_STATE_FILE.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    _STATES.update(data)
        except Exception as exc:
            logger.warning("加载联系人状态失败: %s", exc)
        _LOADED = True


def _save_locked():
    try:
        tmp = _STATE_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(_STATES, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(_STATE_FILE)
    except Exception as exc:
        logger.warning("保存联系人状态失败: %s", exc)


def get_state(contact: str) -> dict:
    _ensure_loaded()
    with _LOCK:
        return dict(_STATES.get(contact) or {})


def save_state(contact: str, state: dict) -> dict:
    _ensure_loaded()
    if not contact:
        return {}
    with _LOCK:
        _STATES[contact] = state
        _save_locked()
    return state


def clear_state(contact: str):
    _ensure_loaded()
    with _LOCK:
        if contact in _STATES:
            del _STATES[contact]
            _save_locked()


def _clean_text(value, limit: int = 120) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]


def _dedupe_append(items: list, value, limit: int):
    value = _clean_text(value)
    if not value:
        return
    if any(_clean_text(x) == value for x in items):
        return
    items.append(value)
    del items[:-limit]


def _merge_facts(existing: list, incoming: list) -> list:
    """explicit 覆盖 inferred；同 key 只保留一条。

    P0：记录 updated_at 与上一次值（previous），用于发现改口。
    新 explicit 总是覆盖旧 explicit；inferred 仍不覆盖 explicit，但记录冲突。
    """
    now = datetime.now().isoformat(timespec="seconds")
    merged = []
    by_key = {}
    for item in existing or []:
        if not isinstance(item, dict):
            continue
        key = _clean_text(item.get("key")) or "other"
        by_key[key] = {
            "key": key,
            "value": _clean_text(item.get("value")),
            "confidence": item.get("confidence") or "inferred",
            "source": _clean_text(item.get("source"), 160),
            "updated_at": item.get("updated_at") or "",
            "previous": list(item.get("previous") or [])[-1:],
        }
    for item in incoming or []:
        if not isinstance(item, dict):
            continue
        key = _clean_text(item.get("key")) or "other"
        value = _clean_text(item.get("value"))
        if not value:
            continue
        confidence = item.get("confidence") or "inferred"
        old = by_key.get(key)
        if old and old.get("confidence") == "explicit" and confidence != "explicit":
            if value != old.get("value"):
                logger.info(
                    "事实冲突（保留 explicit）: key=%s old=%s new=%s",
                    key, old.get("value"), value,
                )
            continue
        if old and old.get("value") == value:
            # 值没变：保留首次记录时间，必要时升级置信度/来源。
            if confidence == "explicit":
                old["confidence"] = "explicit"
            if item.get("source"):
                old["source"] = _clean_text(item.get("source"), 160)
            continue
        previous = list(old.get("previous") or []) if old else []
        if old and old.get("value"):
            previous = [{
                "value": old.get("value"),
                "confidence": old.get("confidence"),
                "updated_at": old.get("updated_at") or "",
            }]
        by_key[key] = {
            "key": key,
            "value": value,
            "confidence": "explicit" if confidence == "explicit" else "inferred",
            "source": _clean_text(item.get("source"), 160),
            "updated_at": now,
            "previous": previous[-1:],
        }
    for key in list(by_key)[-_MAX_FACTS:]:
        merged.append(by_key[key])
    return merged


def _merge_self_claims(existing: list, incoming: list) -> list:
    merged = []
    seen = set()
    for item in (existing or []) + (incoming or []):
        if not isinstance(item, dict):
            continue
        key = _clean_text(item.get("key")) or "other"
        value = _clean_text(item.get("value"))
        if not value:
            continue
        sig = (key, value)
        if sig in seen:
            continue
        seen.add(sig)
        merged.append({
            "key": key,
            "value": value,
            "source": _clean_text(item.get("source"), 160),
        })
    return merged[-_MAX_SELF_CLAIMS:]


def _merge_loops(existing: list, incoming: list) -> list:
    loops = []
    index = {}
    for item in existing or []:
        if not isinstance(item, dict):
            continue
        text = _clean_text(item.get("text"), 160)
        if not text:
            continue
        entry = {
            "type": _clean_text(item.get("type")) or "question",
            "text": text,
            "status": item.get("status") or "open",
        }
        index[text] = len(loops)
        loops.append(entry)
    for item in incoming or []:
        if not isinstance(item, dict):
            continue
        text = _clean_text(item.get("text"), 160)
        if not text:
            continue
        entry = {
            "type": _clean_text(item.get("type")) or "question",
            "text": text,
            "status": item.get("status") or "open",
        }
        if text in index:
            loops[index[text]] = entry
        else:
            index[text] = len(loops)
            loops.append(entry)
    return loops[-_MAX_LOOPS:]


def _merge_topics(existing: dict, incoming: dict) -> dict:
    merged = {}
    for source in (existing or {}, incoming or {}):
        if not isinstance(source, dict):
            continue
        for key, value in source.items():
            key = _clean_text(key, 20)
            if not key:
                continue
            try:
                count = int(value)
            except (TypeError, ValueError):
                continue
            merged[key] = max(merged.get(key, 0), count)
    # 只保留前 15 个高频话题
    return dict(sorted(merged.items(), key=lambda kv: kv[1], reverse=True)[:15])


def _parse_json(text: str) -> dict:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        text = text[start:end + 1]
    return json.loads(text)


def _ssl_ctx():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl._create_unverified_context()


def _extract_state_with_llm(api_key: str, model: str, base_url: str,
                            state: dict, transcript: str) -> Optional[dict]:
    if not api_key or not transcript:
        return None
    base = (base_url or "").strip()
    if not base:
        return None
    if not base.rstrip("/").endswith("/chat/completions"):
        base = base.rstrip("/") + "/chat/completions"
    prompt = _EXTRACT_USER.format(
        state=json.dumps(state or {}, ensure_ascii=False)[:3500],
        transcript=transcript[-8000:],
    )
    payload = {
        "model": model or "qwen-plus",
        "messages": [
            {"role": "system", "content": _EXTRACT_SYSTEM},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.1,
        "max_tokens": 900,
    }
    req = request.Request(
        base,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    try:
        with request.urlopen(req, timeout=30, context=_ssl_ctx()) as resp:
            body = resp.read().decode("utf-8", errors="ignore")
        data = json.loads(body)
        content = data["choices"][0]["message"]["content"]
        parsed = _parse_json(content)
        return parsed if isinstance(parsed, dict) else None
    except Exception as exc:
        logger.warning("状态抽取失败: %s", exc)
        return None


def _merge_state(contact: str, old: dict, incoming: dict) -> dict:
    now = datetime.now().isoformat(timespec="seconds")
    state = dict(old or {})
    state["contact"] = contact
    state["facts"] = _merge_facts(old.get("facts"), incoming.get("facts"))
    state["self_claims"] = _merge_self_claims(old.get("self_claims"), incoming.get("self_claims"))
    state["open_loops"] = _merge_loops(old.get("open_loops"), incoming.get("open_loops"))
    state["boundaries"] = list(old.get("boundaries") or [])
    for item in incoming.get("boundaries") or []:
        _dedupe_append(state["boundaries"], item, _MAX_BOUNDARIES)
    state["commitments"] = list(old.get("commitments") or [])
    for item in incoming.get("commitments") or []:
        _dedupe_append(state["commitments"], item, _MAX_COMMITMENTS)
    state["topics"] = _merge_topics(old.get("topics"), incoming.get("topics"))

    stage = dict(old.get("stage") or {})
    incoming_stage = incoming.get("stage") or {}
    if isinstance(incoming_stage, dict):
        if incoming_stage.get("met") in (True, False):
            stage["met"] = bool(incoming_stage.get("met"))
        elif "met" not in stage:
            stage["met"] = None
        last_invite = _clean_text(incoming_stage.get("last_invite"), 160)
        if last_invite:
            stage["last_invite"] = last_invite
        last_resp = _clean_text(incoming_stage.get("last_invite_response"), 160)
        if last_resp:
            stage["last_invite_response"] = last_resp
    if stage.get("first_contact") is None and old.get("first_seen_at"):
        stage["first_contact"] = old.get("first_seen_at")
    stage["updated_at"] = now
    state["stage"] = stage

    summary = _clean_text(incoming.get("summary"), 300)
    if summary:
        state["summary"] = summary
    state["updated_at"] = now
    state["version"] = 1
    return state


def build_state_prompt(contact: str) -> str:
    """把结构化记忆格式化为 prompt 片段；没有状态时返回空字符串。"""
    state = get_state(contact)
    if not state:
        return ""

    lines = ["【长期记忆（结构化，来自历史对话；不确定的字段不要当事实说）】"]
    facts = state.get("facts") or []
    if facts:
        fact_lines = []
        for item in facts:
            label = {
                "city": "城市", "occupation": "职业", "student": "学生/上课",
                "health": "健康", "availability": "空闲时间", "age": "年龄",
                "name": "称呼", "schedule": "作息",
            }.get(item.get("key"), item.get("key") or "其他")
            conf = "明确" if item.get("confidence") == "explicit" else "推断"
            fact_lines.append(f"- {label}: {item.get('value')}（{conf}）")
        lines.append("对方已知信息：\n" + "\n".join(fact_lines))

    self_claims = state.get("self_claims") or []
    if self_claims:
        claim_lines = [f"- {c.get('key')}: {c.get('value')}" for c in self_claims]
        lines.append(
            "你（我）之前对她说过的事实（必须保持一致，不要改口或新增未记录的具体信息）：\n"
            + "\n".join(claim_lines)
        )

    stage = state.get("stage") or {}
    stage_bits = []
    if stage.get("first_contact"):
        stage_bits.append(f"初次接触: {stage['first_contact']}")
    met = stage.get("met")
    if met is True:
        stage_bits.append("已线下见过面")
    elif met is False:
        stage_bits.append("尚未线下见面")
    else:
        stage_bits.append("线下见面情况未确认")
    if stage.get("last_invite"):
        resp = stage.get("last_invite_response") or "未回应"
        stage_bits.append(f"最近一次邀约: {stage['last_invite']}（回应: {resp}）")
    if stage_bits:
        lines.append("关系阶段：\n" + "\n".join(f"- {b}" for b in stage_bits))

    loops = [x for x in (state.get("open_loops") or []) if x.get("status") == "open"]
    if loops:
        lines.append(
            "尚未解决的事（回复时要接住，不要假装已经解决了）：\n"
            + "\n".join(f"- [{x.get('type')}] {x.get('text')}" for x in loops)
        )

    if state.get("boundaries"):
        lines.append(
            "对方的边界/软拒绝/不适（不要硬推，必要时先降级）：\n"
            + "\n".join(f"- {x}" for x in state["boundaries"])
        )

    if state.get("commitments"):
        lines.append(
            "双方承诺（后续可自然提起，但不要催）：\n"
            + "\n".join(f"- {x}" for x in state["commitments"])
        )

    topics = state.get("topics") or {}
    if topics:
        top = list(topics.items())[:5]
        lines.append(
            "最近高频话题（同一话题已经聊很多轮时，换话题要有桥，不要重复）：\n"
            + "、".join(f"{k}×{v}" for k, v in top)
        )

    if state.get("summary"):
        lines.append("关系摘要：\n" + state["summary"])

    lines.append(
        "使用规则：\n"
        "- 标注“明确”的才可以直接当事实说；“推断”的不要说得像确定事实。\n"
        "- 不要编造记忆里没有的个人信息（姓名/住址/单位/收入/家庭）。\n"
        "- 对方刚表达不适、拒绝、生病或距离障碍时，先接住，不要继续推进邀约。\n"
        "- “我们”只在她给出明确绿灯后使用；没有线下见过面，不要提来家里/一起做饭/被窝这类私密场景。"
    )
    return "\n\n".join(lines)


def maybe_update_state(contact: str, *, api_key: str, model: str = "",
                       base_url: str = "", is_group: bool = False,
                       force: bool = False) -> dict:
    """每 N 轮更新一次；没有状态时立即建。返回更新后的状态。

    注意：这个函数可能发起一次 LLM 请求，调用方应放在后台线程里。
    """
    if not contact:
        return {}
    from ai.chat_memory import get_messages_for_contact, format_transcript

    old = get_state(contact)
    turn_count = int(old.get("turn_count") or 0) + 1
    try:
        from config_manager import get_config
        every = int((get_config() or {}).get("context_state_update_every", 3) or 3)
    except Exception:
        every = 6
    if not force and old.get("facts") and turn_count % max(1, every) != 0:
        old["turn_count"] = turn_count
        return save_state(contact, old)

    # 首次/强制回填时尽量多看历史；日常更新只看最近一段，靠旧账本延续。
    limit = 200 if (force or not old.get("facts")) else 40
    messages = get_messages_for_contact(contact, limit=limit, is_group=is_group)
    transcript = format_transcript(messages, is_group=is_group)
    if not transcript:
        return old

    incoming = _extract_state_with_llm(api_key, model, base_url, old, transcript)
    if not incoming:
        old["turn_count"] = turn_count
        return save_state(contact, old)

    if not old.get("first_seen_at"):
        old["first_seen_at"] = messages[0].get("timestamp") if messages else ""
    merged = _merge_state(contact, old, incoming)
    merged["turn_count"] = turn_count
    merged["last_state_update_at"] = datetime.now().isoformat(timespec="seconds")
    if messages:
        merged["covers_until_msg_id"] = messages[-1].get("id") or merged.get("covers_until_msg_id") or ""
    return save_state(contact, merged)