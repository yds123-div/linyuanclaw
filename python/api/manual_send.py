# -*- coding: utf-8 -*-
"""人工代发核心：手机端与 MCP 外部编排共用。

与自动回复循环共用同一把发送锁，保证同一时刻只有一条消息在打字。
"""

from __future__ import annotations

import re
import threading
import time
from typing import Any

import core.globals as G

_DEDUPE_SECONDS = 120
_send_lock = threading.Lock()
_recent_lock = threading.Lock()
_recent: dict[str, tuple[float, dict[str, Any]]] = {}


class ManualSendError(Exception):
    """发送前置校验失败；routes 层把它转成 HTTP 响应。"""

    def __init__(self, status: int, payload: dict[str, Any]):
        super().__init__(str(payload.get("error") or "manual_send_error"))
        self.status = status
        self.payload = {"ok": False, **payload}


def _norm_name(value: str) -> str:
    return re.sub(r"\s+", "", str(value or "")).strip().lower()


def same_name(a: str, b: str) -> bool:
    na, nb = _norm_name(a), _norm_name(b)
    if not na or not nb:
        return False
    return na == nb or na in nb or nb in na


def _prune_recent(now: float) -> None:
    dead = [key for key, (ts, _) in _recent.items() if now - ts > _DEDUPE_SECONDS]
    for key in dead:
        _recent.pop(key, None)


def get_recent(request_id: str) -> dict[str, Any] | None:
    if not request_id:
        return None
    now = time.time()
    with _recent_lock:
        _prune_recent(now)
        hit = _recent.get(request_id)
        return dict(hit[1]) if hit else None


def _put_recent(request_id: str, result: dict[str, Any]) -> None:
    if not request_id:
        return
    with _recent_lock:
        _recent[request_id] = (time.time(), dict(result))


def pick_hwnd(preferred: int = 0) -> int:
    if preferred:
        return int(preferred)
    if not G.window_helper:
        return 0
    active = G.window_helper.get_active_hwnd()
    if active:
        return int(active)
    try:
        windows = G.window_helper.find_all_im_windows()
    except Exception:
        windows = []
    enabled = set(G.window_helper.get_enabled_hwnds() or [])
    all_enabled = not enabled
    for window in windows:
        if all_enabled or window.get("hwnd") in enabled:
            return int(window["hwnd"])
    return int(windows[0]["hwnd"]) if windows else 0


def current_contact(expected_contact: str = "") -> str:
    try:
        from ai.vision_analyzer import capture_chat_image
        from core.chat_recognizer import _ocr_contact_name

        img = capture_chat_image(G.window_helper, prefer_background=True)
        name = _ocr_contact_name(img) or ""
        if name:
            return name
    except Exception as exc:
        if getattr(G, "logger", None):
            G.logger.warning("识别当前会话失败: %s", exc)

    # 名称栏 OCR 失败时，回退到最近一次 read-current 的结果（仅 60 秒内且联系人匹配）
    fallback = str(getattr(G, "last_read_contact", "") or "").strip()
    last_at = float(getattr(G, "last_read_at", 0.0) or 0.0)
    if (
        fallback
        and expected_contact
        and same_name(fallback, expected_contact)
        and time.time() - last_at <= 60
    ):
        if getattr(G, "logger", None):
            G.logger.info("当前会话 OCR 为空，回退到最近一次识别结果: %s", fallback)
        return fallback
    return ""


def _blacklisted(contact: str) -> bool:
    if not contact:
        return False
    try:
        from ai.chat_memory import get_blacklist

        target = _norm_name(contact)
        return any(_norm_name(item) == target for item in get_blacklist())
    except Exception:
        return False


def _banned_hits(text: str, config: dict) -> list[str]:
    if not config.get("banned_words_enabled", False):
        return []
    words = [str(word).strip() for word in (config.get("banned_words") or [])]
    return [word for word in words if word and word in text]


def _recent_messages(contact: str, is_group: bool) -> list[dict]:
    if not contact:
        return []
    try:
        from ai.chat_memory import get_messages_for_contact

        return get_messages_for_contact(contact, limit=10, is_group=is_group) or []
    except Exception:
        return []


def _transfer_block(messages: list[dict], contact: str, config: dict) -> dict | None:
    try:
        from ai.human_transfer import check_need_transfer

        return check_need_transfer(messages, contact_name=contact, config=config)
    except Exception:
        return None


def _write_memory(contact: str, text: str) -> bool:
    if not contact:
        return False
    try:
        from ai.chat_memory import add_group_message, add_message, get_all_groups

        if contact in set(get_all_groups()):
            add_group_message(contact, "self", text, source="manual")
        else:
            add_message(contact, "self", text, source="manual")
        return True
    except Exception:
        return False


def send_manual_reply(
    text: str,
    *,
    contact: str = "",
    is_group: bool = False,
    force: bool = False,
    hwnd: int = 0,
    reason: str = "",
    request_id: str = "",
    enforce_policy: bool = False,
) -> dict[str, Any]:
    """把一条文本打进当前/指定聊天窗口。

    enforce_policy=True 时额外执行黑名单、违禁词和转人工检查（MCP 外部编排用）。
    注意：自动回复的「回复概率/深夜 30%/每小时上限」不适用于人工代发——
    那是防刷屏的自动策略，不是人工操作的权限。
    """
    text = str(text or "").strip()
    if not text:
        raise ManualSendError(400, {"error": "text_required", "message": "内容不能为空"})
    if len(text) > 300:
        raise ManualSendError(400, {"error": "text_too_long", "message": "单条不超过 300 字"})
    if force and not str(reason or "").strip():
        raise ManualSendError(400, {"error": "reason_required", "message": "force 发送必须填写 reason"})

    cached = get_recent(request_id)
    if cached is not None:
        return cached

    with G.processing_lock:
        if G.processing:
            raise ManualSendError(409, {"error": "processing", "message": "自动回复正在处理消息，请稍后再发"})

    if not _send_lock.acquire(blocking=False):
        raise ManualSendError(409, {"error": "send_busy", "message": "上一条消息还在发送"})

    try:
        if not G.window_helper:
            raise ManualSendError(503, {"error": "window_helper_unavailable"})
        if not G.rpa_executor:
            raise ManualSendError(503, {"error": "rpa_executor_unavailable"})

        hwnd = pick_hwnd(hwnd)
        if not hwnd:
            raise ManualSendError(404, {"error": "no_chat_window", "message": "没有可用的聊天窗口"})
        if not force and not G.window_helper.is_hwnd_enabled(hwnd):
            raise ManualSendError(
                409,
                {"error": "window_disabled", "message": "该窗口已停用，请先启用或选择强制发送"},
            )

        G.window_helper.set_active_hwnd(hwnd)
        G.window_helper.bring_to_front(hwnd)
        time.sleep(0.25)

        current = current_contact(contact)
        verified = False
        if contact and current:
            if same_name(current, contact):
                verified = True
            elif not force:
                raise ManualSendError(
                    409,
                    {
                        "error": "contact_mismatch",
                        "message": f"电脑当前打开的是「{current}」，不是「{contact}」",
                        "current_contact": current,
                    },
                )
        elif not force:
            raise ManualSendError(
                409,
                {
                    "error": "contact_unverified",
                    "message": "无法确认电脑当前打开的会话，请查看截图后选择强制发送",
                    "current_contact": current,
                },
            )

        from config_manager import get_config

        config = get_config()
        target = contact if verified else (current or contact)

        if enforce_policy:
            if _blacklisted(target):
                raise ManualSendError(
                    403, {"error": "blacklist", "message": f"「{target}」在黑名单中", "contact": target}
                )
            hits = _banned_hits(text, config)
            if hits:
                raise ManualSendError(
                    400,
                    {"error": "banned_words", "message": "回复命中违禁词", "hits": hits},
                )
            transfer = _transfer_block(_recent_messages(target, is_group), target, config)
            if transfer:
                raise ManualSendError(
                    409,
                    {"error": "human_transfer", "message": "该会话已触发转人工", "detail": transfer},
                )

        speed_min = int(config.get("typing_speed_min", 100) or 100)
        speed_max = int(config.get("typing_speed_max", 120) or 120)
        if speed_max < speed_min:
            speed_max = speed_min

        G.manual_send_active = True
        if G.rate_limiter:
            G.rate_limiter.lock_messages()
        if G.monitor:
            G.monitor.pause(hwnd)
        try:
            ok = G.rpa_executor.send_message(
                text,
                speed_min=speed_min,
                speed_max=speed_max,
                input_mode=config.get("input_mode", "mixed"),
                mixed_threshold=int(config.get("mixed_threshold", 60) or 60),
                english_paste_threshold=int(config.get("english_paste_threshold", 70) or 70),
            )
        finally:
            if G.monitor:
                G.monitor.resume(hwnd)
            if G.rate_limiter:
                G.rate_limiter.unlock_messages()
            G.manual_send_active = False

        if not ok:
            raise ManualSendError(
                500, {"error": "send_failed", "message": "打字或发送失败，请查看电脑端日志"}
            )

        mem_contact = contact if verified else (current or contact)
        memory_written = _write_memory(mem_contact, text)

        if getattr(G, "logger", None):
            G.logger.info(
                "人工代发: contact=%s verified=%s forced=%s reason=%s len=%d",
                mem_contact or "当前窗口", verified, force, reason or "-", len(text),
            )

        result: dict[str, Any] = {
            "ok": True,
            "sent": text,
            "current_contact": current or contact,
            "verified": verified,
            "memory_written": memory_written,
            "forced": force,
        }
        _put_recent(request_id, result)
        return result
    finally:
        G.manual_send_active = False
        _send_lock.release()