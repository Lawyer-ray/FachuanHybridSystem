"""消息幂等键（C4）与 ``done.message_id``（C3）。

两件事都关于「同一条用户消息 / 刚跑完的那条回答」：

1. **幂等键**：同一次发送的重试复用同一个键，服务端凭
   ``(session, role, idempotency_key)`` 的**数据库部分唯一索引**判重——第二次提交
   不再建一轮（不调后端、不落 ``AgentRun``），只回一帧 ``code=duplicate_message``。
   判据必须落在数据库上：两个 worker 同时收到同一次重试时，服务层的「先查后写」
   两边都会查空，于是插两条、跑两遍、付两次钱。
2. **``done.message_id``**：``DoneEvent`` 契约早就声明了这个字段，运行时却一直
   没发，于是前端刚跑完的回答拿不到库主键——评分与「继续生成」在刷新本会话之前
   是灰的。顺序是硬的：**先落库拿到主键，再发 done**。

全部离线：注册表注入假后端（``stream()`` 吐预置事件），不调模型、不起子进程。
数据库用 ``django_db(transaction=True)``：断言里要看提交后的行数，而「同键直插
第二次」必须真的触到约束（非事务型用例的 atomic 包裹会把 ``IntegrityError``
升级成整条用例不可用）。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from typing import Any

import pytest
from django.db import IntegrityError

from apps.agent.backends import BackendCapabilities, RunContext, register
from apps.agent.backends import registry as registry_module
from apps.agent.errors import DuplicateMessageError
from apps.agent.models import AgentMessage, AgentRun, AgentSession
from apps.agent.schemas.session_schemas import MessageIn
from apps.agent.services.chat import budget, multi
from apps.agent.services.chat import stream as stream_module

#: 非真实 kind：真后端注册回注册表后 ``pick_secondary`` / ``get_backend`` 会挑到
#: 它们并真的去连网关（见 ``test_dual_stream`` 的同款说明）。
PRIMARY = "fake-idem-primary"
SECONDARY = "fake-idem-secondary"

_CAPS = BackendCapabilities(
    streaming=True,
    tool_calls=False,
    approval=False,
    compaction=False,
    steer=False,
)

#: ``crypto.randomUUID()`` 的真实形态（前端就是这么生成键的）。
REAL_UUID = "6f1c2d9e-3a4b-4c5d-8e9f-0a1b2c3d4e5f"


class _FakeBackend:
    """按脚本吐事件的假后端，并记下 ``stream()`` 被调了几次。

    ``stream_calls`` 是「重复提交到底有没有真的花一次推理」的唯一证据：只看
    ``AgentRun`` 条数不够——那一行是在 ``finally`` 里写的，而重复提交应当**连
    ``try`` 都不进**。
    """

    capabilities = _CAPS

    def __init__(self, kind: str, script: list[dict[str, Any]]) -> None:
        self.kind = kind
        self._script = script
        self.stream_calls = 0

    def stream(self, ctx: RunContext) -> AsyncGenerator[dict[str, Any] | None, None]:
        return self._stream(ctx)

    async def _stream(self, ctx: RunContext) -> AsyncGenerator[dict[str, Any] | None, None]:
        self.stream_calls += 1
        for item in self._script:
            # 与真实后端同形：每读一条输出就让出一次控制权，且每帧补齐
            # ``agent`` / ``run_id``（见 pi_backend 的转发处）。
            await asyncio.sleep(0)
            yield {**item, "agent": self.kind, "run_id": ctx.run_id}


def _ok_script(text: str) -> list[dict[str, Any]]:
    """一轮成功后端的脚本（delta → usage）。**不含 done**：收尾帧由编排层发。"""
    return [{"type": "delta", "content": text}, {"type": "usage", "input_tokens": 10, "output_tokens": 5}]


@pytest.fixture(autouse=True)
def _isolated_registry(monkeypatch: pytest.MonkeyPatch) -> Any:
    """注册表与 aux 计数都是进程内全局状态：每条用例前后清空。

    ``ensure_registered`` 必须先按引用点替换（两个模块都用 ``from ... import``
    取了本地名），否则 ``stream_chat`` 入口会把真实的 ``pi`` / ``dsh`` 补回注册表。
    """
    registry_module.clear()
    budget._budget.reset()
    monkeypatch.setattr(stream_module, "ensure_registered", lambda: None)
    monkeypatch.setattr(multi, "ensure_registered", lambda: None)
    monkeypatch.delenv("FACHUAN_AGENT_AUX_SLOTS", raising=False)
    monkeypatch.delenv("FACHUAN_AGENT_AUX_RATIO", raising=False)
    yield
    registry_module.clear()
    budget._budget.reset()


async def _make_session(title: str, agent_kind: str = PRIMARY) -> AgentSession:
    return await AgentSession.objects.acreate(title=title, agent_kind=agent_kind)


async def _count(session: AgentSession, role: str) -> int:
    return await AgentMessage.objects.filter(session=session, role=role).acount()


class TestMessageInNormalization:
    """``MessageIn.idempotency_key``：合法键原样进、非法键归一成空串（**不报错**）。"""

    def test_real_uuid_passes_through(self) -> None:
        assert MessageIn(message="q", idempotency_key=REAL_UUID).idempotency_key == REAL_UUID

    def test_boundary_length_is_kept(self) -> None:
        """64 = ``AgentMessage.idempotency_key`` 的列宽，正好装得下。"""
        key = "a" * 64
        assert MessageIn(message="q", idempotency_key=key).idempotency_key == key

    @pytest.mark.parametrize(
        "raw",
        [
            "a" * 65,  # 超列宽：写进库会被拒/截断，去重反而变成 500
            "有中文的键",
            "带 空格 的键",
            "带/斜杠",
            123,  # 非字符串：pydantic 的 str 校验会直接 422
            None,
        ],
    )
    def test_illegal_key_becomes_empty_string(self, raw: Any) -> None:
        """非法键 = 不去重（老客户端行为），而不是把整条消息变成一个 422。

        去重是**增强项**：一个写坏的 key 不该让律师完全发不出消息。
        """
        assert MessageIn(message="q", idempotency_key=raw).idempotency_key == ""


class TestRecordUserMessageReturnsInserted:
    """``record_user_message`` 的返回值 = 「本次是否真的新插了一条用户消息」。"""

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_same_key_second_call_returns_false_and_keeps_one_row(self) -> None:
        session = await _make_session("幂等-同键")

        first = await stream_module.record_user_message(session, "合同有效吗", turn_no=1, idempotency_key=REAL_UUID)
        second = await stream_module.record_user_message(session, "合同有效吗", turn_no=1, idempotency_key=REAL_UUID)

        assert (first, second) == (True, False)
        # 只落一条：两条一样的提问会让历史回放看起来像「律师问了两遍」
        assert await _count(session, AgentMessage.Role.USER) == 1

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_empty_key_never_dedupes(self) -> None:
        """空键 = 老客户端 / 后台任务：两次都真插，与引入幂等前的行为逐字一致。"""
        session = await _make_session("幂等-空键")

        first = await stream_module.record_user_message(session, "同一句话", turn_no=1)
        second = await stream_module.record_user_message(session, "同一句话", turn_no=2)

        assert (first, second) == (True, True)
        assert await _count(session, AgentMessage.Role.USER) == 2

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_same_key_in_another_session_is_not_a_duplicate(self) -> None:
        """键只在**一个会话内**唯一：两个会话各自用同一个 UUID 都该落库。"""
        first_session = await _make_session("幂等-会话甲")
        second_session = await _make_session("幂等-会话乙")

        first = await stream_module.record_user_message(first_session, "问", turn_no=1, idempotency_key=REAL_UUID)
        second = await stream_module.record_user_message(second_session, "问", turn_no=1, idempotency_key=REAL_UUID)

        assert (first, second) == (True, True)

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_db_constraint_rejects_direct_duplicate_insert(self) -> None:
        """契约的权威判据在数据库上：绕过服务层直插同键也必须被拒。

        这条用例守的是「迁移里的部分唯一索引真的建出来了」——服务层的
        ``aexists`` 即使被删掉，重复也不会静默通过。
        """
        session = await _make_session("幂等-约束")
        await AgentMessage.objects.acreate(
            session=session,
            role=AgentMessage.Role.USER,
            content="第一条",
            idempotency_key=REAL_UUID,
        )

        with pytest.raises(IntegrityError):
            await AgentMessage.objects.acreate(
                session=session,
                role=AgentMessage.Role.USER,
                content="第二条",
                idempotency_key=REAL_UUID,
            )

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_constraint_allows_many_empty_keys(self) -> None:
        """条件是 ``idempotency_key > ''``：空键行可以有任意多条（否则老客户端全挂）。"""
        session = await _make_session("幂等-空键多行")
        for _ in range(3):
            await AgentMessage.objects.acreate(session=session, role=AgentMessage.Role.USER, content="问")

        assert await _count(session, AgentMessage.Role.USER) == 3


class TestDuplicateSubmissionDoesNotStartARun:
    """重复提交：不调后端、不落 ``AgentRun``，只回一帧 ``duplicate_message``。"""

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_stream_chat_duplicate_yields_one_frame_and_skips_backend(self) -> None:
        backend = _FakeBackend(PRIMARY, _ok_script("完整回答"))
        register(backend)
        session = await _make_session("幂等-单栏")

        first = [
            e
            async for e in stream_module.stream_chat(
                session=session, user_message="合同有效吗", idempotency_key=REAL_UUID
            )
        ]
        calls_after_first = backend.stream_calls
        second = [
            e
            async for e in stream_module.stream_chat(
                session=session, user_message="合同有效吗", idempotency_key=REAL_UUID
            )
        ]

        # 第二轮只有这一帧：这一轮根本没开始，所以没有 meta / activity / done
        assert [e["type"] for e in second] == ["error"]
        assert second[0]["code"] == "duplicate_message"
        assert second[0]["scope"] == "request"
        assert second[0]["agent"] == PRIMARY
        # 文案由 ``errors.py`` 单一来源给出（前端不抠中文，但律师要看到「等结果」）
        assert second[0]["message"] == DuplicateMessageError.default_message

        assert [e["type"] for e in first][-1] == "done", "第一轮必须正常收尾"
        assert backend.stream_calls == calls_after_first == 1, "重复提交又跑了一次推理"
        assert await _count(session, AgentMessage.Role.USER) == 1
        assert await _count(session, AgentMessage.Role.ASSISTANT) == 1
        assert await AgentRun.objects.filter(session=session).acount() == 1

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_stream_multi_duplicate_yields_one_frame_before_any_lane(self) -> None:
        """多栏同样在**订阅总线、分 key、起栏之前**就返回。"""
        register(_FakeBackend(PRIMARY, _ok_script("主答正文")))
        register(_FakeBackend(SECONDARY, _ok_script("次答正文")))
        session = await _make_session("幂等-多栏")
        specs = [multi.AgentSpec(PRIMARY), multi.AgentSpec(SECONDARY)]

        async def _run() -> list[dict[str, Any]]:
            return [
                e
                async for e in multi.stream_multi(
                    session=session, user_message="合同有效吗", specs=specs, idempotency_key=REAL_UUID
                )
            ]

        first = await _run()
        second = await _run()

        assert [e["type"] for e in first].count("done") == 2, "第一轮两栏各一个 done"
        assert [e["type"] for e in second] == ["error"]
        assert second[0]["code"] == "duplicate_message"
        # 带 agent：前端才知道该把这一句挂到哪一栏（多栏路径靠它分流）
        assert second[0]["agent"] == PRIMARY
        assert await _count(session, AgentMessage.Role.USER) == 1
        assert await AgentRun.objects.filter(session=session).acount() == 2, "重复提交不该多出运行记录"


class TestDoneCarriesMessageId:
    """``done.message_id`` = 本轮落库的助手消息主键（拿不到为 ``None``）。"""

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_single_lane_done_points_at_the_persisted_row(self) -> None:
        register(_FakeBackend(PRIMARY, _ok_script("完整回答")))
        session = await _make_session("done-单栏")

        events = [e async for e in stream_module.stream_chat(session=session, user_message="合同有效吗")]

        done = next(e for e in events if e["type"] == "done")
        rows = [m async for m in AgentMessage.objects.filter(session=session, role=AgentMessage.Role.ASSISTANT)]
        assert len(rows) == 1
        # 先落库、再发 done：主键必须是真实存在的那一行（前端据此评分 / 续写）
        assert done["message_id"] == rows[0].pk

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_done_message_id_is_none_when_nothing_was_persisted(self) -> None:
        """后端一个字都没出（秒退 / 空回答）：填 ``None``，**不编造** id。"""
        register(_FakeBackend(PRIMARY, []))
        session = await _make_session("done-空回答")

        events = [e async for e in stream_module.stream_chat(session=session, user_message="合同有效吗")]

        done = next(e for e in events if e["type"] == "done")
        assert done["message_id"] is None
        assert await _count(session, AgentMessage.Role.ASSISTANT) == 0

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_each_lane_done_points_at_its_own_row(self) -> None:
        """多栏：每栏的 done 指自己那一条（指错会让评分写到邻栏头上）。"""
        register(_FakeBackend(PRIMARY, _ok_script("主答正文")))
        register(_FakeBackend(SECONDARY, _ok_script("次答正文")))
        session = await _make_session("done-多栏")

        events = [
            e
            async for e in multi.stream_multi(
                session=session, user_message="合同有效吗", specs=[multi.AgentSpec(PRIMARY), multi.AgentSpec(SECONDARY)]
            )
        ]

        dones = {e["agent"]: e for e in events if e["type"] == "done"}
        rows = {
            m.agent_kind: m
            async for m in AgentMessage.objects.filter(session=session, role=AgentMessage.Role.ASSISTANT)
        }
        assert set(dones) == {PRIMARY, SECONDARY}
        assert dones[PRIMARY]["message_id"] == rows[PRIMARY].pk
        assert dones[SECONDARY]["message_id"] == rows[SECONDARY].pk
