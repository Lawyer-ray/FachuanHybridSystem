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
- **ZSET 的 TTL 只延长不缩短**：同一把 Key 的 ZSET 被多条通道共用，而各通道的 TTL 并不相同
  （MCP 检索 120s、服务通道 ``max(120, timeout+15)``、broker 150s、多答轮次 300s）。
  每次 ``EXPIRE`` 前必须先读当前 ``TTL``：短 TTL 请求若把长租约的 ZSET 改到更早到期，
  几百秒后整个 ZSET 连同在飞租约一起蒸发，并发上限会在**没有任何报错**的情况下失守。
- **fail-open 降级**：未配 Redis（单测 / 本地 LocMem）或 Redis 抖动时，明确返回不可用，
  由上层平滑退化为进程内记账（异常集合收敛到 ``CACHE_ERRORS``，不引入宽捕获）。

## EVALSHA：为什么不再每次重传脚本全文

全部 Lua 脚本（占槽 / 批量占槽 / 释放+唤醒 / 独立唤醒 / 续期 / 在飞计数）都走 ``EVALSHA``
（:func:`_script` → ``client.register_script``），只有**首次冷启动**或服务端
``SCRIPT FLUSH`` 之后才会真正上传一次脚本正文：

- 旧写法 ``client.eval(<整段脚本>, ...)`` 每次都把 ~1.5KB 的 ``_ACQUIRE_ONE_LUA`` 重传一遍，
  服务端还要重新编译。中央 Key Broker 是单事件循环 + 300 并发的热路径，这笔开销落在每把 Key 的
  每一次占槽上，纯属浪费。
- ``NOSCRIPT`` 回退**不由本模块处理**：redis-py 的 ``Script.__call__`` 自带
  ``except NoScriptError: script_load() + evalsha()``。自己再写一遍只会和库的行为互相打脸。
- 测试替身（``_FakeRedisEval`` 这类没有 ``register_script`` 的对象）自动回退到
  ``client.eval(脚本文本, numkeys, *keys_and_args)`` 的**位置参数**形式——与改造前逐字节一致，
  所以替身既不用认 SHA，也不用 ``SCRIPT LOAD``。
- 脚本对象按 ``(id(客户端), 脚本原文)`` 缓存（见 :func:`_script`）：``register_script`` 每次都会
  重算 SHA1，热路径不该反复建对象；客户端被回收时缓存项随之删除，``reset_caches()`` 也能整块清掉。

## 异步孪生：``aacquire_one`` 这一套为什么必须有

``acquire_*`` / ``release_lease`` / ``renew_lease`` / ``inflight_counts`` 用的是**同步**
``redis.Redis``。中央 Key Broker 跑在 uvicorn 的**单事件循环**里，一次 RTT 期间整个循环都在等，
300 并发下这些 RTT 会串行化并钉住 loop。所以每个同步函数都有一个语义完全一致的异步孪生
（``aacquire_one`` / ``aacquire_batch`` / ``arelease_lease`` / ``arenew_lease`` /
``ainflight_counts`` / ``await_for_wake`` / ``awake_next_waiter``）：连接参数与同步版一致
（``socket_connect_timeout`` / ``socket_timeout`` / ``health_check_interval``），URL 来源也一样
（先 ``FACHUAN_KEY_BROKER_REDIS_URL``，再 ``settings.CACHES['default']``）。
两条路径共用同一段 Lua 和同一组 ``keys``/``args``（都出自 ``_*_call`` 辅助函数），
**不允许**除「谁在等这个 RTT」以外的行为差异。

## 公平等待：票据 + 定向唤醒（不再盲轮询）

满载时旧调用方（``key_pool._backoff_interval``）每 25–80ms 重跑一次 Lua：无通知、无先来后到，
纯粹「谁运气好谁先拿到」。本模块提供一套票据 + 定向唤醒原语：

- **票据保留原始到达时间**：``register_waiter(provider, waiter_id, arrived_at)`` 用 ``ZADD NX``
  （score = ``arrived_at``）登记。重试时**必须**复用同一个 ``waiter_id`` 与同一个 ``arrived_at``：
  ``NX`` 让重复登记永不刷新 score。若允许刷新，先来者每次重试都会被推到队尾，排队永不收敛。
- **定向唤醒，不是广播**：``release_lease`` / ``arelease_lease`` 只有在**确实释放**了租约
  （``ZREM`` 返回 1）时才 ``ZPOPMIN`` 队首票据，向该 waiter 的 wake key ``LPUSH 1`` 并
  ``EXPIRE 120``。不用 ``PUBLISH``：广播会把所有等待者同时吵醒，惊群之后只有一个能拿到槽位。
- **唤醒只是提示，不预分配槽位**：被叫醒的 waiter 仍要正常 ``acquire_one`` 竞争一次。这样即便
  唤醒丢了（waiter 恰好在 ``BRPOP`` 返回与 ``LPUSH`` 之间落地），也只是退化成一次轮询，
  绝不会出现「被叫醒了却永远拿不到」的死锁。
- **丢唤醒兜底**：TTL 过期回收的槽位**没有 release 事件**，自然也没有唤醒。上层因此必须保留一个
  退避上限为 :data:`WAIT_BACKOFF_CAP_SECONDS`（1.0s）的轮询兜底：唤醒是加速手段，
  轮询才是正确性底线。
- **释放幂等**：``ZREM`` 返回 0（重复释放 / 迟到释放 / 租约已被 TTL 回收）时**不唤醒任何人**，
  否则一次迟到的释放会白白吵醒队首，而它照样拿不到槽位。
"""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
import weakref
from collections.abc import Sequence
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

#: 满载等待的**轮询兜底**上限（秒），供 ``key_pool`` / ``broker`` 使用。
#:
#: 契约：无论公平等待用得多顺，上层都必须保留一个不超过此值的轮询兜底。原因是唤醒通道
#: 存在一条**天然丢失**路径——租约到期（TTL）被回收时没有任何 release 事件，也就没人
#: ``wake_next_waiter``。只等唤醒的 waiter 会永远闭嘴等到超时。
#: 1.0s 同时也是 :func:`wait_for_wake` 的安全上界：客户端的 ``socket_timeout`` 只有 2s，
#: 阻塞读的 timeout 超过它就会先被读超时打断。
WAIT_BACKOFF_CAP_SECONDS: float = 1.0

#: 唤醒信号的存活时间（秒）：给了信号却没人来取（waiter 已死/已放弃），键自己蒸发。
WAKE_KEY_TTL_SECONDS = 120

#: 等待票据 ZSET 的 key 级 TTL（秒）。
#:
#: 活着的 waiter 每次重试都会重新登记并续上这个 TTL；进程猝死留下的票据则随键一起消失。
#: 取值与最长请求（300s）同量级，避免排队排得久的正常 waiter 被误清。
WAITER_TICKET_TTL_SECONDS = 300

#: 租约客户端 socket 连接/读写超时（秒）。
#:
#: 不是可选项：:func:`acquire_one` 是**同步** ``EVALSHA``，而中央 Key Broker 跑在 uvicorn 的
#: 单个事件循环里。Redis 一旦卡住（网络黑洞、主从切换、丢包），没有超时的读会把事件循环
#: 钉死，**全站在飞的 SSE 一起静默断流**，且看不出跟 Redis 有关。超时后走 ``CACHE_ERRORS``
#: 回 ``(False, None)``，调用方降级到进程内记账，代价只是跨进程计数暂时不准。
REDIS_SOCKET_TIMEOUT_SECONDS = 2.0


#: 租约 Redis 客户端连接池上限。
#:
#: redis-py 默认 max_connections=100，而 Broker 单 worker 允许 MAX_INFLIGHT=512 在飞；
#: ``await_for_wake`` 用 ``brpop`` 阻塞等待时独占一条连接，100+ waiter 并发会报
#: MaxConnectionsError（被 CACHE_ERRORS 吞掉后退化为轮询）。取值按 2×入口并发留余量，
#: 可用 ``FACHUAN_LLM_REDIS_MAX_CONNECTIONS`` 覆盖。
def _redis_pool_max_connections() -> int:
    raw = (os.environ.get("FACHUAN_LLM_REDIS_MAX_CONNECTIONS", "") or "").strip()
    if raw:
        try:
            return max(16, int(raw))
        except ValueError:
            logger.warning("FACHUAN_LLM_REDIS_MAX_CONNECTIONS=%r 非整数，按默认值处理", raw)
    return 1024


#: Key 摘要缓存上限（防异常动态输入导致内存无界增长）。
_KEY_ID_CACHE_MAX = 4096
_key_id_cache: dict[tuple[str, str], str] = {}
_key_id_lock = threading.Lock()

#: 带超时的 Redis 客户端缓存（键为 ``(url, db)``，整进程只建一副连接池）。
_redis_client_lock = threading.Lock()
_redis_client: tuple[tuple[str, Any], Any] | None = None

#: 异步版客户端缓存（同一套 ``(url, db)`` 语义，与同步版互不影响）。
_async_redis_client_lock = threading.Lock()
_async_redis_client: tuple[tuple[str, Any], Any] | None = None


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

-- 只延长不缩短（模块 docstring 里那条不变量）：TTL 返回 -2 = key 不存在、-1 = 存在但无过期
-- 时间（ZREM 删空后重建即是）、>= 0 = 剩余秒数；后两种都要重设，正在过期（0）也要重设，
-- 所以「当前 TTL 小于目标值就设」一并覆盖，且永不把长 TTL 改小。
local function extend_ttl(zkey, want)
    local cur = redis.call('TTL', zkey)
    if cur < want then
        redis.call('EXPIRE', zkey, want)
    end
end

if best_under_idx > 0 then
    local target = KEYS[best_under_idx + 1]
    redis.call('ZADD', target, expire_at, lease_id)
    extend_ttl(target, key_ttl)
    return best_under_idx
end

if allow_over == 1 and best_any_idx > 0 then
    local target = KEYS[best_any_idx + 1]
    redis.call('ZADD', target, expire_at, lease_id)
    extend_ttl(target, key_ttl)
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

-- 只延长不缩短：多答轮次（300s）与检索（120s）会落到同一把 Key 的 ZSET 上，
-- 见 ``_ACQUIRE_ONE_LUA`` 里同一段判断的注释。
local function extend_ttl(zkey, want)
    local cur = redis.call('TTL', zkey)
    if cur < want then
        redis.call('EXPIRE', zkey, want)
    end
end

local result = {saturated}
for i = 1, count do
    local idx = chosen[i]
    local lease_id = ARGV[4 + i]
    local zkey = KEYS[idx + 1]
    redis.call('ZADD', zkey, expire_at, lease_id)
    extend_ttl(zkey, key_ttl)
    result[#result + 1] = idx
end

return result
"""

#: 定向唤醒的 Lua 片段（``_RELEASE_LUA`` 与 ``_WAKE_NEXT_LUA`` 共用同一份实现，避免两份漂移）。
#:
#: ``ZPOPMIN`` 队首票据 → 向该 waiter 的 wake key ``LPUSH 1`` → ``EXPIRE`` 自愈。
#: 推之前先 ``DEL``：唤醒是**提示**不是计数，攒下多条陈旧的 1 只会让同一个 waiter 连着空转几次。
#:
#: 注意 ``wake_key`` 是「前缀 .. member」在 Lua 里动态拼出来的 **key**，Redis Cluster 会拒绝这种
#: 无法预判键槽的写法；本项目是**单节点** Redis（见 :func:`_django_cache_redis_target`），故安全。
_HANDOFF_LUA_FUNCTION = f"""
local function handoff(waiters_key, wake_prefix)
    local popped = redis.call('ZPOPMIN', waiters_key)
    if #popped == 0 then
        return false
    end
    local waiter_id = popped[1]
    local wake_key = wake_prefix .. waiter_id
    redis.call('DEL', wake_key)
    redis.call('LPUSH', wake_key, '1')
    redis.call('EXPIRE', wake_key, {WAKE_KEY_TTL_SECONDS})
    return waiter_id
end
"""

#: 幂等归还单条租约（不误伤同 Key 的其他请求），一次 RTT 内顺带完成「必要时定向唤醒」。
#:
#: KEYS[1] : 该 Key 的租约 ZSET
#: KEYS[2] : 该平台的等待票据 ZSET（:func:`waiter_ticket_key`；空串 = 没有可唤醒的命名空间）
#: ARGV[1] : lease_id
#: ARGV[2] : wake key 前缀（``llm:lease:{seg}:wake:``）
#:
#: 返回：被 ZREM 掉的成员数（0 / 1）。返回 0 表示这次释放是重复或迟到的（租约已被 TTL 回收、
#: 或别的进程已经还过），此时**不唤醒任何人**——否则一次迟到的释放会白白吵醒队首，
#: 而它照样拿不到槽位。
_RELEASE_LUA = (
    _HANDOFF_LUA_FUNCTION
    + """
local removed = redis.call('ZREM', KEYS[1], ARGV[1])
if removed == 0 then
    return removed
end
if KEYS[2] ~= '' then
    handoff(KEYS[2], ARGV[2])
end
return removed
"""
)

#: 独立唤醒（:func:`wake_next_waiter`）：与 ``_RELEASE_LUA`` 里的 handoff 是同一段实现。
#:
#: KEYS[1] : 等待票据 ZSET；ARGV[1] : wake key 前缀。返回被唤醒的 waiter_id，队空返回 nil。
_WAKE_NEXT_LUA = (
    _HANDOFF_LUA_FUNCTION
    + """
return handoff(KEYS[1], ARGV[1])
"""
)

#: 续期单条租约（仅当 lease_id 仍在集合内时更新过期时间，绝不复活已释放的租约）。
_RENEW_LUA = """
local exists = redis.call('ZSCORE', KEYS[1], ARGV[1])
if not exists then
    return 0
end
local new_expire = tonumber(ARGV[2])
local key_ttl = tonumber(ARGV[3])
redis.call('ZADD', KEYS[1], new_expire, ARGV[1])
-- 只延长不缩短：续期方传的 TTL 可能比 ZSET 现有 TTL 短（120s 的池碰到了 300s 轮次占的键），
-- 无条件 EXPIRE 会把别人还在用的长租约提前埋掉。判决同 ``_ACQUIRE_ONE_LUA``。
local cur = redis.call('TTL', KEYS[1])
if cur < key_ttl then
    redis.call('EXPIRE', KEYS[1], key_ttl)
end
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


# ── 脚本对象（EVALSHA）─────────────────────────────────────────────────────

#: ``(id(客户端), 脚本原文) → (客户端的弱引用, 可调用脚本对象)``。
#:
#: 为什么不直接拿客户端当 ``WeakKeyDictionary`` 的键：脚本对象（``redis.commands.core.Script``
#: / ``AsyncScript``）**强引用**创建它的客户端，这个「值 → 键」强引用会让弱键永远不死，
#: 缓存项只增不减。改用 ``id()`` + 一条 ``weakref.finalize`` 回收回调：客户端一被回收
#: 就整条删掉；命中时再复核一次弱引用，避开「id 被回收后复用」拿到别人旧脚本。
#: 为什么是可重入锁：清理回调 :func:`_evict_scripts` 会在「丢掉最后一个客户端引用」的那一刻
#: **同步**跑在同一线程上（见 ``reset_caches`` 与 ``_evict_scripts`` 的注释），非重入锁会让
#: 同线程自锁。它守护的只是几次字典读写、不阻塞、不调外部代码，可重入不会破坏任何不变量。
_script_cache: dict[tuple[int, str], tuple[weakref.ref[Any], Any]] = {}
_script_cache_lock = threading.RLock()


class _EvalScript:
    """没有 ``register_script`` 的客户端（测试替身）上的脚本对象。

    保持与改造前完全一致的调用约定：``client.eval(脚本文本, numkeys, *keys_and_args)``
    位置参数形式——现有替身（``_FakeRedisEval.eval``）就是按这个签名实现的，所以替身
    既不用认 SHA，也不用 ``SCRIPT LOAD``。

    只持客户端的**弱引用**：缓存项里若藏着客户端的强引用，客户端永远死不掉，
    ``weakref.finalize`` 的清理也就永远不会发生。
    """

    __slots__ = ("_client_ref", "_text")

    def __init__(self, client: Any, text: str) -> None:
        self._client_ref: weakref.ref[Any] = weakref.ref(client)
        self._text = text

    def __call__(
        self,
        keys: Sequence[Any] | None = None,
        args: Sequence[Any] | None = None,
        client: Any | None = None,
    ) -> Any:
        target = client if client is not None else self._client_ref()
        if target is None:
            raise RuntimeError("替身客户端已被回收，脚本无法执行")
        key_list = list(keys or ())
        return target.eval(self._text, len(key_list), *key_list, *(list(args or ())))


def _evict_scripts(client_id: int) -> None:
    """客户端被回收时删掉它的全部脚本（``weakref.finalize`` 回调，回调里不持客户端强引用）。

    先摘条目、再在**锁外**销毁：弹出缓存项就丢掉了脚本对象，脚本对象又强引用客户端，
    于是同一行代码可能在解锁前把**另一个**客户端也送进 finalize（解释器退出时
    ``weakref._exitfunc`` 会批量强推所有待定回调，实测就能撞上），重入的回调再拿锁时
    同线程已经握着锁。锁外销毁把这条重入链整个掐断，``RLock`` 只是兼保险。
    """
    with _script_cache_lock:
        doomed = [item for item in _script_cache if item[0] == client_id]
        stale = {key: _script_cache.pop(key) for key in doomed}
    stale.clear()


def _script(client: Any, text: str) -> Any:
    """取 ``(客户端, 脚本原文)`` 对应的可调用脚本对象。

    - 客户端有 ``register_script``（真 redis / redis.asyncio）→ 用它，走 ``EVALSHA``（``NOSCRIPT``
      自动回退由 redis-py 的 ``Script.__call__`` 完成，本模块不重复处理），并按
      ``(id(客户端), 脚本原文)`` 缓存，避免每次调 ``register_script`` 重算 SHA；
    - 没（测试替身）→ 回退为「调 ``client.eval(脚本文本, numkeys, *keys_and_args)``」的
      位置参数形式，保持与改造前完全一致的调用约定。
    """
    client_id = id(client)
    cache_key = (client_id, text)
    with _script_cache_lock:
        cached = _script_cache.get(cache_key)
    if cached is not None and cached[0]() is client:
        return cached[1]

    register = getattr(client, "register_script", None)
    script = register(text) if callable(register) else _EvalScript(client, text)

    try:
        client_ref: weakref.ref[Any] = weakref.ref(client)
    except TypeError:
        # 客户端不可弱引用（例如 __slots__ 里没有 __weakref__ 的替身）：不缓存，调用语义不变。
        return script
    with _script_cache_lock:
        stale = _script_cache.get(cache_key)
        _script_cache[cache_key] = (client_ref, script)
    # 同 :func:`_evict_scripts`：锁内只换不销毁。被覆盖的旧脚本对象可能是某个已故客户端的
    # 最后一根引用，一旦在持锁时销毁就会就地触发 ``_evict_scripts``。
    del stale
    weakref.finalize(client, _evict_scripts, client_id)
    return script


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


def _waiters_key(segment: str) -> str:
    return f"{LEASE_KEY_PREFIX}:{segment}:waiters"


def _wake_key_prefix(segment: str) -> str:
    return f"{LEASE_KEY_PREFIX}:{segment}:wake:"


def waiter_ticket_key(provider: str) -> str:
    """某平台的等待票据 ZSET 键（``member = waiter_id``，``score = arrived_at``）。"""
    return _waiters_key(_safe_provider_segment(provider))


def waiter_wake_key(provider: str, waiter_id: str) -> str:
    """某个 waiter 的唤醒信号键（定向：一个 waiter 一个列表，不惊群）。"""
    return f"{_wake_key_prefix(_safe_provider_segment(provider))}{waiter_id}"


def _lease_key_segment(zset_key: str) -> str | None:
    """从 ``llm:lease:{seg}:{key_id}`` 解出平台片段；不是租约键时返回 ``None``。

    ``release_lease`` 只拿得到 ``zset_key``（不知道 provider），却必须定位同一个平台的
    票据命名空间，所以只能从键名反解。平台片段由 :func:`_safe_provider_segment` 生成，
    字符集 ``[A-Za-z0-9_.-]`` 不含冒号，「按第一个冒号切」是精确的，不是启发式。
    """
    prefix = f"{LEASE_KEY_PREFIX}:"
    if not zset_key.startswith(prefix):
        return None
    segment, sep, _key_id_part = zset_key[len(prefix) :].partition(":")
    if not sep or not segment:
        return None
    return segment


def clamp_lease_ttl(ttl: float | None) -> float:
    if ttl is None:
        return DEFAULT_LEASE_TTL_SECONDS
    return max(MIN_LEASE_TTL_SECONDS, min(float(ttl), MAX_LEASE_TTL_SECONDS))


def _cached_redis_client(url: str, db: Any = None) -> Any | None:
    """按 ``(url, db)`` 取进程内复用的、**一定带 socket 超时**的同步 Redis 客户端。

    ``db`` 的优先级跟 Django ``RedisCache`` 一致（它也是把 ``OPTIONS['db']`` 透传给
    ``from_url``）：URL 自带的库号优先，``db`` 只在 URL 未带库号时生效，``db=None`` 则落回 0。
    """
    global _redis_client
    cache_key = (url, db)
    with _redis_client_lock:
        if _redis_client is not None and _redis_client[0] == cache_key:
            return _redis_client[1]
    try:
        import redis

        client = redis.Redis.from_url(
            url,
            db=db,
            socket_connect_timeout=REDIS_SOCKET_TIMEOUT_SECONDS,
            socket_timeout=REDIS_SOCKET_TIMEOUT_SECONDS,
            health_check_interval=30,
            max_connections=_redis_pool_max_connections(),
        )
    except CACHE_ERRORS:
        logger.debug("初始化 Redis 租约客户端失败", exc_info=True)
        return None
    with _redis_client_lock:
        _redis_client = (cache_key, client)
    return client


def _cached_async_redis_client(url: str, db: Any = None) -> Any | None:
    """按 ``(url, db)`` 取进程内复用的、带 socket 超时的**异步** Redis 客户端。

    连接参数与同步版逐项对齐（``socket_connect_timeout`` / ``socket_timeout`` /
    ``health_check_interval``），不趁机降级服务：异步孪生只是把 RTT 交给事件循环，
    不是「另一套较轻的语义」。
    """
    global _async_redis_client
    cache_key = (url, db)
    with _async_redis_client_lock:
        if _async_redis_client is not None and _async_redis_client[0] == cache_key:
            return _async_redis_client[1]
    try:
        import redis.asyncio as redis_async

        client = redis_async.Redis.from_url(
            url,
            db=db,
            socket_connect_timeout=REDIS_SOCKET_TIMEOUT_SECONDS,
            socket_timeout=REDIS_SOCKET_TIMEOUT_SECONDS,
            health_check_interval=30,
            max_connections=_redis_pool_max_connections(),
        )
    except CACHE_ERRORS:
        logger.debug("初始化异步 Redis 租约客户端失败", exc_info=True)
        return None
    with _async_redis_client_lock:
        _async_redis_client = (cache_key, client)
    return client


def _django_cache_redis_target() -> tuple[str, Any] | None:
    """从 ``settings.CACHES['default']`` 解出 ``(url, db)``；后端不是 Redis 时返回 ``None``。

    只认 ``LOCATION``（``RedisCache`` 的 URL 形态）与 ``OPTIONS['db']``——这就是本项目
    （:func:`apps.core.infrastructure.cache.get_cache_config`）与 Django ``RedisCache`` 的
    真实配置面。多地址（集群）取首个：租约脚本是自带全部状态的幂等 ``eval``，不需要按分片路由。
    """
    from django.conf import settings

    conf = (getattr(settings, "CACHES", None) or {}).get("default") or {}
    backend = str(conf.get("BACKEND", "") or "")
    if "redis" not in backend.lower():
        return None
    location = conf.get("LOCATION")
    candidates = [str(item) for item in location] if isinstance(location, (list, tuple)) else [str(location or "")]
    url = next((item for item in candidates if item.strip()), "")
    if not url:
        return None
    options = conf.get("OPTIONS") or {}
    return url, options.get("db")


def get_redis_client() -> Any | None:
    """取**带 socket 超时**的原生 Redis 客户端；未配 Redis（如 LocMem）或不可用时返回 ``None``。

    优先级：
    1. ``FACHUAN_KEY_BROKER_REDIS_URL``（独立 Broker 进程或定向指定）；
    2. ``settings.CACHES['default']``（仅当后端为 Redis 时，取其中的 url/db 自建客户端）。

    第 2 条**不走** ``django.core.cache`` 里现成的那副连接池：它按 ``CACHES.OPTIONS`` 建连，
    本项目没有配 socket 超时，拿它做同步 ``eval`` 等于把事件循环押在 Redis 上。自建客户端连的是
    同一个 url/db，键空间完全一致，代价只是多一副连接池。
    """
    explicit_url = (os.getenv(REDIS_URL_ENV) or "").strip()
    if explicit_url:
        return _cached_redis_client(explicit_url)

    try:
        target = _django_cache_redis_target()
    except CACHE_ERRORS:
        logger.debug("读取 Django cache 配置失败，租约降级为进程内", exc_info=True)
        return None
    if target is None:
        return None
    url, db = target
    client = _cached_redis_client(url, db)
    if client is None:
        logger.debug("自建 Redis 租约客户端失败，租约降级为进程内")
    return client


def get_async_redis_client() -> Any | None:
    """取**带 socket 超时**的异步 Redis 客户端；不可用（如 LocMem）时返回 ``None``。

    连接参数与 :func:`get_redis_client` 一致，URL 来源也一致：先 ``FACHUAN_KEY_BROKER_REDIS_URL``，
    再 ``settings.CACHES['default']``。不可用时返回 ``None``，让调用方保持同样的 fail-open
    语义（降级到进程内记账），而不是抛异常或静默串行化。
    """
    explicit_url = (os.getenv(REDIS_URL_ENV) or "").strip()
    if explicit_url:
        return _cached_async_redis_client(explicit_url)

    try:
        target = _django_cache_redis_target()
    except CACHE_ERRORS:
        logger.debug("读取 Django cache 配置失败，异步租约降级为进程内", exc_info=True)
        return None
    if target is None:
        return None
    url, db = target
    client = _cached_async_redis_client(url, db)
    if client is None:
        logger.debug("自建异步 Redis 租约客户端失败，租约降级为进程内")
    return client


def redis_leases_available() -> bool:
    """当前环境是否具备 Redis 分布式租约能力。"""
    return get_redis_client() is not None


def async_redis_leases_available() -> bool:
    """当前环境是否具备**异步**分布式租约能力（:func:`redis_leases_available` 的孪生）。"""
    return get_async_redis_client() is not None


def reset_caches() -> None:
    """清空内部缓存（仅供测试隔离使用）。"""
    global _async_redis_client, _redis_client, _script_cache
    with _key_id_lock:
        _key_id_cache.clear()
    with _redis_client_lock:
        _redis_client = None
    with _async_redis_client_lock:
        _async_redis_client = None
    # 换掉整个字典、把旧字典的销毁留到**锁外**：缓存值（redis-py 的 ``Script``）强引用
    # 客户端，丢掉最后一个引用会在 ``dict.clear()`` 里同步执行
    # ``weakref.finalize(_evict_scripts)``，而那个回调要拿的是同一把**非重入**锁。
    # 持锁 clear 就是同线程自死锁：实测整条 pytest 进程永久卡死在 fixture teardown
    # （连 ``--timeout`` 都救不了：``pytest.ini`` 的 ``timeout_func_only=True`` 只给
    # 用例主体计时，fixture teardown 不计时）。换字典后销毁发生在锁外，回调拿锁畅通。
    with _script_cache_lock:
        stale_scripts = _script_cache
        _script_cache = {}
    stale_scripts.clear()


@dataclass(frozen=True)
class _LeaseCall:
    """一次租约脚本调用的完整入参与解析上下文。

    同步/异步两条路径都从这里取 ``keys``/``args``：argv 只拼一次，异步版因此**不可能**
    悄悄漂移成「另一套参数」——这就是「异步孪生语义完全一致」的可验证形式。
    """

    keys: list[str]
    args: list[str]
    zkeys: list[str]
    lease_ids: list[str]
    now: float
    ttl: float


def _one_call(
    provider: str,
    candidate_keys: list[str],
    *,
    limit: int,
    ttl: float,
    allow_over_limit: bool,
    key_ids: list[str] | None,
) -> _LeaseCall:
    """拼 ``_ACQUIRE_ONE_LUA`` 的 KEYS/ARGV（同步与异步共用）。"""
    effective_ttl = clamp_lease_ttl(ttl)
    now = time.time()
    lease_id = uuid.uuid4().hex
    zkeys = [
        lease_zset_key(provider, key, key_id=(key_ids[i] if key_ids is not None else None))
        for i, key in enumerate(candidate_keys)
    ]
    return _LeaseCall(
        keys=[cursor_key(provider), *zkeys],
        args=[
            f"{now:.6f}",
            f"{effective_ttl:.3f}",
            str(max(0, int(limit))),
            lease_id,
            "1" if allow_over_limit else "0",
        ],
        zkeys=zkeys,
        lease_ids=[lease_id],
        now=now,
        ttl=effective_ttl,
    )


def _one_result(raw_res: Any, call: _LeaseCall, candidate_count: int) -> tuple[bool, AcquiredLease | None]:
    """解析 ``_ACQUIRE_ONE_LUA`` 的返回值（同步与异步共用）。"""
    picked = int(raw_res or 0)
    if picked == 0:
        return True, None

    over_limit = picked < 0
    pos = abs(picked) - 1
    if not (0 <= pos < candidate_count):
        logger.warning("Redis 原子租约返回越界下标 %s（候选数 %d）", picked, candidate_count)
        return False, None

    return True, AcquiredLease(
        candidate_pos=pos,
        lease_id=call.lease_ids[0],
        zset_key=call.zkeys[pos],
        expires_at=call.now + call.ttl,
        over_limit=over_limit,
    )


def _batch_call(
    provider: str,
    candidate_keys: list[str],
    count: int,
    *,
    limit: int,
    ttl: float,
    key_ids: list[str] | None,
) -> _LeaseCall:
    """拼 ``_ACQUIRE_BATCH_LUA`` 的 KEYS/ARGV（同步与异步共用）。"""
    effective_ttl = clamp_lease_ttl(ttl)
    now = time.time()
    lease_ids = [uuid.uuid4().hex for _ in range(count)]
    zkeys = [
        lease_zset_key(provider, key, key_id=(key_ids[i] if key_ids is not None else None))
        for i, key in enumerate(candidate_keys)
    ]
    return _LeaseCall(
        keys=[cursor_key(provider), *zkeys],
        args=[
            f"{now:.6f}",
            f"{effective_ttl:.3f}",
            str(max(0, int(limit))),
            str(int(count)),
            *lease_ids,
        ],
        zkeys=zkeys,
        lease_ids=lease_ids,
        now=now,
        ttl=effective_ttl,
    )


def _batch_result(
    raw_res: Any, call: _LeaseCall, candidate_count: int, count: int
) -> tuple[bool, BatchLeaseResult | None]:
    """解析 ``_ACQUIRE_BATCH_LUA`` 的返回值（同步与异步共用）。"""
    if not isinstance(raw_res, (list, tuple)) or len(raw_res) < 1 + count:
        return False, None

    saturated = bool(int(raw_res[0] or 0))
    leases: list[AcquiredLease] = []
    for i in range(count):
        pos = int(raw_res[i + 1] or 0) - 1
        if not (0 <= pos < candidate_count):
            return False, None
        leases.append(
            AcquiredLease(
                candidate_pos=pos,
                lease_id=call.lease_ids[i],
                zset_key=call.zkeys[pos],
                expires_at=call.now + call.ttl,
                over_limit=saturated,
            )
        )
    return True, BatchLeaseResult(leases=tuple(leases), saturated=saturated)


def _release_call(zset_key: str, lease_id: str) -> tuple[list[str], list[str]]:
    """拼 ``_RELEASE_LUA`` 的 KEYS/ARGV（同步与异步共用）。

    ``KEYS[2]``/``ARGV[2]`` 是唤醒通道：平台片段从 ``zset_key`` 反解（本函数的调用方只有
    ``zset_key``，没有 provider）。解不出来（不是本模块造的租约键）就传空串，
    Lua 侧会跳过 handoff——释放照做，只是不叫醒任何人。
    """
    segment = _lease_key_segment(zset_key)
    waiters = _waiters_key(segment) if segment is not None else ""
    wake_prefix = _wake_key_prefix(segment) if segment is not None else ""
    return [zset_key, waiters], [lease_id, wake_prefix]


def _renew_call(zset_key: str, lease_id: str, ttl: float) -> tuple[list[str], list[str]]:
    """拼 ``_RENEW_LUA`` 的 KEYS/ARGV（同步与异步共用）。"""
    effective_ttl = clamp_lease_ttl(ttl)
    new_expire = time.time() + effective_ttl
    return [zset_key], [lease_id, f"{new_expire:.6f}", str(int(effective_ttl) + 30)]


def _counts_call(provider: str, api_keys: list[str], key_ids: list[str] | None) -> tuple[list[str], list[str]]:
    """拼 ``_COUNTS_LUA`` 的 KEYS/ARGV（同步与异步共用）。"""
    zkeys = [
        lease_zset_key(provider, key, key_id=(key_ids[i] if key_ids is not None else None))
        for i, key in enumerate(api_keys)
    ]
    return zkeys, [f"{time.time():.6f}"]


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

    call = _one_call(
        provider,
        candidate_keys,
        limit=limit,
        ttl=ttl,
        allow_over_limit=allow_over_limit,
        key_ids=key_ids,
    )
    try:
        raw_res = _script(redis_client, _ACQUIRE_ONE_LUA)(keys=call.keys, args=call.args, client=redis_client)
    except CACHE_ERRORS:
        logger.warning("Redis 原子租约 acquire_one 失败（将降级为进程内记账）", exc_info=True)
        return False, None

    return _one_result(raw_res, call, len(candidate_keys))


async def aacquire_one(
    provider: str,
    candidate_keys: list[str],
    *,
    limit: int,
    ttl: float = DEFAULT_LEASE_TTL_SECONDS,
    allow_over_limit: bool = False,
    key_ids: list[str] | None = None,
    client: Any | None = None,
) -> tuple[bool, AcquiredLease | None]:
    """:func:`acquire_one` 的异步孪生。

    同一段 ``_ACQUIRE_ONE_LUA``、同一组 ``keys``/``args``（都出自 :func:`_one_call`），
    唯一的区别是 RTT 在等待中让出事件循环，而不是把 uvicorn 的 loop 钉住。
    返回语义与同步版逐项相同（``(False, None)`` = 降级、``(True, None)`` = 全满、
    ``(True, AcquiredLease)`` = 占槽）。
    """
    if not candidate_keys:
        return True, None
    redis_client = client if client is not None else get_async_redis_client()
    if redis_client is None:
        return False, None

    call = _one_call(
        provider,
        candidate_keys,
        limit=limit,
        ttl=ttl,
        allow_over_limit=allow_over_limit,
        key_ids=key_ids,
    )
    try:
        raw_res = await _script(redis_client, _ACQUIRE_ONE_LUA)(keys=call.keys, args=call.args, client=redis_client)
    except CACHE_ERRORS:
        logger.warning("Redis 原子租约 aacquire_one 失败（将降级为进程内记账）", exc_info=True)
        return False, None

    return _one_result(raw_res, call, len(candidate_keys))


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

    call = _batch_call(provider, candidate_keys, count, limit=limit, ttl=ttl, key_ids=key_ids)
    try:
        raw_res = _script(redis_client, _ACQUIRE_BATCH_LUA)(keys=call.keys, args=call.args, client=redis_client)
    except CACHE_ERRORS:
        logger.warning("Redis 原子租约 acquire_batch 失败（将降级为进程内记账）", exc_info=True)
        return False, None

    return _batch_result(raw_res, call, len(candidate_keys), count)


async def aacquire_batch(
    provider: str,
    candidate_keys: list[str],
    count: int,
    *,
    limit: int,
    ttl: float = DEFAULT_LEASE_TTL_SECONDS,
    key_ids: list[str] | None = None,
    client: Any | None = None,
) -> tuple[bool, BatchLeaseResult | None]:
    """:func:`acquire_batch` 的异步孪生（同一段脚本、同一组 keys/args，返回语义逐项相同）。"""
    if not candidate_keys or count <= 0:
        return True, BatchLeaseResult(leases=(), saturated=False)
    redis_client = client if client is not None else get_async_redis_client()
    if redis_client is None:
        return False, None

    call = _batch_call(provider, candidate_keys, count, limit=limit, ttl=ttl, key_ids=key_ids)
    try:
        raw_res = await _script(redis_client, _ACQUIRE_BATCH_LUA)(keys=call.keys, args=call.args, client=redis_client)
    except CACHE_ERRORS:
        logger.warning("Redis 原子租约 aacquire_batch 失败（将降级为进程内记账）", exc_info=True)
        return False, None

    return _batch_result(raw_res, call, len(candidate_keys), count)


def release_lease(zset_key: str, lease_id: str, *, client: Any | None = None) -> bool:
    """幂等释放单条租约；Redis 不可用或出错时静默返回 ``False``（由 TTL 自动兜底）。

    **确实释放**（``ZREM`` 返回 1）时，同一次 RTT 内会 ``ZPOPMIN`` 队首票据并定向唤醒它
    （见模块 docstring「公平等待」）。重复/迟到释放返回 ``False`` 且**不唤醒任何人**。
    """
    if not zset_key or not lease_id:
        return False
    redis_client = client if client is not None else get_redis_client()
    if redis_client is None:
        return False
    keys, args = _release_call(zset_key, lease_id)
    try:
        removed = _script(redis_client, _RELEASE_LUA)(keys=keys, args=args, client=redis_client)
        return bool(int(removed or 0))
    except CACHE_ERRORS:
        logger.debug("Redis 租约释放失败（将由 TTL 自动回收）key=%s", zset_key, exc_info=True)
        return False


async def arelease_lease(
    zset_key: str,
    lease_id: str,
    *,
    provider: str = "",
    client: Any | None = None,
) -> bool:
    """:func:`release_lease` 的异步孪生（同一段 ``_RELEASE_LUA``、同一组 keys/args）。

    ``provider`` 只为调用点可读性保留：唤醒通道的平台片段一律从 ``zset_key`` 反解，
    传与不传都不影响「唤醒哪个 waiter」——同步/异步两条路径因此不可能唤醒到不同队列。
    """
    if not zset_key or not lease_id:
        return False
    redis_client = client if client is not None else get_async_redis_client()
    if redis_client is None:
        return False
    keys, args = _release_call(zset_key, lease_id)
    try:
        removed = await _script(redis_client, _RELEASE_LUA)(keys=keys, args=args, client=redis_client)
        return bool(int(removed or 0))
    except CACHE_ERRORS:
        logger.debug("Redis 租约异步释放失败（将由 TTL 自动回收）key=%s", zset_key, exc_info=True)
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
    keys, args = _renew_call(zset_key, lease_id, ttl)
    try:
        ok = _script(redis_client, _RENEW_LUA)(keys=keys, args=args, client=redis_client)
        return bool(int(ok or 0))
    except CACHE_ERRORS:
        logger.debug("Redis 租约续期失败 key=%s", zset_key, exc_info=True)
        return False


async def arenew_lease(
    zset_key: str,
    lease_id: str,
    *,
    ttl: float = DEFAULT_LEASE_TTL_SECONDS,
    client: Any | None = None,
) -> bool:
    """:func:`renew_lease` 的异步孪生（同一段 ``_RENEW_LUA``、同一组 keys/args）。"""
    if not zset_key or not lease_id:
        return False
    redis_client = client if client is not None else get_async_redis_client()
    if redis_client is None:
        return False
    keys, args = _renew_call(zset_key, lease_id, ttl)
    try:
        ok = await _script(redis_client, _RENEW_LUA)(keys=keys, args=args, client=redis_client)
        return bool(int(ok or 0))
    except CACHE_ERRORS:
        logger.debug("Redis 租约异步续期失败 key=%s", zset_key, exc_info=True)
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
    keys, args = _counts_call(provider, api_keys, key_ids)
    try:
        raw = _script(redis_client, _COUNTS_LUA)(keys=keys, args=args, client=redis_client)
    except CACHE_ERRORS:
        logger.debug("读取 Redis 租约在飞数失败", exc_info=True)
        return None
    if not isinstance(raw, (list, tuple)) or len(raw) != len(api_keys):
        return None
    return [int(v or 0) for v in raw]


async def ainflight_counts(
    provider: str,
    api_keys: list[str],
    *,
    key_ids: list[str] | None = None,
    client: Any | None = None,
) -> list[int] | None:
    """:func:`inflight_counts` 的异步孪生（同一段 ``_COUNTS_LUA``、同一组 keys/args）。"""
    if not api_keys:
        return []
    redis_client = client if client is not None else get_async_redis_client()
    if redis_client is None:
        return None
    keys, args = _counts_call(provider, api_keys, key_ids)
    try:
        raw = await _script(redis_client, _COUNTS_LUA)(keys=keys, args=args, client=redis_client)
    except CACHE_ERRORS:
        logger.debug("读取 Redis 租约异步在飞数失败", exc_info=True)
        return None
    if not isinstance(raw, (list, tuple)) or len(raw) != len(api_keys):
        return None
    return [int(v or 0) for v in raw]


# ── 公平等待：票据 + 定向唤醒 ────────────────────────────────────────────────


def register_waiter(provider: str, waiter_id: str, arrived_at: float, *, client: Any | None = None) -> None:
    """登记等待票据：``ZADD NX``，``score = arrived_at``。

    ``arrived_at`` 必须是该 waiter **首次进入等待**的时刻，重试时传同一个值、同一个
    ``waiter_id``：``NX`` 让重复登记**永不刷新 score**。若允许刷新，先来者每次重试都会被
    推到队尾，「先来后到」永远不收敛——这是排队能否收敛的**唯一**关键点。

    票据 ZSET 带 key 级 TTL（:data:`WAITER_TICKET_TTL_SECONDS`）：活着的 waiter 每次重试都会
    续上，进程猝死留下的票据随键一起蒸发。Redis 不可用/出错时静默返回（丢票只退化为轮询）。
    """
    if not waiter_id:
        return
    redis_client = client if client is not None else get_redis_client()
    if redis_client is None:
        return
    ticket_key = waiter_ticket_key(provider)
    try:
        redis_client.zadd(ticket_key, {waiter_id: float(arrived_at)}, nx=True)
        redis_client.expire(ticket_key, WAITER_TICKET_TTL_SECONDS)
    except CACHE_ERRORS:
        logger.debug("登记 Redis 等待票据失败（等待退化为纯轮询）provider=%s", provider, exc_info=True)


def unregister_waiter(provider: str, waiter_id: str, *, client: Any | None = None) -> None:
    """注销票据，并丢掉尚未被消费的唤醒信号。

    离开等待循环时（正常拿到槽位 / 超时放弃 / 异常）都要调用：留下的 wake key 会让下一位
    复用同一 ``waiter_id`` 的使用者立刻「被叫醒」一次，纯属噪声。
    """
    if not waiter_id:
        return
    redis_client = client if client is not None else get_redis_client()
    if redis_client is None:
        return
    try:
        redis_client.zrem(waiter_ticket_key(provider), waiter_id)
        redis_client.delete(waiter_wake_key(provider, waiter_id))
    except CACHE_ERRORS:
        logger.debug("注销 Redis 等待票据失败 provider=%s", provider, exc_info=True)


async def aregister_waiter(
    provider: str,
    waiter_id: str,
    arrived_at: float,
    *,
    client: Any | None = None,
) -> None:
    """:func:`register_waiter` 的异步孪生（同一组键与语义，``ZADD NX`` 保原始到达时间）。

    为什么必须成对存在：Async 调用方（中央 Broker / ``openai_compatible`` 的 async 路径）
    一旦在事件循环里调同步 ``register_waiter``，一次票登记就是一次同步 RTT——它虽然只发生在
    「进入等待」这一刻（不在重试热路径上），但满载时 300 个请求同时进入等待就是 300 次串行
    阻塞，正好把异步化最想解决的那个问题留在门口。
    """
    if not waiter_id:
        return
    redis_client = client if client is not None else get_async_redis_client()
    if redis_client is None:
        return
    ticket_key = waiter_ticket_key(provider)
    try:
        await redis_client.zadd(ticket_key, {waiter_id: float(arrived_at)}, nx=True)
        await redis_client.expire(ticket_key, WAITER_TICKET_TTL_SECONDS)
    except CACHE_ERRORS:
        logger.debug("登记 Redis 等待票据失败（等待退化为纯轮询）provider=%s", provider, exc_info=True)


async def aunregister_waiter(provider: str, waiter_id: str, *, client: Any | None = None) -> None:
    """:func:`unregister_waiter` 的异步孪生（注销票据 + 丢掉未被消费的唤醒信号）。"""
    if not waiter_id:
        return
    redis_client = client if client is not None else get_async_redis_client()
    if redis_client is None:
        return
    try:
        await redis_client.zrem(waiter_ticket_key(provider), waiter_id)
        await redis_client.delete(waiter_wake_key(provider, waiter_id))
    except CACHE_ERRORS:
        logger.debug("注销 Redis 等待票据失败 provider=%s", provider, exc_info=True)


def wait_for_wake(provider: str, waiter_id: str, *, timeout: float, client: Any | None = None) -> bool:
    """阻塞等待定向唤醒（同步 ``BRPOP``）；``True`` = 被叫醒，``False`` = 超时或不可用。

    约束与语义：

    - ``timeout`` 必须**小于**客户端的 ``socket_timeout``（:data:`REDIS_SOCKET_TIMEOUT_SECONDS`，
      2s），否则先到的是读超时，``RedisError`` 会被吞成 ``False``。上层用
      :data:`WAIT_BACKOFF_CAP_SECONDS`（1.0s）正是为了守住这条线。
    - ``timeout <= 0`` 直接返回 ``False``：``BRPOP timeout=0`` 是**永久阻塞**，不是「不等待」。
    - 被叫醒只是「有机会了」：调用方仍要正常 ``acquire_one`` 抢一次槽位。唤醒丢了也只是退化成
      一次轮询（见模块 docstring「公平等待」），**不会**出现叫醒了却拿不到的死锁。
    """
    if not waiter_id:
        return False
    redis_client = client if client is not None else get_redis_client()
    if redis_client is None or timeout <= 0:
        return False
    try:
        raw = redis_client.brpop([waiter_wake_key(provider, waiter_id)], timeout=timeout)
    except CACHE_ERRORS:
        logger.debug("等待 Redis 唤醒信号失败（退化为轮询）provider=%s", provider, exc_info=True)
        return False
    return raw is not None


async def await_for_wake(provider: str, waiter_id: str, *, timeout: float, client: Any | None = None) -> bool:
    """:func:`wait_for_wake` 的异步孪生（``brpop`` 在等待中让出事件循环）。"""
    if not waiter_id:
        return False
    redis_client = client if client is not None else get_async_redis_client()
    if redis_client is None or timeout <= 0:
        return False
    try:
        raw = await redis_client.brpop([waiter_wake_key(provider, waiter_id)], timeout=timeout)
    except CACHE_ERRORS:
        logger.debug("等待 Redis 唤醒信号失败（退化为轮询）provider=%s", provider, exc_info=True)
        return False
    return raw is not None


def _waiter_id_from_reply(raw: Any) -> str | None:
    """``ZPOPMIN`` 的 member 回复统一收敛成 ``str | None``（队空时 Lua 返回 nil）。"""
    if raw is None:
        return None
    if isinstance(raw, bytes):
        return raw.decode() or None
    text = str(raw)
    return text or None


def wake_next_waiter(provider: str, *, client: Any | None = None) -> str | None:
    """唤醒队首 waiter（``ZPOPMIN`` → ``LPUSH 1`` → ``EXPIRE``），返回被唤醒的 ``waiter_id``。

    与 ``release_lease`` 里的 handoff 是**同一段 Lua 实现**（``_HANDOFF_LUA_FUNCTION``），
    只是可以单独调用（例如上层想让某个被回收的槽位立刻交棒）。队里没有票据时返回 ``None``。
    """
    redis_client = client if client is not None else get_redis_client()
    if redis_client is None:
        return None
    try:
        raw = _script(redis_client, _WAKE_NEXT_LUA)(
            keys=[waiter_ticket_key(provider)],
            args=[_wake_key_prefix(_safe_provider_segment(provider))],
            client=redis_client,
        )
    except CACHE_ERRORS:
        logger.debug("唤醒 Redis 队首 waiter 失败 provider=%s", provider, exc_info=True)
        return None
    return _waiter_id_from_reply(raw)


async def awake_next_waiter(provider: str, *, client: Any | None = None) -> str | None:
    """:func:`wake_next_waiter` 的异步孪生（同一段 ``_WAKE_NEXT_LUA``、同一组 keys/args）。"""
    redis_client = client if client is not None else get_async_redis_client()
    if redis_client is None:
        return None
    try:
        raw = await _script(redis_client, _WAKE_NEXT_LUA)(
            keys=[waiter_ticket_key(provider)],
            args=[_wake_key_prefix(_safe_provider_segment(provider))],
            client=redis_client,
        )
    except CACHE_ERRORS:
        logger.debug("唤醒 Redis 队首 waiter 失败 provider=%s", provider, exc_info=True)
        return None
    return _waiter_id_from_reply(raw)


__all__ = [
    "AcquiredLease",
    "BatchLeaseResult",
    "DEFAULT_LEASE_TTL_SECONDS",
    "LEASE_KEY_PREFIX",
    "REDIS_URL_ENV",
    "WAIT_BACKOFF_CAP_SECONDS",
    "aacquire_batch",
    "aacquire_one",
    "ainflight_counts",
    "arelease_lease",
    "arenew_lease",
    "async_redis_leases_available",
    "await_for_wake",
    "awake_next_waiter",
    "acquire_batch",
    "acquire_one",
    "clamp_lease_ttl",
    "cursor_key",
    "derive_key_id",
    "get_async_redis_client",
    "get_redis_client",
    "inflight_counts",
    "lease_zset_key",
    "redis_leases_available",
    "aregister_waiter",
    "register_waiter",
    "release_lease",
    "renew_lease",
    "reset_caches",
    "aunregister_waiter",
    "unregister_waiter",
    "wait_for_wake",
    "waiter_ticket_key",
    "waiter_wake_key",
    "wake_next_waiter",
]
