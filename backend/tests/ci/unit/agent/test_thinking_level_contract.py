"""每轮思考档位契约（``thinking_level``）—— 归一化 / 后端落地 / 后端清单。

验四件事：

1. ``AgentSpecIn`` 与 ``normalize_agents`` 认 ``thinking_level``（空串归一 None，
   老形态仍不带档位）；
2. pi 的 ``settings.json`` 在显式档位下写 ``modelThinkingLevels``（``high`` /
   ``off``），不传时保持旧的平台默认（``max``）；
3. pydantic-ai 的 ``apply_thinking_level`` 按候选能力/平台开关改写
   ``thinking_wire`` 与 ``thinking_enabled``；
4. ``/agent/backends`` 的每条选项都带 ``thinking_levels``（含 ``off`` 与 ``max``）。
"""

from __future__ import annotations

import json
from typing import Any

from apps.agent.api import session_api
from apps.agent.backends import pydantic_ai_backend
from apps.agent.backends import pydantic_ai_gateway as gw_mod
from apps.agent.pi import model_config, shared_mcp
from apps.agent.schemas import MessageIn
from apps.agent.services.chat import multi
from apps.core.llm.gateway_profile import selectable_efforts


def _provider(**overrides: Any) -> Any:
    """构造一个足以渲染 settings.json 的 provider 桩（与 test_model_config 同形）。"""

    class _P:
        name = "测试平台"
        base_url = "http://gw.example/v1"
        api_keys = "sk-test"  # pragma: allowlist secret
        default_model = "kimi-2.6"
        extra_models = ""
        vision_model = ""
        enable_thinking = True

    p = _P()
    for key, value in overrides.items():
        setattr(p, key, value)
    return p


# ── 1. 请求契约归一化 ────────────────────────────────────────


class TestAgentSpecThinkingLevel:
    """``thinking_level`` 从请求体一路落到 ``AgentSpec``（空串归一 None）。"""

    def test_mapping_carries_thinking_level(self) -> None:
        specs = multi.normalize_agents([{"kind": "pi", "model": "m", "thinking_level": "high"}])
        assert specs == [multi.AgentSpec(kind="pi", model="m", thinking_level="high")]

    def test_schema_instance_carries_thinking_level(self) -> None:
        payload = MessageIn.model_validate(
            {"message": "q", "agents": [{"kind": "pi", "model": "m", "thinking_level": "high"}]}
        )
        assert multi.normalize_agents(payload.agents) == [
            multi.AgentSpec(kind="pi", model="m", thinking_level="high")
        ]

    def test_blank_thinking_level_normalizes_to_none(self) -> None:
        specs = multi.normalize_agents([{"kind": "pi", "model": "m", "thinking_level": "   "}])
        assert specs == [multi.AgentSpec(kind="pi", model="m", thinking_level=None)]

    def test_legacy_shapes_keep_none(self) -> None:
        """老前端 ``["pi"]`` 与不传档位的 ``AgentSpec``：默认档位仍是 None。"""
        assert multi.normalize_agents(["pi"]) == [multi.AgentSpec(kind="pi", thinking_level=None)]
        assert multi.normalize_agents([multi.AgentSpec(kind="pi", model="m")]) == [
            multi.AgentSpec(kind="pi", model="m", thinking_level=None)
        ]


# ── 2. pi settings.json ─────────────────────────────────────


class TestPiSettingsThinkingLevel:
    """显式档位覆盖平台默认；不传时旧逻辑（``max``）不变。"""

    def test_explicit_high_overrides_default(self, monkeypatch: Any, tmp_path: Any) -> None:
        monkeypatch.setattr(model_config, "_load_provider", lambda hint="": _provider())
        path = shared_mcp._write_settings_json(tmp_path, model_hint="kimi-2.6", thinking_level="high")
        assert path is not None
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["modelThinkingLevels"] == {"fachuan/kimi-2.6": "high"}

    def test_explicit_off_turns_thinking_off(self, monkeypatch: Any, tmp_path: Any) -> None:
        monkeypatch.setattr(model_config, "_load_provider", lambda hint="": _provider())
        path = shared_mcp._write_settings_json(tmp_path, model_hint="kimi-2.6", thinking_level="off")
        assert path is not None
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["modelThinkingLevels"] == {"fachuan/kimi-2.6": "off"}

    def test_absent_level_keeps_platform_default(self, monkeypatch: Any, tmp_path: Any) -> None:
        monkeypatch.setattr(model_config, "_load_provider", lambda hint="": _provider())
        path = shared_mcp._write_settings_json(tmp_path, model_hint="kimi-2.6")
        assert path is not None
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["modelThinkingLevels"] == {"fachuan/kimi-2.6": "max"}

    def test_platform_switch_off_forces_off(self, monkeypatch: Any, tmp_path: Any) -> None:
        """平台总开关关着时，显式档位也不能把思考打开。"""
        monkeypatch.setattr(model_config, "_load_provider", lambda hint="": _provider(enable_thinking=False))
        path = shared_mcp._write_settings_json(tmp_path, model_hint="kimi-2.6", thinking_level="high")
        assert path is not None
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["modelThinkingLevels"] == {"fachuan/kimi-2.6": "off"}

    def test_unsupported_model_writes_no_level(self, monkeypatch: Any, tmp_path: Any) -> None:
        monkeypatch.setattr(model_config, "_load_provider", lambda hint="": _provider(default_model="glm53"))
        path = shared_mcp._write_settings_json(tmp_path, model_hint="glm53", thinking_level="high")
        assert path is not None
        data = json.loads(path.read_text(encoding="utf-8"))
        assert "modelThinkingLevels" not in data


# ── 3. pydantic-ai 候选改写 ─────────────────────────────────


def _candidate(
    *,
    model: str = "kimi-2.6",
    thinking_wire: dict[str, Any] | None = None,
    thinking_enabled: bool = True,
    supports_thinking: bool = True,
) -> Any:
    wire = (
        dict(thinking_wire)
        if thinking_wire is not None
        else {"chat_template_kwargs": {"thinking": True}, "reasoning_effort": "max"}
    )
    return gw_mod.ModelCandidate(
        provider_name="gw",
        base_url="http://gw.example/v1",
        api_key="sk-1",  # pragma: allowlist secret
        model=model,
        thinking_wire=wire,
        thinking_enabled=thinking_enabled,
        supports_thinking=supports_thinking,
    )


def _plan() -> Any:
    primary = _candidate()
    unsupported = _candidate(
        model="glm53", thinking_wire={}, thinking_enabled=False, supports_thinking=False
    )
    fallback = _candidate()
    return gw_mod.GatewayPlan(primary=primary, fallbacks=(unsupported, fallback), provider_name="gw")


class TestPydanticAiApplyThinkingLevel:
    """``apply_thinking_level`` 对主候选与降级候选逐项生效（纯函数，不改原 plan）。"""

    def test_high_sets_reasoning_effort(self) -> None:
        plan = _plan()
        updated = pydantic_ai_backend.apply_thinking_level(plan, "high")
        assert updated.primary.thinking_enabled is True
        assert updated.primary.thinking_wire == {
            "chat_template_kwargs": {"thinking": True},
            "reasoning_effort": "high",
        }
        assert updated.fallbacks[1].thinking_wire["reasoning_effort"] == "high"
        # 不支持思考的候选原样（不注入任何思考字段）
        assert updated.fallbacks[0] == plan.fallbacks[0]
        # 原计划不被就地修改（frozen dataclass + replace）
        assert plan.primary.thinking_wire["reasoning_effort"] == "max"

    def test_off_disables_thinking(self) -> None:
        plan = _plan()
        updated = pydantic_ai_backend.apply_thinking_level(plan, "off")
        assert updated.primary.thinking_enabled is False
        assert updated.primary.thinking_wire == {"chat_template_kwargs": {"thinking": False}}
        assert updated.fallbacks[0] == plan.fallbacks[0]
        assert updated.fallbacks[1].thinking_enabled is False
        assert updated.fallbacks[1].thinking_wire == {"chat_template_kwargs": {"thinking": False}}

    def test_none_or_blank_returns_same_plan(self) -> None:
        plan = _plan()
        assert pydantic_ai_backend.apply_thinking_level(plan, None) is plan
        assert pydantic_ai_backend.apply_thinking_level(plan, "  ") is plan

    def test_platform_switch_off_stays_off(self) -> None:
        """平台总开关关着的候选：显式档位不能把它重新打开。"""
        off_primary = _candidate(
            thinking_wire={"chat_template_kwargs": {"thinking": False}}, thinking_enabled=False
        )
        plan = gw_mod.GatewayPlan(primary=off_primary, fallbacks=(), provider_name="gw")
        updated = pydantic_ai_backend.apply_thinking_level(plan, "high")
        assert updated.primary == off_primary
        assert updated.primary.thinking_enabled is False


# ── 4. /agent/backends 清单 ─────────────────────────────────


class TestBackendOptionThinkingLevels:
    def test_backend_option_exposes_selectable_efforts(self) -> None:
        option = session_api._backend_option("pi", {}, available=True, reason="")
        assert option.thinking_levels == list(selectable_efforts())
        assert "off" in option.thinking_levels
        assert "max" in option.thinking_levels
