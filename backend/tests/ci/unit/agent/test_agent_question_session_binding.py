"""提问归属绑定：未验签的 session_id 不得把提问挂到他人会话（b-0030-f1）。"""

from __future__ import annotations

from typing import Any

import pytest

from apps.agent.api.question_api import _may_answer
from apps.agent.models import AgentQuestion, AgentSession
from apps.agent.services import question as question_service


async def _mk_lawyer(username: str) -> Any:
    from apps.organization.models import LawFirm, Lawyer

    firm = await LawFirm.objects.acreate(name=f"律所-{username}")
    return await Lawyer.objects.acreate(username=username, law_firm=firm, password="x")


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_question_never_bound_to_foreign_session() -> None:
    attacker, victim = await _mk_lawyer("bind-a"), await _mk_lawyer("bind-b")
    victim_session = await AgentSession.objects.acreate(title="受害会话", user=victim)
    foreign = await question_service.ask_user(
        questions=["测试问题"], user_id=attacker.pk, session_id=str(victim_session.session_id), timeout=1.0
    )
    record = await AgentQuestion.objects.filter(user_id=attacker.pk).afirst()
    assert foreign["status"] == "no_channel", "他人会话不能进入等待通道"
    assert record is not None and record.session_id is None, "提问不得挂到他人会话名下"
    assert not _may_answer(victim, record), "受害者不能被判为提问所有者"
    own = await AgentSession.objects.acreate(title="自己的会话", user=attacker)
    await question_service.ask_user(
        questions=["自己的问题"], user_id=attacker.pk, session_id=str(own.session_id), timeout=1.0
    )
    assert await AgentQuestion.objects.filter(session_id=own.id).aexists(), "正常链路不该被误伤"


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_mcp_tool_forwards_verified_user_id(monkeypatch: pytest.MonkeyPatch) -> None:
    """R2-07：ask_user 工具只把**已验证归属**的会话交给 service，并带上验签用户 id。"""
    from mcp_server.identity import request_session_id, request_session_verified, request_user_id
    from mcp_server.tools.core.ask_user import ask_user as tool

    owner = await _mk_lawyer("ask-verified-owner")
    session = await AgentSession.objects.acreate(title="自己的会话", user=owner)
    captured: dict[str, Any] = {}

    async def _fake(**kwargs: Any) -> dict[str, Any]:
        captured.update(kwargs)
        return {"status": "no_channel", "questions": []}

    monkeypatch.setattr("apps.agent.services.question.ask_user", _fake)
    uid_token = request_user_id.set(owner.pk)
    sid_token = request_session_id.set(str(session.session_id))
    ver_token = request_session_verified.set(None)
    try:
        await tool(questions=["测试问题"], timeout_seconds=10)
    finally:
        request_session_verified.reset(ver_token)
        request_session_id.reset(sid_token)
        request_user_id.reset(uid_token)
    assert (captured["user_id"], captured["session_id"]) == (owner.pk, str(session.session_id))


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_mcp_tool_drops_foreign_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """R2-07：越权会话头不得随 ask_user 交给 service（传 None = 无通道）。"""
    from mcp_server.identity import request_session_id, request_session_verified, request_user_id
    from mcp_server.tools.core.ask_user import ask_user as tool

    attacker, victim = await _mk_lawyer("ask-foreign-a"), await _mk_lawyer("ask-foreign-b")
    victim_session = await AgentSession.objects.acreate(title="受害会话", user=victim)
    captured: dict[str, Any] = {}

    async def _fake(**kwargs: Any) -> dict[str, Any]:
        captured.update(kwargs)
        return {"status": "no_channel", "questions": []}

    monkeypatch.setattr("apps.agent.services.question.ask_user", _fake)
    uid_token = request_user_id.set(attacker.pk)
    sid_token = request_session_id.set(str(victim_session.session_id))
    ver_token = request_session_verified.set(None)
    try:
        await tool(questions=["测试问题"], timeout_seconds=10)
    finally:
        request_session_verified.reset(ver_token)
        request_session_id.reset(sid_token)
        request_user_id.reset(uid_token)
    assert captured["session_id"] is None, "非法/越权 X-Fachuan-Session 不得进入 service/SSE"
