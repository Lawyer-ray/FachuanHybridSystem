"""``OpenCodeBackend`` —— 第六个 agent 后端的接缝、事件翻译、审批闸门与故障注入。

全部离线（不打真网关、不连共享 MCP、不起 opencode 子进程）：

1. **身份与能力声明**：``kind == "opencode"``，六项能力如实；``approval`` 与
   :data:`APPROVAL_ENV` 同源（声明错了前端会渲染出不存在的控件，或者反过来
   有闸门却不敢显示）。
2. **结构化满足协议**：``isinstance(OpenCodeBackend(), AgentBackend)``。
3. **事件翻译**：``agent_message_chunk`` / ``agent_thought_chunk`` → ``delta`` /
   ``thinking``；``tool_call`` 只在首次出现时发；``tool_call_update`` 只在
   ``completed`` / ``failed`` / ``cancelled`` 时补 ``tool_result``（``cancelled`` 漏了
   就是前端工具行永远转圈），``paused`` 只记 debug；被审批拒掉的不重复发。
4. **工具名归一化**：``fachuan_delete_case`` → ``mcp__fachuan__delete_case``。
   这条不做，四级审批会把写类工具判成低风险（静默失效家族）。
5. **审批闸门**：认不出名字 / 内置工具 / ``BLOCKED_TOOL_NAMES`` 一律 fail-closed
   （审批开关关掉也照样拦）；HIGH 走 ``request_approval``；拒绝要**自己补一条**
   ``is_error`` 的 ``tool_result``。
6. **配置生成**：``agent.tools`` 把 14 个内置工具全关、``permission`` 为 ``ask``、
   provider 段全部来自入参（不写死模型名）。
7. **故障注入**：二进制不存在 → ``UNAVAILABLE``；JSON-RPC error → 鉴权/限流/超窗
   三类分类正确；``-32022``（协议版本不兼容）→ ``UNAVAILABLE`` 而不是 ``UNKNOWN``。
8. **用户中止不是错误**：``_pump`` 被取消时发 ``session/cancel`` 并把
   ``CancelledError`` 原样上抛（包成 ``BackendError`` 会让成功率统计失真）。
9. **收尾事实**：``result_for`` 能取到模型名（``AgentRun.model`` 靠它回写）与
   ``stop_reason``，并且有界（不会无限增长）；非 ``end_turn`` 时留 warning 但
   **不改** ``done`` 的 ``finish_reason``。
10. **幂等键位**：``idempotency_key`` 在 v1 下**不进** ``params``（v1 server 对未知
    参数的态度未验证），v2 才真的发；键值形如 ``{run_id}:prompt``。
11. **stderr 只进日志**：环形缓冲收尾行，**绝不**拼进 ``BackendError.message``
    （里面有工具入参与路径）。
"""

from __future__ import annotations

import asyncio
import json
import logging
from types import SimpleNamespace
from typing import Any

import pytest

from apps.agent.backends import opencode_backend as mod
from apps.agent.backends import registry
from apps.agent.backends.base import AgentBackend, BackendError, BackendErrorKind, RunContext

pytestmark = pytest.mark.usefixtures("_no_env_leak")


@pytest.fixture()
def _no_env_leak(monkeypatch: pytest.MonkeyPatch) -> None:
    """默认把审批开关置回「开」，避免跑测试的机器上设了 0 导致用例时好时坏。"""
    monkeypatch.delenv(mod.APPROVAL_ENV, raising=False)


def _ctx(**kw: Any) -> RunContext:
    """造一个最小 RunContext（后端只读 session_id / user_id / prompt / user_token）。"""
    base: dict[str, Any] = {
        "run_id": "run-test-1",
        "session": SimpleNamespace(session_id="sess-test-1"),
        "user_id": 1,
        "prompt": "hello",
        "user_token": "tok",
        "model": None,
        "tool_selection": None,
    }
    base.update(kw)
    return RunContext(**base)


class TestIdentityAndCapabilities:
    """身份与能力声明。"""

    def test_kind_is_stable(self) -> None:
        """``kind`` 会进事件流、进 AgentRun 归因，改名等于历史数据对不上。"""
        assert mod.OpenCodeBackend().kind == "opencode"

    def test_capabilities_are_facts(self) -> None:
        caps = mod.backend_capabilities()
        assert caps.streaming is True
        assert caps.tool_calls is True
        assert caps.compaction is True  # 会话历史归 opencode 自己管
        assert caps.steer is False  # ACP 只有 session/cancel
        assert caps.concurrent_in_session is True

    def test_approval_capability_follows_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """开关关了就不能再声明「有闸门」——两处各写一份必然说谎。"""
        monkeypatch.setenv(mod.APPROVAL_ENV, "0")
        assert mod.approval_enabled() is False
        assert mod.backend_capabilities().approval is False
        monkeypatch.setenv(mod.APPROVAL_ENV, "1")
        assert mod.backend_capabilities().approval is True

    def test_satisfies_protocol(self) -> None:
        assert isinstance(mod.OpenCodeBackend(), AgentBackend)


class TestToolNameNormalization:
    """工具名归一化：opencode 用 ``fachuan_x``，审批口径要求 ``mcp__fachuan__x``。"""

    def test_mcp_tool(self) -> None:
        assert mod.normalize_tool_name("fachuan_delete_case") == ("delete_case", "mcp__fachuan__delete_case")

    def test_unknown_title_is_rejected(self) -> None:
        """bash 的 title 是命令原文（"echo hi"），认不出工具名时必须返回空 → fail-closed。"""
        assert mod.normalize_tool_name("echo hello-probe") == ("", "")

    def test_builtin_tool_keeps_short_name(self) -> None:
        assert mod.normalize_tool_name("bash") == ("bash", "bash")

    def test_other_server_prefix(self) -> None:
        short, full = mod.normalize_tool_name("other__some_tool")
        assert short == "some_tool"
        assert full == "other__some_tool"


class TestTranslate:
    """事件翻译（纯函数级：构造 ACP 通知，断言产出帧）。"""

    def setup_method(self) -> None:
        self.backend = mod.OpenCodeBackend()
        self.state = mod._RunState()

    @staticmethod
    def _update(**kw: Any) -> dict[str, Any]:
        return {"params": {"update": kw}}

    def test_text_chunk_to_delta(self) -> None:
        frames = self.backend._translate(self._update(sessionUpdate="agent_message_chunk", content={"text": "你好"}), self.state)
        assert frames == [{"type": "delta", "content": "你好"}]

    def test_thought_chunk_to_thinking(self) -> None:
        frames = self.backend._translate(self._update(sessionUpdate="agent_thought_chunk", content={"text": "想"}), self.state)
        assert frames == [{"type": "thinking", "content": "想"}]

    def test_empty_text_produces_nothing(self) -> None:
        assert self.backend._translate(self._update(sessionUpdate="agent_message_chunk", content={}), self.state) == []

    def test_tool_call_only_once(self) -> None:
        update = {"sessionUpdate": "tool_call", "toolCallId": "c1", "title": "fachuan_asean_law_search", "rawInput": {"keyword": "投资"}}
        first = self.backend._translate(self._update(**update), self.state)
        assert first[0]["type"] == "tool_call"
        assert first[0]["name"] == "asean_law_search"
        assert "投资" in (first[0]["arguments"] or "")
        # 同 id 再来一次不重复发
        assert self.backend._translate(self._update(**update), self.state) == []

    def test_tool_call_update_completed_to_result(self) -> None:
        self.backend._translate(self._update(**{"sessionUpdate": "tool_call", "toolCallId": "c2", "title": "fachuan_x"}), self.state)
        frames = self.backend._translate(
            self._update(
                sessionUpdate="tool_call_update",
                toolCallId="c2",
                status="completed",
                content=[{"type": "content", "content": {"type": "text", "text": "ok"}}],
            ),
            self.state,
        )
        assert frames == [{"type": "tool_result", "tool_call_id": "c2", "name": "x", "result": "ok", "is_error": False}]

    def test_in_progress_update_produces_nothing(self) -> None:
        assert self.backend._translate(self._update(sessionUpdate="tool_call_update", toolCallId="c3", status="in_progress"), self.state) == []

    def test_denied_tool_result_not_duplicated(self) -> None:
        """审批已拒：拒绝文案发过了，opencode 的 failed update 不再补一条。"""
        self.state.denied.add("c4")
        frames = self.backend._translate(self._update(sessionUpdate="tool_call_update", toolCallId="c4", status="failed"), self.state)
        assert frames == []

    def test_unknown_update_ignored(self) -> None:
        assert self.backend._translate(self._update(sessionUpdate="available_commands_update"), self.state) == []

    def test_tool_call_update_cancelled_to_result(self) -> None:
        """``cancelled`` 被静默丢掉 = 前端那张工具卡永远转圈，律师看不出是被取消了。"""
        self.backend._translate(
            self._update(**{"sessionUpdate": "tool_call", "toolCallId": "c5", "title": "fachuan_x"}),
            self.state,
        )
        frames = self.backend._translate(
            self._update(sessionUpdate="tool_call_update", toolCallId="c5", status="cancelled"),
            self.state,
        )
        assert frames == [
            {
                "type": "tool_result",
                "tool_call_id": "c5",
                "name": "x",
                "result": mod.TOOL_CANCELLED_MESSAGE,
                "is_error": True,
            }
        ]

    def test_paused_update_emits_status_frame_not_result(self, caplog: pytest.LogCaptureFixture) -> None:
        """``paused`` **不是终态**：不许发 ``tool_result``（工具行会提前结账），
        但必须发一条带 ``status="paused"`` 的 ``tool_call`` 续帧——否则「暂停等外部
        资源」与「卡死」在界面上长得一模一样（`v27.31.9` 起 wire 上有这个一等字段，
        原号 `v27.32.2`，已归并）。"""
        with caplog.at_level(logging.DEBUG, logger=mod.logger.name):
            frames = self.backend._translate(
                self._update(sessionUpdate="tool_call_update", toolCallId="c6", status="paused"),
                self.state,
            )
        assert [f["type"] for f in frames] == ["tool_call"]
        assert frames[0]["tool_call_id"] == "c6"
        assert frames[0]["status"] == "paused"
        # 关键：**没有** tool_result —— 提前结账会让后续真实结果被前端幂等吞掉
        assert all(f["type"] != "tool_result" for f in frames)
        assert any("暂停" in rec.getMessage() for rec in caplog.records)


class TestUsage:
    """用量帧。"""

    def test_records_and_frames(self) -> None:
        state = mod._RunState()
        mod.OpenCodeBackend._record_usage(state, {"inputTokens": 80810, "outputTokens": 12, "cachedReadTokens": 3712})
        frame = mod.OpenCodeBackend._usage_frame(state)
        assert frame == {
            "type": "usage",
            "input_tokens": 80810,
            "output_tokens": 12,
            "cache_read_tokens": 3712,
            "cache_write_tokens": 0,
        }

    def test_zero_usage_is_not_reported(self) -> None:
        """全 0 时宁可不报，也不要报一个假的 0（成本账会被当成真实值）。"""
        assert mod.OpenCodeBackend._usage_frame(mod._RunState()) is None


class TestConfig:
    """写进 ``opencode.json`` 的配置。"""

    def test_provider_comes_from_arguments(self) -> None:
        cfg = mod.build_provider_config(base_url="http://gw/v1", api_key="k", model="kimi-2.6", models=["glm53"])
        provider = cfg["provider"][mod.SERVER_NAME]
        assert provider["options"] == {"baseURL": "http://gw/v1", "apiKey": "k"}
        assert cfg["model"] == f"{mod.SERVER_NAME}/kimi-2.6"
        assert "glm53" in provider["models"]

    def test_agent_disables_all_builtin_tools(self) -> None:
        payload = mod.OpenCodeBackend()._config_payload({"base_url": "u", "api_key": "k", "model": "m", "models": []}, _ctx())
        agent = payload["agent"][mod.FACHUAN_AGENT]
        assert agent["mode"] == "primary"
        assert set(agent["tools"]) == set(mod.BUILTIN_TOOLS)
        assert all(value is False for value in agent["tools"].values())

    def test_permission_is_ask_when_approval_on(self) -> None:
        payload = mod.OpenCodeBackend()._config_payload({"base_url": "u", "api_key": "k", "model": "m", "models": []}, _ctx())
        assert payload["permission"] == {"*": "ask"}

    def test_permission_stays_ask_when_approval_off(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """审批关闭时也不能把 permission 改成 allow：结构性护栏只在 _decide 里生效。"""
        monkeypatch.setenv(mod.APPROVAL_ENV, "0")
        payload = mod.OpenCodeBackend()._config_payload({"base_url": "u", "api_key": "k", "model": "m", "models": []}, _ctx())
        assert payload["permission"] == {"*": "ask"}

    def test_env_strips_proxy(self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        """内网网关 + Clash = 「502 无 body」，代理必须在子进程环境里被剔掉。"""
        monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
        monkeypatch.setenv("ALL_PROXY", "socks5://127.0.0.1:7890")
        env = mod.build_env(tmp_path)
        lowered = {k.lower() for k in env}
        assert "https_proxy" not in lowered
        assert "all_proxy" not in lowered
        assert env["NO_PROXY"] == "*"
        assert env["XDG_CONFIG_HOME"].startswith(str(tmp_path))
        assert env["XDG_DATA_HOME"].startswith(str(tmp_path))


class TestMcpServers:
    """共享 MCP 的挂载参数。"""

    def test_carries_token_session_and_tier(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # 同 cline：``_mcp_servers`` 会对 127.0.0.1:8011 做真 TCP 探测。CI 上没有常驻 MCP，
        # 不把 ``port_open``/``shared_enabled`` 钉死就会在 CI 拿到空列表
        # （本地开发机有 MCP → 一直绿，于是这条红只在 CI 出现）。
        monkeypatch.setattr(mod, "port_open", lambda *_a, **_k: True)
        monkeypatch.setattr(mod, "shared_enabled", lambda: True)
        servers = mod.OpenCodeBackend()._mcp_servers(_ctx(), "sess-9")
        assert len(servers) == 1
        server = servers[0]
        assert server["type"] == "http"
        assert server["name"] == mod.SERVER_NAME
        headers = {h["name"]: h["value"] for h in server["headers"]}
        assert headers["Authorization"] == "Bearer tok"
        assert headers[mod.SESSION_HEADER] == "sess-9"
        assert headers[mod.TOOL_TIER_HEADER] in {mod.TIER_FULL, mod.TIER_LITE}

    def test_no_token_means_no_tool_face(self) -> None:
        """没有律师凭证就不挂工具面：宁可「能对话但没工具」，也不能退回服务账号。"""
        assert mod.OpenCodeBackend()._mcp_servers(_ctx(user_token=""), "sess-9") == []


class TestDecide:
    """审批决策（``session/request_permission`` → once / reject）。"""

    def setup_method(self) -> None:
        self.backend = mod.OpenCodeBackend()
        self.state = mod._RunState()
        self.ctx = _ctx()

    @staticmethod
    def _params(title: str, call_id: str = "c1") -> dict[str, Any]:
        return {"toolCall": {"toolCallId": call_id, "title": title}}

    def test_unknown_name_fails_closed(self) -> None:
        outcome = asyncio.run(self.backend._decide(self.ctx, self.state, self._params("echo hi")))
        assert outcome == mod._reject_outcome()
        assert "c1" in self.state.denied

    def test_builtin_tool_rejected(self) -> None:
        outcome = asyncio.run(self.backend._decide(self.ctx, self.state, self._params("bash")))
        assert outcome == mod._reject_outcome()

    def test_low_risk_allowed_without_asking(self, monkeypatch: pytest.MonkeyPatch) -> None:
        called: list[str] = []

        async def _boom(**kw: Any) -> Any:
            called.append(kw.get("tool_name", ""))
            raise AssertionError("低风险不该找律师确认")

        monkeypatch.setattr("apps.agent.services.approval.request_approval", _boom)
        outcome = asyncio.run(self.backend._decide(self.ctx, self.state, self._params("fachuan_asean_law_countries")))
        assert outcome == mod._allow_outcome()
        assert called == []

    def test_high_risk_approved(self, monkeypatch: pytest.MonkeyPatch) -> None:
        asked: list[str] = []

        async def _approve(**kw: Any) -> tuple[bool, str, str]:
            asked.append(kw["tool_name"])
            return True, "aid", "ok"

        monkeypatch.setattr("apps.agent.services.approval.request_approval", _approve)
        outcome = asyncio.run(self.backend._decide(self.ctx, self.state, self._params("fachuan_send_message")))
        assert outcome == mod._allow_outcome()
        # 审批用的必须是归一化后的全名，否则四级判定落空
        assert asked == ["mcp__fachuan__send_message"]

    def test_high_risk_rejected_queues_tool_result(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def _reject(**kw: Any) -> tuple[bool, str, str]:
            return False, "", "no"

        monkeypatch.setattr("apps.agent.services.approval.request_approval", _reject)
        outcome = asyncio.run(self.backend._decide(self.ctx, self.state, self._params("fachuan_send_message")))
        assert outcome == mod._reject_outcome()
        assert "c1" in self.state.denied
        assert len(self.state.pending) == 1
        frame = self.state.pending[0]
        assert frame["type"] == "tool_result"
        assert frame["is_error"] is True
        assert frame["result"] == mod.APPROVAL_REJECTED_MESSAGE

    def test_approval_off_allows_low_risk_after_structural_checks(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(mod.APPROVAL_ENV, "0")
        outcome = asyncio.run(self.backend._decide(self.ctx, self.state, self._params("fachuan_asean_law_countries")))
        assert outcome == mod._allow_outcome()

    def test_blocked_delete_case_always_denied_even_approval_off(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """002-be-agent-7：delete_case 连审批卡都不弹，审批关掉也硬拒。"""
        monkeypatch.setenv(mod.APPROVAL_ENV, "0")
        outcome = asyncio.run(self.backend._decide(self.ctx, self.state, self._params("fachuan_delete_case")))
        assert outcome == mod._reject_outcome()
        assert "c1" in self.state.denied
        assert len(self.state.pending) == 1
        assert self.state.pending[0]["is_error"] is True

    def test_blocked_delete_case_denied_even_when_approval_would_allow(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def _approve(**kw: Any) -> tuple[bool, str, str]:
            raise AssertionError("硬拒工具不应弹审批卡")

        monkeypatch.setattr("apps.agent.services.approval.request_approval", _approve)
        outcome = asyncio.run(self.backend._decide(self.ctx, self.state, self._params("fachuan_delete_case")))
        assert outcome == mod._reject_outcome()

    def test_approval_off_still_enforces_readonly_tool_selection(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """002-be-agent-9：APPROVAL=0 + 只读 tool_selection 时写工具必须被拒。"""
        monkeypatch.setenv(mod.APPROVAL_ENV, "0")
        ctx = _ctx(tool_selection="mcp__fachuan__get_*,mcp__fachuan__list_*")
        outcome = asyncio.run(self.backend._decide(ctx, self.state, self._params("fachuan_update_case", "c9")))
        assert outcome == mod._reject_outcome()
        assert "c9" in self.state.denied

    def test_approval_off_still_enforces_multi_lane_write_refusal(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """002-be-agent-9：APPROVAL=0 + 多栏写保护时写工具必须被拒。"""
        monkeypatch.setenv(mod.APPROVAL_ENV, "0")
        monkeypatch.setattr(
            mod,
            "_tool_allowed_by_ctx",
            lambda *_a, **_k: True,
        )
        monkeypatch.setattr(
            "apps.agent.services.approval.policy.multi_lane_write_refusal",
            lambda **kw: "多栏并答时不能改文件",
        )
        outcome = asyncio.run(self.backend._decide(self.ctx, self.state, self._params("fachuan_update_case", "c10")))
        assert outcome == mod._reject_outcome()
        assert "c10" in self.state.denied


class TestFailureInjection:
    """故障注入：错误分类与「装没装」。"""

    @pytest.mark.parametrize(
        ("message", "expected"),
        [
            ("401 unauthorized", BackendErrorKind.AUTH),
            ("403 Forbidden", BackendErrorKind.AUTH),
            ("429 rate limit exceeded", BackendErrorKind.RATE_LIMITED),
            ("context length exceeded: too many token", BackendErrorKind.CONTEXT_OVERFLOW),
            ("boom", BackendErrorKind.UNKNOWN),
        ],
    )
    def test_error_classification(self, message: str, expected: BackendErrorKind) -> None:
        error = mod._error_from_jsonrpc("session/prompt", {"message": message})
        assert error.kind == expected
        assert isinstance(error, BackendError)

    def test_rate_limited_is_retryable(self) -> None:
        assert mod._error_from_jsonrpc("x", {"message": "429"}).retryable is True

    def test_protocol_incompatible_is_unavailable(self) -> None:
        """``-32022`` 按**错误码**分类：消息文本随版本变，按子串判会落到「未知错误」。"""
        error = mod._error_from_jsonrpc(
            "initialize",
            {"code": mod.PROTOCOL_INCOMPATIBLE_CODE, "message": "unsupported protocol version"},
        )
        assert error.kind == BackendErrorKind.UNAVAILABLE
        assert "opencode 协议版本不兼容，请升级 opencode" in error.message
        assert error.retryable is False
        # 只有错误码、没有消息也不能退化成 UNKNOWN
        no_message = mod._error_from_jsonrpc("initialize", {"code": mod.PROTOCOL_INCOMPATIBLE_CODE})
        assert no_message.kind == BackendErrorKind.UNAVAILABLE

    def test_missing_binary_is_unavailable(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
        """二进制不在 → UNAVAILABLE（不是 UNKNOWN），前端才能给出「联系管理员」。"""
        monkeypatch.setenv(mod.BIN_ENV, str(tmp_path / "definitely-missing-opencode"))
        backend = mod.OpenCodeBackend()
        with pytest.raises(BackendError) as excinfo:
            asyncio.run(anull(backend._spawn(tmp_path)))
        assert excinfo.value.kind == BackendErrorKind.UNAVAILABLE

    def test_is_available_false_for_missing_binary(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
        monkeypatch.setenv(mod.BIN_ENV, str(tmp_path / "nope"))
        assert mod.is_available() is False


async def anull(coro: Any) -> None:
    """把协程跑完（只为触发异常），返回值丢弃。"""
    await coro


class _FakeConn:
    """``_AcpConnection`` 的最小替身：只实现 ``_pump`` 用到的三个方法。

    ``next_event`` 故意**永远挂起**（等一个不会被 set 的 Event）：这样生成器会停在
    ``await`` 上，取消才有落点。返回 ``None`` 会让 ``__anext__`` 立刻带着 ``None``
    结束——测的就不再是「取消」，而是「空 tick 让位」。
    """

    def __init__(self) -> None:
        self.notified: list[tuple[str, dict[str, Any]]] = []
        #: 每次 ``request`` 的 ``(method, idempotency_key)``（验幂等键位的透传）。
        self.calls: list[tuple[str, str | None]] = []
        self.replied = asyncio.Event()
        self._no_events = asyncio.Event()

    async def request(
        self,
        method: str,
        params: dict[str, Any],
        *,
        timeout: float = 0,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        self.calls.append((method, idempotency_key))
        await self.replied.wait()
        return {}

    async def notify(self, method: str, params: dict[str, Any]) -> None:
        self.notified.append((method, params))
        self.replied.set()

    async def next_event(self) -> dict[str, Any] | None:
        await self._no_events.wait()
        return None


class TestCancel:
    """用户按停止：发 ``session/cancel``，异常原样上抛。"""

    def test_cancel_sends_session_cancel_and_propagates(self) -> None:
        backend = mod.OpenCodeBackend()
        conn = _FakeConn()
        state = mod._RunState()

        async def scenario() -> None:
            agen = backend._pump(_ctx(), conn, "sess-1", state)
            task = asyncio.ensure_future(agen.__anext__())
            # 让生成器跑到 ``await conn.next_event()`` 上挂住，取消才有意义
            await asyncio.sleep(0.05)
            assert task.done() is False
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        asyncio.run(scenario())
        assert conn.notified and conn.notified[0][0] == "session/cancel"
        assert conn.notified[0][1] == {"sessionId": "sess-1"}
        # 幂等键位由 ``_pump`` 传入（v1 下不进 params 这一层由 ``request`` 自己拦，见下）。
        assert conn.calls == [("session/prompt", f"{_ctx().run_id}:prompt")]


class _ScriptedConn(_FakeConn):
    """``session/prompt`` 立刻带结果的连接（验 ``stopReason`` 与用量帧）。"""

    def __init__(self, prompt_result: dict[str, Any]) -> None:
        super().__init__()
        self._prompt_result = prompt_result

    async def request(
        self,
        method: str,
        params: dict[str, Any],
        *,
        timeout: float = 0,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        self.calls.append((method, idempotency_key))
        return self._prompt_result

    async def next_event(self) -> dict[str, Any] | None:
        """空 tick（``_pump`` 收到 ``None`` 只发一个空帧，不算错误）。"""
        await asyncio.sleep(0)
        return None


class TestStopReason:
    """``stopReason`` 不再丢弃：记账进结果对象，非 ``end_turn`` 留 warning。"""

    @staticmethod
    def _run_pump(prompt_result: dict[str, Any]) -> tuple[mod._RunState, list[Any]]:
        backend = mod.OpenCodeBackend()
        conn = _ScriptedConn(prompt_result)
        state = mod._RunState()

        async def scenario() -> list[Any]:
            return [frame async for frame in backend._pump(_ctx(), conn, "sess-1", state)]

        return state, asyncio.run(scenario())

    def test_end_turn_kept_without_warning(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger=mod.logger.name):
            state, frames = self._run_pump({"stopReason": "end_turn", "usage": {"inputTokens": 3, "outputTokens": 2}})
        assert state.stop_reason == "end_turn"
        assert any(frame and frame.get("type") == "usage" for frame in frames)
        assert [rec for rec in caplog.records if "stopReason" in rec.getMessage()] == []

    def test_non_end_turn_warns(self, caplog: pytest.LogCaptureFixture) -> None:
        """``max_tokens`` / ``cancelled`` 这类「回答被截断」以前隐形，现在至少进日志。"""
        with caplog.at_level(logging.WARNING, logger=mod.logger.name):
            state, _frames = self._run_pump({"stopReason": "max_tokens"})
        assert state.stop_reason == "max_tokens"
        assert any("max_tokens" in rec.getMessage() for rec in caplog.records)


class TestResultFor:
    """收尾事实（``AgentRun.model`` 与 ``AgentSession.llm_model`` 靠它回写）。"""

    def test_result_roundtrip_and_bound(self) -> None:
        backend = mod.OpenCodeBackend()
        backend._remember_result("r1", mod.OpenCodeRunResult(model="kimi-2.6"))
        assert backend.result_for("r1") is not None
        assert backend.result_for("r1").model == "kimi-2.6"
        assert backend.result_for("r1").stop_reason == ""  # 没给就不编造
        assert backend.result_for("missing") is None

    def test_result_carries_stop_reason(self) -> None:
        """``result_for`` 的返回要能把 ``stopReason`` 带出去（以前直接丢弃）。"""
        backend = mod.OpenCodeBackend()
        backend._remember_result("r2", mod.OpenCodeRunResult(model="m", stop_reason="cancelled"))
        assert backend.result_for("r2").stop_reason == "cancelled"
        for i in range(mod.MAX_KEPT_RESULTS + 5):
            backend._remember_result(f"x{i}", mod.OpenCodeRunResult(model="m"))
        assert len(backend._results) == mod.MAX_KEPT_RESULTS


class _FakeStdin:
    """收集写给子进程的每一行 JSON-RPC（用来断言 ``params`` 里到底有什么）。"""

    def __init__(self) -> None:
        self.payloads: list[dict[str, Any]] = []
        #: 写过东西就 set：stdout 的回放靠它等「请求真的发出去」（真实 server 不会抢答）。
        self.written = asyncio.Event()

    def write(self, data: bytes) -> None:
        self.payloads.append(json.loads(data.decode("utf-8")))
        self.written.set()

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        return None


class _FakeReader:
    """按脚本逐行回放字节；脚本用完后挂住（模拟「进程还活着但没话说」）。

    不能返回 ``b""``：那等于 stdout EOF，``_AcpConnection`` 会立刻置 ``closed``
    并给所有 pending future 塞异常，测的就不再是「请求失败」而是「进程退出」。
    """

    def __init__(self, lines: list[bytes], *, start: asyncio.Event | None = None) -> None:
        self._lines = list(lines)
        self._start = start
        self._idle = asyncio.Event()

    async def readline(self) -> bytes:
        if self._start is not None:
            # 不等会丢响应：读循环抢在 ``request`` 注册 future 之前把那一行吃掉。
            await self._start.wait()
        if self._lines:
            return self._lines.pop(0)
        await self._idle.wait()
        return b""


def _fake_proc(*, stdin: Any, responses: list[dict[str, Any]], stderr_lines: list[str] | None = None) -> Any:
    """足够像 ``asyncio.subprocess.Process`` 的替身（只要 stdin / stdout / stderr）。"""
    return SimpleNamespace(
        stdin=stdin,
        stdout=_FakeReader(
            [json.dumps(r, ensure_ascii=False).encode("utf-8") + b"\n" for r in responses],
            start=stdin.written,
        ),
        stderr=_FakeReader([(line + "\n").encode("utf-8") for line in (stderr_lines or [])]),
    )


async def _noop_request(_msg: dict[str, Any]) -> dict[str, Any] | None:
    """服务端请求回调用不到时的手替。"""
    return None


class TestIdempotencySeam:
    """``session/prompt`` 的幂等键位：v1 下休眠，v2 才真的进 ``params``。"""

    @staticmethod
    def _sent_params(monkeypatch: pytest.MonkeyPatch, *, version: int) -> dict[str, Any]:
        monkeypatch.setattr(mod, "ACP_PROTOCOL_VERSION", version)
        holder: dict[str, Any] = {}

        async def scenario() -> None:
            stdin = _FakeStdin()
            proc = _fake_proc(stdin=stdin, responses=[{"jsonrpc": "2.0", "id": 1, "result": {}}])
            conn = mod._AcpConnection(proc, on_request=_noop_request)
            await conn.request("session/prompt", {"sessionId": "s1"}, timeout=1.0, idempotency_key="run-1:prompt")
            holder["params"] = stdin.payloads[-1]["params"]

        asyncio.run(scenario())
        return holder["params"]

    def test_v1_does_not_send_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """v1 server 对未知参数是「忽略」还是「报错」未验证，赌不起（见 `request`）。"""
        assert mod.ACP_PROTOCOL_VERSION == 1  # 本用例的前提
        params = self._sent_params(monkeypatch, version=1)
        assert "idempotencyKey" not in params
        assert params == {"sessionId": "s1"}

    def test_v2_sends_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """开关是活的：协议升到 2 后调用方零改动就会带上幂等键。"""
        assert self._sent_params(monkeypatch, version=2)["idempotencyKey"] == "run-1:prompt"


class TestStderrTail:
    """stderr 只进日志：里面可能有工具入参与路径，绝不出现在用户可见文案。"""

    def test_stderr_does_not_pollute_error_message(self, caplog: pytest.LogCaptureFixture) -> None:
        secret = 'fachuan_read_case args={"case_id": "机密-123"}'
        holder: dict[str, Any] = {}

        async def scenario() -> BackendError:
            stdin = _FakeStdin()
            proc = _fake_proc(
                stdin=stdin,
                responses=[{"jsonrpc": "2.0", "id": 1, "error": {"message": "boom"}}],
                stderr_lines=[secret],
            )
            conn = mod._AcpConnection(proc, on_request=_noop_request)
            holder["conn"] = conn
            await asyncio.sleep(0.05)  # 让 stderr 读循环先把那一行收进缓冲
            with pytest.raises(BackendError) as excinfo:
                # timeout 短一点：万一响应丢了，用例该快失败而不是等满 60s。
                await conn.request("session/prompt", {"sessionId": "s1"}, timeout=1.0)
            return excinfo.value

        with caplog.at_level(logging.WARNING, logger=mod.logger.name):
            error = asyncio.run(scenario())
        # 缓冲里确实有那一行（否则下面两条是空断言）
        assert "机密-123" in holder["conn"].stderr.text()
        assert "boom" in error.message  # 分类仍按 JSON-RPC 消息走，没被 stderr 顶掉
        assert "机密-123" not in error.message
        assert "机密-123" in caplog.text


class TestRegistration:
    """注册表接线。"""

    def test_registered_after_ensure(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(mod, "is_available", lambda: True)
        registry.clear()
        try:
            from apps.agent.backends import builtin

            builtin._attempted.discard("opencode")
            builtin.ensure_registered()
            assert "opencode" in registry.available_kinds()
        finally:
            registry.clear()
            builtin._registered = False
