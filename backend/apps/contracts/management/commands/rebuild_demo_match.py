"""`make match-demo-rebuild` 的实现：把演示库**彻底重建**成可开演状态。

四步压成一次调用（基线 seed --reset --final → seed-extra → 复位第 1 幕），实现在
`apps/contracts/services/demo_rebuild.py`——**同一个函数**也被控制台那颗「彻底重建」按钮
（`POST /api/v1/demo/litigation/rebuild`）使用，两边不会分叉。

为什么要这个命令：`docs/04-计划/活跃/比赛演示-复位与彻底重建-20261204.md` 里那四条命令
手敲容易漏（漏 `FINAL=1` 就必然失败），而且顺序错了（先 reset 后 seed）会让第 1 幕变成
「已经切完了」。
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand

from apps.contracts.services.demo_rebuild import run_demo_rebuild


class Command(BaseCommand):
    help = "彻底重建比赛演示库（清库 + 终态集 + 复位第 1 幕；只允许 *_demo 库）"

    def handle(self, *args: Any, **options: Any) -> None:
        self.stdout.write(self.style.MIGRATE_HEADING("演示库彻底重建（约 90 秒）"))
        status = run_demo_rebuild()
        self.stdout.write(self.style.SUCCESS(f"✅ {status.get('message', '完成')}"))
        if status.get("tail"):
            self.stdout.write("—— 最后几行输出 ——")
            self.stdout.write(str(status["tail"])[-1500:])
