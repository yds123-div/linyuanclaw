# -*- coding: utf-8 -*-
"""
视觉分析模块
- 消息内容识别（OpenCV 标记 + 视觉 AI 直接识别竖条图）
- 联系人名称识别（视觉 AI）
- 联系号识别（AI 视觉）
- 输入法状态检测（AI 视觉）
- 窗口布局识别（AI 视觉）
"""
import base64
import json
import logging
import os
import random
import ssl
import threading
from io import BytesIO
from typing import Any, Dict, List, Optional, Tuple
from urllib import request, error

import cv2
import numpy as np
from PIL import ImageGrab

from ai.token_stats_storage import get_current_stats, add_tokens as _add_vision_tokens

# PyInstaller 打包后 urllib 找不到系统 CA 证书，用 certifi 提供证书链
try:
    import certifi
    _SSL_CTX = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    _SSL_CTX = ssl._create_unverified_context()

logger = logging.getLogger("vision")


def get_vision_token_stats() -> dict:
    stats = get_current_stats()
    return {
        "vision_total_tokens": stats.get("vision_total_tokens", 0),
        "vision_input_tokens": stats.get("vision_input_tokens", 0),
        "vision_output_tokens": stats.get("vision_output_tokens", 0),
        "vision_call_count": stats.get("vision_call_count", 0),
    }


def reset_vision_token_stats() -> None:
    from ai.token_stats_storage import reset_current as _reset_storage
    _reset_storage()

DEFAULT_VISION_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"

INPUT_BOX_PROMPT = """你是输入框定位助手。给你的是聊天窗口下半部分截图。请定位输入框的大致中心点，严格输出 JSON：
{"x": 123, "y": 456}
要求：
1. x、y 为截图内部像素坐标整数。
2. 如果无法判断，返回 {}。
3. 不要输出解释。
"""





def _image_bgr_to_png_base64(image_bgr) -> str:
    ok, buf = cv2.imencode('.png', image_bgr)
    if not ok:
        raise RuntimeError('图片编码失败')
    return base64.b64encode(buf.tobytes()).decode('utf-8')


def _call_openai_compatible(base_url: str, api_key: str, model: str, prompt: str, image_bgr, max_tokens: int = 1200) -> str:
    import time as _time
    _t0 = _time.time()
    img_b64 = _image_bgr_to_png_base64(image_bgr)
    _t1 = _time.time()
    logger.info("[视觉AI计时] 图片编码PNG→base64: %.0fms, base64大小: %dKB, 原图: %dx%d",
                (_t1 - _t0) * 1000, len(img_b64) // 1024,
                image_bgr.shape[1], image_bgr.shape[0])

    base = base_url or DEFAULT_VISION_BASE_URL
    # 确保URL包含完整路径 /chat/completions（兼容各厂商API格式）
    if not base.rstrip("/").endswith("/chat/completions"):
        base = base.rstrip("/") + "/chat/completions"

    def _do_request(content_blocks):
        _t_build_start = _time.time()
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": content_blocks}],
            "temperature": 0.1,
            "max_tokens": max_tokens,
        }
        data = json.dumps(payload).encode('utf-8')
        _t_build_end = _time.time()
        logger.info("[视觉AI计时] 构建payload: %.0fms, payload大小: %dKB",
                    (_t_build_end - _t_build_start) * 1000, len(data) // 1024)

        _t_send_start = _time.time()
        req = request.Request(
            base,
            data=data,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            method='POST',
        )
        with request.urlopen(req, timeout=480, context=_SSL_CTX) as resp:
            body = resp.read().decode('utf-8')
        _t_recv_end = _time.time()
        _api_ms = (_t_recv_end - _t_send_start) * 1000
        logger.info("[视觉AI计时] API请求(上传+推理+下载): %.0fms", _api_ms)

        data = json.loads(body)
        usage = data.get("usage", {})
        input_tokens = usage.get("prompt_tokens", 0) or 0
        output_tokens = usage.get("completion_tokens", 0) or 0
        total_tokens = usage.get("total_tokens", 0) or (input_tokens + output_tokens)
        _add_vision_tokens("vision", input_tokens, output_tokens)
        logger.info("[视觉AI计时] tokens: input=%d output=%d total=%d",
                    input_tokens, output_tokens, total_tokens)
        return data['choices'][0]['message']['content'].strip()

    try:
        return _do_request([
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}"}},
        ])
    except RuntimeError:
        raise
    except Exception as e:
        logger.warning("image_url 格式失败，尝试 image_base64 格式: %s", e)
        _first_err = str(e)

    try:
        return _do_request([
            {"type": "text", "text": prompt},
            {"type": "image_base64", "image_base64": img_b64},
        ])
    except Exception as e2:
        raise RuntimeError(f"视觉接口两种格式均失败 (image_url: {_first_err}, image_base64: {e2})")


def _extract_json_obj(text: str) -> Dict[str, Any]:
    """从文本 AI 返回的内容中提取 JSON 对象，容错各种异常格式"""
    text = (text or '').strip()
    if not text:
        return {}
    import re
    candidates = [text]
    # 处理 markdown code block
    if '```json' in text:
        block = text.split('```json', 1)[1].split('```', 1)[0].strip()
        if block:
            candidates.insert(0, block)
    if '```' in text:
        block = text.split('```', 1)[1].split('```', 1)[0].strip()
        if block:
            candidates.insert(0, block)
    for s in candidates:
        start = s.find('{')
        end = s.rfind('}')
        if start != -1 and end != -1 and end > start:
            raw = s[start:end + 1]
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                # 尝试修复常见问题：尾部逗号
                cleaned = re.sub(r',\s*([}\]])', r'\1', raw)
                try:
                    return json.loads(cleaned)
                except json.JSONDecodeError:
                    pass
                # 尝试修复：content 值中未转义的双引号（视觉AI常见问题）
                # 如 "content": "他说"A0.liu"吗" → "content": "他说\"A0.liu\"吗"
                fixed = _fix_unescaped_quotes(cleaned)
                try:
                    return json.loads(fixed)
                except json.JSONDecodeError:
                    logger.warning("JSON 解析失败，原始片段: %.200s", raw)
                    continue
    logger.warning("所有 JSON 候选均解析失败，原文: %.200s", text)
    return {}


def _fix_unescaped_quotes(json_str: str) -> str:
    """修复 JSON 字符串值中未转义的双引号。

    视觉AI经常返回类似 "content": "他说"A0.liu"吗" 这样的内容，
    其中中文引号或英文引号嵌套在 JSON 字符串值内导致解析失败。
    策略：逐字符扫描，在 JSON 字符串值内部遇到未配对的双引号时转义它。
    """
    result = []
    i = 0
    in_string = False
    n = len(json_str)

    while i < n:
        ch = json_str[i]

        if not in_string:
            result.append(ch)
            if ch == '"':
                in_string = True
            i += 1
            continue

        # 在字符串内部
        if ch == '\\':
            # 已经是转义字符，保留它和下一个字符
            result.append(ch)
            if i + 1 < n:
                i += 1
                result.append(json_str[i])
            i += 1
            continue

        if ch == '"':
            # 可能是字符串结束，也可能是字符串内未转义的引号
            # 看后面是否跟着合法的 JSON 结构字符（: , } ] 空白）
            # 如果是，说明这是字符串结束引号
            rest = json_str[i + 1:].lstrip()
            if not rest or rest[0] in ':,}]':
                # 合法结束引号
                result.append(ch)
                in_string = False
            else:
                # 字符串内的未转义引号，需要转义
                result.append('\\"')
            i += 1
            continue

        result.append(ch)
        i += 1

    return ''.join(result)


# ====== 窗口区域 AI 识别 ======


# ====== 聊天内容识别（视觉 AI 方案：OpenCV 标记 → 视觉 AI 直接识别竖条图） ======

CHAT_VISION_PROMPT = """你是聊天消息识别助手。给你的是聊天区域的气泡竖条图，每个气泡已被裁剪、放大并按从上到下排列。图片上方每行都有标签文字，格式如 "[0] SELF"、"[1] OTHER OLD"、"[P1] NAME"、"[9] OTHER NEW"。

【标签含义 — 必须严格遵守】
- SELF：自己发的消息（绿色气泡）
- OTHER：别人发的消息（白色气泡）
- NAME：群聊中发言者的昵称标签（紧跟在 OTHER 之前，它的文字 = 发送者昵称）
- NEW：最新一条对方消息（需要回复的）
- OLD：历史消息（仅作上下文参考）
- [P1]、[P2] 等：配对标记，同配对编号的 NAME 和 OTHER 是一对

【配对关系（关键！）】
- 配对编号相同的 NAME 和 OTHER 是一对
- NAME 的文字内容 = 发送者昵称，OTHER 的文字内容 = 他发的消息
- 例如：[P1] NAME 区域写了"用户甲"，紧接着 [P1] OTHER 区域写了"你好" → 表示用户甲说了"你好"
- NAME 条目不单独输出为消息，只用来提取 sender

【反幻觉 — 极其重要】
- 严禁使用本提示词示例中的任何名字（如"用户甲"）作为实际识别结果
- 如果 NAME 区域文字模糊、看不清或为空，sender 必须设为空字符串 ""，绝不允许编造或复用示例名
- 只输出图片中实际可见的文字内容，宁可留空也不可编造

【你的任务】
1. 逐行仔细阅读每个气泡中的文字内容（标签下方的白色/绿色区域）
2. 配对的 NAME → 提取文字作为 sender；配对的 OTHER → 提取文字作为 content
3. SELF → 直接提取文字作为 content，不需要 sender
4. 图片/表情包/截图 → 不要只填"[图片]"，请尽量描述内容，格式如下：
   - 表情包/动图 → "[表情包: 简要描述画面内容和文字，如'柴犬点头+文字好的']"
   - 普通图片 → "[图片: 简要描述画面内容，如'一张海边日落照片']"
   - 聊天截图 → "[截图: 概括截图中可见的文字内容]"
   - 如果实在看不清内容 → "[图片]"
5. 如果某个气泡文字为空或完全无法识别，content 填 "[无法识别]"
6. 保持消息从上到下的时间顺序

【输出要求】
严格输出 JSON，不要 markdown 包裹，不要多余解释：
{"messages": [{"role": "self", "content": "我自己说的话"}, {"role": "other", "sender": "群友名", "content": "他说的话"}]}
"""


# ====== 合并识别：竖条图 + 名称栏 一次 API 调用 ======

COMBINED_VISION_PROMPT = """识别聊天气泡竖条图，每行有标签：
- SELF：自己的消息 → 提取 content
- OTHER：别人的消息 → 提取 content
- NAME：发言者昵称 → 提取为 sender（同配对编号Px的NAME+OTHER是一对，NAME不单独输出）
- 孤立NAME（无配对OTHER）→ 忽略

图片最上方是聊天窗口的名称栏，提取其中显示的联系人名或群名填入 contact_name。

图片/表情包必须同时描述画面和里面的文字（如"[表情包:柴犬点头+文字好的]" "[表情包:熊猫脸红+文字啊]" "[截图:聊天记录]"），不要只描述画面忽略文字。看不清填[图片]，识别不了填[无法识别]。

输出JSON，不要markdown包裹：
{"contact_name": "联系人名或群名", "messages": [{"role": "self", "content": "..."}, {"role": "other", "sender": "昵称", "content": "..."}]}
"""


RAW_CHAT_VISION_PROMPT = """你是聊天消息识别助手。输入是一张聊天窗口的原始截图（可能包含顶部会话名、聊天区、底部输入框）。

【识别任务】
1. 从顶部识别当前会话名/联系人昵称，填入 contact_name。
2. 只识别真正的聊天消息气泡：
   - 靠右对齐的气泡 = self（自己发的）
   - 靠左对齐的气泡 = other（对方发的）
3. 以下内容不是聊天消息，必须忽略：
   - 匹配度、星座、标签、共同点等资料卡/系统卡片
   - 时间戳、日期分隔线、系统通知、"谁看过我"、礼物/活动横幅
   - 左侧导航、会话列表、底部输入框和发送按钮
4. 图片/表情包尽量描述画面和里面的文字，格式如 "[表情包: 柴犬点头+文字好的]"[图片: 海边日落]；看不清填 "[无法识别]"。
5. 语音消息：输出 "[语音: Ns]"。如果语音下方已经显示转写文字，把转写文字作为一条普通 other 消息输出；忽略「转文字」「点击收起」等界面文案。
6. 严禁编造截图中不存在的消息或昵称。
7. 保持消息从上到下的时间顺序。

【关键判断】
- 如果聊天区只有资料卡/系统卡片，没有任何对方或自己的真实消息气泡，必须返回 has_message=false、messages=[]。
- 如果只有自己的消息、没有对方消息，has_message 仍为 true，但 messages 里只有 self。

严格输出 JSON，不要 markdown 包裹：
{"has_message": true/false, "contact_name": "会话名或空字符串", "messages": [{"role": "other", "content": "..."}, {"role": "self", "content": "..."}]}
"""


def recognize_raw_chat(
    api_key: str,
    image_bgr: np.ndarray,
    model: Optional[str] = None,
    base_url: Optional[str] = None,
    max_tokens: int = 1500,
) -> Dict[str, Any]:
    """用视觉 AI 直接识别原始聊天区截图（网页平台）。

    与 recognize_chat_by_vision 的区别：不依赖 OpenCV 气泡切分，
    直接把整张聊天区截图交给模型，并显式要求忽略资料卡/系统通知。

    Returns:
        {"has_message": bool, "contact_name": str, "messages": [...]}
    """
    if not api_key or image_bgr is None:
        return {"has_message": False, "contact_name": "", "messages": []}

    logger.info("===== recognize_raw_chat 开始 ===== 图片尺寸: %dx%d",
                image_bgr.shape[1], image_bgr.shape[0])

    try:
        content_text = _call_openai_compatible(
            base_url or DEFAULT_VISION_BASE_URL,
            api_key,
            model or 'qwen-vl-plus',
            RAW_CHAT_VISION_PROMPT,
            image_bgr,
            max_tokens=max_tokens,
        )
        logger.info("视觉AI原始返回: %s", content_text[:500])

        parsed = _extract_json_obj(content_text)
        contact_name = str(parsed.get("contact_name", "") or "").strip()

        # 资料卡内容的兜底过滤：模型偶尔会把「匹配度/星座/共同点」当成消息
        _card_markers = ("匹配度", "引力签", "Ta的星座", "你们的共同点", "查看主页")

        messages = parsed.get("messages") or []
        cleaned = []
        for msg in messages:
            role = str(msg.get("role", "other")).strip().lower()
            if role not in ("self", "other"):
                role = "other"
            msg_text = str(msg.get("content", "")).strip()
            if not msg_text:
                continue
            if sum(1 for marker in _card_markers if marker in msg_text) >= 2:
                logger.info("忽略疑似资料卡内容: %s", msg_text[:60])
                continue
            entry: Dict[str, Any] = {"role": role, "content": msg_text}
            sender = str(msg.get("sender", "")).strip()
            if sender:
                entry["sender"] = sender
            cleaned.append(entry)

        has_message = bool(parsed.get("has_message", bool(cleaned)))
        if not cleaned:
            has_message = False

        logger.info("原始截图识别完成: has_message=%s, contact_name='%s', %d 条消息",
                    has_message, contact_name, len(cleaned))
        return {
            "has_message": has_message,
            "contact_name": contact_name,
            "messages": cleaned,
        }

    except Exception as e:
        import traceback as _tb
        logger.error("原始截图识别失败: %s\n%s", e, _tb.format_exc())
        return {"has_message": False, "contact_name": "", "messages": []}


def recognize_chat_by_vision(
    api_key: str,
    strip_image: np.ndarray,
    model: Optional[str] = None,
    base_url: Optional[str] = None,
    max_tokens: int = 1500,
) -> Dict[str, Any]:
    """用视觉 AI 直接识别 OpenCV 标记后的竖条图，返回结构化消息列表。

    参数:
        api_key: 视觉模型 API Key
        strip_image: OpenCV 生成的竖条图（带 SELF/OTHER/NAME/NEW/OLD 标签）
        model: 视觉模型名称（默认 qwen-vl-plus）
        base_url: API 地址
        max_tokens: 最大输出 token 数

    返回:
        {"messages": [{"role": "self", "content": "..."}, {"role": "other", "sender": "群名", "content": "..."}]}
    """
    if not api_key or strip_image is None:
        return {"messages": []}

    logger.info("===== recognize_chat_by_vision 开始 ===== 图片尺寸: %dx%d",
                strip_image.shape[1], strip_image.shape[0])

    try:
        content_text = _call_openai_compatible(
            base_url or DEFAULT_VISION_BASE_URL,
            api_key,
            model or 'qwen-vl-plus',
            CHAT_VISION_PROMPT,
            strip_image,
            max_tokens=max_tokens,
        )
        logger.info("视觉AI原始返回: %s", content_text[:500])


        parsed = _extract_json_obj(content_text)
        messages = parsed.get("messages") or []

        # 清洗
        cleaned = []
        for msg in messages:
            role = str(msg.get("role", "other")).strip().lower()
            if role not in ("self", "other"):
                role = "other"
            msg_text = str(msg.get("content", "")).strip()
            if not msg_text:
                continue
            entry: Dict[str, Any] = {"role": role, "content": msg_text}
            sender = str(msg.get("sender", "")).strip()
            if sender:
                entry["sender"] = sender
            cleaned.append(entry)

        logger.info("视觉AI识别完成: %d 条有效消息", len(cleaned))
        return {"messages": cleaned}

    except Exception as e:
        import traceback as _tb
        logger.error("视觉AI识别聊天内容失败: %s\n%s", e, _tb.format_exc())
        return {"messages": []}


def recognize_chat_combined(
    api_key: str,
    strip_image: np.ndarray,
    chat_image: np.ndarray = None,
    model: Optional[str] = None,
    base_url: Optional[str] = None,
) -> Dict[str, Any]:
    """视觉 AI 识别竖条图中的消息内容 + 名称栏联系人名。

    将名称栏截图拼到竖条图上方，一次 API 调用同时识别两者，省去 OCR 步骤。

    参数:
        api_key: 视觉模型 API Key
        strip_image: OpenCV 生成的竖条图（带 SELF/OTHER/NAME/NEW/OLD 标签）
        chat_image: 原始聊天窗口截图（用于裁切顶部名称栏），可选
        model: 视觉模型名称
        base_url: API 地址

    返回:
        {"contact_name": "...", "messages": [...]}
    """
    if not api_key or strip_image is None:
        return {"contact_name": "", "messages": []}

    logger.info("===== recognize_chat_combined 开始（竖条图+名称栏合并识别） =====")

    # 如果有原始截图，裁切顶部名称栏拼到竖条图上方
    combined_image = strip_image
    if chat_image is not None:
        img_h, img_w = chat_image.shape[:2]
        # 名称栏区域：顶部 12%，左侧 81%（跟 recognize_contact_name 一致）
        crop_y = int(img_h * 0.12)
        crop_x = int(img_w * 0.81)
        # 底部往上缩2cm
        bottom_shrink = min(int(75 * img_h / 1080), crop_y - 20)
        crop_y = max(20, crop_y - bottom_shrink)
        name_bar = chat_image[:crop_y, :crop_x]
        # 放大 2 倍
        name_bar = cv2.resize(name_bar, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_LINEAR)
        # 拼接：名称栏在上，竖条图在下，宽度取较大值
        nb_h, nb_w = name_bar.shape[:2]
        st_h, st_w = strip_image.shape[:2]
        target_w = max(nb_w, st_w)
        # 名称栏和竖条图之间加4px分隔线
        separator = np.full((4, target_w, 3), 200, dtype=np.uint8)
        # 名称栏居中对齐
        if nb_w < target_w:
            pad = np.full((nb_h, target_w - nb_w, 3), 255, dtype=np.uint8)
            name_bar_row = np.hstack([name_bar, pad])
        else:
            name_bar_row = name_bar[:nb_h, :target_w]
        # 竖条图居中对齐
        if st_w < target_w:
            pad = np.full((st_h, target_w - st_w, 3), 255, dtype=np.uint8)
            strip_row = np.hstack([strip_image, pad])
        else:
            strip_row = strip_image
        combined_image = np.vstack([name_bar_row, separator, strip_row])
        logger.info("竖条图+名称栏拼接: 名称栏 %dx%d → 竖条图 %dx%d → 合并 %dx%d",
                    nb_w, nb_h, st_w, st_h, combined_image.shape[1], combined_image.shape[0])

    logger.info("合并图尺寸: %dx%d", combined_image.shape[1], combined_image.shape[0])

    try:
        content_text = _call_openai_compatible(
            base_url or DEFAULT_VISION_BASE_URL,
            api_key,
            model or 'qwen-vl-plus',
            COMBINED_VISION_PROMPT,
            combined_image,
            max_tokens=1200,
        )
        logger.info("视觉AI原始返回: %s", content_text[:500])

        parsed = _extract_json_obj(content_text)

        # 提取联系人名
        contact_name = str(parsed.get("contact_name", "")).strip()

        # 提取消息
        messages = parsed.get("messages") or []
        cleaned = []
        for msg in messages:
            role = str(msg.get("role", "other")).strip().lower()
            if role not in ("self", "other"):
                role = "other"
            msg_text = str(msg.get("content", "")).strip()
            if not msg_text:
                continue
            entry: Dict[str, Any] = {"role": role, "content": msg_text}
            sender = str(msg.get("sender", "")).strip()
            if sender:
                entry["sender"] = sender
            cleaned.append(entry)

        logger.info("识别完成: contact_name='%s', %d 条消息", contact_name, len(cleaned))
        return {
            "contact_name": contact_name,
            "messages": cleaned,
        }

    except Exception as e:
        import traceback as _tb
        logger.error("竖条图识别失败: %s\n%s", e, _tb.format_exc())
        return {"contact_name": "", "messages": []}





def capture_chat_image(window_helper, prefer_background=False):
    """截取聊天区。

    Args:
        prefer_background: True 时优先用 PrintWindow 抓窗口，避免被其他窗口遮挡；
                           失败会自动回退前台截图。
    """
    import numpy as np
    rect = window_helper.get_chat_area_rect()
    if not rect:
        return None

    if prefer_background:
        try:
            from utils import window_capture
            hwnd = window_helper.find_im_window()
            res = window_capture.capture_rect(hwnd, rect, prefer_background=True)
            if res.get("image") is not None:
                return res["image"]
            logger.warning("后台抓取聊天区失败(%s)，回退前台截图", res.get("reason", ""))
        except Exception as e:
            logger.warning("后台抓取聊天区异常: %s", e)

    try:
        pil_img = ImageGrab.grab(bbox=rect)
        img = cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)

        return img
    except Exception as e:
        logger.error('聊天截图失败: %s', e)
        return None







def find_input_box_position(api_key: str, image_bgr, model: Optional[str] = None, base_url: Optional[str] = None) -> Optional[Dict[str, int]]:
    if not api_key or image_bgr is None:
        return None
    content = _call_openai_compatible(base_url or DEFAULT_VISION_BASE_URL, api_key, model or 'qwen-vl-plus', INPUT_BOX_PROMPT, image_bgr, max_tokens=200)
    data = _extract_json_obj(content)
    try:
        x = int(data['x'])
        y = int(data['y'])
        return {'x': x, 'y': y}
    except Exception:
        return None


# ====== 联系人名称视觉 AI 识别 ======

CONTACT_NAME_VISION_PROMPT = """你是聊天名称识别助手。给你的是聊天窗口顶部区域的截图。

【背景信息】
- is_group={is_group}（true=是群聊, false=是私聊）
- 截图区域是聊天窗口顶部，通常显示联系人昵称或群聊名称
- 群聊名称后面通常跟着括号，括号里的数字表示群成员人数（如"工作群(15)"）
- 截图中可能包含返回箭头、搜索图标等 UI 元素，请忽略它们

【规则】
1. 找到最大、最醒目的那行文字，那就是联系人名称或群聊名称
2. 不要编造，严格基于图片中可见的文字
3. 如果识别不到有效名称，name 设为空字符串 ""

严格输出 JSON，不要输出多余文字（不要包含 markdown code block 包裹）：
{{"name": "群名或联系人名"}}"""


def recognize_contact_name(api_key: str, image_bgr, model=None, base_url=None, is_group: bool = False) -> tuple:
    """
    从聊天区域截图顶部裁切名称区域 → 视觉 AI 直接识别名称。
    
    流程：
    1. 裁切顶部区域（81% 宽 × 顶部区域），放大 3 倍
    2. 视觉 AI 直接看图提取名称
    """
    if not api_key or image_bgr is None:
        return "", 0
    try:
        img_h, img_w = image_bgr.shape[:2]
        # 裁切顶部名称区域：左边 81%（兼容长群名，右侧避开操作按钮），顶部 12%，底部往上缩2cm
        crop_y = int(img_h * 0.12)
        crop_x = int(img_w * 0.81)
        # 底部往上缩2cm（约75px @96DPI），确保不低于最小高度20px
        bottom_shrink = min(int(75 * img_h / 1080), crop_y - 20)
        crop_y = max(20, crop_y - bottom_shrink)
        top_region = image_bgr[:crop_y, :crop_x]

        prompt = CONTACT_NAME_VISION_PROMPT.format(
            is_group="true" if is_group else "false",
        )

        try:
            content = _call_openai_compatible(
                base_url or DEFAULT_VISION_BASE_URL,
                api_key,
                model or 'qwen-vl-plus',
                prompt,
                top_region,
                max_tokens=200,
            )

            logger.debug("名称识别视觉AI返回: %s", content[:200])
            parsed = _extract_json_obj(content)
            name = str(parsed.get("name", "")).strip()

            if not name:
                logger.info("视觉AI未识别到有效名称")
                return "", 0

            logger.info("视觉AI识别%s名称: %s",
                        "群聊" if is_group else "联系人", name)
            return name, 0

        except Exception as e:
            logger.warning("名称视觉AI识别失败: %s", e)
            return "", 0

    except Exception as e:
        logger.warning("识别联系人名称失败: %s", e)
        return "", 0


# ====== 联系号识别 ======

CONTACT_ID_PROMPT = """你是联系人信息识别助手。给你的是联系人个人资料页面的截图。

请严格输出 JSON，不要输出多余文字。格式如下：
{"contact_id": "联系号字符串", "nickname": "昵称"}

规则：
1. 找到"联系号"字段，提取冒号或"："后面的联系号。
2. 同时提取昵称。
3. 如果找不到联系号，contact_id 设为空字符串 ""。
4. 如果找不到昵称，nickname 设为空字符串 ""。
5. 不要编造不存在的信息。
"""


def recognize_contact_id(api_key: str, image_bgr, model: Optional[str] = None, base_url: Optional[str] = None) -> Optional[Dict[str, str]]:
    """从个人资料页面截图识别联系号"""
    if not api_key or image_bgr is None:
        return None
    content = _call_openai_compatible(
        base_url or DEFAULT_VISION_BASE_URL,
        api_key,
        model or 'qwen-vl-plus',
        CONTACT_ID_PROMPT,
        image_bgr,
        max_tokens=200,
    )
    data = _extract_json_obj(content)
    contact_id = str(data.get("contact_id", "")).strip()
    nickname = str(data.get("nickname", "")).strip()
    if not contact_id:
        return None
    return {"contact_id": contact_id, "nickname": nickname}
