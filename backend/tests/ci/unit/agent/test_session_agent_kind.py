"""会话的 agent 后端选择（AgentSession.agent_kind）。

引入这个字段的目的是「同一律师可以在不同会话里用不同 agent」。三个验收点：

1. **默认 = 产品默认**：不传 agent_kind 时落到 `default_agent_kind()`（当前内置默认是
   `qoder`，`pi` 是**最后兜底**：只有当想要的 kind 没注册时才回退）。
   2026-11-28 修正：这里原先断言写死 `pi`，而 `BUILTIN_DEFAULT_KIND` 早已改成 `qoder`
   —— 于是「本机装了 qoder SDK」的机器上这条必红、CI 上却绿，属于最坏的一类测试
   （只在别人的机器上失败）。现在断言的是**同一个函数**，并单独验兜底链路。
2. **未注册的 kind 被拒绝**而不是静默回退到 pi。用户以为换了后端而实际没换，
   比直接报错难发现得多（会先归因于「新模型效果不行」）。
3. **契约双向可见**：SessionOut 回报 agent_kind，SessionIn 允许指定。
"""

from __future__ import annotations

import pytest

from apps.agent.backends import available_kinds, registry
from apps.agent.models import AgentSession
from apps.agent.schemas import SessionIn, SessionOut
from apps.agent.services.session_service import create_session

TEST_PASSWORD = "x-test-12345678"  # pragma: allowlist secret


class TestModelDefault:
    def test_model_field_defaults_to_pi(self) -> None:
        field = AgentSession._meta.get_field("agent_kind")
        assert field.default == "pi"
        assert field.db_index is True  # 会话列表要按它筛选/展示

    def test_model_field_allows_blank_for_legacy_rows(self) -> None:
        # 历史行在迁移时被填成 pi，但允许 blank 让「未注水」的读取路径安全
        field = AgentSession._meta.get_field("agent_kind")
        assert field.blank is True


class TestCreateSession:
    @pytest.mark.asyncio
    @pytest.mark.django_db(transaction=True)
    async def test_default_follows_default_agent_kind(self) -> None:
        """不传 kind → 落 `default_agent_kind()`（不是写死的 `pi`）。"""
        from apps.agent.backends.defaults import default_agent_kind

        session = await create_session(title="t", user_id=None)
        assert session.agent_kind == default_agent_kind()

    @pytest.mark.asyncio
    @pytest.mark.django_db(transaction=True)
    async def test_unregistered_default_falls_back_to_pi(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """想要的默认没注册 → 回退 `pi`（「qoder 没装就自动用 pi」那条运营承诺）。"""
        from apps.agent.backends import defaults

        monkeypatch.setattr(defaults, "BUILTIN_DEFAULT_KIND", "not-installed-kind")
        session = await create_session(title="t", user_id=None)
        assert session.agent_kind == "pi"

    @pytest.mark.asyncio
    @pytest.mark.django_db(transaction=True)
    async def test_empty_string_falls_back_to_default(self) -> None:
        """旧调用方（任务式 / 子任务 / 测试）传空串 → 与不传等价，走产品默认。"""
        from apps.agent.backends.defaults import default_agent_kind

        session = await create_session(title="t", user_id=None, agent_kind="")
        assert session.agent_kind == default_agent_kind()

    @pytest.mark.asyncio
    @pytest.mark.django_db(transaction=True)
    async def test_explicit_kind_persisted(self) -> None:
        session = await create_session(title="t", user_id=None, agent_kind="pi")
        refreshed = await AgentSession.objects.aget(pk=session.pk)
        assert refreshed.agent_kind == "pi"


class TestSchemas:
    def test_session_out_exposes_agent_kind(self) -> None:
        # 前端要知道每条会话用的是哪个 agent（列表里显示标识）
        assert "agent_kind" in SessionOut.model_fields

    def test_session_in_accepts_agent_kind(self) -> None:
        # 与 llm_model 相反：agent 是用户的选择，必须可由客户端指定
        payload = SessionIn(agent_kind="pi")
        assert payload.agent_kind == "pi"

    def test_session_in_defaults_to_pi(self) -> None:
        assert SessionIn().agent_kind == "pi"


class TestRegistryContract:
    def test_available_kinds_returns_list(self) -> None:
        assert isinstance(available_kinds(), list)

    def test_unknown_kind_lookup_raises(self) -> None:
        # 创建接口靠这个判断是否放行；未注册必须报错而非静默回退
        with pytest.raises(LookupError):
            registry.get("__definitely_not_registered__")
