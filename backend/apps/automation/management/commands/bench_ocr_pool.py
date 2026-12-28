"""OCR 进程池小基准：真实 RapidOCR + 真实 spawn，1 vs N 进程。

用法（隔离环境，不连业务库）：

    DB_NAME=test_xxx backend/.venv/bin/python backend/apiSystem/manage.py bench_ocr_pool --workers 1,2

测的是「同一批合成扫描页」在**进程池**里的墙钟/吞吐，并给出进程内串行基线做对照；
页图按 A4@200dpi 合成（1653×2339、14 行中文），与 02 基线的 scanned.pdf p1 同量级。
"""

from __future__ import annotations

import json
import os
import statistics
import time
from collections.abc import Sequence
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from apps.automation.services.ocr_process_pool import EngineSpec, OcrPageTask, OcrPoolConfig, OcrProcessPool


def _render_page_png(page_no: int, *, dpi: int = 200) -> bytes:
    """合成一页匿名 A4 扫描图（每页文字不同 → 批内 sha256 去重不会命中）。"""
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    for line in range(14):
        page.insert_text(
            (56, 72 + line * 52),
            f"第 {page_no} 页第 {line + 1} 行 匿名测试样张 用于 OCR 进程池基准",
            fontname="china-s",
            fontsize=14,
        )
    data = page.get_pixmap(dpi=dpi).tobytes("png")
    doc.close()
    return bytes(data)


def _in_process_baseline(tasks: list[OcrPageTask], *, use_v5: bool, intra_threads: int) -> dict[str, Any]:
    """既有进程内串行路径（``OCRService`` → ``_local_infer_lock``）：同批页的对照墙钟。"""
    os.environ["FACHUAN_OCR_THREADS"] = str(intra_threads)
    from apps.automation.services.ocr.ocr_service import OCRService

    service = OCRService(use_v5=use_v5, provider="local")
    started = time.perf_counter()
    texts = [service.recognize_bytes(task.image) for task in tasks]
    wall = time.perf_counter() - started
    return {
        "pages": len(tasks),
        "wall_ms": round(wall * 1000.0, 1),
        "pages_per_min": round(len(tasks) * 60.0 / wall, 2) if wall > 0 else None,
        "chars": [len(text) for text in texts],
    }


class Command(BaseCommand):
    help = "OCR 进程池小基准：1 vs N 子进程（真实 RapidOCR，spawn）"

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--workers", default="1,2", help="逗号分隔的进程数列表")
        parser.add_argument("--pages-per-worker", type=int, default=1, help="页数 = 该值 × workers 最大值")
        parser.add_argument("--intra-threads", type=int, default=2)
        parser.add_argument("--use-v5", action="store_true", help="用 PP-OCRv5 server（默认 v6 small）")
        parser.add_argument("--skip-in-process", action="store_true", help="跳过进程内串行基线")
        parser.add_argument("--json", dest="json_out", default="", help="可选：结果 JSON 落盘路径")

    def handle(self, *args: Any, **options: Any) -> None:  # pragma: no cover
        worker_counts = [int(item) for item in str(options["workers"]).split(",") if item.strip()]
        if not worker_counts or any(n <= 0 for n in worker_counts):
            raise CommandError("--workers 必须是正整数列表，如 1,2")
        pages_per_worker = max(1, int(options["pages_per_worker"]))
        intra_threads = max(1, int(options["intra_threads"]))
        use_v5 = bool(options["use_v5"])
        total_pages = pages_per_worker * max(worker_counts)

        tasks = [OcrPageTask(page_no=no, image=_render_page_png(no)) for no in range(1, total_pages + 1)]
        image_kb = [round(len(task.image) / 1024.0, 1) for task in tasks]
        result: dict[str, Any] = {
            "use_v5": use_v5,
            "intra_threads": intra_threads,
            "total_pages": total_pages,
            "image_kb": image_kb,
            "cpu_count": os.cpu_count(),
            "pool": {},
        }

        def _fallback_denied(tasks: Sequence[OcrPageTask]) -> dict[int, str]:
            # 基准里不让兜底悄悄把失败变成成功：失败就以 error 形式进结果统计。
            raise RuntimeError(f"bench: 进程内兜底未启用（{len(tasks)} 页未在池内完成）")

        for workers in worker_counts:
            config = OcrPoolConfig(
                workers=workers,
                engine=EngineSpec(use_v5=use_v5, intra_threads=intra_threads),
                min_pages=1,  # 基准要量 1 进程自己，不能被「单页不值得起池」拦掉
                page_timeout_seconds=600.0,
            )
            # 同一个池跑两批：第 1 批含子进程冷启（manage.py 父进程下还要付 django.setup），
            # 第 2 批是稳态。两批页图相同 → 量的是「复用」而不是批内去重（去重只在单批内生效）。
            with OcrProcessPool(config) as pool:
                batches: dict[str, dict[str, Any]] = {}
                outcomes: dict[int, Any] = {}
                for label in ("cold", "warm"):
                    started = time.perf_counter()
                    outcomes = pool.recognize(tasks, fallback=_fallback_denied)
                    wall = time.perf_counter() - started
                    batches[label] = {
                        "wall_ms": round(wall * 1000.0, 1),
                        "pages_per_min": round(len(outcomes) * 60.0 / wall, 2) if wall > 0 else None,
                    }
            errors = [outcome for outcome in outcomes.values() if outcome.error]
            result["pool"][str(workers)] = {
                "workers": workers,
                "cold": batches["cold"],
                "warm": batches["warm"],
                "done_pages": len(outcomes) - len(errors),
                "errors": [f"p{outcome.page_no}: {outcome.error}" for outcome in errors][:5],
                "chars": [len(outcomes[task.page_no].text) if task.page_no in outcomes else None for task in tasks],
                "sources": sorted({outcome.source for outcome in outcomes.values()}),
            }
            row = result["pool"][str(workers)]
            self.stdout.write(
                f"[ocr-pool] workers={workers} pages={len(outcomes)} "
                f"cold={row['cold']['wall_ms']}ms({row['cold']['pages_per_min']}/min) "
                f"warm={row['warm']['wall_ms']}ms({row['warm']['pages_per_min']}/min) "
                f"done={row['done_pages']} chars={row['chars']}"
            )
            self.stdout.flush()

        if not options["skip_in_process"]:
            result["in_process"] = _in_process_baseline(tasks, use_v5=use_v5, intra_threads=intra_threads)
            self.stdout.write(
                f"[ocr-pool] in-process serial pages={total_pages} wall={result['in_process']['wall_ms']}ms "
                f"pages/min={result['in_process']['pages_per_min']}"
            )
            self.stdout.flush()
            baseline = result["in_process"]["wall_ms"]
            for row in result["pool"].values():
                row["warm_vs_in_process"] = (
                    round(baseline / row["warm"]["wall_ms"], 2) if row["warm"]["wall_ms"] else None
                )

        ordered = sorted(result["pool"].items(), key=lambda item: int(item[0]))
        if len(ordered) > 1:
            low_key, low_row = ordered[0]
            high_key, high_row = ordered[-1]
            low_ppm = low_row["warm"]["pages_per_min"]
            result["scale_steady"] = {
                "from_workers": int(low_key),
                "to_workers": int(high_key),
                "throughput_ratio": round(high_row["warm"]["pages_per_min"] / low_ppm, 2) if low_ppm else None,
                "mean_warm_wall_ms": round(statistics.fmean(row["warm"]["wall_ms"] for _, row in ordered), 1),
            }

        payload = json.dumps(result, ensure_ascii=False, indent=1)
        if options["json_out"]:
            with open(options["json_out"], "w", encoding="utf-8") as handle:
                handle.write(payload)
            self.stdout.write(f"[ocr-pool] wrote {options['json_out']}")
        else:
            self.stdout.write(payload)
        self.stdout.flush()
