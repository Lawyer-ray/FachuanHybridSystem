"""确保 Playwright Chromium 浏览器可用（缺失时非零退出并给出跨平台修复命令）。

用于部署/排障时的显式检查：``python manage.py ensure_browser``。
只探测浏览器二进制，不碰数据库、不 import 任何 app 模型。
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError

from apps.core.services.browser import BrowserInstallError, ensure_browser_binary


class Command(BaseCommand):
    help = "检查 Playwright Chromium 是否可用；不可用时打印期望路径与修复命令并以非零码退出"

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            executable = ensure_browser_binary()
        except (BrowserInstallError, ImportError, OSError) as exc:
            # exc 的文案已含「期望位置」与确切安装命令（launcher._BROWSER_INSTALL_HINT）。
            self.stderr.write(self.style.ERROR(f"Playwright Chromium 不可用：\n{exc}"))
            raise CommandError("Playwright Chromium 不可用，浏览器类爬虫将无法运行") from exc

        self.stdout.write(self.style.SUCCESS(f"Playwright Chromium 可用: {executable}"))
