"""清理过期与卡住的 DOC 转换任务（`apps.doc_converter.tasks.sweep_stale_jobs` 的手工入口）。

同一个 sweep 由 `apps/doc_converter/apps.py` 注册成 Django-Q 定时任务（每
`CLEANUP_INTERVAL_MINUTES` 分钟）。本命令只做 IO 与展示，判活/收口逻辑全在
`apps/doc_converter/tasks.py` —— 避免定时任务与手工命令各写一份判据。

用法：

    python manage.py cleanup_stale_doc_converter_jobs --dry-run
    python manage.py cleanup_stale_doc_converter_jobs
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand

from apps.doc_converter.tasks import (
    COMPLETED_MAX_AGE_MINUTES,
    STALE_MAX_AGE_MINUTES,
    sweep_stale_jobs,
)

#: `sweep_stale_jobs` 动作名 → 人读文案。
_ACTION_LABELS = {
    "would_delete_terminal": "将删除终态任务记录",
    "deleted_terminal": "已删除终态任务记录",
    "would_mark_failed": "将标记为失败并清理中间产物",
    "marked_failed": "已标记为失败并清理中间产物",
    "skipped_maybe_alive": "跳过（任务可能仍在队列或仍在运行）",
}


class Command(BaseCommand):
    help = "清理过期的 DOC 转换任务：卡住任务先标 FAILED 并清目录，终态记录超过窗口后删除"

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--completed-max-age",
            type=int,
            default=COMPLETED_MAX_AGE_MINUTES,
            help=f"已完成任务的最大保留时间（分钟），默认 {COMPLETED_MAX_AGE_MINUTES}",
        )
        parser.add_argument(
            "--stale-max-age",
            type=int,
            default=STALE_MAX_AGE_MINUTES,
            help=(
                f"卡住任务（pending/converting/packing）的最大保留时间（分钟），"
                f"默认 {STALE_MAX_AGE_MINUTES}（须大于任务硬超时 7200 秒）"
            ),
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="仅打印，不改库也不动队列/文件",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        result = sweep_stale_jobs(
            completed_max_age_minutes=int(options["completed_max_age"]),
            stale_max_age_minutes=int(options["stale_max_age"]),
            dry_run=bool(options["dry_run"]),
        )
        actions: list[dict[str, Any]] = list(result["actions"])
        if not actions:
            self.stdout.write(self.style.SUCCESS("没有需要清理的任务"))
            return

        for item in actions:
            label = _ACTION_LABELS.get(item["action"], item["action"])
            self.stdout.write(f"  {item['job_id']}  {label}  (状态={item['status']})")

        deleted = sum(1 for item in actions if item["action"] in {"deleted_terminal", "would_delete_terminal"})
        failed = sum(1 for item in actions if item["action"] in {"marked_failed", "would_mark_failed"})
        skipped = int(result["skipped_maybe_alive"])
        summary = f"删除终态记录 {deleted} 个，标记失败 {failed} 个，跳过仍可能运行 {skipped} 个"
        if options["dry_run"]:
            self.stdout.write(self.style.WARNING(f"[dry-run] {summary}"))
        else:
            self.stdout.write(self.style.SUCCESS(summary))
