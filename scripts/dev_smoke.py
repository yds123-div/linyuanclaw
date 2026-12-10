# -*- coding: utf-8 -*-
"""重启开发应用并做接口冒烟检查。

用法:
    python scripts/dev_smoke.py              # 重启 + 冒烟
    python scripts/dev_smoke.py --no-restart # 只冒烟
退出码: 0 = /api/status、/api/traces、/api/config 都返回 200。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import dev_common as C


def http_status(path: str, timeout: float = 5.0) -> tuple[int | None, str]:
    url = f"http://127.0.0.1:{C.DEFAULT_PORT}{path}"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.status, resp.read(200).decode("utf-8", "replace")
    except Exception as exc:
        return None, str(exc)


def wait_for_status(timeout: float = 60.0) -> tuple[bool, str]:
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        code, body = http_status("/api/status")
        if code == 200:
            return True, body
        last = f"{code}: {body[:160]}"
        time.sleep(1.0)
    return False, last


def main() -> int:
    parser = argparse.ArgumentParser(description="重启并冒烟检查")
    parser.add_argument("--no-restart", action="store_true", help="不重启，只检查")
    args = parser.parse_args()

    if not args.no_restart:
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "dev_run.py"), "restart"],
            cwd=str(ROOT),
        )
        if result.returncode != 0:
            print("[FAIL] dev_run.py restart 失败")
            return result.returncode

    ok, detail = wait_for_status()
    print(("[OK]   " if ok else "[FAIL] ") + "/api/status: " + detail[:200])
    if not ok:
        return 1

    for path in ("/api/traces?page_size=1", "/api/config"):
        code, body = http_status(path)
        good = code == 200
        print(("[OK]   " if good else "[FAIL] ") + f"{path}: {code} {body[:80]}")
        ok &= good
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())