"""文书识别 stale reaper 的单测（2026-12 新增）。

## 这批用例锁住什么

识别任务被 worker 中途丢弃（watchfiles 重启 / OOM / 发布）后会永远停在
`processing`：没有异常、没有 `error_message`，律师侧只能一直转圈。
`services/recovery.py` 负责把停留过久的 `processing` 标成 `failed`，本文件锁住
它的三条底线：

1. **不误杀在跑的**：刚启动 / 阈值内的 `processing` 一行都不动；
2. **真卡死的收敛掉**：超过阈值的 `processing` 变 `failed` + `finished_at` +
   人话 `error_message`；没有 `started_at` 的老行退回 `created_at` 判定；
3. **终态绝不碰**：`success` / `failed` / `pending` 无论多老都不动（成功即成功，
   重跑会覆盖律师可能已确认的日期候选）。

另外锁住调度注册：幂等（app ready 每次启动都会调一次）且失败不外抛
（ready() 里抛出会让整个 app 加载失败）。

用例尽量走真实 ORM（`django_db`）而不是替身：这三条底线的全部内容就是
「SQL 条件与落库字段对不对」，替身只能验证管道、验证不了语义。
调度注册用替身，避免为一条 `Schedule` 记录引入真实表依赖。
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from django.db import OperationalError
from django.utils import timezone

from apps.document_recognition.models import DocumentRecognitionStatus, DocumentRecognitionTask
from apps.document_recognition.services import recovery
from apps.document_recognition.services.recovery import (
    DEFAULT_STALE_SECONDS,
    STALE_REAPER_FUNC,
    STALE_REAPER_INTERVAL_MINUTES,
    STALE_REAPER_SCHEDULE_NAME,
    STALE_SECONDS_ENV,
    register_stale_reaper_schedule,
    resolve_stale_seconds,
    run_stale_reaper_sweep,
    sweep_stale_tasks,
)


def _task(
    *,
    status: str = DocumentRecognitionStatus.PROCESSING,
    started_ago: int | None = None,
    created_ago: int | None = None,
    finished_ago: int | None = None,
) -> DocumentRecognitionTask:
    """建一行识别任务；`created_ago` 用 UPDATE 覆盖 `auto_now_add`。"""
    now = timezone.now()
    task = DocumentRecognitionTask.objects.create(
        file_path="/tmp/stale.pdf",
        original_filename="stale.pdf",
        status=status,
        started_at=None if started_ago is None else now - timedelta(seconds=started_ago),
        finished_at=None if finished_ago is None else now - timedelta(seconds=finished_ago),
    )
    if created_ago is not None:
        DocumentRecognitionTask.objects.filter(id=task.id).update(created_at=now - timedelta(seconds=created_ago))
        task.refresh_from_db()
    return task


class TestResolveStaleSeconds:
    """阈值解析不依赖数据库。"""

    def test_默认是1200秒_即硬超时600的两倍(self) -> None:
        assert DEFAULT_STALE_SECONDS == 1200

    def test_环境变量可覆盖(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(STALE_SECONDS_ENV, "300")
        assert resolve_stale_seconds() == 300

    @pytest.mark.parametrize("raw", ["abc", "0", "-5", "  "])
    def test_非法值回退默认值(self, monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
        # 「0 秒即判死」会把所有在跑的识别任务整批标失败，必须回退而不是照单全收
        monkeypatch.setenv(STALE_SECONDS_ENV, raw)
        assert resolve_stale_seconds() == DEFAULT_STALE_SECONDS


@pytest.mark.django_db
class TestSweepStaleTasks:
    def test_活跃任务不被误杀(self) -> None:
        task = _task(started_ago=60)

        result = sweep_stale_tasks()

        task.refresh_from_db()
        assert task.status == DocumentRecognitionStatus.PROCESSING
        assert task.finished_at is None
        assert result["reaped"] == 0
        assert result["scanned"] == 0

    def test_超时的processing标为failed并写人话原因(self) -> None:
        task = _task(started_ago=DEFAULT_STALE_SECONDS + 60)

        result = sweep_stale_tasks()

        task.refresh_from_db()
        assert task.status == DocumentRecognitionStatus.FAILED
        assert task.finished_at is not None
        # 律师要能从 error_message 看出「为什么自己失败了」和下一步做什么
        assert "重跑" in task.error_message
        assert str(DEFAULT_STALE_SECONDS) in task.error_message
        assert task.notification_sent is False
        assert result["scanned"] == 1
        assert result["reaped"] == 1
        assert result["reaped_task_ids"] == [int(task.id)]

    def test_没有started_at时退回created_at判死(self) -> None:
        # 老数据 / 异常行没有 started_at：不退回 created_at 就永远漏在 processing
        task = _task(started_ago=None, created_ago=DEFAULT_STALE_SECONDS + 60)

        result = sweep_stale_tasks()

        task.refresh_from_db()
        assert task.status == DocumentRecognitionStatus.FAILED
        assert result["reaped_task_ids"] == [int(task.id)]

    def test_没有started_at且刚创建的不判死(self) -> None:
        task = _task(started_ago=None, created_ago=30)

        result = sweep_stale_tasks()

        task.refresh_from_db()
        assert task.status == DocumentRecognitionStatus.PROCESSING
        assert result["reaped"] == 0

    def test_终态与排队中一律不动(self) -> None:
        old = DEFAULT_STALE_SECONDS + 600
        success = _task(status=DocumentRecognitionStatus.SUCCESS, started_ago=old, finished_ago=old)
        failed = _task(status=DocumentRecognitionStatus.FAILED, started_ago=old, finished_ago=old)
        pending = _task(status=DocumentRecognitionStatus.PENDING, started_ago=None, created_ago=old)

        result = sweep_stale_tasks()

        for task in (success, failed, pending):
            task.refresh_from_db()
        # 成功任务即使很老也不能被改：改掉会诱导重跑、覆盖律师已确认的日期候选
        assert success.status == DocumentRecognitionStatus.SUCCESS
        assert success.finished_at is not None
        assert "重跑" not in success.error_message
        assert failed.status == DocumentRecognitionStatus.FAILED
        assert "重跑" not in failed.error_message
        assert pending.status == DocumentRecognitionStatus.PENDING
        assert pending.finished_at is None
        assert result["reaped"] == 0

    def test_幂等_第二轮不再重复处理(self) -> None:
        task = _task(started_ago=DEFAULT_STALE_SECONDS + 60)

        first = sweep_stale_tasks()
        second = sweep_stale_tasks()

        assert first["reaped"] == 1
        assert second["reaped"] == 0
        assert second["scanned"] == 0
        assert DocumentRecognitionTask.objects.get(id=task.id).status == DocumentRecognitionStatus.FAILED

    def test_环境变量阈值生效(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(STALE_SECONDS_ENV, "60")
        task = _task(started_ago=300)  # 远小于默认 1200、远大于覆盖后的 60

        result = sweep_stale_tasks()

        task.refresh_from_db()
        assert task.status == DocumentRecognitionStatus.FAILED
        assert result["reaped"] == 1

    def test_扫描到落库之间状态已变时不覆盖(self) -> None:
        """人工重跑/任务自己跑完与巡检撞车时，条件 UPDATE 更新 0 行、不覆盖新状态。"""
        task = _task(started_ago=DEFAULT_STALE_SECONDS + 60)

        class _RacingQueryset:
            """模拟「刚扫出来，任务就被别人置成 success」的竞态。"""

            def __init__(self) -> None:
                self.updates = 0

            def filter(self, *_args: Any, **_kwargs: Any) -> _RacingQueryset:
                return self

            def update(self, **_kwargs: Any) -> int:
                self.updates += 1
                return 0

            def __iter__(self) -> Any:
                return iter([task])

        racing = _RacingQueryset()
        result = sweep_stale_tasks(queryset=racing, stale_seconds=60)

        assert racing.updates == 1
        assert result["reaped"] == 0
        assert result["reaped_task_ids"] == []


class _FakeScheduleService:
    """`ScheduleQueryService` 替身：记录建了哪些调度，不碰真实调度表。"""

    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []
        self.existing: set[str] = set()

    def schedule_exists(self, name: str) -> bool:
        return name in self.existing

    def create_interval_schedule(self, *, func: str, name: str, minutes: int) -> None:
        self.created.append({"func": func, "name": name, "minutes": minutes})
        self.existing.add(name)


class TestScheduleRegistration:
    def test_重复注册只建一条(self) -> None:
        """app ready 每次进程启动都会调一次，不幂等就会越积越多。"""
        fake = _FakeScheduleService()
        with patch("apps.core.tasking.ScheduleQueryService", return_value=fake):
            register_stale_reaper_schedule()
            register_stale_reaper_schedule()
            register_stale_reaper_schedule()

        assert len(fake.created) == 1
        entry = fake.created[0]
        assert entry["name"] == STALE_REAPER_SCHEDULE_NAME
        assert entry["func"] == STALE_REAPER_FUNC
        assert entry["minutes"] == STALE_REAPER_INTERVAL_MINUTES

    def test_巡检间隔在5到10分钟之间(self) -> None:
        # 阈值 20 分钟决定了扫描频率的下界：扫得更勤没有意义，更稀疏则恢复延迟过长
        assert 5 <= STALE_REAPER_INTERVAL_MINUTES <= 10

    def test_入口路径指向本模块的定时入口(self) -> None:
        assert STALE_REAPER_FUNC == "apps.document_recognition.services.recovery.run_stale_reaper_sweep"

    def test_注册失败不抛出(self) -> None:
        """ready() 阶段数据库可能未就绪；抛了会让整个 app 加载失败。"""

        class _Boom:
            def schedule_exists(self, _name: str) -> bool:
                raise OperationalError("db not ready")

        with patch("apps.core.tasking.ScheduleQueryService", return_value=_Boom()):
            # 成功时同样返回 None：关键是没抛异常（零断言用例会被质量棘轮计数）
            assert register_stale_reaper_schedule() is None

    def test_定时入口会调用巡检(self) -> None:
        with patch.object(recovery, "sweep_stale_tasks", return_value={"scanned": 0, "reaped": 0}) as sweep:
            result = run_stale_reaper_sweep()

        sweep.assert_called_once()
        assert result["reaped"] == 0

    def test_定时入口不外抛异常(self) -> None:
        """后台定时任务抛异常只会让 Django-Q 记一条失败并反复重试同一轮扫描。"""
        with patch.object(recovery, "sweep_stale_tasks", side_effect=OperationalError("db down")):
            result = run_stale_reaper_sweep()

        assert result == {"error": "sweep_failed"}
