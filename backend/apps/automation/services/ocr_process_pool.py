"""OCR 进程池（Phase 2 原型）：按页把本地 RapidOCR 推理摊到多个子进程。

## 为什么要有它

``ocr_service._local_infer_lock`` 把进程内的本地推理强制串行（onnxruntime 会话不保证
并发 ``__call__`` 安全），于是 ``pdf_splitting.parallel_ocr`` 的逐页线程池只有渲染能并发，
**推理 0 扩展**：3 页 workers=1/2/4 实测 7438 / 7352 / 7602 ms。进程级实测（200dpi 扫描页、
每进程 intra=2）1→8 进程 9.66→58.82 页/分（6.09x），16 进程起过订阅（吞吐不再涨、墙钟
翻倍）。本模块就是那条曲线的可调用实现：**并发来自进程数，不是进程内线程数**。

## 三条刻意的边界（都有实测代价）

1. **import 期不碰 Django**。子进程会按模块路径重新 import 一次本模块；若它落在
   ``apps.automation.services.ocr/`` 包里，包里 ``__init__`` 会 eager import
   ``paddleocr_api_service``（→ ``django.conf.settings``），import 期就抛
   ``ImproperlyConfigured``。放在 ``services/`` 下（该包 ``__init__`` 只有 docstring）
   后，子进程只需 Python 启动 + rapidocr import + 引擎构造（本机实测 1 页冷启 6.36s
   中：`import` ~1.0s、引擎 0.75s、推理 4.4–5.2s）。
2. **潜藏成本：子进程会 re-import 父进程的 ``__main__``**（spawn 与 forkserver 都如此）。
   qcluster 的生产入口是 ``python manage.py qcluster``，而 ``manage.py`` 在模块顶层就
   ``django.setup()``——于是每个子进程额外白付 **4.5s**（本机实测 ``runpy.run_path
   ('apiSystem/manage.py')`` 4519ms；``bench_ocr_pool`` 跑在 manage.py 下时 2 页 1 进程
   16.3s、2 进程 12.2s，而同样活从普通脚本起只付 6.36s/页）。因此**执行器必须常驻复用**
   （:class:`OcrProcessPool` 懒建一次、跑多批），并且 qcluster ``recycle=100`` 会周期性
   重建池——这是设计文档里「独立常驻池进程 / ``-m`` worker 入口」两个候选方案的理由。
3. **单进程单引擎、进程内串行**。每个子进程只建一个 RapidOCR 实例，intra-op 线程默认 2
   （实测 8 进程 × intra=2 最优）；跨进程的「同时在飞页数」由 Redis 槽位租约
   （:class:`RedisSlotLimiter`）压住，而不是靠父进程数拍脑袋。

## 与既有路径的关系

本模块只决定「这页在哪算」，不改变引擎档位与后处理：未完成/失败的页一律回退到调用方给的
``fallback``（即既有进程内路径），因此结果口径与改动前一致。档位（v5 server / v6 small）
由 ``use_v5`` 决定，与 ``ocr_service`` 同源；内存预算按档位取实测 RSS（v6 small 0.76GB、
v5 server 2.13GB）。
"""

from __future__ import annotations

import hashlib
import logging
import math
import multiprocessing
import os
import pickle
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

#: 槽位限流（Redis）与页级回退的「可预期失败」类型集合——fail-open 的**显式**声明
#: （与 ``apps/core/infrastructure/cache.CACHE_ERRORS`` / ``apps/agent/backends/concurrency_gate._REDIS_ERRORS``
#: 同口径）。不用裸宽捕获：宽异常棘轮（``tests/ci/structure/test_exception_ratchet.py`` +
#: pre-commit ``forbid-new-broad-except``）禁止新增，而这里失败本来就该降级。
_SLOT_REDIS_ERRORS: tuple[type[BaseException], ...] = (OSError, ValueError, TypeError, RuntimeError)
try:  # pragma: no cover - redis 随 RedisCache 一起装，这里只为类型收敛
    from redis.exceptions import RedisError as _RedisError

    _SLOT_REDIS_ERRORS = (*_SLOT_REDIS_ERRORS, _RedisError)
except ImportError:  # pragma: no cover
    pass

#: 进程池/兜底路径的页级失败面：子进程崩（``BrokenProcessPool`` 是 ``RuntimeError`` 子类）、
#: 管道/超时（``OSError`` / ``EOFError``）、参数与结果不可 pickle（``pickle.PickleError``）、
#: 引擎或调用方兜底抛出的常见内建错。任一命中即回退进程内路径并记 ``error``，不炸整批。
_PAGE_FAILURES: tuple[type[BaseException], ...] = (
    BrokenProcessPool,
    OSError,
    EOFError,
    RuntimeError,
    ValueError,
    TypeError,
    KeyError,
    LookupError,
    AttributeError,
    ImportError,
    pickle.PickleError,
)

#: 单进程引擎的实测峰值 RSS（MB，Linux）。v6 small 759MB / v5 server 2129MB（`ocr-engines-ubuntu.json`）。
ENGINE_RSS_MB_V6_SMALL = 760
ENGINE_RSS_MB_V5_SERVER = 2130

#: 本机 OCR 进程池的总内存预算（MB，默认 8GB）。按档位 RSS 与共享该预算的进程数折算 worker 数。
DEFAULT_MEMORY_BUDGET_MB = 8192

#: 每个子进程的 intra-op 线程数。默认 2：实测 8 进程 × intra=2 在 16 逻辑核上吞吐最高。
DEFAULT_INTRA_THREADS = 2

#: 少于这么多「去重后待识别页」时不值得起进程池（spawn 固定成本 > 省下的推理）。
DEFAULT_MIN_PAGES = 2

#: 单页最坏墙钟（秒）：本地 v5 server 单页实测 100s，取 3 倍余量；超时的页回退进程内路径。
DEFAULT_PAGE_TIMEOUT_SECONDS = 300.0

#: 子进程启动方式。``spawn`` 是最稳的（不继承父进程线程/ORT 状态），但 spawn 的子进程会
#: re-import 父进程的 ``__main__``：父进程若是 ``manage.py``（qcluster 常见入口），每个子进程
#: 会白付一次 ``django.setup()``（本机实测 5.6s）。``forkserver`` 的子进程从干净的单线程
#: forkserver 进程 fork，不跑 ``__main__``，可避开这笔开销。
DEFAULT_START_METHOD = "spawn"
_START_METHODS = frozenset({"spawn", "forkserver"})

#: 跨进程槽位租约（Redis ZSET）默认值。TTL 必须 ≥ 单页最坏墙钟：持有者被 django-q 硬杀后，
#: 槽位靠它自动回收，不必等人工清键。
DEFAULT_GLOBAL_INFLIGHT = 8
DEFAULT_SLOT_TTL_SECONDS = 600.0
DEFAULT_SLOT_WAIT_SECONDS = 600.0
DEFAULT_SLOT_POLL_SECONDS = 0.05
GLOBAL_SLOT_KEY = "fachuan:ocr:pool:slots"

#: 子进程里压到 WARNING 的第三方 logger（与 ``ocr_service.get_ocr_engine`` 同一份名单）。
_WORKER_LOGGER_NAMES = ("RapidOCR", "rapidocr", "onnxruntime")


class OcrSlotTimeout(RuntimeError):
    """等跨进程槽位超过 ``wait_timeout_seconds`` 仍未拿到（限流生效，不是故障）。"""


@dataclass(frozen=True)
class EngineSpec:
    """子进程引擎的构造参数（picklable）。

    与 ``ocr_service._build_ocr_engine`` 的键一致，但**不 import 它**：那边在
    ``apps.automation.services.ocr`` 包内，import 即触发 Django；子进程不能走那条路。
    后续应把 ``_build_ocr_engine`` 的参数拼装抽到本模块的 :meth:`params` 作为单一来源。
    """

    use_v5: bool = False
    intra_threads: int = DEFAULT_INTRA_THREADS
    #: ``Det.*`` 覆盖项（``FACHUAN_OCR_BOX_THRESH`` 等 env 解析后的结果），与 ocr_service 同键。
    det_param_overrides: tuple[tuple[str, float], ...] = ()

    def params(self) -> dict[str, Any]:
        """RapidOCR 构造参数（v5 的枚举项由 :func:`build_engine` 补，子进程才 import rapidocr）。"""
        params: dict[str, Any] = {
            "EngineConfig.onnxruntime.intra_op_num_threads": max(1, int(self.intra_threads)),
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        }
        params.update(dict(self.det_param_overrides))
        return params


@dataclass(frozen=True)
class GlobalSlotSpec:
    """跨进程并发槽位（Redis ZSET 租约）配置。``redis_url`` 为空 = 不启用。"""

    redis_url: str = ""
    key: str = GLOBAL_SLOT_KEY
    limit: int = DEFAULT_GLOBAL_INFLIGHT
    ttl_seconds: float = DEFAULT_SLOT_TTL_SECONDS
    wait_timeout_seconds: float = DEFAULT_SLOT_WAIT_SECONDS
    poll_interval_seconds: float = DEFAULT_SLOT_POLL_SECONDS


@dataclass(frozen=True)
class OcrPoolConfig:
    """一个父进程内的 OCR 进程池配置。"""

    workers: int
    engine: EngineSpec = field(default_factory=EngineSpec)
    min_pages: int = DEFAULT_MIN_PAGES
    page_timeout_seconds: float = DEFAULT_PAGE_TIMEOUT_SECONDS
    slots: GlobalSlotSpec | None = None
    start_method: str = DEFAULT_START_METHOD
    #: 折算 worker 数时记下的账（日志/排障用，不进行为）。
    memory_budget_mb: int = DEFAULT_MEMORY_BUDGET_MB
    shared_owners: int = 1


@dataclass(frozen=True)
class OcrPageTask:
    """一页待识别图（已渲染好的 PNG/JPEG 字节）。"""

    page_no: int
    image: bytes


@dataclass(frozen=True)
class OcrPageOutcome:
    """一页的识别结果。``error`` 非空 = 本页没算出来（调用方按失败页处理）。"""

    page_no: int
    text: str
    source: str  # "pool" | "fallback"
    error: str = ""
    deduped_from: int | None = None


# ----------------------------------------------------------------------------
# 配置解析（纯函数，父进程调用；env 与实测常量都从参数进，便于单测）
# ----------------------------------------------------------------------------


def _env_int(env: Mapping[str, str], name: str, default: int, *, minimum: int = 0) -> int:
    """读一个非负整数 env；空值取默认，非法值告警后取默认（不静默吞成 0）。"""
    raw = (env.get(name, "") or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        logger.warning("%s=%r 非整数，按默认值 %d 处理", name, raw, default)
        return default
    if value < minimum:
        logger.warning("%s=%r 小于下限 %d，按 %d 处理", name, raw, minimum, minimum)
        return minimum
    return value


def _env_float(env: Mapping[str, str], name: str, default: float, *, minimum: float = 0.0) -> float:
    """读一个正数 env；解析失败/小于下限告警后回退默认值。"""
    raw = (env.get(name, "") or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        logger.warning("%s=%r 非数值，按默认值 %.1f 处理", name, raw, default)
        return default
    if value < minimum:
        logger.warning("%s=%r 小于下限 %.1f，按 %.1f 处理", name, raw, minimum, minimum)
        return minimum
    return value


def engine_rss_mb(use_v5: bool) -> int:
    """该档位单进程实测峰值 RSS（MB）。"""
    return ENGINE_RSS_MB_V5_SERVER if use_v5 else ENGINE_RSS_MB_V6_SMALL


def workers_within_budget(
    requested: int,
    *,
    use_v5: bool,
    memory_budget_mb: int,
    shared_owners: int,
    cpu_count: int | None = None,
) -> int:
    """把请求的 worker 数夹进内存预算与 CPU 核数内（只降不升，下限 1）。

    为什么要除 ``shared_owners``：预算讲的是**整机**。qcluster 默认 ``workers=4``，4 个
    父进程各建一个池时，每池 8 进程就是 32 进程（32 × 0.76GB ≈ 24GB）——比 16 进程过订阅
    更早把机器换掉。按「整机预算 ÷ 共享者数」折算，4 × 2 = 8 进程正好落在实测最优点。
    """
    rss = engine_rss_mb(use_v5)
    owners = max(1, int(shared_owners))
    affordable = max(1, int(memory_budget_mb) // (rss * owners))
    cpu = int(cpu_count) if cpu_count else max(1, os.cpu_count() or 1)
    return max(1, min(int(requested), affordable, cpu))


def resolve_pool_config(
    env: Mapping[str, str] | None = None,
    *,
    use_v5: bool = False,
    cpu_count: int | None = None,
    det_param_overrides: Sequence[tuple[str, float]] = (),
) -> OcrPoolConfig | None:
    """按 env 解析进程池配置；**``FACHUAN_OCR_POOL_WORKERS`` 未设/为 0 时返回 ``None``**（= 关闭）。

    默认关闭是刻意的：不开这个 env 的部署行为与本改动前逐字节一致，切默认档/切进程池
    都要单独决策（精度抽测是前置，见 lane 设计文档）。
    """
    source: Mapping[str, str] = os.environ if env is None else env
    requested = _env_int(source, "FACHUAN_OCR_POOL_WORKERS", 0)
    if requested <= 0:
        return None

    intra = _env_int(source, "FACHUAN_OCR_POOL_INTRA_THREADS", DEFAULT_INTRA_THREADS, minimum=1)
    budget = _env_int(source, "FACHUAN_OCR_POOL_MEMORY_BUDGET_MB", DEFAULT_MEMORY_BUDGET_MB, minimum=1)
    # 共享整机预算的进程数：qcluster 的 worker 数（未设 = 1，例如 web 进程里单建池）。
    shared_owners = _env_int(source, "DJANGO_Q_WORKERS", 1, minimum=1)
    workers = workers_within_budget(
        requested,
        use_v5=use_v5,
        memory_budget_mb=budget,
        shared_owners=shared_owners,
        cpu_count=cpu_count,
    )
    if workers < requested:
        logger.warning(
            "OCR 进程池 worker 数被预算/核数夹取: requested=%d effective=%d (rss=%dMB budget=%dMB owners=%d)",
            requested,
            workers,
            engine_rss_mb(use_v5),
            budget,
            shared_owners,
        )

    slots: GlobalSlotSpec | None = None
    global_inflight = _env_int(source, "FACHUAN_OCR_POOL_GLOBAL_INFLIGHT", 0)
    if global_inflight > 0:
        redis_url = (source.get("REDIS_URL", "") or "").strip()
        if redis_url:
            slots = GlobalSlotSpec(
                redis_url=redis_url,
                limit=global_inflight,
                ttl_seconds=_env_float(
                    source, "FACHUAN_OCR_POOL_SLOT_TTL_SECONDS", DEFAULT_SLOT_TTL_SECONDS, minimum=1.0
                ),
                wait_timeout_seconds=_env_float(
                    source, "FACHUAN_OCR_POOL_SLOT_WAIT_SECONDS", DEFAULT_SLOT_WAIT_SECONDS, minimum=0.0
                ),
            )
        else:
            # 没配 Redis 就压不住跨进程并发，宁可放行也不要把 OCR 卡死：日志说清。
            logger.warning(
                "FACHUAN_OCR_POOL_GLOBAL_INFLIGHT=%d 但 REDIS_URL 为空，跨进程槽位限流不启用", global_inflight
            )

    return OcrPoolConfig(
        workers=workers,
        engine=EngineSpec(
            use_v5=use_v5,
            intra_threads=intra,
            det_param_overrides=tuple((str(k), float(v)) for k, v in det_param_overrides),
        ),
        min_pages=_env_int(source, "FACHUAN_OCR_POOL_MIN_PAGES", DEFAULT_MIN_PAGES, minimum=1),
        page_timeout_seconds=_env_float(
            source, "FACHUAN_OCR_POOL_PAGE_TIMEOUT_SECONDS", DEFAULT_PAGE_TIMEOUT_SECONDS, minimum=1.0
        ),
        slots=slots,
        start_method=_resolve_start_method(source),
        memory_budget_mb=budget,
        shared_owners=shared_owners,
    )


def _resolve_start_method(env: Mapping[str, str]) -> str:
    """读 ``FACHUAN_OCR_POOL_START_METHOD``；非法值告警后回退 ``spawn``。"""
    raw = (env.get("FACHUAN_OCR_POOL_START_METHOD", "") or "").strip().lower()
    if not raw:
        return DEFAULT_START_METHOD
    if raw not in _START_METHODS:
        logger.warning("FACHUAN_OCR_POOL_START_METHOD=%r 不支持，回退 %s", raw, DEFAULT_START_METHOD)
        return DEFAULT_START_METHOD
    return raw


# ----------------------------------------------------------------------------
# 跨进程槽位限流：Redis ZSET 租约（Lua 原子）
# ----------------------------------------------------------------------------

#: 抢一个槽位：清掉过期租约 → 数在飞 → 未满则登记自己并只在 TTL 更长时续期。
#:
#: 为什么是「并发槽位」而不是「令牌桶速率」：OCR 的约束是**同时在飞的页数**（每页独占
#: 2 个 intra-op 线程 + 一次 onnxruntime 推理），限速率挡不住 16 页挤在 8 个物理核上
#: 互相拖慢；租约带 TTL，持有者进程被 django-q 硬杀也能自愈回收（`redis_lease.py` 同构）。
_ACQUIRE_SLOT_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local ttl = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]
redis.call('ZREMRANGEBYSCORE', key, '-inf', now - ttl)
if redis.call('ZCARD', key) >= limit then
  return 0
end
redis.call('ZADD', key, now, member)
local current_ttl = redis.call('TTL', key)
local want_ttl = math.ceil(ttl)
if current_ttl < 0 or current_ttl < want_ttl then
  redis.call('EXPIRE', key, want_ttl)
end
return 1
"""

_RELEASE_SLOT_LUA = """
local key = KEYS[1]
local member = ARGV[1]
redis.call('ZREM', key, member)
return 1
"""


class RedisSlotLimiter:
    """跨进程并发槽位租约：拿到槽位才跑一次页推理，释放时 ZREM 自己那一条。

    Redis 不可用/调用报错一律 **fail-open**（告警一次后放行）：限流是为了不把机器压死，
    不是为了在 Redis 抖动时让整批取字失败。真正兜底的是池大小本身有界。
    """

    def __init__(self, client: Any, spec: GlobalSlotSpec) -> None:
        self._client = client
        self._spec = spec
        self._degraded = False
        self._degraded_lock = threading.Lock()

    @classmethod
    def from_spec(cls, spec: GlobalSlotSpec) -> RedisSlotLimiter:
        """按 ``spec.redis_url`` 自建客户端（在子进程里调用：不碰 Django settings）。"""
        import redis

        client = redis.Redis.from_url(
            spec.redis_url,
            socket_connect_timeout=2.0,
            socket_timeout=2.0,
            decode_responses=False,
        )
        return cls(client, spec)

    @contextmanager
    def slot(self) -> Iterator[None]:
        member = uuid.uuid4().hex
        held = self._acquire(member)
        try:
            yield
        finally:
            if held:
                self._release(member)

    def _acquire(self, member: str) -> bool:
        """抢槽位；超时抛 :class:`OcrSlotTimeout`，Redis 故障返回 False（放行）。"""
        deadline = time.monotonic() + self._spec.wait_timeout_seconds
        while True:
            try:
                granted = int(
                    self._client.eval(
                        _ACQUIRE_SLOT_LUA,
                        1,
                        self._spec.key,
                        f"{time.time():.6f}",
                        f"{self._spec.ttl_seconds:.3f}",
                        str(self._spec.limit),
                        member,
                    )
                    or 0
                )
            except _SLOT_REDIS_ERRORS:
                self._warn_degraded()
                return False
            if granted:
                return True
            if time.monotonic() >= deadline:
                raise OcrSlotTimeout(
                    f"OCR 跨进程槽位等待超时（key={self._spec.key} limit={self._spec.limit} "
                    f"waited={self._spec.wait_timeout_seconds:.0f}s）"
                )
            time.sleep(self._spec.poll_interval_seconds)

    def _release(self, member: str) -> None:
        try:
            self._client.eval(_RELEASE_SLOT_LUA, 1, self._spec.key, member)
        except _SLOT_REDIS_ERRORS:
            self._warn_degraded()

    def _warn_degraded(self) -> None:
        """同一进程只告警一次：Redis 挂了会每页都报错，刷屏只会把真日志埋掉。"""
        with self._degraded_lock:
            if self._degraded:
                logger.debug("OCR 槽位限流仍处降级状态", exc_info=True)
                return
            self._degraded = True
        logger.warning("OCR 跨进程槽位限流降级（Redis 不可用，本次直接放行）", exc_info=True)


# ----------------------------------------------------------------------------
# 子进程侧（spawn 入口；本模块 import 期零 Django 依赖）
# ----------------------------------------------------------------------------

_WORKER_ENGINE: Any | None = None
_WORKER_SLOTS: RedisSlotLimiter | None = None


def build_engine(spec: EngineSpec) -> Any:
    """在子进程里构造一个 RapidOCR 引擎（档位/线程与 ``ocr_service._build_ocr_engine`` 同键）。"""
    from rapidocr import ModelType, OCRVersion, RapidOCR

    params = spec.params()
    if spec.use_v5:
        params.update(
            {
                "Det.ocr_version": OCRVersion.PPOCRV5,
                "Det.model_type": ModelType.SERVER,
                "Rec.ocr_version": OCRVersion.PPOCRV5,
                "Rec.model_type": ModelType.SERVER,
            }
        )
    return RapidOCR(params=params)


def init_worker(spec: EngineSpec, slots: GlobalSlotSpec | None = None) -> None:
    """``ProcessPoolExecutor`` 的 initializer：建一个引擎（全进程唯一）+ 可选的跨进程槽位。"""
    global _WORKER_ENGINE, _WORKER_SLOTS
    for logger_name in _WORKER_LOGGER_NAMES:
        third_party = logging.getLogger(logger_name)
        third_party.setLevel(logging.WARNING)
        third_party.propagate = False
    started = time.perf_counter()
    _WORKER_ENGINE = build_engine(spec)
    _WORKER_SLOTS = RedisSlotLimiter.from_spec(slots) if slots is not None else None
    logger.info(
        "ocr_pool_worker_ready",
        extra={"pid": os.getpid(), "setup_ms": round((time.perf_counter() - started) * 1000, 1), "use_v5": spec.use_v5},
    )


def recognize_page_image(task: OcrPageTask) -> tuple[int, str]:
    """子进程入口：识别一页图，返回 ``(page_no, text)``。

    进程内**不做**多线程：一个进程一个引擎、一次一页（并发由进程数提供）。跨进程槽位
    若启用，在推理前后各占/放一次。
    """
    engine = _WORKER_ENGINE
    if engine is None:
        raise RuntimeError("OCR 进程池子进程未初始化（init_worker 未执行）")
    slots = _WORKER_SLOTS
    if slots is None:
        result = engine(task.image)
    else:
        with slots.slot():
            result = engine(task.image)
    txts = list(getattr(result, "txts", None) or [])
    return task.page_no, "\n".join(str(t) for t in txts if t)


# ----------------------------------------------------------------------------
# 父进程侧：批内去重 + 分发 + 失败/超时/取消回退
# ----------------------------------------------------------------------------


def dedupe_page_tasks(tasks: Sequence[OcrPageTask]) -> tuple[list[OcrPageTask], dict[int, int]]:
    """同一批里**逐字节相同**的页只留第一个进池；返回 ``(代表作列表, {重复页号: 代表作页号})``。

    与 ``page_fingerprint``（100dpi 版式指纹，阈值 0.03）互补且更保守：这里只认渲染结果
    完全一致，因此不可能把两页不同内容合成一份；命中场景是同一页被渲染两遍
    （重试 / 双引擎 / 跨批次重复提交）。
    """
    representatives: list[OcrPageTask] = []
    seen: dict[str, int] = {}
    duplicates: dict[int, int] = {}
    for task in tasks:
        digest = hashlib.sha256(task.image).hexdigest()
        rep_no = seen.get(digest)
        if rep_no is None:
            seen[digest] = task.page_no
            representatives.append(task)
        else:
            duplicates[task.page_no] = rep_no
    return representatives, duplicates


def batch_deadline_seconds(unique_pages: int, workers: int, page_timeout_seconds: float) -> float:
    """整批期限 = 单页最坏墙钟 × 波数（``ceil(页数 / 进程数)``）。

    为什么不是「单页超时」：进程池的提交是流式的，界面上没有「某一页的时钟」；波数 × 单页
    最坏值是这批活最坏要多久，超过就是真有进程卡死（例如 ORT 死锁），该收手转回退。
    """
    waves = max(1, math.ceil(max(1, unique_pages) / max(1, workers)))
    return float(page_timeout_seconds) * waves


ExecutorFactory = Callable[[OcrPoolConfig], Any]
FallbackRecognizer = Callable[[Sequence[OcrPageTask]], Mapping[int, str]]


def _spawn_executor_factory(config: OcrPoolConfig) -> ProcessPoolExecutor:
    """默认执行器：spawn/forkserver（都不 fork 父进程）+ 子进程 initializer 建引擎。"""
    return ProcessPoolExecutor(
        max_workers=config.workers,
        mp_context=multiprocessing.get_context(config.start_method),
        initializer=init_worker,
        initargs=(config.engine, config.slots),
    )


def _fallback_outcomes(tasks: Sequence[OcrPageTask], fallback: FallbackRecognizer) -> dict[int, OcrPageOutcome]:
    """把一批页交给调用方的进程内兜底路径；缺结果的页记 ``fallback_missing``。"""
    if not tasks:
        return {}
    try:
        texts = fallback(list(tasks))
    except _PAGE_FAILURES as exc:
        logger.exception("ocr_pool_fallback_failed", extra={"pages": len(tasks)})
        return {
            task.page_no: OcrPageOutcome(
                page_no=task.page_no, text="", source="fallback", error=f"fallback_failed: {exc!r}"
            )
            for task in tasks
        }
    outcomes: dict[int, OcrPageOutcome] = {}
    for task in tasks:
        text = texts.get(task.page_no)
        if text is None:
            outcomes[task.page_no] = OcrPageOutcome(
                page_no=task.page_no, text="", source="fallback", error="fallback_missing"
            )
        else:
            outcomes[task.page_no] = OcrPageOutcome(page_no=task.page_no, text=str(text), source="fallback")
    return outcomes


def _fail_pending(
    pending: dict[Future[tuple[int, str]], OcrPageTask],
    remaining: deque[OcrPageTask],
    failed_pages: dict[int, str],
    reason: str,
) -> None:
    """超时/整池损坏：在飞与未提交的页一并记失败（它们会统一回退进程内路径）。"""
    for task in pending.values():
        failed_pages.setdefault(task.page_no, reason)
    for task in remaining:
        failed_pages.setdefault(task.page_no, reason)
    remaining.clear()
    pending.clear()


def _cancel_pending(
    pending: dict[Future[tuple[int, str]], OcrPageTask],
    remaining: deque[OcrPageTask],
    cancelled_pages: set[int],
) -> None:
    """已取消：撤掉未开始的 future，在飞与未提交的页都记为取消（不进场内兜底）。"""
    for future in pending:
        future.cancel()
    cancelled_pages.update(task.page_no for task in pending.values())
    cancelled_pages.update(task.page_no for task in remaining)
    remaining.clear()
    pending.clear()


class OcrProcessPool:
    """按页调度的 OCR 进程池（父进程侧门面，**实例常驻、执行器懒建后复用**）。

    为什么要常驻：子进程启动成本远大于单页推理之外的一切——解释器 + rapidocr import
    （~1.0–1.5s）+ 引擎构造（0.65–0.75s），父进程若经 ``manage.py`` 启动（qcluster 的
    生产入口就是它），子进程还会 re-import ``__main__`` 而白付一次 ``django.setup()``
    （本机实测 4.5s）。所以执行器**建一次、跑多批**；只有整池损坏（``BrokenProcessPool``
    或整批超时）才丢弃重建。

    ``recognize`` 的三条退路（顺序固定）：
    1. 去重后不足 ``min_pages`` → 整批回退 ``fallback``（不起进程）；
    2. 池里失败的页（子进程异常/整池损坏/超时）→ 该页回退 ``fallback``；
    3. 取消（``is_cancelled``）→ 不再提交、**不跑 fallback**（否则取消被兜底抵消），
       已完成的页照常返回，未完成的页缺席。
    """

    def __init__(self, config: OcrPoolConfig, *, executor_factory: ExecutorFactory | None = None) -> None:
        self._config = config
        self._executor_factory: ExecutorFactory = executor_factory or _spawn_executor_factory
        self._executor: Any | None = None
        self._executor_lock = threading.Lock()

    @property
    def config(self) -> OcrPoolConfig:
        return self._config

    def __enter__(self) -> OcrProcessPool:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        """关池（等在飞页跑完）：父进程退出、或整池判死后调用。"""
        self._discard_executor(wait=True)

    def _ensure_executor(self) -> Any:
        """懒建执行器（双检锁）；建一次后所有批次复用同一批子进程。"""
        if self._executor is None:
            with self._executor_lock:
                if self._executor is None:
                    self._executor = self._executor_factory(self._config)
        return self._executor

    def _discard_executor(self, *, wait: bool) -> None:
        """丢弃执行器（下一次 ``recognize`` 重建）。

        ``wait=False`` 用在超时/整池损坏：卡死的子进程不该拖着父进程，已提交的 future 全部
        取消；子进程在跑完当前页（或被杀）后自行退出。
        """
        with self._executor_lock:
            executor, self._executor = self._executor, None
        if executor is not None:
            executor.shutdown(wait=wait, cancel_futures=True)

    def _max_pending(self) -> int:
        """在飞上限 = 2 × 进程数：既喂得饱进程，又把「父进程里攒着几百页图」的内存压住。"""
        return max(1, self._config.workers * 2)

    def recognize(
        self,
        tasks: Sequence[OcrPageTask],
        *,
        fallback: FallbackRecognizer,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[int, OcrPageOutcome]:
        if not tasks:
            return {}
        unique, duplicates = dedupe_page_tasks(tasks)
        if len(unique) < self._config.min_pages or self._config.workers <= 0:
            outcomes = _fallback_outcomes(unique, fallback)
        else:
            outcomes = self._recognize_in_pool(unique, fallback=fallback, is_cancelled=is_cancelled)
        return self._fan_out_duplicates(outcomes, duplicates)

    def _recognize_in_pool(
        self,
        unique: Sequence[OcrPageTask],
        *,
        fallback: FallbackRecognizer,
        is_cancelled: Callable[[], bool] | None,
    ) -> dict[int, OcrPageOutcome]:
        deadline = time.monotonic() + batch_deadline_seconds(
            len(unique), self._config.workers, self._config.page_timeout_seconds
        )
        outcomes: dict[int, OcrPageOutcome] = {}
        failed_pages: dict[int, str] = {}
        cancelled_pages: set[int] = set()
        remaining: deque[OcrPageTask] = deque(unique)
        pending: dict[Future[tuple[int, str]], OcrPageTask] = {}
        timed_out = False
        pool_broken = False
        executor = self._ensure_executor()
        try:
            while remaining or pending:
                if is_cancelled is not None and is_cancelled():
                    _cancel_pending(pending, remaining, cancelled_pages)
                    break
                pool_broken = self._fill_pending(executor, remaining, pending, failed_pages)
                if pool_broken:
                    _fail_pending(pending, remaining, failed_pages, "pool_broken")
                    break
                if not pending:
                    break
                timeout_left = max(0.0, deadline - time.monotonic())
                done, _ = wait(set(pending), timeout=timeout_left, return_when=FIRST_COMPLETED)
                if not done:
                    timed_out = True
                    break
                for future in done:
                    task = pending.pop(future)
                    outcome, broken = self._outcome_from_future(future, task)
                    if outcome.error:
                        failed_pages[task.page_no] = outcome.error
                    else:
                        outcomes[task.page_no] = outcome
                    pool_broken = pool_broken or broken
                if pool_broken:
                    _fail_pending(pending, remaining, failed_pages, "pool_broken")
                    break
                if is_cancelled is not None and is_cancelled():
                    _cancel_pending(pending, remaining, cancelled_pages)
                    break
        finally:
            if timed_out or pool_broken:
                # 卡死/崩掉的子进程留在池里只会拖死下一批：整池丢弃，下一批复用重建。
                self._discard_executor(wait=False)

        if timed_out:
            _fail_pending(pending, remaining, failed_pages, "pool_timeout")
            logger.warning(
                "ocr_pool_batch_timeout",
                extra={
                    "pages": len(unique),
                    "failed": len(failed_pages),
                    "workers": self._config.workers,
                    "deadline_seconds": round(deadline - time.monotonic() + 0.0, 1),
                },
            )
        if cancelled_pages:
            logger.info("ocr_pool_cancelled", extra={"done": len(outcomes), "cancelled": len(cancelled_pages)})

        retry_tasks = [task for task in unique if task.page_no in failed_pages]
        if retry_tasks:
            outcomes.update(self._retry_in_fallback(retry_tasks, failed_pages, fallback))
        return outcomes

    def _fill_pending(
        self,
        executor: Any,
        remaining: deque[OcrPageTask],
        pending: dict[Future[tuple[int, str]], OcrPageTask],
        failed_pages: dict[int, str],
    ) -> bool:
        """把剩余任务补到在飞上限；返回 True = 池已不可用（``submit`` 抛了）。

        提交是第一个能发现「池子整体不可用」的地方：``BrokenProcessPool`` 第一次抛在这里，
        此后每个 submit 都会抛。记一次失败、把剩余页一并记失败即可，不再逐页刷日志。
        """
        while remaining and len(pending) < self._max_pending():
            task = remaining.popleft()
            try:
                pending[executor.submit(recognize_page_image, task)] = task
            except _PAGE_FAILURES as exc:
                logger.warning("ocr_pool_submit_failed", extra={"page_no": task.page_no, "error": repr(exc)})
                failed_pages.setdefault(task.page_no, f"submit_failed: {exc!r}")
                for left in remaining:
                    failed_pages.setdefault(left.page_no, f"submit_failed: {exc!r}")
                remaining.clear()
                return True
        return False

    def _outcome_from_future(self, future: Future[tuple[int, str]], task: OcrPageTask) -> tuple[OcrPageOutcome, bool]:
        """取一页结果；返回 ``(outcome, 整池是否已损坏)``。"""
        try:
            page_no, text = future.result()
        except _PAGE_FAILURES as exc:
            broken = isinstance(exc, BrokenProcessPool)
            logger.warning(
                "ocr_pool_worker_failed",
                extra={"page_no": task.page_no, "error": repr(exc), "pool_broken": broken},
                exc_info=True,
            )
            return OcrPageOutcome(page_no=task.page_no, text="", source="pool", error=repr(exc)), broken
        return OcrPageOutcome(page_no=page_no, text=text, source="pool"), False

    def _retry_in_fallback(
        self,
        tasks: Sequence[OcrPageTask],
        failed_pages: Mapping[int, str],
        fallback: FallbackRecognizer,
    ) -> dict[int, OcrPageOutcome]:
        """池里没算出来的页回退进程内路径；回退仍失败的页把两边的错都留在 ``error`` 里。"""
        logger.warning(
            "ocr_pool_fallback_used",
            extra={"pages": len(tasks), "reasons": sorted({failed_pages[t.page_no] for t in tasks})},
        )
        retried = _fallback_outcomes(tasks, fallback)
        for page_no, outcome in retried.items():
            if outcome.error:
                retried[page_no] = OcrPageOutcome(
                    page_no=page_no,
                    text="",
                    source="fallback",
                    error=f"pool={failed_pages.get(page_no, '')}; {outcome.error}",
                )
        return retried

    def _fan_out_duplicates(
        self, outcomes: dict[int, OcrPageOutcome], duplicates: Mapping[int, int]
    ) -> dict[int, OcrPageOutcome]:
        """重复页沿用作表页的文字（页号仍是自己的）。代表作没结果就留给调用方。"""
        for page_no, rep_no in duplicates.items():
            rep = outcomes.get(rep_no)
            if rep is None:
                continue
            outcomes[page_no] = OcrPageOutcome(
                page_no=page_no,
                text=rep.text,
                source=rep.source,
                error="",
                deduped_from=rep_no,
            )
        return outcomes


__all__ = [
    "DEFAULT_GLOBAL_INFLIGHT",
    "DEFAULT_START_METHOD",
    "DEFAULT_INTRA_THREADS",
    "DEFAULT_MEMORY_BUDGET_MB",
    "DEFAULT_MIN_PAGES",
    "DEFAULT_PAGE_TIMEOUT_SECONDS",
    "ENGINE_RSS_MB_V5_SERVER",
    "ENGINE_RSS_MB_V6_SMALL",
    "GLOBAL_SLOT_KEY",
    "EngineSpec",
    "GlobalSlotSpec",
    "OcrPageOutcome",
    "OcrPageTask",
    "OcrPoolConfig",
    "OcrProcessPool",
    "OcrSlotTimeout",
    "RedisSlotLimiter",
    "batch_deadline_seconds",
    "build_engine",
    "dedupe_page_tasks",
    "engine_rss_mb",
    "init_worker",
    "recognize_page_image",
    "resolve_pool_config",
    "workers_within_budget",
]
