"""逐页方向建议（``split/page_rotation_suggestions.py``）的纯函数单测。

## 这个文件在守什么

界面的「自动摆正」完全依赖 ``summary.page_rotation_suggestions``，而这个键的两条失败
路径都不会报错、只会让律师看到「点了自动分段，页还是倒的」或者更糟——「页被转反了」。
所以这里钉住三件事：

1. **符号换算**（``TestClockwiseDeg``）：引擎报的 θ 是**逆时针**（``page_rotation`` 约定），
   界面用的 deg 是**顺时针**（``output_rotation`` / ``pageRot`` 约定）。θ=90 必须变成
   deg=270。这一步错了，摆正就变成转反，而 180° 之外肉眼第一眼看不出来。
2. **采纳规则**（``TestSummaryBlock``）：两引擎对同一页角度一致才采用；不一致不采用；
   整份没数据的一侧算弃权（可以只用另一侧）；非直角与 0° 都不进结果。
3. **可解释**（``TestSummaryBlock.test_sources_and_engines_are_reported``）：
   ``sources`` / ``engines`` 要如实写出这次是谁摆的、哪一侧没数据——律师据此决定信不信。

数据一律虚构，不连网、不跑任何真引擎。
"""

from __future__ import annotations

from typing import Any

import pytest

from apps.pdf_splitting.services.split import page_rotation_suggestions as prs
from apps.pdf_splitting.services.split.dual_engine import ENGINE_MINERU, ENGINE_PADDLEOCR_VL


class TestClockwiseDeg:
    """θ（逆时针）→ deg（顺时针）：四个直角的映射与脏值处理。"""

    @pytest.mark.parametrize(
        ("theta", "expected"),
        [
            (0, 0),
            (90, 270),
            (180, 180),
            (270, 90),
            # 负数按「逆时针 -90 = 顺时针 90」折算，与 page_rotation.normalize_theta 同口径
            (-90, 90),
            (450, 270),
        ],
    )
    def test_right_angles(self, theta: int, expected: int) -> None:
        assert prs.clockwise_deg(theta) == expected

    @pytest.mark.parametrize("theta", [45, 1, "abc", None, 12.5])
    def test_non_right_angles_are_not_guessed(self, theta: object) -> None:
        """非直角 / 脏值一律 ``None``：引擎自己都没把握的角度不能拿来转律师的页。"""
        assert prs.clockwise_deg(theta) is None


class TestSummaryBlock:
    def test_vl_only_is_adopted_when_mineru_abstains(self) -> None:
        """MinerU 整份没有角度数据 = 弃权，此时 VL 单侧的角度可以采用。

        真实链路就是这个形状：``dual_engine_runner._run_mineru`` 恒返回空角度表
        （``dual_engine_runner.py:503-511,542``）。若把「弃权」当成「反对」，
        这个功能永远是空表。
        """
        block = prs.summary_block({ENGINE_MINERU: {}, ENGINE_PADDLEOCR_VL: {1: 270, 2: 0, 3: 90}})
        # 只留 deg != 0 的页：θ=270（逆时针）→ deg=90（顺时针）；θ=90 → deg=270
        assert block["angles"] == {1: 90, 3: 270}
        assert block["total"] == 2
        assert block["sources"] == {1: [ENGINE_PADDLEOCR_VL], 3: [ENGINE_PADDLEOCR_VL]}
        assert block["engines"][ENGINE_MINERU] == {"reported_pages": 0, "abstained": True}
        assert block["engines"][ENGINE_PADDLEOCR_VL] == {"reported_pages": 3, "abstained": False}

    def test_both_engines_agreeing_is_adopted_with_both_sources(self) -> None:
        block = prs.summary_block({ENGINE_MINERU: {5: 90}, ENGINE_PADDLEOCR_VL: {5: 90}})
        assert block["angles"] == {5: 270}
        assert block["sources"] == {5: [ENGINE_MINERU, ENGINE_PADDLEOCR_VL]}

    def test_disagreement_is_not_adopted(self) -> None:
        """两引擎对同一页给了不同方向 → 这页不动（宁可不旋，不可旋反）。"""
        block = prs.summary_block({ENGINE_MINERU: {5: 90}, ENGINE_PADDLEOCR_VL: {5: 270}})
        assert block["angles"] == {}
        assert block["total"] == 0
        assert block["sources"] == {}

    def test_disagreement_only_drops_that_page(self) -> None:
        """一致/不一致按**页**判：一页分歧不能让其它页的建议一起消失。"""
        block = prs.summary_block(
            {
                ENGINE_MINERU: {2: 180, 5: 90},
                ENGINE_PADDLEOCR_VL: {2: 180, 5: 270, 7: 180},
            }
        )
        assert block["angles"] == {2: 180, 7: 180}

    def test_non_right_angle_page_is_skipped(self) -> None:
        """非直角既不算「报了这一页」，也不进结果——避免和另一侧凑出假一致。"""
        block = prs.summary_block({ENGINE_MINERU: {}, ENGINE_PADDLEOCR_VL: {4: 45}})
        assert block["angles"] == {}
        assert block["engines"][ENGINE_PADDLEOCR_VL] == {"reported_pages": 0, "abstained": True}

    @pytest.mark.parametrize("raw", [None, {}, {ENGINE_MINERU: {}, ENGINE_PADDLEOCR_VL: {}}])
    def test_empty_input_keeps_the_shape(self, raw: Any) -> None:
        """没开双引擎 / 旧任务：形状固定，前端不必为「键缺失」写分支。"""
        block = prs.summary_block(raw)
        assert block["angles"] == {}
        assert block["sources"] == {}
        assert block["total"] == 0
        assert block["engines"] == {engine: {"reported_pages": 0, "abstained": True} for engine in prs.ENGINES}

    def test_page_keys_are_integers(self) -> None:
        """页号保持 int：JSON 里会被序列化成字符串，但内存侧与其它 summary 区块同口径。"""
        block = prs.summary_block({ENGINE_PADDLEOCR_VL: {"9": 90}})
        assert list(block["angles"]) == [9]
        assert list(block["sources"]) == [9]

    def test_dirty_shapes_are_skipped_not_raised(self) -> None:
        """脏输入不抛：本函数跑在付费结果之后，抛异常会把已跑完的双引擎一并丢掉。"""
        assert prs.summary_block("不是映射")["total"] == 0  # type: ignore[arg-type]
        block = prs.summary_block({ENGINE_PADDLEOCR_VL: {"x": 90, 0: 90, 4: 180}})
        assert block["angles"] == {4: 180}
