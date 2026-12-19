"""轻量有界并发闸门：进程内 ``BoundedSemaphore`` + 可选 Redis ZSET 租约。

## 为什么要有它

dsh 每跑一轮起一个常驻 node 子进程，而 ``_HarnessPool`` 的容量只在**本进程**内
有效：多 worker 部署下每个 worker 各有一份执行位，全机就没有上限了。本模块补的是
一层**跨 worker 共享**的容量上限——占不到就立刻返回 ``False``（不排队），由调用方
翻译成 ``BUSY``。

## 两层，谁都不能少

1. 进程内 ``BoundedSemaphore`` —— 永远生效。Redis 不可用（开发环境 LocMemCache、
   单测）时它就是唯一那道闸，所以本地不会「没 Redis 就没有上限」。
2. Redis ZSET 租约 —— 客户端可用时追加。``score`` 是租约过期时刻，占位脚本先
   ``ZREMRANGEBYSCORE`` 清过期租约再数 ``ZCARD``，所以进程被 kill 不会把容量永久
   占死（最坏占一个 :data:`LEASE_TTL_SECONDS`）。整段判断与占位在同一条 Lua 里原子
   执行，不存在「数完还没加进去」被别的 worker 插队的窗口。

   持有期间每 :data:`HEARTBEAT_SECONDS` 秒续期一次（只推自己那条 member 的 score，
   member 不在就不复活）。**没有心跳时 TTL 必须大于任务时长**：dsh 一轮最长
   1800s（``services/chat/detached.py::DETACHED_TIMEOUT_S``），TTL 300s 的话长对话
   租约早已过期、被别的 worker 清理并再占走 → 全机并发静默超发。有心跳后 TTL 只
   表示「心跳停止多久算死」（进程猝死 5 分钟内自愈），与任务时长解耦。

两层是**与**关系：任一层没占到就整体失败，失败路径绝不留下半占的配额。
Redis 报错（连不上 / 超时 / ACL 变更）时降级为只占进程内那一层并留 warning——
闸门故障既不该变成「全部对话 BUSY」，也不该静默变成无上限。

## 接口刻意不带票据

``try_acquire()`` / ``release()`` 没有 token 参数：本实例内用栈记着每次占成功的
租约 member，``release()`` 弹最近一条。调用方必须**成对**调用（本仓调用方是
``_HarnessPool``，一个 harness 一格）。没有占位时 ``release()`` 是无操作——不会把
信号量减到超额（``BoundedSemaphore`` 那样会直接抛 ``ValueError``）。
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from typing import Any

logger = logging.getLogger(__name__)

#: Redis 键前缀：实际键是 ``{KEY_PREFIX}{name}``。
KEY_PREFIX = "fachuan:concurrency:"

#: 租约 TTL（秒）：正常结束会 ``ZREM``，这个数只兜「进程被 kill / 心跳停了」的
#: 僵尸租约——下一次占位或续期顺手清掉。**不**需要盖住任务时长（dsh 一轮上限
#: 1800s）：长任务靠 :data:`HEARTBEAT_SECONDS` 心跳持续续期。
LEASE_TTL_SECONDS = 300.0

#: 持有期间的心跳间隔（秒）：远小于 TTL，一次续期失败还有多次重试机会。
HEARTBEAT_SECONDS = 60.0

#: 闸门操作可能抛的具体异常（连接断 / 超时 / ACL 变更 / 协议错）。
#:
#: 不用裸宽捕获：异常棘轮禁止新增，而这里失败本来就该降级，具名元组反而更诚实
#: （与 ``pi/pool.py`` 的 ``_GATE_ERRORS`` / ``event_bus._CACHE_ERRORS`` 同口径）。
_REDIS_ERRORS: tuple[type[BaseException], ...] = (OSError, ValueError, TypeError, RuntimeError)
try:  # pragma: no cover - redis 随 RedisCache 一起装，这里只为类型收敛
    from redis.exceptions import RedisError as _RedisError

    _REDIS_ERRORS = (*_REDIS_ERRORS, _RedisError)
except ImportError:  # pragma: no cover
    pass

#: 占位脚本：清过期 → 数在飞 → 未满才 ``ZADD``。
#:
#: 与 pi 侧 INCR 版闸门的差别：**先数后加**，不是「加了再判断、超了再减」，所以
#: 不存在超额瞬间，满员时也少一次回滚往返。
#: ARGV = 现在(ms) / 上限 / 过期时刻(ms) / 租约 member / 键 PEXPIRE(ms)
_ACQUIRE_SCRIPT = """
local now = tonumber(ARGV[1])
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now)
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[2]) then
    return 0
end
redis.call('ZADD', KEYS[1], ARGV[3], ARGV[4])
redis.call('PEXPIRE', KEYS[1], ARGV[5])
return 1
"""

#: 释放脚本：只删自己那条租约（别人的 member 删不掉）。
_RELEASE_SCRIPT = """
return redis.call('ZREM', KEYS[1], ARGV[1])
"""

#: 续期脚本：只更新**自己**那条 member 的 score（member 不在就返回 0，
#: 不复活已被回收的租约）。ARGV: 租约 member / 新过期时刻(ms) / 键 PEXPIRE(ms)。
_RENEW_SCRIPT = """
local member = ARGV[1]
local expire_at = tonumber(ARGV[2])
local ttl_ms = ARGV[3]
if not redis.call('ZSCORE', KEYS[1], member) then
    return 0
end
redis.call('ZADD', KEYS[1], expire_at, member)
local ttl_left = redis.call('PTTL', KEYS[1])
if ttl_left < ttl_ms then
    redis.call('PEXPIRE', KEYS[1], ttl_ms)
end
return 1
"""


def _redis_client() -> Any:
    """原生 Redis 客户端；缓存后端不是 Redis（LocMem）时返回 ``None``。

    刻意延迟 import：测试经 ``event_bus`` 模块属性打桩（``monkeypatch.setattr(
    event_bus, "raw_redis_client", ...)``），模块级具名导入会把真实函数绑死、
    让桩静默失效。取法与 ``running_registry`` / ``pi.pool.`` 同源。
    """
    from ..services.event_bus import raw_redis_client

    return raw_redis_client()


class ConcurrencyGate:
    """有界并发闸门（语义见模块 docstring）。同一实例可被多个线程同时使用。"""

    def __init__(self, name: str, size: int, *, heartbeat_seconds: float | None = None) -> None:
        self._name = name
        self._size = max(1, int(size))
        self._key = f"{KEY_PREFIX}{name}"
        self._semaphore = threading.BoundedSemaphore(self._size)
        self._lock = threading.Lock()
        #: 本进程已占到、尚未 release 的租约 member。``None`` = 只占了进程内那一层
        #: （Redis 不可用，或占位脚本报错降级）。
        self._leases: list[str | None] = []
        #: 心跳间隔（秒）：0 / 负数关闭心跳（单测用）。默认取 :data:`HEARTBEAT_SECONDS`。
        self._heartbeat_seconds = HEARTBEAT_SECONDS if heartbeat_seconds is None else float(heartbeat_seconds)
        self._heartbeat_stop: threading.Event | None = None
        self._heartbeat_thread: threading.Thread | None = None

    @property
    def name(self) -> str:
        """闸门名（日志与 Redis 键用）。"""
        return self._name

    @property
    def size(self) -> int:
        """容量：本进程上限与 Redis 键里的上限是同一个数。"""
        return self._size

    @property
    def key(self) -> str:
        """Redis 租约键。"""
        return self._key

    @property
    def held(self) -> int:
        """本实例当前占着的格数（调用方持票数的真相）。"""
        with self._lock:
            return len(self._leases)

    def try_acquire(self) -> bool:
        """试着占一格（不阻塞、不抛异常）。

        Returns:
            ``True`` = 占到了（调用方必须 ``release()`` 归还）；
            ``False`` = 容量已满（**正常快速失败信号**，不是故障）。
        """
        if not self._semaphore.acquire(blocking=False):
            return False
        lease: str | None = None
        client = _redis_client()
        if client is not None:
            member = uuid.uuid4().hex
            taken = self._redis_take(client, member)
            if taken is False:
                # 全局容量满（别的 worker 占着）：把刚占的进程内那格还回去，
                # 失败路径绝不留下半占的配额。
                self._semaphore.release()
                return False
            if taken is True:
                lease = member
            # taken is None = Redis 报错，降级为只保留进程内那一层（见 _redis_take）
        with self._lock:
            self._leases.append(lease)
        if lease is not None:
            self._ensure_heartbeat()
        return True

    def release(self) -> None:
        """归还最近一次成功占位；没有占位时是无操作。"""
        with self._lock:
            if not self._leases:
                return
            lease = self._leases.pop()
            # 没有任何 Redis 租约了：立刻唤醒心跳线程退出（不用等下一个间隔）。
            # 同时清掉引用：否则紧接着的新 acquire 会看到「旧线程还活着」而跳过建新线程，
            # 旧线程随即退出 → 新租约没人续期。
            stop = self._heartbeat_stop if not any(m is not None for m in self._leases) else None
            if stop is not None:
                self._heartbeat_stop = None
                self._heartbeat_thread = None
        if stop is not None:
            stop.set()
        if lease is not None:
            client = _redis_client()
            if client is not None:
                try:
                    client.eval(_RELEASE_SCRIPT, 1, self._key, lease)
                except _REDIS_ERRORS:
                    # best-effort：Redis 抖动不该中断调用方收尾（关闭 harness /
                    # BUSY 清理路径），漏删的租约由 TTL 兜底；但要留痕，否则
                    # 「全机容量莫名满着」无从查起。
                    logger.warning("释放并发闸门租约失败 name=%s（TTL 自愈）", self._name, exc_info=True)
        self._semaphore.release()

    def _ensure_heartbeat(self) -> None:
        """确保心跳线程在跑（拿到 Redis 租约才需要；已活着则不重启）。"""
        if self._heartbeat_seconds <= 0:
            return
        with self._lock:
            if self._heartbeat_thread is not None and self._heartbeat_thread.is_alive():
                return
            stop = threading.Event()
            thread = threading.Thread(
                target=self._heartbeat_loop,
                args=(stop,),
                name=f"concurrency-gate-heartbeat-{self._name}",
                daemon=True,
            )
            self._heartbeat_stop = stop
            self._heartbeat_thread = thread
            thread.start()

    def _heartbeat_loop(self, stop: threading.Event) -> None:
        """每 :data:`HEARTBEAT_SECONDS` 秒续期一次自己持有的租约；无租约即退。"""
        while not stop.wait(self._heartbeat_seconds):
            with self._lock:
                members = [m for m in self._leases if m is not None]
            if not members:
                break
            self._renew_members(members)
        with self._lock:
            if self._heartbeat_thread is threading.current_thread():
                self._heartbeat_thread = None
                self._heartbeat_stop = None

    def _renew_members(self, members: list[str]) -> None:
        """续期给定 member（取不到客户端 = 缓存已不是 Redis，跳过）。"""
        client = _redis_client()
        if client is None:
            return
        now_ms = int(time.time() * 1000)
        ttl_ms = int(LEASE_TTL_SECONDS * 1000)
        for member in members:
            # 续期期间可能已被 release：只续还在 self._leases 里的（省一次白跑）
            with self._lock:
                if member not in self._leases:
                    continue
            try:
                renewed = int(client.eval(_RENEW_SCRIPT, 1, self._key, member, now_ms + ttl_ms, ttl_ms))
            except _REDIS_ERRORS:
                logger.warning(
                    "并发闸门租约续期失败 name=%s lease=%s（下次心跳重试）", self._name, member, exc_info=True
                )
                continue
            if renewed != 1:
                # 自己的 member 已不在 ZSET（租约过期被回收 / 键被清空）：再续也续不回来
                # （续期只更新已存在的 member），停掉并留痕——全机容量已不再把本轮算进去。
                logger.warning("并发闸门租约已失效 name=%s lease=%s（停止续期）", self._name, member)

    def _redis_take(self, client: Any, member: str) -> bool | None:
        """在 Redis ZSET 租约层占一格。

        Returns:
            ``True`` = 占到；``False`` = 全局容量满；``None`` = Redis 报错
            （调用方降级为进程内那一层）。
        """
        now_ms = int(time.time() * 1000)
        ttl_ms = int(LEASE_TTL_SECONDS * 1000)
        try:
            return bool(
                client.eval(
                    _ACQUIRE_SCRIPT,
                    1,
                    self._key,
                    now_ms,
                    self._size,
                    now_ms + ttl_ms,
                    member,
                    ttl_ms,
                )
            )
        except _REDIS_ERRORS:
            logger.warning(
                "并发闸门 Redis 租约不可用，降级为进程内（name=%s，容量 %s）",
                self._name,
                self._size,
                exc_info=True,
            )
            return None
