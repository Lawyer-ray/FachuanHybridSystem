"""OCR 进程池原型（``apps.automation.services.ocr_process_pool``）单元测试。

覆盖四件事：①配置解析/内存预算折算；②批内逐字节去重回填；③失败/取消/超时的回退语义；
④跨进程槽位限流（fail-open、超时、租约释放）。真 Redis 与真 spawn 进程不在这层测：
真 Redis 走 ``FACHUAN_TEST_REDIS_URL`` 守卫，真进程池走 ``bench_ocr_pool`` management command。
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future
from pathlib import Path

import pytest

from apps.automation.services.ocr_process_pool import (
    DEFAULT_INTRA_THREADS,
    ENGINE_RSS_MB_V5_SERVER,
    ENGINE_RSS_MB_V6_SMALL,
    EngineSpec,
    GlobalSlotSpec,
    OcrPageTask,
    OcrPoolConfig,
    OcrProcessPool,
    OcrSlotTimeout,
    RedisSlotLimiter,
    batch_deadline_seconds,
    dedupe_page_tasks,
    resolve_pool_config,
    workers_within_budget,
)

_BACKEND_DIR = Path(__file__).resolve().parents[4]


# ---------------------------------------------------------------------------
# 测试替身：同步执行器（不 spawn）、记录型 fallback、假 Redis 客户端
# ---------------------------------------------------------------------------


class _InlineExecutor:
    """把 ``submit`` 当场跑完的执行器：验证父进程编排，不起子进程、不 import rapidocr。"""

    def __init__(
        self,
        *,
        fail_pages: Sequence[int] = (),
        submit_error: str | None = None,
        on_page: Callable[[OcrPageTask], None] | None = None,
        hang: bool = False,
    ) -> None:
        self.fail_pages = set(fail_pages)
        self.submit_error = submit_error
        self.on_page = on_page
        self.hang = hang
        self.submitted: list[int] = []
        self.shutdown_calls: list[tuple[bool, bool]] = []

    def submit(self, fn: Callable[[OcrPageTask], tuple[int, str]], task: OcrPageTask) -> Future[tuple[int, str]]:
        if self.submit_error is not None:
            raise RuntimeError(self.submit_error)
        self.submitted.append(task.page_no)
        if self.on_page is not None:
            self.on_page(task)
        future: Future[tuple[int, str]] = Future()
        if self.hang:
            return future  # 永不完成：模拟卡死的子进程
        if task.page_no in self.fail_pages:
            future.set_exception(RuntimeError(f"worker crashed on page {task.page_no}"))
        else:
            future.set_result((task.page_no, f"pool:{task.page_no}"))
        return future

    def shutdown(self, wait: bool = True, cancel_futures: bool = False) -> None:
        self.shutdown_calls.append((wait, cancel_futures))


class _FallbackSpy:
    """进程内兜底路径的替身：记录被要了哪些页，按页号返回 ``fb:<page_no>``。"""

    def __init__(self, *, missing: Sequence[int] = (), raise_error: bool = False) -> None:
        self.missing = set(missing)
        self.raise_error = raise_error
        self.calls: list[list[int]] = []

    def __call__(self, tasks: Sequence[OcrPageTask]) -> Mapping[int, str]:
        self.calls.append([task.page_no for task in tasks])
        if self.raise_error:
            raise RuntimeError("fallback boom")
        return {task.page_no: f"fb:{task.page_no}" for task in tasks if task.page_no not in self.missing}


class _FakeRedis:
    """只实现 ``eval`` 的假客户端：按队列返回脚本结果并记录每次调用。"""

    def __init__(self, grant_results: Sequence[int] | None = None, *, error: Exception | None = None) -> None:
        self._results = list(grant_results or [])
        self._error = error
        self.calls: list[tuple[tuple[object, ...], ...]] = []

    def eval(self, script: str, numkeys: int, *args: object) -> int:
        self.calls.append((script, numkeys, *args))
        if self._error is not None:
            raise self._error
        if not self._results:
            return 0
        return int(self._results.pop(0))


def _config(**overrides: object) -> OcrPoolConfig:
    defaults: dict[str, object] = {
        "workers": 2,
        "engine": EngineSpec(),
        "min_pages": 2,
        "page_timeout_seconds": 10.0,
    }
    defaults.update(overrides)
    return OcrPoolConfig(**defaults)  # type: ignore[arg-type]


def _pool(config: OcrPoolConfig, executor: _InlineExecutor) -> OcrProcessPool:
    return OcrProcessPool(config, executor_factory=lambda _cfg: executor)


# ---------------------------------------------------------------------------
# ① 配置解析与内存预算
# ---------------------------------------------------------------------------


def test_pool_disabled_when_env_missing() -> None:
    assert resolve_pool_config({}) is None
    assert resolve_pool_config({"FACHUAN_OCR_POOL_WORKERS": "0"}) is None


def test_workers_within_budget_clamps_by_memory() -> None:
    # 3 个 v6 small 进程 = 2280MB；预算 3040MB → 只容得下 4 个 → 请求 8 被夹到 4
    assert workers_within_budget(8, use_v5=False, memory_budget_mb=3040, shared_owners=1, cpu_count=16) == 4
    # 同一预算下 v5 server（2.13GB/进程）只容得下 1 个
    assert workers_within_budget(8, use_v5=True, memory_budget_mb=3040, shared_owners=1, cpu_count=16) == 1
    # 从不放大请求值
    assert workers_within_budget(2, use_v5=False, memory_budget_mb=8192, shared_owners=1, cpu_count=16) == 2


def test_workers_within_budget_divides_host_budget_by_shared_owners() -> None:
    """qcluster 默认 4 个 worker 各建一个池：整机 8GB ÷ 4 共享者 ÷ 0.76GB = 每池 2 进程（合计 8）。"""
    assert workers_within_budget(8, use_v5=False, memory_budget_mb=8192, shared_owners=4, cpu_count=16) == 2
    assert workers_within_budget(8, use_v5=False, memory_budget_mb=8192, shared_owners=1, cpu_count=16) == 8


def test_resolve_pool_config_end_to_end() -> None:
    env = {
        "FACHUAN_OCR_POOL_WORKERS": "8",
        "FACHUAN_OCR_POOL_MEMORY_BUDGET_MB": "8192",
        "DJANGO_Q_WORKERS": "4",
        "REDIS_URL": "redis://127.0.0.1:16379/0",
        "FACHUAN_OCR_POOL_GLOBAL_INFLIGHT": "8",
    }
    config = resolve_pool_config(env, use_v5=False, cpu_count=16)
    assert config is not None
    assert (config.workers, config.engine.intra_threads) == (2, DEFAULT_INTRA_THREADS)
    assert config.slots is not None
    assert (config.slots.redis_url, config.slots.limit) == ("redis://127.0.0.1:16379/0", 8)


def test_resolve_pool_config_clamps_intra_threads_and_skips_slots_without_redis() -> None:
    env = {
        "FACHUAN_OCR_POOL_WORKERS": "4",
        "FACHUAN_OCR_POOL_INTRA_THREADS": "0",
        "FACHUAN_OCR_POOL_GLOBAL_INFLIGHT": "8",
        "REDIS_URL": "",
    }
    config = resolve_pool_config(env, use_v5=False, cpu_count=16)
    assert config is not None
    assert config.engine.intra_threads == 1  # 0 被夹到下限 1，不是传 0 让 ORT 自己开满核
    assert config.slots is None  # 没 Redis 就压不住跨进程并发 → 不启用，而不是报错


def test_resolve_pool_config_start_method_env() -> None:
    base = {"FACHUAN_OCR_POOL_WORKERS": "2"}
    assert resolve_pool_config(base, cpu_count=16).start_method == "spawn"  # type: ignore[union-attr]
    assert resolve_pool_config({**base, "FACHUAN_OCR_POOL_START_METHOD": "forkserver"}, cpu_count=16).start_method == (
        "forkserver"
    )  # type: ignore[union-attr]
    # 不支持的值（含 fork——父进程有 ORT 线程池/DB 连接，不能 fork）一律回退 spawn
    assert resolve_pool_config({**base, "FACHUAN_OCR_POOL_START_METHOD": "fork"}, cpu_count=16).start_method == "spawn"


def test_engine_spec_params_match_ocr_service_keys() -> None:
    params = EngineSpec(use_v5=True, intra_threads=3, det_param_overrides=(("Det.thresh", 0.4),)).params()
    assert params["EngineConfig.onnxruntime.intra_op_num_threads"] == 3
    assert params["EngineConfig.onnxruntime.inter_op_num_threads"] == 1
    assert params["Det.thresh"] == 0.4
    # use_v5 的枚举项在子进程 build_engine 里补（子进程才 import rapidocr）
    assert "Det.ocr_version" not in params


def test_batch_deadline_scales_with_waves() -> None:
    assert batch_deadline_seconds(unique_pages=1, workers=2, page_timeout_seconds=300.0) == 300.0
    assert batch_deadline_seconds(unique_pages=16, workers=8, page_timeout_seconds=300.0) == 600.0
    assert batch_deadline_seconds(unique_pages=9, workers=8, page_timeout_seconds=300.0) == 600.0


# ---------------------------------------------------------------------------
# ② 批内去重
# ---------------------------------------------------------------------------


def test_dedupe_page_tasks_keeps_first_representative() -> None:
    tasks = [
        OcrPageTask(page_no=1, image=b"same"),
        OcrPageTask(page_no=2, image=b"other"),
        OcrPageTask(page_no=3, image=b"same"),
    ]
    unique, duplicates = dedupe_page_tasks(tasks)
    assert [task.page_no for task in unique] == [1, 2]
    assert duplicates == {3: 1}


def test_pool_dedupes_identical_pages_and_fans_out_result() -> None:
    executor = _InlineExecutor()
    fallback = _FallbackSpy()
    tasks = [
        OcrPageTask(page_no=1, image=b"same"),
        OcrPageTask(page_no=2, image=b"same"),
        OcrPageTask(page_no=3, image=b"distinct"),
    ]
    outcomes = _pool(_config(), executor).recognize(tasks, fallback=fallback)

    assert sorted(executor.submitted) == [1, 3]  # 重复页没有进池
    assert fallback.calls == []
    assert outcomes[2].text == outcomes[1].text == "pool:1"
    assert outcomes[2].deduped_from == 1
    assert outcomes[3].text == "pool:3"


def test_pool_below_min_pages_uses_fallback_only() -> None:
    executor = _InlineExecutor()
    fallback = _FallbackSpy()
    outcomes = _pool(_config(min_pages=2), executor).recognize([OcrPageTask(1, b"only")], fallback=fallback)

    assert executor.submitted == []  # 单页不值得起进程池
    assert fallback.calls == [[1]]
    assert outcomes[1].text == "fb:1"
    assert outcomes[1].source == "fallback"


# ---------------------------------------------------------------------------
# ③ 失败 / 取消 / 回退语义
# ---------------------------------------------------------------------------


def test_worker_failure_falls_back_per_page() -> None:
    executor = _InlineExecutor(fail_pages=(2,))
    fallback = _FallbackSpy()
    tasks = [OcrPageTask(1, b"a"), OcrPageTask(2, b"b"), OcrPageTask(3, b"c")]
    outcomes = _pool(_config(workers=3), executor).recognize(tasks, fallback=fallback)

    assert outcomes[1].text == "pool:1"
    assert outcomes[2].text == "fb:2"  # 只有失败页回退
    assert outcomes[2].source == "fallback"
    assert outcomes[3].text == "pool:3"
    assert fallback.calls == [[2]]


def test_dead_pool_submit_failure_falls_back_all_remaining_pages() -> None:
    executor = _InlineExecutor(submit_error="BrokenProcessPool")
    fallback = _FallbackSpy()
    tasks = [OcrPageTask(page_no, f"img{page_no}".encode()) for page_no in (1, 2, 3)]
    outcomes = _pool(_config(workers=2), executor).recognize(tasks, fallback=fallback)

    assert outcomes and sorted(outcomes) == [1, 2, 3]
    assert all(item.source == "fallback" for item in outcomes.values())
    assert [sorted(call) for call in fallback.calls] == [[1, 2, 3]]
    assert executor.shutdown_calls  # 池被正常关掉


def test_missing_fallback_page_is_reported_not_silently_empty() -> None:
    executor = _InlineExecutor()
    fallback = _FallbackSpy(missing=(1,))
    outcomes = _pool(_config(min_pages=3), executor).recognize([OcrPageTask(1, b"a")], fallback=fallback)

    assert outcomes[1].text == ""
    assert outcomes[1].error == "fallback_missing"


def test_cancellation_stops_submitting_and_skips_fallback() -> None:
    cancelled = False

    def mark_cancelled(task: OcrPageTask) -> None:
        nonlocal cancelled
        cancelled = True

    executor = _InlineExecutor(on_page=mark_cancelled)
    fallback = _FallbackSpy()
    tasks = [OcrPageTask(page_no, f"img{page_no}".encode()) for page_no in (1, 2, 3, 4)]
    outcomes = _pool(_config(workers=1), executor).recognize(tasks, fallback=fallback, is_cancelled=lambda: cancelled)

    assert fallback.calls == []  # 取消不能被兜底抵消
    assert executor.submitted == [1, 2]  # 在飞上限 2×workers=2：后两页从未提交
    assert sorted(outcomes) == [1, 2]  # 已完成的页照常返回，未完成的缺席
    assert executor.shutdown_calls == []  # 取消只撤 future，池留着给下一批复用


def test_cancel_before_start_never_submits() -> None:
    executor = _InlineExecutor()
    fallback = _FallbackSpy()
    tasks = [OcrPageTask(page_no, f"img{page_no}".encode()) for page_no in (1, 2)]
    outcomes = _pool(_config(workers=2), executor).recognize(tasks, fallback=fallback, is_cancelled=lambda: True)

    assert executor.submitted == []
    assert fallback.calls == []
    assert outcomes == {}


def test_pool_times_out_then_falls_back_and_discards_executor() -> None:
    executor = _InlineExecutor(hang=True)
    fallback = _FallbackSpy()
    config = _config(workers=1, min_pages=1, page_timeout_seconds=0.05)
    outcomes = _pool(config, executor).recognize([OcrPageTask(1, b"a")], fallback=fallback)

    assert outcomes[1].text == "fb:1"  # 超时页走进程内兜底
    assert executor.shutdown_calls == [(False, True)]  # 卡死的池被丢弃，不等它


def test_pool_executor_is_reused_across_batches() -> None:
    created: list[object] = []
    executor = _InlineExecutor()

    def factory(_config: OcrPoolConfig) -> _InlineExecutor:
        created.append(executor)
        return executor

    pool = OcrProcessPool(_config(), executor_factory=factory)
    tasks = [OcrPageTask(1, b"a"), OcrPageTask(2, b"b")]
    pool.recognize(tasks, fallback=_FallbackSpy())
    pool.recognize(tasks, fallback=_FallbackSpy())
    pool.recognize(tasks, fallback=_FallbackSpy())

    assert len(created) == 1  # 子进程启动很贵（manage.py 父进程下 4.5s/子进程），必须复用
    assert executor.shutdown_calls == []
    pool.close()
    assert executor.shutdown_calls == [(True, True)]


def test_pool_rebuilds_executor_after_broken_pool() -> None:
    broken = _InlineExecutor(submit_error="BrokenProcessPool")
    healthy = _InlineExecutor()
    created: list[object] = []

    def factory(_config: OcrPoolConfig) -> _InlineExecutor:
        created.append(None)
        return broken if len(created) == 1 else healthy

    pool = OcrProcessPool(_config(), executor_factory=factory)
    tasks = [OcrPageTask(1, b"a"), OcrPageTask(2, b"b")]
    first = pool.recognize(tasks, fallback=_FallbackSpy())
    second = pool.recognize(tasks, fallback=_FallbackSpy())

    assert all(item.source == "fallback" for item in first.values())
    assert all(item.source == "pool" for item in second.values())
    assert len(created) == 2  # 整池损坏后重建一次
    assert broken.shutdown_calls == [(False, True)]


def test_fallback_exception_is_reported_not_raised() -> None:
    executor = _InlineExecutor(fail_pages=(1,))
    fallback = _FallbackSpy(raise_error=True)
    outcomes = _pool(_config(workers=2), executor).recognize(
        [OcrPageTask(1, b"a"), OcrPageTask(2, b"b")], fallback=fallback
    )

    assert outcomes[2].text == "pool:2"
    assert outcomes[1].text == ""
    assert "fallback_failed" in outcomes[1].error


def test_module_imports_without_django_settings() -> None:
    """spawn 子进程会重新 import 本模块：它必须零 Django 依赖（否则每子进程付 5.6s setup）。"""
    env = {key: value for key, value in os.environ.items() if not key.startswith("DJANGO")}
    env.pop("DB_NAME", None)
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import apps.automation.services.ocr_process_pool as m; print(m.DEFAULT_INTRA_THREADS)",
        ],
        cwd=str(_BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == str(DEFAULT_INTRA_THREADS)


# ---------------------------------------------------------------------------
# ④ 跨进程槽位限流
# ---------------------------------------------------------------------------


def test_slot_limiter_fails_open_when_redis_errors() -> None:
    client = _FakeRedis(error=ConnectionError("redis down"))
    limiter = RedisSlotLimiter(client, GlobalSlotSpec(redis_url="redis://fake", limit=1, wait_timeout_seconds=0.0))

    with limiter.slot():  # 不抛：限流组件掉线不能把 OCR 打挂
        reached = True
    assert reached
    assert len(client.calls) == 1  # 降级后不释放（本来就没拿到）


def test_slot_limiter_raises_timeout_when_never_granted() -> None:
    client = _FakeRedis(grant_results=[0, 0, 0])
    spec = GlobalSlotSpec(redis_url="redis://fake", limit=1, wait_timeout_seconds=0.0, poll_interval_seconds=0.0)
    limiter = RedisSlotLimiter(client, spec)

    with pytest.raises(OcrSlotTimeout), limiter.slot():
        pass
    assert len(client.calls) == 1  # 超时那次不重试
    assert client.calls[0][2] == "fachuan:ocr:pool:slots"  # KEYS[1] = 槽位键


def test_slot_limiter_releases_same_member() -> None:
    client = _FakeRedis(grant_results=[1, 1])
    limiter = RedisSlotLimiter(client, GlobalSlotSpec(redis_url="redis://fake", limit=2))

    with limiter.slot():
        pass

    acquire, release = client.calls
    assert acquire[2] == "fachuan:ocr:pool:slots"
    assert acquire[5] == "2"  # limit 作为 ARGV[3] 进 Lua
    assert acquire[6] == release[3]  # 释放的一定是抢到的那一个 member
    assert "ZREM" in str(release[0])


def test_slot_limiter_does_not_release_when_degraded() -> None:
    client = _FakeRedis(error=ConnectionError("redis down"))
    limiter = RedisSlotLimiter(client, GlobalSlotSpec(redis_url="redis://fake", limit=1))
    with limiter.slot():
        pass
    assert len(client.calls) == 1


@pytest.mark.skipif(
    not os.environ.get("FACHUAN_TEST_REDIS_URL"),
    reason="需要隔离 Redis：设置 FACHUAN_TEST_REDIS_URL=redis://127.0.0.1:<port>/0",
)
def test_slot_limiter_serializes_across_threads_with_real_redis() -> None:
    """真 Redis：limit=1 时第二个持槽者必须等第一个放槽（跨进程语义的线程版）。"""
    import redis

    spec = GlobalSlotSpec(
        redis_url=os.environ["FACHUAN_TEST_REDIS_URL"],
        key=f"fachuan:test:ocr:slots:{os.getpid()}",
        limit=1,
        ttl_seconds=30.0,
        wait_timeout_seconds=10.0,
        poll_interval_seconds=0.01,
    )
    limiter = RedisSlotLimiter(redis.Redis.from_url(spec.redis_url), spec)
    order: list[str] = []
    entered_second = threading.Event()

    def hold(name: str, seconds: float) -> None:
        with limiter.slot():
            order.append(f"{name}:in")
            if name == "b":
                entered_second.set()
            time.sleep(seconds)
            order.append(f"{name}:out")

    first = threading.Thread(target=hold, args=("a", 0.3))
    second = threading.Thread(target=hold, args=("b", 0.05))
    first.start()
    time.sleep(0.05)
    second.start()
    first.join(timeout=15)
    second.join(timeout=15)

    assert entered_second.is_set()
    assert order == ["a:in", "a:out", "b:in", "b:out"]  # 槽位互斥：b 不可能插进 a 里
