# -*- coding: utf-8 -*-
"""未读列表滚动查找：方向、步长与位置恢复测试。"""
from types import SimpleNamespace

import numpy as np

import core.globals as G
import detection.unread_poller as up
import utils.window_capture as wc
from core import conversation_cooldown as cc
from detection.unread_poller import (
    MAX_SCAN_SCREENS,
    NOTCHES_PER_SCREEN,
    SCROLL_STEP_NOTCHES,
    UnreadPoller,
)


def _image(marker=0):
    img = np.zeros((16, 16, 3), dtype=np.uint8)
    img[0, 0, 0] = marker
    return img


class FakeExecutor:
    def __init__(self):
        self.calls = []

    def scroll_at(self, x, y, direction="down", times=8):
        self.calls.append((direction, times))
        return True


class FakeDetector:
    def __init__(self, dot_on_call=None):
        self.calls = 0
        self.dot_on_call = dot_on_call

    def detect_from_image(self, img, contact_rect, **kwargs):
        self.calls += 1
        if self.dot_on_call is not None and self.calls == self.dot_on_call:
            return [(50, 50, 10)]
        return []


def _patch_scroll_env(monkeypatch, executor, detector, images):
    it = iter(images)

    def capture(hwnd, contact_rect):
        try:
            img = next(it)
        except StopIteration:
            img = images[-1]
        return {"image": img}

    monkeypatch.setattr(G, "rpa_executor", executor, raising=False)
    monkeypatch.setattr(G, "red_dot_detector", detector, raising=False)
    monkeypatch.setattr(wc, "capture_rect", capture)
    monkeypatch.setattr(cc, "get_cooldown", lambda: SimpleNamespace(is_cooled=lambda *_: False))
    monkeypatch.setattr(cc, "row_fingerprint", lambda *a, **k: "key")
    monkeypatch.setattr(cc, "row_identity_fingerprint", lambda *a, **k: "id")
    monkeypatch.setattr(up, "time", SimpleNamespace(sleep=lambda _: None))


def test_scroll_parameters_are_small_and_bounded():
    assert SCROLL_STEP_NOTCHES == 2
    assert NOTCHES_PER_SCREEN == 8
    assert MAX_SCAN_SCREENS == 5


def test_finds_unread_while_scrolling_up(monkeypatch):
    poller = UnreadPoller()
    executor = FakeExecutor()
    detector = FakeDetector(dot_on_call=1)
    _patch_scroll_env(monkeypatch, executor, detector, [_image(1)])

    dots, scrolled = poller._scroll_scan(
        1, (0, 0, 100, 100), None, 1.0, object(), _image(0))

    assert dots
    assert executor.calls == [("up", 2)]
    assert poller._pending_restore == -2
    assert scrolled is True


def test_reaches_top_then_scans_down(monkeypatch):
    poller = UnreadPoller()
    executor = FakeExecutor()
    detector = FakeDetector(dot_on_call=2)
    _patch_scroll_env(
        monkeypatch, executor, detector,
        [_image(0), _image(1), _image(2)],
    )

    dots, scrolled = poller._scroll_scan(
        1, (0, 0, 100, 100), None, 1.0, object(), _image(0))

    assert dots
    assert executor.calls == [("up", 2), ("down", 2), ("down", 2)]
    assert poller._pending_restore == 2
    assert scrolled is True


def test_no_unread_scans_both_directions_and_returns_to_origin(monkeypatch):
    poller = UnreadPoller()
    executor = FakeExecutor()
    detector = FakeDetector()
    images = [_image(i + 1) for i in range(MAX_SCAN_SCREENS * 2 * (NOTCHES_PER_SCREEN // SCROLL_STEP_NOTCHES))]
    _patch_scroll_env(monkeypatch, executor, detector, images)

    dots, scrolled = poller._scroll_scan(
        1, (0, 0, 100, 100), None, 1.0, object(), _image(0))

    assert dots == []
    assert scrolled is True
    assert len(executor.calls) == MAX_SCAN_SCREENS * 2 * (NOTCHES_PER_SCREEN // SCROLL_STEP_NOTCHES)
    assert executor.calls[0] == ("up", 2)
    assert executor.calls[-1] == ("down", 2)
    assert poller._pending_restore == 0


def test_restore_uses_signed_offset(monkeypatch):
    poller = UnreadPoller()
    executor = FakeExecutor()

    class FakeWindowHelper:
        def find_im_window(self):
            return 1

        def get_contact_list_rect(self, hwnd):
            return (0, 0, 100, 100)

    monkeypatch.setattr(G, "rpa_executor", executor, raising=False)
    monkeypatch.setattr(G, "window_helper", FakeWindowHelper(), raising=False)

    poller._pending_restore = -4
    poller._restore_scroll_if_needed()
    assert executor.calls == [("down", 4)]
    assert poller._pending_restore == 0

    executor.calls.clear()
    poller._pending_restore = 4
    poller._restore_scroll_if_needed()
    assert executor.calls == [("up", 4)]
    assert poller._pending_restore == 0