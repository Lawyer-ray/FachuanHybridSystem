"""「这个会话还有东西在后台跑」清单 + 子任务可查（``acp-contract.md`` C7 / C8）。

## 被测的四件事

1. ``services/background.py::collect_background`` 汇总三源（turn / subtask / task）：
   空会话给空清单 ``running=0``；在跑的才列（``succeeded`` 不列）；``running`` = 条数；
2. ``services/chat/detached.py::running_turns`` 只读快照：从 ``_running`` 注册表读，
   任务结束必须摘除登记（否则徽标上的 N 永远不归零）；
2b. ``services/running_registry.py``（ACP-v2 C13）：Redis 注册表的登记/列出/注销/
   僵尸清理，以及 ``collect_background`` 把它与本进程快照按 ``run_id`` 合并去重；
3. ``GET /agent/sessions/{id}/background`` 与相邻会话端点同鉴权：别人的会话 404；
4. ``session_service.list_sessions`` 未传 ``origin`` 时排除子会话（显式传能拿到），
   ``GET /agent/sessions/{id}/subtasks`` 返回裁剪后的 label / result_excerpt，含失败态。

全部离线：detached 轮次靠「往注册表塞一个真 ``DetachedTurn`` + 一个空转 task」覆盖，
**不起 pi 进程**、不调模型；子任务直接落库构造。
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from django.utils import timezone

from apps.agent.models import AgentSession, AgentSubtask
from apps.agent.services import background as background_mod
from apps.agent.services import event_bus, running_registry
from apps.agent.services.chat import detached
from apps.agent.services.running_registry import RUNNING_KEY
from apps.agent.services.session_service import create_session, list_sessions

TEST_PASSWORD = "x-test-12345678"  # pragma: allowlist secret
BASE = "/api/v1/agent/sessions"

#: 子任务 prompt / result 的构造长度：都远超裁剪线，才能证明「真的裁了」。
_LONG_PROMPT = "查" * 300
_LONG_RESULT = "结" * 900


def _make_lawyer(username: str) -> Any:
    """建一个律师账号（子任务 / 会话的归属人）。"""
    from apps.organization.models import LawFirm, Lawyer

    firm = LawFirm.objects.create(name=f"后台可见性所-{username}")
    return Lawyer.objects.create_user(username=username, password=TEST_PASSWORD, law_firm=firm)


def _make_user(username: str) -> tuple[Any, Any]:
    """建一个已登录的律师 + 客户端（与会话端点的真实鉴权路径一致）。"""
    from django.test import Client

    user = _make_lawyer(username)
    client = Client()
    client.force_login(user)
    return user, client


def _fake_turn(session_id: str, *, turn_no: int, agent: str = "pi") -> Any:
    """构造一个真 ``DetachedTurn``（不跑流程），只为验证快照的字段来源。"""
    return detached.DetachedTurn(
        session=SimpleNamespace(session_id=session_id),
        backend=SimpleNamespace(kind=agent),
        run_id=f"{session_id}:{agent}:{turn_no}",
        turn_no=turn_no,
        started=time.monotonic(),
    )


async def _register_turn(turn: Any) -> asyncio.Task[None]:
    """把一轮登记进 detached 注册表（等价于 ``hand_off`` 那两行），返回它在跑的任务。"""
    task = asyncio.ensure_future(asyncio.sleep(30))
    detached._running.add(task)
    detached._running_turns[task] = turn
    return task


async def _unregister_turn(task: asyncio.Task[None]) -> None:
    """还原本进程的全局注册表（用例之间不能串）。"""
    detached._running.discard(task)
    detached._running_turns.pop(task, None)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


class _FakeHashRedis:
    """只实现 ``running_registry`` 用到的 Redis hash 子集（同 ``test_event_replay_cursor``
    的手法：进程内 fake，**不连真实 Redis**；``hgetall`` 回 bytes，证明读路径真解了码）。"""

    def __init__(self) -> None:
        self.hashes: dict[str, dict[str, str]] = {}
        self.ttls: dict[str, int] = {}

    def hset(self, name: str, key: str, value: str) -> int:
        bucket = self.hashes.setdefault(name, {})
        is_new = 0 if key in bucket else 1
        bucket[key] = value
        return is_new

    def hdel(self, name: str, *keys: str) -> int:
        bucket = self.hashes.get(name, {})
        return sum(1 for key in keys if bucket.pop(key, None) is not None)

    def hgetall(self, name: str) -> dict[bytes, bytes]:
        return {field.encode(): value.encode() for field, value in self.hashes.get(name, {}).items()}

    def expire(self, name: str, ttl: int) -> bool:
        self.ttls[name] = int(ttl)
        return True


@pytest.fixture
def fake_running_redis(monkeypatch: pytest.MonkeyPatch) -> _FakeHashRedis:
    """让 ``running_registry`` 读到进程内 fake（它延迟 import ``raw_redis_client``）。"""
    fake = _FakeHashRedis()
    monkeypatch.setattr(event_bus, "raw_redis_client", lambda: fake)
    return fake


class TestRunningTurnsSnapshot:
    @pytest.mark.asyncio
    async def test_snapshot_reports_session_agent_and_answer_chars(self) -> None:
        """快照的每个字段都得能直接从 ``DetachedTurn`` 上取到（缺一个就是「看不见」）。"""
        turn = _fake_turn("sess-a", turn_no=3)
        turn.parts = ["你", "好", "呀"]
        task = await _register_turn(turn)
        try:
            snapshot = detached.running_turns()
        finally:
            await _unregister_turn(task)

        assert [item["run_id"] for item in snapshot] == ["sess-a:pi:3"]
        item = snapshot[0]
        assert item["session_id"] == "sess-a"
        assert item["agent"] == "pi"
        assert item["turn"] == 3
        assert item["answer_chars"] == 3
        # started_at 是墙钟 ISO（不是 monotonic）：前端要拿它算「已跑多久」
        started = datetime.fromisoformat(item["started_at"])
        assert abs((timezone.now() - started).total_seconds()) < 60

    @pytest.mark.asyncio
    async def test_forget_removes_the_turn_entry(self) -> None:
        """任务结束必须摘除登记——否则「后台还有 N 个在跑」会挂着已经结束的轮次。"""
        turn = _fake_turn("sess-b", turn_no=1)
        task = asyncio.ensure_future(asyncio.sleep(0))
        detached._running.add(task)
        detached._running_turns[task] = turn
        await task

        detached._forget(task)

        assert detached.running_turns() == []
        assert detached.running_tasks() == frozenset()
        assert turn.run_id == "sess-b:pi:1"  # 摘除只动注册表，不动这轮本身


class TestRunningRegistry:
    @pytest.mark.asyncio
    async def test_register_list_and_unregister_roundtrip(self, fake_running_redis: _FakeHashRedis) -> None:
        """登记 → 按会话列出（只列本会话、按开跑时刻升序）→ 注销。"""
        running_registry.register_turn("s1:pi:1", "s1", "pi", 1, "2026-01-02T03:04:05+00:00")
        running_registry.register_turn("s1:cline:2", "s1", "cline", 2, "2026-01-02T03:04:01+00:00")
        running_registry.register_turn("s2:pi:1", "s2", "pi", 1, "2026-01-02T03:04:03+00:00")

        mine = running_registry.list_turns("s1")

        assert [turn["run_id"] for turn in mine] == ["s1:cline:2", "s1:pi:1"]
        # 字段集就是合并进视图时用到的那几项（多存一个字段，未来一定要有人读它）
        assert mine[1] == {
            "run_id": "s1:pi:1",
            "session_id": "s1",
            "agent": "pi",
            "turn": 1,
            "started_at": "2026-01-02T03:04:05+00:00",
        }
        assert fake_running_redis.ttls[RUNNING_KEY] == running_registry.RUNNING_TTL_S == 3600

        running_registry.unregister_turn("s1:pi:1")

        assert [turn["run_id"] for turn in running_registry.list_turns("s1")] == ["s1:cline:2"]

    @pytest.mark.asyncio
    async def test_reap_stale_removes_only_expired_and_unparsable(
        self, fake_running_redis: _FakeHashRedis
    ) -> None:
        """进程被 kill 留下的僵尸条目要能清掉；还在跑的（即使很老）不许动。"""
        now = timezone.now()
        expired = (now - timedelta(seconds=running_registry.STALE_AFTER_S + 60)).isoformat()
        fresh = now.isoformat()
        running_registry.register_turn("s1:pi:1", "s1", "pi", 1, expired)
        running_registry.register_turn("s1:pi:2", "s1", "pi", 2, fresh)
        fake_running_redis.hashes[RUNNING_KEY]["garbage"] = "not-json"

        reaped = running_registry.reap_stale(now)

        assert reaped == 2
        assert [turn["run_id"] for turn in running_registry.list_turns("s1")] == ["s1:pi:2"]
        # 幂等：没有新僵尸时不再删任何东西（视图每次轮询都会顺手调一次）
        assert running_registry.reap_stale(now) == 0

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_collect_background_merges_registry_with_local_snapshot(
        self, fake_running_redis: _FakeHashRedis, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Redis ∪ 本进程快照按 ``run_id`` 去重：别的 worker 的轮次要算进 ``running``。"""
        session = await AgentSession.objects.acreate(title="跨 worker", origin="chat")
        session_id = str(session.session_id)
        # 时刻必须是真的「刚刚」：``collect_background`` 会顺手 reap 僵尸，而 35 分钟
        # 之前的条目按定义一定是尸体（detached 自己 30 分钟就超时收尾了）。
        now = timezone.now()
        local_started = (now - timedelta(seconds=4)).isoformat()
        worker_started = (now - timedelta(seconds=2)).isoformat()
        monkeypatch.setattr(
            background_mod,
            "running_turns",
            lambda: [
                {
                    "run_id": f"{session_id}:pi:2",
                    "session_id": session_id,
                    "agent": "pi",
                    "turn": 2,
                    "started_at": local_started,
                    "answer_chars": 5,
                }
            ],
        )
        # 同一轮两边都有（Redis 那份是更早的快照），另一轮只有别的 worker 才有
        running_registry.register_turn(
            f"{session_id}:pi:2", session_id, "pi", 2, (now - timedelta(seconds=6)).isoformat()
        )
        running_registry.register_turn(f"{session_id}:cline:7", session_id, "cline", 7, worker_started)

        snapshot = await background_mod.collect_background(session)

        turns = [item for item in snapshot["items"] if item["kind"] == "turn"]
        assert [item["id"] for item in turns] == [f"{session_id}:pi:2", f"{session_id}:cline:7"]
        assert snapshot["running"] == len(snapshot["items"]) == 2
        # 去重时保留本进程那条（内存里的最新值），形状仍是契约里那六个字段
        assert turns[0]["started_at"] == local_started
        assert set(turns[0]) == {"kind", "id", "label", "status", "agent", "started_at"}
        assert turns[1]["label"] == "cline 第 7 轮（断线续跑）"


class TestCollectBackground:
    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_chat_session_without_work_is_empty(self) -> None:
        """没有任何后台工作的普通会话：空清单 + ``running=0``（前端据此不渲染）。"""
        session = await AgentSession.objects.acreate(title="空会话", origin="chat")

        snapshot = await background_mod.collect_background(session)

        assert snapshot == {"session_id": str(session.session_id), "items": [], "running": 0}

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_queued_subtask_labels_with_prompt_prefix(self) -> None:
        session = await AgentSession.objects.acreate(title="派了子任务", origin="chat")
        subtask = await AgentSubtask.objects.acreate(
            parent_session=session,
            prompt=_LONG_PROMPT,
            status=AgentSubtask.Status.QUEUED,
        )

        snapshot = await background_mod.collect_background(session)

        assert snapshot["running"] == 1
        item = snapshot["items"][0]
        assert item["kind"] == "subtask"
        assert item["id"] == str(subtask.subtask_id)
        assert item["label"] == _LONG_PROMPT[: background_mod.SUBTASK_LABEL_CHARS]
        assert len(item["label"]) == background_mod.SUBTASK_LABEL_CHARS
        assert item["status"] == "queued"
        assert item["started_at"].startswith(str(subtask.created_at.year))

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_finished_subtask_is_not_background_work(self) -> None:
        """已结束的子任务不算「在后台跑」：列进去徽标就永远不归零。"""
        session = await AgentSession.objects.acreate(title="子任务跑完了", origin="chat")
        await AgentSubtask.objects.acreate(
            parent_session=session,
            prompt="查判例",
            status=AgentSubtask.Status.SUCCEEDED,
            result="结论",
        )

        assert (await background_mod.collect_background(session))["items"] == []

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    @pytest.mark.parametrize("task_state", [AgentSession.TaskState.QUEUED, AgentSession.TaskState.RUNNING])
    async def test_task_session_reports_kind_task(self, task_state: str) -> None:
        """任务式会话排队/运行中都要出现在清单里（``queued`` 也得让用户知道有人在等）。"""
        session = await AgentSession.objects.acreate(
            title="梳理全部材料",
            origin="task",
            task_state=task_state,
            task_id="dq-task-1",
        )

        snapshot = await background_mod.collect_background(session)

        assert [item["kind"] for item in snapshot["items"]] == ["task"]
        item = snapshot["items"][0]
        assert item["id"] == "dq-task-1"
        assert item["status"] == task_state
        assert item["label"] == "梳理全部材料"

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_running_turn_only_for_its_own_session(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """同进程里可能有多个会话在续跑：只报本会话那一轮（否则每条会话都显示别人的活）。"""
        own = await AgentSession.objects.acreate(title="本会话", origin="chat")
        other = await AgentSession.objects.acreate(title="别的会话", origin="chat")
        monkeypatch.setattr(
            background_mod,
            "running_turns",
            lambda: [
                {
                    "run_id": f"{own.session_id}:pi:3",
                    "session_id": str(own.session_id),
                    "agent": "pi",
                    "turn": 3,
                    "started_at": "2026-01-02T03:04:05+00:00",
                    "answer_chars": 120,
                },
                {
                    "run_id": f"{other.session_id}:pi:1",
                    "session_id": str(other.session_id),
                    "agent": "pi",
                    "turn": 1,
                    "started_at": "2026-01-02T03:04:06+00:00",
                    "answer_chars": 0,
                },
            ],
        )

        snapshot = await background_mod.collect_background(own)

        assert snapshot["running"] == 1
        item = snapshot["items"][0]
        assert item["kind"] == "turn"
        assert item["id"] == f"{own.session_id}:pi:3"
        assert item["label"] == "pi 第 3 轮（断线续跑）"
        assert item["status"] == "running"
        assert item["agent"] == "pi"
        assert item["started_at"] == "2026-01-02T03:04:05+00:00"

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_running_counts_every_source(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """``running`` 必须等于 ``len(items)``：徽标说 2、展开只有 1 条是最糟的错法。"""
        session = await AgentSession.objects.acreate(title="三源齐活", origin="task", task_state="running")
        await AgentSubtask.objects.acreate(parent_session=session, prompt="查判例", status=AgentSubtask.Status.RUNNING)
        monkeypatch.setattr(
            background_mod,
            "running_turns",
            lambda: [
                {
                    "run_id": f"{session.session_id}:pi:2",
                    "session_id": str(session.session_id),
                    "agent": "pi",
                    "turn": 2,
                    "started_at": "2026-01-02T03:04:05+00:00",
                    "answer_chars": 10,
                }
            ],
        )

        snapshot = await background_mod.collect_background(session)

        assert [item["kind"] for item in snapshot["items"]] == ["turn", "subtask", "task"]
        assert snapshot["running"] == len(snapshot["items"]) == 3


class TestBackgroundEndpoint:
    @pytest.mark.django_db
    def test_owner_sees_items(self) -> None:
        user, client = _make_user("bg-owner")
        session = AgentSession.objects.create(title="跑着", origin="chat", user=user)
        subtask = AgentSubtask.objects.create(
            parent_session=session,
            prompt="查判例",
            status=AgentSubtask.Status.RUNNING,
        )

        response = client.get(f"{BASE}/{session.session_id}/background")

        assert response.status_code == 200, response.content.decode("utf-8", "ignore")
        body = response.json()
        assert body["session_id"] == str(session.session_id)
        assert body["running"] == 1
        item = body["items"][0]
        # 字段集就是契约：多一个少一个前端都要改
        assert set(item) == {"kind", "id", "label", "status", "agent", "started_at"}
        assert item["kind"] == "subtask"
        assert item["id"] == str(subtask.subtask_id)
        assert item["label"] == "查判例"
        assert item["status"] == "running"
        assert item["agent"] == ""
        # 时刻按瞬时比较：接口按激活时区序列化（+08:00），内存对象是 UTC（+00:00）
        assert datetime.fromisoformat(item["started_at"]) == subtask.created_at

    @pytest.mark.django_db
    def test_other_users_session_is_404(self) -> None:
        """别人的会话必须 404（不是 403）：连「这个 id 存在」都不该泄露。"""
        owner, owner_client = _make_user("bg-owner-2")
        session = AgentSession.objects.create(title="别人的", origin="chat", user=owner)
        _, intruder = _make_user("bg-intruder")

        response = intruder.get(f"{BASE}/{session.session_id}/background")
        assert response.status_code == 404
        # 不只看状态码：响应体里**不许**出现这位会话的任何东西（标题、条目清单）。
        # 单看 404 无法区分「按归属拒绝」与「路由/参数坏了」——下面那条正向断言才是对照。
        assert session.title not in response.content.decode()
        assert "items" not in response.json()
        # 对照：owner 本人看同一个 id 是 200（证明 404 是归属判定的结论，不是坏路由）
        assert owner_client.get(f"{BASE}/{session.session_id}/background").json()["running"] == 0

    def test_requires_auth(self, api_client: Any) -> None:
        response = api_client.get(f"{BASE}/{uuid.uuid4()}/background")
        assert response.status_code in (401, 403)
        # 未登录不能拿到任何会话内容：响应体里不能有清单字段
        assert "items" not in response.json()


@pytest.mark.django_db(transaction=True)
class TestSessionListHidesSubtask:
    @pytest.mark.asyncio
    async def test_default_list_excludes_subtask_sessions(self) -> None:
        """不传 ``origin`` 时子会话不出现（一次调研能刷出 N 条无头会话）。"""
        from asgiref.sync import sync_to_async

        lawyer = await sync_to_async(_make_lawyer)("list-default")
        await create_session(title="对话", user_id=lawyer.pk, origin="chat")
        await create_session(title="调研子会话", user_id=lawyer.pk, origin="subtask")

        titles = [s.title for s in await list_sessions(user_id=lawyer.pk, limit=50)]

        assert titles == ["对话"]

    @pytest.mark.asyncio
    async def test_explicit_origin_subtask_lists_them(self) -> None:
        """显式要子会话就照给（审计「这次调研到底查了什么」要靠它）。"""
        from asgiref.sync import sync_to_async

        lawyer = await sync_to_async(_make_lawyer)("list-explicit")
        await create_session(title="对话", user_id=lawyer.pk, origin="chat")
        await create_session(title="调研子会话", user_id=lawyer.pk, origin="subtask")

        titles = [s.title for s in await list_sessions(user_id=lawyer.pk, limit=50, origin="subtask")]

        assert titles == ["调研子会话"]


class TestSubtaskEndpoint:
    @pytest.mark.django_db
    def test_returns_trimmed_label_and_result_excerpt(self) -> None:
        """``label = prompt[:120]``、``result_excerpt = result[:400]``，失败的也在清单里。"""
        user, client = _make_user("subtask-api")
        session = AgentSession.objects.create(title="派了子任务", origin="chat", user=user)
        AgentSubtask.objects.create(
            parent_session=session,
            prompt=_LONG_PROMPT,
            status=AgentSubtask.Status.SUCCEEDED,
            result=_LONG_RESULT,
            tokens=1234,
            duration_ms=5678,
        )
        AgentSubtask.objects.create(
            parent_session=session,
            prompt="这次挂了",
            status=AgentSubtask.Status.FAILED,
            error="boom",
        )

        response = client.get(f"{BASE}/{session.session_id}/subtasks")

        assert response.status_code == 200, response.content.decode("utf-8", "ignore")
        rows = {row["status"]: row for row in response.json()}
        succeeded = rows["succeeded"]
        assert succeeded["label"] == _LONG_PROMPT[:120]
        assert succeeded["result_excerpt"] == _LONG_RESULT[:400]
        assert succeeded["tokens"] == 1234
        assert succeeded["duration_ms"] == 5678
        assert succeeded["kind"] == AgentSubtask.Kind.RESEARCH
        assert succeeded["finished_at"] == ""  # 未结束不编造时间
        failed = rows["failed"]
        assert failed["result_excerpt"] == ""
        assert failed["status"] == "failed"

    @pytest.mark.django_db
    def test_limit_over_50_is_422(self) -> None:
        """``limit`` 上限 50 是**入口**契约（``Query(le=50)``）：越界 422，不是静默截断。

        旧口径只有服务层 ``_bounded(limit, 50)`` 这一道静默截断：``?limit=999`` 拿回 50 条
        （这个 fixture 里只有 3 条，所以是 3 条）却以为要到了 999 条，而 ``openapi.json`` 里
        连 ``maximum`` 都没有——前端按它写分页永远不会报错。现在只写在 docstring 里的上限
        变成了真契约。
        """
        user, client = _make_user("subtask-api-limit")
        session = AgentSession.objects.create(title="很多子任务", origin="chat", user=user)
        for index in range(3):
            AgentSubtask.objects.create(parent_session=session, prompt=f"第 {index} 个", status="succeeded")

        assert len(client.get(f"{BASE}/{session.session_id}/subtasks?limit=2").json()) == 2
        # 边界值 50 仍然合法（只有越界才拒），否则这道闸会把正常的历史长会话也拦下来
        assert client.get(f"{BASE}/{session.session_id}/subtasks?limit=50").status_code == 200
        over = client.get(f"{BASE}/{session.session_id}/subtasks?limit=999")
        assert over.status_code == 422, over.content.decode("utf-8", "ignore")

    @pytest.mark.django_db
    def test_other_users_session_is_404(self) -> None:
        owner, owner_client = _make_user("subtask-owner")
        session = AgentSession.objects.create(title="别人的", origin="chat", user=owner)
        _, intruder = _make_user("subtask-intruder")
        AgentSubtask.objects.create(parent_session=session, prompt="别人的子任务", status="succeeded")

        response = intruder.get(f"{BASE}/{session.session_id}/subtasks")
        assert response.status_code == 404
        # 子任务正文一个字都不许漏（404 的 body 里出现 prompt 就是事故）
        assert "别人的子任务" not in response.content.decode()
        # 对照：owner 本人拿得到，且裁剪字段在
        rows = owner_client.get(f"{BASE}/{session.session_id}/subtasks").json()
        assert [row["label"] for row in rows] == ["别人的子任务"]
