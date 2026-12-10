# -*- coding: utf-8 -*-
"""MCP 适配层 stub 端到端冒烟：不依赖真实桌面。

启动一个本地 stub FastAPI，再用真 MCP 客户端走完整闭环：
initialize → tools/list → prompts/get → session → scan → open → read →
context → review → send → disengage → end，以及 Key 脱敏和 admin 门禁。

用法：python scripts/mcp_e2e_stub.py
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def _build_app():
    from fastapi import FastAPI

    app = FastAPI()

    @app.get("/api/auth/token")
    def token():
        return {"code": 0, "token": "stub-token"}

    @app.get("/api/status")
    def status():
        return {
            "running": False,
            "monitor_running": False,
            "processing": False,
            "ai_ready": True,
            "wechat_windows": [],
            "active_hwnd": 919904,
        }

    @app.get("/api/ext/state")
    def ext_state():
        return {
            "ok": True,
            "running": False,
            "external_active": True,
            "current_unread": {"key": "k1", "contact": "测试联系人"},
        }

    @app.post("/api/ext/session/start")
    def session_start():
        return {"ok": True, "external_active": True, "stopped_auto_reply": False}

    @app.post("/api/ext/session/heartbeat")
    def session_hb():
        return {"ok": True}

    @app.post("/api/ext/session/end")
    def session_end():
        return {"ok": True, "external_active": False}

    @app.post("/api/ext/scan")
    def scan():
        return {"ok": True, "has_unread": True, "result": {"dots": [{"x": 907, "y": 712}]}}

    @app.post("/api/ext/open-next")
    def open_next():
        return {"ok": True, "opened": True, "current_unread": {"key": "k1"}, "hwnd": 919904}

    @app.post("/api/ext/read-current")
    def read_current():
        return {
            "ok": True,
            "contact_name": "测试联系人",
            "is_group": False,
            "has_message": True,
            "hwnd": 919904,
            "messages": [{"role": "other", "content": "在吗"}],
        }

    @app.post("/api/ext/context")
    def context():
        return {
            "ok": True,
            "transcript": "对方: 在吗",
            "latest_other": "在吗",
            "messages": [{"role": "other", "content": "在吗"}],
            "state": {},
            "rhythm": {},
            "knowledge": "",
        }

    @app.post("/api/ext/review")
    def review():
        return {"ok": True, "passed": True, "guard": {"ok": True, "reasons": []}, "quality": {}}

    @app.post("/api/ext/send")
    def send():
        return {"ok": True, "sent": "在", "verified": True, "memory_written": True}

    @app.post("/api/ext/disengage")
    def disengage():
        return {"ok": True, "disengaged": True}

    @app.post("/api/ext/cooldown")
    def cooldown():
        return {"ok": True, "minutes": 5}

    @app.get("/api/config")
    def config():
        return {"vision_api_key": "sk-secret", "chat_api_key": "", "model": "demo"}

    @app.post("/api/quit")
    def quit_app():
        return {"ok": True}

    @app.get("/api/wechat-windows")
    def windows():
        return {"windows": [], "active_hwnd": 0, "count": 0}

    @app.get("/api/memory/contacts")
    def contacts():
        return {"contacts": ["测试联系人"]}

    @app.get("/api/memory/groups")
    def groups():
        return {"groups": []}

    @app.get("/api/logs")
    def logs():
        return {"logs": [{"time": "1", "msg": "a"}, {"time": "2", "msg": "b"}]}

    @app.get("/api/traces")
    def traces():
        return {"traces": [], "total": 0}

    return app


def _parse(result) -> dict:
    return json.loads(result.content[0].text)


def _require(cond: bool, message: str) -> None:
    if not cond:
        raise AssertionError(message)


async def _run_client(port: int, *, admin: bool) -> None:
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client, StdioServerParameters

    env = {**os.environ, "LINYUANCLAW_API": f"http://127.0.0.1:{port}"}
    if admin:
        env["LINYUANCLAW_MCP_ADMIN"] = "1"
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(ROOT / "mcp_server.py")],
        env=env,
    )

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            names = {tool.name for tool in tools.tools}

            async def call(name: str, arguments: dict | None = None) -> dict:
                result = await session.call_tool(name, arguments or {})
                return _parse(result)

            if admin:
                _require("lc_admin_quit" in names, "admin tool missing in admin mode")
                _require("lc_admin_api" in names, "lc_admin_api missing in admin mode")
                data = await call("lc_admin_quit", {"confirm": True, "reason": "e2e"})
                _require(data.get("ok") is True, "lc_admin_quit failed")
                data = await call(
                    "lc_admin_config_get", {"confirm": True, "reason": "e2e"}
                )
                _require(
                    data["data"]["vision_api_key"] == "***",
                    "admin config get did not redact keys",
                )
                return

            for required in (
                "lc_status",
                "lc_scan_unread",
                "lc_open_next_unread",
                "lc_read_current_chat",
                "lc_send_reply",
                "lc_api_call",
            ):
                _require(required in names, f"tool missing: {required}")
            _require("lc_admin_quit" not in names, "admin tools leaked without flag")

            prompts = await session.list_prompts()
            _require(
                any(prompt.name == "mentor_skill" for prompt in prompts.prompts),
                "mentor_skill prompt missing",
            )
            prompt = await session.get_prompt("mentor_skill")
            _require(len(prompt.messages[0].content.text) > 100, "mentor prompt empty")

            _require((await call("lc_status")).get("ok") is True, "lc_status failed")
            _require(
                (await call("lc_start_session")).get("external_active") is True,
                "start session failed",
            )
            _require(
                (await call("lc_scan_unread")).get("has_unread") is True,
                "scan did not report unread",
            )
            opened = await call("lc_open_next_unread")
            _require(opened.get("opened") is True, "open-next failed")
            chat = await call("lc_read_current_chat", {"hwnd": opened.get("hwnd")})
            _require(
                chat.get("contact_name") == "测试联系人",
                "read-current contact mismatch",
            )
            context = await call("lc_build_context", {"contact": "测试联系人"})
            _require(context.get("transcript") == "对方: 在吗", "context failed")
            review = await call(
                "lc_review_reply", {"reply": "在", "contact": "测试联系人"}
            )
            _require(review.get("passed") is True, "review failed")
            sent = await call(
                "lc_send_reply",
                {
                    "text": "在",
                    "contact": "测试联系人",
                    "request_id": "e2e-1",
                    "hwnd": opened.get("hwnd"),
                },
            )
            _require(sent.get("ok") is True and sent.get("sent") == "在", "send failed")
            _require((await call("lc_disengage")).get("ok") is True, "disengage failed")
            _require((await call("lc_end_session")).get("ok") is True, "end session failed")

            config = await call("lc_api_call", {"path": "/api/config"})
            _require(
                config["data"]["vision_api_key"] == "***",
                "config response not redacted",
            )
            danger = await call(
                "lc_api_call", {"path": "/api/quit", "method": "POST"}
            )
            _require(
                danger.get("error") == "admin_required",
                "danger route not gated",
            )


def main() -> int:
    try:
        import uvicorn
    except ImportError:
        print("SKIP: uvicorn not installed (pip install -r requirements-mcp.txt uvicorn)")
        return 0

    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(_build_app(), host="127.0.0.1", port=port, log_level="error")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    if not server.started:
        print("FAIL: stub backend did not start")
        return 1

    try:
        asyncio.run(_run_client(port, admin=False))
        asyncio.run(_run_client(port, admin=True))
    except Exception as exc:  # noqa: BLE001 - 冒烟脚本直接打印失败原因
        print(f"FAIL: {type(exc).__name__}: {exc}")
        return 1
    finally:
        server.should_exit = True
        thread.join(timeout=5)

    print("PASS: MCP stub e2e")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())