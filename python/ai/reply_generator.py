# -*- coding: utf-8 -*-
"""
回复生成模块
- 基于当前窗口可见消息生成回复
- 可按配置拼接联系人历史上下文，提升连贯性
"""
import json
import logging
import random
import re
import socket
import ssl
import threading
import time
from typing import Dict, List, Optional
from urllib import request, error

def _ssl_ctx():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl._create_unverified_context()

logger = logging.getLogger("reply_generator")

# 默认值兜底（当调用方未传参时使用）
DEFAULT_SYSTEM_PROMPT = "你是一个友好的 AI 助手，请用自然、简洁的中文回复。"
DEFAULT_CHAT_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"

from ai.chat_memory import (
    build_identity_prompt,
    build_self_identity_prompt,
    format_transcript,
)
from ai.chat_modes import get_mode_system_prompt_addon, build_mode_context
from ai.context_builder import (
    build_reply_context,
    rhythm_from_code_enabled,
    unified_history_boundary_enabled,
)
from ai.rhythm import analyze_rhythm, build_rhythm_directive

from ai.token_stats_storage import get_current_stats, add_tokens as _add_chat_tokens

from core import tracing as _tracing


def _build_knowledge_reference(messages, is_group: bool = False) -> str:
    """按当前激活模式绑定的知识库检索参考资料。

    知识库只在模式绑定文件、且当前是私聊时生效；
    检索/索引异常时回退到所绑文件的全文截断，绝不阻断回复。
    """
    try:
        from ai.chat_modes import get_active_knowledge_files
        from ai.knowledge_retrieval import retrieve_for_mode
        files = get_active_knowledge_files()
        if not files:
            return ""
        return retrieve_for_mode(messages, is_group=is_group, filenames=files)
    except Exception as e:
        logger.error("知识库检索失败，回退全文: %s", e)
        try:
            from ai.chat_modes import get_active_knowledge_files
            from ai.knowledge_retrieval import fallback_content
            files = get_active_knowledge_files()
            text = fallback_content(files)
            if text:
                logger.info("知识库全文回退已注入，长度: %d 字符", len(text))
            return text
        except Exception as e2:
            logger.error("知识库全文回退失败: %s", e2)
            return ""




def get_chat_token_stats() -> dict:
    stats = get_current_stats()
    return {
        "chat_total_tokens": stats.get("chat_total_tokens", 0),
        "chat_input_tokens": stats.get("chat_input_tokens", 0),
        "chat_output_tokens": stats.get("chat_output_tokens", 0),
        "chat_call_count": stats.get("chat_call_count", 0),
    }


def reset_chat_token_stats() -> None:
    # 使用持久化存储的重置，会保存当前数据为历史记录
    from ai.token_stats_storage import reset_current as _reset_storage
    _reset_storage()


def _detect_message_language(text: str) -> str:
    """检测消息主要语言，返回 'english' 或 'chinese'"""
    if not text:
        return "chinese"
    chinese_chars = len(re.findall(r'[\u4e00-\u9fff]', text))
    english_chars = len(re.findall(r'[a-zA-Z]', text))
    if chinese_chars == 0 and english_chars > 0:
        return "english"
    if english_chars > 0 and english_chars >= chinese_chars * 3:
        return "english"
    return "chinese"


def _get_language_user_suffix(reply_language: str, auto_detected_lang: str = None) -> str:
    """
    生成追加到 user message 末尾的语言指令。
    中文模式不注入（零 token 消耗），只在 english 和 auto 模式注入。
    灵活规则：对方主动要求换语言时尊重对方。
    """
    if reply_language == "chinese":
        return ""  # 中文模式不注入，零消耗

    if reply_language == "english":
        return (
            "REPLY IN ENGLISH ONLY. This is a strict rule — your response must be in English.\n"
            "Exception: if the other person explicitly asks you to use Chinese, follow their request."
        )

    if reply_language == "auto":
        if auto_detected_lang == "english":
            return (
                "The other person is communicating in English. REPLY IN ENGLISH.\n"
                "If they switch back to Chinese, follow them."
            )
        # 中文则不注入，零消耗

    return ""


def _synonym_replace(text: str, hit_words: List[str], api_key: str,
                     model: Optional[str] = None, base_url: Optional[str] = None) -> str:
    """用 AI 将文本中的指定词替换为意思相近的表达"""
    words_str = "、".join(f"「{w}」" for w in hit_words)
    _prompt = (
        f"请将下面这段话中的{words_str}替换成意思相近的其他词语，保持句子通顺自然。\n"
        "要求：只返回替换后的文本，不要任何解释，不要加引号，保持原意不变。\n\n"
        f"原文：{text}"
    )
    _payload = {
        "model": model or "qwen-plus",
        "messages": [
            {"role": "system", "content": "你是一个文本润色助手，擅长在不改变原意的情况下替换敏感词语。只输出替换后的文本，不要任何多余内容。"},
            {"role": "user", "content": _prompt},
        ],
        "temperature": 0.3,
        "max_tokens": max(len(text) * 2, 200),
    }
    _req = request.Request(
        base_url or DEFAULT_CHAT_BASE_URL,
        data=json.dumps(_payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    try:
        with request.urlopen(_req, timeout=30, context=_ssl_ctx()) as _resp:
            _body = _resp.read().decode("utf-8")
        _data = json.loads(_body)
        _result = _data["choices"][0]["message"]["content"].strip().strip('"').strip("'").strip("「").strip("」")
        if _result:
            logger.info("违禁词近义替换成功，原文长度: %d → 替换后长度: %d", len(text), len(_result))
            return _result
    except Exception as e:
        logger.warning("违禁词近义替换失败，回退为星号替换: %s", e)
    # 回退：星号替换
    for word in hit_words:
        text = text.replace(word, "*" * len(word))
    return text


_NEGATIVE_MARKERS = (
    "神经", "不喜欢", "无语", "别这样", "别说了", "烦", "恶心",
    "讨厌", "滚", "不要",
)


def _negative_context(messages) -> bool:
    """最近几条对方消息里是否出现反感/拒绝信号。"""
    for message in (messages or [])[-8:]:
        if str(message.get("role", "")).strip() == "self":
            continue
        text = str(message.get("content", ""))
        if any(marker in text for marker in _NEGATIVE_MARKERS):
            return True
    return False


def _strip_trailing_period(text: str) -> str:
    """去掉整条回复结尾的句号（只处理末尾的“。”，不动中间标点和其余内容）。"""
    if not text:
        return text
    return re.sub(r'[。\s]+$', '', text)


def generate_reply(
    messages: List[Dict[str, str]],
    api_key: str,
    model: Optional[str] = None,
    base_url: Optional[str] = None,
    system_prompt: Optional[str] = None,
    contact_name: Optional[str] = None,
    enable_memory: bool = True,
    memory_max_context: int = 50,
    reply_language: str = "chinese",
    product_recommend_enabled: bool = False,
    products: Optional[List[Dict]] = None,
    max_chinese_reply_len: int = 2000,
    max_english_reply_len: int = 3000,
    is_group: bool = False,
    my_name: str = "",
    group_member_count: int = 0,
    temperature: Optional[float] = None,
    banned_words: Optional[List[str]] = None,
    banned_words_mode: str = "exact",
    banned_words_action: str = "star",
    reference_hint: Optional[Dict] = None,
    skill_core: Optional[str] = None,
    skill_reference: Optional[str] = None,
    context_messages: Optional[List[Dict[str, str]]] = None,
    context_max_messages: int = 50,
) -> Optional[str]:
    if not api_key or (not messages and not context_messages):
        return None

    prompt_lines = []
    group_members = set()
    for msg in (messages or [])[-20:]:
        role_val = msg.get("role", "other")
        content = str(msg.get("content", "")).strip()
        if not content:
            continue
        if role_val == "self":
            prompt_lines.append(f"我: {content}")
        else:
            sender = str(msg.get("sender", "")).strip()
            if is_group and sender:
                group_members.add(sender)
                prompt_lines.append(f"{sender}: {content}")
            else:
                prompt_lines.append(f"对方: {content}")

    # ===== 权威上下文 =====
    # 优先使用调用方传入的 context_messages（预览/模拟）；否则从记忆读取。
    # OCR 的原始窗口顺序不直接进入 prompt，避免“最新消息被排到最前面”。
    # 统一由 ai.context_builder 构造，两条生成路径共用同一套预算/截断逻辑。
    _ctx = None
    canonical_messages = None
    transcript = ""
    latest_other = ""
    if context_messages is not None or (enable_memory and contact_name):
        try:
            _ctx = build_reply_context(
                contact_name,
                is_group=is_group,
                max_messages=max(1, int(context_max_messages or memory_max_context or 50)),
                messages=context_messages,
            )
            canonical_messages = _ctx["messages"]
            transcript = _ctx["transcript"]
            latest_other = _ctx["latest_other"]
        except Exception as _ctx_exc:
            logger.warning("读取联系人上下文失败，回退到当前识别结果: %s", _ctx_exc)
            canonical_messages = context_messages
            transcript = format_transcript(
                canonical_messages or [], is_group=is_group).strip()
            for _m in reversed(canonical_messages or []):
                if str(_m.get("role", "other")) != "self":
                    _c = str(_m.get("content", "")).strip()
                    if _c:
                        latest_other = _c
                        break

    if not transcript and not prompt_lines:
        return None

    # P1：结构化事实账本 + 滚动摘要（模块不存在时为空）
    state_context = ""
    if contact_name:
        try:
            from ai.contact_state import build_state_prompt
            state_context = build_state_prompt(contact_name).strip()
        except Exception as _state_exc:
            logger.debug("加载联系人状态账本失败: %s", _state_exc)

    # 身份信息注入（作为 system message，权重高于普通对话）
    identity_context = ""
    if contact_name:
        identity_context = build_identity_prompt(contact_name).strip()

    # 聊天模式注入
    mode_system_addon = get_mode_system_prompt_addon()
    mode_context = build_mode_context().strip()

    # 构建群聊上下文提示（注入到 system message）
    group_context_prompt = ""
    if is_group:
        members_str = "、".join(group_members) if group_members else "多人"
        # 优先使用真实群人数，否则用识别到的不同 sender 数量
        _real_count = group_member_count if group_member_count > 0 else len(group_members)
        count_str = f"{_real_count}人" if _real_count > 0 else "多人"
        name_hint = f"你的昵称是「{my_name}」" if my_name else ""
        group_context_prompt = (
            f"【群聊环境】你现在在一个{count_str}的群聊「{contact_name}」中。{name_hint}\n"
            f"当前参与聊天的群友有：{members_str}。\n"
            "【重要 — 身份认知】\n"
            "- 对话中每条消息前面的名字（如\"用户甲: xxx\"中的\"用户甲\"）就是该发言人的微信昵称或备注名，这是确定的客观事实，绝对不要编造或猜测\n"
            "- 当有人问\"我叫什么""我微信名是啥""你知道我是谁吗\"时，看该条消息前面的名字就是答案。回答要自然随意，比如\"你不是xxx嘛""你叫xxx啊，忘啦？""xxx呗\"，不要像机器人直接报数据\n"
            "- 当有人问别人的名字时，也在对话记录里找那个人消息前面的名字，同样自然回答\n"
            "- 绝对禁止编造任何人的微信昵称。如果你从对话记录里找不到某人的名字，就诚实说\"不知道\"或\"没注意\"\n"
            "注意事项：\n"
            "- 注意区分不同人在说的话\n"
            "- 理解角色关系：对方消息中的「我」指的是发送者本人，你就是「" + (my_name or "我") + "」。搞清楚谁是谁、谁在跟谁说话\n"
            "- 观察对话流向：谁在跟谁说话、谁在请求谁做什么、当前话题是什么\n"
            "- 回复前先想一想：你的建议在逻辑上是否自洽？是否会让人听了觉得荒谬？不要脱口而出，先过一下脑子\n"
            "- 不需要每条都回，但以下情况可以自然地参与：\n"
            "  · 有人直接@你或叫你的名字\n"
            "  · 话题你感兴趣或你能提供有用信息\n"
            "  · 有人问的问题你刚好知道答案\n"
            "- 回复要简短自然，像真实群聊一样，不要长篇大论\n"
        )

    # 构建 system messages
    system_messages = [{"role": "system", "content": system_prompt or DEFAULT_SYSTEM_PROMPT}]
    # 恋爱军师技能内核（策略层，不改变最后的字数/口吻要求）
    if skill_core:
        system_messages.append({"role": "system", "content": skill_core})
    # 模式 system prompt 附加内容（语气/角色指引）
    if mode_system_addon:
        system_messages.append({"role": "system", "content": mode_system_addon})
    # 主人自我身份注入（让 AI 以主人的口吻和风格回复）
    self_identity_context = build_self_identity_prompt().strip()
    if self_identity_context:
        system_messages.append({"role": "system", "content": self_identity_context})
    if identity_context:
        system_messages.append({"role": "system", "content": identity_context})
    # 群聊上下文（在身份之后、emoji规则之前注入）
    if group_context_prompt:
        system_messages.append({"role": "system", "content": group_context_prompt})
    # 禁止输出 emoji/表情（粘贴模式和五笔模式都无法输入表情）
    system_messages.append({"role": "system", "content": "【重要】你的回复中禁止包含任何 emoji 表情符号、颜文字或特殊图形字符。只使用纯文字、中文标点和英文标点。不要使用 😊😂🤣👍❤️ 等任何表情。"})

    # 自动模式：根据对方最近消息的语言检测，注入对应指令
    _auto_detected_lang = None
    if reply_language == "auto" and messages:
        # 取对方最近一条消息
        last_other_msg = ""
        for m in reversed(messages):
            role = str(m.get("role", "")).strip()
            content = str(m.get("content", "")).strip()
            if role != "self" and content:
                last_other_msg = content
                break
        if last_other_msg:
            _auto_detected_lang = _detect_message_language(last_other_msg)

    user_parts = []
    # 模式上下文（产品信息、参考资料等）
    if mode_context:
        user_parts.append(mode_context)
    # 长期记忆（结构化事实账本 + 滚动摘要）
    if state_context:
        user_parts.append(state_context)
    # 唯一对话来源：按时间排序的权威记录。不要再单独塞一份“当前窗口”。
    if transcript:
        user_parts.append(
            "以下是最近的完整对话记录（按时间顺序，越靠后越新）。"
            "请只针对最后一条对方消息回复；不要回应已经回复过的旧消息，也不要重复自己说过的话：\n"
            + transcript
        )
        if latest_other:
            user_parts.append(f"【必须回应的最新一条对方消息】{latest_other}")
    else:
        user_parts.append(
            "以下是当前可见对话，请继续这个对话，生成一句自然回复：\n\n"
            + "\n".join(prompt_lines)
        )
        if latest_other:
            user_parts.append(f"【必须回应的最新一条对方消息】{latest_other}")

    # 话题/聊天节奏：默认由模型看记录判断；开启后改为代码统计 + 确定指令。
    if rhythm_from_code_enabled():
        user_parts.append(build_rhythm_directive(
            analyze_rhythm(canonical_messages or [])))
    else:
        user_parts.append(
            "【话题节奏】先看上面的聊天记录，判断同一件具体话题是否已经连续说了 3 条"
            "（以你自己的回复为准）；如果已经 3 条，本轮必须换话题，不要再提这个话题。"
            "换话题必须从她最后一句的关键词、你们刚聊过的事或当前场景里找，"
            "必须有桥，不要凭空跳；一次只换一个。"
        )
        user_parts.append(
            "【聊天节奏】先看上面的聊天记录：不要连续追问；如果你最近已经连续问了 3 条，"
            "本轮必须用陈述句，一条消息最多一个问号。"
            "如果最近 2 条以上都在聊她的事，下一条切到聊我这边"
            "（你自己的具体小事/状态/看法），再下一条聊我们（共同点/一起做的事/计划）；"
            "按 她→我→我们 轮换，每类 1–2 条。没有共同上下文时不要硬聊“我们”。"
            "换方向要有桥，从她最后一句或你们刚聊过的事里接，一次只换一个。"
        )

    # 语言指令追加到 user message 末尾（权重最高，离 AI 生成最近）
    _lang_user_suffix = _get_language_user_suffix(reply_language, _auto_detected_lang)
    if _lang_user_suffix:
        user_parts.append(_lang_user_suffix)

    # 产品智能推荐（AI 分析客户需求，不限于关键词匹配）
    _product_triggered = False
    if product_recommend_enabled and products and len(products) > 0:
        _product_triggered = True
        # 构建产品目录文本
        _product_lines = []
        for i, p in enumerate(products, 1):
            _line = f"{i}. {p.get('name', '未命名')}"
            if p.get('category'):
                _line += f"（{p['category']}）"
            if p.get('price'):
                _line += f" - {p['price']}"
            if p.get('description'):
                _line += f"\n   {p['description']}"
            if p.get('keywords'):
                _line += f"\n   关键词：{p['keywords']}"
            _product_lines.append(_line)
        _product_catalog = "\n".join(_product_lines)
        user_parts.append(
            "【你的产品资料】以下是你可以推荐给客户的产品列表（仅当你判断客户有相关需求时才推荐，不要硬推销）：\n"
            + _product_catalog
            + "\n\n推荐规则：\n"
            "1. 通过分析客户的聊天内容，理解客户的真实需求和意向，不限于关键词匹配\n"
            "2. 如果客户直接提到某类产品，或流露出对某类产品的需求/兴趣，可以自然地介绍匹配的产品\n"
            "3. 如果客户没有表现出需求，就不要推荐任何产品，正常聊天即可\n"
            "4. 不要重复推荐同一个产品，不要每次都推销\n"
            "5. 推荐时态度自然友好，像朋友推荐一样，不要像广告\n"
            "6. 只推荐列表中有的产品，不要编造不存在的"
        )
        logger.info("产品智能推荐已注入，共 %d 个产品", len(products))

    # 知识库内容注入（仅私聊 + 模式绑定生效）
    _kb_text = _build_knowledge_reference(messages, is_group=is_group)
    _kb_triggered = bool(_kb_text)
    if _kb_text:
        user_parts.append(_kb_text)

    # 话术候选：优先参考；与上下文/阶段冲突时可以不用
    if reference_hint:
        _hint_candidates = reference_hint.get("candidates")
        if not _hint_candidates:
            _hint_candidates = [{
                "query": reference_hint.get("query", ""),
                "lines": reference_hint.get("lines") or [],
            }]
        _hint_lines = [
            "【话术候选素材（优先参考，不是必须）】",
            "下面是按贴合度排序的候选。优先参考其中一条作为骨架，结合她最后一句和当前上下文改写成你的话：",
            "- 候选与当前上下文、关系阶段或对方情绪冲突时，可以不采用，按上下文自由生成；",
            "- 不要照抄，不要整段搬运；",
            "- 保留候选的说话方式/结构，内容换成当前对话里的具体话题和细节；",
            "- 只输出最终一句话，不要输出候选编号、评分或解释。",
            "候选：",
        ]
        for _i, _cand in enumerate(_hint_candidates, 1):
            _hint_lines.append(f"[{_i}] 对方说：{_cand.get('query', '')}")
            _hint_lines.extend(f"    - {line}" for line in (_cand.get("lines") or []))
        _hint_lines.append(
            "回复仍要短、口语、像随手打字；可以问一个具体的小问题，但不要连续追问或查户口；"
            "不要使用“小仙女”“神”“月老”“命中注定”等词；不要总结、不要讲道理、不要礼貌收尾。"
        )
        user_parts.append("\n".join(_hint_lines))

    # 恋爱军师参考资料（旧接口保留；当前由内核负责评分，reference 为空）
    if skill_reference:
        user_parts.append(skill_reference)

    if _negative_context(messages):
        user_parts.append(
            "【情绪提示】对方刚刚表现出反感/拒绝。本轮先收住：简短承认、道歉或换话题，"
            "不要继续调情，不要反问。"
        )

    user_parts.append(
        "【表达要求】你是一个普通男生在聊天，不是 AI 助手。只输出一句口语化回复，"
        "最多 20 个字，能短则短；不要用“其实/不过/总之/总的来说”，不要总结、不要讲道理、"
        "不要书面语、不要排比；可以问一个具体的小问题，但不要连续追问或查户口；不要解释、不要 AI 腔；"
        "像随手打字，可以用“嗯/行/哈哈/啊”这种短反应。"
    )

    _final_user_msg = "\n\n".join(user_parts)
    logger.info("发送给AI的user消息长度: %d 字符, 语言设置: %s, 自动检测: %s, 产品推荐: %s, 知识库: %s, 恋爱军师: %s",
                len(_final_user_msg), reply_language, _auto_detected_lang or "无",
                "触发" if _product_triggered else "未触发",
                "触发" if _kb_triggered else "未触发",
                "触发" if skill_reference else ("内核" if skill_core else "未触发"))

    payload = {
        "model": model or "qwen-plus",
        "messages": [
            *system_messages,
            {"role": "user", "content": _final_user_msg},
        ],
        "temperature": temperature if temperature is not None else (0.5 if is_group else 0.7),
    }

    # ===== 链路：记录完整提示词与模型参数 =====
    _system_texts = [m.get("content", "") for m in system_messages]
    _tracing.record("prompts", {
        "system": _system_texts,
        "user": _final_user_msg,
        "hash": _tracing.hash_prompt("\n".join(_system_texts), _final_user_msg),
        "flags": {
            "reply_language": reply_language,
            "auto_detected": _auto_detected_lang,
            "product": _product_triggered,
            "knowledge": _kb_triggered,
            "skill_core": bool(skill_core),
            "skill_reference": bool(skill_reference),
            "candidates": bool(reference_hint),
            "negative_context": _negative_context(messages),
        },
    })
    _tracing.update("llm", mode="text", model=payload.get("model"),
                    temperature=payload.get("temperature"),
                    max_tokens=payload.get("max_tokens"),
                    message_count=len(payload.get("messages") or []),
                    base_url=base_url or DEFAULT_CHAT_BASE_URL)
    _tracing.set_mode("text")

    # 首次请求超时 30 秒，超时后重试一次（解决 DashScope 冷启动偶尔极慢的问题）
    _first_timeout = 30
    _retry_timeout = 60
    _max_retries = 2

    last_err = None
    for _attempt in range(_max_retries + 1):
        _cur_timeout = _first_timeout if _attempt == 0 else _retry_timeout
        _attempt_t0 = time.perf_counter()
        try:
            # 每次重试需要重建 Request（urlopen 会消费 body）
            _req = request.Request(
                base_url or DEFAULT_CHAT_BASE_URL,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {api_key}",
                },
                method="POST",
            )
            with request.urlopen(_req, timeout=_cur_timeout, context=_ssl_ctx()) as resp:
                body = resp.read().decode("utf-8")
            _tracing.step("llm_attempt", attempt=_attempt + 1, timeout_s=_cur_timeout,
                          elapsed_ms=int((time.perf_counter() - _attempt_t0) * 1000),
                          status="ok")
            # 成功，跳出重试循环
            break
        except error.HTTPError as e:
            body = e.read().decode("utf-8", errors="ignore")
            _tracing.step("llm_attempt", attempt=_attempt + 1, timeout_s=_cur_timeout,
                          elapsed_ms=int((time.perf_counter() - _attempt_t0) * 1000),
                          status="http_error", error=f"{e.code}: {body[:300]}")
            raise RuntimeError(f"对话接口错误 {e.code}: {body[:300]}")
        except request.socket.timeout:
            last_err = f"对话接口超时 ({_cur_timeout}s)"
            _tracing.step("llm_attempt", attempt=_attempt + 1, timeout_s=_cur_timeout,
                          elapsed_ms=int((time.perf_counter() - _attempt_t0) * 1000),
                          status="timeout", error=last_err)
            logger.warning("文本AI请求超时 (第%d次, 超时%ds), %s",
                         _attempt + 1, _cur_timeout,
                         "重试中..." if _attempt < _max_retries else "放弃")
            if _attempt < _max_retries:
                continue
            raise RuntimeError(last_err)
        except Exception as e:
            last_err = f"对话接口请求失败: {e}"
            _err_text = str(e).lower()
            _transient = any(k in _err_text for k in (
                "ssl", "eof", "connection", "reset", "timed out",
                "temporary", "502", "503", "504",
            ))
            _tracing.step("llm_attempt", attempt=_attempt + 1, timeout_s=_cur_timeout,
                          elapsed_ms=int((time.perf_counter() - _attempt_t0) * 1000),
                          status="error", error=str(e), transient=_transient)
            logger.warning("文本AI请求异常 (第%d次): %s, %s",
                           _attempt + 1, e,
                           "重试中..." if _transient and _attempt < _max_retries else "放弃")
            if _transient and _attempt < _max_retries:
                time.sleep(1.0)
                continue
            raise RuntimeError(last_err)
    else:
        raise RuntimeError(last_err or "对话接口请求失败")

    try:
        data = json.loads(body)
        reply = data["choices"][0]["message"]["content"].strip()
        # 记录 token 消耗
        usage = data.get("usage", {})
        input_tokens = usage.get("prompt_tokens", 0) or 0
        output_tokens = usage.get("completion_tokens", 0) or 0
        total_tokens = usage.get("total_tokens", 0) or (input_tokens + output_tokens)
        _add_chat_tokens("chat", input_tokens, output_tokens)
        _tracing.update("llm", usage={
            "prompt_tokens": input_tokens,
            "completion_tokens": output_tokens,
            "total_tokens": total_tokens,
        })
    except Exception as e:
        raise RuntimeError(f"对话接口响应解析失败: {e}; body={body[:300]}")

    # 记录 AI 原始返回（调试用，前200字符）
    logger.info("AI原始返回(前200字): %s, 长度: %d",
                repr(reply[:200]) if reply else "(空)", len(reply) if reply else 0)
    _tracing.record("raw_output", reply)

    _before = reply
    reply = reply.strip().strip('"').strip("'").strip("「").strip("」")
    _tracing.step("postprocess", step="trim_quotes", before=_before, after=reply)

    # 代码级过滤 emoji（防止 AI 不听指令时漏网）
    if reply:
        _before = reply
        _emoji_re = re.compile(
            r'[\U0001F000-\U0001FFFF\U00002600-\U000027BF\U0000FE00-\U0000FE0F'
            r'\U0001F900-\U0001FAFF\U0000200D\U00002702-\U000027B0]'
        )
        _cleaned = _emoji_re.sub('', reply)
        # 清除残留的孤立项代理对（emoji 删半截留下的非法字符）
        _cleaned = re.sub(r'[\ud800-\udfff]', '', _cleaned)
        if len(_cleaned) != len(reply):
            logger.info("已过滤 %d 个 emoji 表情", len(reply) - len(_cleaned))
            reply = _cleaned
        _tracing.step("postprocess", step="strip_emoji", before=_before, after=reply,
                      removed=len(_before) - len(reply))

    # 回复长度限制（中文/英文分别控制）
    if reply:
        _before = reply
        _chinese_chars = len(re.findall(r'[\u4e00-\u9fff]', reply))
        if _chinese_chars > 0 and len(reply) > max_chinese_reply_len:
            logger.info("回复超中文上限: %d字>%d, 截断", len(reply), max_chinese_reply_len)
            reply = reply[:max_chinese_reply_len]
        elif _chinese_chars == 0 and len(reply) > max_english_reply_len:
            logger.info("回复超英文上限: %d字符>%d, 截断", len(reply), max_english_reply_len)
            reply = reply[:max_english_reply_len]
        if _before != reply:
            _tracing.step("postprocess", step="length_cap", before=_before, after=reply,
                          max_chinese=max_chinese_reply_len, max_english=max_english_reply_len)

    # 违禁词过滤
    if reply and banned_words:
        _before = reply
        _hit_words = []
        if banned_words_mode == "phrase":
            # 词组模式：先匹配长词组，再检查单字
            phrases = sorted([w.strip() for w in banned_words if len(w.strip()) >= 2], key=len, reverse=True)
            singles = set(w.strip() for w in banned_words if len(w.strip()) == 1)
            reply_list = list(reply)
            masked = [False] * len(reply_list)
            for phrase in phrases:
                p_len = len(phrase)
                start = 0
                while True:
                    idx = reply.find(phrase, start)
                    if idx == -1:
                        break
                    for i in range(idx, idx + p_len):
                        masked[i] = True
                    if phrase not in _hit_words:
                        _hit_words.append(phrase)
                    start = idx + p_len
            if singles:
                for i in range(len(reply_list)):
                    if not masked[i] and reply_list[i] in singles:
                        masked[i] = True
                        ch = reply_list[i]
                        if ch not in _hit_words:
                            _hit_words.append(ch)
            if banned_words_action == "synonym" and _hit_words:
                reply = _synonym_replace(reply, _hit_words, api_key, model, base_url)
            else:
                reply = ''.join('*' if masked[i] else reply_list[i] for i in range(len(reply_list)))
        else:
            # 精确模式（默认）：逐词替换
            for word in banned_words:
                word = word.strip()
                if not word:
                    continue
                if word in reply:
                    _hit_words.append(word)
            if banned_words_action == "synonym" and _hit_words:
                reply = _synonym_replace(reply, _hit_words, api_key, model, base_url)
            else:
                for word in banned_words:
                    word = word.strip()
                    if not word:
                        continue
                    if word in reply:
                        reply = reply.replace(word, "*" * len(word))
        if _hit_words:
            logger.info("违禁词过滤：命中 %d 个违禁词 %s (模式: %s, 替换: %s)",
                        len(_hit_words), _hit_words, banned_words_mode, banned_words_action)
        _tracing.step("postprocess", step="banned_words", before=_before, after=reply,
                      hits=_hit_words, mode=banned_words_mode, action=banned_words_action)

    _before = reply
    reply = _strip_trailing_period(reply)
    _tracing.step("postprocess", step="strip_trailing_period", before=_before, after=reply)
    _tracing.record("final_reply", reply)
    return reply or None


# ==================== 全模态统一调用 ====================

_UNIFIED_VISION_PROMPT = (
    "你是一个聊天助手。当前屏幕截图是一个聊天窗口。\n"
    "请完成以下两个任务：\n\n"
    "任务1 — 识别截图中的聊天内容：\n"
    "- 提取所有可见的聊天消息，区分「对方」和「我」发的消息\n"
    "- 如果能看到联系人名称，请识别出来\n"
    "- 如果是群聊，请识别群名和群成员\n\n"
    "任务2 — 生成回复：\n"
    "- 基于识别到的对话内容，生成一句自然、简洁的回复\n"
    "- 回复要像真实聊天一样，不要长篇大论\n\n"
    "请严格按以下 JSON 格式返回，不要包含任何其他文字：\n"
    '{"contact_name": "联系人名称", "is_group": false, "messages": [{"role": "other", "content": "消息内容"}, {"role": "self", "content": "消息内容"}], "reply": "你的回复内容"}\n\n'
    "重要规则：\n"
    "- reply 中禁止包含任何 emoji 表情符号、颜文字或特殊图形字符\n"
    "- reply 只使用纯文字、中文标点和英文标点\n"
    "- 如果截图模糊或无法识别，返回 {\"error\": \"无法识别\"}"
)


def generate_unified_reply(
    image_bgr,
    api_key: str,
    model: Optional[str] = None,
    base_url: Optional[str] = None,
    system_prompt: Optional[str] = None,
    contact_name: Optional[str] = None,
    messages: Optional[List[Dict[str, str]]] = None,
    enable_memory: bool = True,
    memory_max_context: int = 50,
    reply_language: str = "chinese",
    is_group: bool = False,
    my_name: str = "",
    group_member_count: int = 0,
    temperature: Optional[float] = None,
    max_chinese_reply_len: int = 2000,
    max_english_reply_len: int = 3000,
    product_recommend_enabled: bool = False,
    products: Optional[List[Dict]] = None,
    banned_words: Optional[List[str]] = None,
    banned_words_mode: str = "exact",
    banned_words_action: str = "star",
) -> Optional[dict]:
    """全模态统一调用：一次 API 请求同时完成视觉识别 + 回复生成

    Args:
        image_bgr: OpenCV BGR 格式的截图 numpy 数组

    Returns:
        成功时返回 dict: {"contact_name", "is_group", "messages", "reply"}
        失败时返回 None
    """
    import base64
    import cv2

    if not api_key or image_bgr is None:
        return None

    # 图片编码
    ok, buf = cv2.imencode('.png', image_bgr)
    if not ok:
        logger.error("全模态调用：图片编码PNG失败")
        return None
    img_b64 = base64.b64encode(buf.tobytes()).decode('utf-8')

    # 构建上下文（记忆、身份、模式等）
    from ai.chat_memory import build_identity_prompt, build_self_identity_prompt
    from ai.chat_modes import get_mode_system_prompt_addon

    _ctx = None
    memory_context = ""
    if enable_memory and contact_name:
        _ctx = build_reply_context(
            contact_name, is_group=is_group, max_messages=memory_max_context)
        memory_context = (_ctx.get("context_text") or "").strip()

    state_context = ""
    if contact_name:
        try:
            from ai.contact_state import build_state_prompt
            state_context = build_state_prompt(contact_name).strip()
        except Exception as _state_exc:
            logger.debug("加载联系人状态账本失败: %s", _state_exc)

    identity_context = ""
    if contact_name:
        identity_context = build_identity_prompt(contact_name).strip()

    self_identity_context = build_self_identity_prompt().strip()
    mode_system_addon = get_mode_system_prompt_addon()

    # 群聊上下文
    group_context = ""
    if is_group:
        name_hint = f"你的昵称是「{my_name}」" if my_name else ""
        group_context = f"【群聊环境】你在群聊「{contact_name}」中。{name_hint}\n回复要简短自然，区分不同人说的。"

    # 构建 system messages
    system_messages = [{"role": "system", "content": system_prompt or DEFAULT_SYSTEM_PROMPT}]
    if mode_system_addon:
        system_messages.append({"role": "system", "content": mode_system_addon})
    if self_identity_context:
        system_messages.append({"role": "system", "content": self_identity_context})
    if identity_context:
        system_messages.append({"role": "system", "content": identity_context})
    if group_context:
        system_messages.append({"role": "system", "content": group_context})

    # 构建 user message（图片 + 指令）
    user_text_parts = [_UNIFIED_VISION_PROMPT]
    if state_context:
        user_text_parts.append(state_context)
    if memory_context:
        user_text_parts.append(
            "以下是该联系人的历史对话摘要（按时间顺序；截图只用于识别最新消息，"
            "历史顺序以上面的记忆为准）：\n" + memory_context
        )
    if (_ctx and unified_history_boundary_enabled()
            and _ctx.get("covers_until_ts")):
        user_text_parts.append(
            f"【历史与截图分界】历史记录已覆盖到 {_ctx['covers_until_ts']}。"
            "截图中早于该时间的消息已经在历史里，是重复内容，不要重新回应；"
            "只回复该时间之后的新消息。"
        )

    # 语言指令
    if reply_language == "english":
        user_text_parts.append("REPLY IN ENGLISH ONLY. Your reply field must be in English.")
    elif reply_language == "auto":
        user_text_parts.append("Detect the language of the conversation and reply in the same language.")

    # 产品推荐
    if product_recommend_enabled and products:
        _product_lines = []
        for i, p in enumerate(products, 1):
            _line = f"{i}. {p.get('name', '未命名')}"
            if p.get('price'):
                _line += f" - {p['price']}"
            if p.get('description'):
                _line += f"\n   {p['description']}"
            _product_lines.append(_line)
        user_text_parts.append(
            "【你的产品资料】仅当客户有需求时推荐：\n"
            + "\n".join(_product_lines)
        )

    # 知识库（仅私聊 + 模式绑定生效；messages 来自识别阶段的 OCR 文本）
    _kb_text = _build_knowledge_reference(messages or [], is_group=is_group)
    if _kb_text:
        user_text_parts.append(_kb_text)

    # 话题/聊天节奏：默认由模型看截图判断；开启后改为代码统计 + 确定指令。
    if rhythm_from_code_enabled():
        user_text_parts.append(build_rhythm_directive(
            analyze_rhythm(_ctx["messages"] if _ctx else (messages or []))))
    else:
        user_text_parts.append(
            "【话题节奏】先看截图里的聊天记录，判断同一件具体话题是否已经连续说了 3 条"
            "（以你自己的回复为准）；如果已经 3 条，本轮必须换话题，不要再提这个话题。"
            "换话题必须从她最后一句的关键词、你们刚聊过的事或当前场景里找，"
            "必须有桥，不要凭空跳；一次只换一个。"
        )
        user_text_parts.append(
            "【聊天节奏】先看截图里的聊天记录：不要连续追问；如果你最近已经连续问了 3 条，"
            "本轮必须用陈述句，一条消息最多一个问号。"
            "如果最近 2 条以上都在聊她的事，下一条切到聊我这边"
            "（你自己的具体小事/状态/看法），再下一条聊我们（共同点/一起做的事/计划）；"
            "按 她→我→我们 轮换，每类 1–2 条。没有共同上下文时不要硬聊“我们”。"
            "换方向要有桥，从她最后一句或你们刚聊过的事里接，一次只换一个。"
        )
    user_content = [
        {"type": "text", "text": "\n\n".join(user_text_parts)},
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}"}},
    ]

    # URL 自动补全
    _base = base_url or DEFAULT_CHAT_BASE_URL
    if not _base.rstrip("/").endswith("/chat/completions"):
        _base = _base.rstrip("/") + "/chat/completions"

    payload = {
        "model": model or "qwen-vl-max",
        "messages": [
            *system_messages,
            {"role": "user", "content": user_content},
        ],
        "temperature": temperature if temperature is not None else 0.5,
        "max_tokens": 2000,
    }

    # ===== 链路：记录提示词、模型参数与截图元信息（不存图片本身）=====
    _system_texts = [m.get("content", "") for m in system_messages]
    _user_text = "\n\n".join(user_text_parts)
    _tracing.record("prompts", {
        "system": _system_texts,
        "user": _user_text,
        "hash": _tracing.hash_prompt("\n".join(_system_texts), _user_text,
                                     _tracing.hash_prompt(img_b64)),
        "flags": {
            "reply_language": reply_language,
            "product": bool(product_recommend_enabled and products),
            "knowledge": bool(_kb_text),
            "memory": bool(memory_context),
        },
    })
    _tracing.update("llm", mode="unified", model=payload.get("model"),
                    temperature=payload.get("temperature"),
                    max_tokens=payload.get("max_tokens"),
                    message_count=len(payload.get("messages") or []),
                    base_url=_base)
    _tracing.record("screenshot", {
        "shape": [int(x) for x in getattr(image_bgr, "shape", [])],
        "base64_len": len(img_b64),
        "sha256": _tracing.hash_prompt(img_b64),
    })
    _tracing.set_mode("unified")

    # 发送请求（首次30s超时，超时后重试一次60s，解决 API 冷启动偶发极慢问题）
    _first_timeout = 30
    _retry_timeout = 60
    _max_retries = 2
    body = None

    for _attempt in range(_max_retries + 1):
        _cur_timeout = _first_timeout if _attempt == 0 else _retry_timeout
        _attempt_t0 = time.perf_counter()
        try:
            _req = request.Request(
                _base,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {api_key}",
                },
                method="POST",
            )
            with request.urlopen(_req, timeout=_cur_timeout, context=_ssl_ctx()) as resp:
                body = resp.read().decode("utf-8")
            _tracing.step("llm_attempt", attempt=_attempt + 1, timeout_s=_cur_timeout,
                          elapsed_ms=int((time.perf_counter() - _attempt_t0) * 1000),
                          status="ok")
            break  # 成功，跳出重试循环
        except error.HTTPError as e:
            _err_body = e.read().decode("utf-8", errors="ignore")
            _tracing.step("llm_attempt", attempt=_attempt + 1, timeout_s=_cur_timeout,
                          elapsed_ms=int((time.perf_counter() - _attempt_t0) * 1000),
                          status="http_error", error=f"{e.code}: {_err_body[:300]}")
            logger.error("全模态调用HTTP错误 %d: %s", e.code, _err_body[:300])
            return None
        except request.socket.timeout:
            _tracing.step("llm_attempt", attempt=_attempt + 1, timeout_s=_cur_timeout,
                          elapsed_ms=int((time.perf_counter() - _attempt_t0) * 1000),
                          status="timeout")
            logger.warning("全模态AI请求超时 (第%d次, 超时%ds), %s",
                         _attempt + 1, _cur_timeout,
                         "重试中..." if _attempt < _max_retries else "放弃")
            if _attempt < _max_retries:
                continue
            logger.error("全模态调用最终超时，放弃重试")
            return None
        except Exception as e:
            _err_text = str(e).lower()
            _transient = any(k in _err_text for k in (
                "ssl", "eof", "connection", "reset", "timed out",
                "temporary", "502", "503", "504",
            ))
            _tracing.step("llm_attempt", attempt=_attempt + 1, timeout_s=_cur_timeout,
                          elapsed_ms=int((time.perf_counter() - _attempt_t0) * 1000),
                          status="error", error=str(e), transient=_transient)
            logger.warning("全模态调用请求异常 (第%d次): %s, %s",
                           _attempt + 1, e,
                           "重试中..." if _transient and _attempt < _max_retries else "放弃")
            if _transient and _attempt < _max_retries:
                time.sleep(1.0)
                continue
            logger.error("全模态调用请求失败: %s", e)
            return None

    # 解析响应
    try:
        data = json.loads(body)
        raw_content = data["choices"][0]["message"]["content"].strip()

        # Token 统计
        usage = data.get("usage", {})
        input_tokens = usage.get("prompt_tokens", 0) or 0
        output_tokens = usage.get("completion_tokens", 0) or 0
        _add_chat_tokens("multimodal", input_tokens, output_tokens)
        _tracing.update("llm", usage={
            "prompt_tokens": input_tokens,
            "completion_tokens": output_tokens,
        })
        logger.info("全模态AI原始返回(前200字): %s, 长度: %d",
                     repr(raw_content[:200]) if raw_content else "(空)",
                     len(raw_content) if raw_content else 0)
        _tracing.record("raw_output", raw_content)
    except Exception as e:
        logger.error("全模态调用响应解析失败: %s; body=%s", e, body[:300])
        return None

    # 提取 JSON
    try:
        result = _extract_json_from_text(raw_content)
    except Exception:
        result = None

    if not result or not isinstance(result, dict):
        logger.error("全模态调用：无法从AI返回中提取有效JSON, 原始内容: %s", raw_content[:300])
        return None

    if "error" in result:
        logger.warning("全模态调用识别失败: %s", result["error"])
        return None

    # 提取回复并做后处理
    reply = result.get("reply", "")
    if reply:
        _before = reply
        reply = reply.strip().strip('"').strip("'").strip("「").strip("」")
        _tracing.step("postprocess", step="trim_quotes", before=_before, after=reply)
        # 过滤 emoji
        _before = reply
        _emoji_re = re.compile(
            r'[\U0001F000-\U0001FFFF\U00002600-\U000027BF\U0000FE00-\U0000FE0F'
            r'\U0001F900-\U0001FAFF\U0000200D\U00002702-\U000027B0]'
        )
        reply = _emoji_re.sub('', reply)
        reply = re.sub(r'[\ud800-\udfff]', '', reply)
        _tracing.step("postprocess", step="strip_emoji", before=_before, after=reply,
                      removed=len(_before) - len(reply))
        # 长度限制
        _before = reply
        _chinese_chars = len(re.findall(r'[\u4e00-\u9fff]', reply))
        if _chinese_chars > 0 and len(reply) > max_chinese_reply_len:
            reply = reply[:max_chinese_reply_len]
        elif _chinese_chars == 0 and len(reply) > max_english_reply_len:
            reply = reply[:max_english_reply_len]
        if _before != reply:
            _tracing.step("postprocess", step="length_cap", before=_before, after=reply,
                          max_chinese=max_chinese_reply_len, max_english=max_english_reply_len)
        # 违禁词
        if banned_words and reply:
            _before = reply
            _hit_words = []
            if banned_words_mode == "phrase":
                # 词组模式：先匹配长词组，再检查单字（与 generate_reply 逻辑一致）
                phrases = sorted([w.strip() for w in banned_words if len(w.strip()) >= 2], key=len, reverse=True)
                singles = set(w.strip() for w in banned_words if len(w.strip()) == 1)
                reply_list = list(reply)
                masked = [False] * len(reply_list)
                for phrase in phrases:
                    p_len = len(phrase)
                    start = 0
                    while True:
                        idx = reply.find(phrase, start)
                        if idx == -1:
                            break
                        for i in range(idx, idx + p_len):
                            masked[i] = True
                        if phrase not in _hit_words:
                            _hit_words.append(phrase)
                        start = idx + p_len
                if singles:
                    for i in range(len(reply_list)):
                        if not masked[i] and reply_list[i] in singles:
                            masked[i] = True
                            ch = reply_list[i]
                            if ch not in _hit_words:
                                _hit_words.append(ch)
                if banned_words_action == "synonym" and _hit_words:
                    reply = _synonym_replace(reply, _hit_words, api_key, model, base_url)
                else:
                    reply = ''.join('*' if masked[i] else reply_list[i] for i in range(len(reply_list)))
            else:
                # 精确模式（默认）：逐词替换
                _hit = [w.strip() for w in banned_words if w.strip() and w.strip() in reply]
                if _hit:
                    if banned_words_action == "synonym":
                        reply = _synonym_replace(reply, _hit, api_key, model, base_url)
                    else:
                        for w in _hit:
                            reply = reply.replace(w, "*" * len(w))
            if _hit_words or (banned_words_mode != "phrase" and _hit):
                _reported = _hit_words if banned_words_mode == "phrase" else _hit
                logger.info("全模态违禁词过滤：命中 %d 个违禁词 %s (模式: %s, 替换: %s)",
                            len(_reported), _reported, banned_words_mode, banned_words_action)
            _tracing.step("postprocess", step="banned_words", before=_before, after=reply,
                          hits=(_hit_words if banned_words_mode == "phrase" else _hit),
                          mode=banned_words_mode, action=banned_words_action)

    _before = reply
    reply = _strip_trailing_period(reply)
    _tracing.step("postprocess", step="strip_trailing_period", before=_before, after=reply)
    _tracing.record("final_reply", reply)
    result["reply"] = reply or None
    logger.info("全模态统一调用完成: contact=%s, is_group=%s, reply长度=%d",
                result.get("contact_name", "?"), result.get("is_group", False),
                len(reply) if reply else 0)
    return result


def _extract_json_from_text(text: str) -> Optional[dict]:
    """从AI返回的文本中提取JSON对象"""
    import re as _re
    # 尝试直接解析
    text = text.strip()
    if text.startswith("```"):
        # 去掉 markdown 代码块
        lines = text.split("\n")
        lines = [l for l in lines if not l.strip().startswith("```")]
        text = "\n".join(lines).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # 尝试从文本中找 JSON 对象
    _pattern = _re.compile(r'\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}', _re.DOTALL)
    _match = _pattern.search(text)
    if _match:
        try:
            return json.loads(_match.group())
        except json.JSONDecodeError:
            pass
    # 尝试找最外层大括号
    start = text.find('{')
    end = text.rfind('}')
    if start != -1 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            pass
    return None

