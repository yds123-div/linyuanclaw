# -*- coding: utf-8 -*-
"""
视觉感知层 - OpenCV HSV 未读角标检测

在会话列表截图上检测红色未读角标，定位有未读消息的会话。
纯本地处理，毫秒级完成。

默认参数针对微信的小圆点；网页平台可通过 unread_detection 配置覆盖
半径 / 面积 / 宽高比 / HSV 范围，以适配更大的数字角标。
"""
import logging
import time

import cv2
import numpy as np
from PIL import ImageGrab

logger = logging.getLogger("detector")


def badge_config_from_unread_cfg(cfg):
    """把平台配置里的 unread_detection 转成检测参数。

    只有显式配置了 radius_min / radius_max 才启用网页模式；
    否则返回 None，保持微信的旧参数不变。
    """
    if not cfg:
        return None
    if "radius_min" not in cfg and "radius_max" not in cfg:
        return None
    return {
        "radius_min": float(cfg.get("radius_min", 8)),
        "radius_max": float(cfg.get("radius_max", 18)),
        "aspect_min": float(cfg.get("aspect_min", 0.45)),
        "area_min": float(cfg.get("area_min", 20)),
        "area_max": float(cfg.get("area_max", 2500)),
        "color_h_min": int(cfg.get("color_h_min", 0)),
        "color_h_max": int(cfg.get("color_h_max", 10)),
        "color_s_min": int(cfg.get("color_s_min", 100)),
        "color_s_max": int(cfg.get("color_s_max", 255)),
        "color_v_min": int(cfg.get("color_v_min", 100)),
        "color_v_max": int(cfg.get("color_v_max", 255)),
    }


class RedDotDetector:
    """未读角标检测器"""

    def __init__(self, contact_list_rect=None):
        """
        contact_list_rect: 会话列表区域 (left, top, right, bottom)
        如果不提供，需要在调用 detect 时传入
        """
        self.contact_list_rect = contact_list_rect

        # 微信默认红色范围（未读红点色值，RGB(245, 60, 60) 附近）
        self.lower_red1 = np.array([0, 100, 100])
        self.upper_red1 = np.array([10, 255, 255])
        self.lower_red2 = np.array([160, 100, 100])
        self.upper_red2 = np.array([180, 255, 255])

    def _capture_region(self, rect):
        """截取屏幕指定区域，返回 OpenCV BGR 格式图像"""
        left, top, right, bottom = rect
        if right <= left or bottom <= top:
            logger.error("截图区域无效: %s (%s)", rect, (left, top, right, bottom))
            return None
        try:
            pil_img = ImageGrab.grab(bbox=rect)
            img = np.array(pil_img)
            return cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
        except Exception as e:
            logger.error("截图失败: %s", e)
            return None

    def _find_red_pixels(self, img, badge_cfg=None):
        """在图像中检测红色像素，返回红色掩码。

        badge_cfg 为空时沿用微信的固定 HSV 范围；
        非空时使用配置里的 H/S/V 范围，并保留 H=160-180 的红色另一端。
        """
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)

        if badge_cfg:
            lower1 = np.array([
                badge_cfg["color_h_min"],
                badge_cfg["color_s_min"],
                badge_cfg["color_v_min"],
            ])
            upper1 = np.array([
                badge_cfg["color_h_max"],
                badge_cfg["color_s_max"],
                badge_cfg["color_v_max"],
            ])
            lower2 = np.array([160, badge_cfg["color_s_min"], badge_cfg["color_v_min"]])
            upper2 = np.array([180, badge_cfg["color_s_max"], badge_cfg["color_v_max"]])
        else:
            lower1, upper1 = self.lower_red1, self.upper_red1
            lower2, upper2 = self.lower_red2, self.upper_red2

        mask1 = cv2.inRange(hsv, lower1, upper1)
        mask2 = cv2.inRange(hsv, lower2, upper2)
        mask = cv2.bitwise_or(mask1, mask2)

        # 形态学操作去噪
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel, iterations=1)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=1)

        return mask

    def _locate_red_dots(self, mask, dpi_scale=1.0, badge_cfg=None):
        """在红色掩码中定位角标位置，返回 [(cx, cy, radius), ...]

        dpi_scale: 系统缩放比例。面积/半径阈值随 DPI 缩放，
                   否则高 DPI 下正常的未读角标会被当成“太大”过滤掉。
        badge_cfg: 网页平台的角标参数；为空时用微信默认值。
        """
        scale = dpi_scale if dpi_scale and dpi_scale > 0 else 1.0
        if badge_cfg:
            radius_min = badge_cfg["radius_min"] * scale
            radius_max = badge_cfg["radius_max"] * scale
            area_min = badge_cfg["area_min"] * scale * scale
            area_max = badge_cfg["area_max"] * scale * scale
            aspect_min = badge_cfg["aspect_min"]
        else:
            area_min = 12 * scale * scale
            area_max = 500 * scale * scale
            radius_min = 6.5 * scale
            radius_max = 8.5 * scale
            aspect_min = 0.5

        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        dots = []

        for contour in contours:
            area = cv2.contourArea(contour)
            if area < area_min:
                continue
            if area > area_max:
                continue

            # 计算外接圆
            (cx, cy), radius = cv2.minEnclosingCircle(contour)
            # 角标的宽高比应该接近 1:1（圆形或短圆角矩形）
            x, y, w, h = cv2.boundingRect(contour)
            aspect = min(w, h) / max(w, h) if max(w, h) > 0 else 0

            aspect_ok = (aspect >= aspect_min) if badge_cfg else (aspect > aspect_min)
            if aspect_ok and radius_min <= radius <= radius_max:
                dots.append((int(cx), int(cy), int(radius)))

        return dots

    def _filter_sidebar_dots(self, dots, img_width, sidebar_range=None, dpi_scale=1.0):
        """只保留会话列表那一竖列的红点（X 固定范围 + 动态调整）

        Args:
            sidebar_range: 自定义 X 范围 {"left": int, "right": int}
                          为 None 时用默认值（已按 dpi_scale 换算）
            dpi_scale: 系统缩放比例，用于换算默认 X 范围
        """
        scale = dpi_scale if dpi_scale and dpi_scale > 0 else 1.0
        if sidebar_range:
            left_edge = sidebar_range.get("left", int(30 * scale))
            right_edge = sidebar_range.get("right", int(70 * scale))
        elif img_width < 50:
            # 小截图：用整个宽度的中间区域
            left_edge = 5
            right_edge = img_width - 5
        else:
            # 正常截图：联系人头像列范围（随 DPI 缩放）
            left_edge = int(30 * scale)
            right_edge = int(70 * scale)
        return [(x, y, r) for x, y, r in dots if left_edge < x < right_edge]

    def _group_dots_by_contact(self, dots, row_height=None):
        """将红点按联系人行分组

        每个联系人占据一行，红点 y 坐标相近的归为同一个会话。
        每组取最靠左边的红点。
        """
        if not dots:
            return []

        if row_height is None:
            ys = sorted(set(y for _, y, _ in dots))
            if len(ys) >= 2:
                gaps = [ys[i + 1] - ys[i] for i in range(len(ys) - 1)]
                gaps = [g for g in gaps if 20 < g < 200]  # 合理间距范围
                row_height = int(np.median(gaps)) if gaps else 60
            else:
                row_height = 60

        dots_sorted = sorted(dots, key=lambda d: d[1])
        groups = []
        current_group = [dots_sorted[0]]

        for dot in dots_sorted[1:]:
            if dot[1] - current_group[0][1] < row_height * 0.7:
                current_group.append(dot)
            else:
                groups.append(current_group)
                current_group = [dot]
        groups.append(current_group)

        result = []
        for group in groups:
            best = min(group, key=lambda d: d[0])  # x 最小
            result.append((best[0], best[1], best[2]))

        return result

    def _detect_in_image(self, img, screen_rect, sidebar_range=None,
                         dpi_scale=1.0, badge_cfg=None, group=True):
        """在给定的 BGR 图像里检测角标，返回屏幕绝对坐标。"""
        if img is None or img.size == 0:
            return []
        if screen_rect[2] <= screen_rect[0] or screen_rect[3] <= screen_rect[1]:
            return []

        mask = self._find_red_pixels(img, badge_cfg=badge_cfg)
        dots = self._locate_red_dots(mask, dpi_scale=dpi_scale, badge_cfg=badge_cfg)
        dots = self._filter_sidebar_dots(
            dots, img.shape[1], sidebar_range, dpi_scale=dpi_scale
        )
        if group:
            dots = self._group_dots_by_contact(dots)

        left, top = screen_rect[:2]
        return [(x + left, y + top, r) for x, y, r in dots]

    def detect(self, contact_list_rect=None, sidebar_range=None, dpi_scale=1.0,
               badge_cfg=None, capture=None):
        """检测会话列表中的未读角标，返回屏幕绝对坐标。

        Args:
            contact_list_rect: 会话列表区域 (left, top, right, bottom)
            sidebar_range: 自定义角标 X 范围 {"left": int, "right": int}
            dpi_scale: 系统缩放比例
            badge_cfg: 网页平台角标参数（半径/面积/宽高比/HSV）
            capture: 可选的无参截图函数，返回 BGR 图像（用于 PrintWindow）
        """
        rect = contact_list_rect or self.contact_list_rect
        if not rect:
            logger.error("未提供联系人列表区域")
            return []

        start = time.time()
        img = capture() if capture else self._capture_region(rect)
        if img is None:
            return []

        screen_dots = self._detect_in_image(
            img, rect, sidebar_range=sidebar_range,
            dpi_scale=dpi_scale, badge_cfg=badge_cfg, group=True,
        )

        elapsed = (time.time() - start) * 1000
        logger.info("角标检测完成: 发现 %d 个 (%.0fms)", len(screen_dots), elapsed)
        return screen_dots

    def detect_from_image(self, img, screen_rect, sidebar_range=None,
                          dpi_scale=1.0, badge_cfg=None):
        """直接对传入图像检测（调试/离线测试用）。"""
        return self._detect_in_image(
            img, screen_rect, sidebar_range=sidebar_range,
            dpi_scale=dpi_scale, badge_cfg=badge_cfg, group=True,
        )

    def detect_from_full_window(self, full_window_rect, sidebar_ratio_start=0.09,
                                sidebar_ratio_end=0.35, dpi_scale=1.0):
        """从完整窗口中检测红点（自动裁剪联系人列表区域）"""
        left, top, right, bottom = full_window_rect
        w = right - left

        contact_rect = (
            left + int(w * sidebar_ratio_start),
            top,
            left + int(w * sidebar_ratio_end),
            bottom,
        )
        return self.detect(contact_rect, dpi_scale=dpi_scale)

    def detect_total_message_dot(self, icon_bar_rect, badge_cfg=None):
        """检测左侧图标栏的“总消息”红点。

        Returns: True/False
        """
        img = self._capture_region(icon_bar_rect)
        if img is None:
            return False

        mask = self._find_red_pixels(img, badge_cfg=badge_cfg)

        if badge_cfg:
            dots = self._locate_red_dots(mask, dpi_scale=1.0, badge_cfg=badge_cfg)
            if dots:
                logger.info("总消息检测到角标: %d 个", len(dots))
                return True
            return False

        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            area = cv2.contourArea(contour)
            if area < 5:
                continue
            if area > 500:
                continue
            x, y, w, h = cv2.boundingRect(contour)
            img_height = img.shape[0]
            if 0.10 * img_height < y < 0.80 * img_height:
                logger.info("检测到总消息红点 (area=%d, y=%d, img_h=%d)", area, y, img_height)
                return True

        return False

    def detect_chat_button_dot(self, chat_button_rect, dpi_scale=1.0,
                               badge_cfg=None, capture=None):
        """检测左侧「聊天/消息」按钮上是否有未读角标。

        Args:
            chat_button_rect: 按钮区域 (left, top, right, bottom)
            dpi_scale: 系统缩放比例
            badge_cfg: 网页平台角标参数；为空时沿用“有红色像素即算”的旧逻辑
            capture: 可选的无参截图函数，返回 BGR 图像
        """
        img = capture() if capture else self._capture_region(chat_button_rect)
        if img is None:
            return False

        mask = self._find_red_pixels(img, badge_cfg=badge_cfg)

        if badge_cfg:
            dots = self._locate_red_dots(mask, dpi_scale=dpi_scale, badge_cfg=badge_cfg)
            if dots:
                logger.info("聊天按钮检测到未读角标 (%d 个)", len(dots))
                return True
            return False

        red_pixel_count = cv2.countNonZero(mask)
        if red_pixel_count > 8:
            logger.info("聊天按钮检测到红色 (%d px)", red_pixel_count)
            return True

        return False