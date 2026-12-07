# -*- coding: utf-8 -*-
"""
未读角标轮询器（网页聊天平台）

不依赖目标进程的 HandleCount，而是按固定间隔截图会话列表，检测红色未读角标：
- 有角标 → 触发一次自动回复流程
- 列表没有角标但左侧「消息」按钮有角标 → 先向上到顶，再向下，每次 2 格慢速扫描，上下各最多 5 屏
- 找到角标后保持当前滚动位置触发流程，处理结束后（resume）按净滚动量恢复原处
- 轮询本身不抢窗口焦点；只有真正处理消息时才由回复流程前置窗口
"""
import hashlib
import logging
import random
import threading
import time

import numpy as np

from core.conversation_cooldown import (
    get_cooldown, row_fingerprint, row_identity_fingerprint,
)

logger = logging.getLogger("unread_poller")

# 滚动查找参数：小步慢滚，避免列表还没渲染完就滚过头
SCROLL_STEP_NOTCHES = 2
SCROLL_SETTLE_SECONDS = 0.35
MAX_SCAN_SCREENS = 5
NOTCHES_PER_SCREEN = 8


def _image_fingerprint(img):
    if img is None:
        return ""
    small = img[::8, ::8]
    return hashlib.md5(np.ascontiguousarray(small).tobytes()).hexdigest()


class UnreadPoller:
    """按固定间隔检查未读角标的轮询器。"""

    def __init__(self, interval_ms=10000, callback=None):
        self.interval_ms = max(1000, int(interval_ms or 10000))
        self._callback = callback
        self._running = False
        self._paused = False
        self._thread = None
        self._last_trigger = 0.0
        self._pending_restore = 0  # 触发后需恢复的净滚轮次数：正=在下方需向上，负=在上方需向下
        self._last_scan = {}
        self._warned_missing_regions = False

    # ====== 生命周期 ======

    def start(self, callback=None):
        if callback:
            self._callback = callback
        if self._running:
            return
        self._running = True
        self._paused = False
        self._thread = threading.Thread(target=self._loop, daemon=True, name="unread-poller")
        self._thread.start()
        logger.info("未读角标轮询已启动: 间隔 %dms", self.interval_ms)

    def stop(self):
        self._running = False
        t = self._thread
        if t:
            t.join(timeout=3)
        self._thread = None
        logger.info("未读角标轮询已停止")

    def pause(self):
        self._paused = True
        logger.info("未读角标轮询暂停")

    def resume(self):
        self._paused = False
        self._last_trigger = time.time() + random.uniform(0.5, 1.0)
        logger.info("未读角标轮询恢复")
        self._restore_scroll_if_needed()

    def reset(self):
        self._last_trigger = 0.0
        self._pending_restore = 0
        self._last_scan = {}

    def is_running(self):
        return self._running

    def is_paused(self):
        return self._paused

    def get_last_scan(self):
        return dict(self._last_scan)

    # ====== 轮询 ======

    def _loop(self):
        while self._running:
            try:
                if not self._paused:
                    self.scan_once()
            except Exception as e:
                logger.error("未读轮询异常: %s", e, exc_info=True)
            # 分段睡眠，停止时能更快退出
            total = self.interval_ms / 1000.0
            total *= random.uniform(0.85, 1.15)
            slept = 0.0
            while self._running and slept < total:
                time.sleep(0.2)
                slept += 0.2

    # ====== 单次扫描 ======

    def scan_once(self, allow_when_stopped=False, trigger=True):
        """扫描一次未读角标。

        Args:
            allow_when_stopped: 调试时允许在未启动状态下扫描
            trigger: 发现角标时是否触发自动回复（调试时传 False）

        Returns:
            dict: 本次扫描结果（供调试接口使用）
        """
        import core.globals as G
        from config_manager import get_config
        from detection.red_dot_detector import badge_config_from_unread_cfg
        from utils import window_capture

        result = {
            "hwnd": 0, "pid": 0,
            "dots": [], "nav_badge": False,
            "capture_mode": "", "capture_ms": 0.0,
            "scrolled": False, "triggered": False,
            "error": "",
        }

        if not allow_when_stopped and (not G.is_running or G.processing):
            result["error"] = "not-running-or-processing"
            self._last_scan = result
            return result
        if self._paused and not allow_when_stopped:
            result["error"] = "paused"
            self._last_scan = result
            return result

        wh = G.window_helper
        rdd = G.red_dot_detector
        if not wh or not rdd:
            result["error"] = "components-not-ready"
            self._last_scan = result
            return result

        hwnd = wh.find_im_window()
        if not hwnd:
            result["error"] = "target-window-not-found"
            self._last_scan = result
            return result

        import ctypes
        from ctypes import wintypes
        pid_buf = wintypes.DWORD()
        wh.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_buf))
        pid = pid_buf.value
        result.update(hwnd=hwnd, pid=pid)

        c = get_config()
        active = c.get("active_platform", "")
        platform_cfg = (c.get("platforms", {}) or {}).get(active, {})
        unread_cfg = platform_cfg.get("unread_detection", {})
        badge_cfg = badge_config_from_unread_cfg(unread_cfg)
        if badge_cfg is None:
            badge_cfg = badge_config_from_unread_cfg({
                "radius_min": 8, "radius_max": 18, "aspect_min": 0.45,
            })

        if not wh.get_custom_regions() and not self._warned_missing_regions:
            logger.warning("当前平台未配置窗口区域，未读轮询可能使用微信默认区域")
            self._warned_missing_regions = True

        dpi = wh.get_dpi_scale(hwnd)
        contact_rect = wh.get_contact_list_rect(hwnd)
        if not contact_rect:
            result["error"] = "no-contact-list-rect"
            self._last_scan = result
            return result

        sidebar = wh.get_red_dot_sidebar_range(hwnd)
        cap = window_capture.capture_rect(hwnd, contact_rect)
        result["capture_mode"] = cap.get("mode", "")
        result["capture_ms"] = cap.get("elapsed_ms", 0.0)

        raw_dots = []
        if cap.get("image") is not None:
            raw_dots = rdd.detect_from_image(
                cap["image"], contact_rect,
                sidebar_range=sidebar, dpi_scale=dpi, badge_cfg=badge_cfg,
            )

        # 过滤冷却中的会话（例如临时排除某个未读会话）
        cooldown = get_cooldown()
        dots = []
        cooled = []
        for dot in raw_dots:
            key = row_fingerprint(cap.get("image"), contact_rect, dot, dpi)
            identity = row_identity_fingerprint(
                cap.get("image"), contact_rect, dot, dpi_scale=dpi)
            if (key and cooldown.is_cooled(key)) or (
                    identity and cooldown.is_cooled(identity)):
                cooled.append(dot)
            else:
                dots.append(dot)
        result["dots"] = [{"x": int(x), "y": int(y), "radius": int(r)} for x, y, r in dots]
        result["cooled_dots"] = len(cooled)

        # 左侧「消息」按钮的全局未读角标
        nav_rect = wh.get_chat_button_rect(hwnd)
        nav_badge = False
        if nav_rect:
            nav_cap = window_capture.capture_rect(hwnd, nav_rect)
            if nav_cap.get("image") is not None:
                nav_badge = rdd.detect_chat_button_dot(
                    nav_rect, dpi_scale=dpi, badge_cfg=badge_cfg,
                    capture=lambda: nav_cap["image"],
                )
        result["nav_badge"] = bool(nav_badge)

        if not dots and nav_badge and not cooled:
            logger.info("会话列表无可见角标，但导航有未读角标，开始向下滚动查找")
            found_dots, scrolled = self._scroll_scan(
                hwnd, contact_rect, sidebar, dpi, badge_cfg, cap.get("image")
            )
            result["scrolled"] = scrolled
            if found_dots:
                dots = found_dots
                result["dots"] = [{"x": int(x), "y": int(y), "radius": int(r)} for x, y, r in dots]

        if dots:
            if trigger:
                result["triggered"] = True
                self._trigger(hwnd, pid, dots)
        else:
            result["error"] = result["error"] or ("no-unread" if not nav_badge else "nav-only-scroll-no-result")

        # 调试扫描不触发流程，需要立即把列表滚回原处
        if not trigger and self._pending_restore != 0:
            self._restore_scroll_if_needed()

        self._last_scan = result
        return result

    # ====== 滚动查找 ======

    def _scroll_scan(self, hwnd, contact_rect, sidebar, dpi, badge_cfg, baseline_img):
        """导航有角标但列表无可见角标时，先向上到顶，再向下扫描。

        每一步只滚 SCROLL_STEP_NOTCHES 格并截图；找到角标就停在当前位置，
        处理结束后按净滚动量恢复原位。上下各最多 MAX_SCAN_SCREENS 屏。
        """
        import core.globals as G
        from utils import window_capture

        left, top, right, bottom = contact_rect
        cx = (left + right) // 2
        cy = (top + bottom) // 2
        step = SCROLL_STEP_NOTCHES
        max_steps = MAX_SCAN_SCREENS * (NOTCHES_PER_SCREEN // step)
        net_notches = 0
        previous_fp = _image_fingerprint(baseline_img)

        def scan_direction(direction, max_count):
            nonlocal net_notches, previous_fp
            for _ in range(max_count):
                if not G.rpa_executor:
                    return None, True
                if not G.rpa_executor.scroll_at(cx, cy, direction, times=step):
                    return None, True
                net_notches += step if direction == "down" else -step
                time.sleep(SCROLL_SETTLE_SECONDS)

                cap = window_capture.capture_rect(hwnd, contact_rect)
                img = cap.get("image")
                if img is None:
                    return None, True
                fp = _image_fingerprint(img)
                if fp == previous_fp:
                    logger.info("滚动后画面未变化，停止向%s继续查找",
                                "下" if direction == "down" else "上")
                    return None, True
                previous_fp = fp

                dots = G.red_dot_detector.detect_from_image(
                    img, contact_rect,
                    sidebar_range=sidebar, dpi_scale=dpi, badge_cfg=badge_cfg,
                )
                from core.conversation_cooldown import (
                    get_cooldown, row_fingerprint, row_identity_fingerprint,
                )
                cooldown = get_cooldown()
                dots = [
                    d for d in dots
                    if not (
                        cooldown.is_cooled(row_fingerprint(img, contact_rect, d, dpi))
                        or cooldown.is_cooled(row_identity_fingerprint(
                            img, contact_rect, d, dpi_scale=dpi))
                    )
                ]
                if dots:
                    return dots, False
            return None, False

        # 1) 先向上到顶
        dots, stopped = scan_direction("up", max_steps)
        if dots:
            logger.info("向上滚动 %d 格后找到未读角标: %d 个",
                        abs(net_notches), len(dots))
            self._pending_restore = net_notches
            return dots, True
        if stopped:
            logger.info("已到列表顶部或无法继续向上，开始向下扫描")

        # 2) 从当前位置向下扫
        dots, _ = scan_direction("down", max_steps)
        if dots:
            logger.info("向下扫描后找到未读角标: %d 个（净滚动 %d 格）",
                        len(dots), net_notches)
            self._pending_restore = net_notches
            return dots, True

        # 3) 没找到：恢复到原位
        if net_notches:
            restore_dir = "up" if net_notches > 0 else "down"
            if not G.rpa_executor or not G.rpa_executor.scroll_at(
                    cx, cy, restore_dir, times=abs(net_notches)):
                logger.warning("滚动查找未找到角标，且恢复滚动位置失败")
            net_notches = 0
        return [], True

    def _restore_scroll_if_needed(self):
        offset = self._pending_restore
        if offset == 0:
            return
        import core.globals as G
        try:
            if G.rpa_executor and G.window_helper:
                hwnd = G.window_helper.find_im_window()
                rect = G.window_helper.get_contact_list_rect(hwnd) if hwnd else None
                if rect:
                    cx = (rect[0] + rect[2]) // 2
                    cy = (rect[1] + rect[3]) // 2
                    direction = "up" if offset > 0 else "down"
                    G.rpa_executor.scroll_at(cx, cy, direction, times=abs(offset))
        except Exception as e:
            logger.warning("恢复会话列表滚动位置失败: %s", e)
        finally:
            self._pending_restore = 0

    # ====== 触发 ======

    def _trigger(self, hwnd, pid, dots):
        now = time.time()
        if now - self._last_trigger < 3.0:
            logger.debug("未读轮询触发冷却中，跳过")
            return
        self._last_trigger = now
        logger.info("未读轮询检测到 %d 个角标，触发自动回复: hwnd=%s pid=%s",
                    len(dots), hwnd, pid)
        if self._callback:
            self._callback(1, hwnd, pid)