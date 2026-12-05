# -*- coding: utf-8 -*-
"""
速率限制 / 防风控模块
控制回复频率，避免被检测为异常行为
"""
import logging
import random
import threading
import time
from datetime import datetime

logger = logging.getLogger("rate_limiter")


class RateLimiter:
    """回复速率控制器"""

    def __init__(self, config):
        self.hourly_max = config.get("hourly_max", 30)
        self.daily_max = config.get("daily_max", 200)
        self.cooldown_seconds = config.get("cooldown_after_reply", 15)
        self.night_mode = config.get("night_mode", False)
        self.night_start = config.get("night_start", "23:00")
        self.night_end = config.get("night_end", "08:00")
        self.reply_rate = config.get("reply_rate", 0.95)
        # 保存全局默认值，平台级覆盖结束后可以还原
        self._base_limits = {
            "hourly_max": self.hourly_max,
            "daily_max": self.daily_max,
            "cooldown_after_reply": self.cooldown_seconds,
            "reply_rate": self.reply_rate,
        }

        self._lock = threading.Lock()
        self._message_locked = False
        self._last_reply_time = 0
        self._hourly_replies = []  # 时间戳列表
        self._daily_replies = []
        self._today = datetime.now().strftime("%Y-%m-%d")

    def can_reply(self, check_lock=True):
        """检查是否可以回复"""
        with self._lock:
            # 消息锁检查
            if check_lock and self._message_locked:
                return False, "消息处理中"

            # 日期重置
            today = datetime.now().strftime("%Y-%m-%d")
            if today != self._today:
                self._daily_replies.clear()
                self._today = today

            # 每日限制
            if len(self._daily_replies) >= self.daily_max:
                return False, f"已达每日上限 ({self.daily_max})"

            # 每小时限制
            now = time.time()
            self._hourly_replies = [t for t in self._hourly_replies if now - t < 3600]
            if len(self._hourly_replies) >= self.hourly_max:
                return False, f"已达每小时上限 ({self.hourly_max})"

            # 冷却时间
            if now - self._last_reply_time < self.cooldown_seconds:
                wait = self.cooldown_seconds - (now - self._last_reply_time)
                return False, f"冷却中 (等待 {wait:.0f} 秒)"

            # 深夜模式
            if self.night_mode and self._is_night_time():
                # 深夜模式降低回复率
                if random.random() > 0.3:  # 30% 概率允许回复
                    return False, "深夜模式"
                # 深夜冷却时间翻倍
                if now - self._last_reply_time < self.cooldown_seconds * 2:
                    return False, "深夜冷却中"

            # 回复率（概率性跳过）
            if random.random() > self.reply_rate:
                return False, "概率跳过"

            return True, "ok"

    def update_base_limits(self, hourly_max, daily_max,
                           cooldown_after_reply, reply_rate):
        """全局频率设置更新后，同步更新“默认值”，避免平台切换时回退到旧值。"""
        with self._lock:
            self._base_limits = {
                "hourly_max": int(hourly_max),
                "daily_max": int(daily_max),
                "cooldown_after_reply": int(cooldown_after_reply),
                "reply_rate": float(reply_rate),
            }

    def apply_overrides(self, cfg=None):
        """应用平台级频率限制；cfg 为空时还原全局默认值。"""
        cfg = cfg or {}
        with self._lock:
            base = self._base_limits
            self.hourly_max = int(cfg.get("hourly_max", base["hourly_max"]))
            self.daily_max = int(cfg.get("daily_max", base["daily_max"]))
            self.cooldown_seconds = int(cfg.get(
                "cooldown_after_reply", base["cooldown_after_reply"]))
            self.reply_rate = float(cfg.get("reply_rate", base["reply_rate"]))
        logger.info("频率限制已应用: 每小时 %d / 每天 %d / 回复率 %.2f / 冷却 %ds",
                    self.hourly_max, self.daily_max, self.reply_rate,
                    self.cooldown_seconds)

    def _is_night_time(self):
        """判断当前是否在深夜时段"""
        now = datetime.now().strftime("%H:%M")
        if self.night_start <= self.night_end:
            return self.night_start <= now <= self.night_end
        else:
            # 跨越午夜，如 23:00 ~ 08:00
            return now >= self.night_start or now <= self.night_end

    def record_reply(self):
        """记录一次回复"""
        with self._lock:
            now = time.time()
            self._last_reply_time = now
            self._hourly_replies.append(now)
            self._daily_replies.append(now)

    def record_failure(self):
        """记录一次失败"""
        pass

    def lock_messages(self):
        """锁定消息处理"""
        self._message_locked = True

    def unlock_messages(self):
        """解锁消息处理"""
        self._message_locked = False

    def is_message_locked(self):
        with self._lock:
            return self._message_locked

    def get_stats(self):
        with self._lock:
            now = time.time()
            hourly = len([t for t in self._hourly_replies if now - t < 3600])
            cooldown_remaining = 0
            if now - self._last_reply_time < self.cooldown_seconds:
                cooldown_remaining = int(self.cooldown_seconds - (now - self._last_reply_time))
            return {
                "hourly_count": hourly,
                "daily_count": len(self._daily_replies),
                "hourly_replies": hourly,
                "daily_replies": len(self._daily_replies),
                "night_mode": self.night_mode,
                "is_night": self.night_mode and self._is_night_time(),
                "cooldown_remaining": cooldown_remaining,
            }
