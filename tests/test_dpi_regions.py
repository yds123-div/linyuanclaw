# -*- coding: utf-8 -*-
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")

from utils.window_helper import WindowHelper


class FakeWindowHelper(WindowHelper):
    def __init__(self, rect, scale):
        super().__init__()
        self._fake_rect = rect
        self._fake_scale = scale

    def get_window_rect(self, hwnd=None):
        return self._fake_rect

    def get_dpi_scale(self, hwnd=None, fresh=False):
        return self._fake_scale


def _within(rect, window):
    return (window[0] <= rect[0] < rect[2] <= window[2]
            and window[1] <= rect[1] < rect[3] <= window[3])


def test_contact_list_scales_with_dpi():
    win = (100, 100, 1900, 1400)
    wh = FakeWindowHelper(win, 2.0)
    contact = wh.get_contact_list_rect()
    assert contact == (236, 182, 562, 1376)
    assert _within(contact, win)


def test_default_regions_stay_inside_window():
    win = (100, 100, 1900, 1400)
    wh = FakeWindowHelper(win, 2.0)
    for getter in (wh.get_contact_list_rect, wh.get_chat_area_rect,
                   wh.get_input_box_rect, wh.get_chat_button_rect,
                   wh.get_icon_bar_rect):
        rect = getter()
        assert rect is not None
        assert _within(rect, win), (getter.__name__, rect, win)


def test_chat_button_is_in_icon_bar():
    win = (100, 100, 1900, 1400)
    wh = FakeWindowHelper(win, 2.0)
    bar = wh.get_icon_bar_rect()
    btn = wh.get_chat_button_rect()
    assert _within(btn, bar)


def test_custom_regions_use_pick_time_window_size():
    wh = FakeWindowHelper((0, 0, 1500, 900), 1.0)
    wh.set_custom_regions(
        {"contact_list": {"x": 100, "y": 100, "w": 200, "h": 200}},
        {"w": 1500, "h": 900},
    )
    assert wh.get_contact_list_rect() == (100, 100, 300, 300)

    # 窗口缩到一半，区域按比例缩放到 (50,50)-(150,150)
    wh.get_window_rect = lambda hwnd=None: (0, 0, 750, 450)
    assert wh.get_contact_list_rect() == (50, 50, 150, 150)


def _window_candidate(title, width, height, hwnd=1, foreground=False):
    return {
        "hwnd": hwnd,
        "class_name": "Chrome_WidgetWin_1",
        "title": title,
        "rect": (0, 0, width, height),
        "width": width,
        "height": height,
        "normal_width": width,
        "normal_height": height,
        "visible": True,
        "placement": None,
        "too_small": False,
        "has_render_child": True,
    }


def test_soul_window_beats_foreground_devtools_window():
    wh = FakeWindowHelper((0, 0, 2906, 1730), 2.0)
    wh.set_custom_window(
        "Chrome_WidgetWin_1",
        "(2) Soul App 和另外 13 个页面 - 个人 - Microsoft​ Edge",
    )
    soul = _window_candidate(
        "(1) Soul App 和另外 14 个页面 - 个人 - Microsoft​ Edge", 2906, 1730)
    devtools = _window_candidate(
        "Developer Tools - http://127.0.0.1:9527/", 1600, 1200, hwnd=2)

    assert wh._score_window(soul, 0) > wh._score_window(devtools, 2)