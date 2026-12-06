# -*- coding: utf-8 -*-
"""
Soul 网页版语音转文字

流程：
1. 截取聊天区，OCR 左侧的语音时长（如 7s），从下往上取最新的语音；
2. 右键语音气泡，OCR 确认弹出菜单里有「转文字」；
3. 按回车选择第一项「转文字」；
4. 等待转写文字出现在语音下方，由调用方重新截图识别。

失败时不做任何猜测，返回 False，由上层用固定话术兜底。
"""
import ctypes
import logging
import re
import time

import cv2
import numpy as np

logger = logging.getLogger("voice_handler")

user32 = ctypes.windll.user32

VK_RETURN = 0x0D
VK_ESCAPE = 0x1B
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010

# 语音时长文本：7s / 12秒 / 3'' / 3″
VOICE_DURATION_RE = re.compile(r"^\s*(\d{1,3})\s*(s|S|秒|''|″|′|\")\s*$")

_ocr = None


def _get_ocr():
    global _ocr
    if _ocr is None:
        from rapidocr_onnxruntime import RapidOCR
        _ocr = RapidOCR()
    return _ocr


def _ocr_texts(image, scale=2.0):
    """OCR 图像，返回 [(x, y, text, conf)]，坐标已除以放大倍数。"""
    if image is None or image.size == 0:
        return []
    ocr = _get_ocr()
    res, _ = ocr(image)
    out = []
    for item in (res or []):
        try:
            box, text, conf = item
        except Exception:
            continue
        if float(conf) < 0.3 or not text:
            continue
        xs = [float(p[0]) / scale for p in box]
        ys = [float(p[1]) / scale for p in box]
        out.append(((min(xs) + max(xs)) / 2,
                    (min(ys) + max(ys)) / 2,
                    str(text), float(conf)))
    return out


def find_voice_durations(chat_img, chat_rect):
    """在聊天区截图中找左侧的语音时长文本。

    Returns:
        [{"x": screen_x, "y": screen_y, "duration": "7s"}, ...]
        按 y 从大到小（最新在下）排序
    """
    if chat_img is None or not chat_rect:
        return []
    h, w = chat_img.shape[:2]
    # 只看左下方，提高 OCR 命中率、减少干扰
    y0 = int(h * 0.25)
    crop = chat_img[y0:, :int(w * 0.65)]
    crop = cv2.resize(crop, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)

    rect_left, rect_top = chat_rect[0], chat_rect[1]
    results = []
    for cx, cy, text, conf in _ocr_texts(crop, scale=2.0):
        m = VOICE_DURATION_RE.match(text.strip())
        if not m:
            continue
        # 左侧语音气泡的时长位于左侧区域；排除右侧自己的语音
        if cx > w * 0.6:
            continue
        results.append({
            "x": int(rect_left + cx),
            "y": int(rect_top + y0 + cy),
            "duration": text.strip(),
        })
    results.sort(key=lambda d: d["y"], reverse=True)
    return results


def _right_click(x, y):
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.08)
    user32.mouse_event(MOUSEEVENTF_RIGHTDOWN, 0, 0, 0, 0)
    user32.mouse_event(MOUSEEVENTF_RIGHTUP, 0, 0, 0, 0)
    time.sleep(0.8)


def _press_enter():
    user32.keybd_event(VK_RETURN, 0, 0, 0)
    user32.keybd_event(VK_RETURN, 0, 0x0002, 0)
    time.sleep(1.6)


def _press_escape():
    user32.keybd_event(VK_ESCAPE, 0, 0, 0)
    user32.keybd_event(VK_ESCAPE, 0, 0x0002, 0)
    time.sleep(0.25)


def _ensure_foreground(wh, hwnd):
    """右键前确认目标窗口在前台，避免点到上层窗口。"""
    if user32.GetForegroundWindow() == hwnd:
        return True
    try:
        wh.bring_to_front(hwnd)
    except Exception as e:
        logger.warning("激活目标窗口失败: %s", e)
    time.sleep(0.4)
    fg = user32.GetForegroundWindow()
    if fg == hwnd:
        return True
    logger.warning("目标窗口不在前台（当前前台 hwnd=%s），跳过鼠标点击以免点错窗口", fg)
    return False


def _menu_has_convert(hwnd, screen_x, screen_y):
    """右键后 OCR 检查菜单里是否有「转文字」。

    直接用屏幕截图（窗口在前台时菜单一定可见），比 PrintWindow 更稳；
    菜单可能出现在点击位置的上面或下面，所以上下都截。
    """
    from PIL import ImageGrab

    sw = int(user32.GetSystemMetrics(0))
    sh = int(user32.GetSystemMetrics(1))
    x1 = max(0, int(screen_x) - 250)
    x2 = min(sw, int(screen_x) + 700)
    y1 = max(0, int(screen_y) - 450)
    y2 = min(sh, int(screen_y) + 520)
    if x2 <= x1 or y2 <= y1:
        return False

    img = None
    try:
        pil = ImageGrab.grab(bbox=(x1, y1, x2, y2))
        img = cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)
    except Exception as e:
        logger.warning("菜单截图失败，尝试 PrintWindow: %s", e)

    if img is None:
        from utils import window_capture
        full = window_capture._printwindow_capture(hwnd)
        win_rect = window_capture._get_window_rect(hwnd)
        if full is None or not win_rect:
            return False
        rel_x = int(screen_x - win_rect[0])
        rel_y = int(screen_y - win_rect[1])
        h, w = full.shape[:2]
        rx1 = max(0, rel_x - 250)
        ry1 = max(0, rel_y - 450)
        rx2 = min(w, rel_x + 700)
        ry2 = min(h, rel_y + 520)
        if rx2 <= rx1 or ry2 <= ry1:
            return False
        img = full[ry1:ry2, rx1:rx2]

    img = cv2.resize(img, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
    texts = [t for _, _, t, _ in _ocr_texts(img, scale=2.0)]
    joined = "".join(texts)
    found = "转文字" in joined
    if not found:
        logger.warning("右键菜单未找到「转文字」，OCR 文本: %s", joined[:160])
    return found


def convert_voices(c, count=1, max_attempts=2):
    """把最新的 count 条左侧语音转成文字。

    Args:
        c: 配置 dict
        count: 连续语音条数（1-3）
        max_attempts: 每条语音最多尝试次数

    Returns:
        dict: {"ok": bool, "converted": int, "reason": str}
    """
    import core.globals as G
    from ai.vision_analyzer import capture_chat_image

    wh = G.window_helper
    if not wh:
        return {"ok": False, "converted": 0, "reason": "window_helper_not_ready"}

    hwnd = wh.find_im_window()
    if not hwnd:
        return {"ok": False, "converted": 0, "reason": "window_not_found"}

    try:
        wh.bring_to_front(hwnd)
    except Exception:
        pass

    chat_rect = wh.get_chat_area_rect(hwnd)
    if not chat_rect:
        return {"ok": False, "converted": 0, "reason": "no_chat_rect"}

    count = max(1, min(int(count or 1), 3))
    converted = 0

    for idx in range(count):
        done = False
        for attempt in range(max_attempts):
            img = capture_chat_image(wh, prefer_background=True)
            if img is None:
                logger.warning("语音转文字: 第 %d 条第 %d 次截图失败", idx + 1, attempt + 1)
                continue
            durations = find_voice_durations(img, chat_rect)
            if not durations:
                logger.warning("聊天区未识别到语音时长文本（可能不是语音、已滚动或 OCR 失败）")
                return {"ok": False, "converted": converted, "reason": "no_voice_duration_found"}
            if len(durations) <= idx:
                logger.warning("语音数量不足: 识别到 %d 条，请求第 %d 条", len(durations), idx + 1)
                return {"ok": False, "converted": converted, "reason": "fewer_voices_than_requested"}
            target = durations[idx]
            logger.info("语音目标 #%d: 时长=%s 位置=(%d,%d)，共识别到 %d 条",
                        idx + 1, target["duration"], target["x"], target["y"], len(durations))
            # 第一次点时长本身，第二次稍微往气泡中间偏移
            click_x = target["x"] - (0 if attempt == 0 else 60)
            click_y = target["y"]
            if not _ensure_foreground(wh, hwnd):
                return {"ok": False, "converted": converted, "reason": "window_not_foreground"}
            _right_click(click_x, click_y)
            if _menu_has_convert(hwnd, click_x, click_y):
                _press_enter()
                converted += 1
                done = True
                break
            _press_escape()

        if not done:
            logger.warning("语音转文字失败: 第 %d 条, 已成功 %d 条（右键菜单未识别到「转文字」）",
                           idx + 1, converted)
            return {"ok": False, "converted": converted, "reason": "menu_without_convert"}

    logger.info("语音转文字完成: %d 条", converted)
    return {"ok": True, "converted": converted, "reason": ""}