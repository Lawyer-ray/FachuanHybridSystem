"""提交答案的 ``question_id`` 必须归一成无横杠 hex（补拉端点给的是带横杠 UUID）。

``ask_user`` 用 ``uuid.uuid4().hex`` 做 waiter 键、Redis 答案键与 SSE 帧 id，而
``GET /questions/pending`` 返回 ``str(row.question_id)``。不归一 → 带横杠入参唤醒不了
等待者、答案写到等待方永不轮询的键，只能跑满 180s 落 timed_out（``approval/flow.py`` 已归一）。
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from apps.agent.models import AgentQuestion
from apps.agent.services import question as question_service

_ANSWERS = [{"id": "q1", "selections": ["选项一"]}]


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_dashed_question_id_hits_hex_waiter(monkeypatch: pytest.MonkeyPatch) -> None:
    """补拉回来的带横杠 id 提交后，hex 等待者与 Redis hex 键都要命中。"""
    hex_id = uuid.uuid4().hex
    await AgentQuestion.objects.acreate(question_id=uuid.UUID(hex_id), questions=[{"id": "q1", "question": "测试问题"}])

    store: dict[str, str] = {}
    monkeypatch.setattr(
        question_service,
        "cache",
        SimpleNamespace(
            set=lambda key, value, timeout=None: store.__setitem__(key, value),
            get=lambda key: store.get(key),
            delete=lambda key: store.pop(key, None),
        ),
    )
    monkeypatch.setattr(question_service, "redis_cache_enabled", lambda: True)

    event = await question_service._waiter.register(hex_id)
    try:
        found = await question_service.submit_answer(question_id=str(uuid.UUID(hex_id)), answers=_ANSWERS)
        assert found is True, "带横杠 id 必须能唤醒按 hex 登记的等待者，否则答案静默丢失"
        payload = await question_service._wait_answer(hex_id, event, timeout=1.0)
        assert payload["answers"] == _ANSWERS
        assert list(store) == [f"{question_service.ANSWER_KEY_PREFIX}{hex_id}"], (
            "答案写成带横杠键时，等待方轮询 hex 键永远命中不了"
        )
    finally:
        await question_service._waiter.discard(hex_id)
