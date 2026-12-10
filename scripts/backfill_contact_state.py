# -*- coding: utf-8 -*-
"""手动回填某个联系人的结构化记忆（事实账本 / 摘要）。

用法:
    python scripts/backfill_contact_state.py 呵呵
    python scripts/backfill_contact_state.py 呵呵 --force

默认读取 python/config/config.json（源码运行）或 config/config.json。
注意：会调用一次聊天模型，把该联系人的最近 30 条消息发给模型做事实抽取。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))


def _pick_config() -> Path:
    for candidate in (ROOT / "python" / "config" / "config.json",
                      ROOT / "config" / "config.json"):
        if candidate.exists():
            return candidate
    raise SystemExit("找不到 config.json")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("contact")
    parser.add_argument("--config", default="", help="自定义 config.json 路径")
    parser.add_argument("--force", action="store_true", help="忽略轮次间隔，立即抽取")
    args = parser.parse_args()

    from config_manager import load_config, get_config
    config_path = Path(args.config) if args.config else _pick_config()
    load_config(str(config_path))
    c = get_config() or {}

    from ai.contact_state import maybe_update_state, get_state

    key = (c.get("chat_api_key") or "").strip()
    if not key:
        raise SystemExit("chat_api_key 为空，无法调用模型")
    state = maybe_update_state(
        args.contact,
        api_key=key,
        model=c.get("chat_model", ""),
        base_url=c.get("chat_base_url", ""),
        force=args.force,
    )
    print(json.dumps(state or get_state(args.contact), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())