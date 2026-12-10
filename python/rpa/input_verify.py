# -*- coding: utf-8 -*-
"""网页输入框发送校验的纯函数（可单测）。"""
from typing import Optional, Sequence

import numpy as np


def diff_ratio(a, b) -> float:
    """两张灰度图的像素差异比例（0~1）。形状不一致视为完全不同。"""
    if a is None or b is None:
        return 1.0
    a = np.asarray(a)
    b = np.asarray(b)
    if a.shape != b.shape:
        return 1.0
    return float(np.mean(np.abs(a.astype(np.int16) - b.astype(np.int16)) > 20))


def is_changed(a, b, threshold: float = 0.01) -> bool:
    """像素差异是否超过阈值。"""
    return diff_ratio(a, b) > float(threshold)


def send_button_point(rect: Sequence[int], offset: int = 44) -> tuple:
    """根据输入框矩形（left, top, right, bottom）计算发送按钮点击点。"""
    left, top, right, bottom = [int(v) for v in rect]
    return (right + int(offset), (top + bottom) // 2)