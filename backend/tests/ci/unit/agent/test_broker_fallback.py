"""Broker 探活兜底：进程级熔断状态机 + 三个调用点回落直连。

## 守的是什么

:mod:`apps.core.llm.broker` 是中央 Key Broker，三个调用点原本只要
``FACHUAN_KEY_BROKER_URL`` 非空就把 Agent 的 ``base_url`` 改指 Broker，**没探活
没回退**——Broker 一挂，所有 Agent 对话直接失败（``deploy/env/prod.env`` 已经
export 了这个变量，所以不是理论风险）。

本文件钉四条不变量（对应 ``broker_health`` 模块 docstring 三条红线）：

1. **未配置 → 一次 socket 都不开**；
2. **探活便宜**：TTL 窗口内只探一次，熔断冷却期内**完全不再探**；
3. **熔断后回落到「今天没配 Broker」的那条路**：直连 ``base_url`` + 真实 Key
   轮转（不是 broker token，也没有第二种回落）；
4. **同一进程不分裂**：同一窗口内反复调用只有一个答案——这是「3 × N 顶穿网关」
   老 bug 的防线（A 走 Broker、B 走直连会同时打网关）。

全部离线：``socket.create_connection`` 换成桩（**绝不真开端口**），时钟换成可拨的
桩（不 ``sleep``），因此断言的是状态机语义，而不是「跑了多久」。
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from types import SimpleNamespace

import pytest

from apps.agent.backends.dsh_config import DSH_HOME_ENV, build_config
from apps.agent.backends.gateway_cache import GatewaySettings, resolve_gateway_target
from apps.agent.pi.model_config import build_models_json
from apps.core.llm import broker_health
from apps.core.llm.broker_health import COOLDOWN_ENV, FAIL_THRESHOLD_ENV, PROBE_TTL_ENV

BROKER_URL = "http://127.0.0.1:8012/v1"
BROKER_TOKEN = "broker-tok-xyz"  # pragma: allowlist secret
UPSTREAM_URL = "http://upstream.internal:4000/v1"
UPSTREAM_KEY = "sk-upstream-1"  # pragma: allowlist secret

#: 默认阈值（``FAIL_THRESHOLD`` 默认 2）下，熔断需要两个探活窗口。
FIRST_TTL_JUMP = 5.1


class _FakeSocket:
    """只实现 ``close()`` 的假连接：探活连上后必须关掉，否则就是 fd 泄漏。"""

    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class _ProbeStub:
    """``socket.create_connection`` 的替身：记次数，按剧本给结果（不碰真端口）。"""

    def __init__(self, verdicts: list[bool]) -> None:
        self.verdicts = verdicts
        self.addresses: list[tuple[str, int]] = []
        self.sockets: list[_FakeSocket] = []

    @property
    def attempts(self) -> int:
        return len(self.addresses)

    def __call__(self, address: tuple[str, int], timeout: float | None = None) -> _FakeSocket:
        self.addresses.append(address)
        # 剧本用尽后沿用最后一条：多数用例只需要「一直失败 / 一直成功」。
        healthy = self.verdicts[min(self.attempts - 1, len(self.verdicts) - 1)]
        if not healthy:
            raise ConnectionRefusedError(61, "Connection refused")
        connection = _FakeSocket()
        self.sockets.append(connection)
        return connection


class _Clock:
    """可拨的 ``broker_health._now`` 替身：时间旅行取代 ``sleep``。"""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture(autouse=True)
def _isolated_health(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """每个用例都从「没配 Broker + 状态机初始」起跑。

    状态是进程级的，跨用例残留会让「探活次数」这类断言变成薛定谔的——所以
    前后各复位一次，连环境变量一并清干净（宿主机可能真的 export 了它们）。
    """
    for name in (
        "FACHUAN_KEY_BROKER_URL",
        "FACHUAN_KEY_BROKER_TOKEN",
        "FACHUAN_PI_GATEWAY_URL",
        "FACHUAN_PI_GATEWAY_KEY",
        PROBE_TTL_ENV,
        FAIL_THRESHOLD_ENV,
        COOLDOWN_ENV,
    ):
        monkeypatch.delenv(name, raising=False)
    broker_health.reset_health_state()
    yield
    broker_health.reset_health_state()


def _configure(monkeypatch: pytest.MonkeyPatch, *, url: str = BROKER_URL, token: str = BROKER_TOKEN) -> None:
    """配一个 Broker 地址（外加令牌，用来断言回落时不会把它发给上游）。"""
    monkeypatch.setenv("FACHUAN_KEY_BROKER_URL", url)
    monkeypatch.setenv("FACHUAN_KEY_BROKER_TOKEN", token)


def _stub_probe(monkeypatch: pytest.MonkeyPatch, *verdicts: bool) -> _ProbeStub:
    """把 ``broker_health`` 里的 socket 整个换成桩。

    换的是**模块里的 socket 名**而不是标准库的 ``create_connection``：这样连
    「实现偷偷用了别的 socket API」都会以 ``AttributeError`` 暴露，而不是静默
    真连端口。
    """
    probe = _ProbeStub(list(verdicts))
    monkeypatch.setattr(broker_health, "socket", SimpleNamespace(create_connection=probe))
    return probe


def _stub_clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    clock = _Clock()
    monkeypatch.setattr(broker_health, "_now", clock)
    return clock


def _trip_open(probe: _ProbeStub, clock: _Clock) -> None:
    """把状态机推到 ``OPEN``：先失败一次（未达阈值），过一个 TTL 再失败一次。"""
    assert broker_health.effective_broker_url() == BROKER_URL, "首次失败未达阈值，CLOSED 仍走 Broker"
    clock.advance(FIRST_TTL_JUMP)
    assert broker_health.effective_broker_url() == "", "连续失败达阈值必须熔断"
    assert probe.attempts == 2


class _Provider:
    """``LLMProvider`` 的最小形状（够 pi 的 models.json 与 dsh 的配置映射用）。"""

    name = "law-gw"
    base_url = UPSTREAM_URL
    api_keys = UPSTREAM_KEY
    default_model = "kimi-2.6"
    extra_models = ""
    enable_thinking = False
    vision_model = ""
    concurrency_per_key = 3


def _gateway_settings() -> GatewaySettings:
    return GatewaySettings(
        name="law-gw",
        base_url=UPSTREAM_URL,
        concurrency_per_key=3,
        api_keys=(UPSTREAM_KEY,),
        models=("kimi-2.6",),
        default_model="kimi-2.6",
    )


class TestEffectiveBrokerUrl:
    def test_unconfigured_returns_empty_without_any_probe(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """没配 ``FACHUAN_KEY_BROKER_URL`` → 空串，且一次 socket 都不开。"""
        probe = _stub_probe(monkeypatch, True)
        _stub_clock(monkeypatch)
        assert broker_health.effective_broker_url() == ""
        # 空 URL 的显式探活也只回「不健康」：URL 解不出 host:port，不该去连任何地方。
        assert broker_health.probe_broker() is False
        assert probe.attempts == 0

    def test_healthy_broker_probed_once_per_ttl(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """探活成功 → 原 URL；TTL 窗口内不再探，过窗口才探第二次。"""
        _configure(monkeypatch)
        probe = _stub_probe(monkeypatch, True)
        clock = _stub_clock(monkeypatch)

        assert broker_health.effective_broker_url() == BROKER_URL
        assert probe.attempts == 1
        clock.advance(4.9)
        assert broker_health.effective_broker_url() == BROKER_URL
        assert probe.attempts == 1, "TTL 内的调用必须复用上次结论，不许再探"
        clock.advance(0.2)
        assert broker_health.effective_broker_url() == BROKER_URL
        assert probe.attempts == 2, "超过 TTL 才允许再探一次"

        assert probe.addresses == [("127.0.0.1", 8012), ("127.0.0.1", 8012)]
        assert all(connection.closed for connection in probe.sockets), "探活连接必须关闭"

    def test_failures_trip_open_and_stop_probing(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """连续失败达阈值 → 熔断返回空串；冷却期内不再探、也不刷日志。"""
        _configure(monkeypatch)
        probe = _stub_probe(monkeypatch, False)
        clock = _stub_clock(monkeypatch)

        with caplog.at_level(logging.WARNING, logger=broker_health.__name__):
            assert broker_health.effective_broker_url() == BROKER_URL, "阈值前的失败不改路由"
            assert probe.attempts == 1
            assert caplog.records == [], "TTL 内的正常探活不许打日志"

            clock.advance(FIRST_TTL_JUMP)
            assert broker_health.effective_broker_url() == ""
            assert probe.attempts == 2
            warnings = [record for record in caplog.records if record.levelno == logging.WARNING]
            assert len(warnings) == 1, "状态切换只打一条 WARNING"
            assert "127.0.0.1:8012" in warnings[0].getMessage()

            # 冷却期内（30s）：结论恒定、不探活、不新增日志。
            for _ in range(20):
                assert broker_health.effective_broker_url() == ""
            clock.advance(29.0)
            assert broker_health.effective_broker_url() == ""
            assert probe.attempts == 2, "冷却期内绝不探活"
            assert len([record for record in caplog.records if record.levelno == logging.WARNING]) == 1

    def test_cooldown_expiry_half_open_recovers(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """冷却到期 + 探活成功 → 回到原 URL（HALF_OPEN 收敛回 CLOSED）。"""
        _configure(monkeypatch)
        probe = _stub_probe(monkeypatch, False, False, True)
        clock = _stub_clock(monkeypatch)
        _trip_open(probe, clock)

        clock.advance(30.1)
        assert broker_health.effective_broker_url() == BROKER_URL, "半开探活成功应恢复 Broker 路由"
        assert probe.attempts == 3
        assert broker_health.effective_broker_url() == BROKER_URL
        assert probe.attempts == 3, "回到 CLOSED 后重新按 TTL 节流"

    def test_cooldown_expiry_still_failing_stays_open(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """冷却到期 + 仍失败 → 继续熔断，并重新开始一个完整冷却期。"""
        _configure(monkeypatch)
        probe = _stub_probe(monkeypatch, False)
        clock = _stub_clock(monkeypatch)
        _trip_open(probe, clock)

        clock.advance(30.1)
        assert broker_health.effective_broker_url() == "", "半开试探失败必须重新熔断"
        assert probe.attempts == 3
        assert broker_health.effective_broker_url() == ""
        assert probe.attempts == 3, "重新熔断后又是一整个冷却期，不探活"

        clock.advance(30.1)
        assert broker_health.effective_broker_url() == ""
        assert probe.attempts == 4, "每个冷却期只允许一次半开试探"

    def test_one_answer_per_window_never_splits_by_request(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """同一进程同一窗口内 100 次调用只有一个答案（不按请求随机分流）。

        桩只让第一个窗口探活成功、之后全失败：若实现按请求现探一次，100 次调用
        必然读到 False 并出现两种答案——那正是「A 走 Broker、B 走直连，同时打网关
        顶穿 3 × N」的入口。
        """
        _configure(monkeypatch)
        probe = _stub_probe(monkeypatch, True, False, False)
        clock = _stub_clock(monkeypatch)

        assert {broker_health.effective_broker_url() for _ in range(100)} == {BROKER_URL}
        assert probe.attempts == 1

        # 熔断态同样恒定：冷却窗口内 100 次调用全空，且一次都不探。
        clock.advance(FIRST_TTL_JUMP)  # 第二次探活失败（未达阈值，仍走 Broker）
        assert broker_health.effective_broker_url() == BROKER_URL
        clock.advance(FIRST_TTL_JUMP)  # 第三次探活失败 → 熔断
        assert broker_health.effective_broker_url() == ""
        probes_before = probe.attempts
        assert {broker_health.effective_broker_url() for _ in range(100)} == {""}
        assert probe.attempts == probes_before


class TestCallSitesFallBack:
    def test_three_call_sites_use_direct_url_and_real_rotated_key(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: object
    ) -> None:
        """Broker 熔断时，三个调用点都回落成「直连 base_url + 真实 Key」。

        断言的 ``apiKey`` 是数据库里的真 Key 而不是 broker token：回落路径必须与
        「今天没配 Broker」逐字同一条（``_next_key`` 轮转 / 传入的 api_key），
        这样才不会有第二种回落口径。
        """
        _configure(monkeypatch)
        probe = _stub_probe(monkeypatch, False)
        clock = _stub_clock(monkeypatch)
        _trip_open(probe, clock)
        probes_when_open = probe.attempts

        # 1) gateway_cache：codex / antigravity / claude / cline / opencode / qoder 共用
        target = resolve_gateway_target(_gateway_settings(), "kimi-2.6")
        assert target is not None
        assert target.base_url == UPSTREAM_URL
        assert target.api_key == UPSTREAM_KEY

        # 2) pi 的 models.json
        payload = build_models_json("kimi-2.6", provider=_Provider())
        assert payload is not None
        fachuan = payload["providers"]["fachuan"]
        assert fachuan["baseUrl"] == UPSTREAM_URL
        assert fachuan["apiKey"] == UPSTREAM_KEY

        # 3) dsh 的配置映射
        monkeypatch.setenv(DSH_HOME_ENV, str(tmp_path))
        monkeypatch.setenv("FACHUAN_DSH_AUTO_PROFILE", "0")  # 不跑 `dsh plugin add`（联网装包）
        dsh = build_config(user_id=1, provider=_Provider())
        assert dsh is not None
        assert dsh.base_url == UPSTREAM_URL
        assert dsh.api_key == UPSTREAM_KEY

        assert BROKER_TOKEN not in {target.api_key, fachuan["apiKey"], dsh.api_key}
        assert probe.attempts == probes_when_open, "熔断期间这三个调用点都不许探活"
