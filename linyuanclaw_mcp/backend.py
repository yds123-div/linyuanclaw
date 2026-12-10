# -*- coding: utf-8 -*-
"""对 Lin渊Claw FastAPI 后端的本地 HTTP 客户端。"""

from __future__ import annotations

from typing import Any

import httpx

from .config import api_token, candidate_bases, request_timeout

_SECRET_KEYS = {
    "api_key",
    "apikey",
    "secret",
    "password",
    "token",
    "access_token",
    "refresh_token",
    "authorization",
}
_SECRET_SUFFIXES = ("_api_key", "_secret", "_password", "_token")


class BackendUnavailable(RuntimeError):
    """后端进程没有启动，或者连接中断。"""


class BackendError(RuntimeError):
    """后端返回了 4xx/5xx。"""

    def __init__(self, status: int, detail: Any):
        super().__init__(f"backend returned {status}: {detail}")
        self.status = status
        self.detail = detail


def _is_secret_key(key: str) -> bool:
    lowered = key.lower()
    return lowered in _SECRET_KEYS or lowered.endswith(_SECRET_SUFFIXES)


def redact(value: Any) -> Any:
    """递归脱敏 API Key / 密码类字段，保留空值原样。"""
    if isinstance(value, dict):
        return {
            key: ("***" if item else "") if _is_secret_key(str(key)) else redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


class Backend:
    """惰性连接：首次调用时发现端口并申请 token。"""

    def __init__(self, *, transport: httpx.BaseTransport | None = None):
        self._transport = transport
        self._client: httpx.Client | None = None
        self._base: str | None = None
        self._token: str | None = None

    # ====== 连接 ======

    def _fetch_token(self) -> str | None:
        if self._token:
            return self._token
        token = api_token()
        if token:
            self._token = token
            return token
        try:
            with httpx.Client(transport=self._transport, timeout=3.0) as client:
                resp = client.get(f"{self._base}/api/auth/token")
            if resp.status_code == 200:
                token = str((resp.json() or {}).get("token") or "").strip()
                if token:
                    self._token = token
        except Exception:
            # 开发模式后端不校验 token；拿不到就继续，让真正的请求暴露 401。
            pass
        return self._token

    def _connect(self) -> None:
        if self._client is not None:
            return

        last_error: Exception | None = None
        for base in candidate_bases():
            try:
                with httpx.Client(transport=self._transport, timeout=1.0) as probe:
                    resp = probe.get(f"{base}/api/status")
            except Exception as exc:  # noqa: BLE001 - 端口探测需要吞掉所有连接错误
                last_error = exc
                continue
            if resp.status_code != 200:
                continue
            try:
                data = resp.json()
            except ValueError:
                continue
            # 防止把别的本地服务误认成 Lin渊Claw
            if isinstance(data, dict) and (
                "running" in data or "monitor_running" in data
            ):
                self._base = base
                break

        if not self._base:
            suffix = f" 最后一次连接错误: {last_error}" if last_error else ""
            raise BackendUnavailable(
                "找不到运行中的 Lin渊Claw 后端。请先启动程序"
                "（开发模式 start_dev.bat，或已安装的应用）。" + suffix
            )

        headers: dict[str, str] = {}
        token = self._fetch_token()
        if token:
            headers["Authorization"] = f"Bearer {token}"

        self._client = httpx.Client(
            base_url=self._base,
            headers=headers,
            timeout=request_timeout(),
            transport=self._transport,
        )

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
        self._client = None
        self._base = None

    @property
    def base_url(self) -> str | None:
        return self._base

    # ====== 请求 ======

    def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        timeout: float | None = None,
    ) -> Any:
        self._connect()
        assert self._client is not None
        try:
            resp = self._client.request(method, path, json=json, timeout=timeout)
        except httpx.HTTPError as exc:
            self.close()
            raise BackendUnavailable(f"与后端连接中断: {exc}") from exc

        if resp.status_code >= 400:
            try:
                detail: Any = resp.json()
            except ValueError:
                detail = resp.text[:300]
            raise BackendError(resp.status_code, detail)

        try:
            return resp.json()
        except ValueError:
            return {"raw": resp.text}

    def get(self, path: str, **kwargs: Any) -> Any:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs: Any) -> Any:
        return self.request("POST", path, **kwargs)

    # ====== 常用读取 ======

    def status(self) -> Any:
        return self.get("/api/status")