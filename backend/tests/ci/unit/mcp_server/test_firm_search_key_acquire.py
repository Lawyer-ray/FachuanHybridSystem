"""检索通道向 Key 池要槽位：失败归因（``busy`` vs ``no_key``）与显式等待预算。

## 这些用例守的是什么

1. **``no_key`` 被当成万能原因**：``firm_search._search_locked`` 走兼容入口
   ``pool.acquire("")``，返回 ``None`` 就一律折成 ``reason="no_key"``。而
   ``web_search._FIRM_COOLDOWN_BY_REASON`` 里 ``no_key`` 冷却 60s、``busy`` 只有 10s——
   「我们自己闸门满了」于是被当成「平台没配 Key」，兜底通道在并发高峰（恰好最需要
   它的时候）整体停摆一分钟。真正的 ``no_key`` 只剩「池里一把 Key 都没有」。
2. **默认等待预算太贵**：``acquire()`` 不带 ``timeout`` 时会继承
   ``FACHUAN_KEY_WAIT_SECONDS`` 的 15s，而它整段落在 ``_GATE_WAIT_SECONDS``（15s）
   闸门**之内**，一次检索最坏叠成「15 + 15 + 45」秒。检索只是兜底通道，拿不到槽
   就该尽快报 ``busy`` 让调用方按 10 秒短冷却回来。

归因的判据必须落在 ``KeyPool`` 的真实语义上（``saturated`` / ``rate_limited`` /
``has_key_for``），所以下面两个用例用的是**真池**，只把 Redis 后端换成替身。
"""

from __future__ import annotations

import importlib
import time
from typing import Any

import pytest

from apps.core.llm import redis_lease
from apps.core.llm.key_pool import KeyPool, key_wait_seconds


def _firm_module() -> Any:
    return importlib.import_module("mcp_server.firm_search")


def _config(firm: Any) -> Any:
    """一份最小的检索配置：不读库、不拼地址，只用于构造 Key 池。"""
    return firm.FirmSearchConfig(
        url="http://gw:4000/WebSearch/mcp",
        keys=("sk-1", "sk-2"),
        timeout=45.0,
        provider="law-gw",
        concurrency_per_key=1,
    )


class _StatusError(Exception):
    """模拟 SDK 的状态错误：``key_pool._exception_status`` 从 ``.status_code`` 取码。"""

    def __init__(self, status: int) -> None:
        super().__init__(f"status {status}")
        self.status_code = status


class _RecordingPool:
    """只记录 ``acquire_slot`` 等待预算的池替身。

    真池要走 Redis 才会进「等超时」分支，单测里跑不出 2 秒的等待语义；这里只关心
    「调用方显式传了什么」，所以用替身，不让用例跟计时赛跑。
    """

    def __init__(self) -> None:
        self.keys = ["sk-1"]
        self.timeouts: list[float | None] = []

    def acquire_slot(self, model: str = "", *, timeout: float | None = None, lease_ttl: float | None = None) -> None:
        self.timeouts.append(timeout)
        return None

    def release_slot(self, lease: Any, **kwargs: Any) -> None:
        raise AssertionError("没拿到租约就不该释放")

    def saturated(self, model: str = "") -> bool:
        return False

    def rate_limited(self, model: str = "") -> bool:
        return False

    def has_key_for(self, model: str = "") -> bool:
        return True


class TestNoSlotReason:
    """``None`` 槽位按池的真实状态归因：饱和/限流 → ``busy``，真没 Key → ``no_key``。"""

    def test_saturated_pool_reports_busy(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """别的进程把槽占满、等待超时：这是 ``busy``，不是「平台没配 Key」。"""
        firm = _firm_module()
        pool = KeyPool(["sk-1"], concurrency_per_key=1, provider="law-gw")
        monkeypatch.setattr(firm, "_key_pool", lambda cfg: pool)
        monkeypatch.setattr(KeyPool, "_shared_cooling", lambda self: {})
        # Redis 可用 + 一把槽都抢不到 = 分布式严格模式下「全槽满载」的真实形状
        monkeypatch.setattr(redis_lease, "redis_leases_available", lambda: True)
        monkeypatch.setattr(redis_lease, "acquire_one", lambda *args, **kwargs: (True, None))
        # 默认预算设回 15s，再把检索通道的预算压到 50ms：把「继承默认值」变成可观测的耗时差异
        monkeypatch.setenv("FACHUAN_KEY_WAIT_SECONDS", "15")
        monkeypatch.setattr(firm, "_KEY_ACQUIRE_WAIT_SECONDS", 0.05)

        started = time.monotonic()
        out = firm._search_locked(_config(firm), "合同", 5)
        elapsed = time.monotonic() - started

        assert out["reason"] == "busy"
        assert pool.saturated("") is True
        assert elapsed < 5.0, "继承了 FACHUAN_KEY_WAIT_SECONDS 的 15s 默认预算"

    def test_all_keys_rate_limited_reports_busy(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """候选 Key 全在 429 冷却里：同样是 ``busy``（池里不是没有 Key，只是此刻轮不到）。"""
        firm = _firm_module()
        monkeypatch.setattr(KeyPool, "FAILS_BEFORE_COOLDOWN", 1)
        # provider 留空：不碰跨进程健康表（Django cache），冷却只记在本地
        pool = KeyPool(["sk-1", "sk-2"], concurrency_per_key=1)
        for idx in range(2):
            pool.release(idx, success=False, model="", error=_StatusError(429), cooldown_seconds=60.0)
        assert pool.rate_limited("") is True  # 先证明替身造出的确实是「全池限流」
        monkeypatch.setattr(firm, "_key_pool", lambda cfg: pool)

        out = firm._search_locked(_config(firm), "合同", 5)

        assert out["reason"] == "busy"

    def test_empty_pool_still_reports_no_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """池里确实没有任何 Key：这是唯一该按「等运维」长冷却的原因。"""
        firm = _firm_module()
        pool = KeyPool([], concurrency_per_key=0, provider="law-gw")
        assert pool.has_key_for("") is False
        monkeypatch.setattr(firm, "_key_pool", lambda cfg: pool)

        out = firm._search_locked(_config(firm), "合同", 5)

        assert out["reason"] == "no_key"


class TestWaitBudget:
    def test_budget_is_passed_explicitly(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """等待预算必须显式传入，且远小于 ``FACHUAN_KEY_WAIT_SECONDS`` 的 15s 默认值。"""
        firm = _firm_module()
        pool = _RecordingPool()
        monkeypatch.setattr(firm, "_key_pool", lambda cfg: pool)
        monkeypatch.setenv("FACHUAN_KEY_WAIT_SECONDS", "15")

        out = firm._search_locked(_config(firm), "合同", 5)

        assert pool.timeouts == [firm._KEY_ACQUIRE_WAIT_SECONDS]
        assert 0 < firm._KEY_ACQUIRE_WAIT_SECONDS < key_wait_seconds()
        assert out["reason"] == "busy"
