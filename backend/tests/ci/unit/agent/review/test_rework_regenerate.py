"""「打回重写」接到真正的 regenerate：栏级 message_id + review_feedback。

三件事，每一件错了都是「前端看起来点成功了、模型却没有按评审意见改」：

1. ``load_turn_lane_message_ids`` 取每栏**本轮最后一条有正文**的 assistant 消息主键
   （继续生成/重试会产生多条；空正文的栏没有可重写的回答，不进结果）；
2. ``build_review`` / ``run_jury`` 把这份 map 填进 ``LaneReview.message_id``——老评审
   没有这份 map 时必须是 ``None``（前端据此回落 composer prefill）；
3. ``POST /agent/sessions/{id}/regenerate`` 的 ``review_feedback``：仅
   ``mode == regenerate`` 且非空时拼到原提问后面（截断到上限），``continue`` /
   空 feedback 的 prompt 逐字不变。
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from asgiref.sync import sync_to_async

from apps.agent.api import chat_api
from apps.agent.api.chat_api import REVIEW_FEEDBACK_LIMIT, RegenerateIn
from apps.agent.models import AgentMessage, AgentSession
from apps.agent.services.adjudication.contracts import CriteriaVerdict
from apps.agent.services.chat.regenerate import MODE_REGENERATE, RegenTarget
from apps.agent.services.review import jury
from apps.agent.services.review.judge_client import JudgeReply
from apps.agent.services.review.rubric import RubricItem
from apps.agent.services.review.score import build_review
from apps.agent.services.review.store import load_turn_lane_message_ids
from apps.agent.services.synthesis.kinds import SYNTHESIS_AGENT_KIND
from apps.organization.models import LawFirm, Lawyer

# ``transaction=True``：建用户走 ``sync_to_async``（执行器线程 = 另一条连接），不 flush
# 会把 is_active 的 Lawyer 留库，连累 organization 的首位用户判定（同 test_regenerate.py）。
pytestmark = pytest.mark.django_db(transaction=True)

_TASK = "对方逾期付款，我方能否主张解除合同？"

_ITEMS = [
    RubricItem(id="a", criterion="加分 A", points=2),
    RubricItem(id="b", criterion="加分 B", points=2),
]


def _make_user(username: str) -> Lawyer:
    firm = LawFirm.objects.create(name=f"打回重写测试所-{username}")
    # 本文件不登录：请求对象用 SimpleNamespace 假造（_request），不需要可用口令。
    # 不传密码 = Django set_unusable_password()，也避免在新增行里写任何凭证字面量。
    return Lawyer.objects.create_user(username=username, law_firm=firm)


def _sync_session() -> AgentSession:
    return AgentSession.objects.create(user=_make_user(f"rework_{uuid.uuid4().hex[:10]}"), title="打回重写")


async def _session() -> AgentSession:
    return await sync_to_async(_sync_session)()


async def _msg(session: AgentSession, role: str, content: str, *, agent_kind: str = "") -> AgentMessage:
    return await AgentMessage.objects.acreate(
        session=session,
        role=role,
        content=content,
        agent_kind=agent_kind,
        turn_no=1,
    )


class TestLoadTurnLaneMessageIds:
    @pytest.mark.asyncio
    async def test_takes_last_non_empty_answer_per_lane(self) -> None:
        session = await _session()
        await _msg(session, AgentMessage.Role.USER, _TASK)
        await _msg(session, AgentMessage.Role.ASSISTANT, "pi 第一版", agent_kind="pi")
        pi_final = await _msg(session, AgentMessage.Role.ASSISTANT, "pi 第二版", agent_kind="pi")
        dsh = await _msg(session, AgentMessage.Role.ASSISTANT, "dsh 回答", agent_kind="dsh")

        ids = await load_turn_lane_message_ids(session, 1, ["pi", "dsh"])

        assert ids == {"pi": pi_final.pk, "dsh": dsh.pk}

    @pytest.mark.asyncio
    async def test_empty_answer_lane_is_not_in_map(self) -> None:
        session = await _session()
        await _msg(session, AgentMessage.Role.USER, _TASK)
        await _msg(session, AgentMessage.Role.ASSISTANT, "   ", agent_kind="pi")
        dsh = await _msg(session, AgentMessage.Role.ASSISTANT, "dsh 回答", agent_kind="dsh")

        ids = await load_turn_lane_message_ids(session, 1, ["pi", "dsh"])

        assert ids == {"dsh": dsh.pk}

    @pytest.mark.asyncio
    async def test_synthesis_message_never_becomes_a_lane_target(self) -> None:
        session = await _session()
        await _msg(session, AgentMessage.Role.USER, _TASK)
        pi = await _msg(session, AgentMessage.Role.ASSISTANT, "pi 回答", agent_kind="pi")
        await _msg(session, AgentMessage.Role.ASSISTANT, "综合稿", agent_kind=SYNTHESIS_AGENT_KIND)

        ids = await load_turn_lane_message_ids(session, 1, ["pi", SYNTHESIS_AGENT_KIND])

        assert ids == {"pi": pi.pk}

    @pytest.mark.asyncio
    async def test_out_of_range_turn_raises_lookup_error(self) -> None:
        session = await _session()
        await _msg(session, AgentMessage.Role.USER, _TASK)

        with pytest.raises(LookupError):
            await load_turn_lane_message_ids(session, 9, ["pi"])


class TestBuildReviewMessageId:
    def test_lane_message_ids_are_filled_into_lanes(self) -> None:
        review = build_review(
            session_id="s-1",
            turn=1,
            items=_ITEMS,
            verdicts=[CriteriaVerdict(rubric_id="a", lane="pi", criteria_met=True, explanation="ok")],
            lanes=["pi", "dsh"],
            tokens={},
            lane_message_ids={"pi": 101, "dsh": 202},
        )

        assert {lane.lane: lane.message_id for lane in review.lanes} == {"pi": 101, "dsh": 202}

    def test_missing_map_is_none_not_zero(self) -> None:
        """老评审 / 老调用方不传 map：message_id 必须是 None（前端据此回落 prefill）。"""
        review = build_review(
            session_id="s-1",
            turn=1,
            items=_ITEMS,
            verdicts=[],
            lanes=["pi"],
            tokens={},
        )

        assert review.lanes[0].message_id is None


class _PassJudge:
    async def __call__(self, prompt: str, judge_model: str) -> JudgeReply:
        if '"entails"' in prompt:
            return JudgeReply(content='{"entails": false, "why": "桩"}', model=judge_model)
        return JudgeReply(
            content='{"criteria_met": true, "explanation": "ok", "evidence_quote": "回答"}',
            model=judge_model,
        )


@pytest.mark.asyncio
async def test_run_jury_passes_lane_message_ids_through() -> None:
    review = await jury.run_jury(
        session_id="s-1",
        turn=1,
        task=_TASK,
        answers={"pi": "回答", "dsh": "回答"},
        rubric=_ITEMS,
        judge_models=["judge-a"],
        call_judge=_PassJudge(),
        lane_message_ids={"pi": 11, "dsh": 22},
    )

    assert {lane.lane: lane.message_id for lane in review.lanes} == {"pi": 11, "dsh": 22}


# ---------------------------------------------------------------------------
# POST /agent/sessions/{id}/regenerate 的 review_feedback
# ---------------------------------------------------------------------------


class _CapturedPrompt(Exception):
    """从 ``stream_chat`` 桩里把 user_message 带出来（不用额外可变容器）。"""

    def __init__(self, prompt: str) -> None:
        super().__init__(prompt)
        self.prompt = prompt


_SESSION_ID = "00000000-0000-0000-0000-0000000000aa"


def _install_regenerate_stubs(
    monkeypatch: pytest.MonkeyPatch,
    captured: dict[str, Any],
) -> None:
    """把 regenerate 的外部依赖全部打桩：不连库、不开流、不碰模型。"""

    async def fake_session(**_kwargs: Any) -> Any:
        return SimpleNamespace(pk=1, session_id=_SESSION_ID)

    async def fake_resolve(**kwargs: Any) -> RegenTarget:
        captured["resolve"] = kwargs
        return RegenTarget(
            prompt=_TASK,
            turn_no=1,
            lane="dsh",
            model="",
            prefix="已经写了一半的回答",
            from_message_id=kwargs["from_message_id"],
            mode="continue" if kwargs.get("mode") == "continue" else MODE_REGENERATE,
        )

    async def fake_mark(**_kwargs: Any) -> list[int]:
        return []

    async def fake_stream(**kwargs: Any) -> Any:
        captured["user_message"] = kwargs["user_message"]
        yield {"type": "done", "session_id": _SESSION_ID, "agent": kwargs.get("agent_kind") or ""}

    import apps.agent.backends.pydantic_ai_history as pydantic_ai_history

    monkeypatch.setattr(chat_api, "get_session_record", fake_session)
    monkeypatch.setattr(chat_api, "resolve_target", fake_resolve)
    monkeypatch.setattr(chat_api, "mark_superseded", fake_mark)
    monkeypatch.setattr(chat_api, "stream_chat", fake_stream)
    monkeypatch.setattr(chat_api, "_stamped", lambda _sid, event: event)
    monkeypatch.setattr(pydantic_ai_history, "clear_session_history", lambda _sid: None)


def _request(user_id: int = 7) -> SimpleNamespace:
    user = SimpleNamespace(pk=user_id, is_authenticated=True)
    return SimpleNamespace(auth=user, headers={})


async def _run_regenerate(payload: RegenerateIn) -> str:
    response = await chat_api.regenerate_message.__wrapped__(  # type: ignore[attr-defined]
        _request(), _SESSION_ID, payload
    )
    chunks: list[bytes] = []
    async for chunk in response.streaming_content:
        chunks.append(chunk if isinstance(chunk, bytes) else chunk.encode())
    return b"".join(chunks).decode()


class TestRegenerateReviewFeedback:
    @pytest.mark.asyncio
    async def test_feedback_is_appended_to_prompt_on_regenerate(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict[str, Any] = {}
        _install_regenerate_stubs(monkeypatch, captured)

        await _run_regenerate(
            RegenerateIn(
                from_message_id=42,
                mode="regenerate",
                agents=["dsh"],
                review_feedback="[r2] 未引用法条依据\n[r5] 结论前后矛盾",
            )
        )

        assert captured["resolve"]["lane"] == "dsh"
        assert captured["user_message"] == (
            f"{_TASK}\n\n[评审意见·请按此重写本栏回答]\n[r2] 未引用法条依据\n[r5] 结论前后矛盾"
        )

    @pytest.mark.asyncio
    async def test_empty_feedback_keeps_prompt_verbatim(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict[str, Any] = {}
        _install_regenerate_stubs(monkeypatch, captured)

        await _run_regenerate(RegenerateIn(from_message_id=42, mode="regenerate", agents=["dsh"]))

        assert captured["user_message"] == _TASK

    @pytest.mark.asyncio
    async def test_continue_mode_ignores_review_feedback(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """续写不是重写：带上的 review_feedback 不能盖掉 continuation_prompt。"""
        captured: dict[str, Any] = {}
        _install_regenerate_stubs(monkeypatch, captured)

        await _run_regenerate(
            RegenerateIn(from_message_id=42, mode="continue", agents=["dsh"], review_feedback="[r2] 重写要求")
        )

        assert "已经写了一半的回答" in captured["user_message"]
        assert "评审意见" not in captured["user_message"]

    @pytest.mark.asyncio
    async def test_feedback_is_truncated_to_limit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict[str, Any] = {}
        _install_regenerate_stubs(monkeypatch, captured)

        await _run_regenerate(
            RegenerateIn(from_message_id=42, mode="regenerate", agents=["dsh"], review_feedback="评" * 6000)
        )

        suffix = captured["user_message"].split("[评审意见·请按此重写本栏回答]\n", 1)[1]
        assert len(suffix) == REVIEW_FEEDBACK_LIMIT
        assert REVIEW_FEEDBACK_LIMIT == 4000

    def test_review_feedback_defaults_to_empty(self) -> None:
        payload = RegenerateIn(from_message_id=1)

        assert payload.review_feedback == ""
        assert payload.mode == "regenerate"
