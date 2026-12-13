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

## 「不出网」不等于「不许用本地产物」

``LOCAL_ONLY`` 的承诺是本次处理不下发任何云端请求；读 job 目录里已经落盘的
``table_geometry.json`` 是零网络的。把两者混为一谈时，同一份卷宗在保密模式下反而比
正常模式更差（整表框）。所以「确认分段 → 重建」这条路在有未过期产物时必须复用它，
且 ``skipped_reason`` 要与「真的没有几何」（``local_only`` / ``disabled``）相区别。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from apps.pdf_splitting.services.split import pipeline, table_geometry_pass, table_geometry_switches
from apps.pdf_splitting.services.split.service import GEOMETRY_SKIP_LOCAL_CACHE, PdfSplitService
from apps.pdf_splitting.services.storage import PdfSplitStorage

LOCAL_ONLY_ENV = "PDF_SPLIT_LAYOUT_LOCAL_ONLY"


def _storage(tmp_path: Path) -> MagicMock:
    """只带两个阶段产物路径的 storage 替身（与 ``test_two_stage_stage_io`` 同形）。

    不复用真 ``PdfSplitStorage``：它的路径落在 ``settings.MEDIA_ROOT`` 下，用例会互相看到
    彼此写的产物；这份测试要钉的恰恰是「磁盘上有没有那份产物」。
    """
    storage = MagicMock()
    storage.pages_json_path = tmp_path / "pages.json"
    storage.table_geometry_json_path = tmp_path / "table_geometry.json"
    return storage


def _seed_geometry_artifact(storage: MagicMock, *, pages_mtime: float, artifact_mtime: float) -> dict[str, Any]:
    """写一份**能被定位层解析**的几何产物，并用 utime 钉死两者的新旧关系。

    时间戳显式指定而不是靠写入顺序：两次写落在同一秒时 ``table_geometry_is_stale`` 的
    ``<`` 会判「未过期」，用例就成了靠运气过的。
    """
    artifact: dict[str, Any] = {
        "engine": "pp_structure_v3",
        "generated_at": "2026-12-01T00:00:00+00:00",
        "summary": {"mode": "batch", "pages_total": 1, "pages_measured": 1, "tables_total": 1, "cells_total": 1},
        "pages": {
            "10": {
                "tables": {
                    "0": {
                        "rows": 1,
                        "cols": 1,
                        "cells": [
                            {
                                "text": "甲",
                                "row": 0,
                                "col": 0,
                                "row_span": 1,
                                "col_span": 1,
                                "rect": {"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4},
                            }
                        ],
                    }
                },
                "skipped": {},
            }
        },
    }
    storage.pages_json_path.write_text("[]", encoding="utf-8")
    storage.table_geometry_json_path.write_text(json.dumps(artifact, ensure_ascii=False), encoding="utf-8")
    os.utime(storage.pages_json_path, (pages_mtime, pages_mtime))
    os.utime(storage.table_geometry_json_path, (artifact_mtime, artifact_mtime))
    return artifact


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
    # 这条用例只走「本地产物不存在」分支：job 只需 .id，storage 只被探一次文件是否存在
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


def test_确认分段重建入口_LOCAL_ONLY_时复用本地未过期产物(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """有本地产物就必须用：读磁盘零网络，丢了它律师端反而退回整表框。

    ``_forbid_geometry_engine`` 同时在场：复用走的是文件读取，一旦有人把它接成「顺手重量
    一次」，桩会立刻打红。
    """
    _force_local_only(monkeypatch)
    _forbid_geometry_engine(monkeypatch)
    storage = _storage(tmp_path)
    seeded = _seed_geometry_artifact(storage, pages_mtime=1_000_000, artifact_mtime=2_000_000)
    job = SimpleNamespace(id=uuid4())

    artifact, geometry, summary = PdfSplitService()._ensure_table_geometry(
        job=job,  # type: ignore[arg-type]
        storage=storage,
        pages=[],
        bbox_backend="mineru",
    )

    assert artifact == seeded, "复用应当原样交回落盘那一份（落盘仍由 _persist_analysis 按顺序重写）"
    assert set(geometry) == {10}, "产物解析出的定位映射必须真的能喂给 build_segments_markdown"
    assert summary["skipped_reason"] == GEOMETRY_SKIP_LOCAL_CACHE
    assert summary["skipped_reason"] != pipeline.GEOMETRY_SKIP_LOCAL_ONLY
    # pass 确实没跑（也没出网）：enabled 仍是 False，但计数来自产物，前端不是零值区块
    assert summary["enabled"] is False
    assert summary["mode"] == "batch"
    assert summary["pages_measured"] == 1


def test_确认分段重建入口_LOCAL_ONLY_时过期产物不复用(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """产物早于 pages.json = 重跑过取字，块下标已换：旧坐标会画到别的块上。"""
    _force_local_only(monkeypatch)
    _forbid_geometry_engine(monkeypatch)
    storage = _storage(tmp_path)
    _seed_geometry_artifact(storage, pages_mtime=2_000_000, artifact_mtime=1_000_000)
    job = SimpleNamespace(id=uuid4())

    artifact, geometry, summary = PdfSplitService()._ensure_table_geometry(
        job=job,  # type: ignore[arg-type]
        storage=storage,
        pages=[],
        bbox_backend="mineru",
    )

    assert artifact == {}
    assert geometry == {}
    assert summary["skipped_reason"] == pipeline.GEOMETRY_SKIP_LOCAL_ONLY


def test_确认分段重建入口_总开关关闭时不从缓存捞产物(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """``PDF_SPLIT_TABLE_GEOMETRY_ENABLED=0`` 是回滚开关：缓存命中也不能把它救活。"""
    monkeypatch.setattr(table_geometry_switches, "switches", lambda: (False, False))
    monkeypatch.setattr(pipeline, "_local_layout_only", lambda: False)
    _forbid_geometry_engine(monkeypatch)
    storage = _storage(tmp_path)
    _seed_geometry_artifact(storage, pages_mtime=1_000_000, artifact_mtime=2_000_000)
    job = SimpleNamespace(id=uuid4())

    artifact, geometry, summary = PdfSplitService()._ensure_table_geometry(
        job=job,  # type: ignore[arg-type]
        storage=storage,
        pages=[],
        bbox_backend="mineru",
    )

    assert artifact == {}
    assert geometry == {}
    assert summary["skipped_reason"] == pipeline.GEOMETRY_SKIP_DISABLED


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
