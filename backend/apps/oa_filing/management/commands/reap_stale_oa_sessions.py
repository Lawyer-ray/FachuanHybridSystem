"""把僵死的 OA 会话（立案 / 盖章 / 归档）判死。

## 为什么需要一个人工入口

`ScriptExecutorService.get_session*` 已经做了**懒判死**：谁去读这个会话，谁就把
「心跳冻结的 `in_progress`」顺手改成 failed。但进程被 `--reload` / OOM / 署重替换之后，
**没有人会再去读旧会话**——它们会永远停在 `in_progress`，污染管理后台、污染
「委托是否已建卷」这类按会话状态做的判断，也让后来排查的人以为任务还在跑。

## 用法

```bash
python manage.py reap_stale_oa_sessions --dry-run   # 只看会改多少行
python manage.py reap_stale_oa_sessions             # 实改
```

判据、阈值、写进 `error_message` 的文案全部来自
`apps/oa_filing/services/session_heartbeat.py`（真源），本命令不另抄一份数字。
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand

from apps.oa_filing.models import (
    ArchiveSession,
    ArchiveSessionStatus,
    FilingSession,
    SessionStatus,
    StampSession,
    StampSessionStatus,
)
from apps.oa_filing.services.session_heartbeat import QUEUED_STALE_SECONDS, RUNNING_STALE_SECONDS, reap_expired

#: (模型, 进行中态, 失败态, 人话名)。三张表的状态枚举各自独立，但取值一致。
_TARGETS: tuple[tuple[Any, str, str, str], ...] = (
    (FilingSession, SessionStatus.IN_PROGRESS, SessionStatus.FAILED, "立案"),
    (StampSession, StampSessionStatus.IN_PROGRESS, StampSessionStatus.FAILED, "盖章"),
    (ArchiveSession, ArchiveSessionStatus.IN_PROGRESS, ArchiveSessionStatus.FAILED, "归档"),
)


class Command(BaseCommand):
    help = "把心跳已冻结的 OA 立案/盖章/归档会话置为失败（进程重启后遗留的僵死会话）"

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="只统计会改多少行，不写库",
        )

    def handle(self, *args: Any, **options: Any) -> None:  # pragma: no cover
        dry_run = bool(options.get("dry_run"))
        if dry_run:
            self.stdout.write(self.style.WARNING("=== 试运行：只统计，不写库 ===\n"))
        self.stdout.write(
            f"判据：进行中且（执行中心跳冻结 > {RUNNING_STALE_SECONDS}s，"
            f"或从未开始执行且创建超过 {QUEUED_STALE_SECONDS}s）\n"
        )

        total = 0
        for model, in_progress, failed, label in _TARGETS:
            count = reap_expired(model=model, in_progress=in_progress, failed=failed, dry_run=dry_run)
            total += count
            verb = "将判死" if dry_run else "已判死"
            self.stdout.write(f"  {label}：{verb} {count} 条")

        if dry_run:
            self.stdout.write(self.style.WARNING(f"\n合计 {total} 条；去掉 --dry-run 才会真正写库"))
            return
        self.stdout.write(self.style.SUCCESS(f"\n合计判死 {total} 条僵死会话"))
