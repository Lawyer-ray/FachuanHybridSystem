"""OA 会话（立案 / 盖章 / 归档）的心跳与「僵死会话」判死。

## 为什么需要它（2026-12-02 真实事故）

项目 457「提交 OA」（`FilingSession#112`，2026-12-02 12:08:06 创建）：

```
12:08:09  SSO 登录 OA（需要扫码）        ← 最后一行日志
12:08:10  某个 backend/apps/*.py 被写入   ← uvicorn --reload 监听了 ../apps
12:08:15  worker 重启完成
此后      DB 里 status 永远是 in_progress，updated_at 停在创建那一刻
前端      每 2 秒轮询一次，永远拿到「执行中」→ 按钮转圈到世界末日
```

任务跑在 `script_executor_service` 的**进程内** `ThreadPoolExecutor` 里，进程一被替换，
线程随之消失——`_run_in_thread` 里的 `except` 那一行根本没机会执行，所以没有异常、
没有日志、没有 error_message。同类死法还有：OOM killer、部署重启、机器断电、
`asyncio.CancelledError`（它继承 `BaseException`，`except Exception` 捕不到）、
共享池里排队时池子被打死。

## 判活口径：一条 `heartbeat_at`，两种含义

| `heartbeat_at` | 含义 | 判死条件 |
|:--|:--|:--|
| `NULL` | 还没拿到 worker（在共享池里排队），或迁移前的老数据 | `created_at` 早于 `QUEUED_STALE_SECONDS`（10 分钟）|
| 有值 | 任务正在跑，线程每 `HEARTBEAT_INTERVAL_SECONDS` 刷新一次 | 早于 `RUNNING_STALE_SECONDS`（2 分钟）|

为什么不用 `updated_at` 一把梭：它就是「没人再写这一行」的那一行，用它判死等于循环论证；
而且 `auto_now` 只在 `Model.save()` 时生效，状态回写走 `QuerySet.update()` 时压根不更新。
为什么排队与运行要分开：共享池只有 2 个 worker，一个任务合法地排队几分钟；按「2 分钟没心跳」
判死会把**正在排队的好任务**当场判失败（然后它跑完又把状态改成 completed，用户看到
「失败」后又「成功」，比卡住更迷惑）。所以「没有心跳」必须结合「有没有开始过」来读。

阈值取 2 分钟而不是更长：真死掉的会话，用户能忍受的等待就是「别再转圈了」。这个值远大于
心跳间隔（10s，12 拍容错），又小于前端 3 分钟的轮询上限（`use-action-session.ts`），
所以**正常情况下后端先把会话判死并给出可读原因，前端不必靠自己的超时兜底**。

## 为什么不做「启动时清理」

`AppConfig.ready()` 里碰数据库在 ASGI 下要走 `run_startup_db_sync` 摆渡（见
`docs/harness/pitfalls.md` PIT-033），而且 uvicorn `--reload` 一天能重启上百次。
判死放在**读会话的那一刻**（`ScriptExecutorService.get_session*`）既没有启动期依赖，
也天然覆盖「进程换了、前端还在轮询」这个真实场景；批量兜底留给
`manage.py reap_stale_oa_sessions`。
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import Any

from django.db.models import Q
from django.utils import timezone

from apps.core.infrastructure.db_workers import db_worker
from apps.core.services.heartbeat import heartbeat_block

logger = logging.getLogger("apps.oa_filing")

#: 心跳间隔（秒）。比判死阈值小一个数量级，留足写库抖动与 GIL 延迟的余量。
HEARTBEAT_INTERVAL_SECONDS = 10

#: 任务在跑但心跳冻结多久 → 判死。
#:
#: 别为了「更快恢复」调小：阈值必须显著大于心跳间隔，否则一次慢 SQL / 数据库抖动
#: 就会把**正在正常执行**的任务（OA 立案全程可能几分钟）判成失败。
RUNNING_STALE_SECONDS = 120

#: 任务还没开始（排队中）多久 → 判死。共享池 2 worker + 4 排队名额，正常排队不会
#: 超过几分钟；超过 10 分钟说明池子本身已经没了（进程被替换），排队等于丢失。
QUEUED_STALE_SECONDS = 600

#: 判死时写进 `error_message` 的文案。必须说清「为什么失败」与「该怎么办」：
#: 只写「失败」和转圈没有区别，律师不会知道该不该重试、会不会在 OA 里重复建卷。
STALE_MESSAGE = (
    f"任务已中断：后台进程重启或执行线程失联超过 {RUNNING_STALE_SECONDS // 60} 分钟（心跳停止）。"
    "这是本地执行环境的问题，不是 OA 那边拒绝；请直接重试——重试前可先去 OA 里确认是否已建好卷，"
    "已建好则用「导入案号」回填。"
)


def touch_heartbeat(model: Any, session_id: Any, *, now: Any = None) -> None:
    """刷新一拍心跳。

    必须走 `QuerySet.update()`：`auto_now` 只在 `Model.save()` 时生效，而这里不想为了
    一个时间戳把整行读出来再写回去（那是并发写覆盖，会把状态回退成旧值）。
    """
    stamp = now or timezone.now()
    model.objects.filter(pk=session_id).update(heartbeat_at=stamp, updated_at=stamp)


def _close_thread_connections() -> None:
    """心跳线程收尾时关掉**本线程**借出的数据库连接。

    Django 的连接是线程本地的，子线程不关就会一直挂着（进程活多久它挂多久）；
    每次任务起一个心跳线程，攒下去就是连接泄漏。
    """
    from django.db import connections

    connections.close_all()


@contextmanager
def heartbeat(model: Any, session_id: Any) -> Iterator[None]:
    """任务执行期间持续刷心跳；进入时先立刻刷一拍。

    进门那一拍很关键：它把 `heartbeat_at` 从 NULL 改成时间戳，语义上完成
    「排队 → 开始执行」的切换，判死条件随之从 10 分钟档切到 2 分钟档。
    """
    db_worker(touch_heartbeat)(model, session_id)
    with heartbeat_block(
        lambda: touch_heartbeat(model, session_id),
        interval=HEARTBEAT_INTERVAL_SECONDS,
        name=f"oa-session-heartbeat-{session_id}",
        on_exit=_close_thread_connections,
    ):
        yield


def _stale_filter(*, now: Any) -> Q:
    """「看起来在跑、其实已经死了」的筛选条件（两种含义各一条）。"""
    running_cutoff = now - timedelta(seconds=RUNNING_STALE_SECONDS)
    queued_cutoff = now - timedelta(seconds=QUEUED_STALE_SECONDS)
    return Q(heartbeat_at__isnull=False, heartbeat_at__lt=running_cutoff) | Q(
        heartbeat_at__isnull=True, created_at__lt=queued_cutoff
    )


def reap_if_stale(*, model: Any, session_id: Any, in_progress: str, failed: str, now: Any = None) -> bool:
    """会话若已僵死就当场判死，返回是否真的改了库。

    用一条带条件的 `UPDATE` 完成判定与写入：并发轮询（前端每 2 秒一次，多个标签页）
    下只有第一个请求能命中 `in_progress`，其余 `rowcount=0`，不会互相覆盖、也不会
    把刚刚完成的会话误写成失败。
    """
    stamp = now or timezone.now()
    updated = (
        model.objects.filter(pk=session_id, status=in_progress)
        .filter(_stale_filter(now=stamp))
        .update(status=failed, error_message=STALE_MESSAGE, updated_at=stamp)
    )
    if updated:
        # `_meta.label` 给日志：只写 session id 无法区分立案/盖章/归档（三张表 id 各自从 1 起）
        logger.warning(
            "oa_session_reaped_as_stale: model=%s session=%s（心跳停止，判死并置失败）",
            model._meta.label,
            session_id,
            extra={"session_id": session_id, "session_model": model._meta.label},
        )
    return bool(updated)


def reap_expired(*, model: Any, in_progress: str, failed: str, now: Any = None, dry_run: bool = False) -> int:
    """把该模型下**所有**僵死会话判死，返回受影响的会话数（批量兜底入口）。

    给 `manage.py reap_stale_oa_sessions` 用：懒判死只在「有人来读这个会话」时生效，
    而进程重启后没人会再去读旧会话——那些行会永远停在 `in_progress`，把管理后台的
    记录和「未建卷」判断一起污染。这个入口一次收干净。
    """
    stamp = now or timezone.now()
    queryset = model.objects.filter(status=in_progress).filter(_stale_filter(now=stamp))
    if dry_run:
        return int(queryset.count())
    return int(queryset.update(status=failed, error_message=STALE_MESSAGE, updated_at=stamp))
