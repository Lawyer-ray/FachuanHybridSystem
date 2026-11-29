"""清理过期的 OnlyOffice 演示会话目录。"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand

from apps.onlyoffice.services.demo_session import purge_expired


class Command(BaseCommand):
    help = "删除已过期的 OnlyOffice 演示会话目录（MEDIA_ROOT/demo-sessions/<sid>/）"

    def handle(self, *args: Any, **options: Any) -> None:
        removed = purge_expired()
        self.stdout.write(self.style.SUCCESS(f"已清理 {removed} 个过期演示会话"))
