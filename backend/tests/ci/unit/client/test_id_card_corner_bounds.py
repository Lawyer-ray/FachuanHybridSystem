"""b-0083-f1 回归：四角坐标必须有上界，透视变换输出尺寸必须有硬上限，否则 warpPerspective 按坐标跨度分配无界缓冲。"""

from __future__ import annotations

from unittest.mock import MagicMock

import cv2
import numpy as np

from apps.client.services.id_card_merge.transform import perspective_transform
from apps.client.services.id_card_merge.validation import validate_corners

HUGE_CORNERS = [[0, 0], [200000, 0], [200000, 125000], [0, 125000]]  # 合成坐标（非真实数据）：跨度 20 万像素
NORMAL_CORNERS = [[0, 0], [1000, 0], [1000, 630], [0, 630]]  # 合成坐标（非真实数据）：常规身份证量级
ID_CARD_ASPECT_RATIO = 85.6 / 54.0  # 与 facade.IdCardMergeService.ID_CARD_ASPECT_RATIO 同值
MAX_ACCEPTABLE_OUTPUT_WIDTH = 10000  # 源图仅 300x300，输出宽度远超源图量级即视为无上界


def test_validate_corners_rejects_coordinates_above_upper_bound() -> None:
    """跨度 20 万像素的四角坐标必须被拒；常规量级坐标仍然通过。"""
    assert validate_corners(HUGE_CORNERS) is not None
    assert validate_corners(NORMAL_CORNERS) is None


def test_perspective_transform_clamps_output_size(monkeypatch) -> None:
    """即使绕过坐标校验，warpPerspective 请求的输出尺寸也必须被硬上限截断。"""
    requested: list[tuple[int, int]] = []

    def fake_warp(image, matrix, dsize, *args, **kwargs):
        requested.append((int(dsize[0]), int(dsize[1])))
        return np.zeros((1, 1, 3), dtype=np.uint8)

    monkeypatch.setattr(cv2, "warpPerspective", fake_warp)
    perspective_transform(
        np.ones((300, 300, 3), dtype=np.uint8),
        np.array(HUGE_CORNERS, dtype=np.float32),
        id_card_aspect_ratio=ID_CARD_ASPECT_RATIO,
        min_output_width=400,
        logger=MagicMock(),
    )

    assert requested, "warpPerspective 未被调用"
    width, height = requested[-1]
    assert max(width, height) <= MAX_ACCEPTABLE_OUTPUT_WIDTH, f"输出尺寸 {width}x{height} 无上限"
