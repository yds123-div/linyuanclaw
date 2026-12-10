# -*- coding: utf-8 -*-
"""窗口有效性校验：动态标题（未读数/页数）不应触发频繁重选。"""
from utils.window_helper import WindowHelper


class _FakeUser32:
    @staticmethod
    def IsWindow(hwnd):
        return True


def test_custom_title_core_survives_count_changes(monkeypatch):
    wh = WindowHelper()
    wh._custom_window_class = "Chrome_WidgetWin_1"
    wh._custom_window_title = "Soul App"
    wh.user32 = _FakeUser32()
    monkeypatch.setattr(wh, "_get_class_name", lambda hwnd: "Chrome_WidgetWin_1")

    monkeypatch.setattr(
        wh,
        "_get_window_text",
        lambda hwnd: "(7) Soul App 消息 2 个页面 - 用户1 - Microsoft Edge",
    )
    assert wh._is_valid_main_window(1) is True

    monkeypatch.setattr(
        wh,
        "_get_window_text",
        lambda hwnd: "Lin渊Claw - 用户1 - Microsoft Edge",
    )
    assert wh._is_valid_main_window(1) is False