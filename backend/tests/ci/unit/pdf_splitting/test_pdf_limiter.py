"""PDF 流水线并发闸（``split/limiter.py``）与并发度 env 的单测。

锁住四件事：

1. 参数都从 env 读，默认 6 / 4 / 4，非法值退回默认而不是静默变成 1；
2. ``ConcurrencyLimiter.slot()`` 真的把同时在跑的趟数压在上限内（不是"设了就算"）；
3. 进程级单例被多处共用（渲染 / 云端批 / 分段 / 双引擎同一把闸）；
4. ``resolve_runtime_profile`` 的线程数与 ``segment_batch`` 的池大小都吃 env 夹取。
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any

import pytest

from apps.pdf_splitting.services.split import limiter, segment_batch
from apps.pdf_splitting.services.split.split_models import SegmentDraft


class TestEnvDefaults:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [("", 6), ("2", 2), ("0", 1), ("abc", 6)],
    )
    def test_global_concurrency_env(self, monkeypatch: pytest.MonkeyPatch, raw: str, expected: int) -> None:
        monkeypatch.setenv("PDF_SPLIT_GLOBAL_CONCURRENCY", raw)
        assert limiter.global_concurrency() == expected

    def test_global_concurrency_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("PDF_SPLIT_GLOBAL_CONCURRENCY", raising=False)
        assert limiter.global_concurrency() == 6

    def test_ocr_workers_cap_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("PDF_SPLIT_OCR_WORKERS_CAP", raising=False)
        assert limiter.ocr_workers_cap() == 4
        monkeypatch.setenv("PDF_SPLIT_OCR_WORKERS_CAP", "2")
        assert limiter.ocr_workers_cap() == 2

    def test_segment_concurrency_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("PDF_SPLIT_SEGMENT_CONCURRENCY", raising=False)
        assert limiter.segment_concurrency() == 4
        monkeypatch.setenv("PDF_SPLIT_SEGMENT_CONCURRENCY", "1")
        assert limiter.segment_concurrency() == 1


class TestConcurrencyLimiter:
    def test_slot_caps_concurrent_holders(self) -> None:
        """上限 2 + 6 个线程抢：同时在 slot 内的不得超 2，也不该退化成串行。"""
        gate = limiter.ConcurrencyLimiter(2)
        lock = threading.Lock()
        active = 0
        peak = 0
        two_inside = threading.Event()
        release = threading.Event()

        def work() -> None:
            nonlocal active, peak
            with gate.slot():
                with lock:
                    active += 1
                    peak = max(peak, active)
                    if active == 2:
                        two_inside.set()
                release.wait(timeout=5)
                with lock:
                    active -= 1

        threads = [threading.Thread(target=work) for _ in range(6)]
        for thread in threads:
            thread.start()
        assert two_inside.wait(timeout=5)
        # 留一点时间给"越界"的线程：闸若失效，它们会立刻把 active 顶到 >2。
        time.sleep(0.2)
        with lock:
            assert active == 2
        release.set()
        for thread in threads:
            thread.join(timeout=5)
        assert all(not thread.is_alive() for thread in threads)
        with lock:
            assert active == 0
            assert peak == 2  # 上限 2 + 6 线程：只能到 2，不能退化成串行也不能超

    def test_slot_releases_on_exception(self) -> None:
        """worker 里抛异常也必须还 slot，否则后续整条流水线会永久卡死。"""
        gate = limiter.ConcurrencyLimiter(1)

        def _worker_raises() -> None:
            with gate.slot():
                raise RuntimeError("boom")

        with pytest.raises(RuntimeError, match="boom"):
            _worker_raises()
        # 异常那轮已归还 slot：再取一次能拿到、且能正常退出（不死锁）。
        with gate.slot():
            pass

    def test_global_limiter_is_shared_singleton(self) -> None:
        assert limiter.global_limiter() is limiter.global_limiter()
        assert limiter.global_limiter().limit >= 1


class TestRuntimeProfileWorkersCap:
    def test_cap_clamps_every_profile(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.pdf_splitting.services.split.ocr_handler import OCRHandler

        monkeypatch.setenv("PDF_SPLIT_OCR_WORKERS_CAP", "1")
        handler = OCRHandler()
        for key in ("fast", "balanced", "accurate"):
            assert handler.resolve_runtime_profile(key).workers == 1

    def test_default_cap_keeps_fast_below_six(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.pdf_splitting.services.split.ocr_handler import OCRHandler

        monkeypatch.delenv("PDF_SPLIT_OCR_WORKERS_CAP", raising=False)
        handler = OCRHandler()
        fast = handler.resolve_runtime_profile("fast")
        # 档位默认 min(6, cpu)：6 核以上机器上就是 6，被默认上限 4 夹下来。
        assert fast.workers == min(6, max(1, os.cpu_count() or 1), 4)
        assert fast.workers <= 4
        assert handler.resolve_runtime_profile("balanced").workers <= 3
        assert handler.resolve_runtime_profile("accurate").workers <= 2


class _FakePage:
    def __init__(self, page_no: int) -> None:
        self.page_no = page_no
        self.text = ""


class _OwnRangeDetector:
    """按分批契约产出的桩：只为「负责区间」产出一段（够 merge 过关）。"""

    def detect(self, pages: list[Any], *, template_key: str, context_pages: int = 0) -> list[Any]:
        return [
            SegmentDraft(
                order=0,
                page_start=context_pages + 1,
                page_end=len(pages),
                segment_type="loan_contract",
                filename="借款合同.pdf",
                confidence=0.9,
                source_method="llm",
                review_flag="normal",
            )
        ]


class TestSegmentBatchConcurrency:
    def test_pool_size_comes_from_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """分段池的 workers 必须读 ``PDF_SPLIT_SEGMENT_CONCURRENCY``（不再是硬编码 4）。"""
        monkeypatch.setenv("PDF_SPLIT_SEGMENT_CONCURRENCY", "1")
        seen: list[int | None] = []
        real_pool = segment_batch.ThreadPoolExecutor

        def recording_pool(*args: Any, **kwargs: Any) -> Any:
            seen.append(kwargs.get("max_workers"))
            return real_pool(*args, **kwargs)

        monkeypatch.setattr(segment_batch, "ThreadPoolExecutor", recording_pool)

        segment_batch.detect_in_batches(
            pages=[_FakePage(no) for no in range(1, 61)],
            template_key="t",
            detector=_OwnRangeDetector(),
            size=25,
            overlap=5,
        )

        assert seen == [1]
