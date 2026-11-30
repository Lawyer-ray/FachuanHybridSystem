"""手动跑一轮自动续封扫描（幂等，与每日定时任务同一套逻辑）。

用途：验收时不想等到明天，直接
    python manage.py scan_preservation_renewals
定时任务本身由 `AppConfig.ready()` 注册（`documents:scan_preservation_renewals`，每 24 小时）。
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand

from apps.documents.services.preservation_renewal_auto_service import scan_and_generate


class Command(BaseCommand):
    help = "扫一轮续封申请书自动生成（命中到期窗口的记录 → 出稿 + 通知律师）"

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--limit", type=int, default=20, help="本轮最多生成几份（默认 20）")

    def handle(self, *args: Any, **options: Any) -> None:
        summary = scan_and_generate(limit=int(options["limit"]))
        self.stdout.write(
            self.style.SUCCESS(
                f"生成 {summary['generated']} 份，跳过 {summary['skipped']} 条，失败 {summary['failed']} 条"
            )
        )
        if summary["record_ids"]:
            self.stdout.write(f"留痕记录：{summary['record_ids']}")
