"""提问归属：缺 user_id 的提问须从会话归属反推，否则待答列表恒空（b-0030-f2）。"""

from __future__ import annotations

from typing import Any

import pytest

from apps.agent.models import AgentQuestion, AgentSession
from apps.agent.services import question as question_service


async def _mk_lawyer(username: str) -> Any:
    from apps.organization.models import LawFirm, Lawyer

    firm = await LawFirm.objects.acreate(name=f"律所-{username}")
    return await Lawyer.objects.acreate(username=username, law_firm=firm, password="x")


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_ask_user_without_user_id_inherits_session_owner() -> None:
    """模型发起的提问只给 questions/session_id，user_id 落 NULL 会让待答列表永不命中。"""
    owner, other = await _mk_lawyer("pend-owner"), await _mk_lawyer("pend-other")
    session = await AgentSession.objects.acreate(title="提问会话", user=owner)
    await question_service.ask_user(questions=["测试问题"], session_id=str(session.session_id), timeout=1.0)
    record = await AgentQuestion.objects.filter(session_id=session.id).afirst()
    assert record is not None and record.user_id == owner.pk, "提问必须记在会话所有者名下"
    # 等待期内该行是 PENDING：重开会话的补拉端点必须能查到它
    record.status = AgentQuestion.Status.PENDING
    await record.asave(update_fields=["status"])
    pending = await question_service.list_pending_questions_for_user(owner.pk)
    assert [row.question_id for row in pending] == [record.question_id], "待答列表须命中该提问"
    assert await question_service.list_pending_questions_for_user(other.pk) == [], "他人不得看到该提问"
