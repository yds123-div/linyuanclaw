# -*- coding: utf-8 -*-
"""
Lin渊Claw - 聊天内容识别模块
包含：打开未读会话、视觉AI识别聊天、判断是否回复、保存消息、@检测、获取联系ID
"""
import logging
import random
import re
import time
import json

import cv2
import numpy as np
from PIL import ImageGrab

import core.globals as G
# 使用 G.xxx 而非 from import，避免值拷贝导致启动时注入的实例为 None


def _open_first_unread_chat() -> bool:
    """点击首个未读会话（网页平台会跳过冷却中的会话）"""
    from config_manager import get_config
    from core.conversation_cooldown import (
    get_cooldown, row_fingerprint, row_identity_fingerprint,
)
    from detection.red_dot_detector import badge_config_from_unread_cfg
    from utils import window_capture

    hwnd = G.window_helper.find_im_window()
    if not hwnd:
        G.logger.error("未找到目标窗口")
        return False

    if not G.rpa_executor.activate_im():
        G.logger.warning("激活目标窗口失败，继续尝试")

    contact_rect = G.window_helper.get_contact_list_rect(hwnd)
    if not contact_rect:
        G.logger.warning("无法获取联系人列表区域")
        return False

    # 获取自定义红点侧边栏 X 范围（如果框选了的话）
    sidebar_range = G.window_helper.get_red_dot_sidebar_range(hwnd)
    dpi_scale = G.window_helper.get_dpi_scale(hwnd)

    c = get_config()
    platform_cfg = _get_active_platform_cfg(c)
    detection_method = (platform_cfg.get("message_detection", {}) or {}).get(
        "method", "handlecount")
    badge_cfg = badge_config_from_unread_cfg(
        (platform_cfg.get("unread_detection", {}) or {}))
    is_web = (detection_method == "unread_poll") or (badge_cfg is not None)

    contact_img = None
    if is_web:
        cap = window_capture.capture_rect(hwnd, contact_rect)
        contact_img = cap.get("image")
        dots = G.red_dot_detector.detect_from_image(
            contact_img, contact_rect,
            sidebar_range=sidebar_range,
            dpi_scale=dpi_scale,
            badge_cfg=badge_cfg,
        ) if contact_img is not None else []
    else:
        dots = G.red_dot_detector.detect(
            contact_rect, sidebar_range=sidebar_range, dpi_scale=dpi_scale)

    if not dots:
        if is_web:
            G.current_unread_key = ""
            G.current_unread_row_y = 0
            G.current_unread_identity = ""
            G.logger.info("未检测到未读会话")
            return False

        # 微信旧逻辑：联系栏无红点，检查聊天按钮是否有红点
        chat_btn = G.window_helper.get_chat_button_rect(hwnd)
        if chat_btn and c.get("chat_button_fallback", True) and G.red_dot_detector.detect_chat_button_dot(chat_btn):
            cb_x1, cb_y1, cb_x2, cb_y2 = chat_btn
            cx = random.randint(cb_x1 + 3, cb_x2 - 3)
            cy = random.randint(cb_y1 + 3, cb_y2 - 3)
            G.logger.info("聊天按钮有红点，双击定位: (%d,%d) 按钮区域=%s", cx, cy, chat_btn)
            G.rpa_executor.click_at(cx, cy)
            time.sleep(random.uniform(0.08, 0.15))
            G.rpa_executor.click_at(cx, cy, move=False)
            time.sleep(random.uniform(0.4, 0.7))

            dots = G.red_dot_detector.detect(
                contact_rect, sidebar_range=sidebar_range, dpi_scale=dpi_scale)
            if not dots:
                G.logger.info("双击聊天按钮后未检测到联系栏红点，退出")
                return False
            G.logger.info("双击聊天按钮后检测到 %d 个红点", len(dots))
        else:
            G.logger.info("未检测到未读消息（联系栏和聊天按钮均无红点）")
            return False

    # 从上到下选第一个不在冷却中的会话
    cooldown = get_cooldown()
    target = None
    target_key = ""
    target_identity = ""
    # 网页平台从下往上（最旧未读优先）；微信保持从上往下
    for dot in sorted(dots, key=lambda item: item[1], reverse=is_web):
        key = row_fingerprint(contact_img, contact_rect, dot, dpi_scale) if contact_img is not None else ""
        identity = row_identity_fingerprint(
            contact_img, contact_rect, dot, dpi_scale=dpi_scale
        ) if contact_img is not None else ""
        if (key and cooldown.is_cooled(key)) or (identity and cooldown.is_cooled(identity)):
            G.logger.info("跳过冷却中的会话: key=%s identity=%s", key[:8], identity[:8])
            continue
        target = dot
        target_key = key
        target_identity = identity
        break

    if target is None:
        G.current_unread_key = ""
        G.current_unread_row_y = 0
        G.current_unread_identity = ""
        G.logger.info("所有未读会话都在冷却中")
        return False

    G.current_unread_key = target_key
    G.current_unread_row_y = int(target[1])
    G.current_unread_identity = target_identity

    # 在角标左侧、会话行内部点击，避免点到右侧聊天区
    left, top, right, bottom = contact_rect
    scale = dpi_scale if dpi_scale and dpi_scale > 0 else 1.0
    offset = random.randint(int(30 * scale), int(80 * scale))
    click_x = max(left + 5, min(right - 5, target[0] - offset))
    click_y = max(top + 5, min(bottom - 5, target[1]))
    G.rpa_executor.click_at(click_x, click_y)
    G.logger.info("已单击首个未读会话: (%d, %d), key=%s", click_x, click_y, target_key[:8])
    return True


def _save_debug_images(img, name_bar_3x, ocr_result, strip_image, bubbles_info,
                       vision_fallback_bar=None, contact_name="", vision_result=None):
    """保存所有识别区域的调试图片，带标注"""
    return  # 默认关闭，避免客户端运行时不断写入调试图片
    import os
    debug_dir = os.path.join(os.path.dirname(__file__), '..', 'logs', 'debug_images')
    os.makedirs(debug_dir, exist_ok=True)
    ts = time.strftime("%H%M%S")

    def _put_text(target, text, pos, color=(0, 255, 0), scale=0.6, thick=1):
        cv2.putText(target, text, pos, cv2.FONT_HERSHEY_SIMPLEX, scale, color, thick, cv2.LINE_AA)

    # 1. 原始截图 + 标注 OCR 裁切区域
    if img is not None:
        img_annotated = img.copy()
        cv2.rectangle(img_annotated, (0, 4), (308, 48), (0, 0, 255), 2)
        _put_text(img_annotated, "OCR crop area [0:48, 0:308]", (10, 58), (0, 0, 255), 0.5)
        _put_text(img_annotated, f"img size: {img.shape[1]}x{img.shape[0]}", (10, img.shape[0] - 10), (200, 200, 200), 0.4)
        cv2.imwrite(os.path.join(debug_dir, f"{ts}_01_raw_capture.png"), img_annotated)

    # 2. OCR 名称栏裁切图（3x放大）+ 标注每个 OCR 结果
    if name_bar_3x is not None:
        bar_annotated = name_bar_3x.copy()
        if ocr_result:
            for item in ocr_result:
                bbox = item[0]
                text = item[1]
                conf = float(item[2])
                x1, y1 = int(bbox[0][0]), int(bbox[0][1])
                x2, y2 = int(bbox[2][0]), int(bbox[2][1])
                passed = conf > 0.5
                color = (0, 255, 0) if passed else (0, 0, 255)
                cv2.rectangle(bar_annotated, (x1, y1), (x2, y2), color, 2)
                label = f"'{text}' conf={conf:.2f} {'PASS' if passed else 'REJECT'}"
                _put_text(bar_annotated, label, (x1, max(0, y1 - 8)), color, 0.5)
        _put_text(bar_annotated, f"name_bar 3x: {name_bar_3x.shape[1]}x{name_bar_3x.shape[0]}", (5, 10), (200, 200, 200), 0.4)
        cv2.imwrite(os.path.join(debug_dir, f"{ts}_02_ocr_namebar.png"), bar_annotated)

    # 3. OCR 名称栏原始裁切（未放大）
    if img is not None:
        raw_bar = img[4:48, :308]
        if raw_bar.size > 0:
            cv2.imwrite(os.path.join(debug_dir, f"{ts}_03_ocr_namebar_raw.png"), raw_bar)

    # 4. OpenCV 竖条图 + 标注气泡信息
    if strip_image is not None:
        strip_annotated = strip_image.copy()
        y_offset = 0
        for i, b in enumerate(bubbles_info):
            bh = b.get("height", 0)
            is_name = b.get("is_name", False)
            role = b.get("role", "?")
            color = (0, 0, 255) if is_name else (0, 255, 0) if role == "other" else (255, 255, 0)
            cv2.rectangle(strip_annotated, (0, y_offset), (strip_image.shape[1], y_offset + bh), color, 1)
            label = f"[{i}] h={bh} role={role}"
            if is_name:
                label += " IS_NAME"
            _put_text(strip_annotated, label, (3, y_offset + 12), color, 0.35)
            y_offset += bh
        cv2.imwrite(os.path.join(debug_dir, f"{ts}_04_opencv_strip.png"), strip_annotated)

    # 5. 视觉AI兜底的名称栏（如果有）
    if vision_fallback_bar is not None:
        cv2.imwrite(os.path.join(debug_dir, f"{ts}_05_vision_fallback_bar.png"), vision_fallback_bar)

    # 6. 汇总文本
    summary_lines = [
        f"Time: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"Raw img: {img.shape if img is not None else 'None'}",
        f"OCR name_bar crop: img[4:48, :308]",
        f"OCR result: {ocr_result}",
        f"Contact name (final): '{contact_name}'",
        f"OpenCV bubbles: {len(bubbles_info) if bubbles_info else 0}",
        f"Strip size: {strip_image.shape if strip_image is not None else 'None'}",
        f"Vision fallback triggered: {vision_fallback_bar is not None}",
    ]
    summary_text = "\n".join(summary_lines)
    with open(os.path.join(debug_dir, f"{ts}_00_summary.txt"), "w", encoding="utf-8") as f:
        f.write(summary_text)

    G.logger.info("[调试] 已保存识别区域图片到 logs/debug_images/ (%s)", ts)


def _get_active_platform_cfg(c: dict):
    """获取当前激活平台的配置段。"""
    name = c.get("active_platform", "")
    return (c.get("platforms", {}) or {}).get(name, {}) or {}


def _get_recognition_method(c: dict):
    """当前平台的识别方式：opencv / raw_vision。"""
    cfg = _get_active_platform_cfg(c)
    return (cfg.get("message_recognition", {}) or {}).get("method", "opencv")


def _ocr_contact_name(img):
    """从聊天区顶部 OCR 会话名；失败返回空字符串。"""
    if img is None:
        return ""
    try:
        from rapidocr_onnxruntime import RapidOCR
        _ocr = RapidOCR()
        ocr_rect = G.window_helper.get_ocr_name_bar_rect()
        top_offset = ocr_rect.get("top", 4)
        crop_y = top_offset + ocr_rect.get("height", 44)
        crop_x = ocr_rect.get("width", 308)
        name_bar = img[top_offset:crop_y, :crop_x]
        if name_bar.size == 0:
            return ""
        name_bar_3x = cv2.resize(name_bar, None, fx=3.0, fy=3.0,
                                interpolation=cv2.INTER_LANCZOS4)
        ocr_result, _ = _ocr(name_bar_3x)
        if ocr_result:
            texts = [item[1] for item in ocr_result
                     if item[1] and float(item[2]) > 0.5]
            if texts:
                return " ".join(texts).strip()
    except Exception as e:
        G.logger.warning("OCR 识别名称失败: %s", e)
    return ""


def _recognize_raw_chat_image(c: dict, img):
    """网页平台：整张聊天截图交给视觉模型识别。"""
    from ai.vision_analyzer import recognize_raw_chat
    from core.app_helpers import get_active_model_config

    _vkey, _vmodel, _vurl = get_active_model_config(c, "vision")
    result = recognize_raw_chat(
        api_key=_vkey,
        image_bgr=img,
        model=_vmodel,
        base_url=_vurl,
    )

    contact_name = _ocr_contact_name(img)
    if not contact_name:
        contact_name = (result.get("contact_name") or "").strip()
    if not contact_name:
        contact_name = "未知联系人"

    messages = result.get("messages") or []
    has_message = bool(result.get("has_message", bool(messages)))
    G.logger.info("原始截图识别: 名称=%s, has_message=%s, %d 条消息",
                  contact_name, has_message, len(messages))

    return {
        "contact_name": contact_name,
        "messages": messages,
        "is_group": False,
        "group_member_count": 0,
        "has_message": has_message,
    }


def _is_voice_content(content: str) -> bool:
    return str(content or "").strip().startswith("[语音")


def _latest_voice_count(messages) -> int:
    """数上一条自己回复之后这一段里的对方语音条数（不要求连续），最多 3 条。"""
    count = 0
    for m in reversed(messages or []):
        role = m.get("role")
        content = str(m.get("content", "")).strip()
        if role == "self":
            break
        if role != "other":
            continue
        if _is_voice_content(content):
            count += 1
            if count >= 3:
                break
    return count


def _latest_other_text_usable(result) -> bool:
    """这一段未回消息里任意一条是可用的文本，就认为转写结果可用。"""
    if not result:
        return False
    messages = result.get("messages") or []
    for m in reversed(messages):
        if m.get("role") == "self":
            break
        content = str(m.get("content", "")).strip()
        if not content or _is_voice_content(content):
            continue
        if len(content) < 2:
            continue
        if any(ch.isalnum() or '一' <= ch <= '鿿' for ch in content):
            return True
    return False


def _recognize_raw_with_retries(c: dict, attempts=3, delay=0.9):
    """网页平台整图识别：空结果/最新不是对方时重试；语音先转文字。"""
    from ai.vision_analyzer import capture_chat_image

    last = None
    for i in range(attempts):
        if i > 0:
            time.sleep(delay)
        img = capture_chat_image(G.window_helper, prefer_background=True)
        if img is None:
            G.logger.warning("原始截图识别第 %d/%d 次截图失败", i + 1, attempts)
            continue
        result = _recognize_raw_chat_image(c, img)

        # 轮询由未读角标触发：有效结果应当是“最新一条为对方消息”。
        # 若最新一条被识别成 self，也重试，避免图片/表情包被排错位置导致漏回。
        if (result and result.get("messages")
                and result.get("has_message", True)
                and result["messages"][-1].get("role") == "other"):
            voice_count = _latest_voice_count(result.get("messages") or [])
            if voice_count > 0:
                G.logger.info("检测到 %d 条未转写语音，开始转文字", voice_count)
                from core.voice_handler import convert_voices
                conv = convert_voices(c, count=voice_count)
                if conv.get("ok"):
                    time.sleep(0.7)
                    img2 = capture_chat_image(G.window_helper, prefer_background=True)
                    if img2 is not None:
                        result2 = _recognize_raw_chat_image(c, img2)
                        if _latest_other_text_usable(result2):
                            # 视觉模型可能同时输出「语音气泡」和「转写文字」，
                            # 去掉占位符，避免它进入话术检索和 AI 上下文
                            _before = len(result2.get("messages") or [])
                            result2["messages"] = [
                                m for m in (result2.get("messages") or [])
                                if not _is_voice_content(m.get("content", ""))
                            ]
                            _removed = _before - len(result2["messages"])
                            if _removed:
                                G.logger.info("已转写，移除 %d 条语音占位符", _removed)
                            G.logger.info("语音转文字后重新识别成功")
                            return result2
                G.logger.warning("语音转文字失败/转写不可用: %s", conv)
                result["voice_unreadable"] = True
                return result
            return result

        last = result
        G.logger.info("原始截图识别为空或最新不是对方消息（第 %d/%d 次），准备重试",
                      i + 1, attempts)

    if last is not None:
        last["recognition_empty"] = True
        last["recognition_attempts"] = attempts
        G.logger.warning("原始截图识别连续 %d 次为空或没有新的对方消息", attempts)
    return last


def _recognize_current_chat(c: dict):
    """截图识别当前聊天窗口内容

    返回 dict: {contact_name, messages, is_group, group_member_count, has_message}
    或 None（识别失败）
    """
    from ai.vision_analyzer import (
        capture_chat_image, recognize_contact_id,
        recognize_chat_by_vision, recognize_contact_name,
    )
    from detection.bubble_verifier import create_bubble_strip

    recognition_method = _get_recognition_method(c)
    if recognition_method == "raw_vision":
        return _recognize_raw_with_retries(c)

    platform_cfg = _get_active_platform_cfg(c)
    is_web = (
        (platform_cfg.get("message_detection", {}) or {}).get("method") == "unread_poll"
        or (platform_cfg.get("message_recognition", {}) or {}).get("method") == "raw_vision"
    )
    img = capture_chat_image(G.window_helper, prefer_background=is_web)
    if img is None:
        G.logger.warning("聊天截图失败")
        return None

    # 第一步：OpenCV 检测气泡 → 裁剪 → 放大 → 拼竖条
    opencv_enabled = c.get("opencv_bubble_enabled", True)
    strip_image = None
    bubbles_info = []
    if opencv_enabled:
        try:
            # 从 window_helper 获取自定义裁剪参数和双线位置
            crop_params = G.window_helper.get_bubble_crop_params()
            line_params = G.window_helper.get_bubble_lines()
            strip_image, bubbles_info = create_bubble_strip(
                img,
                enable_group_reply=c.get("enable_group_reply", True),
                crop_params=crop_params,
                line_params=line_params,
            )
            if not bubbles_info:
                G.logger.warning("OpenCV 未检测到任何气泡")
                _save_debug_images(img, None, None, None, None)
                return None
            G.logger.info("OpenCV 竖条图已生成: %dx%d, %d 个条目", strip_image.shape[1], strip_image.shape[0], len(bubbles_info))

        except Exception as e:
            G.logger.error("OpenCV 竖条图生成失败: %s", e)
            _save_debug_images(img, None, None, None, None)
            return None
    else:
        G.logger.info("OpenCV 气泡检测已关闭，直接使用原始截图发送视觉AI")

    # 第二步：OCR 识别名称栏
    contact_name = ""
    name_bar_3x = None
    ocr_result = None
    vision_fallback_bar = None
    try:
        from rapidocr_onnxruntime import RapidOCR
        _ocr = RapidOCR()
        # 从 window_helper 获取 OCR 名称栏裁切区域（支持自定义框选）
        ocr_rect = G.window_helper.get_ocr_name_bar_rect()
        top_offset = ocr_rect.get("top", 4)
        crop_y = top_offset + ocr_rect.get("height", 44)
        crop_x = ocr_rect.get("width", 308)
        name_bar = img[top_offset:crop_y, :crop_x]
        name_bar_3x = cv2.resize(name_bar, None, fx=3.0, fy=3.0, interpolation=cv2.INTER_LANCZOS4)
        ocr_result, _ = _ocr(name_bar_3x)
        if ocr_result:
            ocr_texts = [item[1] for item in ocr_result if item[1] and float(item[2]) > 0.5]
            if ocr_texts:
                contact_name = " ".join(ocr_texts).strip()
        if contact_name:
            G.logger.info("OCR 识别名称: '%s'", contact_name)
    except Exception as e:
        G.logger.warning("OCR 识别名称失败: %s", e)

    # OCR 识别不出名称时，视觉 AI 兜底（与 OCR 用同一块区域）
    if not contact_name:
        G.logger.info("OCR 未识别到名称，尝试视觉 AI 兜底")
        try:
            from core.app_helpers import get_active_model_config
            _vkey, _vmodel, _vurl = get_active_model_config(c, "vision")
            vision_fallback_bar = img[top_offset:crop_y, :crop_x]
            _vision_name, _ = recognize_contact_name(
                api_key=_vkey,
                image_bgr=vision_fallback_bar,
                model=_vmodel,
                base_url=_vurl,
            )
            if _vision_name:
                contact_name = _vision_name.strip()
                G.logger.info("视觉 AI 兜底识别名称: '%s'", contact_name)
        except Exception as e:
            G.logger.warning("视觉 AI 兜底识别名称失败: %s", e)

    # 第三步：视觉 AI 识别消息内容（竖条图或原始截图）
    try:
        from core.app_helpers import get_active_model_config
        _vkey2, _vmodel2, _vurl2 = get_active_model_config(c, "vision")
        # OpenCV 关闭时直接传原始截图，开启时传竖条图
        _ai_image = strip_image if strip_image is not None else img
        combined_result = recognize_chat_by_vision(
            api_key=_vkey2,
            strip_image=_ai_image,
            model=_vmodel2,
            base_url=_vurl2,
        )
    except Exception as e:
        G.logger.error("视觉 AI 识别失败: %s", e)
        return None

    if not contact_name:
        contact_name = "未知联系人"

    messages = combined_result.get("messages") or []

    if not messages:
        G.logger.warning("视觉 AI 未返回任何消息")
        return None

    G.logger.info("视觉AI 合并识别: 名称=%s, %d 条消息",
                contact_name, len(messages))

    # 群聊检测：OpenCV 检测 NAME 标签
    opencv_has_name = any(b.get("is_name", False) for b in bubbles_info)
    if opencv_enabled:
        is_group = opencv_has_name
    else:
        # OpenCV 关闭时：通过联系人名中是否有括号数字判断群聊
        is_group = bool(re.search(r'\(\d+\)', contact_name))
    G.logger.info("群聊最终判定: %s（OpenCV NAME=%s）",
                "群聊" if is_group else "私聊",
                "有" if opencv_has_name else "无")

    group_member_count = 0

    # 从 OCR 名称中提取最后一个括号里的群人数
    # 群名可能含括号如 "群(2)名称(4)"，只有最后一个是真实人数
    _count_matches = re.findall(r'\((\d+)\)', contact_name)
    if _count_matches:
        group_member_count = int(_count_matches[-1])  # 取最后一个
        # 去掉末尾人数括号，用纯净群名做记忆key，避免人数变化导致记忆分裂
        contact_name = re.sub(r'\(\d+\)$', '', contact_name).strip()
        G.logger.info("群人数: %d, 纯净群名（去括号）: '%s'", group_member_count, contact_name)
        # 缓存真实群人数到记忆系统（持久化）
        try:
            from ai.chat_memory import set_group_member_count as _save_gmc
            _save_gmc(contact_name, group_member_count)
        except Exception:
            pass

    return {
        "contact_name": contact_name,
        "messages": messages,
        "is_group": is_group,
        "group_member_count": group_member_count,
    }


def _should_reply(messages):
    """判断是否应该回复"""
    if not messages:
        return False, "无消息"
    latest = messages[-1]
    if latest.get("role") != "other":
        return False, "最新一条不是对方消息"
    return True, "ok"


def _is_directed_at_me(messages: list, my_name: str) -> bool:
    """判断群聊中是否有人在@自己（精准模式只检测 @消息）"""
    if not my_name:
        return False
    for msg in messages:
        if msg.get("role") != "other":
            continue
        content = str(msg.get("content", ""))
        if f"@{my_name}" in content:
            return True
    return False


def _save_messages(c: dict, contact_name: str, messages, is_group: bool = False, mark_replied: bool = False):
    """保存截图消息到记忆。

    以记忆为权威，只补 OCR 窗口里记忆没有的新消息；人工发送的 self 消息也会入库。
    """
    from ai.chat_memory import merge_ocr_messages, attach_translation_async

    if not c.get("enable_memory", True) or not contact_name:
        return {"added": [], "skipped": 0, "order_conflict": False}

    result = merge_ocr_messages(
        contact_name,
        messages or [],
        is_group=is_group,
        source_self="manual",
        mark_replied=mark_replied,
    )
    if result.get("order_conflict"):
        G.logger.warning(
            "OCR 顺序与记忆冲突: 联系人=%s, 已按记忆序列合并（新增 %d 条）",
            contact_name, len(result.get("added") or []),
        )

    # 英文消息的翻译保持原有行为：异步补翻译，不阻塞回复。
    _added = [m for m in (result.get("added") or []) if m.get("role") == "other"]
    if _added:
        try:
            from core.app_helpers import get_active_model_config
            api_key, model, base_url = get_active_model_config(c, "chat")
            for item in _added:
                attach_translation_async(
                    contact_name, item, is_group=is_group,
                    api_key=api_key, model=model, base_url=base_url)
        except Exception as exc:
            G.logger.debug("调度消息翻译失败: %s", exc)
    return result


def _try_fetch_contact_id(c: dict, contact_name: str):
    """尝试自动获取联系人的通讯 ID（锚点模式）"""
    from ai.vision_analyzer import recognize_contact_id
    from ai.chat_memory import save_contact_id, get_contact_id
    
    three_dots_rect = None
    try:
        # 步骤1: 获取右上角三个点按钮位置
        three_dots_rect = G.window_helper.get_three_dots_rect()
        if not three_dots_rect:
            G.logger.warning("获取联系ID: 无法获取三个点按钮位置")
            return
        G.logger.info("获取联系ID: 三个点按钮区域 %s (%s)", three_dots_rect, contact_name)

        if not G.rpa_executor.activate_im():
            G.logger.warning("获取联系ID: 激活目标失败")
            return
        time.sleep(random.uniform(0.3, 0.6))

        # 步骤3: 随机点击三个点按钮
        td_x1, td_y1, td_x2, td_y2 = three_dots_rect
        click_x = random.randint(td_x1 + 3, td_x2 - 3)
        click_y = random.randint(td_y1 + 3, td_y2 - 3)
        G.logger.info("获取联系ID: 随机点击三个点按钮 (%d,%d)", click_x, click_y)
        G.rpa_executor.click_at(click_x, click_y)
        time.sleep(random.uniform(0.5, 0.8))

        # 步骤4: 获取头像按钮位置
        avatar_btn_rect = G.window_helper.get_avatar_button_rect()
        if not avatar_btn_rect:
            G.logger.warning("获取联系ID: 无法获取头像按钮位置")
            G.rpa_executor.press_escape()
            return
        G.logger.info("获取联系ID: 头像按钮区域 %s", avatar_btn_rect)

        ab_x1, ab_y1, ab_x2, ab_y2 = avatar_btn_rect
        click_x = random.randint(ab_x1 + 3, ab_x2 - 3)
        click_y = random.randint(ab_y1 + 3, ab_y2 - 3)
        G.logger.info("获取联系ID: 随机点击头像按钮 (%d,%d)", click_x, click_y)
        G.rpa_executor.click_at(click_x, click_y)
        time.sleep(random.uniform(0.5, 0.8))

        # 步骤6: 截图并识别联系号
        G.logger.info("获取联系ID: 等待弹窗弹出后截图...")
        hwnd = G.window_helper.find_im_window()
        if not hwnd:
            G.logger.warning("获取联系ID: 截图前找不到目标窗口")
            G.rpa_executor.close_popup_safe()
            return

        win_rect = G.window_helper.get_window_rect(hwnd)
        if not win_rect:
            G.logger.warning("获取联系ID: 获取窗口区域失败")
            G.rpa_executor.close_popup_safe()
            return

        wl, wt, wr, wb = win_rect
        # 微信号识别截图区域开关：开启时用自定义/锚点区域，关闭时用整个窗口
        if c.get("contact_id_screenshot_enabled", True):
            screenshot_rect = G.window_helper.get_contact_id_screenshot_rect(hwnd)
            if not screenshot_rect:
                screenshot_rect = (wl, wt, wr, wb)
        else:
            G.logger.info("微信号识别截图区域已关闭，使用整个窗口截图")
            screenshot_rect = (wl, wt, wr, wb)
        sl, st, sr, sb = screenshot_rect

        pil_img = ImageGrab.grab(bbox=(sl, st, sr, sb))
        img_bgr = cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)

        G.logger.info("获取联系ID: 开始AI识别联系ID...")
        result = None
        try:
            from core.app_helpers import get_active_model_config
            _vkey3, _vmodel3, _vurl3 = get_active_model_config(c, "vision")
            result = recognize_contact_id(
                api_key=_vkey3,
                image_bgr=img_bgr,
                model=_vmodel3,
                base_url=_vurl3,
            )
            G.logger.info("获取联系ID: AI识别结果 %s", result)
        except Exception as ocr_err:
            G.logger.error("获取联系ID: AI识别异常 %s", ocr_err)

        # 处理结果
        if result and result.get("contact_id"):
            contact_id = result["contact_id"].strip()
            G.logger.info("获取联系ID成功: %s → %s", contact_name, contact_id)
            save_contact_id(contact_name, contact_id)
            # 关闭弹窗
            G.logger.info("获取联系ID: 点击三个点按钮关闭弹窗")
            time.sleep(0.3)
            click_x = random.randint(td_x1 + 3, td_x2 - 3)
            click_y = random.randint(td_y1 + 3, td_y2 - 3)
            G.rpa_executor.click_at(click_x, click_y)
            time.sleep(0.5)
        else:
            G.logger.info("获取联系ID: 未识别到联系ID，跳过关闭")

    except Exception as e:
        G.logger.error("获取联系ID异常: %s", e, exc_info=True)
        try:
            if three_dots_rect:
                td_x1, td_y1, td_x2, td_y2 = three_dots_rect
                click_x = random.randint(td_x1 + 3, td_x2 - 3)
                click_y = random.randint(td_y1 + 3, td_y2 - 3)
                G.rpa_executor.click_at(click_x, click_y)
                time.sleep(0.3)
        except Exception:
            pass
