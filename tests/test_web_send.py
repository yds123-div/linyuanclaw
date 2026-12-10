# -*- coding: utf-8 -*-
"""网页发送分支的回归测试（不依赖真实窗口）。"""
from unittest.mock import Mock, patch

import numpy as np

from rpa.executor import RPAExecutor

CFG = {
    "active_platform": "Soul网页",
    "platforms": {"Soul网页": {"window": {"class": "Chrome_WidgetWin_1"}}},
    "web_send_verify": True,
    "verify_diff_threshold": 0.01,
    "verify_retry": 1,
    "web_paste_menu_dx": 39,
    "web_paste_menu_dy": -305,
    "web_send_button_offset": 44,
}


def _empty():
    return np.zeros((10, 10), dtype=np.uint8)


def _changed():
    a = _empty()
    a[:5, :] = 255
    return a


def _make_exec(grab_side_effect):
    ex = object.__new__(RPAExecutor)
    ex.wh = Mock()
    ex.wh.find_im_window.return_value = 123
    ex.wh.get_input_box_rect.return_value = (100, 500, 300, 560)
    ex.click_at = Mock()
    ex._grab_region = Mock(side_effect=grab_side_effect)
    ex._set_clipboard_text = Mock(return_value=True)
    ex._right_click_at = Mock(return_value=True)
    ex._should_stop = Mock(return_value=False)
    return ex


def _run(ex):
    with patch("config_manager.get_config", return_value=CFG), \
            patch("rpa.executor.time.sleep", return_value=None):
        return ex._send_message_web("hello")


def test_web_send_success_clicks_send_button():
    ex = _make_exec([_empty(), _changed(), _empty()])
    assert _run(ex) is True
    calls = [c.args for c in ex.click_at.call_args_list]
    assert (200, 530) in calls          # 输入框
    assert (239, 225) in calls          # 粘贴菜单
    assert (344, 530) in calls          # 发送按钮


def test_web_send_aborts_when_text_never_enters():
    ex = _make_exec([_empty(), _empty(), _empty(), _empty()])
    assert _run(ex) is False
    calls = [c.args for c in ex.click_at.call_args_list]
    assert (344, 530) not in calls      # 绝不能点发送


def test_web_send_reports_failure_when_input_not_cleared_after_send():
    ex = _make_exec([_empty(), _changed(), _changed()])
    assert _run(ex) is False
    calls = [c.args for c in ex.click_at.call_args_list]
    assert (344, 530) in calls          # 已点发送，但结果不可确认


def test_web_target_uses_generic_enter_path_not_web_button():
    """网页平台不再走右键粘贴/发送按钮分支，而是恢复通用「粘贴 + 回车」。"""
    ex = object.__new__(RPAExecutor)
    ex.wh = Mock()
    ex.wh.get_input_box_rect.return_value = (0, 0, 10, 10)
    ex.activate_im = Mock()
    ex._is_web_target = Mock(return_value=True)
    ex._send_message_web = Mock(return_value=True)
    ex._click_input_box_by_vision = Mock(return_value=True)
    ex._ensure_ime_mode = Mock()
    ex._clear_input_box = Mock()
    ex.type_text = Mock(return_value=True)
    ex._send_enter_isolated = Mock()
    ex._should_stop = Mock(return_value=False)

    with patch("rpa.executor.time.sleep", return_value=None):
        ok = ex.send_message("hi", input_mode="clipboard")

    assert ok is True
    ex._send_message_web.assert_not_called()
    ex._send_enter_isolated.assert_called_once()