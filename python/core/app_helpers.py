# -*- coding: utf-8 -*-
"""
Lin渊Claw - 应用辅助工具
包含：SpamTracker（跨轮次刷屏检测）、BufferLogHandler、_validate_ai_config
"""
import time
import threading
import logging
from collections import Counter, deque

from core.globals import log_buffer


class SpamTracker:
    """跨轮次被动刷屏检测器
    
    机制：
    - 每次识别到对方消息时被动记录消息内容+时间戳
    - 滑动时间窗口内同一消息重复次数超过阈值 → 判定为刷屏（重复文字刷屏）
    - 触发后进入冷却期，冷却期内不再回复该联系人
    - 被动机制：不主动扫描，随正常消息处理流程自然积累
    """
    
    def __init__(self, window_seconds=120, threshold=5, cooldown_seconds=120):
        self._history = {}     # {contact: [(timestamp, content), ...]}
        self._cooldowns = {}   # {contact: cooldown_end_timestamp}
        self._last_seen = {}   # {contact: [content, ...]} 上一次识别到的可见历史
        self._lock = threading.Lock()
        self.window_seconds = window_seconds
        self.threshold = threshold      # 同一内容重复N次触发
        self.cooldown_seconds = cooldown_seconds

    def record(self, contact_name, messages=None):
        """被动记录对方消息内容（每次识别后调用）。

        只记录「上次识别之后新出现」的消息，避免把聊天记录里本来就有
        的重复内容每轮重新计数，导致正常历史被误判为刷屏。
        """
        now = time.time()
        with self._lock:
            if contact_name not in self._history:
                self._history[contact_name] = []
            if messages:
                contents = []
                for m in messages:
                    if m.get("role") == "other":
                        content = str(m.get("content", "")).strip()
                        if content:
                            contents.append(content)

                prev = self._last_seen.get(contact_name)
                if prev is None:
                    # 第一次看到这个会话：只把最后一条当作新消息，
                    # 不把整段历史一次性计入。
                    new_contents = contents[-1:] if contents else []
                elif contents[:len(prev)] == prev:
                    # 历史前缀一致，只有尾部是新消息
                    new_contents = contents[len(prev):]
                else:
                    # 会话切换/滚动导致可见历史变化，保守地只记最后一条
                    new_contents = contents[-1:] if contents else []

                self._last_seen[contact_name] = contents
                for content in new_contents:
                    self._history[contact_name].append((now, content))
            else:
                # 兼容旧调用：只记录时间戳
                self._history[contact_name].append((now, ""))
    
    def is_spamming(self, contact_name):
        """检查联系人是否在刷屏
        
        返回 (is_spam, duplicate_text, duplicate_count, in_cooldown)
        """
        now = time.time()
        with self._lock:
            # 检查冷却期
            if contact_name in self._cooldowns:
                if now < self._cooldowns[contact_name]:
                    return True, "", 0, True
                else:
                    del self._cooldowns[contact_name]
            
            # 清理过期记录并统计重复
            entries = self._history.get(contact_name, [])
            cutoff = now - self.window_seconds
            recent = [(t, c) for t, c in entries if t > cutoff]
            self._history[contact_name] = recent
            
            # 统计每个内容的出现次数
            contents = [c for _, c in recent if c]
            counter = Counter(contents)
            if counter:
                most_common_text, most_common_count = counter.most_common(1)[0]
                if most_common_count >= self.threshold:
                    self._cooldowns[contact_name] = now + self.cooldown_seconds
                    return True, most_common_text, most_common_count, False
            
            max_dup = counter.most_common(1)[0][1] if counter else 0
            return False, "", max_dup, False
    
    def reset(self, contact_name=None):
        """重置刷屏记录"""
        with self._lock:
            if contact_name:
                self._history.pop(contact_name, None)
                self._cooldowns.pop(contact_name, None)
                self._last_seen.pop(contact_name, None)
            else:
                self._history.clear()
                self._cooldowns.clear()
                self._last_seen.clear()


class BufferLogHandler(logging.Handler):
    """日志 Handler（写入全局 buffer，供前端实时拉取）"""
    
    def emit(self, record):
        from datetime import datetime
        entry = {
            "time": datetime.now().strftime("%H:%M:%S"),
            "level": record.levelname,
            "message": record.getMessage(),
        }
        log_buffer.append(entry)


def _validate_ai_config(c: dict):
    """校验 AI 配置是否完整"""
    if c.get("model_mode") == "unified":
        if not c.get("multimodal_api_key"):
            return "未配置全模态模型 API Key"
    else:
        if not c.get("vision_api_key"):
            return "未配置视觉模型 API Key"
        if not c.get("chat_api_key"):
            return "未配置文本模型 API Key"
    return None


def get_active_model_config(c: dict, purpose: str):
    """根据当前模式返回应使用的模型配置

    Args:
        c: 配置字典
        purpose: "vision" 或 "chat"

    Returns:
        (api_key, model, base_url) 三元组
    """
    if c.get("model_mode") == "unified":
        return (
            c.get("multimodal_api_key", ""),
            c.get("multimodal_model", ""),
            c.get("multimodal_base_url", ""),
        )
    if purpose == "vision":
        return (
            c.get("vision_api_key", ""),
            c.get("vision_model", ""),
            c.get("vision_base_url", ""),
        )
    else:
        return (
            c.get("chat_api_key", ""),
            c.get("chat_model", ""),
            c.get("chat_base_url", ""),
        )
