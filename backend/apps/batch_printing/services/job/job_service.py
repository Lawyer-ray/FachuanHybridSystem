from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Any

from django.core.files.storage import default_storage
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.batch_printing.models import (
    BatchPrintFileType,
    BatchPrintItem,
    BatchPrintItemStatus,
    BatchPrintJob,
    BatchPrintJobStatus,
)
from apps.batch_printing.services.execution import MacPrintExecutorService, RuleService
from apps.batch_printing.services.job.file_prepare_service import FilePrepareService
from apps.batch_printing.services.preset import PresetDiscoveryService
from apps.batch_printing.services.storage import BatchPrintStorage
from apps.core.constants import LARGE_FILE_MAX_SIZE
from apps.core.dependencies.core import build_task_submission_service
from apps.core.exceptions import NotFoundError, ValidationException
from apps.core.security.admin_access import is_admin_user
from apps.core.services.storage_service import normalize_to_media_rel, sanitize_upload_filename

logger = logging.getLogger("apps.batch_printing")

_ALLOWED_SUFFIX = {".pdf", ".docx"}
_MAX_FILE_SIZE = LARGE_FILE_MAX_SIZE

#: 批量打印任务的 django-q 硬超时估算用的三个常数（秒）。
#:
#: 为什么必须显式传 timeout：`execute_job` 逐个文件跑 subprocess（prepare + lp，
#: 单次最长 120s，见 `mac_print_executor_service` / `file_prepare_service`），
#: 整批很容易超过集群默认 600s；一旦撞上硬超时，django-q 直接销毁 worker，
#: job 就永远停在 processing（`tasks.py` 的 except 拿不到这一次机会）。
_JOB_TIMEOUT_BASE_SECONDS = 120
_JOB_TIMEOUT_PER_FILE_SECONDS = 240
_JOB_TIMEOUT_MAX_SECONDS = 7200


def estimate_job_timeout_seconds(total_count: int) -> int:
    """按文件数估算 django-q 硬超时（秒）：固定开销 + 每文件预算，上限 7200。

    每文件 240s = prepare + lp 各 120s 上限；上限 7200s 与 `doc_converter`
    的转换任务同一量级，再长就交给 `recovery.sweep_stale_jobs` 按心跳兜底收口。

    重复投递不会多打一串纸：`execute_job` 开头就靠
    `PENDING → PROCESSING` 的原子抢占早退（已经 processing 的 job 直接 return）。
    """
    return min(
        _JOB_TIMEOUT_MAX_SECONDS,
        _JOB_TIMEOUT_BASE_SECONDS + max(0, int(total_count)) * _JOB_TIMEOUT_PER_FILE_SECONDS,
    )


class BatchPrintJobService:
    def __init__(
        self,
        *,
        rule_service: RuleService,
        preset_discovery_service: PresetDiscoveryService,
        file_prepare_service: FilePrepareService,
        print_executor_service: MacPrintExecutorService,
    ) -> None:
        self._rule_service = rule_service
        self._preset_discovery_service = preset_discovery_service
        self._file_prepare_service = file_prepare_service
        self._print_executor_service = print_executor_service

    def list_jobs(self, *, status: str = "", keyword: str = "", user: Any = None) -> list[BatchPrintJob]:
        """任务列表。**非管理员只能看到自己创建的任务**。

        历史坑（2026-11-23 二轮审计 G14）：签名原无 ``user``，查询也无任何属主过滤，
        任意登录律师可列出/取消/删除**全所**批量打印任务（含文件名与错误信息）。
        与 ``apps/image_rotation`` 已收敛的口径对齐：默认按 ``created_by`` 收敛，管理员放宽。
        """
        queryset = BatchPrintJob.objects.select_related("created_by").order_by("-created_at")
        if user is not None and not is_admin_user(user):
            queryset = queryset.filter(created_by=user)

        normalized_status = status.strip()
        if normalized_status:
            queryset = queryset.filter(status=normalized_status)

        normalized_keyword = keyword.strip()
        if normalized_keyword:
            queryset = queryset.filter(
                Q(task_id__icontains=normalized_keyword)
                | Q(error_message__icontains=normalized_keyword)
                | Q(items__source_original_name__icontains=normalized_keyword)
            ).distinct()

        return list(queryset)

    def create_job(
        self, *, files: list[UploadedFile], created_by: Any | None = None
    ) -> BatchPrintJob:  # pragma: no cover
        if not files:
            raise ValidationException(message="请至少上传一个文件", errors={"files": "不能为空"})

        self._preset_discovery_service.sync_presets()

        job: BatchPrintJob | None = None
        storage: BatchPrintStorage | None = None
        task_submitted = False
        total_count = 0
        try:
            # 建 job / 落盘 / 明细与 total_count 同一事务：进程崩在提交前不会留孤儿 PENDING 任务。
            with transaction.atomic():
                job = BatchPrintJob.objects.create(
                    status=BatchPrintJobStatus.PENDING,
                    created_by=created_by if getattr(created_by, "is_authenticated", False) else None,
                    capability_payload=self._file_prepare_service.get_capability_snapshot(),
                )

                storage = BatchPrintStorage(job.id)
                storage.ensure_dirs()
                items: list[BatchPrintItem] = []

                for index, upload in enumerate(files, start=1):
                    original_name = sanitize_upload_filename(upload.name or f"upload_{index}.pdf")
                    suffix = Path(original_name).suffix.lower()
                    if suffix not in _ALLOWED_SUFFIX:
                        raise ValidationException(
                            message="仅支持 PDF 与 DOCX",
                            errors={"file": f"{original_name} 扩展名不受支持"},
                        )
                    if upload.size and upload.size > _MAX_FILE_SIZE:
                        raise ValidationException(
                            message=f"文件大小超过限制（最大 {_MAX_FILE_SIZE // (1024 * 1024)}MB）",
                            errors={"file": f"{original_name} 文件过大"},
                        )

                    source_path = storage.source_file_path(order=index, filename=original_name)
                    saved_name = default_storage.save(storage.rel_path_of(source_path), upload)
                    relpath = saved_name
                    file_type = BatchPrintFileType.PDF if suffix == ".pdf" else BatchPrintFileType.DOCX

                    matched = self._rule_service.find_target(filename=original_name)
                    matched_rule = matched[0] if matched else None
                    matched_preset = matched[1] if matched else None

                    items.append(
                        BatchPrintItem(
                            job=job,
                            order=index,
                            source_original_name=original_name,
                            source_relpath=relpath,
                            file_type=file_type,
                            matched_rule=matched_rule,
                            matched_keyword=(matched_rule.keyword if matched_rule else ""),
                            target_preset=matched_preset,
                            target_printer_name=(matched_preset.printer_name if matched_preset else ""),
                            target_preset_name=(matched_preset.preset_name if matched_preset else ""),
                        )
                    )

                BatchPrintItem.objects.bulk_create(items)
                total_count = len(items)
                BatchPrintJob.objects.filter(id=job.id).update(total_count=total_count)

            assert job is not None
            task_id = build_task_submission_service().submit(
                "apps.batch_printing.tasks.execute_batch_print_job",
                args=[str(job.id)],
                task_name=f"batch_print_{job.id}",
                timeout=estimate_job_timeout_seconds(total_count),
            )
            task_submitted = True
            BatchPrintJob.objects.filter(id=job.id).update(task_id=str(task_id))
            job.refresh_from_db()
            return job
        except Exception:
            # 入队成功后 job 不能删（队列任务马上会跑，删了只会留下指向空任务 id 的孤儿任务）。
            if not task_submitted:
                if storage is not None:
                    try:
                        storage.cleanup()
                    except OSError:
                        logger.exception(
                            "batch_print_storage_cleanup_failed",
                            extra={"job_id": str(job.id) if job else ""},
                        )
                if job is not None:
                    job.delete()
            raise

    def get_job(self, job_id: uuid.UUID, *, user: Any = None) -> BatchPrintJob:
        try:
            job = (
                BatchPrintJob.objects.select_related("created_by")
                .prefetch_related("items__matched_rule", "items__target_preset")
                .get(id=job_id)
            )
        except BatchPrintJob.DoesNotExist:
            raise NotFoundError(message="批量打印任务不存在", code="BATCH_PRINT_JOB_NOT_FOUND", errors={}) from None
        self._ensure_owner(job, user)
        return job

    def _ensure_owner(self, job: BatchPrintJob, user: Any) -> None:
        """非管理员访问他人任务一律按「不存在」处理（不泄露存在性）。"""
        if user is None or is_admin_user(user):
            return
        if job.created_by_id != getattr(user, "id", None):
            raise NotFoundError(message="批量打印任务不存在", code="BATCH_PRINT_JOB_NOT_FOUND", errors={})

    def request_cancel(self, *, job_id: uuid.UUID, user: Any = None) -> BatchPrintJob:  # pragma: no cover
        job = self.get_job(job_id, user=user)
        if job.status in {
            BatchPrintJobStatus.COMPLETED,
            BatchPrintJobStatus.PARTIAL_FAILED,
            BatchPrintJobStatus.FAILED,
            BatchPrintJobStatus.CANCELLED,
        }:
            return job

        cancel_result: dict[str, Any] = {}
        if job.task_id:
            try:
                cancel_result = build_task_submission_service().cancel(job.task_id)
            except Exception:
                logger.exception("batch_print_cancel_failed", extra={"job_id": str(job.id), "task_id": job.task_id})

        updates: dict[str, Any] = {"cancel_requested": True}
        # 取消失败/结果未知（空 dict）时不能谎报已取消：按 submission.cancel 的 `dequeued`
        # （确认出队或已结束）判定；Redis broker 下 running=False 但仍在队列里，不能据此标已取消。
        queue_cancelled = (
            bool(cancel_result.get("dequeued"))
            or bool(cancel_result.get("queue_deleted"))
            or bool(cancel_result.get("finished"))
        )
        can_mark_cancelled = job.status == BatchPrintJobStatus.PENDING and (not job.task_id or queue_cancelled)
        if can_mark_cancelled:
            updates.update(status=BatchPrintJobStatus.CANCELLED, finished_at=timezone.now())

        BatchPrintJob.objects.filter(id=job.id).update(**updates)
        job.refresh_from_db()
        return job

    def delete_job(self, *, job_id: uuid.UUID, user: Any = None) -> None:
        job = self.get_job(job_id, user=user)
        if job.status in {BatchPrintJobStatus.PENDING, BatchPrintJobStatus.PROCESSING}:
            raise ValidationException(
                message="请先等待任务结束或取消后再删除",
                errors={"status": job.status},
            )
        job.delete()

    def build_job_summary_payload(self, *, job: BatchPrintJob) -> dict[str, Any]:
        created_by_name = ""
        if job.created_by is not None:
            created_by_name = str(
                getattr(job.created_by, "username", "")
                or getattr(job.created_by, "name", "")
                or getattr(job.created_by, "full_name", "")
                or ""
            )

        return {
            "job_id": str(job.id),
            "status": job.status,
            "total_count": int(job.total_count),
            "processed_count": int(job.processed_count),
            "success_count": int(job.success_count),
            "failed_count": int(job.failed_count),
            "progress": int(job.progress),
            "cancel_requested": bool(job.cancel_requested),
            "task_id": job.task_id or "",
            "created_by_id": job.created_by_id,
            "created_by_name": created_by_name,
            "capability_payload": job.capability_payload or {},
            "summary_payload": job.summary_payload or {},
            "error_message": job.error_message or "",
            "created_at": job.created_at,
            "started_at": job.started_at,
            "finished_at": job.finished_at,
        }

    def build_job_item_payload(self, *, item: BatchPrintItem) -> dict[str, Any]:
        return {
            "id": item.id,
            "order": item.order,
            "filename": item.source_original_name,
            "source_relpath": item.source_relpath,
            "prepared_relpath": item.prepared_relpath or "",
            "file_type": item.file_type,
            "status": item.status,
            "matched_rule_id": item.matched_rule_id,
            "matched_keyword": item.matched_keyword,
            "target_preset_id": item.target_preset_id,
            "target_printer_name": item.target_printer_name,
            "target_preset_name": item.target_preset_name,
            "cups_job_id": item.cups_job_id or "",
            "error_message": item.error_message or "",
            "started_at": item.started_at,
            "finished_at": item.finished_at,
        }

    def build_job_payload(self, *, job: BatchPrintJob) -> dict[str, Any]:
        payload = self.build_job_summary_payload(job=job)
        payload["items"] = [self.build_job_item_payload(item=item) for item in job.items.order_by("order", "id")]
        return payload

    # 注意：**不要**给 execute_job 加 `@transaction.atomic`（S30-02，2026-11-23 二轮审计）。
    # 它内部按文件循环调用 `subprocess.run(..., timeout=120)`，整轮可能几分钟到十几分钟，
    # 包在一个事务里会有三个后果：①进度 `.update()` 对其它会话不可见（用户看着不动）
    # ②`request_cancel` 的写入被行锁挡住（取消不生效）③长事务拖住 vacuum。
    # 这里每一步 DB 写本身已是原子的，失败时按 item 粒度标记即可。
    def execute_job(self, *, job_id: uuid.UUID) -> None:  # pragma: no cover
        job = self.get_job(job_id)
        if job.status in {
            BatchPrintJobStatus.COMPLETED,
            BatchPrintJobStatus.PARTIAL_FAILED,
            BatchPrintJobStatus.FAILED,
            BatchPrintJobStatus.CANCELLED,
            BatchPrintJobStatus.PROCESSING,
        }:
            return

        # 原子抢占 PENDING → PROCESSING：重复投递/并发 worker 只有一个能把任务领走，
        # 不会并行把同一批文件打两遍。
        claimed = BatchPrintJob.objects.filter(id=job.id, status=BatchPrintJobStatus.PENDING).update(
            status=BatchPrintJobStatus.PROCESSING,
            started_at=timezone.now(),
            # 心跳起点：`recovery.sweep_stale_jobs` 靠 `updated_at` 判活，而 auto_now
            # 只对 save() 生效，.update() 不写它。
            updated_at=timezone.now(),
            error_message="",
        )
        if not claimed:
            return
        job.refresh_from_db()

        items = list(job.items.select_related("target_preset").order_by("order", "id"))
        storage = BatchPrintStorage(job.id)

        processed = 0
        success = 0
        failed = 0

        total = len(items)
        _PROGRESS_UPDATE_INTERVAL = 10

        for index, item in enumerate(items):
            # 每项都查一次取消：每 N 项才查会多打最多 N-1 个文件，出纸不能省这个查询。
            job.refresh_from_db(fields=["cancel_requested"])

            if job.cancel_requested:
                BatchPrintItem.objects.filter(id=item.id, status=BatchPrintItemStatus.PENDING).update(
                    status=BatchPrintItemStatus.CANCELLED,
                    finished_at=timezone.now(),
                )
            else:
                started = timezone.now()
                BatchPrintItem.objects.filter(id=item.id).update(
                    status=BatchPrintItemStatus.PROCESSING, started_at=started
                )

                try:
                    if not item.target_preset:
                        raise ValidationException(
                            message="未命中关键词规则", errors={"filename": item.source_original_name}
                        )

                    prepared_path = self._file_prepare_service.prepare_for_print(item=item, storage=storage)
                    cups_job_id = self._print_executor_service.print_pdf(
                        printer_name=item.target_preset.printer_name,
                        options={k: str(v) for k, v in (item.target_preset.executable_options_payload or {}).items()},
                        pdf_path=prepared_path,
                    )
                    BatchPrintItem.objects.filter(id=item.id).update(
                        status=BatchPrintItemStatus.COMPLETED,
                        prepared_relpath=normalize_to_media_rel(prepared_path.as_posix()),
                        cups_job_id=cups_job_id,
                        error_message="",
                        finished_at=timezone.now(),
                    )
                    success += 1
                except Exception as exc:
                    BatchPrintItem.objects.filter(id=item.id).update(
                        status=BatchPrintItemStatus.FAILED,
                        error_message=str(exc)[:1000],
                        finished_at=timezone.now(),
                    )
                    failed += 1
                    logger.exception("batch_print_item_failed", extra={"job_id": str(job.id), "item_id": item.id})

            processed += 1

            # Batch progress update: every N items or on the last item
            if index % _PROGRESS_UPDATE_INTERVAL == 0 or index == total - 1:
                progress = int((processed / max(1, total)) * 100)
                BatchPrintJob.objects.filter(id=job.id).update(
                    processed_count=processed,
                    success_count=success,
                    failed_count=failed,
                    progress=progress,
                    # 进度回写同时刷心跳（同上：auto_now 不经 save() 不触发）。
                    # 不写这个字段，`recovery.sweep_stale_jobs` 会把活任务当卡死。
                    updated_at=timezone.now(),
                )

        job.refresh_from_db(fields=["cancel_requested"])
        if job.cancel_requested:
            final_status = BatchPrintJobStatus.CANCELLED
        elif failed == 0:
            final_status = BatchPrintJobStatus.COMPLETED
        elif success > 0:
            final_status = BatchPrintJobStatus.PARTIAL_FAILED
        else:
            final_status = BatchPrintJobStatus.FAILED

        finished_at = timezone.now()
        BatchPrintJob.objects.filter(id=job.id).update(
            status=final_status,
            finished_at=finished_at,
            updated_at=finished_at,
            progress=100 if processed else 0,
            summary_payload={
                "processed_count": processed,
                "success_count": success,
                "failed_count": failed,
            },
        )
