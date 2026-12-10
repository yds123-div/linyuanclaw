# -*- coding: utf-8 -*-
"""仓库统一检查：ruff + compileall + pytest + 前端语法。

本地自动使用 python/venv 的解释器；CI 没有 venv 时回退到当前解释器。

用法:
    python scripts/check.py
退出码: 0 = 全部通过；1 = 有检查失败。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import dev_common as C


def find_python() -> str:
    venv = C.find_venv_python()
    return str(venv) if venv else sys.executable


def run(name: str, args: list[str]) -> bool:
    print(f"\n== {name} ==", flush=True)
    result = subprocess.run(args, cwd=str(ROOT))
    if result.returncode != 0:
        print(f"[FAIL] {name} (exit {result.returncode})", flush=True)
        return False
    print(f"[OK]   {name}", flush=True)
    return True


def main() -> int:
    python = find_python()
    print(f"使用 Python: {python}", flush=True)
    checks = [
        ("ruff", [python, "-m", "ruff", "check", "--select", "E9,F63,F7,F82",
                  "python", "scripts", "tests", "linyuanclaw_mcp", "mcp_server.py"]),
        ("ruff-unused", [python, "-m", "ruff", "check", "--select", "F401,F841",
                         "linyuanclaw_mcp", "mcp_server.py",
                         "python/api/manual_send.py", "python/api/routes_ext.py"]),
        ("compileall", [python, "-m", "compileall", "-q", "python", "scripts", "tests",
                        "linyuanclaw_mcp", "mcp_server.py"]),
        ("pytest", [python, "-m", "pytest", "-q"]),
        ("mcp_manifest", [python, str(ROOT / "scripts" / "gen_mcp_manifest.py"), "--check"]),
        ("mcp_e2e", [python, str(ROOT / "scripts" / "mcp_e2e_stub.py")]),
        ("frontend", [python, str(ROOT / "scripts" / "check_frontend.py")]),
    ]
    ok = True
    for name, args in checks:
        ok &= run(name, args)
    print()
    print("检查结果:", "全部通过" if ok else "存在失败", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())