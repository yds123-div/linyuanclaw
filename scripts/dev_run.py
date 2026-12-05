# -*- coding: utf-8 -*-
"""开发模式启动/停止/重启。

用法:
    python scripts/dev_run.py start
    python scripts/dev_run.py stop
    python scripts/dev_run.py restart
    python scripts/dev_run.py status
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dev_common as C

PID_FILE = C.ROOT / ".dev_run.pid"
LOG_FILE = Path(tempfile.gettempdir()) / "linyuan_dev.log"


def _build_env() -> dict[str, str]:
    env = os.environ.copy()
    parts: list[str] = []
    py = C.find_python313()
    if py:
        parts.append(str(py.parent))
        launcher = py.parent.parent / "Launcher"
        if launcher.is_dir():
            parts.append(str(launcher))
    node_dir = Path("C:/Program Files/nodejs")
    if node_dir.is_dir():
        parts.append(str(node_dir))
    parts.append(env.get("PATH", ""))
    env["PATH"] = ";".join(p for p in parts if p)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def _port_pid(port: int = C.DEFAULT_PORT) -> int | None:
    try:
        out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True,
                             encoding="gbk", errors="ignore", timeout=10)
        for line in (out.stdout or "").splitlines():
            if f":{port}" in line and "LISTENING" in line:
                m = re.search(r"(\d+)\s*$", line.strip())
                if m:
                    return int(m.group(1))
    except Exception:
        pass
    return None


def _alive(pid: int) -> bool:
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True,
                             text=True, encoding="gbk", errors="ignore", timeout=10)
        return str(pid) in (out.stdout or "")
    except Exception:
        return False


def cmd_start() -> int:
    if C.port_open(C.DEFAULT_PORT):
        print(f"已在运行（127.0.0.1:{C.DEFAULT_PORT}）")
        return 0
    if PID_FILE.is_file():
        try:
            pid = int(PID_FILE.read_text().strip())
            if _alive(pid):
                print(f"已有启动进程 PID={pid}，但端口未就绪；用 stop 清理后重试")
                return 1
        except Exception:
            pass
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    print(f"启动中，日志: {LOG_FILE}")
    f = open(LOG_FILE, "ab")
    try:
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        p = subprocess.Popen(
            ["cmd", "/c", str(C.ROOT / "start_dev.bat")],
            cwd=str(C.ROOT),
            env=_build_env(),
            stdout=f,
            stderr=subprocess.STDOUT,
            creationflags=flags,
        )
    finally:
        f.close()
    PID_FILE.write_text(str(p.pid), encoding="utf-8")
    deadline = time.time() + 90
    while time.time() < deadline:
        if C.port_open(C.DEFAULT_PORT):
            print(f"就绪: 127.0.0.1:{C.DEFAULT_PORT} (PID={p.pid})")
            return 0
        if p.poll() is not None:
            print(f"启动进程已退出，code={p.returncode}")
            print("---- 日志末尾 ----")
            print("\n".join(C.tail_lines(LOG_FILE, 40)))
            return 1
        time.sleep(1)
    print("等待 90s 后端口仍未就绪，查看日志:")
    print("\n".join(C.tail_lines(LOG_FILE, 40)))
    return 1


def cmd_stop() -> int:
    pids: set[int] = set()
    if PID_FILE.is_file():
        try:
            pids.add(int(PID_FILE.read_text().strip()))
        except Exception:
            pass
    port_pid = _port_pid()
    if port_pid:
        pids.add(port_pid)
    if not pids:
        print("没有找到运行中的开发进程")
        PID_FILE.unlink(missing_ok=True)
        return 0
    for pid in pids:
        if not _alive(pid):
            continue
        print(f"停止 PID={pid} ...")
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                       capture_output=True, text=True, encoding="gbk", errors="ignore")
    PID_FILE.unlink(missing_ok=True)
    for _ in range(20):
        if not C.port_open(C.DEFAULT_PORT):
            print("已停止")
            return 0
        time.sleep(0.5)
    print("端口仍在监听，可能还有残留进程")
    return 1


def cmd_status() -> int:
    pid = None
    if PID_FILE.is_file():
        try:
            pid = int(PID_FILE.read_text().strip())
        except Exception:
            pass
    print(f"PID 文件: {pid if pid else '无'} ({'alive' if pid and _alive(pid) else 'stale'})")
    print(f"端口 {C.DEFAULT_PORT}: {'监听中' if C.port_open(C.DEFAULT_PORT) else '未监听'}")
    st = C.http_get_json("/api/status")
    if st:
        print("状态:", json.dumps({k: st.get(k) for k in
                                   ("running", "monitor_running", "processing", "ai_ready")},
                                  ensure_ascii=False))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Lin渊Claw 开发启动器")
    parser.add_argument("action", choices=["start", "stop", "restart", "status"])
    args = parser.parse_args()
    if args.action == "start":
        return cmd_start()
    if args.action == "stop":
        return cmd_stop()
    if args.action == "restart":
        rc = cmd_stop()
        if rc != 0:
            return rc
        time.sleep(1.5)
        return cmd_start()
    return cmd_status()


if __name__ == "__main__":
    raise SystemExit(main())