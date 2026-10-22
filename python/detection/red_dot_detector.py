# -*- coding: utf-8 -*-
"""
视觉感知层 - OpenCV HSV 红点检测
在联系人列表截图上检测红色未读圆点，定位有未读消息的联系人
纯本地处理，毫秒级完成
"""
import logging
import time

import cv2
import numpy as np
from PIL import ImageGrab

logger = logging.getLogger("detector")


class RedDotDetector:
    """联系人列表红点检测器"""

    def __init__(self, contact_list_rect=None):
        """
        contact_list_rect: 联系人列表区域 (left, top, right, bottom)
        如果不提供，需要在调用 detect 时传入
        """
        self.contact_list_rect = contact_list_rect

        # HSV 红色范围（未读红点色值）
        # 红点大约是 RGB(245, 60, 60) 附近
        self.lower_red1 = np.array([0, 100, 100])
        self.upper_red1 = np.array([10, 255, 255])
        self.lower_red2 = np.array([160, 100, 100])
        self.upper_red2 = np.array([180, 255, 255])

    def _capture_region(self, rect):
        """截取屏幕指定区域，返回 OpenCV BGR 格式图像"""
        left, top, right, bottom = rect
        if right <= left or bottom <= top:
            logger.error("截图区域无效: %s", rect)
            return None
        try:
            pil_img = ImageGrab.grab(bbox=(left, top, right, bottom))
            img = np.array(pil_img)
            return cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
        except Exception as e:
            logger.error("截图失败: %s", e)
            return None

    def _find_red_pixels(self, img):
        """
        在图像中检测红色像素，返回红色掩码
        使用两个 HSV 范围覆盖红色色环两端
        """
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)

        mask1 = cv2.inRange(hsv, self.lower_red1, self.upper_red1)
        mask2 = cv2.inRange(hsv, self.lower_red2, self.upper_red2)
        mask = cv2.bitwise_or(mask1, mask2)

        # 形态学操作去噪
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel, iterations=1)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=1)

        return mask

    def _locate_red_dots(self, mask):
        """
        在红色掩码中定位红点位置
        返回: [(cx, cy, radius), ...] 红点中心坐标和半径
        """
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        dots = []

        for contour in contours:
            area = cv2.contourArea(contour)
            if area < 12:  # 太小，排除服务号/公众号小红点（通常 < 10px²）
                continue
            if area > 500:  # 太大，不是红点（可能是图片/头像的一部分）
                continue

            # 计算外接圆
            (cx, cy), radius = cv2.minEnclosingCircle(contour)
            # 红点的宽高比应该接近 1:1（圆形）
            x, y, w, h = cv2.boundingRect(contour)
            aspect = min(w, h) / max(w, h) if max(w, h) > 0 else 0

            if aspect > 0.5 and 7 <= radius <= 8:  # 真红点半径范围7-8，过滤头像中的红色干扰
                dots.append((int(cx), int(cy), int(radius)))

        return dots

    def _filter_sidebar_dots(self, dots, img_width, sidebar_range=None):
        """
        只保留联系人列表那一竖列的红点（X固定范围 + 动态调整）
        联系人头像列固定在 X=30-70，不管截图宽窄
        这样可以过滤掉右侧的红包和其他干扰

        Args:
            sidebar_range: 自定义侧边栏 X 范围 {"left": int, "right": int}
                          为 None 时用默认值 X=30-70
        """
        if sidebar_range:
            left_edge = sidebar_range.get("left", 30)
            right_edge = sidebar_range.get("right", 70)
        elif img_width < 50:
            # 小截图：用整个宽度的中间区域
            left_edge = 5
            right_edge = img_width - 5
        else:
            # 正常截图：固定联系人列范围
            left_edge = 30
            right_edge = 70
        return [(x, y, r) for x, y, r in dots if left_edge < x < right_edge]

    def _group_dots_by_contact(self, dots, row_height=None):
        """
        将红点按联系人行分组
        每个联系人占据一行，红点 y 坐标相近的归为同一个联系人
        row_height: 预估每行高度（像素），默认自动估算
        """
        if not dots:
            return []

        # 估算行高：根据红点 y 坐标间距的中位数
        if row_height is None:
            ys = sorted(set(y for _, y, _ in dots))
            if len(ys) >= 2:
                gaps = [ys[i + 1] - ys[i] for i in range(len(ys) - 1)]
                gaps = [g for g in gaps if 20 < g < 200]  # 合理间距范围
                row_height = int(np.median(gaps)) if gaps else 60
            else:
                row_height = 60

        # 按 y 坐标分组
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

        # 每组取最靠左边的红点（最接近联系人名称）
        result = []
        for group in groups:
            best = min(group, key=lambda d: d[0])  # x 最小
            result.append((best[0], best[1], best[2]))

        return result

    def detect(self, contact_list_rect=None, sidebar_range=None):
        """
        检测联系人列表中的红点
        返回: [(screen_x, screen_y, radius), ...] 红点在屏幕上的坐标

        Args:
            contact_list_rect: 联系人列表区域 (left, top, right, bottom)
            sidebar_range: 自定义侧边栏 X 范围 {"left": int, "right": int}
                          为 None 时用默认值
        """
        rect = contact_list_rect or self.contact_list_rect
        if not rect:
            logger.error("未提供联系人列表区域")
            return []

        start = time.time()
        img = self._capture_region(rect)
        if img is None:
            return []

        mask = self._find_red_pixels(img)
        dots = self._locate_red_dots(mask)
        dots = self._filter_sidebar_dots(dots, img.shape[1], sidebar_range)
        dots = self._group_dots_by_contact(dots)

        # 转换为屏幕绝对坐标
        left, top = rect[:2]
        screen_dots = [(x + left, y + top, r) for x, y, r in dots]

        elapsed = (time.time() - start) * 1000
        logger.info("红点检测完成: 发现 %d 个 (%.0fms)", len(screen_dots), elapsed)

        return screen_dots

    def detect_from_full_window(self, full_window_rect, sidebar_ratio_start=0.09, sidebar_ratio_end=0.35):
        """
        从完整窗口中检测红点（自动裁剪联系人列表区域）
        full_window_rect: (left, top, right, bottom)
        """
        left, top, right, bottom = full_window_rect
        w = right - left
        h = bottom - top

        contact_rect = (
            left + int(w * sidebar_ratio_start),
            top,
            left + int(w * sidebar_ratio_end),
            bottom
        )
        return self.detect(contact_rect)

    def detect_total_message_dot(self, icon_bar_rect):
        """
        检测左侧图标栏的"总消息"红点（头像下方，绿色气泡图标上）
        icon_bar_rect: 图标栏区域 (left, top, right, bottom)
        返回: True/False 是否有红点
        """
        img = self._capture_region(icon_bar_rect)
        if img is None:
            return False

        mask = self._find_red_pixels(img)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        # 调试：统计找到的红色区域
        found_contours = []
        for contour in contours:
            area = cv2.contourArea(contour)
            if area < 5:
                continue
            x, y, w, h = cv2.boundingRect(contour)
            found_contours.append((area, x, y))

        if found_contours:
            logger.debug("总消息检测: 找到 %d 个红色区域: %s",
                         len(found_contours), [(int(a), int(x), int(y)) for a, x, y in found_contours])

        for contour in contours:
            area = cv2.contourArea(contour)
            if area < 5:  # 太小，忽略噪点
                continue
            if area > 500:  # 太大，不是红点
                continue
            # 检查位置：总消息图标在图标栏上半部分
            x, y, w, h = cv2.boundingRect(contour)
            img_height = img.shape[0]
            # 放宽范围：10%-80%（头像+消息图标+通讯录等）
            if 0.10 * img_height < y < 0.80 * img_height:
                logger.info("检测到总消息红点 (area=%d, y=%d, img_h=%d)", area, y, img_height)
                return True

        logger.info("总消息无红点 (找到 %d 个红色区域但不在范围内)", len(found_contours))
        return False

    def detect_chat_button_dot(self, chat_button_rect):
        """
        检测左侧「聊天」按钮上是否有红色（简单检测，有红色 = 有未读消息）
        chat_button_rect: 聊天按钮区域 (left, top, right, bottom)
        返回: True/False
        """
        img = self._capture_region(chat_button_rect)
        if img is None:
            return False

        mask = self._find_red_pixels(img)

        red_pixel_count = cv2.countNonZero(mask)
        if red_pixel_count > 8:
            logger.info("聊天按钮检测到红色 (%d px)", red_pixel_count)
            return True

        return False
