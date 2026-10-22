# -*- coding: utf-8 -*-
"""
OCR 文字识别模块（备用）

当前主流程使用 AI 视觉识别，此模块预留作为备用方案。

可用方案：
1. Windows OCR API（winrt）- Windows 自带，需安装 winrt 库
2. PaddleOCR - 中文识别率最高，但 Windows Python 3.13 无预编译包
3. EasyOCR - 多语言支持，需下载模型（可能被墙）
4. cnocr - 中文优化，需下载模型（可能被墙）

如需启用 OCR，请取消下面的注释并安装对应依赖。
"""
import logging
import numpy as np
from typing import List, Tuple, Optional

logger = logging.getLogger("ocr")


def recognize_text(image: np.ndarray) -> List[Tuple[str, Tuple[int, int, int, int]]]:
    """OCR 识别（当前未启用）"""
    logger.warning("OCR 模块未启用，请使用 AI 视觉识别")
    return []


def recognize_text_lines(image: np.ndarray) -> List[str]:
    """OCR 识别（当前未启用）"""
    logger.warning("OCR 模块未启用，请使用 AI 视觉识别")
    return []


def recognize_single_text(image: np.ndarray) -> Optional[str]:
    """OCR 识别（当前未启用）"""
    logger.warning("OCR 模块未启用，请使用 AI 视觉识别")
    return None
