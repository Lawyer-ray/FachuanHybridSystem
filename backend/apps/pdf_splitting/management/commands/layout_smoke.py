"""本地面板后端冒烟：解析一份 PDF，逐页打印块 / 标题 / 页内切点 / 表格与耗时。

## 为什么要有这条命令

本地面板后端（`document_parsing` 的 ``layout``，macOS 上 Docling + Apple Vision）是
**可选依赖**：Linux CI 不装、生产也不一定装。装完或调参（``MID_PAGE_MIN_Y0`` 之类的
阈值）之后，"能不能用、用起来什么样" 必须有一条**一眼看懂**的验证路径，否则只能靠
跑一整份材料包的自动分段去猜——那要几十分钟，还看不出是版面没出来还是分段没吃。

它只做两件事：调后端、把结果按页摊开。**不写库、不建任务、不改任何产物**。

用法::

    python manage.py layout_smoke <pdf 路径> [--pages 3] [--json]

退出码：0 = 版面后端可用并产出了块；2 = 后端不可用（降级）或没有块。
"""

from __future__ import annotations

import json
import time
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from apps.pdf_splitting.services.split.layout_signals import MID_PAGE_CUT_REASON, build_layout_signals


class Command(BaseCommand):
    help = "用本地面板后端解析一份 PDF，逐页打印块/标题/页内切点（不写库）"

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("pdf", help="待解析的 PDF 路径")
        parser.add_argument("--pages", type=int, default=0, help="只打印前 N 页（0=全部）")
        parser.add_argument("--json", action="store_true", help="输出机器可读 JSON（便于贴回分析）")
        parser.add_argument(
            "--no-text",
            action="store_true",
            help="只打类型/坐标/计数，不打任何正文（**真实客户卷宗必须带它**）",
        )

    def handle(self, *args: Any, **options: Any) -> None:  # pragma: no cover - 人工执行入口
        pdf = str(options["pdf"])
        only_pages = max(int(options.get("pages") or 0), 0)

        from apps.document_parsing.services.parser_factory import create_parser

        backend = create_parser("layout")
        started = time.perf_counter()
        parsed = backend.parse_document(pdf, file_type="pdf")
        elapsed = time.perf_counter() - started

        coverage = parsed.coverage
        unavailable = str((parsed.metadata or {}).get("layout_unavailable_reason") or "")
        blocks_by_page: dict[int, list[dict[str, Any]]] = {}
        for block in parsed.blocks or []:
            page_no = int(getattr(block, "page_no", 0) or 0) or 1
            bbox = getattr(block, "bbox", None)
            blocks_by_page.setdefault(page_no, []).append(
                {
                    "type": getattr(block, "type", ""),
                    "text": str(getattr(block, "text", "") or ""),
                    "bbox": list(bbox) if isinstance(bbox, (list, tuple)) else None,
                }
            )

        redact = bool(options.get("no_text"))
        if redact:
            self._redact(blocks_by_page)

        rows: list[dict[str, Any]] = []
        for page_no in sorted(blocks_by_page):
            layout = {"blocks": blocks_by_page[page_no]}
            signals = build_layout_signals(layout, page_no=page_no)
            rows.append(
                {
                    "page": page_no,
                    "blocks": len(blocks_by_page[page_no]),
                    "with_bbox": sum(1 for item in blocks_by_page[page_no] if item["bbox"]),
                    "title": getattr(signals, "title", "") if signals else "",
                    "table_count": getattr(signals, "table_count", 0) if signals else 0,
                    "header": (getattr(signals, "header_text", "") if signals else "").split("\n")[0][:40],
                    "footer": (getattr(signals, "footer_text", "") if signals else "").split("\n")[0][:40],
                    "cuts": getattr(signals, "mid_page_cuts", []) if signals else [],
                }
            )

        summary = {
            "pdf": pdf,
            "parse_seconds": round(elapsed, 2),
            "parse_method": str((parsed.metadata or {}).get("parse_method") or ""),
            "coverage": coverage.as_dict(),
            "layout_unavailable_reason": unavailable,
            "pages_with_blocks": len(rows),
            "pages": rows,
        }

        if options.get("json"):
            self.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            self._print_human(summary, only_pages=only_pages)

        if unavailable or not coverage.has_blocks or not rows:
            raise CommandError(f"版面后端未产出块：{unavailable or 'no blocks'}")
        if not coverage.has_bbox:
            # 有块但没坐标：分段拿不到页内切点，这条链路等于没通，必须显式告警
            self.stdout.write(self.style.WARNING("警告：块没有坐标（has_bbox=False），页内切点不可能产出"))

    @staticmethod
    def _redact(blocks_by_page: dict[int, list[dict[str, Any]]]) -> None:
        """把正文换成等长的占位符，只保留「有没有字、多长」。

        为什么不直接删 text 字段：``build_layout_signals`` 靠文本长度决定标题候选
        （≤48 字才算标题），删成空串会让--no-text 下的切点数量和真实情况不一致。
        """
        for items in blocks_by_page.values():
            for item in items:
                length = len(item["text"])
                item["text"] = f"<{length}字>" if length else ""

    def _print_human(self, summary: dict[str, Any], *, only_pages: int) -> None:
        coverage = summary["coverage"]
        self.stdout.write("")
        self.stdout.write(f"PDF        {summary['pdf']}")
        self.stdout.write(f"后端        {summary['parse_method'] or '(未声明)'}   耗时 {summary['parse_seconds']}s")
        self.stdout.write(
            f"能力位      blocks={coverage['has_blocks']} bbox={coverage['has_bbox']} "
            f"page_geometry={coverage['has_page_geometry']}"
        )
        if summary["layout_unavailable_reason"]:
            self.stdout.write(self.style.WARNING(f"降级原因    {summary['layout_unavailable_reason']}"))
        self.stdout.write(f"有块的页数  {summary['pages_with_blocks']}")
        self.stdout.write("")
        self.stdout.write(f"{'页':>4} {'块':>4} {'带坐标':>6}  {'表格':>4}  标题 / 页内切点")
        self.stdout.write("-" * 78)
        pages = summary["pages"][: only_pages or None]
        for row in pages:
            cuts = row["cuts"]
            cut_note = "、".join(f"y={int(cut['y'])}「{cut.get('text') or cut.get('title') or ''}」" for cut in cuts)
            self.stdout.write(
                f"{row['page']:>4} {row['blocks']:>4} {row['with_bbox']:>6}  {row['table_count']:>4}  "
                f"{row['title'] or '(无)'}"
            )
            if cut_note:
                self.stdout.write(f"{'':>4} {'':>4} {'':>6}  {'':>4}  ↳ 页内切点 {cut_note}")
            if row["header"] or row["footer"]:
                self.stdout.write(f"{'':>4} {'':>4} {'':>6}  {'':>4}  ↳ 页眉「{row['header']}」页脚「{row['footer']}」")
        if only_pages and len(summary["pages"]) > only_pages:
            self.stdout.write(f"... 其余 {len(summary['pages']) - only_pages} 页未打印（--pages 0 看全部）")
        self.stdout.write("")
        self.stdout.write(f"判据说明：页内切点 = 标题块 + 其上方有正文 + y≥300‰（{MID_PAGE_CUT_REASON}）")
