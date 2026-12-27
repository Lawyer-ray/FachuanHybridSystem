"""会话事件总线 —— 把 agent 产出的事件推给对应的 SSE 连接。

## 为什么需要总线

审批走的是独立 HTTP 回调（pi extension → Django），这条链路和「发起对话的那条
SSE 连接」不在同一个调用栈里。要在这里把 ``approval_request`` 推给前端，
就必须有一个按会话寻址的通道。

## 跨进程（Redis）

单 worker 时纯进程内队列就够。但生产是多 worker 部署：**审批回调可能落在
worker A，而用户的 SSE 连接在 worker B**。若只用进程内队列，事件会永远
送不到前端——表现为审批必定超时。

因此分两层：

```
publish(session_id, event)
  ├─ 直接投递给本进程的订阅者（快路径，同 worker 场景零开销）
  └─ 写入 Redis list（跨进程，供其他 worker 消费）

每个 worker 跑一个 relay 协程：
  while True: 从 Redis list 弹出 → 投递给本进程订阅者
```

- 无 Redis（开发环境 InMemoryCache）时自动退化为纯进程内，行为不变
- relay 用 ``asyncio`` 协程而非线程，与 SSE 循环共享事件循环
- 事件带 ``origin`` 标记，本进程已投递过的不再重复投递（避免双发）

## 背压

本地订阅队列有上限，超了丢最旧的并告警，避免慢客户端把内存吃光。
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any

from django.core.cache import cache

logger = logging.getLogger(__name__)

#: 缓存/计数类的可重试异常。
#:
#: 为什么不用宽泛的异常捕获：仓库有棘轮门禁
#: （``tests/ci/structure/test_exception_ratchet.py``）禁止扩大宽 except；
#: 这两个位置（跨进程订阅计数）失败本来就该降级，用具体类型反而更诚实。
_CACHE_ERRORS: tuple[type[BaseException], ...] = (OSError, ValueError, TypeError, RuntimeError)
try:  # pragma: no cover - redis 一定装了（RedisCache 依赖），这里只为类型收敛
    from redis.exceptions import RedisError as _RedisError

    _CACHE_ERRORS = (*_CACHE_ERRORS, _RedisError)
except ImportError:  # pragma: no cover
    pass

MAX_QUEUED = 256
REDIS_KEY_PREFIX = "agent:bus:"
#: 跨 worker 的「有人在看这个会话」计数键。审批层靠它区分
#: 「真没人看 → 挂起等离线审批」与「有人在别的 worker 看 → 走在线超时」。
#: 不能拿 ``redis_cache_enabled()`` 代替：生产用 Redis，那个表达式恒真，
#: 会让离线审批这条路永远不可达。
SUBSCRIBER_KEY_PREFIX = "agent:bus:subs:"
SUBSCRIBER_TTL = 3600
RELAY_POLL_INTERVAL = 0.05
#: 事件在 Redis 里的存活时间，防止无人消费时无限堆积
REDIS_TTL = 60
#: 单个会话在 Redis 里最多堆积的事件数
REDIS_MAX_LEN = 500

#: 本进程唯一标识，用于跳过自己发出的事件
_PROCESS_ID = uuid.uuid4().hex[:12]


#: 「配置了 Redis 却拿不到原生客户端」告警的最小间隔（秒）。
#: 调用点可能按帧 / 按轮询高频调用，不限频会把日志刷爆、反而掩盖真问题。
_RAW_REDIS_WARNING_INTERVAL_S = 300.0
_last_raw_redis_warning_at: float = 0.0


def _redis_client() -> Any:
    """拿原生 redis 客户端（严格模式：不可用时抛 ``RuntimeError``）。

    只给 list 中继用（``_publish_redis`` / ``_drain_redis``）——那里必须有原生客户端
    才能跨 worker 投递，坏了就该明确报错。Django 4.x 的 ``cache.client`` 与 5.x/6.x
    的 ``cache._cache``（``RedisCacheClient``）都兼容：优先走
    ``get_client(write=True)``，再回退旧的 ``cache.client``。

    与 :func:`raw_redis_client` 语义不同：后者给可降级功能用，不可用时返回 ``None``，
    两者不可互换。
    """
    inner = getattr(cache, "_cache", None)
    if inner is not None and hasattr(inner, "get_client"):
        return inner.get_client(write=True)
    legacy = getattr(cache, "client", None)
    if legacy is not None:
        return legacy.get_client(write=True)
    raise RuntimeError("当前缓存后端不支持原生 Redis 操作")


def _client_from_get_client(holder: Any) -> Any:
    """从带 ``get_client`` 的缓存客户端对象取原生 redis 客户端。

    Django 3.2–6.x 的 ``RedisCacheClient.get_client(key=None, *, write=False)`` 接受
    ``write`` 关键字；极旧 / 自定义后端可能只有无参 ``get_client()``，故 ``TypeError``
    时退回无参调用。取不到返回 ``None``。
    """
    getter = getattr(holder, "get_client", None)
    if not callable(getter):
        return None
    try:
        return getter(write=True)
    except TypeError:
        return getter()


def _warn_if_redis_client_missing() -> None:
    """缓存配置声明是 Redis 却取不到原生客户端：限频打 WARNING。"""
    global _last_raw_redis_warning_at
    if not redis_cache_enabled():
        return
    now = time.monotonic()
    if _last_raw_redis_warning_at and now - _last_raw_redis_warning_at < _RAW_REDIS_WARNING_INTERVAL_S:
        return
    _last_raw_redis_warning_at = now
    logger.warning(
        "缓存后端配置为 Redis，但未取到原生 redis 客户端：工具取消 / SSE 帧号回放 / 跨 worker 路由 / 并发闸门将静默降级"
    )


def raw_redis_client() -> Any:
    """原生 redis 客户端（best-effort）；不可用返回 ``None``，不抛。

    Django 6.1 的 ``RedisCache._cache`` 是 ``RedisCacheClient`` 实例，它没有 ``_cache``
    属性，原生客户端要经 ``get_client(write=True)`` 取；旧实现只认
    ``cache._cache._cache`` 链，升级后在 Redis 已配置的情况下也恒返回 ``None``
    （N-R3-09）。因此按以下顺序兼容：

    1. ``cache._cache.get_client(write=True)``（Django 3.2–6.x ``RedisCache``）；
    2. ``cache.client.get_client(write=True)``（Django 4.x 旧属性）；
    3. ``cache._cache._cache``（旧链 / 自定义后端兜底）。

    Stream 持久化 / live_sessions 路由 / pool 闸门 / 工具取消统一从这里取，避免多处
    各自 getattr 的取法漂移。与 :func:`_redis_client` 语义不同：后者严格、不可用时
    抛错（list 中继专用）；本函数必须能静默降级（非 Redis 开发环境返回 ``None``）。
    若 ``redis_cache_enabled()`` 为真却取不到客户端（配置或 Django 版本兼容出问题），
    会打一条限频 WARNING，避免再次静默退化。
    """
    try:
        inner = getattr(cache, "_cache", None)
        if inner is not None:
            client = _client_from_get_client(inner)
            if client is not None:
                return client
        legacy = getattr(cache, "client", None)
        if legacy is not None and legacy is not inner:
            client = _client_from_get_client(legacy)
            if client is not None:
                return client
        # 旧 Django 链 / 自定义后端：cache._cache._cache 直接就是原生客户端。
        if inner is not None:
            raw = getattr(inner, "_cache", None)
            if raw is not None:
                return raw
    except Exception:
        # 缓存后端未配置 / 依赖缺失 / 自定义后端异常：按不可用处理，调用方会降级。
        pass
    _warn_if_redis_client_missing()
    return None


def redis_cache_enabled() -> bool:
    """缓存后端是否是 Redis（决定跨进程分发是否可用）。

    approval.py 的跨 worker 决定读写也依赖同一判定，统一从这里取。
    """
    try:
        from django.conf import settings

        backend = str(((settings.CACHES or {}).get("default") or {}).get("BACKEND", ""))
    except Exception:
        return False
    return "redis" in backend.lower()


def _bump_subscribers(session_id: str, delta: int) -> None:
    """跨 worker 订阅计数 +1/-1（无 Redis 时静默跳过）。

    计数带 TTL 只是为了兜「进程被杀没走到 unregister」的泄漏；不刷新不重入。
    """
    if not redis_cache_enabled():
        return
    key = f"{SUBSCRIBER_KEY_PREFIX}{session_id}"
    try:
        if delta > 0:
            cache.add(key, 0, SUBSCRIBER_TTL)
            cache.incr(key)
        else:
            if int(cache.decr(key) or 0) <= 0:
                cache.delete(key)
    except _CACHE_ERRORS:
        logger.warning("更新跨进程订阅者计数失败: %s", session_id, exc_info=True)


class EventBus:
    """按会话分发事件的进程内总线 + Redis 跨进程中继。"""

    def __init__(self) -> None:
        self._subscribers: dict[str, list[asyncio.Queue[dict[str, Any]]]] = {}
        self._lock = asyncio.Lock()
        self._relay_task: asyncio.Task[None] | None = None
        self._relay_stop = False

    # ── 订阅 ────────────────────────────────────────────────────────────────

    async def register(self, session_id: str) -> asyncio.Queue[dict[str, Any]]:
        """为一个会话登记订阅队列。"""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        async with self._lock:
            self._subscribers.setdefault(session_id, []).append(queue)
        self._ensure_relay()
        await asyncio.to_thread(_bump_subscribers, session_id, 1)
        return queue

    async def unregister(self, session_id: str, queue: asyncio.Queue[dict[str, Any]]) -> None:
        """注销订阅队列。"""
        async with self._lock:
            queues = self._subscribers.get(session_id)
            if not queues:
                return
            try:
                queues.remove(queue)
            except ValueError:
                return
            if not queues:
                self._subscribers.pop(session_id, None)
        await asyncio.to_thread(_bump_subscribers, session_id, -1)

    async def remote_subscriber_count(self, session_id: str) -> int:
        """跨进程订阅者数（Redis 计数）；无 Redis 时恒 0。

        含本进程（register 时也 +1），但调用方已经先用 ``has_subscribers``
        判过本地，重复计数不影响结论。
        """
        if not redis_cache_enabled():
            return 0

        def _read() -> int:
            try:
                return int(cache.get(f"{SUBSCRIBER_KEY_PREFIX}{session_id}") or 0)
            except _CACHE_ERRORS:
                logger.warning("读取跨进程订阅者计数失败: %s", session_id, exc_info=True)
                return 0

        return await asyncio.to_thread(_read)

    async def subscriber_count(self, session_id: str) -> int:
        async with self._lock:
            return len(self._subscribers.get(session_id, ()))

    async def has_subscribers(self, session_id: str) -> bool:
        return await self.subscriber_count(session_id) > 0

    # ── 发布 ────────────────────────────────────────────────────────────────

    async def publish(self, session_id: str, event: dict[str, Any]) -> int:
        """向会话的订阅者推送事件，返回本进程送达数量。

        同时写入 Redis，供其他 worker 的订阅者消费。
        P2-1：同时写入 Redis Stream（带自增 seq），SSE 断线重连时回放。
        """
        # P2-1 SSE 断线续传：事件持久化到 Redis Stream（Redis I/O 放线程，别阻塞事件循环）
        if redis_cache_enabled():
            await asyncio.to_thread(_append_to_stream, session_id, event)

        delivered = await self._deliver_local(session_id, event, skip_origin=_PROCESS_ID)

        if redis_cache_enabled():
            await self._publish_redis(session_id, event)

        return delivered

    async def _deliver_local(
        self,
        session_id: str,
        event: dict[str, Any],
        *,
        skip_origin: str = "",
    ) -> int:
        """投递给本进程的订阅者。"""
        if skip_origin and event.get("_origin") == skip_origin:
            return 0
        async with self._lock:
            queues = list(self._subscribers.get(session_id, ()))
        delivered = 0
        for queue in queues:
            if queue.qsize() >= MAX_QUEUED:
                logger.warning(
                    "订阅队列积压超过 %s，丢弃最旧事件: session=%s",
                    MAX_QUEUED,
                    session_id,
                )
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    # 已被消费者取走，无需丢弃
                    logger.debug("积压丢弃时队列已空: session=%s", session_id)
            await queue.put(event)
            delivered += 1
        return delivered

    # ── Redis 跨进程 ────────────────────────────────────────────────────────

    async def _publish_redis(self, session_id: str, event: dict[str, Any]) -> None:
        """把事件写入 Redis list（带 origin 标记）。"""

        def _write() -> None:
            payload = json.dumps({**event, "_origin": _PROCESS_ID}, ensure_ascii=False, default=str)
            key = f"{REDIS_KEY_PREFIX}{session_id}"
            try:
                client = _redis_client()
                client.rpush(key, payload)
                client.ltrim(key, -REDIS_MAX_LEN, -1)
                client.expire(key, REDIS_TTL)
            except Exception:
                logger.warning("写入 Redis 事件失败（已降级为进程内）: %s", session_id, exc_info=True)

        await asyncio.to_thread(_write)

    def _ensure_relay(self) -> None:
        """确保本进程的 Redis 中继协程在跑。"""
        if not redis_cache_enabled():
            return
        if self._relay_task is not None and not self._relay_task.done():
            return
        self._relay_stop = False
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._relay_task = loop.create_task(self._relay_loop())

    async def _relay_loop(self) -> None:
        """从 Redis 拉取其他 worker 发出的事件，投递给本进程订阅者。"""
        while not self._relay_stop:
            try:
                await self._drain_redis()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("Redis 中继异常", exc_info=True)
            await asyncio.sleep(RELAY_POLL_INTERVAL)

    async def _drain_redis(self) -> None:
        """把当前所有会话的 Redis 队列取空并投递。"""
        async with self._lock:
            session_ids = list(self._subscribers.keys())
        if not session_ids:
            return

        def _read(sid: str) -> list[str]:
            key = f"{REDIS_KEY_PREFIX}{sid}"
            try:
                client = _redis_client()
                pipe = client.pipeline()
                pipe.lrange(key, 0, -1)
                pipe.delete(key)
                result = pipe.execute()
                raw = result[0] if result else []
                return [item.decode() if isinstance(item, bytes) else item for item in raw]
            except Exception:
                return []

        for sid in session_ids:
            raw_items = await asyncio.to_thread(_read, sid)
            for raw in raw_items:
                try:
                    event = json.loads(raw)
                except (json.JSONDecodeError, TypeError):
                    continue
                if event.get("_origin") == _PROCESS_ID:
                    continue  # 自己发的，本地已投递过
                event.pop("_origin", None)
                await self._deliver_local(sid, event)

    async def stop_relay(self) -> None:
        """停止中继（测试 / 进程退出）。"""
        self._relay_stop = True
        if self._relay_task is not None:
            self._relay_task.cancel()
            try:
                await self._relay_task
            except asyncio.CancelledError:
                # 正常取消路径，不记录
                pass
            except Exception:
                logger.debug("中继协程结束时抛错（已忽略）", exc_info=True)
            self._relay_task = None


_bus = EventBus()


def get_bus() -> EventBus:
    """获取进程内单例总线。"""
    return _bus


# ── P2-1 SSE 断线续传：Redis Stream 事件持久化 ──────────────────────────────

_EVENT_STREAM_PREFIX = "agent:sse:stream:"
_EVENT_STREAM_TTL = 300  # 5 分钟（覆盖重连窗口）

#: 帧号冲突时的抬升跨度（见 :func:`record_frame` 的 XADD 重试）。取 1 分钟：
#: 足够跨过任何「另一个 worker 的时钟比你快一点」的偏差，又不会把序号撑得离谱。
_SEQ_SKEW_JUMP = 60_000


def record_frame(session_id: str, event: dict[str, Any]) -> int | None:
    """把一个事件作为一帧写入会话的 Redis Stream，返回帧号；失败返回 ``None``。

    帧号 = ``INCR {stream}:seq``，XADD 的 entry id 固定为 ``"{seq}-0"``。这是
    全仓**唯一**的帧号来源：``_append_to_stream``（总线事件落 Stream）与 SSE 的
    ``id:`` 行（``chat_api._stamped``）都走这里，前端的 ``last_event_id`` 才和
    Stream entry id 同量纲。

    向后兼容：老实现不传 ``id=``，交给 XADD 自生成毫秒时间戳 entry id。新式帧号
    若从 1 起跳会小于 Stream 里已有的毫秒 id，而 XADD 要求 id 严格递增，直接报错
    ——所以帧号落后于毫秒时钟时先抬到时钟之上（首次使用必然走这条路径，顺带自愈
    「计数器被清掉 / 多 worker 同时首用」的竞态）。``seq`` key **不设过期**：一旦
    过期计数就掉回小值，同一条 Stream 里马上出现「新 id 小于旧 id」。

    Returns:
        帧号；Redis 未启用 / 客户端不可用 / 任何 Redis 异常 → ``None``（调用方
        退化为不发 ``id:`` 行），本函数永不抛。
    """
    if not redis_cache_enabled():
        return None
    try:
        import redis

        client = raw_redis_client()
        if not client or not isinstance(client, redis.Redis):
            return None
        key = f"{_EVENT_STREAM_PREFIX}{session_id}"
        seq_key = f"{key}:seq"
        seq = int(client.incr(seq_key))
        now_ms = int(time.time() * 1000)
        if seq < now_ms:
            seq = int(client.incrby(seq_key, now_ms - seq + 1))
        # 键值都显式标 ``Any``：redis 的 xadd 存根把参数声明成
        # ``dict[bytes|str|int|float, ...]``，而 dict 在键上是**不变参数**，
        # ``dict[str, str]`` 会被判成不兼容（mypy 全量门要求 0 错）。
        payload: dict[Any, Any] = {"seq": str(seq), "data": json.dumps(event, ensure_ascii=False)}
        try:
            client.xadd(key, payload, id=f"{seq}-0", maxlen=REDIS_MAX_LEN, approximate=True)
        except _CACHE_ERRORS:
            # 跨 worker 竞态：另一个 worker 已经用更大的 id 写过（它的时钟更快 /
            # 抬头更早），而 XADD 要求 id 严格递增 → 这一条被拒。若就此放弃，
            # 该 worker 的**每一条**控制帧都会静默进不了 Stream（实时仍送达，
            # 但永远不可回放、前端游标也不前进）。抬一大段再试一次；仍失败就归
            # 零为“没帧号”，调用方退化为不发 ``id:`` 行。
            logger.debug("XADD entry id 非单调，抬升帧号后重试: %s", session_id)
            seq = int(client.incrby(seq_key, _SEQ_SKEW_JUMP))
            client.xadd(key, payload, id=f"{seq}-0", maxlen=REDIS_MAX_LEN, approximate=True)
        client.expire(key, _EVENT_STREAM_TTL)
        return seq
    except Exception:
        logger.warning("事件写 Redis Stream 失败（不影响实时投递）", exc_info=True)
        return None


def _append_to_stream(session_id: str, event: dict[str, Any]) -> None:
    """事件写入 Redis Stream（帧号与 entry id 由 :func:`record_frame` 统一生成）。"""
    record_frame(session_id, event)


def replay_events(session_id: str, last_event_id: int) -> list[dict[str, Any]]:
    """断线重连：回放 ``last_event_id`` 之后的事件（P2-1）。

    ``last_event_id`` 是 :func:`record_frame` 生成的帧号，对应 entry id
    ``"{seq}-0"``；``0`` = 全量，``>0`` 用 XRANGE 的排他下界 ``"({cursor}"``。
    旧实现拿 ``last_event_id + 1`` 当 ``min``——XRANGE 把 ``min`` 当 entry id
    （毫秒时间戳）解释，而帧号是另一个量纲，游标永远匹配不上，回放恒失效。

    Returns:
        事件列表（已剥掉 ``_origin`` / ``_seq`` 等内部键）；Redis 不可用或
        Stream 过期返回空列表（前端退化为重拉历史）。
    """
    if not redis_cache_enabled():
        return []
    try:
        import redis

        client = raw_redis_client()
        if not client or not isinstance(client, redis.Redis):
            return []
        key = f"{_EVENT_STREAM_PREFIX}{session_id}"
        lower = f"({last_event_id}" if last_event_id > 0 else "-"
        entries = client.xrange(key, min=lower, max="+") or []
        events: list[dict[str, Any]] = []
        for _entry_id, fields in entries:
            # fields 可能是 None（stubs 联合类型；极端断连窗口下防御）
            if not fields:
                continue
            # 原生客户端的 decode_responses 默认是 False：fields 的键值都是 bytes，
            # 只按 str 键取会永远拿到默认值（回放出一串空事件）。
            raw = fields.get("data")
            if raw is None:
                raw = fields.get(b"data")
            if isinstance(raw, bytes):
                raw = raw.decode()
            if not raw:
                continue
            try:
                event = json.loads(raw)
            except (ValueError, TypeError):
                continue
            if not isinstance(event, dict):
                continue
            # 内部键只在传输链路里有用（``_origin`` = 跨 worker 去重标记，
            # ``_seq`` = 帧号），回放出去会被前端当成事件字段。
            events.append({k: v for k, v in event.items() if not str(k).startswith("_")})
        return events
    except Exception:
        logger.warning("事件回放失败", exc_info=True)
        return []
