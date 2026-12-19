"""PDF 流水线的并发闸与并发度配置（渲染 / 云端批共用一把闸）。

## 为什么需要这把闸

渲染（PyMuPDF 出像素图）与云端 OCR（上传整批 PDF、长轮询）是这条流水线上最吃
内存与出网连接的两件事，而一个任务里它们会**叠着**跑：逐页 OCR 线程池（fast 档
默认最多 6 个线程）、云端分批线程池（默认 5）、分段线程池（默认 4）各开各的池，
峰值并发是三者相加。16 GB 机器上这不是"更快"，是换页。

所以这里给进程内所有"渲染 / 上云"的 worker 一把**共用**的 ``BoundedSemaphore``：
拿到 slot 才能干活，拿不到就在池线程里排队等。上限由
``PDF_SPLIT_GLOBAL_CONCURRENCY``（默认 6）控制。

## 跨进程边界（必须知道，否则会误判"设了 6 就是全局 6"）

django-q 的 Q worker 是**独立进程**，本模块的信号量只在单进程内生效：N 个 Q
worker 时总并发上限是 ``N × PDF_SPLIT_GLOBAL_CONCURRENCY``。要做跨进程的全局
硬上限，只有两条路——降 Q worker 数（部署参数），或把计数搬进 Redis（分布式
信号量 / 令牌桶）。本切片只做进程内闸，**跨进程不做实现**。

## 并发度也从这里读

``PDF_SPLIT_OCR_WORKERS_CAP``（默认 4）与 ``PDF_SPLIT_SEGMENT_CONCURRENCY``
（默认 4）分别是逐页 OCR 线程数与分段批并发的部署级夹取 / 覆盖值。放在同一模块，
是为了让"这条流水线现在能开多少并发"只有一个查得到的地方；云端分批的
``PDF_SPLIT_CLOUD_BATCH_*`` 仍在 ``cloud_batch`` 本地（那里已有，不动）。
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager

logger = logging.getLogger("apps.pdf_splitting")

#: 单进程内同时"渲染 / 上云"的趟数上限。默认 6：与 fast 档线程数同量级，
#: 既能把 164 页卷宗的墙钟压住，又不至于把内存与网关并发打满。
DEFAULT_GLOBAL_CONCURRENCY = 6

#: 逐页 OCR 线程数的部署级上限（夹在档位默认值之上，只降不升）。
DEFAULT_OCR_WORKERS_CAP = 4

#: 分段批并发默认值（``PDF_SPLIT_SEGMENT_CONCURRENCY`` 覆盖，原
#: ``segment_batch.DEFAULT_SEGMENT_CONCURRENCY`` 的 4）。
#:
#: 取 4：LLM 服务通常能承受少量并发，7 批 / 4 并发 ≈ 2 轮；再高更易被对端限流。
#: 必须并行是因为 7 批串行时每批 80s 左右，累计 560s+、再加重试就顶到
#: Django-Q 的 600s worker 超时（实测 164 页任务分段阶段跑到 595s 被杀）。
DEFAULT_SEGMENT_CONCURRENCY = 4


def _env_positive_int(name: str, default: int) -> int:
    """读一个正整数环境变量；空 / 非法值退回默认（非法值告警，不静默吞成 1）。"""
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(1, int(raw))
    except ValueError:
        logger.warning("忽略非法环境变量 %s=%r，使用默认 %d", name, raw, default)
        return default


def global_concurrency() -> int:
    """进程内并发闸的上限（``PDF_SPLIT_GLOBAL_CONCURRENCY``，默认 6）。"""
    return _env_positive_int("PDF_SPLIT_GLOBAL_CONCURRENCY", DEFAULT_GLOBAL_CONCURRENCY)


def ocr_workers_cap() -> int:
    """逐页 OCR 线程数上限（``PDF_SPLIT_OCR_WORKERS_CAP``，默认 4）。"""
    return _env_positive_int("PDF_SPLIT_OCR_WORKERS_CAP", DEFAULT_OCR_WORKERS_CAP)


def segment_concurrency() -> int:
    """分段批并发（``PDF_SPLIT_SEGMENT_CONCURRENCY``，默认 4）。"""
    return _env_positive_int("PDF_SPLIT_SEGMENT_CONCURRENCY", DEFAULT_SEGMENT_CONCURRENCY)


class ConcurrencyLimiter:
    """有界信号量：最多 ``limit`` 个持有者同时处于 ``slot()`` 内。

    阻塞式获取（不设超时）：等 slot 的线程是池线程，排队的代价只是墙钟变长；
    超时放弃则会把"排队"变成"这一页没做"，反而是数据缺失。
    """

    def __init__(self, limit: int) -> None:
        self.limit = max(1, int(limit))
        self._semaphore = threading.BoundedSemaphore(self.limit)

    @contextmanager
    def slot(self) -> Iterator[None]:
        self._semaphore.acquire()
        try:
            yield
        finally:
            self._semaphore.release()


_global_lock = threading.Lock()
_global_limiter: ConcurrencyLimiter | None = None


def global_limiter() -> ConcurrencyLimiter:
    """进程级单例：渲染与上云的各线程池共用同一把闸。

    首次调用时才建（不是 import 时），这样配置在进程启动后才注入也生效。
    """
    global _global_limiter
    if _global_limiter is None:
        with _global_lock:
            if _global_limiter is None:
                _global_limiter = ConcurrencyLimiter(global_concurrency())
    return _global_limiter


__all__ = [
    "DEFAULT_GLOBAL_CONCURRENCY",
    "DEFAULT_OCR_WORKERS_CAP",
    "DEFAULT_SEGMENT_CONCURRENCY",
    "ConcurrencyLimiter",
    "global_concurrency",
    "global_limiter",
    "ocr_workers_cap",
    "segment_concurrency",
]
