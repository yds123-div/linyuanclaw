# -*- coding: utf-8 -*-
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8", errors="replace")


def test_sw_show_is_defined_and_used():
    src = read("python/utils/window_helper.py")
    assert "SW_SHOW = 5" in src
    assert "ShowWindow(hwnd, SW_SHOW)" in src


def test_type_helper_has_no_subprocess_windows_hide():
    src = read("python/rpa/type_helper.py")
    assert "windows_hide=" not in src


def test_type_helper_uses_correct_tsf_com_api():
    src = read("python/rpa/type_helper.py")
    assert "1F02B6C5-7842-4EE6-8A0B-9A24183A95CA" in src
    assert "TF_CreateInputProcessorProfiles" in src
    assert "TF_CreateInputProcessorProfileMgr" not in src
    assert "1F02B6C5-7842-4BF3-8A49-4F5D1B9D0F1C" not in src


def test_requirements_use_interception_python():
    src = read("python/requirements.txt")
    assert "interception-python==1.13.6" in src
    assert "interception==0.6.0" not in src


def test_start_dev_uses_python_venv():
    src = read("start_dev.bat")
    assert r"%PYTHON_DIR%\venv" in src