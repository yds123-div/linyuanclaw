# -*- coding: utf-8 -*-
"""按 UTF-8 读取项目日志（tail / grep）。

用法:
    python scripts/tail_log.py app --tail 200
    python scripts/tail_log.py type_helper --tail 50 --grep "ERROR|WARN"
    python scripts/tail_log.py python/logs/app.log --tail 100
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = ROOT / "python" / "logs"


def resolve(name: str) -> Path:
    if name in ("app", "type_helper"):
        return LOG_DIR / f"{name}.log"
    return Path(name)


def main() -> int:
    parser = argparse.ArgumentParser(description="UTF-8 日志读取")
    parser.add_argument("name", nargs="?", default="app", help="app / type_helper / 日志路径")
    parser.add_argument("--tail", type=int, default=200)
    parser.add_argument("--grep", default="", help="正则过滤")
    parser.add_argument("-i", "--ignore-case", action="store_true")
    args = parser.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    path = resolve(args.name)
    if not path.is_file():
        print(f"日志不存在: {path}", file=sys.stderr)
        return 1

    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if args.grep:
        flags = re.IGNORECASE if args.ignore_case else 0
        pattern = re.compile(args.grep, flags)
        lines = [line for line in lines if pattern.search(line)]
    for line in lines[-max(0, args.tail):]:
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())