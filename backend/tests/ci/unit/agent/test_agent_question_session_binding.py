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


@pytest.mark.django_db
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


@pytest.mark.asyncio
async def test_mcp_tool_forwards_verified_user_id(monkeypatch: pytest.MonkeyPatch) -> None:
    from mcp_server.identity import request_session_id, request_user_id
    from mcp_server.tools.core.ask_user import ask_user as tool

    captured: dict[str, Any] = {}

    async def _fake(**kwargs: Any) -> dict[str, Any]:
        captured.update(kwargs)
        return {"status": "no_channel", "questions": []}

    monkeypatch.setattr("apps.agent.services.question.ask_user", _fake)
    uid_token, sid_token = request_user_id.set(4242), request_session_id.set("sess-a")
    try:
        await tool(questions=["测试问题"], timeout_seconds=10)
    finally:
        request_user_id.reset(uid_token)
        request_session_id.reset(sid_token)
    assert (captured["user_id"], captured["session_id"]) == (4242, "sess-a")
