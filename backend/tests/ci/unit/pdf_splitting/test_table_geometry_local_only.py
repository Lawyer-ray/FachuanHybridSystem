"""保密开关 ``PDF_SPLIT_LAYOUT_LOCAL_ONLY`` 必须压掉表格几何——**两条入口各钉一条**。

## 为什么只钉一条不够

几何有两条同口径入口，各自调 ``build_geometry_artifact``：

- ``pipeline._measure_table_geometry``：``analyze_pdf`` 单任务分析路径；
- ``PdfSplitService._ensure_table_geometry``：两阶段里「律师点确认分段 → 重建」那条路。

只钉前者的后果是实测过的：``PDF_SPLIT_LAYOUT_LOCAL_ONLY=1`` 时取字确实一个字节都没出网，
但律师一点确认，整页图就被送进云端 PP-Structure。所以两个用例必须都在。

## 「没调用引擎」怎么验

用**调用即失败**的桩：桩被碰到就 raise，入口正常返回即证明没走到那一步（比事后查 mock
计数更硬——中途被任何人调一次都会留下痕迹）。同时钉 summary 里的 ``skipped_reason``：
几何少产物本身是允许的降级，但「为什么少」不能说不出，静默少产物是最难查的那一类。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from apps.pdf_splitting.services.split import pipeline, table_geometry_pass, table_geometry_switches
from apps.pdf_splitting.services.split.service import PdfSplitService
from apps.pdf_splitting.services.storage import PdfSplitStorage

LOCAL_ONLY_ENV = "PDF_SPLIT_LAYOUT_LOCAL_ONLY"


def _forbid_geometry_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """几何引擎调用即失败：两个入口都必须在这一步之前返回。"""

    def _boom(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise AssertionError("LOCAL_ONLY 下不许调 build_geometry_artifact：整页图会被送进云端 PP-Structure")

    monkeypatch.setattr(table_geometry_pass, "build_geometry_artifact", _boom)


def _force_local_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """总开关保持**开**（几何默认开，正是本开关必须能压掉它的原因），并强制 LOCAL_ONLY。

    打桩位置必须是 ``pipeline`` 上那个名字：两个入口都经
    ``pipeline.table_geometry_skip_summary`` 读它，换到别的模块上打桩等于测了个寂寞。
    """
    monkeypatch.setattr(table_geometry_switches, "switches", lambda: (True, False))
    monkeypatch.setattr(pipeline, "_local_layout_only", lambda: True)


def test_分析入口_LOCAL_ONLY_时不量几何(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """``analyze_pdf`` 那条路：保密开关开着时几何引擎一次都不许被调用。"""
    _force_local_only(monkeypatch)
    _forbid_geometry_engine(monkeypatch)

    artifact, geometry, summary = pipeline._measure_table_geometry(
        pdf_path=tmp_path / "示例卷宗.pdf",
        pages=[],
        bbox_backend="mineru",
        extraction_summary={},
    )

    assert artifact == {}
    assert geometry == {}
    assert summary["enabled"] is False
    assert summary["skipped_reason"] == pipeline.GEOMETRY_SKIP_LOCAL_ONLY
    # 形状仍按 summary_block 的固定键给零值：前端不用为「被保密开关压掉」再写一条分支
    assert summary["mode"] == "none"
    assert summary["pages_measured"] == 0


def test_确认分段重建入口_LOCAL_ONLY_时不量几何(monkeypatch: pytest.MonkeyPatch) -> None:
    """``_ensure_table_geometry`` 那条路：只钉 analyze 会漏掉「点确认 → 重建」的上云口子。"""
    _force_local_only(monkeypatch)
    _forbid_geometry_engine(monkeypatch)
    # 这条用例只走跳过分支：job 只需 .id，storage 连读都不会被读到
    job = SimpleNamespace(id=uuid4())

    artifact, geometry, summary = PdfSplitService()._ensure_table_geometry(
        job=job,  # type: ignore[arg-type]
        storage=PdfSplitStorage(job.id),
        pages=[],
        bbox_backend="mineru",
    )

    assert artifact == {}
    assert geometry == {}
    assert summary["enabled"] is False
    assert summary["skipped_reason"] == pipeline.GEOMETRY_SKIP_LOCAL_ONLY


def test_总开关与保密开关合成同一个判据(monkeypatch: pytest.MonkeyPatch) -> None:
    """这一条用**真环境变量**（不打桩）：开关名写错、或判据被搬到别处，这里先红。"""
    monkeypatch.setenv(LOCAL_ONLY_ENV, "1")
    local_only_skip = pipeline.table_geometry_skip_summary(True)
    assert local_only_skip is not None
    assert local_only_skip["skipped_reason"] == pipeline.GEOMETRY_SKIP_LOCAL_ONLY

    # 保密开关优先：总开关也关着时报的是「不许出网」，不是「部署关了几何」
    assert pipeline.table_geometry_skip_summary(False) == local_only_skip

    monkeypatch.setenv(LOCAL_ONLY_ENV, "0")
    assert pipeline.table_geometry_skip_summary(True) is None
    disabled_skip = pipeline.table_geometry_skip_summary(False)
    assert disabled_skip is not None
    assert disabled_skip["skipped_reason"] == pipeline.GEOMETRY_SKIP_DISABLED
