"""共享 MCP 会话头归属校验（C-07 / A-04 / D-BENCHMARK §2.8）的回归门禁。

## 为什么需要这个文件

``X-Fachuan-Session`` 是调用方自报的普通请求头（无签名、无归属绑定）。共享 MCP
一份进程服务全所：若直接信任它，任意持有效律师 JWT 的调用方可把它改成他人会话
UUID，向他人 SSE 通道注入 ``ui_action`` / 审批卡 / 读页面快照，或借他人会话跑子
agent（``dispatch_research``）。``question.py`` 早已修过同型漏洞（b-0030-f1），
这里把剩余入口一起钉住：

- ``identity.verified_session_id()``：缺身份 / 越权 / 不存在一律返回空串（fail-closed）；
- ``dispatch_research``：跨用户或无名会话头 → ``failed``，不建子任务、不回退 parent.user_id；
- ``publish_ui_action`` / ``request_snapshot`` / ``collect_ui_action_results``：
  带 ``user_id`` 时只接受属于该用户的会话，越权等价于无会话（``no_channel``）；
- ``request_approval``：跨用户会话 → ``approved=False`` 且不落审批行、不 publish
  到他人 SSE；同用户同会话同参数仍复用待审批卡，不同用户 dedupe_key 不同；
- MCP 审批闸门把 ``current_user_id()`` 传给审批内核（C-20：用户级 deny 策略生效）。
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from django.contrib.auth import get_user_model

from apps.agent.models import AgentApproval, AgentSession
from apps.agent.services import approval as approval_mod
from apps.agent.services.ui_action import ack, snapshot
from apps.agent.services.ui_action.manifest import UI_ACTIONS, UiAction
from mcp_server import identity


async def _mk_user(username: str) -> Any:
    """建一个最小用户（不用 Lawyer.create_user：本文件不测登录/口令）。"""
    return await get_user_model().objects.acreate(username=username)


NAVIGATE: UiAction = next(action for action in UI_ACTIONS if action.name == "ui_navigate")
JUDGE: UiAction = next(action for action in UI_ACTIONS if action.name == "ui_material_prep_judge")


class _FakeBus:
    """记录 publish 的最小总线；``local`` 控制有没有订阅者。"""

    def __init__(self, *, local: bool = True) -> None:
        self.local = local
        self.published: list[tuple[str, dict[str, Any]]] = []
        self.subscriber_queries: list[str] = []

    async def has_subscribers(self, session_id: str) -> bool:
        self.subscriber_queries.append(session_id)
        return self.local

    async def remote_subscriber_count(self, session_id: str) -> int:
        return 0

    async def publish(self, session_id: str, event: dict[str, Any]) -> int:
        self.published.append((session_id, event))
        return 1 if self.local else 0


@pytest.fixture(autouse=True)
def _clean_identity_contextvars() -> Any:
    """身份 / 会话 / 运行三个 ContextVar 是进程级状态，用例之间必须清干净。"""
    tokens = (
        identity.request_user_id.set(None),
        identity.request_session_id.set(""),
        identity.request_run_id.set(""),
        identity.request_authorization.set(""),
    )
    try:
        yield
    finally:
        identity.request_authorization.reset(tokens[3])
        identity.request_run_id.reset(tokens[2])
        identity.request_session_id.reset(tokens[1])
        identity.request_user_id.reset(tokens[0])


# ──────────────────────────────────────────────────────────────────
# identity.verified_session_id：统一归属校验入口
# ──────────────────────────────────────────────────────────────────


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_verified_session_id_accepts_owner() -> None:
    owner = await _mk_user("mcp-sess-owner")
    session = await AgentSession.objects.acreate(title="自己的会话", user=owner)
    identity.request_user_id.set(owner.pk)
    identity.request_session_id.set(str(session.session_id))

    assert await identity.verified_session_id() == str(session.session_id)


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_verified_session_id_rejects_foreign_session() -> None:
    """攻击者 A 拿自己的验签身份 + 受害者 B 的 session_id → 空串（按无会话 fail-closed）。"""
    attacker = await _mk_user("mcp-sess-attacker")
    victim = await _mk_user("mcp-sess-victim")
    victim_session = await AgentSession.objects.acreate(title="受害会话", user=victim)
    identity.request_user_id.set(attacker.pk)
    identity.request_session_id.set(str(victim_session.session_id))

    assert await identity.verified_session_id() == ""


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_verified_session_id_rejects_without_identity() -> None:
    """有名会话头但没有验签用户身份（stdio / REQUIRE_AUTH=0）→ 空串，绝不回退会话属主。"""
    victim = await _mk_user("mcp-sess-noid-victim")
    victim_session = await AgentSession.objects.acreate(title="有主会话", user=victim)
    identity.request_session_id.set(str(victim_session.session_id))

    assert await identity.verified_session_id() == ""


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_verified_session_id_rejects_unknown_or_malformed() -> None:
    owner = await _mk_user("mcp-sess-malformed")
    identity.request_user_id.set(owner.pk)
    for raw in ("not-a-uuid", str(uuid.uuid4())):
        identity.request_session_id.set(raw)
        assert await identity.verified_session_id() == ""


# ──────────────────────────────────────────────────────────────────
# UI 动作 / 快照：跨用户 session_id 不得触达他人 SSE 通道
# ──────────────────────────────────────────────────────────────────


@pytest.fixture
def fake_bus(monkeypatch: pytest.MonkeyPatch) -> _FakeBus:
    bus = _FakeBus()
    monkeypatch.setattr("apps.agent.services.event_bus.get_bus", lambda: bus)
    return bus


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_publish_ui_action_rejects_foreign_session(monkeypatch: pytest.MonkeyPatch, fake_bus: _FakeBus) -> None:
    """C-07：A 带自己的 user_id + B 的 session_id 调 publish_ui_action → no_channel、总线零发布。"""
    from apps.agent.services.ui_action import publish_ui_action

    monkeypatch.setenv(ack.ACK_WAIT_ENV, "0")
    attacker = await _mk_user("mcp-ui-attacker")
    victim = await _mk_user("mcp-ui-victim")
    victim_session = await AgentSession.objects.acreate(title="受害会话", user=victim)

    result = await publish_ui_action(
        action=NAVIGATE,
        arguments={"path": "/material-prep"},
        session_id=str(victim_session.session_id),
        user_id=attacker.pk,
    )

    assert result["status"] == "no_channel"
    assert result["delivered"] is False
    assert fake_bus.published == [], "不得向他人会话发布 ui_action"


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_publish_ui_action_accepts_owned_session(monkeypatch: pytest.MonkeyPatch, fake_bus: _FakeBus) -> None:
    from apps.agent.services.ui_action import publish_ui_action

    monkeypatch.setenv(ack.ACK_WAIT_ENV, "0")
    owner = await _mk_user("mcp-ui-owner")
    session = await AgentSession.objects.acreate(title="自己的会话", user=owner)

    result = await publish_ui_action(
        action=NAVIGATE,
        arguments={"path": "/material-prep"},
        session_id=str(session.session_id),
        user_id=owner.pk,
    )

    assert result["status"] == "dispatched"
    assert fake_bus.published and fake_bus.published[0][0] == str(session.session_id)


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_request_snapshot_rejects_foreign_session(monkeypatch: pytest.MonkeyPatch, fake_bus: _FakeBus) -> None:
    """C-07：A 用 B 的 session_id 请求页面快照 → no_channel、总线零发布（不泄露页面状态）。"""
    attacker = await _mk_user("mcp-snap-attacker")
    victim = await _mk_user("mcp-snap-victim")
    victim_session = await AgentSession.objects.acreate(title="受害会话", user=victim)

    result = await snapshot.request_snapshot(
        "material-prep",
        str(victim_session.session_id),
        timeout_s=0.05,
        user_id=attacker.pk,
    )

    assert result["status"] == "no_channel"
    assert fake_bus.published == []


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_mcp_ui_action_tool_rejects_foreign_session(monkeypatch: pytest.MonkeyPatch, fake_bus: _FakeBus) -> None:
    """C-07 工具入口：``ui_*`` 工具拿 B 的 session 头（验签身份是 A）→ no_channel、总线零发布。"""
    from mcp_server.tools.ui.register import _tool_for

    monkeypatch.setenv(ack.ACK_WAIT_ENV, "0")
    attacker = await _mk_user("mcp-ui-tool-attacker")
    victim = await _mk_user("mcp-ui-tool-victim")
    victim_session = await AgentSession.objects.acreate(title="受害会话", user=victim)
    identity.request_user_id.set(attacker.pk)
    identity.request_session_id.set(str(victim_session.session_id))

    tool = _tool_for(NAVIGATE)
    result = await tool(path="/material-prep")

    assert result["status"] == "no_channel"
    assert fake_bus.published == []


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_mcp_ui_action_tool_serves_owner(monkeypatch: pytest.MonkeyPatch, fake_bus: _FakeBus) -> None:
    from mcp_server.tools.ui.register import _tool_for

    monkeypatch.setenv(ack.ACK_WAIT_ENV, "0")
    owner = await _mk_user("mcp-ui-tool-owner")
    session = await AgentSession.objects.acreate(title="自己的会话", user=owner)
    identity.request_user_id.set(owner.pk)
    identity.request_session_id.set(str(session.session_id))

    tool = _tool_for(NAVIGATE)
    result = await tool(path="/material-prep")

    assert result["status"] == "dispatched"
    assert fake_bus.published and fake_bus.published[0][0] == str(session.session_id)


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_mcp_page_state_tool_rejects_foreign_session(monkeypatch: pytest.MonkeyPatch, fake_bus: _FakeBus) -> None:
    """C-07 工具入口：``ui_page_state`` 对他人会话 → no_channel，连订阅者都不碰。"""
    from mcp_server.tools.ui.state_tool import _ui_page_state_tool

    attacker = await _mk_user("mcp-state-tool-attacker")
    victim = await _mk_user("mcp-state-tool-victim")
    victim_session = await AgentSession.objects.acreate(title="受害会话", user=victim)
    identity.request_user_id.set(attacker.pk)
    identity.request_session_id.set(str(victim_session.session_id))

    tool = _ui_page_state_tool()
    result = await tool(page="material-prep")

    assert result["status"] == "no_channel"
    assert fake_bus.subscriber_queries == [], "越权会话应该在查总线之前就被拒绝"
    assert fake_bus.published == []


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_mcp_ui_batch_tool_rejects_foreign_session(monkeypatch: pytest.MonkeyPatch, fake_bus: _FakeBus) -> None:
    from mcp_server.tools.ui.batch_tool import _ui_action_batch_tool

    monkeypatch.setenv(ack.ACK_WAIT_ENV, "0")
    attacker = await _mk_user("mcp-batch-tool-attacker")
    victim = await _mk_user("mcp-batch-tool-victim")
    victim_session = await AgentSession.objects.acreate(title="受害会话", user=victim)
    identity.request_user_id.set(attacker.pk)
    identity.request_session_id.set(str(victim_session.session_id))

    tool = _ui_action_batch_tool()
    result = await tool(steps=[{"action": "ui_navigate", "args": {"path": "/material-prep"}}])

    assert result["status"] == "no_channel"
    assert fake_bus.published == []


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_collect_ui_action_results_rejects_foreign_session() -> None:
    from apps.agent.services.ui_action import collect_ui_action_results

    attacker = await _mk_user("mcp-collect-attacker")
    victim = await _mk_user("mcp-collect-victim")
    victim_session = await AgentSession.objects.acreate(title="受害会话", user=victim)
    ack.push_pending(str(victim_session.session_id), {"call_id": "c1", "action": "ui_navigate"})
    try:
        result = await collect_ui_action_results(str(victim_session.session_id), user_id=attacker.pk)
        assert result["status"] == "no_session"
        assert result["results"] == []
    finally:
        ack.drain_pending(str(victim_session.session_id))


# ──────────────────────────────────────────────────────────────────
# 审批链：session 归属 + 操作者进 dedupe_key + 用户策略生效
# ──────────────────────────────────────────────────────────────────


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_request_approval_rejects_foreign_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """D §2.8 / C-07：A 的 user_id + B 的 session_id → 拒绝，不落审批行、不 publish。"""
    bus = _FakeBus()
    monkeypatch.setattr("apps.agent.services.event_bus.get_bus", lambda: bus)
    monkeypatch.setattr("apps.agent.services.approval.flow.redis_cache_enabled", lambda: False)
    monkeypatch.setattr("apps.agent.services.approval.waiter.redis_cache_enabled", lambda: False)

    attacker = await _mk_user("mcp-appr-attacker")
    victim = await _mk_user("mcp-appr-victim")
    victim_session = await AgentSession.objects.acreate(title="受害会话", user=victim)

    approved, approval_id, reason = await approval_mod.request_approval(
        tool_name="mcp__fachuan__delete_case",
        tool_args={"case_id": 7},
        user_id=attacker.pk,
        session_id=str(victim_session.session_id),
        offline_timeout=0.1,
    )

    assert approved is False
    assert approval_id == ""
    assert "不属于当前用户" in reason
    assert await AgentApproval.objects.filter(session=victim_session).acount() == 0
    assert bus.published == []


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_request_approval_rejects_owned_session_without_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    """无验签身份（user_id=None）但会话有属主 → 拒绝，绝不回退 session.user_id 当操作者。"""
    bus = _FakeBus()
    monkeypatch.setattr("apps.agent.services.event_bus.get_bus", lambda: bus)
    monkeypatch.setattr("apps.agent.services.approval.flow.redis_cache_enabled", lambda: False)
    monkeypatch.setattr("apps.agent.services.approval.waiter.redis_cache_enabled", lambda: False)

    victim = await _mk_user("mcp-appr-noid-victim")
    victim_session = await AgentSession.objects.acreate(title="有主会话", user=victim)

    approved, approval_id, reason = await approval_mod.request_approval(
        tool_name="mcp__fachuan__delete_case",
        tool_args={"case_id": 7},
        user_id=None,
        session_id=str(victim_session.session_id),
        offline_timeout=0.1,
    )

    assert approved is False and approval_id == ""
    assert "没有可信的用户身份" in reason
    assert bus.published == []


def test_dedupe_key_differs_by_user() -> None:
    """D §2.8：dedupe_key 必须含操作者身份，否则可凭同会话同参数兑付别人的批准。"""
    key_a = approval_mod.approval_dedupe_key(
        session_id="sess-1", tool_name="mcp__fachuan__delete_case", tool_args={"case_id": 7}, user_id=1
    )
    key_b = approval_mod.approval_dedupe_key(
        session_id="sess-1", tool_name="mcp__fachuan__delete_case", tool_args={"case_id": 7}, user_id=2
    )
    assert key_a != key_b, "不同用户的同参数调用不得共享去重键 / DB 审批台账"
    # user_id=None（stdio / 无身份）保持与旧键一致：不含 u 字段
    legacy = approval_mod.approval_dedupe_key(
        session_id="sess-1", tool_name="mcp__fachuan__delete_case", tool_args={"case_id": 7}
    )
    import json as _json
    from hashlib import sha256

    expected = sha256(
        _json.dumps(
            {"a": {"case_id": 7}, "s": "sess-1", "t": "delete_case"}, ensure_ascii=False, sort_keys=True, default=str
        ).encode()
    ).hexdigest()[:32]
    assert legacy == expected, "无身份环境（user_id=None）的 dedupe_key 必须与旧实现逐字一致"


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_request_approval_reuses_pending_card_within_same_user_and_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """同用户同会话同参数：第二次调用复用既有待审批卡（不能因为加 user_id 而破坏去重）。"""
    bus = _FakeBus(local=False)
    monkeypatch.setattr("apps.agent.services.event_bus.get_bus", lambda: bus)
    monkeypatch.setattr("apps.agent.services.approval.flow.redis_cache_enabled", lambda: False)
    monkeypatch.setattr("apps.agent.services.approval.waiter.redis_cache_enabled", lambda: False)

    owner = await _mk_user("mcp-appr-dedupe-owner")
    session = await AgentSession.objects.acreate(title="自己的会话", user=owner)
    sid = str(session.session_id)

    first_task = asyncio.ensure_future(
        approval_mod.request_approval(
            tool_name="mcp__fachuan__delete_case",
            tool_args={"case_id": 9},
            user_id=owner.pk,
            session_id=sid,
            offline_timeout=5.0,
        )
    )
    deadline = asyncio.get_running_loop().time() + 10.0
    first: AgentApproval | None = None
    while asyncio.get_running_loop().time() < deadline:
        first = await AgentApproval.objects.filter(session=session).order_by("-created_at").afirst()
        if first is not None:
            break
        await asyncio.sleep(0.02)
    assert first is not None, "审批记录未落库"

    approved, second_id, reason = await approval_mod.request_approval(
        tool_name="mcp__fachuan__delete_case",
        tool_args={"case_id": 9},
        user_id=owner.pk,
        session_id=sid,
        offline_timeout=5.0,
    )

    assert approved is False
    assert second_id == first.approval_id.hex, "同用户同会话同参数必须复用既有审批单"
    assert "已在等待审批" in reason
    assert await AgentApproval.objects.filter(session=session).acount() == 1

    await approval_mod.decide_approval(str(first.approval_id), True)
    ok, _, _ = await asyncio.wait_for(first_task, timeout=5.0)
    assert ok is True


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_mcp_gate_user_deny_policy_blocks_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    """C-20：用户级 deny 策略经 MCP 闸门路径生效——用户 A deny 的 delete_ 在高危路径直接拒绝。"""
    from apps.agent.models import AgentApprovalPolicy
    from mcp_server import tool_approval_gate as gate_module

    owner = await _mk_user("mcp-policy-deny-owner")
    await AgentApprovalPolicy.objects.acreate(user=owner, tool_pattern="delete_", action="deny", is_prefix=True)
    identity.request_user_id.set(owner.pk)

    called: list[dict[str, Any]] = []

    async def _inner(_ctx: Any) -> dict[str, Any]:
        called.append({"ran": True})
        return {"content": [{"type": "text", "text": "已执行"}], "isError": False}

    class _Ctx:
        method = "tools/call"
        params = {"name": "delete_case", "arguments": {"case_id": 1}}

    monkeypatch.delenv(gate_module.GATE_ENV, raising=False)
    monkeypatch.setenv(gate_module.WAIT_ENV, "1")
    gate = gate_module.ToolApprovalGateMiddleware()
    result = await gate(_Ctx(), _inner)

    assert called == [], "用户 deny 策略下工具不得执行（C-20）"
    assert result.is_error is True
    text = str(result.content[0].text)
    assert "策略拒绝" in text, text
    assert await AgentApproval.objects.acount() == 0, "用户策略拒绝不建审批卡"


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_mcp_gate_rejects_foreign_session_no_approval_published(
    monkeypatch: pytest.MonkeyPatch, fake_bus: _FakeBus
) -> None:
    """C-07 闸门全链路：A 用自己的验签身份 + B 的 session 头调高危工具 → 不往 B 的 SSE 推审批卡。"""
    from mcp_server import tool_approval_gate as gate_module

    monkeypatch.setattr("apps.agent.services.event_bus.get_bus", lambda: fake_bus)
    monkeypatch.setattr("apps.agent.services.approval.flow.redis_cache_enabled", lambda: False)
    monkeypatch.setattr("apps.agent.services.approval.waiter.redis_cache_enabled", lambda: False)
    monkeypatch.setattr("apps.agent.services.approval.flow.allow_offline_approval", lambda: False)
    monkeypatch.delenv(gate_module.GATE_ENV, raising=False)
    monkeypatch.setenv(gate_module.WAIT_ENV, "0.05")

    attacker = await _mk_user("mcp-gate-attacker")
    victim = await _mk_user("mcp-gate-victim")
    victim_session = await AgentSession.objects.acreate(title="受害会话", user=victim)
    identity.request_user_id.set(attacker.pk)
    identity.request_session_id.set(str(victim_session.session_id))

    called: list[dict[str, Any]] = []

    async def _inner(_ctx: Any) -> dict[str, Any]:
        called.append({"ran": True})
        return {"content": [{"type": "text", "text": "已执行"}], "isError": False}

    class _Ctx:
        method = "tools/call"
        params = {"name": "delete_case", "arguments": {"case_id": 1}}

    gate = gate_module.ToolApprovalGateMiddleware()
    result = await gate(_Ctx(), _inner)

    assert called == [], "未获批准的工具不得执行（fail-closed）"
    assert result.is_error is True
    assert fake_bus.published == [], "不得把审批卡投到他人会话的 SSE 通道"
    assert await AgentApproval.objects.filter(session=victim_session).acount() == 0


# ──────────────────────────────────────────────────────────────────
# R2-07：会话头唯一出口（verified → validated → client / write_patch / ask_user）
# ──────────────────────────────────────────────────────────────────


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_unverified_session_header_never_reaches_client_headers() -> None:
    """R2-07：未经过验证的原始 X-Fachuan-Session 不得透传到上游 REST。"""
    from mcp_server.client import FachuanClient

    owner = await _mk_user("mcp-client-raw-owner")
    session = await AgentSession.objects.acreate(title="自己的会话", user=owner)
    identity.request_user_id.set(owner.pk)
    identity.request_session_id.set(str(session.session_id))

    client = FachuanClient()
    client._access_token = "service-token"
    client._expires_at = 10**12
    assert "x-fachuan-session" not in client._headers(), "未校验原始头不得透传（fail-closed）"

    assert await identity.verified_session_id() == str(session.session_id)
    assert client._headers()["x-fachuan-session"] == str(session.session_id)


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_foreign_session_header_never_reaches_client_headers() -> None:
    """R2-07：A 的验签身份 + B 的会话头 → 透传头里不得出现 B 的 session。"""
    from mcp_server.client import FachuanClient

    attacker, victim = await _mk_user("mcp-client-attacker"), await _mk_user("mcp-client-victim")
    victim_session = await AgentSession.objects.acreate(title="受害会话", user=victim)
    identity.request_user_id.set(attacker.pk)
    identity.request_session_id.set(str(victim_session.session_id))

    client = FachuanClient()
    client._access_token = "service-token"
    client._expires_at = 10**12
    assert await identity.verified_session_id() == ""
    assert "x-fachuan-session" not in client._headers()


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_propose_write_patch_sends_only_verified_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """R2-07：propose 的 session_id 只认 verified_session_id（越权/伪造 → 空串）。"""
    from mcp_server.tools.contracts import write_patch

    attacker, victim = await _mk_user("mcp-patch-attacker"), await _mk_user("mcp-patch-victim")
    victim_session = await AgentSession.objects.acreate(title="受害会话", user=victim)
    identity.request_user_id.set(attacker.pk)
    identity.request_session_id.set(str(victim_session.session_id))

    captured: list[dict[str, Any]] = []

    def _fake_post(path: str, **kwargs: Any) -> dict[str, Any]:
        captured.append({"path": path, **kwargs})
        return {"patch_id": "p1", "status": "proposed"}

    monkeypatch.setattr(write_patch.client, "post", _fake_post)
    await write_patch.propose_write_patch(subpath="a.docx", original="旧文", replacement="新文", contract_id=1)
    assert captured[0]["json"]["session_id"] == "", "越权会话头不得写入草案行"
    body = captured[0]["json"]
    assert body["contract_id"] == 1
