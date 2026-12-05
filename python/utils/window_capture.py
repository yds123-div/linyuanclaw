# -*- coding: utf-8 -*-
"""
后台窗口抓图工具

优先使用 PrintWindow(PW_RENDERFULLCONTENT) 直接抓目标窗口，不受其他窗口遮挡影响；
PrintWindow 连续失败、抓到黑图/纯色图或耗时过长时，自动回退到 ImageGrab 前台截图，
并在 10 分钟后重试 PrintWindow。

注意：
- 窗口最小化时两种方式都抓不到，调用方应先确保窗口未最小化。
- 回退到 ImageGrab 时，若目标窗口被其他窗口遮挡，截到的会是遮挡窗口的内容。
"""
import ctypes
import logging
import time
from ctypes import wintypes

import numpy as np
from PIL import ImageGrab

logger = logging.getLogger("window_capture")

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

PW_CLIENTONLY = 0x00000001
PW_RENDERFULLCONTENT = 0x00000002

SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0

MAX_ELAPSED_MS = 500.0          # 单次抓图超过这个耗时记为“慢”
MAX_CONSECUTIVE_FAILURES = 3    # 连续失败次数达到后回退
PRINTWINDOW_RETRY_SECONDS = 600 # 回退后多久重试 PrintWindow


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", BITMAPINFOHEADER),
        ("bmiColors", wintypes.DWORD * 3),
    ]


class _HwndState:
    def __init__(self):
        self.failures = 0
        self.fallback_until = 0.0
        self.last_mode = ""
        self.last_elapsed_ms = 0.0
        self.last_error = ""


_states = {}


def _state(hwnd):
    if hwnd not in _states:
        _states[hwnd] = _HwndState()
    return _states[hwnd]


def reset(hwnd=None):
    """清除抓图回退状态（测试/切换平台时用）"""
    if hwnd is None:
        _states.clear()
    else:
        _states.pop(hwnd, None)


def _get_window_rect(hwnd):
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    return (rect.left, rect.top, rect.right, rect.bottom)


def _image_is_invalid(img):
    """判断抓图是否可视作失败：空图、全黑、全白、近乎纯色。"""
    if img is None or img.size == 0:
        return True, "empty"
    if img.ndim != 3 or img.shape[2] < 3:
        return True, "bad-shape"

    small = img[::8, ::8]
    mean = float(small.mean())
    std = float(small.std())
    if mean < 3.0:
        return True, "black"
    if mean > 252.0:
        return True, "white"
    if std < 1.0:
        return True, "uniform"
    return False, ""


def _printwindow_capture(hwnd):
    """用 PrintWindow 抓整个窗口，返回 BGR 图像或 None。"""
    rect = _get_window_rect(hwnd)
    if not rect:
        return None
    left, top, right, bottom = rect
    width, height = right - left, bottom - top
    if width <= 0 or height <= 0:
        return None

    hdc = user32.GetWindowDC(hwnd)
    if not hdc:
        return None
    mem_dc = None
    bmp = None
    old_obj = None
    try:
        mem_dc = gdi32.CreateCompatibleDC(hdc)
        if not mem_dc:
            return None
        bmp = gdi32.CreateCompatibleBitmap(hdc, width, height)
        if not bmp:
            return None
        old_obj = gdi32.SelectObject(mem_dc, bmp)

        ok = user32.PrintWindow(hwnd, mem_dc, PW_RENDERFULLCONTENT)
        if not ok:
            # 老系统/部分窗口不支持 PW_RENDERFULLCONTENT
            ok = user32.PrintWindow(hwnd, mem_dc, 0)
        if not ok:
            return None

        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = width
        bmi.bmiHeader.biHeight = -height  # 负数 = 从上到下
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0  # BI_RGB

        buf = ctypes.create_string_buffer(width * height * 4)
        lines = gdi32.GetDIBits(mem_dc, bmp, 0, height, buf,
                                ctypes.byref(bmi), DIB_RGB_COLORS)
        if lines == 0:
            return None

        arr = np.frombuffer(buf, dtype=np.uint8)
        arr = arr.reshape((height, width, 4))
        # BGRA -> BGR
        return np.ascontiguousarray(arr[:, :, :3])
    except Exception as e:
        logger.warning("PrintWindow 抓图异常: %s", e)
        return None
    finally:
        try:
            if old_obj:
                gdi32.SelectObject(mem_dc, old_obj)
            if bmp:
                gdi32.DeleteObject(bmp)
            if mem_dc:
                gdi32.DeleteDC(mem_dc)
        except Exception:
            pass
        try:
            user32.ReleaseDC(hwnd, hdc)
        except Exception:
            pass


def _crop_to_screen_rect(img, win_rect, screen_rect):
    """把整窗截图裁剪到 screen_rect 指定的屏幕区域。"""
    if img is None:
        return None
    wl, wt, wr, wb = win_rect
    win_w, win_h = wr - wl, wb - wt
    if win_w <= 0 or win_h <= 0:
        return None

    sl, st, sr, sb = screen_rect
    rel_x1, rel_y1 = sl - wl, st - wt
    rel_x2, rel_y2 = sr - wl, sb - wt

    img_h, img_w = img.shape[:2]
    if img_w != win_w or img_h != win_h:
        # 某些窗口 PrintWindow 输出尺寸与 GetWindowRect 不完全一致
        sx = img_w / float(win_w)
        sy = img_h / float(win_h)
        rel_x1, rel_x2 = rel_x1 * sx, rel_x2 * sx
        rel_y1, rel_y2 = rel_y1 * sy, rel_y2 * sy

    x1 = max(0, min(img_w, int(round(rel_x1))))
    y1 = max(0, min(img_h, int(round(rel_y1))))
    x2 = max(0, min(img_w, int(round(rel_x2))))
    y2 = max(0, min(img_h, int(round(rel_y2))))
    if x2 <= x1 or y2 <= y1:
        return None
    return np.ascontiguousarray(img[y1:y2, x1:x2])


def _imagegrab_capture(rect):
    """前台屏幕截图（会被遮挡窗口影响）。"""
    try:
        pil_img = ImageGrab.grab(bbox=rect)
        img = np.array(pil_img)
        return np.ascontiguousarray(img[:, :, ::-1])  # RGB -> BGR
    except Exception as e:
        logger.error("ImageGrab 截图失败: %s", e)
        return None


def capture_rect(hwnd, screen_rect, prefer_background=True):
    """抓取目标窗口内 screen_rect 指定的屏幕区域。

    Args:
        hwnd: 目标窗口句柄
        screen_rect: (left, top, right, bottom) 屏幕坐标
        prefer_background: True 时优先 PrintWindow，False 时直接用 ImageGrab

    Returns:
        dict: {
            "image": np.ndarray | None,
            "mode": "printwindow" | "imagegrab" | "none",
            "elapsed_ms": float,
            "reason": str,
        }
    """
    st = _state(hwnd)
    now = time.time()
    result = {"image": None, "mode": "none", "elapsed_ms": 0.0, "reason": ""}

    if not hwnd or not screen_rect:
        result["reason"] = "no-window-or-rect"
        return result

    can_try_pw = prefer_background and now >= st.fallback_until
    if can_try_pw:
        t0 = time.time()
        win_rect = _get_window_rect(hwnd)
        img = _printwindow_capture(hwnd)
        img = _crop_to_screen_rect(img, win_rect, screen_rect) if win_rect else None
        elapsed = (time.time() - t0) * 1000.0
        invalid, why = _image_is_invalid(img)
        if not invalid and elapsed <= MAX_ELAPSED_MS:
            st.failures = 0
            st.last_mode = "printwindow"
            st.last_elapsed_ms = elapsed
            st.last_error = ""
            result.update(image=img, mode="printwindow", elapsed_ms=elapsed)
            return result

        st.failures += 1
        st.last_error = why or ("slow:%.0fms" % elapsed)
        logger.warning("PrintWindow 抓图失败(%d/%d): %s, 耗时 %.0fms",
                       st.failures, MAX_CONSECUTIVE_FAILURES, st.last_error, elapsed)
        if st.failures >= MAX_CONSECUTIVE_FAILURES:
            st.fallback_until = now + PRINTWINDOW_RETRY_SECONDS
            st.failures = 0
            logger.warning("PrintWindow 连续失败，回退前台截图，%d 秒后重试",
                           PRINTWINDOW_RETRY_SECONDS)

    # 回退：前台截图。先把目标窗口带到前台，否则会截到遮挡窗口。
    if user32.IsIconic(hwnd):
        result.update(image=None, mode="none", elapsed_ms=0.0, reason="minimized")
        return result
    if user32.GetForegroundWindow() != hwnd:
        try:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW
            user32.SetForegroundWindow(hwnd)
            user32.BringWindowToTop(hwnd)
            time.sleep(0.1)
        except Exception:
            pass

    t0 = time.time()
    img = _imagegrab_capture(screen_rect)
    elapsed = (time.time() - t0) * 1000.0
    invalid, why = _image_is_invalid(img)
    st.last_mode = "imagegrab"
    st.last_elapsed_ms = elapsed
    if invalid:
        st.last_error = why
        result.update(image=None, mode="none", elapsed_ms=elapsed, reason=why)
        return result
    result.update(image=img, mode="imagegrab", elapsed_ms=elapsed)
    return result


def get_last_status(hwnd):
    st = _state(hwnd)
    return {
        "mode": st.last_mode,
        "elapsed_ms": round(st.last_elapsed_ms, 1),
        "error": st.last_error,
        "fallback_remaining_s": max(0, int(st.fallback_until - time.time())),
    }