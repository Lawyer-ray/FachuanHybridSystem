"""真实 Redis 上的租约 Lua 契约测试（``redis_lease`` 五段脚本的行为锚点）。

## 为什么需要这一层

``tests/ci/unit/core/llm/test_redis_lease_and_broker.py`` 里的 ``_FakeRedisEval`` 是
**用 Python 复刻 Lua 语义**、按脚本文本 identity 分派的替身：脚本改错了，替身跟着改错，
测试照样绿——等于自己验证自己。本文件把同一批不变量钉在**真实 Redis** 上，断言只看
脚本跑完之后 ZSET 的真实状态（``ZCARD`` / ``TTL`` / ``ZSCORE``），不解释脚本。

## 边界

- 只通过 ``acquire_one`` / ``acquire_batch`` / ``release_lease`` / ``renew_lease`` /
  ``inflight_counts`` 这些公共 API 驱动，不直接 ``eval`` 脚本、也不在测试里复刻脚本逻辑。
- URL 取 ``FACHUAN_TEST_REDIS_URL``（缺省 ``redis://127.0.0.1:6379``），只在这一个专用
  db（``TEST_REDIS_DB``，默认 14）上 ``flushdb``：**绝不冲 db 0**，那里可能是开发栈的真实缓存。
- 没有 Redis 时整体 **skip 而不是 fail**：跑单测的机器不一定起了 Redis，不该因此变红。
  探活只吞 ``redis.RedisError``（连不上 / 超时），URL 写错这类配置错误照旧当场炸出来。
- 不覆盖的部分：Redis 抖动时的 fail-open 降级（``(False, None)``）、Key 选择策略、
  HTTP Key Broker 的 SSE / 429 换 Key —— 那些由 ``test_redis_lease_and_broker.py`` 负责。
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor

import pytest
import redis

from apps.core.llm import redis_lease

#: 测试专用 Redis URL 的环境变量（CI / 本地自建实例可覆盖）。
REDIS_URL_ENV = "FACHUAN_TEST_REDIS_URL"
DEFAULT_REDIS_URL = "redis://127.0.0.1:6379"

#: 专用库号。刻意不用 0：``flushdb`` 是破坏性操作，而 db 0 往往就是开发栈的真实缓存。
TEST_REDIS_DB = 14

#: 租约里的平台名（只影响 ZSET 前缀；提成常量便于按前缀排查 Redis 残留）。
PROVIDER = "deepseek"


def _test_redis_url() -> str:
    return (os.getenv(REDIS_URL_ENV) or DEFAULT_REDIS_URL).strip()


def _new_client() -> redis.Redis:
    """建一个带短超时的客户端：Redis 半死不活时让用例快速失败，而不是挂到 pytest 超时。"""
    return redis.Redis.from_url(
        _test_redis_url(),
        db=TEST_REDIS_DB,
        socket_connect_timeout=2.0,
        socket_timeout=2.0,
        health_check_interval=30,
    )


def _redis_available() -> bool:
    """探活：只吞 ``redis.RedisError``，别的异常（URL 非法等）让它照常冒出来。"""
    try:
        return bool(_new_client().ping())
    except redis.RedisError:
        return False


pytestmark = pytest.mark.skipif(
    not _redis_available(),
    reason=f"真实 Redis 不可用（{REDIS_URL_ENV} 缺省 {DEFAULT_REDIS_URL} 的 db={TEST_REDIS_DB} ping 不通）",
)


@pytest.fixture()
def conn() -> Iterator[redis.Redis]:
    """每个用例一套干净键空间：用例前后各 ``flushdb`` 一次，只冲专用 db。"""
    client = _new_client()
    resolved_db = client.connection_pool.connection_kwargs.get("db")
    # URL 自带的库号（``redis://host:port/0``）优先于 ``db=`` 参数。真被指到别的库时
    # 必须在 flushdb 之前停手，否则这条用例会清掉别人的缓存。
    assert resolved_db == TEST_REDIS_DB, f"拒绝在非专用库上 flushdb：实际 db={resolved_db}，期望 {TEST_REDIS_DB}"
    client.flushdb()
    try:
        yield client
    finally:
        client.flushdb()
        client.close()


def _fake_api_keys(count: int) -> list[str]:
    return [f"sk-contract-{i:02d}" for i in range(count)]


def _zset_key(api_key: str) -> str:
    return redis_lease.lease_zset_key(PROVIDER, api_key)


def _acquire(
    conn: redis.Redis,
    api_keys: list[str],
    *,
    limit: int,
    ttl: float = redis_lease.DEFAULT_LEASE_TTL_SECONDS,
    allow_over_limit: bool = False,
) -> redis_lease.AcquiredLease | None:
    """调一次 ``acquire_one``；返回 ``None`` 表示「Redis 正常但满载拒绝」。

    ``backend_ok=False`` 是 fail-open 降级（Redis 出错），本文件要的是真实 Redis 生效，
    所以那条路径在这里直接断言失败，而不是被悄悄吞成「满载」。
    """
    ok, lease = redis_lease.acquire_one(
        PROVIDER,
        api_keys,
        limit=limit,
        ttl=ttl,
        allow_over_limit=allow_over_limit,
        client=conn,
    )
    assert ok is True, "Redis 租约后端不可用（fail-open），本用例要求真实 Redis 生效"
    return lease


# ── 1. 满载拒绝 + 释放后槽位可复用 ──────────────────────────────────────────


def test_full_pool_rejects_and_released_slot_is_reusable(conn: redis.Redis) -> None:
    """守「上限精确执行」：占满 ``limit`` 后再占必须被拒绝，且拒绝时不许写进 ZSET。

    写错的后果：满载判断用 ``<=`` 或读的是陈旧计数时，第 4 个请求会被放过去，
    单 Key 并发直接顶穿网关配额；拒绝分支若顺手 ``ZADD`` 了，被拒的请求还会漏成幽灵租约，
    直到 TTL 到期前一直白占一个槽位。释放后必须立刻能重新占上，否则池子只减不增。
    """
    api_keys = _fake_api_keys(1)
    zkey = _zset_key(api_keys[0])

    leases = [_acquire(conn, api_keys, limit=3) for _ in range(3)]
    assert all(lease is not None for lease in leases)
    assert [lease.candidate_pos for lease in leases if lease is not None] == [0, 0, 0]
    assert {lease.zset_key for lease in leases if lease is not None} == {zkey}
    assert conn.zcard(zkey) == 3
    assert conn.ttl(zkey) > 0, "占槽必须给整个 ZSET 设 TTL，否则进程崩溃后残留集合永不过期"

    assert _acquire(conn, api_keys, limit=3) is None
    assert conn.zcard(zkey) == 3, "满载拒绝不得写入成员"

    first = leases[0]
    assert first is not None
    assert redis_lease.release_lease(zkey, first.lease_id, client=conn) is True
    assert conn.zcard(zkey) == 2

    reacquired = _acquire(conn, api_keys, limit=3)
    assert reacquired is not None, "释放出的槽位必须能立刻被复用"
    assert conn.zcard(zkey) == 3
    assert conn.zscore(zkey, reacquired.lease_id) is not None
    assert conn.zscore(zkey, first.lease_id) is None


# ── 2. 超限放行 ───────────────────────────────────────────────────────────


def test_allow_over_limit_fourth_lease_lands_in_zset(conn: redis.Redis) -> None:
    """守 ``allow_over_limit`` 只在显式打开时突破上限，且突破要体现在真实 ZCARD 上。

    写错的后果：超限标志与「选了哪把 Key」脱钩（返回 0 却仍 ZADD、或返回负下标却按正数
    解析）时，调用方看到 ``over_limit=False`` 于是一直超发；反过来若超限分支干脆不写成员，
    这条租约就永远不会被 TTL 回收，也没人知道它存在。
    """
    api_keys = _fake_api_keys(1)
    zkey = _zset_key(api_keys[0])

    for _ in range(3):
        assert _acquire(conn, api_keys, limit=3) is not None
    assert conn.zcard(zkey) == 3

    over = _acquire(conn, api_keys, limit=3, allow_over_limit=True)
    assert over is not None
    assert over.over_limit is True
    assert over.candidate_pos == 0
    assert conn.zcard(zkey) == 4
    assert conn.zscore(zkey, over.lease_id) is not None


# ── 3. 崩溃自愈 ───────────────────────────────────────────────────────────


def test_crashed_process_stale_lease_is_purged_on_next_acquire(conn: redis.Redis) -> None:
    """守 ``ZREMRANGEBYSCORE -inf now``：崩溃进程留下的过期成员必须在选槽前被清掉。

    写错的后果：只剩 ``ZCARD`` 数总数、不清过期成员时，``kill -9`` 几次之后每个 Key 都
    「看起来满载」，池子永久性假死——没有任何报错，只是所有请求一直排队到超时。
    这里用 ``limit=1`` 把判定逼到最紧：残留成员不被清掉，这次 acquire 就只能返回 ``None``。
    """
    api_keys = _fake_api_keys(1)
    zkey = _zset_key(api_keys[0])
    stale_id = "crashed-lease-0001"
    conn.zadd(zkey, {stale_id: time.time() - 100})
    assert conn.zcard(zkey) == 1

    lease = _acquire(conn, api_keys, limit=1)
    assert lease is not None, "崩溃残留的过期租约必须被自动回收，否则 Key 永久假满载"
    assert conn.zscore(zkey, stale_id) is None, "过期成员必须被 ZREMRANGEBYSCORE 清掉"
    assert conn.zcard(zkey) == 1
    assert conn.zscore(zkey, lease.lease_id) is not None


# ── 4. 幂等释放 ───────────────────────────────────────────────────────────


def test_release_twice_returns_false_and_spares_sibling_leases(conn: redis.Redis) -> None:
    """守「不误减」：``ZREM key lease_id`` 精确到成员，重复释放返回 False 且不动兄弟槽位。

    写错的后果：释放写成 ``ZREM key <某个成员>`` / ``ZCARD 减一`` 之类的模糊操作时，
    迟到释放或重复释放会顺手删掉同 Key 上别人的在飞租约，实际并发被偷偷放大——
    表现是「偶发顶穿网关」，且日志里一条异常都没有。
    """
    api_keys = _fake_api_keys(1)
    zkey = _zset_key(api_keys[0])

    first = _acquire(conn, api_keys, limit=3)
    second = _acquire(conn, api_keys, limit=3)
    assert first is not None
    assert second is not None
    assert conn.zcard(zkey) == 2

    assert redis_lease.release_lease(zkey, first.lease_id, client=conn) is True
    assert redis_lease.release_lease(zkey, first.lease_id, client=conn) is False, "重复释放必须返回 False"

    assert conn.zcard(zkey) == 1
    assert conn.zscore(zkey, first.lease_id) is None
    assert conn.zscore(zkey, second.lease_id) is not None, "同 Key 上其它 lease 不得被误删"
    assert redis_lease.inflight_counts(PROVIDER, api_keys, client=conn) == [1]


# ── 5. 续期与不复活 ───────────────────────────────────────────────────────


def test_renew_extends_expiry_and_never_resurrects_released_lease(conn: redis.Redis) -> None:
    """守续期只对**仍在集合里**的成员生效：score 变大，已释放的租约不给续活。

    写错的后果：续期若用无条件 ``ZADD``，客户端在 release 之后迟到的 ``renew_lease``
    会把租约重新写回 ZSET（成员复活）且没人再释放它，槽位被永久占住直到 TTL；
    若续期不更新 score，长请求（最高 300s）跑到一半就被别的进程当成过期租约清掉，
    实际并发在无告警的情况下翻倍。
    """
    api_keys = _fake_api_keys(1)
    zkey = _zset_key(api_keys[0])

    lease = _acquire(conn, api_keys, limit=1, ttl=redis_lease.MIN_LEASE_TTL_SECONDS)
    assert lease is not None
    before = conn.zscore(zkey, lease.lease_id)
    assert before is not None

    assert redis_lease.renew_lease(zkey, lease.lease_id, ttl=120, client=conn) is True
    after = conn.zscore(zkey, lease.lease_id)
    assert after is not None
    assert after > before + 60, f"续期必须把 score 推到更晚（{before} → {after}）"

    assert redis_lease.release_lease(zkey, lease.lease_id, client=conn) is True
    assert redis_lease.renew_lease(zkey, lease.lease_id, ttl=120, client=conn) is False
    assert conn.zscore(zkey, lease.lease_id) is None, "已释放的租约不得被续期复活"
    assert conn.exists(zkey) == 0, "续期不得把已经清空的 ZSET 重新建出来"


# ── 6. 批量互不相同 + 饱和标志 ─────────────────────────────────────────────


def test_batch_picks_distinct_candidates_then_reports_saturation(conn: redis.Redis) -> None:
    """守 ``acquire_batch`` 的「互不相同优先」与饱和回退：count ≤ 可用槽位时必须一人一把 Key。

    写错的后果：多答轮次（``KeyScheduler``）拿到重复的 Key 就等于把 5 条并答挤在同一把
    Key 的同一份配额上，网关 429 一片；而 ``saturated`` 若恒为 False，上层就永远看不到
    「已经在超配复用」，无从做背压或降级。
    """
    api_keys = _fake_api_keys(10)
    limit = 2

    ok, result = redis_lease.acquire_batch(PROVIDER, api_keys, 5, limit=limit, client=conn)
    assert ok is True
    assert result is not None
    assert result.saturated is False
    assert len(result.leases) == 5
    positions = [lease.candidate_pos for lease in result.leases]
    assert len(set(positions)) == 5, f"批量租约必须落在互不相同的 Key 上，实际 {positions}"
    assert len({lease.zset_key for lease in result.leases}) == 5
    assert sorted(redis_lease.inflight_counts(PROVIDER, api_keys, client=conn) or []) == [0] * 5 + [1] * 5

    # 10 把 Key × limit 2 = 20 个槽位；再补 3 批（各 5 个）正好填满。
    for _ in range(3):
        ok, filled = redis_lease.acquire_batch(PROVIDER, api_keys, 5, limit=limit, client=conn)
        assert ok is True
        assert filled is not None
        assert filled.saturated is False, "还没到 limit 时不该报饱和"
    counts = redis_lease.inflight_counts(PROVIDER, api_keys, client=conn)
    assert counts == [limit] * 10, f"池子应被打满到每把 Key {limit} 个在飞，实际 {counts}"

    ok, saturated = redis_lease.acquire_batch(PROVIDER, api_keys, 1, limit=limit, client=conn)
    assert ok is True
    assert saturated is not None
    assert saturated.saturated is True, "每把 Key 都到 limit 后，saturated 必须为 True"
    assert len(saturated.leases) == 1, "饱和后仍要 best-effort 给出一个槽位，而不是空手而归"


# ── 7. ZSET 的 TTL 只延长不缩短 ───────────────────────────────────────────


def test_zset_ttl_is_only_extended_never_shortened(conn: redis.Redis) -> None:
    """守「TTL 只延长不缩短」：短 TTL 通道不得把长 TTL 租约所在的 ZSET 提前埋掉。

    写错的后果（这条最容易被后人改回无条件 ``EXPIRE``）：MCP 检索 120s、多答轮次 300s、
    broker 150s 共用同一把 Key 的 ZSET；一次 ``ttl=10`` 的短请求若把整个 ZSET 的过期时间
    改到 40 秒后，几百秒的长租约连同集合一起蒸发，并发上限在**没有任何报错**的情况下失守。
    """
    api_keys = _fake_api_keys(1)
    zkey = _zset_key(api_keys[0])

    long_lease = _acquire(conn, api_keys, limit=3, ttl=300)
    assert long_lease is not None
    long_ttl = conn.ttl(zkey)
    assert long_ttl > 200, f"300s 租约应把 ZSET TTL 设到 ~330s，实际 {long_ttl}"

    short_lease = _acquire(conn, api_keys, limit=3, ttl=10)
    assert short_lease is not None
    short_ttl = conn.ttl(zkey)
    assert short_ttl > 200, f"短 TTL 请求把 ZSET TTL 缩短到了 {short_ttl}s（应保持 > 200）"
    assert short_ttl >= long_ttl - 2, f"TTL 只延长不缩短：{long_ttl} → {short_ttl}"
    assert conn.zscore(zkey, long_lease.lease_id) is not None
    assert conn.zscore(zkey, short_lease.lease_id) is not None


# ── 8. 脚本可重复调用（EVALSHA 改造的回归位）──────────────────────────────


def test_lua_scripts_survive_repeated_calls_without_noscript(conn: redis.Redis) -> None:
    """守「同一脚本可被反复调用、不报 NOSCRIPT」——给将来的 ``EVALSHA`` 改造留的回归位。

    现状是每条命令都 ``EVAL``，脚本体自带全文，天然没有缓存问题。改 ``EVALSHA`` 后脚本缓存
    会随 ``SCRIPT FLUSH`` / 主从切换 / 重启消失，一旦缺少 ``NOSCRIPT`` 回退，租约引擎会在
    Redis 重启后**每一把 Key 都 fail-open**，跨进程上限静默退化。五段脚本各跑 20 轮，
    任何一段在缓存缺失时抛 ``NoScriptError`` 都会在这里红掉。
    """
    api_keys = _fake_api_keys(1)
    for _ in range(20):
        lease = _acquire(conn, api_keys, limit=0)
        assert lease is not None
        assert redis_lease.renew_lease(lease.zset_key, lease.lease_id, client=conn) is True
        assert redis_lease.release_lease(lease.zset_key, lease.lease_id, client=conn) is True

        ok, batch = redis_lease.acquire_batch(PROVIDER, api_keys, 1, limit=1, client=conn)
        assert ok is True
        assert batch is not None
        assert redis_lease.release_lease(batch.leases[0].zset_key, batch.leases[0].lease_id, client=conn) is True
        assert redis_lease.inflight_counts(PROVIDER, api_keys, client=conn) == [0]


# ── 9. 原子性压力采样 ─────────────────────────────────────────────────────


def test_concurrent_acquire_release_never_exceeds_limit(conn: redis.Redis) -> None:
    """守「任何时刻都不超发」：8 线程抢 2 把 Key × limit 3 时，逐把 Key 的 ZCARD 峰值 ≤ limit。

    写错的后果：选槽与 ``ZADD`` 若不在同一个脚本里（或 Lua 里先算后写中间插了别的命令），
    并发下两个请求会同时看到「还有空位」然后一起写进去；这类超发只在真实并发和真实 Redis
    上出现，Python 替身是单线程的，永远复现不了。

    峰值**不**断言落在 ``limit`` 上：采样间隔 1ms 有可能错过瞬时尖峰，只断言不该超的方向。
    但「压测真的跑了」是硬断言——每个线程 30 次全部成交、结束后所有 ZSET 归零。
    """
    api_keys = _fake_api_keys(2)
    zkeys = [_zset_key(api_key) for api_key in api_keys]
    limit = 3
    workers = 8
    rounds_per_worker = 30
    worker_clients = [_new_client() for _ in range(workers)]
    samples: list[int] = []
    stop_sampling = threading.Event()

    def _sample_zcard_peak() -> None:
        while not stop_sampling.is_set():
            samples.append(max(conn.zcard(zkey) for zkey in zkeys))
            time.sleep(0.001)

    def _run_worker(client: redis.Redis) -> int:
        completed = 0
        for _ in range(rounds_per_worker):
            deadline = time.monotonic() + 10.0
            while True:
                lease = _acquire(client, api_keys, limit=limit)
                if lease is not None:
                    break
                assert time.monotonic() < deadline, "池子满载且 10s 内没有释放出槽位（疑似漏槽）"
                time.sleep(0.001)
            # 模拟真实请求：租约要被持有一小会儿，否则压测压不出重叠在飞。
            time.sleep(0.002)
            assert redis_lease.release_lease(lease.zset_key, lease.lease_id, client=client) is True
            completed += 1
        return completed

    sampler = threading.Thread(target=_sample_zcard_peak, name="lease-zcard-sampler", daemon=True)
    sampler.start()
    try:
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="lease-worker") as executor:
            completed = list(executor.map(_run_worker, worker_clients))
    finally:
        stop_sampling.set()
        sampler.join(timeout=5.0)
        # 只关连接，不清键：下面那条「结束后全为 0」的断言必须看着真实的残留状态。
        for client in worker_clients:
            client.close()

    assert sum(completed) == workers * rounds_per_worker
    assert len(samples) >= 10, f"采样线程没跑起来（只有 {len(samples)} 个样本）"
    assert max(samples) <= limit, f"任意时刻单把 Key 的在飞数都不得超过 {limit}，实测峰值 {max(samples)}"
    assert [conn.zcard(zkey) for zkey in zkeys] == [0, 0], "压力结束后所有租约必须已被释放"
