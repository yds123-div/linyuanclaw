# -*- coding: utf-8 -*-
"""开发模式环境自检。

用法:
    python scripts/dev_doctor.py            # 检查并输出报告
    python scripts/dev_doctor.py --check    # 同上（显式）

退出码: 0 = 没有致命问题；1 = 存在 FAIL。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import winreg
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dev_common as C


class Report:
    def __init__(self) -> None:
        self.items: list[tuple[str, str, str]] = []  # (level, name, detail)

    def ok(self, name: str, detail: str = "") -> None:
        self.items.append(("OK", name, detail))

    def warn(self, name: str, detail: str = "") -> None:
        self.items.append(("WARN", name, detail))

    def fail(self, name: str, detail: str = "") -> None:
        self.items.append(("FAIL", name, detail))

    def info(self, name: str, detail: str = "") -> None:
        self.items.append(("INFO", name, detail))

    def print(self) -> int:
        symbols = {"OK": "[OK]  ", "WARN": "[WARN]", "FAIL": "[FAIL]", "INFO": "[INFO]"}
        for level, name, detail in self.items:
            line = f"{symbols[level]} {name}"
            if detail:
                line += f": {detail}"
            print(line)
        fails = sum(1 for lv, _, _ in self.items if lv == "FAIL")
        warns = sum(1 for lv, _, _ in self.items if lv == "WARN")
        print()
        print(f"结果: {fails} 个 FAIL, {warns} 个 WARN")
        return 1 if fails else 0


def check_python(report: Report) -> None:
    cur = sys.version_info
    if cur[:2] == (3, 13):
        report.ok("Python（当前解释器）", f"{cur.major}.{cur.minor}.{cur.micro}")
    else:
        report.fail("Python（当前解释器）",
                    f"{cur.major}.{cur.minor}.{cur.micro}，项目需要 3.13.x")

    venv = C.find_venv_python()
    if venv:
        try:
            out = subprocess.run([str(venv), "--version"], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=10)
            ver = (out.stdout or out.stderr).strip()
        except Exception as e:
            ver = f"无法执行: {e}"
        report.ok("开发 venv", f"{venv} ({ver})")
    else:
        report.fail("开发 venv", "未找到 python/venv 或 pythonvenv，请先运行 start_dev.bat")


def check_interception_api(report: Report) -> None:
    venv = C.find_venv_python()
    if not venv:
        report.fail("interception API", "没有 venv，无法检查")
        return
    code = (
        "from interception import key_down, key_up, auto_capture_devices, beziercurve\n"
        "from interception._keycodes import get_key_information\n"
        "print('interception-python API ok')\n"
    )
    ok, text = C.python_has_module_api(venv, code)
    if ok:
        report.ok("interception API", "key_down/key_up/auto_capture_devices/beziercurve 可用")
    else:
        report.fail("interception API",
                    "导入失败。requirements.txt 需要 interception-python==1.13.6，"
                    "不是同名 interception。详情: " + text[-300:])


def check_driver(report: Report) -> None:
    exe = C.PYTHON_DIR / "rpa" / "dist" / "check-driver.exe"
    if not exe.is_file():
        report.fail("Interception 驱动", f"找不到 {exe}")
        return
    try:
        out = subprocess.run([str(exe), "check"], capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=20)
    except Exception as e:
        report.fail("Interception 驱动", f"执行失败: {e}")
        return
    done = None
    for line in (out.stdout or "").splitlines():
        try:
            j = json.loads(line)
        except Exception:
            continue
        if j.get("s") == "done":
            done = j
    if done and done.get("r") == "ok":
        report.ok("Interception 驱动",
                  f"键盘 {done.get('kb_n', '?')} / 鼠标 {done.get('ms_n', '?')} 个设备句柄")
    else:
        msg = (done or {}).get("msg", "check-driver 未返回 ok")
        report.fail("Interception 驱动", msg)


def check_tsf(report: Report) -> bool:
    clsid = "{99C2EE30-5C57-45A2-9C63-FB54B34FD90A}"
    profile = "{99C2EE31-5C57-45A2-9C63-FB54B34FD90A}"
    paths = [
        rf"SOFTWARE\Classes\CLSID\{clsid}",
        rf"SOFTWARE\Microsoft\CTF\TIP\{clsid}\LanguageProfile\0x00000804\{profile}",
    ]
    missing = []
    for p in paths:
        try:
            winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, p).Close()
        except OSError:
            missing.append(p)
    if not missing:
        report.ok("WindInput TSF", "CLSID 与语言 Profile 均已注册")
        return True
    report.warn("WindInput TSF",
                "未注册（五笔输入会失效）。注册后需重新登录/重启。缺失: " + "; ".join(missing))
    return False


def check_windinput(report: Report) -> bool:
    if C.run_tasklist_filter("wind_input.exe"):
        report.ok("WindInput 进程", "wind_input.exe 正在运行")
        return True
    report.warn("WindInput 进程", "未运行。开发模式不会自动启动它，可用 windinput\\wind_input.exe 手动启动")
    return False


def check_backend(report: Report) -> None:
    cfg = C.load_config()
    port = int(cfg.get("python_port", C.DEFAULT_PORT) or C.DEFAULT_PORT)
    if port != C.DEFAULT_PORT:
        report.warn("后端端口", f"配置为 {port}，dev_status/dev_run 默认探测 {C.DEFAULT_PORT}")
    if not C.port_open(port):
        report.warn("后端", f"127.0.0.1:{port} 未监听（尚未启动或已停止）")
        return
    st = C.http_get_json("/api/status")
    if not st:
        report.warn("后端", f"端口 {port} 已监听，但 /api/status 无响应")
        return
    report.ok("后端", f"running={st.get('running')} monitor={st.get('monitor_running')} "
                     f"ai_ready={st.get('ai_ready')}")


def check_window(report: Report) -> None:
    if sys.platform != "win32":
        report.warn("窗口/DPI", "非 Windows，跳过")
        return
    C.ensure_windows_dpi_aware()
    sys.path.insert(0, str(C.PYTHON_DIR))
    try:
        from utils.window_helper import WindowHelper
        wh = WindowHelper()
        hwnd = wh.find_im_window()
        if not hwnd:
            report.warn("窗口/DPI", "未找到微信主窗口（微信未启动？）")
            return
        rect = wh.get_window_rect(hwnd)
        dpi = wh.get_dpi_scale(hwnd)
        dip_w = (rect[2] - rect[0]) / dpi if dpi else 0
        detail = (f"hwnd={hwnd} rect={rect} dpi={dpi:.2f} 逻辑宽={dip_w:.0f}")
        if dip_w >= 600:
            report.ok("窗口/DPI", detail + "（双栏）")
        else:
            report.warn("窗口/DPI", detail + "（<600，窄窗口单栏布局会导致聊天区截错，请拉宽）")
    except Exception as e:
        report.warn("窗口/DPI", f"检查失败: {e}")


def check_config(report: Report, tsf_ok: bool, wind_ok: bool) -> None:
    cfg = C.load_config()
    mode = cfg.get("model_mode", "separate")
    if mode == "unified":
        ok = bool(cfg.get("multimodal_api_key"))
        name = "AI 配置（统一模式）"
        detail = f"多模态 Key: {C.mask_key(cfg.get('multimodal_api_key'))}"
    else:
        ok = bool(cfg.get("vision_api_key")) and bool(cfg.get("chat_api_key"))
        name = "AI 配置（分离模式）"
        detail = (f"视觉 Key: {C.mask_key(cfg.get('vision_api_key'))}, "
                  f"文本 Key: {C.mask_key(cfg.get('chat_api_key'))}")
    if ok:
        report.ok(name, detail)
    else:
        report.fail(name, detail)

    input_mode = cfg.get("input_mode", "mixed")
    report.info("输入方式", str(input_mode))
    if input_mode in ("wubi", "mixed") and not (tsf_ok and wind_ok):
        report.warn("五笔输入", "TSF/WindInput 未就绪；可先用 clipboard 模式验证发送链路")

    opencv = cfg.get("opencv_bubble_enabled", True)
    report.info("OpenCV 气泡检测", "开启" if opencv else "关闭（视觉模型直读）")
    if opencv:
        report.warn("OpenCV 气泡检测",
                    "开启时按浅色主题二值化；微信暗色模式会检测不到气泡。暗色模式请关闭该项")


def check_auth(report: Report) -> None:
    server = os.environ.get("LYCLAW_AUTH_SERVER", "").strip()
    if server:
        report.info("授权服务器", "已配置 LYCLAW_AUTH_SERVER")
    else:
        report.info("授权服务器", "未配置；源码运行会走本地登录/Pro 绕过（仅 dev）")


def check_logs(report: Report) -> None:
    for name, p in (("app.log", C.APP_LOG), ("type_helper.log", C.HELPER_LOG)):
        if p.is_file():
            report.info(name, str(p))
        else:
            report.info(name, f"尚未生成: {p}")


def _count_contacts(path: Path) -> int:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return len(data) if isinstance(data, dict) else 0
    except Exception:
        return 0


def check_memory_backup(report: Report) -> None:
    data_dir = C.ROOT / "data"
    main = data_dir / "chat_memory.json"
    if not main.is_file():
        report.info("聊天记忆", f"尚未生成: {main}")
        return
    main_count = _count_contacts(main)
    if main_count == 0:
        report.warn("聊天记忆", f"{main} 当前为空，检查是否误清空")
    else:
        report.ok("聊天记忆", f"{main_count} 个联系人")
    backups = []
    for name, label in (
        ("chat_memory.json.bak", "骤降备份"),
        ("chat_memory.json.daily.bak", "每日备份"),
    ):
        path = data_dir / name
        if path.is_file():
            backups.append((label, path, _count_contacts(path)))
    for label, path, count in backups:
        if count > main_count:
            report.warn(f"聊天记忆{label}",
                        f"{count} 个联系人，多于当前 {main_count}；如需恢复请检查 {path}")
        else:
            report.info(f"聊天记忆{label}", f"{count} 个联系人: {path}")
    if not backups:
        report.warn("聊天记忆备份", "尚未生成；下次保存时会创建每日备份")


def main() -> int:
    parser = argparse.ArgumentParser(description="Lin渊Claw 开发环境自检")
    parser.add_argument("--check", action="store_true", help="执行检查（默认）")
    args = parser.parse_args()

    print("Lin渊Claw 开发环境自检")
    print("=" * 50)
    report = Report()
    check_python(report)
    check_interception_api(report)
    check_driver(report)
    tsf_ok = check_tsf(report)
    wind_ok = check_windinput(report)
    check_backend(report)
    check_window(report)
    check_config(report, tsf_ok, wind_ok)
    check_auth(report)
    check_memory_backup(report)
    check_logs(report)
    return report.print()


if __name__ == "__main__":
    raise SystemExit(main())