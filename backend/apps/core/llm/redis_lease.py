"""基于 Redis ZSET + Lua 的跨进程 Key 原子租约引擎（中央 Key Broker 底座）。

## 为什么需要它

旧实现把在飞计数放在进程内（``KeyPool._active`` / ``KeyScheduler._inflight``），
配合 ``FACHUAN_LLM_PROCESS_COUNT`` 按进程数把 ``concurrency_per_key`` 往下折算。
一旦进程数超过单 Key 并发上限（如 ``concurrency_per_key=3`` 且进程数 ≥ 4），
``max(1, 3 // N) == 1`` 导致总在飞上限变成 ``1 × N > 3``，数学上必然顶穿网关。

本模块把「选 Key + 记在飞 + 过期自愈 + 幂等归还」全部收进 Redis 原子 Lua 脚本：

- **数据结构**：每把 Key 一个 ZSET（``llm:lease:{provider}:{key_id}``），
  ``member = lease_id``（UUID），``score = expire_ts``（Unix 秒）。
- **单次原子 RTT 选槽**：Lua 内先 ``ZREMRANGEBYSCORE -inf now`` 清理已崩溃进程的残留租约，
  跳过冷却中的 Key，按「跨进程共享轮转游标 + 在飞数最少」选出最优 Key 并 ``ZADD``。
- **不漏槽、不误减**：进程被 ``kill -9`` 或 ``gunicorn max_requests`` 回收时，
  单条租约到 TTL 自动过期被清理；正常释放用 ``ZREM key lease_id``，重复释放或超时后
  迟到释放都不会误伤其他请求。
- **统一命名空间**：``KeyPool``（服务通道 + MCP 检索）、``KeyScheduler``（多答/压缩）、
  以及独立 HTTP ``KeyBroker`` 服务共用同一组 Redis ZSET 键，消除多套记账分裂。
- **fail-open 降级**：未配 Redis（单测 / 本地 LocMem）或 Redis 抖动时，明确返回不可用，
  由上层平滑退化为进程内记账（异常集合收敛到 ``CACHE_ERRORS``，不引入宽捕获）。
"""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any

from apps.core.infrastructure.cache import CACHE_ERRORS, _hash_key_component
from apps.core.llm.key_health import _safe_provider_segment

logger = logging.getLogger(__name__)

#: 独立 Broker 进程或自定义部署可显式指定 Redis URL；未设时复用 Django cache 的 Redis 客户端。
REDIS_URL_ENV = "FACHUAN_KEY_BROKER_REDIS_URL"

#: Redis 键前缀（所有租约键与轮转游标统一收口于此）。
LEASE_KEY_PREFIX = "llm:lease"

#: 单条租约默认 TTL（秒）。长请求（最高 300s）可通过 ``lease_ttl`` 覆盖或定期 ``renew_lease`` 续期。
DEFAULT_LEASE_TTL_SECONDS = 120.0
MIN_LEASE_TTL_SECONDS = 10.0
MAX_LEASE_TTL_SECONDS = 600.0

#: Key 摘要缓存上限（防异常动态输入导致内存无界增长）。
_KEY_ID_CACHE_MAX = 4096
_key_id_cache: dict[tuple[str, str], str] = {}
_key_id_lock = threading.Lock()

#: 独立 Redis 连接缓存（仅在显式配置 ``FACHUAN_KEY_BROKER_REDIS_URL`` 时启用）。
_standalone_client_lock = threading.Lock()
_standalone_client: tuple[str, Any] | None = None


# ── Lua 原子脚本 ─────────────────────────────────────────────────────────────

#: 原子占 1 个槽位（单次请求：KeyPool / HTTP Key Broker）。
#:
#: KEYS[1]       : 跨进程轮转游标键（``llm:lease:{provider}:cursor``）
#: KEYS[2..N+1]  : 候选健康 Key 的 ZSET 键列表
#: ARGV[1]       : now（Unix 秒浮点）
#: ARGV[2]       : ttl（租约秒数）
#: ARGV[3]       : limit（每 Key 并发上限；0 表示不限）
#: ARGV[4]       : lease_id（本次租约唯一 ID）
#: ARGV[5]       : allow_over_limit（"1" = 全满时超限选负载最低的一把；"0" = 全满返回 0）
#:
#: 返回值：
#:   > 0  : 正常占槽，值为 1-based 候选下标
#:   < 0  : 全满且 allow_over_limit=1 时的超限占槽，绝对值为 1-based 候选下标
#:   0    : 全满且 allow_over_limit=0（调用方排队等待或背压）
_ACQUIRE_ONE_LUA = """
local total = #KEYS - 1
if total <= 0 then
    return 0
end

local now = tonumber(ARGV[1])
local ttl = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local lease_id = ARGV[4]
local allow_over = tonumber(ARGV[5]) or 0

local cursor = redis.call('INCR', KEYS[1]) - 1
redis.call('EXPIRE', KEYS[1], 86400)
local start = (cursor % total)

local best_under_idx = 0
local best_under_cnt = -1
local best_any_idx = 0
local best_any_cnt = -1

for offset = 0, total - 1 do
    local idx = ((start + offset) % total) + 1
    local zkey = KEYS[idx + 1]
    redis.call('ZREMRANGEBYSCORE', zkey, '-inf', now)
    local cnt = redis.call('ZCARD', zkey)
    if best_any_idx == 0 or cnt < best_any_cnt then
        best_any_idx = idx
        best_any_cnt = cnt
    end
    if limit == 0 or cnt < limit then
        if best_under_idx == 0 or cnt < best_under_cnt then
            best_under_idx = idx
            best_under_cnt = cnt
            if cnt == 0 then
                break
            end
        end
    end
end

local expire_at = now + ttl
local key_ttl = math.ceil(ttl) + 30

if best_under_idx > 0 then
    local target = KEYS[best_under_idx + 1]
    redis.call('ZADD', target, expire_at, lease_id)
    redis.call('EXPIRE', target, key_ttl)
    return best_under_idx
end

if allow_over == 1 and best_any_idx > 0 then
    local target = KEYS[best_any_idx + 1]
    redis.call('ZADD', target, expire_at, lease_id)
    redis.call('EXPIRE', target, key_ttl)
    return -best_any_idx
end

return 0
"""

#: 原子占多把**互不相同**的槽位（多答轮次分配：KeyScheduler）。
#:
#: KEYS[1]       : 跨进程轮转游标键
#: KEYS[2..N+1]  : 候选 Key 的 ZSET 键列表
#: ARGV[1]       : now（Unix 秒浮点）
#: ARGV[2]       : ttl（租约秒数）
#: ARGV[3]       : limit（每 Key 并发上限；0 表示不限）
#: ARGV[4]       : count（需要几把）
#: ARGV[5..]     : count 个 lease_id（每个槽位一个）
#:
#: 返回值：{saturated_flag, idx_1, idx_2, ..., idx_count}
#:   saturated_flag = 1 表示有槽位因饱和或 Key 不足而走了 best-effort 复用
#:   idx_k = 1-based 候选下标
_ACQUIRE_BATCH_LUA = """
local total = #KEYS - 1
local count = tonumber(ARGV[4]) or 0
if total <= 0 or count <= 0 then
    return {0}
end

local now = tonumber(ARGV[1])
local ttl = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])

local cursor = redis.call('INCRBY', KEYS[1], count) - count
redis.call('EXPIRE', KEYS[1], 86400)
local start = (cursor % total)

local counts = {}
local order = {}
for offset = 0, total - 1 do
    local idx = ((start + offset) % total) + 1
    local zkey = KEYS[idx + 1]
    redis.call('ZREMRANGEBYSCORE', zkey, '-inf', now)
    counts[idx] = redis.call('ZCARD', zkey)
    order[offset + 1] = idx
end

-- 按在飞数升序稳定排序（同等负载保留轮转顺序）
table.sort(order, function(a, b)
    if counts[a] ~= counts[b] then
        return counts[a] < counts[b]
    end
    local pos_a = (a - 1 - start) % total
    local pos_b = (b - 1 - start) % total
    return pos_a < pos_b
end)

local chosen = {}
local used = {}
for i = 1, total do
    if #chosen >= count then
        break
    end
    local idx = order[i]
    if limit == 0 or counts[idx] < limit then
        chosen[#chosen + 1] = idx
        used[idx] = true
    end
end

local saturated = 0
if #chosen < count then
    saturated = 1
    -- 先从未选中的里挑在飞数最低的，再循环复用
    for i = 1, total do
        if #chosen >= count then
            break
        end
        local idx = order[i]
        if not used[idx] then
            chosen[#chosen + 1] = idx
            used[idx] = true
        end
    end
    local wrap = 0
    while #chosen < count do
        local idx = ((start + wrap) % total) + 1
        chosen[#chosen + 1] = idx
        wrap = wrap + 1
    end
end

local expire_at = now + ttl
local key_ttl = math.ceil(ttl) + 30
local result = {saturated}
for i = 1, count do
    local idx = chosen[i]
    local lease_id = ARGV[4 + i]
    local zkey = KEYS[idx + 1]
    redis.call('ZADD', zkey, expire_at, lease_id)
    redis.call('EXPIRE', zkey, key_ttl)
    result[#result + 1] = idx
end

return result
"""

#: 幂等归还单条租约（不误伤同 Key 的其他请求）。
_RELEASE_LUA = """
return redis.call('ZREM', KEYS[1], ARGV[1])
"""

#: 续期单条租约（仅当 lease_id 仍在集合内时更新过期时间，绝不复活已释放的租约）。
_RENEW_LUA = """
local exists = redis.call('ZSCORE', KEYS[1], ARGV[1])
if not exists then
    return 0
end
local new_expire = tonumber(ARGV[2])
local key_ttl = tonumber(ARGV[3])
redis.call('ZADD', KEYS[1], new_expire, ARGV[1])
redis.call('EXPIRE', KEYS[1], key_ttl)
return 1
"""

#: 批量读取各 Key 当前在飞数（先清理过期租约，再返回 ZCARD 列表）。
_COUNTS_LUA = """
local now = tonumber(ARGV[1])
local out = {}
for i = 1, #KEYS do
    redis.call('ZREMRANGEBYSCORE', KEYS[i], '-inf', now)
    out[i] = redis.call('ZCARD', KEYS[i])
end
return out
"""


@dataclass(frozen=True)
class AcquiredLease:
    """单次原子占槽结果。"""

    candidate_pos: int
    lease_id: str
    zset_key: str
    expires_at: float
    over_limit: bool = False


@dataclass(frozen=True)
class BatchLeaseResult:
    """批量原子占槽结果（供多答 ``KeyScheduler`` 使用）。"""

    leases: tuple[AcquiredLease, ...]
    saturated: bool = False


def _current_pepper_tag() -> str:
    try:
        from django.conf import settings

        return str(getattr(settings, "SECRET_KEY", "") or "")[:16]
    except CACHE_ERRORS:
        return ""


def derive_key_id(api_key: str) -> str:
    """计算 Key 的跨进程稳定摘要并进程内缓存。

    ``_hash_key_component`` 采用 10,000 轮 PBKDF2-SHA256（约 1ms/次）以满足
    CodeQL ``py/weak-sensitive-data-hashing``。百把 Key 并发下若每次 acquire 重算，
    热路径会吃掉 ~100ms CPU；缓存后同一 Key 全生命周期只派生一次。
    """
    raw = (api_key or "").strip()
    if not raw:
        return "empty"
    cache_key = (_current_pepper_tag(), raw)
    with _key_id_lock:
        cached = _key_id_cache.get(cache_key)
        if cached is not None:
            return cached
    derived = _hash_key_component(raw)
    with _key_id_lock:
        if len(_key_id_cache) >= _KEY_ID_CACHE_MAX:
            _key_id_cache.clear()
        _key_id_cache[cache_key] = derived
    return derived


def lease_zset_key(provider: str, api_key: str, *, key_id: str | None = None) -> str:
    """构造某把 Key 的租约 ZSET 键（纯 ASCII、无明文 Key）。"""
    seg = _safe_provider_segment(provider)
    kid = key_id if key_id is not None else derive_key_id(api_key)
    return f"{LEASE_KEY_PREFIX}:{seg}:{kid}"


def cursor_key(provider: str) -> str:
    """构造某平台的跨进程轮转游标键。"""
    return f"{LEASE_KEY_PREFIX}:{_safe_provider_segment(provider)}:cursor"


def clamp_lease_ttl(ttl: float | None) -> float:
    if ttl is None:
        return DEFAULT_LEASE_TTL_SECONDS
    return max(MIN_LEASE_TTL_SECONDS, min(float(ttl), MAX_LEASE_TTL_SECONDS))


def _standalone_redis_client(url: str) -> Any | None:
    """按 URL 获取缓存的同步 Redis 客户端（独立 Broker 或显式覆盖场景）。"""
    global _standalone_client
    with _standalone_client_lock:
        if _standalone_client is not None and _standalone_client[0] == url:
            return _standalone_client[1]
    try:
        import redis

        client = redis.Redis.from_url(
            url,
            socket_connect_timeout=2.0,
            socket_timeout=2.0,
            health_check_interval=30,
        )
    except CACHE_ERRORS:
        logger.debug("初始化独立 Redis 租约客户端失败", exc_info=True)
        return None
    with _standalone_client_lock:
        _standalone_client = (url, client)
    return client


def get_redis_client() -> Any | None:
    """取原生 Redis 客户端；未配 Redis（如 LocMem）或不可用时返回 ``None``。

    优先级：
    1. ``FACHUAN_KEY_BROKER_REDIS_URL``（独立 Broker 进程或定向指定）；
    2. Django 默认 cache 后端（仅当后端为 Redis 时提取原生 ``redis.Redis``）。
    """
    explicit_url = (os.getenv(REDIS_URL_ENV) or "").strip()
    if explicit_url:
        return _standalone_redis_client(explicit_url)

    try:
        from django.conf import settings
        from django.core.cache import cache

        backend = str(((getattr(settings, "CACHES", None) or {}).get("default") or {}).get("BACKEND", ""))
        if "redis" not in backend.lower():
            return None

        inner = getattr(cache, "_cache", None)
        if inner is not None:
            raw = getattr(inner, "_cache", None)
            if raw is not None and hasattr(raw, "eval"):
                return raw
            get_client = getattr(inner, "get_client", None)
            if callable(get_client):
                client = get_client(write=True)
                if client is not None and hasattr(client, "eval"):
                    return client

        legacy = getattr(cache, "client", None)
        if legacy is not None and hasattr(legacy, "get_client"):
            client = legacy.get_client(write=True)
            if client is not None and hasattr(client, "eval"):
                return client
    except CACHE_ERRORS:
        logger.debug("获取 Django Redis 客户端失败，租约降级为进程内", exc_info=True)
    return None


def redis_leases_available() -> bool:
    """当前环境是否具备 Redis 分布式租约能力。"""
    return get_redis_client() is not None


def reset_caches() -> None:
    """清空内部缓存（仅供测试隔离使用）。"""
    global _standalone_client
    with _key_id_lock:
        _key_id_cache.clear()
    with _standalone_client_lock:
        _standalone_client = None


def acquire_one(
    provider: str,
    candidate_keys: list[str],
    *,
    limit: int,
    ttl: float = DEFAULT_LEASE_TTL_SECONDS,
    allow_over_limit: bool = False,
    key_ids: list[str] | None = None,
    client: Any | None = None,
) -> tuple[bool, AcquiredLease | None]:
    """原子占 1 个槽位。

    Returns:
        ``(backend_ok, lease)``：
        - ``(False, None)``：Redis 不可用或出错（调用方应 fail-open 降级到进程内）；
        - ``(True, None)``：Redis 正常，但全部候选 Key 均已满且 ``allow_over_limit=False``；
        - ``(True, AcquiredLease)``：成功占槽。
    """
    if not candidate_keys:
        return True, None
    redis_client = client if client is not None else get_redis_client()
    if redis_client is None:
        return False, None

    effective_ttl = clamp_lease_ttl(ttl)
    now = time.time()
    lease_id = uuid.uuid4().hex
    zkeys = [
        lease_zset_key(provider, key, key_id=(key_ids[i] if key_ids is not None else None))
        for i, key in enumerate(candidate_keys)
    ]
    keys = [cursor_key(provider), *zkeys]
    try:
        raw_res = redis_client.eval(
            _ACQUIRE_ONE_LUA,
            len(keys),
            *keys,
            f"{now:.6f}",
            f"{effective_ttl:.3f}",
            str(max(0, int(limit))),
            lease_id,
            "1" if allow_over_limit else "0",
        )
    except CACHE_ERRORS:
        logger.warning("Redis 原子租约 acquire_one 失败（将降级为进程内记账）", exc_info=True)
        return False, None

    picked = int(raw_res or 0)
    if picked == 0:
        return True, None

    over_limit = picked < 0
    pos = abs(picked) - 1
    if not (0 <= pos < len(candidate_keys)):
        logger.warning("Redis 原子租约返回越界下标 %s（候选数 %d）", picked, len(candidate_keys))
        return False, None

    return True, AcquiredLease(
        candidate_pos=pos,
        lease_id=lease_id,
        zset_key=zkeys[pos],
        expires_at=now + effective_ttl,
        over_limit=over_limit,
    )


def acquire_batch(
    provider: str,
    candidate_keys: list[str],
    count: int,
    *,
    limit: int,
    ttl: float = DEFAULT_LEASE_TTL_SECONDS,
    key_ids: list[str] | None = None,
    client: Any | None = None,
) -> tuple[bool, BatchLeaseResult | None]:
    """原子占 ``count`` 个尽量互不相同的槽位（多答轮次分配）。

    Returns:
        ``(backend_ok, BatchLeaseResult | None)``。
    """
    if not candidate_keys or count <= 0:
        return True, BatchLeaseResult(leases=(), saturated=False)
    redis_client = client if client is not None else get_redis_client()
    if redis_client is None:
        return False, None

    effective_ttl = clamp_lease_ttl(ttl)
    now = time.time()
    lease_ids = [uuid.uuid4().hex for _ in range(count)]
    zkeys = [
        lease_zset_key(provider, key, key_id=(key_ids[i] if key_ids is not None else None))
        for i, key in enumerate(candidate_keys)
    ]
    keys = [cursor_key(provider), *zkeys]
    try:
        raw_res = redis_client.eval(
            _ACQUIRE_BATCH_LUA,
            len(keys),
            *keys,
            f"{now:.6f}",
            f"{effective_ttl:.3f}",
            str(max(0, int(limit))),
            str(int(count)),
            *lease_ids,
        )
    except CACHE_ERRORS:
        logger.warning("Redis 原子租约 acquire_batch 失败（将降级为进程内记账）", exc_info=True)
        return False, None

    if not isinstance(raw_res, (list, tuple)) or len(raw_res) < 1 + count:
        return False, None

    saturated = bool(int(raw_res[0] or 0))
    leases: list[AcquiredLease] = []
    for i in range(count):
        pos = int(raw_res[i + 1] or 0) - 1
        if not (0 <= pos < len(candidate_keys)):
            return False, None
        leases.append(
            AcquiredLease(
                candidate_pos=pos,
                lease_id=lease_ids[i],
                zset_key=zkeys[pos],
                expires_at=now + effective_ttl,
                over_limit=saturated,
            )
        )
    return True, BatchLeaseResult(leases=tuple(leases), saturated=saturated)


def release_lease(zset_key: str, lease_id: str, *, client: Any | None = None) -> bool:
    """幂等释放单条租约；Redis 不可用或出错时静默返回 ``False``（由 TTL 自动兜底）。"""
    if not zset_key or not lease_id:
        return False
    redis_client = client if client is not None else get_redis_client()
    if redis_client is None:
        return False
    try:
        removed = redis_client.eval(_RELEASE_LUA, 1, zset_key, lease_id)
        return bool(int(removed or 0))
    except CACHE_ERRORS:
        logger.debug("Redis 租约释放失败（将由 TTL 自动回收）key=%s", zset_key, exc_info=True)
        return False


def renew_lease(
    zset_key: str,
    lease_id: str,
    *,
    ttl: float = DEFAULT_LEASE_TTL_SECONDS,
    client: Any | None = None,
) -> bool:
    """为仍在执行中的长请求续期租约（不复活已释放的租约）。"""
    if not zset_key or not lease_id:
        return False
    redis_client = client if client is not None else get_redis_client()
    if redis_client is None:
        return False
    effective_ttl = clamp_lease_ttl(ttl)
    new_expire = time.time() + effective_ttl
    key_ttl = int(effective_ttl) + 30
    try:
        ok = redis_client.eval(_RENEW_LUA, 1, zset_key, lease_id, f"{new_expire:.6f}", str(key_ttl))
        return bool(int(ok or 0))
    except CACHE_ERRORS:
        logger.debug("Redis 租约续期失败 key=%s", zset_key, exc_info=True)
        return False


def inflight_counts(
    provider: str,
    api_keys: list[str],
    *,
    key_ids: list[str] | None = None,
    client: Any | None = None,
) -> list[int] | None:
    """批量读取各 Key 当前跨进程在飞数；Redis 不可用返回 ``None``。"""
    if not api_keys:
        return []
    redis_client = client if client is not None else get_redis_client()
    if redis_client is None:
        return None
    zkeys = [
        lease_zset_key(provider, key, key_id=(key_ids[i] if key_ids is not None else None))
        for i, key in enumerate(api_keys)
    ]
    try:
        raw = redis_client.eval(_COUNTS_LUA, len(zkeys), *zkeys, f"{time.time():.6f}")
    except CACHE_ERRORS:
        logger.debug("读取 Redis 租约在飞数失败", exc_info=True)
        return None
    if not isinstance(raw, (list, tuple)) or len(raw) != len(api_keys):
        return None
    return [int(v or 0) for v in raw]


__all__ = [
    "AcquiredLease",
    "BatchLeaseResult",
    "DEFAULT_LEASE_TTL_SECONDS",
    "LEASE_KEY_PREFIX",
    "REDIS_URL_ENV",
    "acquire_batch",
    "acquire_one",
    "clamp_lease_ttl",
    "cursor_key",
    "derive_key_id",
    "get_redis_client",
    "inflight_counts",
    "lease_zset_key",
    "redis_leases_available",
    "release_lease",
    "renew_lease",
    "reset_caches",
]
