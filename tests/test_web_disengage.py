# -*- coding: utf-8 -*-
from core.web_disengage import choose_read_row_y

# 会话列表 200..850，行高 82：
# 行中心约 241, 323, 405, 487, 569, 651, 733, 815
LIST_RECT = (0, 200, 400, 850)


def test_chooses_bottommost_fully_visible_read_row():
    y = choose_read_row_y([], LIST_RECT, 82)
    assert y == 733  # 815 那一行底部被裁掉，不算完整可见


def test_skips_rows_with_unread_badges():
    # 底部两行有未读角标
    dots = [(100, 733, 10), (100, 815, 10)]
    y = choose_read_row_y(dots, LIST_RECT, 82)
    assert y == 651


def test_returns_none_when_all_rows_are_unread():
    dots = [(100, y, 10) for y in range(241, 850, 82)]
    y = choose_read_row_y(dots, LIST_RECT, 82)
    assert y is None


def test_excludes_currently_open_row():
    # 排除最底部完整可见行 733 后，应选上面一行 651
    y = choose_read_row_y([], LIST_RECT, 82, exclude_y=733)
    assert y == 651