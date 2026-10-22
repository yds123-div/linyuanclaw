# -*- coding: utf-8 -*-
"""气泡检测 + 身份判断 + 裁剪拼条模块（OpenCV 纯本地处理）

流程：
  1. 裁剪聊天区域（顶部工具栏、左侧头像列、右侧 UI 边距）
  2. 二值化 → 膨胀 → 找轮廓
  3. 双线判断身份：碰到右线=self，碰到左线=other
  4. 群名称标记：碰左线 + 小尺寸
  5. 裁剪每个气泡 → 放大 2x → 拼成竖条图 + 序号标注
"""
import cv2
import logging
import numpy as np
from typing import Any, Dict, List, Tuple

logger = logging.getLogger("verifier")

# 分界线位置（绝对像素距离，从边缘算起）
RIGHT_LINE_MARGIN = 27   # 距右边缘
LEFT_LINE_MARGIN = 12    # 距左边缘

# 聊天区域裁剪参数
TOP_CROP = 65
LEFT_EXCLUDE = 53
RIGHT_EXCLUDE = 61

# 群名称检测参数
NAME_MAX_WIDTH = 200
NAME_MIN_HEIGHT = 15   # 最小高度：过滤掉分割线等矮噪声
NAME_MAX_HEIGHT = 19
NAME_EXTEND_PX = 90

# 竖条图参数
SCALE_FACTOR = 2.0      # 裁剪放大倍数
LABEL_HEIGHT = 26        # 标签区高度（足够放一行标记文字）
ROW_GAP = 20            # 每行之间的白色间隔带高度（防止 OCR 混读相邻气泡）


def _preprocess_image(image_bgr: np.ndarray, crop_params: dict = None) -> Tuple[np.ndarray, int, int]:
    """裁剪聊天区域（顶部/左侧/右侧），返回 (裁剪后的图, 宽, 高)

    Args:
        image_bgr: 聊天区域截图
        crop_params: 裁剪参数 {"top": int, "left": int, "right": int}
                     为 None 时用默认硬编码值
    """
    top_crop = (crop_params or {}).get("top", TOP_CROP)
    left_exclude = (crop_params or {}).get("left", LEFT_EXCLUDE)
    right_exclude = (crop_params or {}).get("right", RIGHT_EXCLUDE)

    img = image_bgr.copy()
    if top_crop > 0:
        img = img[top_crop:, :, :]
    img_h, img_w = img.shape[:2]
    if left_exclude > 0 or right_exclude > 0:
        img = img[:, left_exclude:img_w - right_exclude]
    img_h, img_w = img.shape[:2]
    return img, img_w, img_h


def _find_contours(img: np.ndarray) -> List[Tuple[int, int, int, int]]:
    """二值化 → 膨胀 → 找轮廓，返回 [(x, y, w, h), ...]"""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    _, binary = cv2.threshold(gray, 240, 255, cv2.THRESH_BINARY_INV)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
    binary_dilated = cv2.dilate(binary, kernel, iterations=2)
    contours, _ = cv2.findContours(
        binary_dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
    )
    result = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        area = w * h
        if area > img.shape[0] * img.shape[1] * 0.5:
            continue
        if w > img.shape[1] * 0.85 or h > img.shape[0] * 0.85:
            continue
        result.append((x, y, w, h))
    return result


def _classify_contours(
    contours: List[Tuple[int, int, int, int]],
    right_line_x: int,
    left_line_x: int,
) -> Tuple[List[Dict], List[Dict]]:
    """把检测到的所有轮廓，分为"消息气泡"和"群成员名称"两类。

    返回:
        (消息气泡列表, 成员名称列表)
        消息气泡列表: [{"x","y","w","h","role": "self"或"other"}, ...]
        成员名称列表: [{"x","y","w","h"}, ...]
    """

    line_bubbles = []
    for x, y, w, h in contours:
        right_x = x + w
        crossed_right = (x <= right_line_x <= right_x)
        crossed_left = (x <= left_line_x <= right_x)
        if crossed_right or crossed_left:
            role = "self" if crossed_right else "other"
            line_bubbles.append({"x": x, "y": y, "w": w, "h": h, "role": role})

    # 内含轮廓：被气泡包含的小轮廓也算气泡，继承父气泡 role
    line_set = set((b["x"], b["y"], b["w"], b["h"]) for b in line_bubbles)
    extra = []
    for bx, by, bw, bh in [(b["x"], b["y"], b["w"], b["h"]) for b in line_bubbles]:
        br, bb = bx + bw, by + bh
        for x, y, w, h in contours:
            if (x, y, w, h) in line_set or (x, y, w, h) in set((e["x"], e["y"], e["w"], e["h"]) for e in extra):
                continue
            if bx <= x and x + w <= br and by <= y and y + h <= bb:
                parent_role = next((b["role"] for b in line_bubbles if b["x"] == bx and b["y"] == by), "other")
                extra.append({"x": x, "y": y, "w": w, "h": h, "role": parent_role})
    line_bubbles.extend(extra)

    # 群名称标记：碰左线 + 小尺寸
    name_boxes = []
    name_rejected = []  # 记录被拒绝的碰左线轮廓（调试用）
    for x, y, w, h in contours:
        right_x = x + w
        crossed_left = (x <= left_line_x <= right_x)
        if not crossed_left:
            continue
        if w > NAME_MAX_WIDTH or h > NAME_MAX_HEIGHT or h < NAME_MIN_HEIGHT:
            reject_reason = []
            if w > NAME_MAX_WIDTH:
                reject_reason.append("宽%d>%d" % (w, NAME_MAX_WIDTH))
            if h > NAME_MAX_HEIGHT:
                reject_reason.append("高%d>%d" % (h, NAME_MAX_HEIGHT))
            if h < NAME_MIN_HEIGHT:
                reject_reason.append("高%d<%d" % (h, NAME_MIN_HEIGHT))
            name_rejected.append({"x": x, "y": y, "w": w, "h": h, "reason": ",".join(reject_reason)})
            continue
        name_boxes.append({"x": x, "y": y, "w": w, "h": h})

    # [调试] 打印所有碰左线轮廓的尺寸，方便调参
    if name_boxes or name_rejected:
        logger.info("[名称检测调试] 碰左线轮廓共%d个: 通过=%d 拒绝=%d",
                    len(name_boxes) + len(name_rejected), len(name_boxes), len(name_rejected))
        for nb in name_boxes:
            logger.info("  [通过] x=%d y=%d 宽=%dpx 高=%dpx", nb["x"], nb["y"], nb["w"], nb["h"])
        for nr in name_rejected:
            logger.info("  [拒绝] x=%d y=%d 宽=%dpx 高=%dpx 原因: %s",
                        nr["x"], nr["y"], nr["w"], nr["h"], nr["reason"])

    # 延伸线碰到的轮廓也算群名称
    existing = set((n["x"], n["y"], n["w"], n["h"]) for n in name_boxes)
    for nx, ny, nw, nh in [(n["x"], n["y"], n["w"], n["h"]) for n in name_boxes]:
        line_y = ny + nh // 2
        lx_start = nx + nw
        lx_end = nx + nw + NAME_EXTEND_PX
        for x, y, w, h in contours:
            if (x, y, w, h) in existing:
                continue
            rx, rb = x + w, y + h
            if not (rb <= line_y or line_y <= y) and not (rx <= lx_start or lx_end <= x):
                name_boxes.append({"x": x, "y": y, "w": w, "h": h})
                existing.add((x, y, w, h))

    return line_bubbles, name_boxes


def create_bubble_strip(
    image_bgr: np.ndarray,
    enable_group_reply: bool = True,
    crop_params: dict = None,
    line_params: dict = None,
) -> Tuple[np.ndarray, List[Dict[str, Any]]]:
    """OpenCV 检测气泡 → 裁剪 → 放大 → 拼成竖条图。

    参数:
        image_bgr: 聊天区域截图
        enable_group_reply: 是否启用群聊回复，关闭时不做名称标记
        crop_params: 裁剪参数 {"top": int, "left": int, "right": int}
                     为 None 时用默认硬编码值
        line_params: 双线参数 {"right_margin": int, "left_margin": int}
                     为 None 时用默认硬编码值

    返回:
        (strip_image, bubbles_info)
        strip_image: 竖条图（每个气泡裁剪放大后按顺序排列，带序号标签）
        bubbles_info: [
            {"index": 0, "role": "self",  "is_name": False},
            {"index": 1, "role": "other", "is_name": False},
            {"index": 2, "role": "other", "is_name": True},
            ...
        ]
        按 y 坐标从上到下排序（和竖条图中顺序一致）
    """
    img, img_w, img_h = _preprocess_image(image_bgr, crop_params)

    # 双线位置：优先用传入参数，否则用默认值
    _right_margin = (line_params or {}).get("right_margin", RIGHT_LINE_MARGIN)
    _left_margin = (line_params or {}).get("left_margin", LEFT_LINE_MARGIN)
    right_line_x = img_w - _right_margin
    left_line_x = _left_margin

    contours = _find_contours(img)
    line_bubbles, name_boxes = _classify_contours(contours, right_line_x, left_line_x)

    # 群聊回复关闭时，不做名称标记
    if not enable_group_reply:
        name_boxes = []

    # 以 line_bubbles 为主体，name_boxes 仅用于标识名称
    # 不做合并，避免重复
    name_set = set((n["x"], n["y"], n["w"], n["h"]) for n in name_boxes)

    # 按 Y 排序
    line_bubbles.sort(key=lambda b: b["y"])

    if not line_bubbles:
        logger.warning("OpenCV 未检测到任何气泡")
        return img, []

    # 按 Y 坐标顺序分配 index（0, 1, 2, ...），每个条目一个 index
    all_items = []
    for idx, b in enumerate(line_bubbles):
        key = (b["x"], b["y"], b["w"], b["h"])
        is_name = key in name_set  # 去成员名称集合里查
        all_items.append({
            "x": b["x"], "y": b["y"], "w": b["w"], "h": b["h"],
            "role": b["role"],
            "is_name": is_name,
            "index": idx,
        })

    # 裁剪 + 放大 + 拼竖条
    # 先计算最大宽度
    scale = SCALE_FACTOR
    max_width = 0
    crops_info = []
    for item in all_items:
        x, y, w, h = item["x"], item["y"], item["w"], item["h"]
        pad = 2
        y1 = max(0, y - pad)
        y2 = min(img_h, y + h + pad)
        x1 = max(0, x - pad)
        x2 = min(img_w, x + w + pad)
        cw = int((x2 - x1) * scale)
        ch = int((y2 - y1) * scale)
        if cw > 0 and ch > 0:
            max_width = max(max_width, cw)
            crops_info.append({"x1": x1, "y1": y1, "x2": x2, "y2": y2, "cw": cw, "ch": ch})

    if not crops_info:
        logger.warning("OpenCV 裁剪后无有效区域")
        return img, []

    strip_width = max_width

    # ===== 配对标记 + 新旧标记 =====
    # 配对：NAME 和紧跟的 OTHER 共享配对组（如 P1）
    # 新旧：最后一条 OTHER 消息标记为 NEW，其他 OTHER 标记为 OLD
    pair_id = 0
    pair_labels = []
    is_new_flags = []  # True=新消息, False=旧消息
    last_other_idx = -1

    # 先找到最后一条 OTHER 的位置
    for i, item in enumerate(all_items):
        if not item.get("is_name", False) and item["role"] == "other":
            last_other_idx = i

    for i, item in enumerate(all_items):
        is_name = item.get("is_name", False)
        role = item["role"]

        if is_name:
            pair_id += 1
            pair_labels.append(f"P{pair_id}")
            is_new_flags.append(None)  # NAME 不需要新/旧标记
        elif role == "self":
            pair_labels.append("")
            is_new_flags.append(None)  # SELF 不需要
        else:
            # OTHER 消息
            if i > 0 and all_items[i - 1].get("is_name", False):
                pair_labels.append(f"P{pair_id}")  # 跟前一个 NAME 配对
            else:
                pair_labels.append("")
            # 最后一条 OTHER = NEW，其他 = OLD
            is_new_flags.append(i == last_other_idx)

    rows = []
    for idx, (item, ci, plabel, is_new) in enumerate(zip(all_items, crops_info, pair_labels, is_new_flags)):
        crop = img[ci["y1"]:ci["y2"], ci["x1"]:ci["x2"]].copy()
        if crop.size == 0:
            continue

        # 放大
        if scale > 1.0:
            crop = cv2.resize(crop, (ci["cw"], ci["ch"]), interpolation=cv2.INTER_LINEAR)

        ch = crop.shape[0]
        cw = crop.shape[1]

        is_name = item.get("is_name", False)
        role = item["role"]

        # 构建标签文字
        if is_name:
            tag = "NAME"
        elif role == "self":
            tag = "SELF"
        else:
            tag = "OTHER"
            if is_new:
                tag += " NEW"
            else:
                tag += " OLD"

        # 配对标记 + 类型
        if plabel:
            text = f"[{plabel}] {tag}"
        else:
            text = f"[{idx}] {tag}"

        row = np.full((LABEL_HEIGHT + ch, strip_width, 3), 255, dtype=np.uint8)

        # 写标记文字
        font_scale = 0.6
        (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, font_scale, 2)
        tx = 4
        ty = LABEL_HEIGHT - 8
        cv2.putText(row, text, (tx, ty), cv2.FONT_HERSHEY_SIMPLEX, font_scale, (0, 0, 0), 2)

        # 分隔线
        cv2.line(row, (0, LABEL_HEIGHT - 1), (strip_width, LABEL_HEIGHT - 1), (180, 180, 180), 1)

        # 把裁剪图贴到标签下方
        actual_w = min(cw, strip_width)
        row[LABEL_HEIGHT:LABEL_HEIGHT + ch, :actual_w] = crop[:, :actual_w]

        rows.append(row)
        # 每行之间加白色间隔带（最后一行不加）
        if idx < len(all_items) - 1:
            gap = np.full((ROW_GAP, strip_width, 3), 245, dtype=np.uint8)
            rows.append(gap)

    # 拼接所有行
    strip = np.vstack(rows) if rows else img

    # 组装 bubbles_info（含每行像素高度，供 OCR 定位使用）
    bubbles_info = []
    for item, plabel, is_new, ci in zip(all_items, pair_labels, is_new_flags, crops_info):
        entry = {
            "index": item["index"],
            "role": item["role"],
            "is_name": item["is_name"],
            "x": item["x"],
            "y": item["y"],
            "w": item["w"],
            "h": item["h"],
            "row_height": LABEL_HEIGHT + ci["ch"] + ROW_GAP,  # 标签区+内容区+间隔带
        }
        if plabel:
            entry["pair"] = plabel
        if is_new is not None:
            entry["is_new"] = is_new
        bubbles_info.append(entry)

    logger.info("OpenCV 竖条图完成: %d 个条目, 图像 %dx%d",
                len(bubbles_info), strip.shape[1], strip.shape[0])

    # 调试记录：保存气泡检测标注图
    try:
        from detection.debug_recorder import get_recorder
        rec = get_recorder()
        if rec.is_active():
            # 在裁剪后的图上标注分界线和气泡
            vis = img.copy()
            # 绘制右分界线（self 判断线）
            cv2.line(vis, (right_line_x, 0), (right_line_x, img_h), (0, 0, 255), 2)
            cv2.putText(vis, f"R-self({right_line_x})", (right_line_x + 3, 20),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 0, 255), 1)
            # 绘制左分界线（other/name 判断线）
            cv2.line(vis, (left_line_x, 0), (left_line_x, img_h), (255, 0, 0), 2)
            cv2.putText(vis, f"L-other({left_line_x})", (left_line_x + 3, 40),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.4, (255, 0, 0), 1)
            # 绘制裁剪参数标注
            _top_c = (crop_params or {}).get("top", TOP_CROP)
            _left_c = (crop_params or {}).get("left", LEFT_EXCLUDE)
            _right_c = (crop_params or {}).get("right", RIGHT_EXCLUDE)
            cv2.putText(vis, f"crop: T={_top_c} L={_left_c} R={_right_c}",
                        (5, img_h - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (200, 200, 200), 1)
            # 绘制气泡边框（不同角色不同颜色）
            color_map = {"self": (0, 255, 0), "other": (255, 165, 0)}
            for b in line_bubbles:
                c = color_map.get(b["role"], (128, 128, 128))
                cv2.rectangle(vis, (b["x"], b["y"]),
                              (b["x"] + b["w"], b["y"] + b["h"]), c, 2)
                cv2.putText(vis, b["role"], (b["x"], b["y"] - 4),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.35, c, 1)
            # 绘制名称框（紫色）
            for n in name_boxes:
                cv2.rectangle(vis, (n["x"], n["y"]),
                              (n["x"] + n["w"], n["y"] + n["h"]), (255, 0, 255), 2)
                cv2.putText(vis, "NAME", (n["x"], n["y"] - 4),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.35, (255, 0, 255), 1)
            rec.save_annotated("bubble_annotated", vis)
            # 保存竖条图
            rec.save_image("bubble_strip", strip)
            rec.log("bubble_result", {
                "total_contours": len(contours),
                "line_bubbles": len(line_bubbles),
                "name_boxes": len(name_boxes),
                "bubbles_info": bubbles_info,
                "right_line_x": right_line_x,
                "left_line_x": left_line_x,
                "img_size": [img_w, img_h],
                "strip_size": list(strip.shape[:2]),
            })
    except Exception:
        pass

    return strip, bubbles_info


def detect_group_info(
    bubbles_info: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """从 bubbles_info 中检测是否为群聊（有 name 标记 = 群聊）"""
    name_count = sum(1 for b in bubbles_info if b.get("is_name"))
    return {
        "is_group": name_count > 0,
        "group_member_count": name_count,
        "group_members": [],
    }
