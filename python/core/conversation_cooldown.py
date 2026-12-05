# -*- coding: utf-8 -*-
"""
会话冷却

用于网页平台：
- 同一个会话连续 3 次处理都拿不到“新的对方消息”，就冷却 10 分钟
- 会话行预览/时间变化会改变行指纹，自动解除冷却
- 回复成功后立即清除该会话的计数

指纹由会话行的截图哈希生成，不需要依赖联系人名。
"""
import hashlib
import logging
import threading
import time

import numpy as np

logger = logging.getLogger("cooldown")

COOLDOWN_SECONDS = 600
MAX_NO_NEW_ATTEMPTS = 3
ENTRY_TTL_SECONDS = 6 * 3600  # 6 小时没再出现的条目直接清掉


def row_fingerprint(image_bgr, contact_rect, dot, dpi_scale=1.0, row_height=120):
    """根据会话行截图生成指纹。

    Args:
        image_bgr: 会话列表截图（BGR）
        contact_rect: 会话列表区域 (left, top, right, bottom)
        dot: 角标 (screen_x, screen_y, radius)
        dpi_scale: 系统缩放
        row_height: 行高（逻辑像素）
    """
    if image_bgr is None or not contact_rect:
        return ""
    left, top, right, bottom = contact_rect
    scale = dpi_scale if dpi_scale and dpi_scale > 0 else 1.0

    # 角标是屏幕坐标，转成截图内坐标
    cx = int(dot[0]) - left
    cy = int(dot[1]) - top
    half = int(row_height * scale / 2)
    y1 = max(0, cy - half)
    y2 = min(image_bgr.shape[0], cy + half)
    if y2 <= y1:
        return ""
    row = image_bgr[y1:y2, :, :]
    if row.size == 0:
        return ""
    small = row[::4, ::4]
    return hashlib.md5(np.ascontiguousarray(small).tobytes()).hexdigest()


class ConversationCooldown:
    def __init__(self, cooldown_seconds=COOLDOWN_SECONDS,
                 max_attempts=MAX_NO_NEW_ATTEMPTS):
        self.cooldown_seconds = cooldown_seconds
        self.max_attempts = max_attempts
        self._entries = {}
        self._lock = threading.Lock()

    def _entry(self, key):
        return self._entries.get(key)

    def is_cooled(self, key):
        if not key:
            return False
        now = time.time()
        with self._lock:
            self._prune(now)
            e = self._entries.get(key)
            if not e:
                return False
            return e.get("until", 0) > now and e.get("count", 0) >= self.max_attempts

    def record_no_new(self, key):
        if not key:
            return
        now = time.time()
        with self._lock:
            self._prune(now)
            e = self._entries.setdefault(key, {"count": 0, "until": 0, "seen": now})
            e["count"] += 1
            e["seen"] = now
            if e["count"] >= self.max_attempts and e["until"] <= now:
                e["until"] = now + self.cooldown_seconds
                logger.info("会话进入冷却: key=%s, %d 次无新消息，冷却 %d 秒",
                            key[:8], e["count"], self.cooldown_seconds)
            else:
                logger.info("会话无新消息计数: key=%s, %d/%d",
                            key[:8], e["count"], self.max_attempts)

    def record_replied(self, key):
        if not key:
            return
        with self._lock:
            self._entries.pop(key, None)
        logger.info("会话回复成功，清除冷却计数: key=%s", key[:8])

    def reset(self, key=None):
        with self._lock:
            if key:
                self._entries.pop(key, None)
            else:
                self._entries.clear()

    def _prune(self, now):
        dead = [k for k, e in self._entries.items()
                if now - e.get("seen", now) > ENTRY_TTL_SECONDS
                and e.get("until", 0) <= now]
        for k in dead:
            self._entries.pop(k, None)


_cooldown = ConversationCooldown()


def get_cooldown():
    return _cooldown