"""文档解析管线本地基准（PyMuPDF 文本层 / 光栅化 / Vision OCR / Docling 版面 / RapidOCR）。

两种模式：
- ``fixtures``：对 ``docs/analysis/macos-perf-2026-12-16/golden/fixtures/`` 的合成夹具分段计时；
- ``real``：只读本地两份真实卷宗样本（37 页 / 164 页），只跑文本层直取与抽样页光栅化/OCR，
  **不跑**整个拆分 job，不写任何样本文件。

硬约束：
- 全程设置 ``PDF_SPLIT_LAYOUT_LOCAL_ONLY=1``，零云端调用；
- Django 环境固定 ``DB_NAME=perf_fachuan`` @ ``127.0.0.1:18084``，绝不连接 ``fachuan_dev``；
- 可选依赖（Docling / PyObjC Vision / RapidOCR）缺失或降级时该阶段记 ``skipped`` 并继续，
  退出码仍为 0；
- 每阶段输出 p50/p95（ms/页）、pages/min、Peak RSS（``resource.getrusage(RUSAGE_SELF).ru_maxrss``，
  macOS 单位为字节，换算成 MB）与样本/页数/sha256，JSON 落
  ``docs/analysis/macos-perf-2026-12-16/results/docs-<label>.json``，stdout 汇总 ≤20 行。
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import logging
import math
import os
import platform
import resource
import statistics
import sys
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
_BACKEND_DIR = _REPO_ROOT / "backend"
_ANALYSIS_DIR = _REPO_ROOT / "docs" / "analysis" / "macos-perf-2026-12-16"
_FIXTURES_DIR = _ANALYSIS_DIR / "golden" / "fixtures"
_RESULTS_DIR = _ANALYSIS_DIR / "results"

#: 本地真实卷宗样本（只读；不含真实主体信息的用法仅限于本地计时）
_REAL_SAMPLES: tuple[tuple[str, Path], ...] = (
    (
        "real_37p",
        _BACKEND_DIR
        / "apiSystem/media/pdf_splitting/jobs/03da3d21-8409-423d-8b39-683b808f0553/source/original.pdf",
    ),
    (
        "real_164p",
        _BACKEND_DIR
        / "apiSystem/media/pdf_splitting/jobs/f93635cb-cd90-49af-a0e3-a9ebee04396a/source/original.pdf",
    ),
)

_DEFAULT_DPI = 200
_BASE_STAGE_FAILURES: tuple[type[BaseException], ...] = (
    ImportError,
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    IndexError,
)
_DJANGO_STATE: dict[str, Any] = {"attempted": False, "ready": False, "error": None}


def _stage_failures() -> tuple[type[BaseException], ...]:
    """阶段可优雅跳过的异常面（具体类型元组，不用宽 except Exception）。"""
    bases: list[type[BaseException]] = list(_BASE_STAGE_FAILURES)
    try:
        from django.core.exceptions import ImproperlyConfigured
    except (ImportError, AttributeError):
        return tuple(bases)
    bases.append(ImproperlyConfigured)
    return tuple(bases)


def _configure_backend_env() -> None:
    """固定后端基准环境变量与 import 路径（强制指向 perf_fachuan，不碰 fachuan_dev）。"""
    os.environ["DJANGO_SETTINGS_MODULE"] = "apiSystem.settings"
    os.environ["DJANGO_DEBUG"] = "true"
    os.environ["DB_NAME"] = "perf_fachuan"
    os.environ["DB_PORT"] = "18084"
    os.environ["DB_HOST"] = "127.0.0.1"
    os.environ["DB_USER"] = "postgres"
    os.environ["SMOKE_ADMIN_PASSWORD"] = "x"
    os.environ["PDF_SPLIT_LAYOUT_LOCAL_ONLY"] = "1"
    for path in (_BACKEND_DIR, _BACKEND_DIR / "apiSystem"):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))


def _setup_django() -> dict[str, Any]:
    """初始化 Django（供 apps.* 导入）；输出静默，失败不抛给调用方。"""
    if _DJANGO_STATE["attempted"]:
        return _DJANGO_STATE
    _DJANGO_STATE["attempted"] = True
    _configure_backend_env()
    sys.argv = ["bench", "test"]
    logging.disable(logging.INFO)
    captured = io.StringIO()
    try:
        with contextlib.redirect_stdout(captured), contextlib.redirect_stderr(captured):
            import django

            django.setup()
        _DJANGO_STATE["ready"] = True
    except _stage_failures() as exc:
        _DJANGO_STATE["error"] = f"{type(exc).__name__}: {exc}"
        _DJANGO_STATE["log_tail"] = captured.getvalue()[-400:]
    return _DJANGO_STATE


def _relative(path: Path) -> str:
    """尽量返回相对仓库根的路径字符串。"""
    try:
        return str(path.resolve().relative_to(_REPO_ROOT))
    except ValueError:
        return str(path)


def _sha256_file(path: Path) -> str:
    """计算单个文件 sha256。"""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_many(paths: list[Path]) -> str:
    """多文件样本的组合 sha256（按文件名+各自 sha256 排序拼接）。"""
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(f"{path.name}:{_sha256_file(path)}\n".encode())
    return digest.hexdigest()


def _peak_rss_mb() -> float:
    """当前进程 Peak RSS（MB）；macOS 的 ru_maxrss 单位是字节，Linux 是 KB。"""
    raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    divisor = 1024 * 1024 if sys.platform == "darwin" else 1024
    return round(raw / divisor, 1)


def _p95(values: list[float]) -> float:
    """最近秩 p95（小样本下与 max 同口径）。"""
    ordered = sorted(values)
    index = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return ordered[index]


def _truncate(text: str, limit: int) -> str:
    """截断单行摘要文本。"""
    single_line = " ".join(text.split())
    if len(single_line) <= limit:
        return single_line
    return single_line[: limit - 1] + "…"


def _sample_page_indexes(total_pages: int, wanted: int) -> list[int]:
    """在总页数内确定性均匀抽样 wanted 个 0-based 页号。"""
    if total_pages <= 0 or wanted <= 0:
        return []
    count = min(total_pages, wanted)
    return [(index * total_pages) // count for index in range(count)]


def _timed_rounds(
    rounds: int,
    worker: Callable[[], tuple[int, dict[str, Any]]],
) -> tuple[list[float], dict[str, Any]]:
    """跑 rounds 轮并折算每页毫秒；worker 返回（页数, 明细）。"""
    values: list[float] = []
    detail: dict[str, Any] = {}
    for _ in range(max(rounds, 1)):
        started = time.perf_counter()
        page_count, detail = worker()
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        values.append(round(elapsed_ms / max(page_count, 1), 3))
    return values, detail


def _stage_result(
    stage: str,
    *,
    sample: str,
    sha256: str,
    values: list[float],
    detail: dict[str, Any],
    note: str = "",
) -> dict[str, Any]:
    """构造 ok 阶段记录（p50/p95、pages/min、Peak RSS）。"""
    p50 = statistics.median(values)
    p95 = _p95(values)
    result: dict[str, Any] = {
        "stage": stage,
        "status": "ok",
        "sample": sample,
        "sha256": sha256,
        "pages": detail.get("pages"),
        "rounds": len(values),
        "rounds_ms_per_page": values,
        "p50_ms_per_page": round(p50, 3),
        "p95_ms_per_page": round(p95, 3),
        "pages_per_min": round(60000.0 / p50, 1) if p50 > 0 else None,
        "peak_rss_mb": _peak_rss_mb(),
        "detail": detail,
    }
    if note:
        result["note"] = note
    return result


def _record_skipped(stage: str, reason: str, *, sample: str = "", sha256: str = "") -> dict[str, Any]:
    """构造 skipped 阶段记录（缺依赖 / 样本无文本层 / 降级等）。"""
    return {
        "stage": stage,
        "status": "skipped",
        "reason": reason,
        "sample": sample,
        "sha256": sha256,
        "peak_rss_mb": _peak_rss_mb(),
    }


def _guarded(
    stage: str,
    *,
    sample: str,
    sha256: str,
    builder: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    """执行阶段构造器；可预期失败统一落 skipped，保证脚本不报错退出。"""
    try:
        return builder()
    except _stage_failures() as exc:
        return _record_skipped(stage, f"{type(exc).__name__}: {exc}", sample=sample, sha256=sha256)


# ---------------------------------------------------------------------------
# fixtures 模式阶段
# ---------------------------------------------------------------------------


def _fixture_path(relative: str) -> Path:
    """取夹具路径；不存在时抛 FileNotFoundError 交由 _guarded 记 skipped。"""
    path = _FIXTURES_DIR / relative
    if not path.exists():
        raise FileNotFoundError(f"夹具不存在（先运行 scripts/perf/make_fixtures.py）: {_relative(path)}")
    return path


def _rotated_pngs() -> list[Path]:
    """旋转夹具 PNG 列表（按文件名排序）。"""
    directory = _FIXTURES_DIR / "rotated"
    paths = sorted(directory.glob("*.png")) if directory.is_dir() else []
    if not paths:
        raise FileNotFoundError(f"旋转夹具缺失（先运行 scripts/perf/make_fixtures.py）: {_relative(directory)}")
    return paths


def _build_fixture_text_stage(pages: int, rounds: int) -> dict[str, Any]:
    """PyMuPDF 打开 + 文本层直取 text.pdf。"""
    path = _fixture_path("text.pdf")
    digest = _sha256_file(path)

    def worker() -> tuple[int, dict[str, Any]]:
        import pymupdf

        with pymupdf.open(path) as doc:
            total = doc.page_count
            count = min(pages, total)
            chars = 0
            for index in range(count):
                chars += len(doc.load_page(index).get_text("text").strip())
        return count, {"pages": count, "doc_pages": total, "chars": chars, "method": "pymupdf.get_text"}

    values, detail = _timed_rounds(rounds, worker)
    return _stage_result(
        "pymupdf_text_layer",
        sample=_relative(path),
        sha256=digest,
        values=values,
        detail=detail,
    )


def _build_fixture_raster_stage(pages: int, rounds: int) -> dict[str, Any]:
    """scanned.pdf 200dpi 光栅化（含打开）。"""
    path = _fixture_path("scanned.pdf")
    digest = _sha256_file(path)

    def worker() -> tuple[int, dict[str, Any]]:
        import pymupdf

        with pymupdf.open(path) as doc:
            total = doc.page_count
            count = min(pages, total)
            pixels = 0
            with_text_pages = 0
            for index in range(count):
                page = doc.load_page(index)
                if page.get_text("text").strip():
                    with_text_pages += 1
                pixmap = page.get_pixmap(dpi=_DEFAULT_DPI)
                pixels += pixmap.width * pixmap.height
        return count, {
            "pages": count,
            "doc_pages": total,
            "dpi": _DEFAULT_DPI,
            "pixels": pixels,
            "pages_with_text_layer": with_text_pages,
        }

    values, detail = _timed_rounds(rounds, worker)
    return _stage_result(
        "scanned_rasterize_200dpi",
        sample=_relative(path),
        sha256=digest,
        values=values,
        detail=detail,
    )


def _build_fixture_vision_stage(pages: int, rounds: int) -> dict[str, Any]:
    """MacVisionOCREngine.recognize 对旋转合成图（含一次预热）。"""
    selected = _rotated_pngs()[:pages]
    if not selected:
        raise FileNotFoundError("旋转夹具 PNG 为空")
    digest = _sha256_many(selected)
    files = [{"path": _relative(path), "sha256": _sha256_file(path)} for path in selected]

    from apps.automation.services.ocr.mac_vision import MacVisionOCREngine, is_mac_vision_available

    if not is_mac_vision_available():
        raise RuntimeError("macOS Vision 不可用（非 Darwin 或 PyObjC Vision 缺失）")

    engine = MacVisionOCREngine()
    warmup_started = time.perf_counter()
    warmup_text = engine.recognize(str(selected[0]))
    warmup_ms = round((time.perf_counter() - warmup_started) * 1000.0, 1)

    def worker() -> tuple[int, dict[str, Any]]:
        chars = 0
        for image_path in selected:
            chars += len(engine.recognize(str(image_path)))
        return len(selected), {
            "pages": len(selected),
            "chars": chars,
            "warmup_ms": warmup_ms,
            "warmup_chars": len(warmup_text),
            "engine": "MacVisionOCREngine",
            "ocr_languages": ["zh-Hans", "en-US"],
            "files": files,
        }

    values, detail = _timed_rounds(rounds, worker)
    return _stage_result(
        "mac_vision_ocr",
        sample=f"{_relative(selected[0].parent)}/*.png[{len(selected)}]",
        sha256=digest,
        values=values,
        detail=detail,
        note="warmup_ms 为进程内首调（Vision 语言模型冷加载），不计入测量",
    )


def _build_fixture_docling_stage(rounds: int) -> dict[str, Any]:
    """Docling LayoutBackend（images_scale=2.0 + OcrMacOptions.lang=['zh-Hans','en-US'] + MPS）。"""
    path = _fixture_path("scanned.pdf")
    digest = _sha256_file(path)

    from apps.document_parsing.services.backends.layout_backend import LayoutBackend

    backend = LayoutBackend()

    def parse_once() -> dict[str, Any]:
        parsed = backend.parse_document(
            str(path),
            file_type="pdf",
            extract_tables=True,
            extract_images=False,
            return_markdown=False,
        )
        metadata = parsed.metadata or {}
        reason = metadata.get("layout_unavailable_reason")
        if reason:
            raise RuntimeError(f"LayoutBackend 降级本地解析: {reason}")
        layout = parsed.layout or {}
        page_count = int(metadata.get("page_count") or layout.get("page_count") or 0)
        return {
            "pages": page_count,
            "layout_backend": metadata.get("layout_backend"),
            "parse_method": parsed.parse_method,
            "blocks": len(parsed.blocks or []),
            "layout_pages": len(layout.get("pages") or []),
            "table_grids": len(metadata.get("table_grids") or []),
        }

    warmup_started = time.perf_counter()
    warmup_detail = parse_once()
    warmup_ms = round((time.perf_counter() - warmup_started) * 1000.0, 1)

    def worker() -> tuple[int, dict[str, Any]]:
        detail = parse_once()
        detail["warmup_ms"] = warmup_ms
        detail["warmup_pages"] = warmup_detail.get("pages")
        detail["images_scale"] = 2.0
        detail["ocr_lang"] = ["zh-Hans", "en-US"]
        detail["device"] = "MPS"
        return int(detail.get("pages") or 0), detail

    values, detail = _timed_rounds(rounds, worker)
    return _stage_result(
        "docling_layout",
        sample=_relative(path),
        sha256=digest,
        values=values,
        detail=detail,
        note="整本 parsed（扫描件 3 页）；warmup_ms 含 Docling 模型冷加载",
    )


def _build_fixture_rapidocr_stage(pages: int, rounds: int) -> dict[str, Any]:
    """OCRService 本地 RapidOCR 入口（PP-OCRv5 server）对旋转合成图。"""
    selected = _rotated_pngs()[:pages]
    if not selected:
        raise FileNotFoundError("旋转夹具 PNG 为空")
    digest = _sha256_many(selected)
    files = [{"path": _relative(path), "sha256": _sha256_file(path)} for path in selected]

    from apps.automation.services.ocr.ocr_service import OCRService

    service = OCRService(use_v5=True, provider="local")
    warmup_started = time.perf_counter()
    warmup_text = service.recognize_bytes_local(selected[0].read_bytes())
    warmup_ms = round((time.perf_counter() - warmup_started) * 1000.0, 1)

    def worker() -> tuple[int, dict[str, Any]]:
        chars = 0
        for image_path in selected:
            chars += len(service.recognize_bytes_local(image_path.read_bytes()))
        return len(selected), {
            "pages": len(selected),
            "chars": chars,
            "warmup_ms": warmup_ms,
            "warmup_chars": len(warmup_text),
            "engine": "OCRService.recognize_bytes_local (RapidOCR PP-OCRv5 server)",
            "files": files,
        }

    values, detail = _timed_rounds(rounds, worker)
    return _stage_result(
        "rapidocr_local",
        sample=f"{_relative(selected[0].parent)}/*.png[{len(selected)}]",
        sha256=digest,
        values=values,
        detail=detail,
        note="warmup_ms 含 RapidOCR 引擎构建",
    )


def run_fixtures(pages: int, rounds: int) -> list[dict[str, Any]]:
    """跑 fixtures 模式全部阶段。"""
    text_path = _FIXTURES_DIR / "text.pdf"
    scanned_path = _FIXTURES_DIR / "scanned.pdf"
    rotated_dir = _FIXTURES_DIR / "rotated"
    rotated_paths = sorted(rotated_dir.glob("*.png")) if rotated_dir.is_dir() else []
    return [
        _guarded(
            "pymupdf_text_layer",
            sample=_relative(text_path),
            sha256=_sha256_file(text_path) if text_path.exists() else "",
            builder=lambda: _build_fixture_text_stage(pages, rounds),
        ),
        _guarded(
            "scanned_rasterize_200dpi",
            sample=_relative(scanned_path),
            sha256=_sha256_file(scanned_path) if scanned_path.exists() else "",
            builder=lambda: _build_fixture_raster_stage(pages, rounds),
        ),
        _guarded(
            "mac_vision_ocr",
            sample=f"{_relative(rotated_dir)}/*.png",
            sha256=_sha256_many(rotated_paths) if rotated_paths else "",
            builder=lambda: _build_fixture_vision_stage(pages, rounds),
        ),
        _guarded(
            "docling_layout",
            sample=_relative(scanned_path),
            sha256=_sha256_file(scanned_path) if scanned_path.exists() else "",
            builder=lambda: _build_fixture_docling_stage(rounds),
        ),
        _guarded(
            "rapidocr_local",
            sample=f"{_relative(rotated_dir)}/*.png",
            sha256=_sha256_many(rotated_paths) if rotated_paths else "",
            builder=lambda: _build_fixture_rapidocr_stage(pages, rounds),
        ),
    ]


# ---------------------------------------------------------------------------
# real 模式阶段（只读真实样本）
# ---------------------------------------------------------------------------


def _pdf_page_count(path: Path) -> int:
    """只读打开 PDF 取页数。"""
    import pymupdf

    with pymupdf.open(path) as doc:
        return doc.page_count


def _build_real_text_stage(
    stage: str,
    path: Path,
    digest: str,
    rounds: int,
) -> dict[str, Any]:
    """真实样本文本层直取；无文本层的页跳过，整本无文本层则 skipped。"""

    def worker() -> tuple[int, dict[str, Any]]:
        import pymupdf

        with pymupdf.open(path) as doc:
            total = doc.page_count
            with_text = 0
            skipped_no_text = 0
            chars = 0
            for index in range(total):
                text = doc.load_page(index).get_text("text").strip()
                if text:
                    with_text += 1
                    chars += len(text)
                else:
                    skipped_no_text += 1
        if with_text == 0:
            raise RuntimeError("整本无文本层，跳过文本直取")
        return with_text, {
            "pages": with_text,
            "pages_total": total,
            "pages_skipped_no_text": skipped_no_text,
            "chars": chars,
            "method": "pymupdf.get_text",
        }

    values, detail = _timed_rounds(rounds, worker)
    return _stage_result(
        stage,
        sample=_relative(path),
        sha256=digest,
        values=values,
        detail=detail,
        note="ms/页按有文本层的页数折算；无文本层页跳过",
    )


def _build_real_raster_stage(
    stage: str,
    path: Path,
    digest: str,
    page_indexes: list[int],
    total_pages: int,
    rounds: int,
) -> dict[str, Any]:
    """真实样本抽样页 200dpi 光栅化（每轮只读打开一次）。"""

    def worker() -> tuple[int, dict[str, Any]]:
        import pymupdf

        with pymupdf.open(path) as doc:
            pixels = 0
            for index in page_indexes:
                pixmap = doc.load_page(index).get_pixmap(dpi=_DEFAULT_DPI)
                pixels += pixmap.width * pixmap.height
        return len(page_indexes), {
            "pages": len(page_indexes),
            "pages_total": total_pages,
            "sampled_pages_1based": [index + 1 for index in page_indexes],
            "dpi": _DEFAULT_DPI,
            "pixels": pixels,
        }

    values, detail = _timed_rounds(rounds, worker)
    return _stage_result(stage, sample=_relative(path), sha256=digest, values=values, detail=detail)


def _render_sampled_pngs(path: Path, page_indexes: list[int]) -> list[bytes]:
    """把抽样页渲染为 200dpi PNG 字节（供 OCR 阶段复用）。"""
    import pymupdf

    pngs: list[bytes] = []
    with pymupdf.open(path) as doc:
        for index in page_indexes:
            pixmap = doc.load_page(index).get_pixmap(dpi=_DEFAULT_DPI)
            pngs.append(pixmap.tobytes("png"))
    return pngs


def _build_real_vision_stage(
    stage: str,
    path: Path,
    digest: str,
    page_indexes: list[int],
    total_pages: int,
    rounds: int,
) -> dict[str, Any]:
    """真实样本抽样页 MacVisionOCREngine.recognize_bytes（本地、零云）。"""
    from apps.automation.services.ocr.mac_vision import MacVisionOCREngine, is_mac_vision_available

    if not is_mac_vision_available():
        raise RuntimeError("macOS Vision 不可用（非 Darwin 或 PyObjC Vision 缺失）")

    prep_started = time.perf_counter()
    pngs = _render_sampled_pngs(path, page_indexes)
    prep_ms = round((time.perf_counter() - prep_started) * 1000.0, 1)
    if not pngs:
        raise FileNotFoundError("抽样页为空")

    engine = MacVisionOCREngine()
    warmup_started = time.perf_counter()
    warmup_text = engine.recognize_bytes(pngs[0])
    warmup_ms = round((time.perf_counter() - warmup_started) * 1000.0, 1)

    def worker() -> tuple[int, dict[str, Any]]:
        chars = 0
        for png in pngs:
            chars += len(engine.recognize_bytes(png))
        return len(pngs), {
            "pages": len(pngs),
            "pages_total": total_pages,
            "sampled_pages_1based": [index + 1 for index in page_indexes],
            "dpi": _DEFAULT_DPI,
            "chars": chars,
            "prep_rasterize_ms": prep_ms,
            "warmup_ms": warmup_ms,
            "warmup_chars": len(warmup_text),
            "engine": "MacVisionOCREngine.recognize_bytes",
            "ocr_languages": ["zh-Hans", "en-US"],
        }

    values, detail = _timed_rounds(rounds, worker)
    return _stage_result(
        stage,
        sample=_relative(path),
        sha256=digest,
        values=values,
        detail=detail,
        note="抽样页 200dpi PNG；prep_rasterize_ms 为一次性渲染耗时，不计入测量",
    )


def _build_real_rapidocr_stage(
    stage: str,
    path: Path,
    digest: str,
    page_indexes: list[int],
    total_pages: int,
    rounds: int,
) -> dict[str, Any]:
    """真实样本抽样页本地 RapidOCR（OCRService.recognize_bytes_local，零云）。"""
    from apps.automation.services.ocr.ocr_service import OCRService

    prep_started = time.perf_counter()
    pngs = _render_sampled_pngs(path, page_indexes)
    prep_ms = round((time.perf_counter() - prep_started) * 1000.0, 1)
    if not pngs:
        raise FileNotFoundError("抽样页为空")

    service = OCRService(use_v5=True, provider="local")
    warmup_started = time.perf_counter()
    warmup_text = service.recognize_bytes_local(pngs[0])
    warmup_ms = round((time.perf_counter() - warmup_started) * 1000.0, 1)

    def worker() -> tuple[int, dict[str, Any]]:
        chars = 0
        for png in pngs:
            chars += len(service.recognize_bytes_local(png))
        return len(pngs), {
            "pages": len(pngs),
            "pages_total": total_pages,
            "sampled_pages_1based": [index + 1 for index in page_indexes],
            "dpi": _DEFAULT_DPI,
            "chars": chars,
            "prep_rasterize_ms": prep_ms,
            "warmup_ms": warmup_ms,
            "warmup_chars": len(warmup_text),
            "engine": "OCRService.recognize_bytes_local (RapidOCR PP-OCRv5 server)",
        }

    values, detail = _timed_rounds(rounds, worker)
    return _stage_result(
        stage,
        sample=_relative(path),
        sha256=digest,
        values=values,
        detail=detail,
        note="抽样页 200dpi PNG；prep_rasterize_ms 与 warmup_ms 不计入测量",
    )


def run_real(pages: int, rounds: int) -> list[dict[str, Any]]:
    """跑 real 模式：两份本地样本的只读文本层 + 抽样页光栅化/OCR。"""
    stages: list[dict[str, Any]] = []
    for sample_name, sample_path in _REAL_SAMPLES:
        if not sample_path.exists():
            stages.append(
                _record_skipped(
                    f"{sample_name}_pymupdf_text_layer",
                    f"样本不存在: {_relative(sample_path)}",
                    sample=_relative(sample_path),
                )
            )
            continue
        digest = _sha256_file(sample_path)
        total_pages = _pdf_page_count(sample_path)
        page_indexes = _sample_page_indexes(total_pages, pages)
        stages.append(
            _guarded(
                f"{sample_name}_pymupdf_text_layer",
                sample=_relative(sample_path),
                sha256=digest,
                builder=lambda p=sample_path, d=digest, n=sample_name: _build_real_text_stage(
                    f"{n}_pymupdf_text_layer", p, d, rounds
                ),
            )
        )
        stages.append(
            _guarded(
                f"{sample_name}_rasterize_200dpi",
                sample=_relative(sample_path),
                sha256=digest,
                builder=lambda p=sample_path, d=digest, idx=page_indexes, total=total_pages, n=sample_name: (
                    _build_real_raster_stage(f"{n}_rasterize_200dpi", p, d, idx, total, rounds)
                ),
            )
        )
        stages.append(
            _guarded(
                f"{sample_name}_mac_vision_ocr",
                sample=_relative(sample_path),
                sha256=digest,
                builder=lambda p=sample_path, d=digest, idx=page_indexes, total=total_pages, n=sample_name: (
                    _build_real_vision_stage(f"{n}_mac_vision_ocr", p, d, idx, total, rounds)
                ),
            )
        )
        stages.append(
            _guarded(
                f"{sample_name}_rapidocr_local",
                sample=_relative(sample_path),
                sha256=digest,
                builder=lambda p=sample_path, d=digest, idx=page_indexes, total=total_pages, n=sample_name: (
                    _build_real_rapidocr_stage(f"{n}_rapidocr_local", p, d, idx, total, rounds)
                ),
            )
        )
    return stages


# ---------------------------------------------------------------------------
# 入口与汇总输出
# ---------------------------------------------------------------------------


def _print_summary(report: dict[str, Any], output_path: Path) -> None:
    """stdout 汇总（≤20 行）。"""
    print(
        f"[docs] mode={report['mode']} label={report['label']} "
        f"rounds={report['rounds']} pages_arg={report['pages_arg']}"
    )
    for stage in report["stages"]:
        name = stage["stage"]
        if stage["status"] == "ok":
            print(
                f"  {name:<40} ok      p50={stage['p50_ms_per_page']:>10.3f} ms/page  "
                f"p95={stage['p95_ms_per_page']:>10.3f}  pages/min={stage['pages_per_min']:>10.1f}  "
                f"rss={stage['peak_rss_mb']:>7.1f}MB  pages={stage['pages']}"
            )
        else:
            reason = _truncate(stage.get("reason", ""), 110)
            print(f"  {name:<40} {stage['status']:<7} reason={reason}")
    print(f"[json] {_relative(output_path)}")


def build_parser() -> argparse.ArgumentParser:
    """命令行参数。"""
    parser = argparse.ArgumentParser(description="文档解析管线本地基准（PyMuPDF / Vision / Docling / RapidOCR）")
    parser.add_argument("--mode", choices=("fixtures", "real", "all"), default="fixtures")
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--pages", type=int, default=5)
    parser.add_argument("--label", default="baseline")
    return parser


def main(argv: list[str] | None = None) -> int:
    """入口：解析参数 → 跑阶段 → 写 results/docs-<label>.json → 打印摘要。"""
    args = build_parser().parse_args(argv)
    pages = max(1, args.pages)
    rounds = max(1, args.rounds)

    django_state = _setup_django()
    stages: list[dict[str, Any]] = []
    if args.mode in ("fixtures", "all"):
        stages.extend(run_fixtures(pages, rounds))
    if args.mode in ("real", "all"):
        stages.extend(run_real(pages, rounds))

    output_path = _RESULTS_DIR / f"docs-{args.label}.json"
    report: dict[str, Any] = {
        "schema": 1,
        "suite": "docs",
        "label": args.label,
        "mode": args.mode,
        "rounds": rounds,
        "pages_arg": pages,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "mac_ver": platform.mac_ver()[0],
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "safety": {
            "PDF_SPLIT_LAYOUT_LOCAL_ONLY": os.environ.get("PDF_SPLIT_LAYOUT_LOCAL_ONLY"),
            "DB_NAME": os.environ.get("DB_NAME"),
            "DB_PORT": os.environ.get("DB_PORT"),
            "DB_HOST": os.environ.get("DB_HOST"),
            "cloud_calls": "none",
        },
        "django_bootstrap": {
            "ready": bool(django_state.get("ready")),
            "error": django_state.get("error"),
        },
        "fixtures_dir": _relative(_FIXTURES_DIR),
        "stages": stages,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _print_summary(report, output_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
