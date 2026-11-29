"""网关硬化回归：降级不复用 Key（F1）/ 成功清冷却（F2）/ 尝试限额（F4）/ 总超时（F5）/ 模型归因（F6）。

这些用例守的是**行为**而不是注释：全部走 ``build_gateway_plan`` / ``build_model_and_fallback`` /
``Agent.run`` 的真实入口，只用 ``FunctionModel`` / ``TestModel`` 替掉 HTTP（不连库、不发网络）。
"""

from __future__ import annotations

from typing import Any

import pytest

from apps.agent.backends import pydantic_ai_gateway as gw_mod
from apps.agent.backends.base import BackendError, BackendErrorKind
from apps.agent.backends.gateway_cache import GatewaySettings

pytestmark = [pytest.mark.unit]


class _NoopClient:
    """候选模型对应的 HTTP 客户端替身：只要求 ``close()``（收尾由调用方做）。"""

    async def close(self) -> None:
        return None


def _candidate(model: str, key: str, *, provider: str = "gw", protocol: str = "openai") -> gw_mod.ModelCandidate:
    return gw_mod.ModelCandidate(
        provider_name=provider,
        base_url="http://127.0.0.1:4000/v1",
        api_key=key,
        model=model,
        thinking_wire={},
        thinking_enabled=False,
        supports_thinking=False,
        protocol=protocol,
    )


def _settings(**overrides: Any) -> GatewaySettings:
    base: dict[str, Any] = {
        "name": "firm-gw",
        "base_url": "http://127.0.0.1:4000/v1",
        "api_keys": ("key-1", "key-2"),
        "models": ("kimi-2.6", "glm53"),
        "default_model": "kimi-2.6",
        "fallback_models": (),
        "enable_thinking": False,
    }
    base.update(overrides)
    return GatewaySettings(**base)


class TestFallbackChainDoesNotReplayTheSameKey:
    """F1：``healthy_alts`` 排除已用过的 Key，同一候选列表内 ``(model, key)`` 去重。"""

    def test_alternate_keys_skip_primary_and_duplicate_entries(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(gw_mod, "_cooling_keys", lambda _provider, _keys: set())
        # 同一把 Key 按模型范围写多行时，``LLMProvider.api_keys`` 里会重复出现
        # （``key|model1`` / ``key|model2``）——去重前整条降级链会压成「同一把 Key 重放」。
        settings = _settings(api_keys=("key-1", "key-1", "key-2", "key-2", "key-3"))
        plan = gw_mod.build_gateway_plan(settings, model_hint="kimi-2.6", api_key="key-1")
        assert plan is not None
        assert [(c.model, c.api_key) for c in plan.fallbacks] == [("kimi-2.6", "key-2"), ("kimi-2.6", "key-3")]

    def test_duplicate_fallback_models_do_not_replay_a_paid_candidate(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(gw_mod, "_cooling_keys", lambda _provider, _keys: set())
        settings = _settings(api_keys=("key-1", "key-2"), fallback_models=("glm53", "glm53"))
        plan = gw_mod.build_gateway_plan(settings, model_hint="kimi-2.6", api_key="key-1")
        assert plan is not None
        pairs = [(c.model, c.api_key) for c in plan.fallbacks]
        assert pairs == [("kimi-2.6", "key-2"), ("glm53", "key-2")]
        assert len(set(pairs)) == len(pairs)

    def test_fallback_model_prefers_a_key_the_chain_has_not_used(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(gw_mod, "_cooling_keys", lambda _provider, _keys: set())
        settings = _settings(api_keys=("key-1", "key-2", "key-3", "key-4"), fallback_models=("glm53",))
        plan = gw_mod.build_gateway_plan(settings, model_hint="kimi-2.6", api_key="key-1")
        assert plan is not None
        assert [(c.model, c.api_key) for c in plan.fallbacks] == [
            ("kimi-2.6", "key-2"),
            ("kimi-2.6", "key-3"),
            ("glm53", "key-4"),
        ]


class TestSuccessfulCandidateClearsKeyCooling:
    """F2：候选成功一次即 ``key_health.clear_cooling``（冷却只增不减会让健康 Key 白等 TTL）。"""

    @pytest.mark.asyncio
    async def test_single_candidate_success_clears_its_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from pydantic_ai import Agent
        from pydantic_ai.models.test import TestModel

        from apps.core.llm import key_health as key_health_mod

        cleared: list[tuple[str, str]] = []
        monkeypatch.setattr(key_health_mod, "clear_cooling", lambda provider, key: cleared.append((provider, key)))
        monkeypatch.setattr(
            gw_mod,
            "build_model",
            lambda _candidate, *, http_client: (TestModel(custom_output_text="单候选答复"), _NoopClient()),
        )
        plan = gw_mod.GatewayPlan(primary=_candidate("kimi-2.6", "key-only"), fallbacks=(), provider_name="gw")

        primary_model, fallback_cap, clients = gw_mod.build_model_and_fallback(plan, http_client=None)
        assert fallback_cap is None

        result = await Agent(primary_model).run("ping")
        assert result.output == "单候选答复"
        assert cleared == [("gw", "key-only")]
        for client in clients:
            await client.close()

    @pytest.mark.asyncio
    async def test_broker_mode_never_clears_upstream_key_health(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from pydantic_ai import Agent
        from pydantic_ai.models.test import TestModel

        from apps.core.llm import key_health as key_health_mod

        cleared: list[tuple[str, str]] = []
        monkeypatch.setattr(key_health_mod, "clear_cooling", lambda provider, key: cleared.append((provider, key)))
        monkeypatch.setattr(
            gw_mod,
            "build_model",
            lambda _candidate, *, http_client: (TestModel(custom_output_text="broker 答复"), _NoopClient()),
        )
        plan = gw_mod.GatewayPlan(
            primary=_candidate("kimi-2.6", "broker-local"),
            fallbacks=(),
            provider_name="gw",
            via_broker=True,
        )

        primary_model, _fallback_cap, clients = gw_mod.build_model_and_fallback(plan, http_client=None)
        await Agent(primary_model).run("ping")
        # Broker 令牌不是上游 Key：拿它去清冷却只会把 Broker 自己误清
        assert cleared == []
        for client in clients:
            await client.close()


class TestStepAttemptBudget:
    """F4：fallback/retry 尝试计入单步预算，超过上限直接失败（不再继续重放）。"""

    def test_env_default_and_invalid_values(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(gw_mod.ATTEMPT_LIMIT_ENV, raising=False)
        assert gw_mod.DEFAULT_MAX_STEP_ATTEMPTS == 8
        assert gw_mod.max_step_attempts() == 8

        monkeypatch.setenv(gw_mod.ATTEMPT_LIMIT_ENV, "3")
        assert gw_mod.max_step_attempts() == 3

        for raw in ("abc", "0", "-2"):
            monkeypatch.setenv(gw_mod.ATTEMPT_LIMIT_ENV, raw)
            assert gw_mod.max_step_attempts() == 8

    def test_ledger_blocks_after_limit_and_serving_resets_it(self) -> None:
        candidate = _candidate("kimi-2.6", "key-1")
        ledger = gw_mod.GatewayAttemptLedger(limit=2)

        ledger.begin_attempt(candidate)
        ledger.begin_attempt(candidate)
        assert (ledger.attempts_in_step, ledger.total_attempts) == (2, 2)

        with pytest.raises(BackendError) as exc_info:
            ledger.begin_attempt(candidate)
        assert exc_info.value.kind == BackendErrorKind.UNAVAILABLE
        # 超限那一次在发出去之前就被拦下：既不算尝试，也不算候选的失败
        ledger.note_failure(candidate, exc_info.value)
        assert (ledger.attempts_in_step, ledger.total_attempts, ledger.failed_attempts) == (2, 2, 0)

        # 成功服务 = 这一步结束，下一步重新获得完整预算
        ledger.note_served(candidate)
        assert ledger.attempts_in_step == 0
        ledger.begin_attempt(candidate)
        assert ledger.attempts_in_step == 1

    @pytest.mark.asyncio
    async def test_fallback_chain_stops_at_budget_with_backend_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from pydantic_ai import Agent
        from pydantic_ai.exceptions import ModelHTTPError
        from pydantic_ai.models.function import FunctionModel

        monkeypatch.setenv(gw_mod.ATTEMPT_LIMIT_ENV, "2")

        def _raise_429(_messages: Any, _info: Any) -> Any:
            raise ModelHTTPError(status_code=429, model_name="m")

        monkeypatch.setattr(
            gw_mod,
            "build_model",
            lambda _candidate, *, http_client: (FunctionModel(_raise_429), _NoopClient()),
        )
        plan = gw_mod.GatewayPlan(
            primary=_candidate("kimi-2.6", "key-primary"),
            fallbacks=(_candidate("kimi-2.6", "key-second"), _candidate("glm53", "key-third")),
            provider_name="gw",
        )
        assert plan.ledger.limit == 2

        primary_model, fallback_cap, clients = gw_mod.build_model_and_fallback(plan, http_client=None)
        with pytest.raises(BackendError) as exc_info:
            await Agent(primary_model, capabilities=[fallback_cap]).run("ping")

        assert exc_info.value.kind == BackendErrorKind.UNAVAILABLE
        # 只发出了 limit 次请求：第三次在网关层被拦下，没有变成上游计费调用
        assert plan.ledger.total_attempts == 2
        assert plan.ledger.failed_attempts == 2
        # 预算耗尽不是「值得换候选」的故障：谓词必须说 False，否则会继续重放
        assert gw_mod.should_fallback_error(exc_info.value) is False
        for client in clients:
            await client.close()


class TestUpstreamTotalTimeout:
    """F5：单次上游请求带总超时（默认 300s，env 可配），超时映射成可降级的超时异常。"""

    def test_openai_settings_carry_request_timeout(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import httpx2

        monkeypatch.delenv(gw_mod.UPSTREAM_TIMEOUT_ENV, raising=False)
        http = httpx2.AsyncClient(trust_env=False)
        model, _client = gw_mod.build_openai_model(_candidate("kimi-2.6", "key-1"), http_client=http)
        assert model.settings is not None
        assert model.settings.get("request_timeout") == gw_mod.DEFAULT_LLM_TIMEOUT_SECONDS == 300.0

        monkeypatch.setenv(gw_mod.UPSTREAM_TIMEOUT_ENV, "45")
        tuned, _client2 = gw_mod.build_openai_model(_candidate("kimi-2.6", "key-1"), http_client=http)
        assert tuned.settings is not None
        assert tuned.settings.get("request_timeout") == 45.0

    def test_anthropic_settings_carry_request_timeout(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import httpx2

        monkeypatch.setenv(gw_mod.UPSTREAM_TIMEOUT_ENV, "90")
        http = httpx2.AsyncClient(trust_env=False)
        model, _client = gw_mod.build_anthropic_model(
            _candidate("kimi-2.6(Anthropic)", "key-1", protocol="anthropic"), http_client=http
        )
        assert model.settings is not None
        assert model.settings.get("request_timeout") == 90.0

    def test_invalid_env_falls_back_to_default_and_plan_follows_the_same_knob(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for raw in ("oops", "0", "-5"):
            monkeypatch.setenv(gw_mod.UPSTREAM_TIMEOUT_ENV, raw)
            assert gw_mod.upstream_timeout_seconds() == gw_mod.DEFAULT_LLM_TIMEOUT_SECONDS

        monkeypatch.setattr(gw_mod, "_cooling_keys", lambda _provider, _keys: set())
        monkeypatch.setenv(gw_mod.UPSTREAM_TIMEOUT_ENV, "120")
        plan = gw_mod.build_gateway_plan(_settings(), model_hint="kimi-2.6", api_key="key-1")
        assert plan is not None
        # 同一个 env 同时喂 httpx 分段超时（plan.timeout_seconds）与 pydantic-ai 总超时
        assert plan.timeout_seconds == 120.0

    def test_total_timeout_maps_to_a_fallbackable_timeout_error(self) -> None:
        from pydantic_ai.exceptions import ModelRequestTimeout

        # ``request_timeout`` 由 pydantic-ai 在整条请求外面卡 deadline，超时抛
        # ``ModelRequestTimeout``——降级谓词必须认它，否则「慢上游」等于没实现降级。
        assert gw_mod.should_fallback_error(ModelRequestTimeout("kimi-2.6", 300.0)) is True


class TestServedCandidateAttribution:
    """F6：降级后上报的模型名/成本归因是被真正调用的那个候选，而不是主模型。"""

    @pytest.mark.asyncio
    async def test_reported_model_switches_to_the_candidate_that_served(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from pydantic_ai import Agent
        from pydantic_ai.exceptions import ModelHTTPError
        from pydantic_ai.messages import ModelResponse, TextPart
        from pydantic_ai.models.function import FunctionModel

        from apps.core.llm import key_health as key_health_mod

        monkeypatch.setattr(key_health_mod, "clear_cooling", lambda _provider, _key: None)
        monkeypatch.setattr(gw_mod, "_record_failure", lambda _provider, _key, _status: None)

        def _raise_429(_messages: Any, _info: Any) -> Any:
            raise ModelHTTPError(status_code=429, model_name="m-primary")

        def _answer(_messages: Any, _info: Any) -> ModelResponse:
            return ModelResponse(parts=[TextPart(content="备用模型答复")])

        main = "key-primary"

        def _fake_build_model(candidate: gw_mod.ModelCandidate, *, http_client: Any) -> tuple[Any, Any]:
            del http_client
            # 只有主候选 429；备 Key 一律正常答复（脱离关键字赋值形态，免得被 secret 扫描误报）
            function = _raise_429 if candidate.api_key == main else _answer
            return FunctionModel(function), _NoopClient()

        monkeypatch.setattr(gw_mod, "build_model", _fake_build_model)
        plan = gw_mod.GatewayPlan(
            primary=_candidate("kimi-2.6", "key-primary"),
            fallbacks=(_candidate("glm53", "key-second"),),
            provider_name="gw",
        )
        # 还没有候选真正服务过 → 归因仍是主模型
        assert plan.reported_model() == "kimi-2.6"

        primary_model, fallback_cap, clients = gw_mod.build_model_and_fallback(plan, http_client=None)
        result = await Agent(primary_model, capabilities=[fallback_cap]).run("ping")

        assert result.output == "备用模型答复"
        assert plan.ledger.served is plan.fallbacks[0]
        assert plan.reported_model() == "glm53"
        for client in clients:
            await client.close()

    def test_reported_model_equals_primary_until_a_candidate_serves(self) -> None:
        plan = gw_mod.GatewayPlan(
            primary=_candidate("kimi-2.6", "key-primary"),
            fallbacks=(_candidate("glm53", "key-second"), _candidate("kimi-k2", "key-third")),
            provider_name="gw",
        )
        # 未降级：严格等于主模型（配置语义，不随运行期漂移）
        assert plan.reported_model() == plan.primary.model == "kimi-2.6"
        assert plan.ledger.served is None

        # 降级：等于真正被调用的那个候选，而不是主模型
        plan.ledger.note_served(plan.fallbacks[0])
        assert plan.reported_model() == plan.fallbacks[0].model == "glm53"
        assert plan.reported_model() != plan.primary.model

        # 再降一级：跟随最后一次真正服务的候选
        plan.ledger.note_served(plan.fallbacks[1])
        assert plan.reported_model() == plan.fallbacks[1].model == "kimi-k2"

    def test_every_candidate_is_wrapped_with_the_run_ledger(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from pydantic_ai.models.test import TestModel

        monkeypatch.setattr(
            gw_mod,
            "build_model",
            lambda _candidate, *, http_client: (TestModel(custom_output_text="x"), _NoopClient()),
        )
        plan = gw_mod.GatewayPlan(
            primary=_candidate("kimi-2.6", "key-primary"),
            fallbacks=(_candidate("kimi-2.6", "key-second"), _candidate("glm53", "key-third")),
            provider_name="gw",
        )
        primary_model, fallback_cap, _clients = gw_mod.build_model_and_fallback(plan, http_client=None)

        assert gw_mod._candidate_of(primary_model) is plan.primary
        assert fallback_cap is not None
        assert [gw_mod._candidate_of(model) for model in fallback_cap.models] == [*plan.fallbacks]
        # 主候选与降级候选共享**同一个**账本，否则「单步尝试次数」会被拆成几份，等于没上限
        wrapped = [primary_model, *fallback_cap.models]
        assert {id(model.ledger) for model in wrapped} == {id(plan.ledger)}
