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


def web_other_signature(messages, limit=20):
    """网页平台：对方消息序列签名（只取 other，最近 limit 条）。

    用序列而不是单条内容判断“有没有新消息”，避免用户重复发
    “是的/哈哈”这类短消息时被 5 分钟同内容去重误判。
    """
    others = []
    for m in messages or []:
        if m.get("role") != "other":
            continue
        content = str(m.get("content", "")).strip()
        if content:
            others.append(content)
    return tuple(others[-limit:])


def row_identity_fingerprint(image_bgr, contact_rect, dot,
                             dpi_scale=1.0, row_height=82):
    """会话身份指纹：只取头像+昵称区域，忽略预览、时间和角标。

    用于“达到回复上限后的冷却”：消息预览变了、时间变了，
    仍然能认出是同一个人，从而在点开会话之前跳过，保留未读角标。
    """
    if image_bgr is None or not contact_rect:
        return ""
    left, top, _, _ = contact_rect
    scale = dpi_scale if dpi_scale and dpi_scale > 0 else 1.0
    cx = int(dot[0]) - left
    cy = int(dot[1]) - top
    half = int(row_height * scale / 2)
    y1 = max(0, cy - half)
    y2 = min(image_bgr.shape[0], cy + half)
    if y2 <= y1:
        return ""
    # 左 60%（头像+昵称），上 60%（排除下方消息预览）
    x2 = max(1, int(image_bgr.shape[1] * 0.6))
    row = image_bgr[y1:y2, :x2, :]
    row = row[:max(1, int(row.shape[0] * 0.6)), :, :]
    if row.size == 0:
        return ""
    small = row[::4, ::4]
    return hashlib.md5(np.ascontiguousarray(small).tobytes()).hexdigest()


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
    # 只取会话行左侧（头像/昵称/预览），忽略右侧时间列和角标；
    # 否则时间从“3小时前”变成“4小时前”会让冷却 key 失效。
    cut_x = max(1, int(image_bgr.shape[1] * 0.7))
    row = image_bgr[y1:y2, :cut_x, :]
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
            return e.get("until", 0) > now

    def force_cooldown(self, key, seconds=None):
        """直接让某个会话进入冷却（用于连续回复上限等场景）。"""
        if not key:
            return
        now = time.time()
        seconds = int(seconds or self.cooldown_seconds)
        with self._lock:
            e = self._entries.setdefault(key, {"count": 0, "until": 0, "seen": now})
            e["until"] = now + seconds
            e["seen"] = now
        logger.info("会话强制冷却: key=%s, %d 秒", key[:8], seconds)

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


class ReplyPacer:
    """连续回复限速：同一联系人 10 分钟内最多自动回复 5 次。"""

    def __init__(self, max_replies=0, window_seconds=600, cooldown_seconds=600):
        self.max_replies = max_replies
        self.window_seconds = window_seconds
        self.cooldown_seconds = cooldown_seconds
        self._events = {}
        self._until = {}
        self._lock = threading.Lock()

    def is_limited(self, contact_name):
        if not contact_name or self.max_replies <= 0:
            return False
        now = time.time()
        with self._lock:
            if self._until.get(contact_name, 0) > now:
                return True
            events = [t for t in self._events.get(contact_name, [])
                      if now - t < self.window_seconds]
            self._events[contact_name] = events
            if len(events) >= self.max_replies:
                self._until[contact_name] = now + self.cooldown_seconds
                logger.info("联系人「%s」达到连续回复上限(%d/%ds)，冷却 %d 秒",
                            contact_name, self.max_replies,
                            self.window_seconds, self.cooldown_seconds)
                return True
            return False

    def record_reply(self, contact_name):
        if not contact_name or self.max_replies <= 0:
            return
        now = time.time()
        with self._lock:
            events = [t for t in self._events.get(contact_name, [])
                      if now - t < self.window_seconds]
            events.append(now)
            self._events[contact_name] = events

    def at_limit(self, contact_name):
        """是否已达到窗口内回复上限（不改变冷却状态，供回复后再判断）。"""
        if not contact_name or self.max_replies <= 0:
            return False
        now = time.time()
        with self._lock:
            events = [t for t in self._events.get(contact_name, [])
                      if now - t < self.window_seconds]
            self._events[contact_name] = events
            return len(events) >= self.max_replies

    def reset(self, contact_name=None):
        with self._lock:
            if contact_name:
                self._events.pop(contact_name, None)
                self._until.pop(contact_name, None)
            else:
                self._events.clear()
                self._until.clear()


_cooldown = ConversationCooldown()
_pacer = ReplyPacer()


def get_cooldown():
    return _cooldown


def get_reply_pacer():
    return _pacer