# -*- coding: utf-8 -*-
"""开发模式共享工具：路径、venv 发现、配置读取、HTTP、日志。"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parent.parent
PYTHON_DIR = ROOT / "python"
CONFIG_DIR = PYTHON_DIR / "config"
CONFIG_PATH = CONFIG_DIR / "config.json"
FALLBACK_CONFIG = ROOT / "config" / "config.json"
LOG_DIR = PYTHON_DIR / "logs"
APP_LOG = LOG_DIR / "app.log"
HELPER_LOG = LOG_DIR / "type_helper.log"
DEFAULT_PORT = 9527
BACKEND_URL = f"http://127.0.0.1:{DEFAULT_PORT}"

VENV_PYTHON_CANDIDATES = [
    PYTHON_DIR / "venv" / "Scripts" / "python.exe",
    ROOT / "pythonvenv" / "Scripts" / "python.exe",
    ROOT / ".venv" / "Scripts" / "python.exe",
]

PYTHON313_CANDIDATES = [
    ROOT.parent / "_tools" / "python313" / "python.exe",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Python" / "Python313" / "python.exe",
    Path("C:/Python313/python.exe"),
    Path("C:/Program Files/Python313/python.exe"),
]


def find_venv_python() -> Optional[Path]:
    for p in VENV_PYTHON_CANDIDATES:
        if p.is_file():
            return p
    return None


def find_python313() -> Optional[Path]:
    for p in PYTHON313_CANDIDATES:
        if p.is_file():
            return p
    # py 启动器
    try:
        out = subprocess.run(
            ["py", "-3.13", "-c", "import sys; print(sys.executable)"],
            capture_output=True, text=True, timeout=10,
            encoding="utf-8", errors="replace",
        )
        if out.returncode == 0 and out.stdout.strip():
            return Path(out.stdout.strip())
    except Exception:
        pass
    return None


def load_config() -> dict[str, Any]:
    path = CONFIG_PATH if CONFIG_PATH.is_file() else FALLBACK_CONFIG
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def get_config_path() -> Path:
    return CONFIG_PATH if CONFIG_PATH.is_file() else FALLBACK_CONFIG


def port_open(port: int = DEFAULT_PORT, host: str = "127.0.0.1", timeout: float = 0.6) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def http_get_json(path: str, timeout: float = 3.0) -> Optional[dict[str, Any]]:
    try:
        with urllib.request.urlopen(BACKEND_URL + path, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def tail_lines(path: Path, n: int = 30) -> list[str]:
    if not path.is_file():
        return []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        return [ln.rstrip("\n") for ln in lines[-n:]]
    except Exception:
        return []


def mask_key(value: Any) -> str:
    if not value:
        return "empty"
    return "set"


def run_tasklist_filter(image_name: str) -> bool:
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {image_name}"],
            capture_output=True, text=True, timeout=10,
            encoding="gbk", errors="ignore",
        )
        return image_name.lower() in (out.stdout or "").lower()
    except Exception:
        return False


def python_has_module_api(python_exe: Path, code: str, timeout: float = 30.0) -> tuple[bool, str]:
    """在指定解释器里执行一段检查代码，返回 (ok, stdout/stderr)。"""
    try:
        out = subprocess.run(
            [str(python_exe), "-c", code],
            capture_output=True, text=True, timeout=timeout,
            encoding="utf-8", errors="replace",
            cwd=str(PYTHON_DIR),
        )
        text = ((out.stdout or "") + (out.stderr or "")).strip()
        return out.returncode == 0, text
    except Exception as e:
        return False, str(e)


def ensure_windows_dpi_aware() -> None:
    """让当前脚本进程按物理像素读取窗口坐标。"""
    if sys.platform != "win32":
        return
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass