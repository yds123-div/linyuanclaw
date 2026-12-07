# -*- coding: utf-8 -*-
"""回合级链路追踪。

一个 trace = 一次「触发 → 识别 → 判定 → 生成 → 后处理 → 发送 → 副作用」的回合。
在回复线程内用 thread-local 持有当前回合；没有活跃回合时所有调用都是 no-op。
任何追踪异常都不得影响回复流程，因此对外 API 一律吞掉异常。
"""
from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
import uuid
from datetime import datetime
from typing import Any, Optional

from core import trace_store

logger = logging.getLogger("trace")

APP_VERSION = "1.0.0"

_LOCAL = threading.local()

_SECRET_KEYS = {
    "api_key", "vision_api_key", "chat_api_key", "multimodal_api_key",
    "authorization", "auth", "secret", "hmac", "hmac_secret",
    "password", "mobile_token", "token",
}
_SK_RE = re.compile(r"sk-[A-Za-z0-9._\-]{8,}")
_BEARER_RE = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]+")
_DATA_IMG_RE = re.compile(r"(data:image/[a-zA-Z0-9.+-]+;base64,).*", re.S)
_MAX_STRING = 20000


# ---------------------------------------------------------------------------
# 脱敏
# ---------------------------------------------------------------------------

def _redact_str(value: str) -> str:
    if not value:
        return value
    if value.startswith("data:image/") and ";base64," in value[:64]:
        return _DATA_IMG_RE.sub(r"\1***", value)
    if len(value) > _MAX_STRING:
        return _redact_str(value[:_MAX_STRING]) + f"...[truncated {len(value) - _MAX_STRING} chars]"
    value = _SK_RE.sub("sk-***", value)
    value = _BEARER_RE.sub(r"\1***", value)
    return value


def redact(value: Any) -> Any:
    """递归打码：API key / 授权头 / sk- 令牌 / base64 图片。"""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            key = str(k).lower()
            if key in _SECRET_KEYS or key.endswith("_api_key"):
                out[k] = "***"
            else:
                out[k] = redact(v)
        return out
    if isinstance(value, (list, tuple, set)):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return _redact_str(value)
    return value


def hash_prompt(*parts: Any) -> str:
    h = hashlib.sha256()
    for part in parts:
        h.update(str(part or "").encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()[:16]


# ---------------------------------------------------------------------------
# 开关与当前回合
# ---------------------------------------------------------------------------

def enabled() -> bool:
    try:
        from config_manager import get_config
        return bool(get_config().get("trace_enabled", True))
    except Exception:
        return True


def current() -> Optional["TurnTrace"]:
    return getattr(_LOCAL, "turn", None)


# ---------------------------------------------------------------------------
# 回合对象
# ---------------------------------------------------------------------------

class TurnTrace:
    def __init__(self, contact: Optional[str] = None, platform: Optional[str] = None,
                 is_group: bool = False, trigger: Optional[dict] = None):
        self.id = uuid.uuid4().hex
        self.started_at = datetime.now().isoformat(timespec="seconds")
        self.contact = contact
        self.platform = platform
        self.is_group = bool(is_group)
        self.mode: Optional[str] = None
        self._t0 = time.perf_counter()
        self._payload: dict = {"trigger": redact(trigger or {})}
        self._outcome: Optional[str] = None
        self._reason: Optional[str] = None
        self._finished = False
        try:
            trace_store.write_start(self._record("running"))
        except Exception as e:
            logger.debug("链路 start 写入失败: %s", e)

    # -- 记录 ---------------------------------------------------------------
    def step(self, name: str, **data: Any) -> None:
        try:
            self._payload.setdefault("steps", []).append({
                "name": name,
                "at_ms": int((time.perf_counter() - self._t0) * 1000),
                "data": redact(data),
            })
        except Exception as e:
            logger.debug("链路 step 失败: %s", e)

    def record(self, key: str, value: Any) -> None:
        try:
            self._payload[key] = redact(value)
        except Exception as e:
            logger.debug("链路 record 失败: %s", e)

    def update(self, key: str, **fields: Any) -> None:
        try:
            target = self._payload.get(key)
            if not isinstance(target, dict):
                target = {}
                self._payload[key] = target
            target.update(redact(fields))
        except Exception as e:
            logger.debug("链路 update 失败: %s", e)

    def append(self, key: str, value: Any) -> None:
        try:
            self._payload.setdefault(key, []).append(redact(value))
        except Exception as e:
            logger.debug("链路 append 失败: %s", e)

    def set_contact(self, contact: Optional[str], platform: Optional[str] = None,
                    is_group: Optional[bool] = None, group_member_count: int = 0) -> None:
        if contact:
            self.contact = contact
        if platform:
            self.platform = platform
        if is_group is not None:
            self.is_group = bool(is_group)
        self.update("recognition", contact=contact, platform=platform,
                    is_group=self.is_group, group_member_count=group_member_count)

    def set_mode(self, mode: str) -> None:
        self.mode = mode

    def skip(self, reason: str, **data: Any) -> None:
        self.step("skip", reason=reason, **data)
        if self._outcome is None:
            self._outcome = "skipped"
        if self._reason is None:
            self._reason = reason

    # -- 结束 ---------------------------------------------------------------
    def finish(self, outcome: Optional[str] = None, reason: Optional[str] = None,
               **summary: Any) -> None:
        if self._finished:
            return
        self._finished = True
        if summary:
            try:
                self._payload.setdefault("finish", {}).update(redact(summary))
            except Exception:
                pass
        try:
            trace_store.write_finish(self._record(outcome or self._outcome or "abandoned",
                                                  reason or self._reason, **summary))
        except Exception as e:
            logger.debug("链路 finish 写入失败: %s", e)
        if getattr(_LOCAL, "turn", None) is self:
            _LOCAL.turn = None

    def _record(self, outcome: str, reason: Optional[str] = None, **summary: Any) -> dict:
        llm = self._payload.get("llm") if isinstance(self._payload.get("llm"), dict) else {}
        usage = llm.get("usage") if isinstance(llm.get("usage"), dict) else {}
        send = self._payload.get("send") if isinstance(self._payload.get("send"), dict) else {}
        prompts = self._payload.get("prompts") if isinstance(self._payload.get("prompts"), dict) else {}

        final = summary.get("final_reply")
        if final is None:
            final = send.get("final_reply")
        if final is None:
            bubbles = send.get("bubbles") or []
            final = bubbles[-1] if bubbles else None
        if final is None:
            final = self._payload.get("final_reply") or self._payload.get("raw_output")

        return {
            "id": self.id,
            "started_at": self.started_at,
            "finished_at": None if outcome == "running" else datetime.now().isoformat(timespec="seconds"),
            "contact": self.contact,
            "platform": self.platform,
            "is_group": 1 if self.is_group else 0,
            "mode": self.mode or self._payload.get("mode"),
            "outcome": outcome,
            "reason": (str(reason)[:1000] if reason else None),
            "final_reply": (str(final)[:2000] if final else None),
            "latency_ms": int((time.perf_counter() - self._t0) * 1000),
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "prompt_hash": prompts.get("hash") or summary.get("prompt_hash"),
            "app_version": APP_VERSION,
            "model": llm.get("model") or summary.get("model"),
            "temperature": llm.get("temperature"),
            "payload": self._payload,
            "replays": None,
        }


# ---------------------------------------------------------------------------
# 模块级便捷 API（全部 no-op 安全）
# ---------------------------------------------------------------------------

def start_turn(contact: Optional[str] = None, platform: Optional[str] = None,
               is_group: bool = False, trigger: Optional[dict] = None) -> Optional[TurnTrace]:
    try:
        if not enabled():
            return None
        old = current()
        if old is not None and not old._finished:
            old.finish("abandoned", reason="new_turn_started")
        turn = TurnTrace(contact=contact, platform=platform, is_group=is_group, trigger=trigger)
        _LOCAL.turn = turn
        return turn
    except Exception as e:
        logger.debug("start_turn 失败: %s", e)
        return None


def step(name: str, **data: Any) -> None:
    turn = current()
    if turn is not None:
        turn.step(name, **data)


def record(key: str, value: Any) -> None:
    turn = current()
    if turn is not None:
        turn.record(key, value)


def update(key: str, **fields: Any) -> None:
    turn = current()
    if turn is not None:
        turn.update(key, **fields)


def append(key: str, value: Any) -> None:
    turn = current()
    if turn is not None:
        turn.append(key, value)


def set_contact(contact: Optional[str], platform: Optional[str] = None,
                is_group: Optional[bool] = None, group_member_count: int = 0) -> None:
    turn = current()
    if turn is not None:
        turn.set_contact(contact, platform=platform, is_group=is_group,
                         group_member_count=group_member_count)


def set_mode(mode: str) -> None:
    turn = current()
    if turn is not None:
        turn.set_mode(mode)


def skip(reason: str, **data: Any) -> None:
    turn = current()
    if turn is not None:
        turn.skip(reason, **data)


def finish(outcome: Optional[str] = None, reason: Optional[str] = None,
           **summary: Any) -> None:
    turn = current()
    if turn is not None:
        turn.finish(outcome, reason=reason, **summary)