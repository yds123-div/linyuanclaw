# -*- coding: utf-8 -*-
"""开发模式状态面板 / 流程观察器。

用法:
    python scripts/dev_status.py                 # 状态 + 最近日志
    python scripts/dev_status.py --watch-flow    # 等待下一次「检测→任务结束」并输出
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dev_common as C


def print_status() -> None:
    print("Lin渊Claw 开发状态")
    print("=" * 50)
    port_open = C.port_open(C.DEFAULT_PORT)
    print(f"后端端口 {C.DEFAULT_PORT}: {'监听中' if port_open else '未监听'}")
    if port_open:
        st = C.http_get_json("/api/status") or {}
        print("运行状态:", json.dumps({
            k: st.get(k) for k in ("running", "monitor_running", "processing", "ai_ready")
        }, ensure_ascii=False))
        rl = st.get("rate_limiter") or {}
        print(f"配额: 每小时 {rl.get('hourly_count', 0)}/{rl.get('hourly_max', '?')} "
              f"今日 {rl.get('daily_count', 0)}/{rl.get('daily_max', '?')} "
              f"冷却 {rl.get('cooldown_remaining', 0)}s")
        wins = st.get("wechat_windows") or []
        for w in wins:
            print(f"微信窗口: hwnd={w.get('hwnd')} {w.get('width')}x{w.get('height')} {w.get('title')}")

    # 窗口 / DPI
    if sys.platform == "win32":
        C.ensure_windows_dpi_aware()
        sys.path.insert(0, str(C.PYTHON_DIR))
        try:
            from utils.window_helper import WindowHelper
            wh = WindowHelper()
            hwnd = wh.find_im_window()
            if hwnd:
                rect = wh.get_window_rect(hwnd)
                dpi = wh.get_dpi_scale(hwnd)
                print(f"窗口 rect={rect} dpi={dpi:.2f} 逻辑宽={(rect[2]-rect[0])/dpi:.0f}")
            else:
                print("窗口: 未找到微信主窗口")
        except Exception as e:
            print(f"窗口检查失败: {e}")

    # 驱动
    exe = C.PYTHON_DIR / "rpa" / "dist" / "check-driver.exe"
    if exe.is_file():
        try:
            out = subprocess.run([str(exe), "check"], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=20)
            done = None
            for line in (out.stdout or "").splitlines():
                try:
                    j = json.loads(line)
                except Exception:
                    continue
                if j.get("s") == "done":
                    done = j
            if done:
                print(f"驱动: {done.get('r')} ({done.get('msg', '')}) "
                      f"kb={done.get('kb_n')} ms={done.get('ms_n')}")
        except Exception as e:
            print(f"驱动检查失败: {e}")

    cfg = C.load_config()
    print(f"配置: model_mode={cfg.get('model_mode')} input_mode={cfg.get('input_mode')} "
          f"opencv_bubble={cfg.get('opencv_bubble_enabled')}")
    keys = ("multimodal_api_key",) if cfg.get("model_mode") == "unified" else ("vision_api_key", "chat_api_key")
    print("AI Key: " + ", ".join(f"{k}={C.mask_key(cfg.get(k))}" for k in keys))

    print()
    for name, p in (("app.log", C.APP_LOG), ("type_helper.log", C.HELPER_LOG)):
        print(f"---- {name} (last 25) ----")
        lines = C.tail_lines(p, 25)
        print("\n".join(lines) if lines else f"（{p} 不存在或为空）")


def watch_flow(timeout: float = 180.0) -> int:
    log = C.APP_LOG
    if not log.is_file():
        print(f"日志不存在: {log}")
        return 1
    with open(log, "r", encoding="utf-8", errors="replace") as f:
        f.seek(0, 2)
        start = f.tell()
    print(f"等待下一次消息流程（{timeout:.0f}s）...")
    deadline = time.time() + timeout
    in_flow = False
    flow_deadline = 0.0
    while time.time() < deadline:
        with open(log, "r", encoding="utf-8", errors="replace") as f:
            f.seek(start)
            chunk = f.read()
            start = f.tell()
        if chunk:
            print(chunk, end="")
            if "检测到消息信号" in chunk:
                in_flow = True
                flow_deadline = time.time() + 120
            if in_flow and "任务结束" in chunk:
                print("=== FLOW END ===")
                return 0
        if in_flow and time.time() > flow_deadline:
            print("=== FLOW TIMEOUT ===")
            return 1
        time.sleep(1.0)
    print("=== TIMEOUT（没有检测到消息信号）===")
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Lin渊Claw 开发状态/流程观察")
    parser.add_argument("--watch-flow", action="store_true", help="等待下一次消息流程")
    parser.add_argument("--timeout", type=float, default=180.0, help="等待信号的总秒数")
    args = parser.parse_args()

    if args.watch_flow:
        return watch_flow(args.timeout)
    print_status()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())