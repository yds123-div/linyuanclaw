# -*- coding: utf-8 -*-
"""窗口有效性校验：动态标题（未读数/页数）不应触发频繁重选。"""
from utils.window_helper import WindowHelper


class _FakeUser32:
    @staticmethod
    def IsWindow(hwnd):
        return True


class _FakeUser32Full(_FakeUser32):
    @staticmethod
    def GetWindowThreadProcessId(hwnd, ref):
        ref._obj.value = 100 + hwnd
        return 1

    @staticmethod
    def GetForegroundWindow():
        return 0


def test_find_all_filters_non_platform_windows(monkeypatch):
    wh = WindowHelper()
    wh._custom_window_class = "Chrome_WidgetWin_1"
    wh._custom_window_title = "Soul App"
    wh.user32 = _FakeUser32Full()

    def candidate(hwnd, title):
        return {
            "hwnd": hwnd,
            "class_name": "Chrome_WidgetWin_1",
            "title": title,
            "rect": (0, 0, 800, 600),
            "width": 800,
            "height": 600,
            "normal_width": 800,
            "normal_height": 600,
            "visible": True,
            "placement": None,
            "too_small": False,
            "has_render_child": True,
        }

    monkeypatch.setattr(
        wh,
        "_collect_target_windows",
        lambda: [
            candidate(1, "(3) Soul App 和另外 9 个页面 - 个人 - Microsoft Edge"),
            candidate(2, "Containers - Docker Desktop"),
        ],
    )
    monkeypatch.setattr(wh, "_is_valid_main_window", lambda hwnd: hwnd == 1)

    result = wh.find_all_im_windows()
    assert [item["hwnd"] for item in result] == [1]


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