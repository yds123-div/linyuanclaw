# -*- coding: utf-8 -*-
import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")

from detection.red_dot_detector import badge_config_from_unread_cfg, RedDotDetector


def _mask_with_circle(radius: int, size: int = 300) -> np.ndarray:
    mask = np.zeros((size, size), dtype=np.uint8)
    cv2.circle(mask, (150, 150), radius, 255, -1)
    return mask


def test_2x_badge_detected_only_at_2x_scale():
    det = RedDotDetector()
    mask = _mask_with_circle(16)
    assert len(det._locate_red_dots(mask, dpi_scale=2.0)) == 1
    assert len(det._locate_red_dots(mask, dpi_scale=1.0)) == 0


def test_small_dot_ignored_at_2x_scale():
    det = RedDotDetector()
    mask = _mask_with_circle(9)
    assert len(det._locate_red_dots(mask, dpi_scale=2.0)) == 0


def test_badge_config_overrides_radius():
    det = RedDotDetector()
    cfg = badge_config_from_unread_cfg({"radius_min": 10, "radius_max": 20})
    assert cfg is not None
    mask = _mask_with_circle(16)
    assert len(det._locate_red_dots(mask, dpi_scale=1.0, badge_cfg=cfg)) == 1


def test_sidebar_range_scales_with_dpi():
    det = RedDotDetector()
    dots = [(92, 100, 9), (50, 100, 9)]
    kept = det._filter_sidebar_dots(dots, img_width=326, dpi_scale=2.0)
    assert kept == [(92, 100, 9)]