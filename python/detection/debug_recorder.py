# -*- coding: utf-8 -*-
"""
识别调试记录器 - 可视化日志系统

运行时自动保存每一步识别过程，供事后回溯分析。
每次消息处理创建一个独立会话目录，包含：
  - 标注图片（红点标记、气泡标记、区域划分）
  - 识别结果 JSON
  - AI 原始返回
  - 时间线日志

使用方式：
  from detection.debug_recorder import DebugRecorder
  recorder = DebugRecorder()
  recorder.start_session()          # 开始新会话
  recorder.save_image("step1", img) # 保存图片
  recorder.save_annotated("step2", img, ...) # 保存标注图
  recorder.log("red_dot", {...})    # 记录数据
  recorder.end_session()            # 结束会话

目录结构：
  config/debug_sessions/
    20260505_224000_001/
      timeline.jsonl          # 时间线日志（追加写入）
      00_handlecount.png      # HandleCount 检测标注
      01_contact_list.png     # 联系人列表 + 红点标记
      02_window_areas.png     # 窗口区域划分可视化
      03_chat_raw.png         # 聊天截图原始图
      04_name_bar.png         # 名称栏裁剪
      05_bubble_strip.png     # 气泡检测竖条图
      06_bubble_annotated.png # 气泡检测标注图
      07_vision_result.json   # AI 原始返回
      08_final_result.json    # 最终识别结果
"""
import cv2
import json
import logging
import os
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("debug_recorder")

# 调试输出根目录
DEBUG_ROOT = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config", "debug_sessions")

# 单例
_instance = None


def get_recorder() -> "DebugRecorder":
    """获取全局调试记录器单例"""
    global _instance
    if _instance is None:
        _instance = DebugRecorder()
    return _instance


class DebugRecorder:
    """识别调试记录器"""

    def __init__(self, enabled: bool = False, max_sessions: int = 50):
        """
        enabled: 是否启用调试记录
        max_sessions: 最多保留多少个会话目录（自动清理旧会话）
        """
        self.enabled = enabled
        self.max_sessions = max_sessions
        self._session_dir: Optional[str] = None
        self._session_start: Optional[float] = None
        self._step_counter = 0
        self._timeline_path: Optional[str] = None

    def is_active(self) -> bool:
        """当前是否处于活跃会话"""
        return self.enabled and self._session_dir is not None

    def start_session(self, tag: str = "") -> str:
        """
        开始一个新的调试会话，创建独立目录。
        返回会话目录路径。
        tag: 可选标签，用于区分会话类型
        """
        if not self.enabled:
            return ""

        now = datetime.now()
        session_id = now.strftime("%Y%m%d_%H%M%S")
        if tag:
            session_id += f"_{tag}"

        # 自动递增序号（同秒内）
        base = os.path.join(DEBUG_ROOT, session_id)
        counter = 1
        while os.path.exists(f"{base}_{counter:03d}"):
            counter += 1
        self._session_dir = f"{base}_{counter:03d}"
        os.makedirs(self._session_dir, exist_ok=True)

        self._session_start = time.time()
        self._step_counter = 0
        self._timeline_path = os.path.join(self._session_dir, "timeline.jsonl")

        # 写入会话元信息
        meta = {
            "type": "session_start",
            "time": now.isoformat(),
            "session_dir": self._session_dir,
        }
        self._append_timeline(meta)

        logger.info("调试会话已创建: %s", self._session_dir)

        # 清理旧会话
        self._cleanup_old_sessions()

        return self._session_dir

    def end_session(self, summary: str = ""):
        """结束当前调试会话"""
        if not self.is_active():
            return

        elapsed = time.time() - self._session_start if self._session_start else 0
        meta = {
            "type": "session_end",
            "time": datetime.now().isoformat(),
            "elapsed_seconds": round(elapsed, 2),
            "summary": summary,
        }
        self._append_timeline(meta)

        logger.info("调试会话结束: %s (耗时 %.1fs)", self._session_dir, elapsed)
        self._session_dir = None
        self._session_start = None
        self._timeline_path = None

    def save_image(
        self,
        name: str,
        image_bgr,
        prefix: bool = True,
    ) -> Optional[str]:
        """
        保存原始图片到会话目录。

        name: 文件标识（如 "chat_raw"、"name_bar"）
        image_bgr: OpenCV BGR 图像
        prefix: 是否添加序号前缀（00_, 01_, ...）
        返回保存路径，未启用时返回 None
        """
        if not self.is_active():
            return None

        if image_bgr is None:
            return None

        if prefix:
            filename = f"{self._step_counter:02d}_{name}.png"
            self._step_counter += 1
        else:
            filename = f"{name}.png"

        path = os.path.join(self._session_dir, filename)
        try:
            cv2.imwrite(path, image_bgr)
            self._append_timeline({
                "type": "save_image",
                "time": datetime.now().isoformat(),
                "file": filename,
                "shape": list(image_bgr.shape[:2]) if image_bgr.ndim >= 2 else None,
            })
            return path
        except Exception as e:
            logger.warning("调试图片保存失败: %s", e)
            return None

    def save_annotated(
        self,
        name: str,
        image_bgr,
        annotations: Optional[List[Dict]] = None,
        rects: Optional[List[Tuple]] = None,
        labels: Optional[List[Tuple]] = None,
    ) -> Optional[str]:
        """
        保存标注图片（在原图上绘制标注后保存）。

        name: 文件标识
        image_bgr: 原始 BGR 图像
        annotations: 标注列表 [{"type": "rect"/"circle"/"line"/"text", "color": (B,G,R), ...}, ...]
          - rect: {"x", "y", "w", "h", "thickness": 2}
          - circle: {"cx", "cy", "radius", "thickness": 2} 或 {"cx", "cy", "radius", "filled": True}
          - line: {"x1", "y1", "x2", "y2", "thickness": 1}
          - text: {"text", "x", "y", "scale": 0.6, "color": (B,G,R)}
        rects: 简写矩形列表 [(x, y, w, h, (B,G,R), thickness), ...]
        labels: 文本标注列表 [(text, x, y, (B,G,R), scale), ...]
        """
        if not self.is_active() or image_bgr is None:
            return None

        canvas = image_bgr.copy()

        # 绘制 annotations
        for ann in (annotations or []):
            atype = ann.get("type", "")
            color = tuple(ann.get("color", (0, 255, 0)))
            if atype == "rect":
                x, y, w, h = ann["x"], ann["y"], ann["w"], ann["h"]
                t = ann.get("thickness", 2)
                cv2.rectangle(canvas, (x, y), (x + w, y + h), color, t)
            elif atype == "circle":
                cx, cy, r = ann["cx"], ann["cy"], int(ann["radius"])
                if ann.get("filled"):
                    cv2.circle(canvas, (cx, cy), r, color, -1)
                else:
                    cv2.circle(canvas, (cx, cy), r, color, ann.get("thickness", 2))
            elif atype == "line":
                cv2.line(canvas, (ann["x1"], ann["y1"]),
                         (ann["x2"], ann["y2"]), color, ann.get("thickness", 1))
            elif atype == "text":
                cv2.putText(canvas, ann["text"], (ann["x"], ann["y"]),
                            cv2.FONT_HERSHEY_SIMPLEX,
                            ann.get("scale", 0.6), color, 2)

        # 绘制简写 rects
        for item in (rects or []):
            x, y, w, h = item[0], item[1], item[2], item[3]
            color = item[4] if len(item) > 4 else (0, 255, 0)
            thickness = item[5] if len(item) > 5 else 2
            cv2.rectangle(canvas, (x, y), (x + w, y + h), color, thickness)

        # 绘制简写 labels
        for item in (labels or []):
            text, x, y = item[0], item[1], item[2]
            color = item[3] if len(item) > 3 else (0, 0, 255)
            scale = item[4] if len(item) > 4 else 0.6
            cv2.putText(canvas, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scale, color, 2)

        return self.save_image(name, canvas, prefix=True)

    def save_json(self, name: str, data: Any) -> Optional[str]:
        """
        保存 JSON 数据到会话目录。

        name: 文件标识（不含扩展名）
        data: 可序列化的数据
        """
        if not self.is_active():
            return None

        filename = f"{self._step_counter:02d}_{name}.json"
        self._step_counter += 1
        path = os.path.join(self._session_dir, filename)

        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2, default=str)
            self._append_timeline({
                "type": "save_json",
                "time": datetime.now().isoformat(),
                "file": filename,
            })
            return path
        except Exception as e:
            logger.warning("调试JSON保存失败: %s", e)
            return None

    def log(self, step: str, data: Any):
        """
        记录一条调试日志到时间线（不保存文件，仅追加到 timeline.jsonl）。

        step: 步骤名称（如 "red_dot_detect"、"bubble_classify"）
        data: 任意可序列化数据
        """
        if not self.is_active():
            return

        entry = {
            "type": "log",
            "step": step,
            "time": datetime.now().isoformat(),
            "elapsed": round(time.time() - self._session_start, 3) if self._session_start else 0,
            "data": data,
        }
        self._append_timeline(entry)

    def get_session_dir(self) -> Optional[str]:
        """获取当前会话目录路径"""
        return self._session_dir

    def _append_timeline(self, entry: dict):
        """追加一条记录到 timeline.jsonl"""
        if not self._timeline_path:
            return
        try:
            with open(self._timeline_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
        except Exception as e:
            logger.warning("时间线写入失败: %s", e)

    def _cleanup_old_sessions(self):
        """清理旧会话目录，保留最近 max_sessions 个"""
        if not os.path.isdir(DEBUG_ROOT):
            return
        try:
            dirs = []
            for d in os.listdir(DEBUG_ROOT):
                full = os.path.join(DEBUG_ROOT, d)
                if os.path.isdir(full):
                    dirs.append((d, full))
            if len(dirs) <= self.max_sessions:
                return
            dirs.sort(key=lambda x: x[0], reverse=True)
            for _, dpath in dirs[self.max_sessions:]:
                try:
                    import shutil
                    shutil.rmtree(dpath, ignore_errors=True)
                except Exception:
                    pass
        except Exception:
            pass
