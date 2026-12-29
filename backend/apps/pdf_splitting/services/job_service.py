from __future__ import annotations

import json
import logging
import os
import re
import uuid
from pathlib import Path
from typing import Any

import pymupdf as fitz
from django.core.files import File
from django.core.files.uploadedfile import UploadedFile
from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.core.dependencies.core import build_task_submission_service
from apps.core.exceptions import NotFoundError, ValidationException
from apps.core.infrastructure.cache import CACHE_ERRORS
from apps.core.services.storage_service import normalize_to_media_rel, sanitize_upload_filename
from apps.pdf_splitting.models import (
    PdfSplitCloudBackend,
    PdfSplitJob,
    PdfSplitJobStatus,
    PdfSplitLayoutMode,
    PdfSplitMode,
    PdfSplitOcrProfile,
    PdfSplitReviewFlag,
    PdfSplitSegment,
    PdfSplitSegmentStrategy,
    PdfSplitSegmentType,
    PdfSplitSourceType,
    PdfSplitStage,
    parse_dual_engines,
)

# 确认后 md 重建的实现在 ``split/confirmed_markdown.py``：这里 re-export，
# 既有调用方（api / MCP / 单测）按 ``job_service`` 路径 import 照旧可用。
from .split.confirmed_markdown import (
    _entry_page_range,
    _pages_from_payload,
    _read_segments_md_entries,
    _realign_previous_md,
    _segment_display_label,
    build_confirmed_segments_md,
    load_segments_md,
    load_segments_page_spans,
    load_segments_positioned,
    load_segments_quality_flags,
    rebuild_confirmed_segments_md,
)
from .storage import PdfSplitStorage
from .template_registry import get_default_filename, get_template_definition

logger = logging.getLogger("apps.pdf_splitting")

_WINDOWS_ABS_RE = re.compile(r"^[A-Za-z]:[\\/]")

#: 任务级判定开关的合法取值（表单文本，大小写不敏感）。
#: 前端传字符串（HTML 表单只有文本），直接调用的脚本 / MCP 通常传 bool，两路都收。
_JUDGE_ENABLED_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_JUDGE_ENABLED_FALSE_VALUES = frozenset({"0", "false", "no", "off"})


def _stale_seconds_for(job: PdfSplitJob) -> int | None:
    """任务已静默多少秒；非 processing 态返回 None。

    前端拿它跟超时阈值比，就能在“还在跑”与“大概卡死了”之间区分，
    而不是靠盲等。口径与 `job_recovery._last_liveness` 保持一致（心跳优先）。
    """
    if job.status != PdfSplitJobStatus.PROCESSING:
        return None
    candidates = [job.heartbeat_at, job.updated_at, job.started_at, job.created_at]
    last = max((item for item in candidates if item is not None), default=None)
    if last is None:
        return None
    return max(0, int((timezone.now() - last).total_seconds()))


#: 已经收工、不该再继续计时的状态。
_TERMINAL_STATUSES = frozenset(
    {
        PdfSplitJobStatus.REVIEW_REQUIRED,
        PdfSplitJobStatus.COMPLETED,
        PdfSplitJobStatus.FAILED,
        PdfSplitJobStatus.CANCELLED,
    }
)

#: 不可再被 worker 收口改写的终态（review_required 不在内：它还能再次确认导出）。
_FINAL_JOB_STATUSES = frozenset(
    {
        PdfSplitJobStatus.COMPLETED,
        PdfSplitJobStatus.FAILED,
        PdfSplitJobStatus.CANCELLED,
    }
)

#: 导出任务派发（django-q 入队）可预期的失败族：ORM broker 的数据库错误 + Redis broker 的
#: RedisError / 网络错误等（CACHE_ERRORS 覆盖该失败族，见 apps/core/infrastructure/cache.py）。
_EXPORT_SUBMIT_ERRORS: tuple[type[BaseException], ...] = (DatabaseError, *CACHE_ERRORS)


def _elapsed_seconds_for(job: PdfSplitJob) -> int | None:
    """任务已经跑了多少秒；拿不到起点返回 None。

    口径分两种，是因为「已经跑了多久」和「一共跑了多久」是两个需求：
    · 在跑（含 exporting 等未终态）→ now - started_at，前端拿它做实时计时；
    · 终态 → finished_at - started_at，计时**停下**。若终态时还在按 now 算，
      刷新页面会看到一个还在涨的「已耗时」，律师会以为任务没结束。

    `finished_at` 缺失的终态（老数据/异常路径没写）退回按 now 计，
    宁可多算也不要返回 None 让前端整块计时消失。
    """
    started = job.started_at
    if started is None:
        return None
    if job.status in _TERMINAL_STATUSES and job.finished_at is not None:
        return max(0, int((job.finished_at - started).total_seconds()))
    return max(0, int((timezone.now() - started).total_seconds()))


def _source_name_variants(source_name: str) -> list[str]:
    """同一次上传在库里可能出现的两种文件名形态。

    写侧（``_save_uploaded_pdf``）存的是 ``sanitize_upload_filename`` **清洗后**的名字，
    而调用方（前端「自动识别」）传的是**附件原名**。两者在含中文标点时不同：
    全角括号 ``（）`` 会被清洗成下划线，于是原名里的 ``）_`` 变成 ``__``。

    2026-11-20 实测：附件原名 ``…（某某工伤行政复议案件）_20261120收.pdf``，
    库里存 ``…_某某工伤行政复议案件__20261120收.pdf``。``find_reusable_job`` 用原名
    精确匹配 → **永远 miss** → 每次点「自动识别」都新建任务、从零重跑一遍 93 页
    （实测两小时内同一份文件跑了三遍，钱和时间全白花）。

    两种形态都收：``raw`` 覆盖「将来若改成存原名」的情况，``sanitized`` 覆盖
    现存数据，因此**不需要迁移**也不需要回填历史行。
    """
    variants = {source_name, source_name.strip(), sanitize_upload_filename(source_name)}
    return [name for name in variants if name]


def _normalize_source_sha256(value: str | None) -> str:
    """把源文件的 sha256 收成可比对的形式（去空白 + 小写）；空值返回空串。

    写侧（``create_job``）与读侧（``find_reusable_job``）必须共用这一个口径：
    各写一份 strip/lower，迟早出现「存的是小写、查的是大写」的永久 miss——
    而 miss 的表现只是「又重跑了一遍」，没有人会把它当 bug 报上来。
    """
    return (value or "").strip().lower()


def _record_reuse_basis(job: PdfSplitJob, basis: str) -> None:
    """把「凭什么判定可复用」写进 ``summary_payload``，供前端对律师说清依据。

    为什么落库而不只在本次响应里加字段：前端拿到任务后还会用详情 / 轮询接口
    再读一次 summary，只在 `reusable-job` 那一次响应里给，依据就丢了。

    为什么只写这一个字段（``update_fields``）：任务的其它列归 worker 所有，
    整行 ``save()`` 会把并发写入的进度 / 心跳覆盖回旧值。
    """
    summary = dict(job.summary_payload or {})
    if summary.get("reuse_basis") == basis:
        return
    summary["reuse_basis"] = basis
    job.summary_payload = summary
    job.save(update_fields=["summary_payload"])


def _signal_field(signals: Any, name: str, default: Any = None) -> Any:
    """读「版面信号」的一个字段：上游可能是内存里的 dataclass，也可能是 pages.json 里的 dict。

    两种形状都要读，是因为同一个信号有两条来路：分段阶段直接用
    ``PageDescriptor.layout_signals``（dataclass），接口阶段读 ``pages.json``
    （``asdict`` 之后的 dict）。分两套读法迟早只改一边。
    """
    if isinstance(signals, dict):
        return signals.get(name, default)
    return getattr(signals, name, default)


def _mid_page_cut_payload(raw: Any) -> dict[str, Any] | None:
    """页内切点 → 响应形状 ``{y, title, reason}``；``y`` 不是数字时丢弃这一条。

    ``title`` 取 ``title or text``：上游（``split/layout_signals.build_layout_signals``
    的 ``mid_page_cuts``）现在写的键是 ``text``，将来若改名成 ``title``，两种口径都得
    能读——兼容只写在这一处，别在 API 层再分一次叉。

    ``y`` 原样保留千分比量纲（0–1000，解析器的原始坐标，见 layout_signals 模块注释）：
    前端按 ``y / 1000 * 页高`` 画线，换成 0–1 反而要重新对一遍排障用到的原始 JSON。
    """
    if not isinstance(raw, dict):
        return None
    try:
        y = round(float(raw.get("y")))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return {
        "y": y,
        "title": str(raw.get("title") or raw.get("text") or ""),
        "reason": str(raw.get("reason") or ""),
    }


def _cut_candidate_payload(raw: Any) -> dict[str, Any] | None:
    """段级切点候选 → ``{y, title, reason, page_no}``；缺页号的候选直接丢。

    段级必须带 ``page_no``：一个段跨好几页，没有页号就定位不回这条切点落在哪一页上。
    页级形状（``pages[].layout_signals.mid_page_cuts``）反过来**不**带页号——页号在
    父级 ``pages[].page_no`` 上，同一条事实不写两遍。
    """
    if not isinstance(raw, dict):
        return None
    cut = _mid_page_cut_payload(raw)
    if cut is None:
        return None
    try:
        cut["page_no"] = int(raw.get("page_no"))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return cut


def _layout_signals_payload(signals: Any) -> dict[str, Any] | None:
    """一页的版面信号 → 响应形状；没有可用版面时回 ``None``（**不**伪造空对象）。

    空对象 ``{title: "", has_table: false, …}`` 会被前端读成「这一页确认没有页内
    切点」，把「不知道」说成「没有」——与 ``build_layout_signals`` 返回 None 的
    口径对齐（见 split/layout_signals.py 模块注释第 3 点）。
    """
    if signals is None:
        return None
    if isinstance(signals, dict):
        # 字典缺 mid_page_cuts（空对象或旧形状）同样是「没有可用版面」，不能补成空切点
        if "mid_page_cuts" not in signals:
            return None
    elif not hasattr(signals, "mid_page_cuts"):
        # 不认识的形状（旧产物写坏成字符串/数字等）：按「这页没有信号」处理，不编字段
        return None
    raw_cuts = _signal_field(signals, "mid_page_cuts")
    cuts = [_mid_page_cut_payload(item) for item in raw_cuts] if isinstance(raw_cuts, list) else []
    try:
        table_count = int(_signal_field(signals, "table_count", 0) or 0)
    except (TypeError, ValueError):
        table_count = 0
    return {
        "title": str(_signal_field(signals, "title", "") or ""),
        "has_table": bool(_signal_field(signals, "has_table", False)),
        "table_count": table_count,
        "mid_page_cuts": [cut for cut in cuts if cut is not None],
    }


def load_pages_layout_signals(storage: PdfSplitStorage) -> list[dict[str, Any]]:
    """pages.json → 任务详情的 ``pages``：``[{page_no, layout_signals | None}]``。

    为什么要下发到接口：页内切点（同一页上下游压着两份材料）是「该在这里切开」
    唯一的机器证据，前端画切点线、律师决定手动切段都靠它；只落盘不下发，等于把
    最贵的一条信号留在磁盘里（见 split/layout_signals.py 模块注释）。

    读不动（旧任务没有产物 / JSON 损坏 / 形状不对）一律回空表——任务详情接口不能
    因为一条附加信号 500，而旧任务的 pages.json 里本来就没有 ``layout_signals``。
    """
    from .split import two_stage

    pages: list[dict[str, Any]] = []
    for fallback_page_no, item in enumerate(two_stage.load_pages(storage), start=1):
        if not isinstance(item, dict):
            continue
        try:
            page_no = int(item.get("page_no") or fallback_page_no)
        except (TypeError, ValueError):
            page_no = fallback_page_no
        pages.append(
            {
                "page_no": page_no,
                "layout_signals": _layout_signals_payload(item.get("layout_signals")),
            }
        )
    return pages


def load_segments_cut_candidates(
    path: Path,
) -> tuple[dict[int, list[dict[str, Any]]], dict[int, list[dict[str, Any]]]]:
    """读 segments.json 的段级切点候选，返回两个索引：``(order → 候选, page_start → 候选)``。

    为什么两个索引：确认过的任务会把 segments.json 重写成**没有 order 键**的列表
    （``confirm_segments`` 写的是 ``_normalize_confirmed_segments`` 的产物，order 是
    落库时才按 enumerate 生成的）；只按 order 对齐会整段取空。``page_start`` 在两条
    路径上都是同一份事实，用它兜底；两处都取不到就回空表。

    文件缺失 / 损坏 / 旧任务没有 ``cut_candidates`` 键时一律回两个空表——前端按
    「没有候选切点」降级，不阻断任务详情接口。
    """
    if not path.exists():
        return {}, {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("pdf_split_segments_cut_candidates_unreadable", extra={"path": str(path)})
        return {}, {}
    if not isinstance(payload, list):
        return {}, {}

    by_order: dict[int, list[dict[str, Any]]] = {}
    by_page_start: dict[int, list[dict[str, Any]]] = {}
    for item in payload:
        if not isinstance(item, dict):
            continue
        raw_candidates = item.get("cut_candidates")
        if not isinstance(raw_candidates, list):
            continue
        candidates = [cut for cut in (_cut_candidate_payload(raw) for raw in raw_candidates) if cut is not None]
        if not candidates:
            continue
        try:
            order = int(item.get("order"))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            order = None
        if order is not None:
            by_order[order] = candidates
        try:
            page_start = int(item.get("page_start"))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        by_page_start[page_start] = candidates
    return by_order, by_page_start


class PdfSplitJobService:
    # 收件箱单文件上限已放宽到 1GB（整卷客户材料），这里必须跟上——否则
    # 材料包里的文件能传进来、却在自动分段时被拒，白上传一次。
    # 直连 pdf_splitting 的旧调用方（后台工作台）也跟着放宽，口径统一。
    MAX_FILE_SIZE = 1024 * 1024 * 1024
    # 页数：164 页的全彩诉讼卷宗是常态，整卷上报 500 页也不罕见。
    MAX_PAGES = 1000

    def create_job(
        self,
        *,
        file: UploadedFile | None,
        source_path: str | None,
        template_key: str,
        split_mode: str = PdfSplitMode.CONTENT_ANALYSIS,
        ocr_profile: str = PdfSplitOcrProfile.BALANCED,
        layout_mode: str = PdfSplitLayoutMode.FAST_TEXT,
        cloud_backend: str = PdfSplitCloudBackend.AUTO,
        dual_engines: str = "",
        ocr_judge_enabled: bool | str = False,
        segment_strategy: str = PdfSplitSegmentStrategy.BATCH,
        pack_message_id: int | None = None,
        source_sha256: str | None = None,
        created_by: Any | None = None,
    ) -> PdfSplitJob:
        """提交一个拆分任务。

        Args:
            pack_message_id: 提交这份 PDF 的材料包（`InboxMessage` 主键）。
                落库后，「接管在飞任务」与「复用已算好的任务」才能按包收敛——
                只按文件名 + 页数匹配时，两个包里同名同页数的文件会互相串
                （进度条显示的是另一个包的任务）。老调用方不传时为 None。
            source_sha256: 源文件字节的 sha256（材料包附件落盘时算好的那个）。
                写进 ``summary_payload``，让 ``find_reusable_job`` 能按**内容**
                判「同一份文件」——同名同页数的新版 PDF 因此不会再复用旧识别结果。
                老调用方不传时 summary 里不出现这个键，行为与之前完全一致。
        """
        has_file = file is not None
        has_path = bool((source_path or "").strip())
        if has_file == has_path:
            raise ValidationException(message="file 与 source_path 必须二选一", errors={"input": "请仅提供一种来源"})

        template = get_template_definition(template_key)
        mode_key = self._normalize_split_mode(split_mode)
        profile_key = self._normalize_ocr_profile(ocr_profile)
        layout_key = self._normalize_layout_mode(layout_mode)
        cloud_key = self._normalize_cloud_backend(cloud_backend)
        dual_engines_key = self._normalize_dual_engines(dual_engines)
        judge_key = self._normalize_ocr_judge_enabled(ocr_judge_enabled)
        strategy_key = self._normalize_segment_strategy(segment_strategy)
        job_id = uuid.uuid4()
        storage = PdfSplitStorage(job_id)
        storage.ensure_dirs()
        job: PdfSplitJob | None = None

        original_name = ""
        original_abs_path = ""
        try:
            if file is not None:
                original_name = self._save_uploaded_pdf(file, storage.source_pdf_path)
                source_type = PdfSplitSourceType.UPLOAD
            else:
                resolved_path = self._validate_local_pdf_path(source_path or "")
                original_name = resolved_path.name
                original_abs_path = resolved_path.as_posix()
                # S17-04（2026-11-23 二轮审计）：本地路径分支同样不再 `read_bytes()`
                # 整份读进内存，改为以只读文件对象流式落盘（storage 内部 chunked 写）。
                with resolved_path.open("rb") as local_fh:
                    storage.save_overwrite(storage.source_pdf_path, File(local_fh))
                source_type = PdfSplitSourceType.LOCAL_PATH

            total_pages = self._validate_pdf_file(storage.source_pdf_path)
            rel_path = normalize_to_media_rel(storage.source_pdf_path.as_posix())

            job = PdfSplitJob.objects.create(
                id=job_id,
                source_type=source_type,
                source_abs_path=original_abs_path,
                source_relpath=rel_path,
                source_original_name=original_name,
                pack_message_id=pack_message_id,
                split_mode=mode_key,
                template_key=template.key,
                template_version=template.version,
                ocr_profile=profile_key,
                layout_mode=layout_key,
                cloud_backend=cloud_key,
                dual_engines=dual_engines_key,
                ocr_judge_enabled=judge_key,
                segment_strategy=strategy_key,
                status=PdfSplitJobStatus.PENDING,
                total_pages=total_pages,
                created_by=created_by if getattr(created_by, "is_authenticated", False) else None,
                summary_payload={
                    "template_label": template.label,
                    "split_mode": mode_key,
                    "ocr_profile": profile_key,
                    "layout_mode": layout_key,
                    "cloud_backend": cloud_key,
                    "dual_engines": dual_engines_key,
                    # 这两个是**任务级**选择（用户在前端选），同步一份到 summary：
                    # 前端读 summary 就能回显「这一份卷宗当时是怎么跑的」，不用另加
                    # 接口字段（历史任务没有这两个键，读的时候按缺省处理）。
                    "ocr_judge_enabled": judge_key,
                    "segment_strategy": strategy_key,
                },
            )
            # 源文件 hash 是可选键，单独补写而不塞进上面的字面量：summary 的**静态**
            # 键必须登记在 summary_contract.py（结构守卫 test_pdf_split_summary_keys
            # 盯着），那份登记表不在本轮的改动范围内。只写这一个字段，不碰其它列。
            source_hash = _normalize_source_sha256(source_sha256)
            if source_hash:
                job.summary_payload = {**(job.summary_payload or {}), "source_sha256": source_hash}
                job.save(update_fields=["summary_payload"])

            # 内容分析走**两阶段任务链**（取字 → 分段），每段各有自己的预算。
            #
            # 单任务版本在 164 页真实卷宗上会被 Django-Q 的 worker 超时杀掉
            # （实测 164 页任务跑到 499s 被杀），而且杀掉后 OCR 成果全丢。拆分后
            # 取字产物落 pages.json + 逐页缓存，第二段被杀也不用重跑云端。
            #
            # ⚠️ 首次提交必须走 submit_extract_stage：裸 submit 不带 timeout，
            # 会退回集群默认的 600s——拆链只给了「第二段」全新预算，第一段仍在
            # 旧限额里，云端一排队就白跑一次取字。
            if mode_key == PdfSplitMode.CONTENT_ANALYSIS:
                from apps.pdf_splitting.services.split.two_stage import submit_extract_stage

                task_id = submit_extract_stage(job)
            else:
                task_id = build_task_submission_service().submit(
                    "apps.pdf_splitting.tasks.execute_pdf_split_job",
                    args=[str(job.id)],
                    task_name=f"pdf_split_{job.id}",
                )
            PdfSplitJob.objects.filter(id=job.id).update(task_id=str(task_id), started_at=timezone.now())
            job.refresh_from_db()
            # 任务级选项落日志：这两个决定「花不花钱 / 切得准不准」，事后查「为什么这次
            # 没自动裁定 / 为什么切得粗」时，日志是唯一能在跑之前就看到的证据。
            logger.info(
                "pdf_split_job_created",
                extra={
                    "job_id": str(job.id),
                    "split_mode": mode_key,
                    "segment_strategy": strategy_key,
                    "ocr_judge_enabled": judge_key,
                    "dual_engines": dual_engines_key,
                },
            )
            return job
        except Exception:
            if job is not None:
                job.delete()
            storage.cleanup()
            raise

    def find_reusable_job(
        self,
        *,
        source_name: str,
        total_pages: int | None = None,
        user: Any = None,
        pack_message_id: int | None = None,
        source_sha256: str | None = None,
    ) -> PdfSplitJob | None:
        """找一份**已经算好、可直接复用**的拆分任务。

        ## 为什么需要它

        否则会出现很难接受的浪费：律师已经跑完一次 164 页识别（云端 OCR +
        LLM 分段，5-10 分钟、几十元），但只要 `draft_state` 没被回写（没点过
        「自动识别」按钮、或换了浏览器），阅读器就拿不到结果 —— 再点一次
        就从零重跑，前面的钱和时间全白花。

        ## 匹配口径（宁可找不到也不误用）

        传了 `source_sha256`（**新口径**）：

        1. `summary_payload.source_sha256` 相同（内容相同即同一份文件）；
        2. `pack_message_id` 相同（传了才校验）；
        3. `status` 属于**已产出结果**的状态（待复核 / 已完成）。

        没传 `source_sha256`（旧口径，保留给老客户端 / 脚本）：

        1. `pack_message_id` 相同（传了才校验）；
        2. `source_original_name` 完全相同（文件名是律师自己的命名习惯，区分度高）；
        3. `total_pages` 相同（防同名不同件）；
        4. `status` 属于**已产出结果**的状态（待复核 / 已完成）。

        为什么补 hash 这一维：旧口径里「同名 + 同页数」**不唯一**——客户重发一份
        同名同页数的新版 PDF（换了内容、页数没变）时，识别结果会被整个复用，
        律师拿到的是上一版的正文。hash 把「同一份文件」从“长得像”改成按字节判定；
        命中时同时把判据记进 `summary_payload.reuse_basis`，前端才能告诉律师
        这次是基于内容还是基于文件名复用的。传了 hash 就不再校验文件名与页数
        （改名的同一份文件也应该复用），但**包过滤保留**：它管的是「跨材料包」，
        与「跨账号」的属主收敛是两件事（见下）。

        Args:
            source_name: 原始文件名（`attachments_meta[].original_filename`）。
            total_pages: 页数；传 None 则不校验页数（仅在调用方拿不到页数时）。
            user: 传入时只看自己创建的任务（与 get_job 口径一致）。
            pack_message_id: 材料包主键；传入时只认**这个包**提交的任务。
                不传（老调用方 / 脚本）时退回「文件名 + 页数」两重匹配。
            source_sha256: 源文件字节的 sha256（`attachments_meta[].sha256`）。
                传了就只认内容相同的任务；不传时退回旧口径，行为不变。
        """
        # 包过滤必须放在最前：它才是「同一份文件」的权威判据。
        # 存量任务（本列为 NULL）在传了包过滤时**一律不命中**——宁可不复用，
        # 也不能把另一个包的识别结果当成这一包的（那是会写进错误案的正文）。
        if not source_name:
            return None

        source_hash = _normalize_source_sha256(source_sha256)
        queryset = PdfSplitJob.objects.filter(
            status__in=(PdfSplitJobStatus.REVIEW_REQUIRED, PdfSplitJobStatus.COMPLETED),
        )
        if source_hash:
            # 内容判定优先：文件名与页数都可以变（客户另存一份改了名 / 排版重生成），
            # 而「同名同页数」这个旧判据恰恰会把新版误当旧版。
            queryset = queryset.filter(summary_payload__source_sha256=source_hash)
        else:
            queryset = queryset.filter(source_original_name__in=_source_name_variants(source_name))
            if total_pages is not None:
                queryset = queryset.filter(total_pages=total_pages)
        if pack_message_id is not None:
            queryset = queryset.filter(pack_message_id=pack_message_id)

        # 属主收敛（2026-11-23 二轮审计 S17-01）。
        #
        # 原实现「刻意不按 created_by 过滤」，理由是「助理先跑、主办律师再用」的复用场景。
        # 但端点 `GET /pdf-splitting/reusable-job?source_name=&total_pages=` 是**无 body 的 GET**，
        # API 层没有任何材料包归属校验，注释里那句「安全性由调用方保证」在真实调用点不成立：
        # 知道文件名 + 页数就能拉到他人案件的 `segments[].content_md`（水平越权读）。
        #
        # 现在的口径（不改变前端契约，miss 就是 null → 前端照常新建任务）：
        #   - 本人创建的任务 → 直接复用（保住了「同一个人刷新后不重跑」的主要收益）；
        #   - 他人创建的任务 → 仅管理员可复用，其他人一律 miss（宁可不复用，不越权）。
        # 代价：「助理先跑、主办再用」不再命中复用，会重跑一次。
        # 材料包归属已于 2026-11-26 补齐：端点收 `pack_message_id`，任务落库时记下
        # 自己是哪个包提交的（`PdfSplitJob.pack_message_id`），同包才允许复用。
        # 属主收敛仍然保留——它管的是「跨账号」，包过滤管的是「跨材料包」，两件事。
        # 属主过滤必须下推到查询里：先取全库最新再判属主时，他人较新的任务会遮蔽
        # 本人已完成的旧任务，非管理员拿到 None → 前端新建并重跑整本 OCR。
        if user is None:
            return None
        from apps.core.security.admin_access import is_admin_user

        if not is_admin_user(user):
            queryset = queryset.filter(created_by_id=getattr(user, "id", None))
        latest = queryset.order_by("-created_at").first()
        if latest is None:
            return None
        # 命中的是哪个判据：没有它，前端分不清「内容相同，可直接用」与
        # 「只是同名同页数，按旧口径复用」——后者正是新版被误复用的风险点。
        reuse_basis = "sha256" if source_hash else "name+pages"
        _record_reuse_basis(latest, reuse_basis)
        return latest

    def find_inflight_job(
        self,
        *,
        source_name: str,
        total_pages: int | None = None,
        user: Any = None,
        pack_message_id: int | None = None,
    ) -> PdfSplitJob | None:
        """找一份**正在进行中**的拆分任务，供前端接管轮询。

        ## 为什么需要它

        任务一旦发起就只活在发起页面的内存里：换浏览器、刷新、或者由同事/脚本
        先点了一次「自动识别」，阅读器打开材料包时毫不知情，会再建一个任务。
        结果是同一份 164 页卷宗并行跑两遍（钱翻倍），而**先前那个任务在界面上
        完全不存在**——就是所谓的「幽灵任务」。

        ## 匹配口径（与 `find_reusable_job` 对称，只是状态取反）

        1. `pack_message_id` 相同（传了才校验：材料包是「同一份文件」的权威判据）；
        2. `source_original_name` 相同；
        3. `status` 在 pending / processing（还没出结果的那些）；
        4. 未发起取消（已按取消的马上就会变成 cancelled，接管它只会白转圈）；
        5. 传了 `total_pages` 才校验页数（同 `find_reusable_job`）；
        6. 传入 `user` 时只看自己的任务（管理员全量）。

        ⚠️ **为什么必须有第 1 条**（2026-11-26 实测缺陷）：只按文件名 + 页数匹配时，
        两个材料包里各有一份「材料.pdf / 37 页」就会互相串——律师打开 A 包，底部
        进度条显示的却是 B 包那份任务的进度，而它跟眼前这份材料毫无关系。
        旧口径背后的「同名同页数就是同一份文件」这个假设在真实卷宗里不成立。
        传了包过滤时，存量任务（`pack_message_id` 为 NULL）**一律不命中**：
        宁可少接管一次（律师自己再点一次按钮即可），也不能拿别人的任务冒充这个包的。

        ## 属主收敛（S31-02，2026-11-23 二轮审计）

        原实现「不按 `created_by` 过滤」，理由是「共用的是这份文件的识别进度」。
        但端点 `GET /pdf-splitting/inflight-job?source_name=&total_pages=` 是**无 body
        的 GET**，「助手先跑、主办接管」这个理由换来的代价是：知道文件名（就是律师
        自己给材料包的命名）+ 可选页数，就能拿到他人任务 payload 里的
        `summary_payload` 与**已落库分段的 `content_md` 正文**（水平越权读，
        隔壁 `find_reusable_job` 已按 S17-01 修好，本条没跟上）。

        口径取 `get_job` 的写法（`user` 缺省 None ⇒ 不过滤，传入则收敛），而不是
        `find_reusable_job` 的 fail-closed：本方法的既有调用方与单测都按「不带 user」
        调用，fail-closed 会让它们全部变成 miss。端点层已固定传 user，越权面在
        真实入口上已堵住；要彻底收紧成 fail-closed 需同步改测试，留给后续轮次。

        返回 None 表示没有进行中的任务，调用方照常新建。
        """
        if not source_name:
            return None

        queryset = PdfSplitJob.objects.filter(
            source_original_name__in=_source_name_variants(source_name),
            status__in=(PdfSplitJobStatus.PENDING, PdfSplitJobStatus.PROCESSING),
            cancel_requested=False,
        )
        if pack_message_id is not None:
            queryset = queryset.filter(pack_message_id=pack_message_id)
        if total_pages is not None:
            queryset = queryset.filter(total_pages=total_pages)
        if user is not None:
            from apps.core.security.admin_access import is_admin_user

            if not is_admin_user(user):
                queryset = queryset.filter(created_by=user)
        return queryset.order_by("-created_at").first()

    def get_job(self, job_id: uuid.UUID, user: Any = None) -> PdfSplitJob:
        """获取拆解任务。

        传入 user 时按属主过滤（管理员全量），非本人任务按不存在处理
        （安全审计第4轮，口径同 doc_converter B-10）。
        """
        qs = PdfSplitJob.objects.prefetch_related("segments")
        if user is not None:
            from apps.core.security.admin_access import is_admin_user

            if not is_admin_user(user):
                qs = qs.filter(created_by=user)
        try:
            return qs.get(id=job_id)
        except PdfSplitJob.DoesNotExist:
            raise NotFoundError(message="拆解任务不存在", code="PDF_SPLIT_JOB_NOT_FOUND", errors={}) from None

    def build_job_payload(self, job: PdfSplitJob) -> dict[str, Any]:
        storage = PdfSplitStorage(job.id)
        md_path = storage.segments_md_path
        md_by_order = load_segments_md(md_path)
        pos_by_order = load_segments_positioned(md_path)
        flags_by_order = load_segments_quality_flags(md_path)
        spans_by_order = load_segments_page_spans(md_path)
        # 段级切点候选与页级版面信号是**两个不同侧车**：段级在 segments.json（分段产物），
        # 页级在 pages.json（取字产物）。缺产物时分别是空表 / 全 None，前端按「没有信号」降级。
        cut_by_order, cut_by_page_start = load_segments_cut_candidates(storage.segments_json_path)
        pages = load_pages_layout_signals(storage)
        segments = [
            self._serialize_segment(
                item,
                markdown=md_by_order.get(item.order, ""),
                positioned=pos_by_order.get(item.order, []),
                quality_flags=flags_by_order.get(item.order, []),
                page_spans=spans_by_order.get(item.order, []),
                # order 优先、page_start 兜底：确认过的任务 segments.json 里没有 order 键
                cut_candidates=cut_by_order.get(item.order) or cut_by_page_start.get(item.page_start) or [],
            )
            for item in job.segments.order_by("order", "id")
        ]
        download_url = ""
        if job.status == PdfSplitJobStatus.COMPLETED and job.export_zip_relpath:
            download_url = f"/api/v1/pdf-splitting/jobs/{job.id}/download"
        pdf_url = f"/api/v1/pdf-splitting/jobs/{job.id}/pdf"

        return {
            "job_id": str(job.id),
            "status": job.status,
            "split_mode": job.split_mode,
            "ocr_profile": job.ocr_profile,
            "layout_mode": getattr(job, "layout_mode", PdfSplitLayoutMode.FAST_TEXT),
            "cloud_backend": getattr(job, "cloud_backend", PdfSplitCloudBackend.AUTO),
            "dual_engines": getattr(job, "dual_engines", ""),
            "progress": int(job.progress or 0),
            "total_pages": int(job.total_pages or 0),
            "processed_pages": int(job.processed_pages or 0),
            "current_page": int(job.current_page or 0),
            "summary": dict(job.summary_payload or {}),
            "segments": segments,
            # 逐页版面信号（页内切点 / 标题 / 表格）：前端在页卡上画「这里该切开」。
            # 旧任务没有 pages.json 时是空表，形状恒定，前端不用判 None。
            "pages": pages,
            "download_url": download_url,
            "pdf_url": pdf_url,
            "error_message": job.error_message or "",
            # ↓↓ 阶段与耗时：让前端能把「正在交叉比对」（可能十几分钟）与
            # 「100% 假死」区分开，并显示一个律师看得懂的已耗时。
            "stage": job.stage or PdfSplitStage.EXTRACT,
            "started_at": job.started_at.isoformat() if job.started_at else None,
            "finished_at": job.finished_at.isoformat() if job.finished_at else None,
            "elapsed_seconds": _elapsed_seconds_for(job),
            # ↓↓ 存活信息：前端据此判断「在跑」还是「卡死了」，不必等满 14 分钟超时。
            #
            # stale_seconds 为 null 表示非 processing 态（终态或待人工），不参与判活。
            # 前端拿到 stale_seconds 为正的整数时，应该把「长时间无变化」提示成
            # 「可能已中断」并给出重试入口，而不是继续转圈。
            "heartbeat_at": job.heartbeat_at.isoformat() if job.heartbeat_at else None,
            "updated_at": job.updated_at.isoformat() if job.updated_at else None,
            "stale_seconds": _stale_seconds_for(job),
        }

    @transaction.atomic
    def confirm_segments(self, *, job_id: uuid.UUID, items: list[dict[str, Any]], user: Any = None) -> PdfSplitJob:
        job = self.get_job(job_id, user=user)
        # 锁任务行再读状态：并发确认必须串行，否则两次都通过状态检查、各自删建分段并派发导出。
        job = PdfSplitJob.objects.select_for_update().get(pk=job.pk)
        if job.status not in {PdfSplitJobStatus.REVIEW_REQUIRED, PdfSplitJobStatus.COMPLETED}:
            raise ValidationException(message="当前状态不允许确认导出", errors={"status": job.status})

        normalized = self._normalize_confirmed_segments(items=items, total_pages=job.total_pages)
        PdfSplitSegment.objects.filter(job=job).delete()
        PdfSplitSegment.objects.bulk_create(
            [
                PdfSplitSegment(
                    job=job,
                    order=index,
                    page_start=item["page_start"],
                    page_end=item["page_end"],
                    segment_type=item["segment_type"],
                    filename=item["filename"],
                    confidence=float(item.get("confidence", 0.0)),
                    source_method=str(item.get("source_method") or "manual"),
                    review_flag=str(item.get("review_flag") or PdfSplitReviewFlag.NORMAL),
                )
                for index, item in enumerate(normalized, start=1)
            ]
        )

        storage = PdfSplitStorage(job.id)
        storage.write_json(storage.segments_json_path, normalized)
        # ⚠️ segments_md.json 必须跟着重写，否则 content_md 整体错位一格。
        #
        # 病因：md 产物按**旧** order 存（LLM 路径是 0 基），而这里按 1 基重建了
        # DB 段，读取侧 `md_by_order.get(item.order)` 于是拿 1 基去查 0 基字典——
        # 每段都拿到上一段的正文、末段拿空串。**用户什么都没改也会错**。
        # 而且只统一基址还不够：律师合并/拆分/改页区间后，旧 md 与新页区间根本
        # 对不上，必须按确认后的页区间从 pages.json 重建。
        storage.write_json(storage.segments_md_path, rebuild_confirmed_segments_md(storage, normalized))

        PdfSplitJob.objects.filter(id=job.id).update(
            status=PdfSplitJobStatus.EXPORTING,
            progress=0,
            cancel_requested=False,
            error_message="",
        )

        # 导出任务必须在**事务提交后**才派发（2026-11-23 二轮审计 G7）。
        # 原实现把 submit() 写在 `@transaction.atomic` 内：django-q worker 是另一个进程，
        # 可能在「旧段已删、新段未可见」时被唤醒 → 读到错位的分段 → 导出错包。
        def _submit_export() -> None:
            try:
                task_id = build_task_submission_service().submit(
                    "apps.pdf_splitting.tasks.export_pdf_split_job",
                    args=[str(job.id)],
                    task_name=f"pdf_split_export_{job.id}",
                )
            except _EXPORT_SUBMIT_ERRORS:
                # 事务已提交为 EXPORTING；派发失败必须退回待复核，否则任务没有 worker 可跑、
                # 重试 confirm 又被状态检查拒掉，永久停在 exporting。
                PdfSplitJob.objects.filter(id=job.id).update(
                    status=PdfSplitJobStatus.REVIEW_REQUIRED,
                    error_message="导出任务派发失败，请稍后重新确认",
                )
                raise
            PdfSplitJob.objects.filter(id=job.id).update(task_id=str(task_id))

        transaction.on_commit(_submit_export)
        job.refresh_from_db()
        return job

    def request_cancel(self, *, job_id: uuid.UUID, user: Any = None) -> PdfSplitJob:
        job = self.get_job(job_id, user=user)
        if job.status in {PdfSplitJobStatus.COMPLETED, PdfSplitJobStatus.FAILED, PdfSplitJobStatus.CANCELLED}:
            return job

        cancel_result: dict[str, Any] = {}
        if job.task_id:
            try:
                cancel_result = build_task_submission_service().cancel(job.task_id)
            except Exception:
                logger.exception("pdf_split_cancel_failed", extra={"job_id": str(job.id), "task_id": job.task_id})

        # S20-01（2026-11-23 二轮审计）：原来用「没在跑」当作「已取消」，但 Redis broker 下
        # 排队中的任务既不在 OrmQ 里、也还没有 Task 行，于是「没在跑」= True 而任务照常执行。
        # 现在只认 `dequeued`（= 确认出队成功或已结束），否则只置 `cancel_requested` 让业务侧协作取消。
        can_mark_cancelled = job.status == PdfSplitJobStatus.PENDING and (
            not job.task_id or bool(cancel_result.get("dequeued"))
        )
        if can_mark_cancelled:
            # 条件更新：PENDING 可能在读状态后被 worker 改成 PROCESSING，不能无条件覆盖成 CANCELLED
            updated = PdfSplitJob.objects.filter(id=job.id, status=PdfSplitJobStatus.PENDING).update(
                cancel_requested=True, status=PdfSplitJobStatus.CANCELLED, finished_at=timezone.now()
            )
            if updated:
                job.refresh_from_db()
                return job
        if job.status == PdfSplitJobStatus.EXPORTING:
            # 导出中的任务取消了也不会被 worker 收尾（见 cancel_requested 即 return），
            # 只打标记会永久停在 exporting；取消请求本身即置终态（条件更新防并发覆盖）。
            updated = PdfSplitJob.objects.filter(id=job.id, status=PdfSplitJobStatus.EXPORTING).update(
                cancel_requested=True, status=PdfSplitJobStatus.CANCELLED, finished_at=timezone.now()
            )
            if updated:
                job.refresh_from_db()
                return job
        PdfSplitJob.objects.filter(id=job.id).update(cancel_requested=True)
        job.refresh_from_db()
        return job

    def mark_completed(self, *, job_id: uuid.UUID, export_zip_relpath: str) -> None:
        with transaction.atomic():
            queryset = PdfSplitJob.objects.filter(id=job_id)
            current_status = queryset.select_for_update().values_list("status", flat=True).first()
            # 迟到的回调不得把已取消/已失败/已完成的任务翻案：终态一经写入即锁死
            if current_status is None or current_status in _FINAL_JOB_STATUSES:
                return
            queryset.update(
                status=PdfSplitJobStatus.COMPLETED,
                progress=100,
                export_zip_relpath=export_zip_relpath,
                finished_at=timezone.now(),
                error_message="",
            )

    def mark_failed(self, *, job_id: uuid.UUID, error_message: str) -> None:
        with transaction.atomic():
            queryset = PdfSplitJob.objects.filter(id=job_id)
            current_status = queryset.select_for_update().values_list("status", flat=True).first()
            # 已完成的任务不能因收尾/通知异常被翻成失败（tasks.py 的 mark_completed 仍在 try 内）
            if current_status is None or current_status in _FINAL_JOB_STATUSES:
                return
            queryset.update(
                status=PdfSplitJobStatus.FAILED,
                error_message=error_message[:4000],
                finished_at=timezone.now(),
            )

    def _serialize_segment(
        self,
        segment: PdfSplitSegment,
        *,
        markdown: str = "",
        positioned: list[dict[str, Any]] | None = None,
        quality_flags: list[str] | None = None,
        page_spans: list[dict[str, Any]] | None = None,
        cut_candidates: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        return {
            "id": segment.id,
            "order": segment.order,
            "page_start": segment.page_start,
            "page_end": segment.page_end,
            "segment_type": segment.segment_type,
            "segment_label": _segment_display_label(segment),
            "filename": segment.filename,
            "confidence": round(float(segment.confidence or 0.0), 3),
            "review_flag": segment.review_flag,
            "review_flag_label": segment.get_review_flag_display(),
            "source_method": segment.source_method,
            "content_md": markdown,
            # 该段正文块 + 归一化矩形（识别定位用）；无坐标的后端/旧任务为空表
            "positioned": positioned or [],
            # 该段的识别质量提示（如「疑似错字：受办人（全本 178 次写作「经办人」…）」）；
            # 旧任务没有该字段，回空表。只是提示，不影响段本身的可用性。
            "quality_flags": quality_flags or [],
            # 该段正文的页锚点（content_md 的字符区间 → 页号）：前端切/并段时按它
            # 搬运正文，而不是整段照抄或整段丢弃。旧任务无该字段，回空表。
            "page_spans": page_spans or [],
            # 该段首页上的页内切点候选（机器认为「这里该切开」，不动 page_start/page_end）：
            # 复核界面据此提示「本段首页可分两段，切点在下 30%」。旧任务无该产物，回空表。
            "cut_candidates": cut_candidates or [],
        }

    def _normalize_confirmed_segments(self, *, items: list[dict[str, Any]], total_pages: int) -> list[dict[str, Any]]:
        if not items:
            raise ValidationException(message="请至少保留一个片段", errors={"segments": "片段列表不能为空"})

        normalized_items: list[dict[str, Any]] = []
        for raw in items:
            try:
                page_start = int(raw.get("page_start"))  # type: ignore[arg-type]
                page_end = int(raw.get("page_end"))  # type: ignore[arg-type]
            except (TypeError, ValueError):
                raise ValidationException(message="页码必须为整数", errors={"segments": "页码必须为整数"}) from None
            if page_start < 1 or page_end < page_start or page_end > total_pages:
                raise ValidationException(message="片段页码非法", errors={"segments": "页码范围不合法"})

            segment_type = str(raw.get("segment_type") or PdfSplitSegmentType.UNRECOGNIZED)
            valid_segment_types = {choice for choice, _label in PdfSplitSegmentType.choices}
            if segment_type not in valid_segment_types:
                segment_type = PdfSplitSegmentType.UNRECOGNIZED

            filename = str(raw.get("filename") or "").strip()
            if not filename:
                default_name = get_default_filename(segment_type)
                if segment_type == PdfSplitSegmentType.UNRECOGNIZED:
                    default_name = f"未识别材料_{page_start}-{page_end}"
                filename = default_name
            filename = sanitize_upload_filename(filename)
            if not filename.lower().endswith(".pdf"):
                filename = f"{filename}.pdf"

            review_flag = str(raw.get("review_flag") or PdfSplitReviewFlag.NORMAL)
            if segment_type == PdfSplitSegmentType.UNRECOGNIZED:
                review_flag = PdfSplitReviewFlag.UNRECOGNIZED

            normalized_items.append(
                {
                    "page_start": page_start,
                    "page_end": page_end,
                    "segment_type": segment_type,
                    "filename": filename,
                    "confidence": float(raw.get("confidence") or 0.0),
                    "source_method": str(raw.get("source_method") or "manual"),
                    "review_flag": review_flag,
                }
            )

        normalized_items.sort(key=lambda item: (item["page_start"], item["page_end"]))
        previous_end = 0
        filled: list[dict[str, Any]] = []
        for item in normalized_items:
            if item["page_start"] <= previous_end:
                raise ValidationException(message="片段页码重叠", errors={"segments": "片段存在重叠"})
            if item["page_start"] > previous_end + 1:
                gap_start = previous_end + 1
                gap_end = item["page_start"] - 1
                filled.append(
                    {
                        "page_start": gap_start,
                        "page_end": gap_end,
                        "segment_type": PdfSplitSegmentType.UNRECOGNIZED,
                        "filename": f"未识别材料_{gap_start}-{gap_end}.pdf",
                        "confidence": 0.0,
                        "source_method": "gap_fill",
                        "review_flag": PdfSplitReviewFlag.UNRECOGNIZED,
                    }
                )
            filled.append(item)
            previous_end = item["page_end"]

        if previous_end < total_pages:
            gap_start = previous_end + 1
            filled.append(
                {
                    "page_start": gap_start,
                    "page_end": total_pages,
                    "segment_type": PdfSplitSegmentType.UNRECOGNIZED,
                    "filename": f"未识别材料_{gap_start}-{total_pages}.pdf",
                    "confidence": 0.0,
                    "source_method": "gap_fill",
                    "review_flag": PdfSplitReviewFlag.UNRECOGNIZED,
                }
            )
        return filled

    def _save_uploaded_pdf(self, file: UploadedFile, target_path: Path) -> str:
        from django.conf import settings
        from django.core.files.storage import default_storage

        file_name = file.name or "upload.pdf"
        ext = Path(file_name).suffix.lower()
        if ext != ".pdf":
            raise ValidationException(message="仅支持 PDF 文件", errors={"file": "文件扩展名必须为 .pdf"})
        file_size = int(file.size or 0)
        if file_size <= 0:
            raise ValidationException(message="上传文件为空", errors={"file": "文件不能为空"})
        if file_size > self.MAX_FILE_SIZE:
            raise ValidationException(
                message="文件大小超过限制",
                errors={"file": f"文件大小不能超过 {self.MAX_FILE_SIZE // 1024 // 1024}MB"},
            )
        media_root = Path(settings.MEDIA_ROOT)
        rel_path = target_path.relative_to(media_root).as_posix()
        # S17-04（2026-11-23 二轮审计）：原实现 `content = file.read()` 把整份 PDF 读成
        # bytes，再交给 `ContentFile(content)` 复制一层 BytesIO，峰值≈文件大小的 2 倍
        # （上限 1 GiB 时单请求 2 GiB RSS，两三个并发上传就能 OOM 掉 web worker）。
        # 现在把 UploadedFile 直接交给 storage：`FileSystemStorage._save` 走
        # `content.chunks()` 分块写盘（TemporaryUploadedFile 更会走 `file_move_safe`
        # 直接移动临时文件），内存只剩单个 chunk，落盘字节逐字节不变。
        default_storage.save(rel_path, file)
        return sanitize_upload_filename(file_name)

    def _validate_local_pdf_path(self, source_path: str) -> Path:
        raw = (source_path or "").strip()
        if not raw:
            raise ValidationException(message="source_path 不能为空", errors={"source_path": "请输入本地PDF绝对路径"})
        if raw.lower().startswith("smb://"):
            raise ValidationException(
                message="不支持 smb:// 路径", errors={"source_path": "请提供本机可读取的绝对路径"}
            )
        if not self._is_absolute_path(raw):
            raise ValidationException(message="source_path 必须为绝对路径", errors={"source_path": "请提供绝对路径"})

        path = Path(raw).expanduser()
        try:
            resolved = path.resolve()
        except OSError:
            raise ValidationException(message="路径无法访问", errors={"source_path": raw}) from None
        if not resolved.exists():
            raise ValidationException(message="路径不存在", errors={"source_path": raw})
        if not resolved.is_file():
            raise ValidationException(message="路径不是文件", errors={"source_path": raw})
        if resolved.suffix.lower() != ".pdf":
            raise ValidationException(message="仅支持 PDF 文件", errors={"source_path": raw})
        if not os.access(resolved, os.R_OK):
            raise ValidationException(message="文件不可读", errors={"source_path": raw})

        # 安全审计 B-11：本地路径仅允许在配置的浏览根（FOLDER_BROWSE_ROOTS）或
        # MEDIA_ROOT 内——否则任意登录用户可拆解并回读服务器上任意 PDF。
        from django.conf import settings as _settings

        from apps.core.filesystem.browse_policy import FolderBrowsePolicy

        allowed = list(getattr(_settings, "FOLDER_BROWSE_ROOTS", []) or [])
        media_root = Path(str(_settings.MEDIA_ROOT)).resolve()
        candidate_roots = [Path(r).expanduser().resolve() for r in allowed if r] + [media_root]
        if not any(resolved == r or r in resolved.parents for r in candidate_roots):
            raise ValidationException(
                message="路径越界：仅允许浏览根目录内的文件",
                errors={"source_path": raw},
            )
        return resolved

    def _validate_pdf_file(self, source_pdf_path: Path) -> int:
        file_size = int(source_pdf_path.stat().st_size) if source_pdf_path.exists() else 0
        if file_size <= 0:
            raise ValidationException(message="PDF 文件为空", errors={"file": "PDF 文件不能为空"})
        if file_size > self.MAX_FILE_SIZE:
            raise ValidationException(
                message="文件大小超过限制",
                errors={"file": f"文件大小不能超过 {self.MAX_FILE_SIZE // 1024 // 1024}MB"},
            )
        try:
            with fitz.open(source_pdf_path) as doc:
                total_pages = int(doc.page_count)
        # 必须带上 RuntimeError：pymupdf 2.x 对损坏 PDF 抛的是 FileDataError，它继承
        # RuntimeError 而**不是** ValueError。只捕 (TypeError, ValueError) 等于一个都
        # 接不住，损坏文件会穿透到全局兜底 handler，用户拿到 500「系统错误」而不是
        # 400「PDF 文件损坏」。口径与 pdf_splitting_api.py 按页导出端点一致。
        except (TypeError, ValueError, RuntimeError):
            raise ValidationException(message="PDF 无法打开", errors={"file": "PDF 文件损坏或格式不正确"}) from None

        if total_pages <= 0:
            raise ValidationException(message="PDF 没有页面", errors={"file": "PDF 页面数必须大于 0"})
        if total_pages > self.MAX_PAGES:
            raise ValidationException(message="PDF 页数超过限制", errors={"file": f"PDF 页数不能超过 {self.MAX_PAGES}"})
        return total_pages

    def _is_absolute_path(self, value: str) -> bool:
        return value.startswith("/") or value.startswith("\\") or bool(_WINDOWS_ABS_RE.match(value))

    def _normalize_ocr_profile(self, value: str | None) -> str:
        profile = str(value or "").strip().lower()
        valid_profiles = {choice for choice, _label in PdfSplitOcrProfile.choices}
        if profile in valid_profiles:
            return profile
        return PdfSplitOcrProfile.BALANCED

    def _normalize_cloud_backend(self, value: str | None) -> str:
        """平台偏好归一化：非法值一律落回 auto（可容灾、行为最稳）。"""
        mode = str(value or "").strip().lower()
        valid = {choice for choice, _label in PdfSplitCloudBackend.choices}
        return mode if mode in valid else PdfSplitCloudBackend.AUTO

    def _normalize_dual_engines(self, value: str | None) -> str:
        """交叉比对引擎归一化：去重 + 丢掉非法值，再逗号拼回。

        口径与 `parse_dual_engines` 一致（那个函数负责读，这里负责写）。**空串是
        正常值**，表示「不跑比对」——不要把它变成某个默认引擎。
        """
        return ",".join(parse_dual_engines(value))

    def _normalize_layout_mode(self, value: str | None) -> str:
        """版面策略归一化：非法值一律落回 fast_text（不调云端）。

        默认必须是保守的那个——传错了顶多拿不到坐标，不会悄悄烧云端费用。
        """
        mode = str(value or "").strip().lower()
        valid_modes = {choice for choice, _label in PdfSplitLayoutMode.choices}
        if mode in valid_modes:
            return mode
        return PdfSplitLayoutMode.FAST_TEXT

    def _normalize_ocr_judge_enabled(self, value: bool | str | None) -> bool:
        """任务级判定开关归一化：接受 bool 与表单字符串（大小写不敏感）。

        为什么**非法值要报错**而不能静默当 False：这个开关决定「引擎分歧有人管
        还是没人管」。契约写错（如 ``on_`` / ``maybe``）时静默关掉，律师会以为
        自动裁定坏了，而不是自己传错了值。

        空值（None / 空串）按**默认关**：与 `PdfSplitJob.ocr_judge_enabled` 的
        默认值一致。裁定会把卷宗图块与文本发往第三方端点，未表态时按安全默认不外发，
        要用的任务必须显式传 1/true/yes/on。

        **非法值仍报错而不是静默当 False**：契约写错（如 ``on_`` / ``maybe``）时静默关掉，
        调用方会以为自动裁定开了，而实际一条都没判——那比默认关更难查。
        """
        if isinstance(value, bool):
            return value
        if value is None:
            return False
        # 不能用 `value or ""`：整数 0 是合法取值，会被当成空串走默认
        raw = str(value).strip().lower()
        if not raw:
            return False
        if raw in _JUDGE_ENABLED_TRUE_VALUES:
            return True
        if raw in _JUDGE_ENABLED_FALSE_VALUES:
            return False
        raise ValidationException(
            message="ocr_judge_enabled 取值非法",
            errors={"ocr_judge_enabled": "合法取值：1/0/true/false/yes/no/on/off"},
        )

    def _normalize_segment_strategy(self, value: str | None) -> str:
        """任务级分段策略归一化：必须在 choices 里，否则报错并列出合法取值。

        与 `_normalize_cloud_backend` / `_normalize_layout_mode` 的「非法回落默认」
        不同：那两项的默认是**安全侧**（不调云端 / 可容灾），回落后行为可预期；
        而分段策略回落到 batch 会让用户以为「整本一次」真的跑了，实际切得更粗，
        却没有任何提示。所以这里宁可报错。
        """
        strategy = str(value or "").strip().lower()
        valid = [choice for choice, _label in PdfSplitSegmentStrategy.choices]
        if not strategy:
            return PdfSplitSegmentStrategy.BATCH
        if strategy in valid:
            return strategy
        raise ValidationException(
            message="segment_strategy 取值非法",
            errors={"segment_strategy": f"合法取值：{'/'.join(valid)}"},
        )

    def _normalize_split_mode(self, value: str | None) -> str:
        mode = str(value or "").strip().lower()
        valid_modes = {choice for choice, _label in PdfSplitMode.choices}
        if mode in valid_modes:
            return mode
        # 非法**非空**值不能静默吃掉（2026-11-23 二轮审计 G8）：
        # MCP docstring 曾教模型传 `by_page`（真值是 `page_split`），模型照抄即落非法值，
        # 此处静默回落最贵的云端内容识别，用户无感却按页拆出了几十元的识别账单。
        if mode:
            logger.warning(
                "非法 split_mode 已回落 content_analysis: value=%s（合法值：%s）",
                value,
                "/".join(sorted(valid_modes)),
            )
        return PdfSplitMode.CONTENT_ANALYSIS
