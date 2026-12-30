"""确保 Playwright Chromium 浏览器可用（缺失时非零退出并给出跨平台修复命令）。

用于部署/排障时的显式检查：``python manage.py ensure_browser``。
只探测浏览器二进制，不碰数据库、不 import 任何 app 模型。

加 ``--install`` 时在探测失败后自动执行 ``python -m playwright install chromium``
（用当前解释器 ``sys.executable``，子进程继承 ``PLAYWRIGHT_BROWSERS_PATH``），装完复检；
不加时只报错不下载（请求路径永不联网拉包）。
"""

from __future__ import annotations

import os
import subprocess
import sys
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from apps.core.services.browser import BrowserInstallError, ensure_browser_binary
from apps.core.services.browser.launcher import ensure_browsers_path_env, resolve_browsers_path


class Command(BaseCommand):
    help = (
        "检查 Playwright Chromium 是否可用；不可用时打印期望路径与修复命令并以非零码退出（--install 可自动安装并复检）"
    )

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--install",
            action="store_true",
            help="探测失败时自动运行 `python -m playwright install chromium` 后复检（默认只报错不下载）",
        )

    def _probe(self) -> tuple[str | None, Exception | None]:
        try:
            return ensure_browser_binary(), None
        except (BrowserInstallError, ImportError, OSError) as exc:
            return None, exc

    def _install(self) -> subprocess.CompletedProcess[str]:
        """调用当前解释器执行 ``python -m playwright install chromium``。

        子进程环境复用 ``os.environ``（已由 ``ensure_browsers_path_env()`` 写入
        ``PLAYWRIGHT_BROWSERS_PATH``），保证装到的目录与 launcher 探测的目录一致。
        """
        env = os.environ.copy()
        env.setdefault("PLAYWRIGHT_BROWSERS_PATH", resolve_browsers_path())
        return subprocess.run(
            [sys.executable, "-m", "playwright", "install", "chromium"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def handle(self, *args: Any, **options: Any) -> None:
        install: bool = bool(options.get("install"))
        ensure_browsers_path_env()

        executable, probe_error = self._probe()
        if executable is not None:
            self.stdout.write(self.style.SUCCESS(f"Playwright Chromium 可用: {executable}"))
            return

        # exc 的文案已含「期望位置」与确切安装命令（launcher._BROWSER_INSTALL_HINT）。
        self.stderr.write(self.style.ERROR(f"Playwright Chromium 不可用：\n{probe_error}"))

        if not install:
            raise CommandError("Playwright Chromium 不可用，浏览器类爬虫将无法运行") from probe_error

        browsers_path = resolve_browsers_path()
        self.stdout.write(f"尝试自动安装 Playwright Chromium 到 {browsers_path} …")
        try:
            completed = self._install()
        except OSError as exc:
            self.stderr.write(self.style.ERROR(f"启动 playwright install 失败: {exc}"))
            raise CommandError("Playwright Chromium 自动安装失败") from exc

        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()
            self.stderr.write(self.style.ERROR(f"playwright install chromium 退出码 {completed.returncode}:\n{detail}"))
            raise CommandError("Playwright Chromium 自动安装失败") from probe_error

        executable, second_error = self._probe()
        if executable is None:
            self.stderr.write(self.style.ERROR(f"安装后复检仍不可用：\n{second_error}"))
            raise CommandError("Playwright Chromium 安装后仍不可用") from second_error

        self.stdout.write(self.style.SUCCESS(f"Playwright Chromium 已安装并可用: {executable}"))
