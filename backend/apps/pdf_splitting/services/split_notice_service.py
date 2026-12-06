"""拆分结果 → 首页「机器人汇报」。

## 为什么要有这一层

扫描件拆分是**后台任务**：律师点完上传就去干别的了，拆完了没人告诉他。在此之前，
结果只躺在「材料预处理」页里，律师得自己想起来去翻。首页那排「机器人汇报」
（`apps.automation.models.AutomationReport`）就是为这种「无人值守跑完了要说一声」
的场景准备的，本模块是第三台接进去的机器人（前两台：邮箱回传件归位、OA 案号回填）。

## 两条拆分路径，都要报

拆分有两条**互不相通**的路：

1. 「材料预处理」页上传 → `PdfSplitJob` + django-q 任务 → 有 job、有分段主键，
   所以汇报的条目能给**单段下载直链**（`notify_split_ready`）；
2. 邮箱回传件（`ReturnedScanService`）→ 直接调 `pipeline.analyze_pdf()` 就地把材料
   拆进卷宗，**没有 job、没有分段主键**，也没有导出产物——它的「结果」就是刚写进
   案件目录的那几份文件（`notify_returned_split_filed`）。只挂任务链路上的钩子，
   邮箱那条路就永远不会有汇报（实测：重跑回传件后首页只有 OA 回填那条）。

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

#: 邮箱回传件那条路（无 job）的稳定标识与展示名
REPORT_KIND_RETURNED = "inbox_returned_split"
REPORT_SOURCE_LABEL_RETURNED = "回传件拆分"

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
    merged = _merge_with_today(owner_id=owner.pk, kind=REPORT_KIND, fresh=downloads)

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


def notify_returned_split_filed(
    *,
    owner: Any,
    case_id: int | None = None,
    case_name: str,
    written: Any,
    skipped: Any = (),
    contract_id: int | None = None,
) -> None:
    """邮箱回传件那条路的汇报：**拆出哪几份、归进了哪个案子**。

    与 `notify_split_ready` 的区别：那条路没有 `PdfSplitJob`（`ReturnedScanService`
    直接调 `pipeline.analyze_pdf()` 把材料写进卷宗），所以没有分段主键可拼下载直链。
    这里给的是「材料名 + 落进哪个子目录」，以及一条打开案件的站内路由；文件已经在
    卷宗里了，需要下载时打开案件即可。

    参数用鸭子类型（`written` 只要每项有 `.filename` / `.subdir`）：本模块不 import
    归档服务的 dataclass，避免 pdf_splitting 反向依赖 cases 的具体类型。
    """
    try:
        _write_returned_report(
            owner=owner,
            case_id=case_id,
            case_name=case_name,
            written=list(written or []),
            skipped=list(skipped or []),
            contract_id=contract_id,
        )
    except (ImportError, OSError, ValueError, RuntimeError, DatabaseError) as exc:
        logger.warning("回传件拆分汇报写入失败（不影响归位）: case_id=%s error=%s", case_id, exc)


def _write_returned_report(
    *,
    owner: Any,
    case_id: int | None,
    case_name: str,
    written: list[Any],
    skipped: list[Any],
    contract_id: int | None = None,
) -> None:
    if owner is None or owner.pk is None or not written:
        return
    from apps.automation.services.automation_report_service import AutomationReportService

    # 落点只有一套：项目（非诉专项）进项目详情页。
    # 拼错会让“打开…”点出一个 404，而首页汇报是无人值守的入口，不会有人去校对。
    # 原先还有「案件 → /bank-litigation/:id」那一支，那个页面（银行批量诉讼原型）已于
    # 2026-12-06 随演示线整体删除，而案件详情页至今不存在，所以**没有合同时不发页面跳转**：
    # 宁可少一个链接，也不能给一个会落回首页的死链。
    # 页面跳转与材料清单分开算：`_merge_with_today` 只合并「材料」这一类，
    # 而页面入口是否在，取决于有没有合同（见上）。早先靠 `items[1:]` / `items[0]`
    # 的位置约定把两者串在一起，一旦没有页面入口，就会把第一份材料当页面项吞掉。
    page_items: list[dict[str, Any]] = []
    if contract_id is not None:
        page_items.append(
            {
                "label": f"打开项目「{_clip(str(case_name or ''))}」",
                "href": f"/projects/{contract_id}",
                "kind": "page",
            }
        )
    material_items: list[dict[str, Any]] = [
        {
            "label": _doc_type_of(getattr(file, "filename", "")),
            "hint": str(getattr(file, "subdir", "") or ""),
            "kind": "material",
        }
        for file in written[:MAX_MATERIAL_ITEMS]
    ]
    merged = _merge_with_today(owner_id=owner.pk, kind=REPORT_KIND_RETURNED, fresh=material_items)

    title = f"拆出 {len(written)} 份材料，已归入「{_clip(str(case_name or ''), limit=24)}」"
    if skipped:
        title += f"，另有 {len(skipped)} 项未写入"

    AutomationReportService().upsert_daily(
        owner=owner,
        kind=REPORT_KIND_RETURNED,
        source_label=REPORT_SOURCE_LABEL_RETURNED,
        level="info",
        title=title,
        counts={"materials": len(written), "skipped": len(skipped)},
        items=[*page_items, *merged],
    )
    logger.info(
        "回传件拆分汇报已写入: case_id=%s contract_id=%s materials=%s",
        case_id,
        contract_id,
        len(written),
    )


def _doc_type_of(filename: str) -> str:
    """归档文件名 → 给人看的文书名（去掉序号、案名括号与版本日期）。"""
    from apps.cases.services.material.scan_archive_naming import parse_document_name

    parsed = parse_document_name(str(filename or ""))
    return parsed.doc_type if parsed is not None else _stem(filename)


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


def _clip(name: str, *, limit: int = TITLE_NAME_MAX_CHARS) -> str:
    return name if len(name) <= limit else f"{name[:limit]}{_ELLIPSIS}"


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


def _merge_with_today(*, owner_id: int, kind: str, fresh: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """今天早些时候拆的那几份，条目要留着（`upsert_daily` 会整块替换 items）。

    只复用**成果条目**（`download` 下载直链 / `material` 材料名）：`page` 条目是
    「打开这次的结果」，每次按当前这批重算，复用它只会把入口指回上一批。
    """
    kept: list[dict[str, Any]] = []
    seen = {_item_key(item) for item in fresh}
    for item in _today_items(owner_id=owner_id, kind=kind):
        key = _item_key(item)
        if not key or key in seen:
            continue
        seen.add(key)
        kept.append(item)
    return [*fresh, *kept][:MAX_MATERIAL_ITEMS]


def _item_key(item: dict[str, Any]) -> str:
    """条目的稳定身份：下载看 href，材料名看 kind+label。"""
    kind = str(item.get("kind") or "")
    href = str(item.get("href") or "")
    return f"{kind}:{href}" if href else f"{kind}:{item.get('label') or ''}"


def _today_items(*, owner_id: int, kind: str) -> list[dict[str, Any]]:
    """读当天这条汇报里已挂的成果条目（`page` 条目不复用）。

    直接读模型而不是经 `AutomationReportService`：那边没有「按 (owner, kind, date)
    取一条」的公开方法，而这里要的正是「上一条我自己写的内容」。读失败按空处理——
    合并是锦上添花，不该让本次汇报写不进去。
    """
    from apps.automation.models import AutomationReport

    report = (
        AutomationReport.objects.filter(owner_id=owner_id, kind=kind, report_date=timezone.localdate())
        .only("items")
        .first()
    )
    if report is None or not isinstance(report.items, list):
        return []
    return [
        item
        for item in report.items
        if isinstance(item, dict) and str(item.get("kind") or "") in {"download", "material"}
    ]
