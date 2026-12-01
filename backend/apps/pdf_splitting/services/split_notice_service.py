"""拆分结果 → 首页「机器人汇报」。

## 为什么要有这一层

扫描件拆分是**后台任务**：律师点完上传就去干别的了，拆完了没人告诉他。在此之前，
结果只躺在「材料预处理」页里，律师得自己想起来去翻。首页那排「机器人汇报」
（`apps.automation.models.AutomationReport`）就是为这种「无人值守跑完了要说一声」
的场景准备的，本模块是第三台接进去的机器人（前两台：邮箱回传件归位、OA 案号回填）。

## 汇报里放什么（以及为什么不放别的）

一句话结论讲清「拆出了几份、共几页、几份要核对」，可点条目分两类：

- **站内路由**（`kind="page"`）：打开拆分结果逐份核对；
- **下载直链**（`kind="download"`）：每份材料一条，点一下直接存盘。

第二类是这次需求的落点：律师拿到汇报就想把文件存下来，不该再走「打开阅读器 →
找到那一段 → 点下载」三步。直链用的是拆分域**已有**的单段下载端点
（`/pdf-splitting/jobs/{job}/segments/{seg}/pdf`，`api/pdf_splitting_api.py:567`），
它在 `review_required` 状态就能用（下载是现切，不依赖导出产物）。

⚠️ `href` 给的是**纯路径**：下载要带一次性票据（JWT 在 localStorage，裸链接必然 401），
换票是前端 `lib/download-ticket` 的事。所以条目多了个 `kind` 字段让前端知道
「这条要换票下载，不是路由跳转」——纯路径 + kind 是两边约好的最小契约。

## 幂等：一天一条，但不许丢条目

`AutomationReportService.upsert_daily` 按 `(owner, kind, report_date)` 一天一条，
**items 是整块替换**。于是「今天拆了三份扫描件」的天然结果会是「只剩最后一份的条目」。
本模块在写入前把当天已挂的下载条目读回来、按 href 去重后与新条目合并（新的在前，
上限 `MAX_MATERIAL_ITEMS`），三份扫描件的文件因此都还能在汇报里点到。

## 失败边界

汇报是**附属品**：写失败绝不能让拆分任务变成失败（任务本身已经跑完、产物已经落盘）。
调用方拿到的永远是 None，异常只落 warning 日志——与 `returned_scan_service` 同一条纪律。
"""

from __future__ import annotations

import logging
from typing import Any

from django.db import DatabaseError
from django.utils import timezone

from apps.pdf_splitting.models import PdfSplitJob, PdfSplitSegment

logger = logging.getLogger("apps.pdf_splitting")

#: 首页「机器人汇报」的稳定标识（发布后不许改：前端与后端统计都可能按它特判）
REPORT_KIND = "pdf_split_ready"
#: 展示名（可改文案，不影响任何逻辑）
REPORT_SOURCE_LABEL = "扫描件拆分"

#: 汇报里最多挂几条**材料下载**。上限按「律师会点几行」定，不是按任务页数：
#: 一份 40 页卷宗能拆出 20+ 段，全挂上去首页那一行就变成日志流。
MAX_MATERIAL_ITEMS = 12

#: 一句话结论里最多点几个材料名（再多就只是噪声，且标题有 255 上限）
MAX_TITLE_NAMES = 3
#: 单个材料名在标题里最多留几个字（超长名字会把标题挤爆）
TITLE_NAME_MAX_CHARS = 18

#: 打开拆分结果的路由（材料预处理页；带 stage 避免先闪一帧别的页签）
_MATERIAL_PREP_ROUTE = "/material-prep"

#: 汇报里「材料名」被截断时补的省略号
_ELLIPSIS = "…"


def notify_split_ready(job_id: Any) -> None:
    """把「这个任务的拆分结果出来了」写进首页机器人汇报。

    调用点在任务收尾（`tasks.run_segment_stage` / `tasks.execute_pdf_split_job`），
    即 `PdfSplitSegment` 已落库、任务已进 `review_required` 之后。
    任何异常都只记日志：拆分结果已经落盘，汇报写不进去不该把它判成失败。
    """
    try:
        _write_report(job_id)
    except (ImportError, OSError, ValueError, RuntimeError, DatabaseError) as exc:
        logger.warning("拆分完成汇报写入失败（不影响拆分结果）: job_id=%s error=%s", job_id, exc)


def _write_report(job_id: Any) -> None:
    job = PdfSplitJob.objects.select_related("created_by").filter(id=job_id).first()
    if job is None:
        logger.info("拆分完成汇报跳过：任务不存在 job_id=%s", job_id)
        return
    owner = job.created_by
    if owner is None:
        # 系统任务（如看门狗重排后无创建人）没有汇报对象；静默跳过而不是写一条无主汇报
        logger.info("拆分完成汇报跳过：任务没有创建人 job_id=%s", job_id)
        return

    segments = _material_segments(job)
    if not segments:
        logger.info("拆分完成汇报跳过：没有可列的材料 job_id=%s", job_id)
        return

    from apps.automation.services.automation_report_service import AutomationReportService

    downloads = _download_items(job, segments)
    merged = _merge_with_today(owner_id=owner.pk, fresh=downloads)

    AutomationReportService().upsert_daily(
        owner=owner,
        kind=REPORT_KIND,
        source_label=REPORT_SOURCE_LABEL,
        level=_level_of(segments),
        title=_title_of(segments),
        counts={
            "materials": len(segments),
            "pages": sum(int(seg.page_end) - int(seg.page_start) + 1 for seg in segments),
            "need_review": sum(1 for seg in segments if _needs_review(seg)),
            "downloadable": len(merged),
        },
        items=[_page_item(job), *merged],
    )
    logger.info("拆分完成汇报已写入: job_id=%s materials=%s", job_id, len(segments))


# ── 汇报内容 ────────────────────────────────────────────────────────────────


def _material_segments(job: PdfSplitJob) -> list[PdfSplitSegment]:
    """这个任务拆出来的**真材料**（废页不算）。

    「信封 / 包装袋 / 空白页」同样会被切成一段，但它们不是材料。判据与归档侧
    共用同一份（`scan_archive_naming.is_junk_document`）——两处各写一套迟早会
    「汇报里有、归案时没有」或者反过来。
    """
    from apps.cases.services.material.scan_archive_naming import is_junk_document

    return [segment for segment in job.segments.order_by("order", "id") if not is_junk_document(segment.filename)]


def _needs_review(segment: PdfSplitSegment) -> bool:
    """这一段是否指着「律师该看一眼」：非 normal 的复核标记都算。"""
    return str(segment.review_flag) not in {"", "normal"}


def _stem(filename: str) -> str:
    """材料名去扩展名（库里存的是 `xxx.pdf`，汇报里不该带后缀）。"""
    name = str(filename or "").strip()
    if name.lower().endswith(".pdf"):
        return name[:-4]
    return name


def _title_of(segments: list[PdfSplitSegment]) -> str:
    """一句话结论：`拆出 6 份材料（36 页），2 份待核对：甲、乙、丙等`。"""
    pages = sum(int(seg.page_end) - int(seg.page_start) + 1 for seg in segments)
    title = f"拆出 {len(segments)} 份材料（{pages} 页）"
    need_review = sum(1 for seg in segments if _needs_review(seg))
    if need_review:
        title += f"，{need_review} 份待核对"
    names = [_clip(_stem(seg.filename)) for seg in segments[:MAX_TITLE_NAMES]]
    if names:
        title += "：" + "、".join(names) + (_ELLIPSIS if len(segments) > len(names) else "")
    return title


def _clip(name: str) -> str:
    return name if len(name) <= TITLE_NAME_MAX_CHARS else f"{name[:TITLE_NAME_MAX_CHARS]}{_ELLIPSIS}"


def _level_of(segments: list[PdfSplitSegment]) -> str:
    """有待核对的就是 `attention`：首页红点要能一眼看出「这堆里有要人确认的」。"""
    return "attention" if any(_needs_review(seg) for seg in segments) else "info"


def _page_item(job: PdfSplitJob) -> dict[str, Any]:
    """「打开拆分结果」条目：点了进材料预处理页逐份核对。

    带了材料包就直达那个包（`/material-prep/{id}`，路由会把包打开），
    没带包（直接上传的散件）只能回到列表页——不编造一个打不开的深链。
    """
    pack_id = getattr(job, "pack_message_id", None)
    href = f"{_MATERIAL_PREP_ROUTE}/{pack_id}?stage=todo" if pack_id else f"{_MATERIAL_PREP_ROUTE}?stage=todo"
    return {"label": "打开拆分结果，逐份核对", "href": href, "kind": "page"}


def _download_items(job: PdfSplitJob, segments: list[PdfSplitSegment]) -> list[dict[str, Any]]:
    """每份材料一条下载直链（纯路径，前端换票后点下载）。"""
    prefix = f"/api/v1/pdf-splitting/jobs/{job.id}/segments"
    return [
        {
            "label": f"{_stem(seg.filename)}（p{seg.page_start}-{seg.page_end}）",
            "href": f"{prefix}/{seg.pk}/pdf",
            "kind": "download",
            "level": "attention" if _needs_review(seg) else "info",
        }
        for seg in segments[:MAX_MATERIAL_ITEMS]
    ]


# ── 当天条目合并 ────────────────────────────────────────────────────────────


def _merge_with_today(*, owner_id: int, fresh: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """今天早些时候拆的那几份，下载条目要留着（`upsert_daily` 会整块替换 items）。"""
    kept: list[dict[str, Any]] = []
    seen = {str(item.get("href") or "") for item in fresh}
    for item in _today_download_items(owner_id=owner_id):
        href = str(item.get("href") or "")
        if not href or href in seen:
            continue
        seen.add(href)
        kept.append(item)
    return [*fresh, *kept][:MAX_MATERIAL_ITEMS]


def _today_download_items(*, owner_id: int) -> list[dict[str, Any]]:
    """读当天这条汇报里已挂的**下载**条目（页面条目按任务重算，不复用）。

    直接读模型而不是经 `AutomationReportService`：那边没有「按 (owner, kind, date)
    取一条」的公开方法，而这里要的正是「上一条我自己写的内容」。读失败按空处理——
    合并是锦上添花，不该让本次汇报写不进去。
    """
    from apps.automation.models import AutomationReport

    report = (
        AutomationReport.objects.filter(owner_id=owner_id, kind=REPORT_KIND, report_date=timezone.localdate())
        .only("items")
        .first()
    )
    if report is None or not isinstance(report.items, list):
        return []
    return [item for item in report.items if isinstance(item, dict) and str(item.get("kind") or "") == "download"]
