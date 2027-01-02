"""刷新外部 MCP 源的工具快照——**外部源工具唯一的联网入口**。

## 用法

.. code-block:: shell

    cd backend
    uv run python apiSystem/manage.py sync_mcp_sources                 # 全部启用的源
    uv run python apiSystem/manage.py sync_mcp_sources --source jufa   # 只刷一个（可重复）
    uv run python apiSystem/manage.py sync_mcp_sources --include-disabled --dry-run

## 刷新后必须 ``make mcp`` 才生效

``tools/list`` 是 MCP **启动时**由 ``server.py`` 的 import 期注册算出来的。本命令
只更新磁盘上的快照文件（``backend/.cache/mcp_sources/``），运行中的共享 MCP 进程
仍持有旧工具面，**而且不会报错**——模型调不到新工具时日志里什么都没有。所以刷完
快照必须 ``make mcp``（或 ``make mcp-if-stale``）重启。

## 为什么失败只告警不中止

一个源挂掉（网络、鉴权、远端限流）不该让其他源也刷不了。每个源独立 try/except，
逐源打印摘要；控制流异常（Ctrl+C 等）照样重抛。

## 为什么空结果不落盘

远端偶尔会在限流/升级窗口返回 0 个工具。把空数组写进快照 = 下次 ``make mcp``
后这个源的工具**全部消失**，而且没人会注意到。保留旧快照并告警，让运维先看日志
再决定。
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from apps.enterprise_data.services.clients import McpToolClient
from apps.enterprise_data.services.mcp_sources import McpSourceSpec, list_sources, source_api_keys
from mcp_server.mcp_sources.snapshot import load_snapshot, save_snapshot, snapshot_path

logger = logging.getLogger(__name__)

#: 绝不能被「逐源容错」吞掉的控制流异常。
_NOT_OURS: tuple[type[BaseException], ...] = (
    KeyboardInterrupt,
    SystemExit,
    GeneratorExit,
)

#: 摘要里最多列多少个工具名（一次 181 个工具全打出来没人看）。
_NAME_LIST_LIMIT = 20

_TRANSPORT_SSE = "sse"


class Command(BaseCommand):
    help = "联网刷新外部 MCP 源的工具快照（tools/list）；刷新后必须 make mcp 才生效"

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--source",
            action="append",
            default=[],
            metavar="NAME",
            help="只刷新指定源（可重复）；默认刷新清单里的全部源",
        )
        parser.add_argument(
            "--include-disabled",
            action="store_true",
            default=False,
            help="连 disabled 的源一起刷新（默认只刷 enabled 的）",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            default=False,
            help="只打印新增/删除/变更摘要，不写快照",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        wanted = {str(item).strip() for item in options.get("source") or [] if str(item).strip()}
        include_disabled = bool(options.get("include_disabled"))
        dry_run = bool(options.get("dry_run"))

        # 逐源容错但**不掩盖失败**：所有源都跑完，最后一个 CommandError 给非零退出码，
        # 让 `make mcp-sources-sync` 在 CI / 部署脚本里不会「绿着跳过同步」。
        failures: list[str] = []
        specs = list_sources(only_enabled=not include_disabled)
        if wanted:
            known = {spec.name for spec in specs}
            for missing in sorted(wanted - known):
                failures.append(missing)
                self.stderr.write(
                    self.style.WARNING(
                        f"源 {missing} 不在可刷新清单里（不存在、已停用或未配置；要刷停用的源加 --include-disabled）"
                    )
                )
            specs = [spec for spec in specs if spec.name in wanted]
        if not specs and not failures:
            self.stdout.write(self.style.WARNING("没有可刷新的外部 MCP 源"))
            return

        for spec in specs:
            try:
                refreshed = self._sync_one(spec, dry_run=dry_run)
            except _NOT_OURS:
                raise
            except BaseException:
                # 逐源隔离：一个源失败不能带走整批快照。来源不可穷举（网络、鉴权、
                # 远端协议、MCP SDK 反序列化…），宽捕获命名会被棘轮计数（连注释都算，见 PIT-038），故用
                # BaseException + 上面显式放行控制流异常（同 server 的工具注册口径）。
                logger.warning("外部 MCP 源 %s 刷新失败，继续下一个源", spec.name, exc_info=True)
                self.stderr.write(self.style.ERROR(f"源 {spec.name} 刷新失败（详见日志），继续"))
                failures.append(spec.name)
                continue
            if not refreshed:
                failures.append(spec.name)

        if dry_run:
            self.stdout.write(self.style.WARNING("dry-run：未写任何快照"))
        elif not failures:
            self.stdout.write(self.style.SUCCESS("快照已刷新；运行中的 MCP 仍持旧工具面，必须 make mcp 才生效"))

        if failures:
            raise CommandError(
                f"以下源未刷新成功：{', '.join(sorted(set(failures)))}（详见上面输出与日志；已成功的源快照可正常使用）"
            )

    def _sync_one(self, spec: McpSourceSpec, *, dry_run: bool) -> bool:
        """拉一个源的 ``tools/list``，打印 diff，落快照（dry-run 时只打印）。

        Returns:
            ``True`` = 快照已刷新（或 dry-run 下「本可刷新」）；
            ``False`` = 该源本次没刷新成功（调用方据此给非零退出码）。
        """
        if not spec.enabled:
            # 只有 ``--include-disabled`` / ``--source`` 才会把停用源带到这里：上线前先试刷
            # 一次是合法用法，不是错误。
            self.stderr.write(self.style.WARNING(f"源 {spec.name} 未启用，仍按 --include-disabled 刷新"))
        api_keys = source_api_keys(spec)
        api_key = api_keys[0] if api_keys else ""
        if not api_key and (spec.api_key_config_key or "").strip():
            self.stderr.write(self.style.ERROR(f"源 {spec.name} 缺少 API Key（SystemConfig 未配置），跳过"))
            return False

        client = McpToolClient(
            # ``provider_name`` / ``sse_url`` 是 McpToolClient 当前的必填形参（名字用于
            # 限流缓存键与报错文案）；外部源只登记一个端点，sse 传输时它就是 SSE URL，
            # streamable_http 下留空。
            provider_name=spec.name,
            transport=spec.transport,
            base_url=spec.endpoint_url,
            sse_url=spec.endpoint_url if str(spec.transport).strip().lower() == _TRANSPORT_SSE else "",
            api_key=api_key,
            api_keys=api_keys or None,
            timeout_seconds=spec.timeout_seconds,
        )
        # ``describe_tools()`` 就是远端 ``tools/list``（名字 + 描述 + input_schema）；
        # ``list_tools()`` 只返回名字，凑不出快照。
        tools = client.describe_tools()
        if not tools:
            self.stderr.write(
                self.style.ERROR(f"源 {spec.name} 远端没有返回任何工具，保留旧快照（避免一次异常把工具面清空）")
            )
            return False

        # 首次同步时文件还不存在，直接读 load_snapshot 会打出「先跑 make mcp-sources-sync」
        # 这种自我矛盾的告警；存在才读。
        previous = load_snapshot(spec.name) if snapshot_path(spec.name).exists() else {}
        old_tools = _tools_by_name((previous or {}).get("tools"))
        new_tools = _tools_by_name(tools)
        added = sorted(set(new_tools) - set(old_tools))
        removed = sorted(set(old_tools) - set(new_tools))
        changed = sorted(name for name in set(new_tools) & set(old_tools) if new_tools[name] != old_tools[name])

        summary = (
            f"源 {spec.name}: 共 {len(new_tools)} 个工具，新增 {len(added)} / 删除 {len(removed)} / 变更 {len(changed)}"
        )
        for label, names in (("新增", added), ("删除", removed), ("变更", changed)):
            if names:
                summary += f"\n  {label}: {_name_list(names)}"
        if dry_run:
            self.stdout.write(f"[dry-run] {summary}")
            return True

        path = save_snapshot(spec.name, tools)
        self.stdout.write(self.style.SUCCESS(f"{summary}\n  快照: {path}"))
        return True


def _tools_by_name(tools: Any) -> dict[str, Mapping[str, Any]]:
    """工具定义列表 → ``{name: 定义}``（缺名字/不是对象的条目跳过，diff 只按名字算）。"""
    if not isinstance(tools, Sequence) or isinstance(tools, str):
        return {}
    by_name: dict[str, Mapping[str, Any]] = {}
    for item in tools:
        if not isinstance(item, Mapping):
            continue
        name = str(item.get("name") or "").strip()
        if name:
            by_name[name] = item
    return by_name


def _name_list(names: Sequence[str]) -> str:
    """工具名列表 → 一行摘要（超过上限时截断，避免一次 181 个名字刷屏）。"""
    if len(names) <= _NAME_LIST_LIMIT:
        return ", ".join(names)
    rest = len(names) - _NAME_LIST_LIMIT
    return ", ".join(names[:_NAME_LIST_LIMIT]) + f" …（另有 {rest} 个）"
