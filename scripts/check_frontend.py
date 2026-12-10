# -*- coding: utf-8 -*-
"""前端/Electron JS 语法检查（只查语法，不执行）。

用法:
    python scripts/check_frontend.py
退出码: 0 = 全部通过；1 = 有语法错误或找不到 Node。
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def find_node() -> str | None:
    candidates = [
        shutil.which("node"),
        str(ROOT.parent / "_tools" / "nodejs" / "node.exe"),
        r"C:\Program Files\nodejs\node.exe",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def check_js(node: str, path: Path, label: str) -> bool:
    result = subprocess.run(
        [node, "--check", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode != 0:
        print(f"[FAIL] {label}")
        output = (result.stdout or "") + (result.stderr or "")
        print(output.strip())
        return False
    print(f"[OK]   {label}")
    return True


def main() -> int:
    node = find_node()
    if not node:
        print("[FAIL] 找不到 Node.js，无法检查前端语法")
        return 1

    ok = True
    main_js = ROOT / "electron" / "main.js"
    if main_js.is_file():
        ok &= check_js(node, main_js, "electron/main.js")

    html_path = ROOT / "frontend" / "index.html"
    html = html_path.read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="lyclaw_js_") as tmp:
        count = 0
        for index, match in enumerate(
                re.finditer(r"<script([^>]*)>(.*?)</script>", html, re.S | re.I)):
            attrs = match.group(1) or ""
            body = match.group(2) or ""
            if "src=" in attrs.lower() or not body.strip():
                continue
            type_match = re.search(r'type\s*=\s*"([^"]*)"', attrs, re.I)
            if type_match and type_match.group(1).lower() not in (
                    "module", "text/javascript", "application/javascript"):
                continue
            count += 1
            path = Path(tmp) / f"inline_{index}.mjs"
            path.write_text(body, encoding="utf-8")
            ok &= check_js(node, path, f"frontend/index.html inline script #{count}")

    print()
    print(f"前端检查: {'通过' if ok else '失败'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())