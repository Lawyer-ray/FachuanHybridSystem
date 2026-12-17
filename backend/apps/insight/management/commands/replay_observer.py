"""L-06 离线回放对比命令：用同一段真实办案事件流横向对比多个 Agent 后端。

用法示例：
  # 仅预览拼装后的 Prompt（不消耗 Token）
  python apiSystem/manage.py replay_observer --lawyer-id 1 --case-id 42 --dry-run

  # 横向对比 pydantic-ai / pi / claude-agent
  python apiSystem/manage.py replay_observer --lawyer-id 1 --case-id 42 --backends pydantic-ai,pi

  # 回放外部 JSON 样本文件
  python apiSystem/manage.py replay_observer --lawyer-id 1 --input-json events.json --backends pydantic-ai
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from apps.insight.domain.replay import OBSERVER_STATIC_SYSTEM_PROMPT, build_observer_prompt
from apps.insight.services.activity_service import list_lawyer_events
from apps.insight.services.replay_runner import ReplayRunResult, replay_compare_backends


class Command(BaseCommand):
    help = "L-06 离线回放：拿真实办案事件流横向对比多个 Agent 后端的预测与建议质量"

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--lawyer-id", type=int, required=True, help="目标律师用户 ID")
        parser.add_argument("--case-id", type=int, default=None, help="按案件 ID 过滤事件流")
        parser.add_argument("--contract-id", type=int, default=None, help="按合同 ID 过滤事件流")
        parser.add_argument("--limit", type=int, default=40, help="取最近多少条事件（默认 40）")
        parser.add_argument(
            "--backends",
            type=str,
            default="pydantic-ai",
            help="逗号分隔的候选后端，如 pydantic-ai,pi,claude-agent,codex",
        )
        parser.add_argument("--model", type=str, default=None, help="可选：覆盖模型名")
        parser.add_argument("--input-json", type=str, default="", help="可选：从 JSON 文件读取事件列表")
        parser.add_argument("--dry-run", action="store_true", help="仅打印拼装后的静态+动态 Prompt，不调模型")

    def handle(self, *args: Any, **options: Any) -> None:
        lawyer_id: int = options["lawyer_id"]
        case_id: int | None = options["case_id"]
        contract_id: int | None = options["contract_id"]
        limit: int = options["limit"]
        model: str | None = options["model"]
        input_json: str = (options["input_json"] or "").strip()
        dry_run: bool = bool(options["dry_run"])

        if input_json:
            path = Path(input_json)
            if not path.is_file():
                raise CommandError(f"输入文件不存在: {path}")
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, list):
                raise CommandError("input-json 顶层必须是事件对象数组")
            events: list[dict[str, Any]] = [item for item in raw if isinstance(item, dict)]
        else:
            events = list_lawyer_events(
                lawyer_id=lawyer_id,
                case_id=case_id,
                contract_id=contract_id,
                limit=limit,
                ascending=False,
            )
            # 先按 newest-first 取最近 limit 条，再反转为时间升序供 prompt 拼装
            events.reverse()

        if not events:
            self.stdout.write("未查到任何事件（请先在前端操作或通过 --input-json 提供样本）。")
            return

        if dry_run:
            self.stdout.write("=== SYSTEM PROMPT (STATIC) ===")
            self.stdout.write(OBSERVER_STATIC_SYSTEM_PROMPT)
            self.stdout.write("\n=== USER PROMPT (DYNAMIC) ===")
            self.stdout.write(build_observer_prompt(events))
            return

        agent_kinds = [k.strip() for k in options["backends"].split(",") if k.strip()]
        if not agent_kinds:
            raise CommandError("请通过 --backends 指定至少一个候选后端")

        results = asyncio.run(
            replay_compare_backends(
                agent_kinds=agent_kinds,
                events=events,
                lawyer_id=lawyer_id,
                case_id=case_id,
                contract_id=contract_id,
                model=model,
            )
        )
        self._render_report(results, event_count=len(events))

    def _render_report(self, results: list[ReplayRunResult], *, event_count: int) -> None:
        self.stdout.write(f"\n回放事件数: {event_count} | 候选后端数: {len(results)}\n")
        header = (
            f"{'后端':<14} {'决策':<9} {'类别':<16} {'JSON':<5} "
            f"{'耗时ms':<8} {'Token(in/out)':<15} {'预测下一步 / 建议'}"
        )
        self.stdout.write(header)
        self.stdout.write("-" * 100)
        for res in results:
            dec = res.decision
            ok_mark = "OK" if dec.parse_ok else f"NO({dec.downgraded_reason})"
            tok = f"{res.input_tokens}/{res.output_tokens}"
            summary_txt = res.error or (
                f"预测={dec.predicted_next or '-'} | 建议={dec.suggestion or '（沉默）'}"
                + (f" | 依据={dec.fact_ref}" if dec.fact_ref else "")
            )
            self.stdout.write(
                f"{res.agent_kind:<14} {dec.decision:<9} {dec.category:<16} {ok_mark:<5} "
                f"{res.latency_ms:<8} {tok:<15} {summary_txt}"
            )
