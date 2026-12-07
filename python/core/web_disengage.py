# -*- coding: utf-8 -*-
"""
网页平台“脱钩”

问题：Soul 网页版里，机器人回复后如果当前会话一直处于打开状态，
对方再回复时左侧会话行不会出现未读角标，角标轮询就永远发现不了。

做法：回复成功后，立刻点击会话列表里最下面的“已读会话行”（没有红色角标），
把刚回复的会话取消选中。这样对方再回复时，原会话行会重新出现未读角标，
5 秒一次的角标轮询就能接住。

如果当前可见列表全都有未读角标，就向下小步滚动（每次 2 格）最多 3 屏继续找；
仍然找不到已读行，就记录日志并放弃本次脱钩。
"""
import logging
import time

logger = logging.getLogger("web_disengage")

# Soul 网页版会话行高（逻辑像素，100% 缩放）
DEFAULT_ROW_HEIGHT = 82

# 小步慢滚，避免列表还没渲染完就滚过头
SCROLL_STEP_NOTCHES = 2
SCROLL_SETTLE_SECONDS = 0.35
NOTCHES_PER_SCREEN = 8


def choose_read_row_y(dots, contact_rect, row_height, exclude_y=None):
    """从会话列表底部往上找第一个“已读”行。

    Args:
        dots: 未读角标 [(screen_x, screen_y, radius), ...]
        contact_rect: 会话列表区域 (left, top, right, bottom)，屏幕坐标
        row_height: 行高（物理像素）
        exclude_y: 需要排除的行中心（当前已打开的会话），可空

    Returns:
        int | None: 选中行的屏幕 y；没有可用已读行时返回 None
    """
    if not contact_rect or row_height <= 0:
        return None
    _, top, _, bottom = contact_rect
    if bottom <= top:
        return None

    badge_ys = [int(d[1]) for d in (dots or [])]
    # 按列表顶部对齐行网格；只选完整可见的行，从下往上找第一个已读行
    y = top + row_height * 0.5
    candidates = []
    while y + row_height * 0.5 <= bottom:
        near_badge = any(abs(y - by) < row_height * 0.6 for by in badge_ys)
        near_excluded = (exclude_y is not None
                         and abs(y - exclude_y) < row_height * 0.6)
        if not near_badge and not near_excluded:
            candidates.append(int(y))
        y += row_height
    return candidates[-1] if candidates else None


def _center_x(contact_rect):
    left, _, right, _ = contact_rect
    return left + int((right - left) * 0.35)


def _get_platform_badge_cfg(c):
    from detection.red_dot_detector import badge_config_from_unread_cfg

    platform_cfg = (c.get("platforms", {}) or {}).get(
        c.get("active_platform", ""), {}) or {}
    cfg = badge_config_from_unread_cfg(
        platform_cfg.get("unread_detection", {}))
    if cfg is None:
        cfg = badge_config_from_unread_cfg({
            "radius_min": 8, "radius_max": 18, "aspect_min": 0.45,
        })
    return cfg


def disengage_web_chat(c, max_scroll_screens=3, debug=False):
    """点击最下面的已读会话行，取消当前会话选中。

    Returns:
        dict: {
            ok, chosen_y, dots, scrolled_screens, clicked, error
        }
    """
    import core.globals as G

    result = {
        "ok": False,
        "chosen_y": None,
        "dots": [],
        "scrolled_screens": 0,
        "clicked": None,
        "error": "",
    }

    wh = G.window_helper
    rdd = G.red_dot_detector
    executor = G.rpa_executor
    if not wh or not rdd or not executor:
        result["error"] = "components-not-ready"
        return result

    hwnd = wh.find_im_window()
    if not hwnd:
        result["error"] = "target-window-not-found"
        return result

    # 点击前确保目标窗口在前台；否则点击会落到别的窗口
    try:
        wh.bring_to_front(hwnd)
    except Exception:
        pass

    contact_rect = wh.get_contact_list_rect(hwnd)
    if not contact_rect:
        result["error"] = "no-contact-list-rect"
        return result

    dpi = wh.get_dpi_scale(hwnd)
    row_height = DEFAULT_ROW_HEIGHT * (dpi if dpi and dpi > 0 else 1.0)
    sidebar = wh.get_red_dot_sidebar_range(hwnd)
    badge_cfg = _get_platform_badge_cfg(c)

    from utils import window_capture

    cx = _center_x(contact_rect)
    cy = (contact_rect[1] + contact_rect[3]) // 2
    total_notches = 0
    chosen_y = None
    last_dots = []
    max_notches = max_scroll_screens * NOTCHES_PER_SCREEN

    while True:
        cap = window_capture.capture_rect(hwnd, contact_rect)
        img = cap.get("image")
        dots = []
        if img is not None:
            dots = rdd.detect_from_image(
                img, contact_rect,
                sidebar_range=sidebar, dpi_scale=dpi, badge_cfg=badge_cfg)
        last_dots = dots
        result["dots"] = [
            {"x": int(x), "y": int(y), "radius": int(r)} for x, y, r in dots
        ]

        chosen_y = choose_read_row_y(
            dots, contact_rect, row_height,
            exclude_y=getattr(G, "current_unread_row_y", 0) or None)

        if chosen_y is not None:
            break
        if total_notches >= max_notches:
            break

        logger.info("脱钩：当前可见会话全部有未读角标，向下小步滚动继续找")
        if not executor.scroll_at(cx, cy, "down", times=SCROLL_STEP_NOTCHES):
            result["error"] = "scroll-failed"
            break
        total_notches += SCROLL_STEP_NOTCHES
        result["scrolled_screens"] = total_notches // NOTCHES_PER_SCREEN
        time.sleep(SCROLL_SETTLE_SECONDS)

    if chosen_y is None:
        if total_notches:
            executor.scroll_at(cx, cy, "up", times=total_notches)
        result["error"] = result["error"] or "no-read-row"
        logger.warning("脱钩失败：滚动 %d 屏后仍未找到已读会话行", max_scroll_screens)
        return result

    click_x = _center_x(contact_rect)
    logger.info("脱钩：点击已读会话行 (%d, %d)，当前未读角标 %d 个",
                click_x, chosen_y, len(last_dots))
    executor.click_at(click_x, chosen_y)
    time.sleep(0.2)

    # 如果为了找已读行滚动过，点完后滚回顶部，保证最新未读在可见区域
    if total_notches:
        executor.scroll_at(cx, cy, "up", times=total_notches)
        time.sleep(0.2)

    result.update(ok=True, chosen_y=int(chosen_y),
                  clicked={"x": int(click_x), "y": int(chosen_y)})
    return result