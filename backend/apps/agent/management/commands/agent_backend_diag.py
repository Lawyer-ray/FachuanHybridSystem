"""``agent_backend_diag``：一条命令看清 qoder 模型清单的新鲜度与来源。

## 为什么需要这条命令

2026-11-28 的事故里，最后一道线索是「``qodercli --list-models`` 已经要 **10～20s**」——
它**不是**从日志或错误信息里看出来的，而是靠人复现、掐表量出来的；等排障的人想到
这一步，律师已经用不了模型了（默认模型退化成无权限的 ``Auto``）。而当时
``GET /agent/backends`` 一直有值，只是那份清单停在 5 小时前，界面上没有任何一列
能看出它已经那么旧。

所以排障入口必须是**一条命令**：清单多旧、上次刷新失败在多久前、后台刷新在不在跑、
TTL 与超时各是多少、清单从哪个缓存文件来、CLI 在哪、BYOK 模型有哪些。

用法::

    python manage.py agent_backend_diag             # 看现状（不主动刷新）
    python manage.py agent_backend_diag --refresh   # 先同步刷一次（会阻塞到超时）
    python manage.py agent_backend_diag --json      # 给脚本 / 工单贴证据

``--refresh`` 之外不**同步**刷新：本命令是一次性进程，后台刷新线程会随进程退出被
丢掉。表格里的后端可用性/清单与 ``GET /agent/backends`` 走同一条读路径，所以有过期
清单时会顺手踢一次后台刷新（同样随本命令退出被丢掉、不会写坏缓存）——想知道刷新
结果请加 ``--refresh``。
"""

from __future__ import annotations

import json
from typing import Any

from django.core.management.base import BaseCommand

from apps.agent.api import session_api
from apps.agent.backends import qoder_models

#: 表格里 ``reason`` 的最大宽度：完整原因去 ``--json`` 里看。
_REASON_WIDTH = 36


def _truncate(value: str, width: int) -> str:
    """按显示宽度截断（超长给一个省略号，免得把表格挤歪）。"""
    if len(value) <= width:
        return value
    return value[: width - 1] + "…"


def _yes_no(flag: bool) -> str:
    return "yes" if flag else "no"


def _age_text(age: int | None) -> str:
    return "—" if age is None else f"{age}s"


def _ago_text(age: int | None) -> str:
    """「距今多久」的人话（``None`` = 最近没有失败记录）。"""
    if age is None:
        return "无（最近没有失败）"
    if age < 120:
        return f"{age}s 前"
    return f"{age}s 前（约 {age // 60} 分钟）"


def _collect() -> dict[str, Any]:
    """表格与 JSON 的唯一数据源（两份输出不各自取一次，免得数字对不上）。"""
    backends = [
        {
            "kind": option.kind,
            "available": option.available,
            "models": option.models,
            "models_count": len(option.models),
            "default_model": option.default_model,
            "models_age_seconds": option.models_age_seconds,
            "models_stale": option.models_stale,
            "reason": option.reason,
        }
        for option in session_api._collect_backend_options()
    ]
    return {"backends": backends, "qoder": qoder_models.diagnostics()}


class Command(BaseCommand):
    help = "打印 agent 后端与 qoder 模型清单的新鲜度/来源（排障用；--refresh 先同步刷一次）"

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--refresh",
            action="store_true",
            help="先同步刷新 qoder 模型清单（会阻塞到超时，默认 60s；不加则只看现状）",
        )
        parser.add_argument(
            "--json",
            action="store_true",
            help="输出 JSON（ensure_ascii=False, indent=2；给脚本/工单贴证据）",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        if options.get("refresh"):
            models = qoder_models.refresh_now()
            # 走 stderr：--json 的 stdout 必须是纯 JSON，否则工单里的证据没法直接解析
            self.stderr.write(f"已刷新 qoder 模型清单：{len(models)} 个")
        payload = _collect()
        if options.get("json"):
            self.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2))
            return
        self._print_table(payload)
        self._print_qoder(payload["qoder"])

    def _print_table(self, payload: dict[str, Any]) -> None:
        self.stdout.write(f"{'kind':<14}{'available':<11}{'models':<8}{'default':<28}{'age':<8}{'stale':<8}reason")
        for row in payload["backends"]:
            default = _truncate(row["default_model"] or "—", 26)
            self.stdout.write(
                f"{row['kind']:<14}"
                f"{_yes_no(row['available']):<11}"
                f"{row['models_count']:<8}"
                f"{default:<28}"
                f"{_age_text(row['models_age_seconds']):<8}"
                f"{_yes_no(row['models_stale']):<8}"
                f"{_truncate(row['reason'], _REASON_WIDTH)}"
            )

    def _print_qoder(self, qoder: dict[str, Any]) -> None:
        self.stdout.write("")
        self.stdout.write("[qoder 模型清单]")
        rows = [
            ("config_dir", qoder["config_dir"] or "（没有可用账号）"),
            ("cli_binary", qoder["cli_binary"] or "（未找到 qodercli）"),
            ("cache_path", qoder["cache_path"]),
            ("cache_format", str(qoder["cache_format"])),
            ("刷新中", "是" if qoder["refreshing"] else "否"),
            ("上次失败距今", _ago_text(qoder["failed_age_seconds"])),
            ("TTL", f"{qoder['ttl_seconds']:g}s"),
            ("超时", f"{qoder['timeout_seconds']:g}s"),
            ("BYOK 模型", ", ".join(qoder["byok_models"]) or "（无）"),
        ]
        for label, value in rows:
            self.stdout.write(f"  {label:<14}{value}")
