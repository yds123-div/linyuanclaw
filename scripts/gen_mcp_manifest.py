# -*- coding: utf-8 -*-
"""从 python/api/routes_*.py 生成 MCP 逃生口的路由清单。

用法：python scripts/gen_mcp_manifest.py
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ROUTES_DIR = ROOT / "python" / "api"
OUTPUT = ROOT / "linyuanclaw_mcp" / "route_manifest.json"

_METHODS = {"get", "post", "put", "delete", "patch"}

_DANGER_EXACT = {
    ("GET", "/api/integrity/restore/{filename:path}"),
    ("POST", "/api/start"),
    ("POST", "/api/stop"),
    ("POST", "/api/switch-user"),
    ("POST", "/api/logout-user"),
    ("POST", "/api/quit"),
    ("DELETE", "/api/custom-regions"),
    ("PUT", "/api/config"),
    ("DELETE", "/api/memory/all"),
    ("DELETE", "/api/memory/groups/all"),
    ("POST", "/api/token-stats/reset"),
    ("POST", "/api/token-stats/clear-history"),
    ("POST", "/api/stats/reset"),
    ("POST", "/api/traces/clear"),
    ("PUT", "/api/mobile/access"),
    ("POST", "/api/mobile/pairing-code/rotate"),
    ("POST", "/api/mobile/control"),
    ("POST", "/api/mobile/send"),
    ("DELETE", "/api/human-transfer/log"),
    ("POST", "/api/platform-debug/send-reply"),
}

_SENSITIVE_PREFIXES = (
    "/api/config",
    "/api/logs",
    "/api/traces/",
    "/api/memory/",
    "/api/mobile/screenshot",
    "/api/mobile/session",
)


def is_danger(method: str, path: str) -> bool:
    if (method, path) in _DANGER_EXACT:
        return True
    if method == "DELETE":
        return True
    # 整体替换平台配置会丢字段，属于危险写
    if method == "PUT" and path == "/api/platforms/{name}":
        return True
    # 记忆的写/删是危险操作；GET 读取保持可用
    if method != "GET" and path.startswith(("/api/memory/contact/", "/api/memory/group/")):
        return True
    return False


def extract_routes() -> list[dict]:
    routes: list[dict] = []
    for file in sorted(ROUTES_DIR.glob("routes_*.py")):
        tree = ast.parse(file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                if not isinstance(decorator, ast.Call):
                    continue
                if not isinstance(decorator.func, ast.Attribute):
                    continue
                method = decorator.func.attr.lower()
                if method not in _METHODS:
                    continue
                if not decorator.args or not isinstance(decorator.args[0], ast.Constant):
                    continue
                path = str(decorator.args[0].value)
                if not path.startswith("/api/"):
                    continue
                upper = method.upper()
                routes.append(
                    {
                        "method": upper,
                        "path": path,
                        "danger": is_danger(upper, path),
                        "write": upper != "GET",
                        "sensitive": path.startswith(_SENSITIVE_PREFIXES),
                    }
                )
    routes.sort(key=lambda item: (item["path"], item["method"]))
    return routes


def main() -> int:
    routes = extract_routes()
    payload = json.dumps(routes, ensure_ascii=False, indent=2) + "\n"
    if "--check" in sys.argv:
        try:
            current = OUTPUT.read_text(encoding="utf-8")
        except OSError:
            current = ""
        if current != payload:
            print(f"MCP route manifest is stale: {OUTPUT}", flush=True)
            print("Run: python scripts/gen_mcp_manifest.py", flush=True)
            return 1
        print(f"MCP route manifest OK ({len(routes)} routes)", flush=True)
        return 0

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(payload, encoding="utf-8")
    danger = sum(1 for item in routes if item["danger"])
    print(f"{len(routes)} routes -> {OUTPUT} (danger={danger})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())