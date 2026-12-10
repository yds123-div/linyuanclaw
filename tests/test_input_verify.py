# -*- coding: utf-8 -*-
"""网页发送校验的纯函数测试。"""
import numpy as np

from rpa.input_verify import diff_ratio, is_changed, send_button_point


def test_diff_ratio_identical_is_zero():
    a = np.zeros((20, 20), dtype=np.uint8)
    assert diff_ratio(a, a) == 0.0


def test_diff_ratio_detects_change():
    a = np.zeros((20, 20), dtype=np.uint8)
    b = a.copy()
    b[:10, :] = 255
    assert diff_ratio(a, b) == 0.5
    assert is_changed(a, b, 0.01) is True
    assert is_changed(a, b, 0.9) is False


def test_diff_ratio_shape_mismatch_is_full():
    a = np.zeros((10, 10), dtype=np.uint8)
    b = np.zeros((10, 11), dtype=np.uint8)
    assert diff_ratio(a, b) == 1.0


def test_send_button_point_uses_right_edge_and_center():
    assert send_button_point((10, 20, 110, 60), offset=44) == (154, 40)