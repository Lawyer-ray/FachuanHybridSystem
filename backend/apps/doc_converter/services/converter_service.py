from __future__ import annotations

import logging
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.utils import timezone

from apps.core.constants import LARGE_FILE_MAX_SIZE
from apps.core.dependencies.core import build_task_submission_service
from apps.core.exceptions import NotFoundError, ValidationException
from apps.core.services.storage_service import sanitize_upload_filename, validate_upload
from apps.core.tasking.submission import long_cluster_name

from ..models import DocConverterItem, DocConverterJob, DocConverterJobStatus

logger = logging.getLogger("apps.doc_converter")


class DocConverterService:
    MAX_FILE_SIZE = LARGE_FILE_MAX_SIZE
    ALLOWED_EXTENSIONS = {".doc"}
    # 剪贴板暂存目录名（固定目录覆盖写：file-url 是路径引用，粘贴方按路径读文件）
    CLIPBOARD_DIR_NAME = "fachuan_clipboard"

    @transaction.atomic
    def create_job(
        self,
        *,
        files: list[UploadedFile],
        created_by: Any | None = None,
    ) -> DocConverterJob:  # pragma: no cover
        if not files:
            raise ValidationException(message="请至少上传一个文件", errors={"files": "文件列表不能为空"})

        job_id = uuid.uuid4()
        job = DocConverterJob.objects.create(
            id=job_id,
            status=DocConverterJobStatus.PENDING,
            total_files=len(files),
            created_by=created_by if getattr(created_by, "is_authenticated", False) else None,
        )

        items: list[DocConverterItem] = []
        for f in files:
            self._validate_file(f)
            item = DocConverterItem(
                job=job,
                original_name=sanitize_upload_filename(f.name or "unknown.doc"),
                source_file=f,
                status=DocConverterJobStatus.PENDING,
            )
            items.append(item)
        DocConverterItem.objects.bulk_create(items)

        # 使用 transaction.on_commit 确保任务在事务提交后才执行
        # 避免竞态条件：任务在 job 记录写入数据库之前就开始执行
        job_id_str = str(job.id)

        def _submit_task() -> None:
            task_id = build_task_submission_service().submit(
                "apps.doc_converter.tasks.run_conversion_job",
                args=[job_id_str],
                task_name=f"doc_converter_{job_id_str}",
                timeout=7200,
                cluster=long_cluster_name(),
            )
            DocConverterJob.objects.filter(id=job_id_str).update(
                task_id=str(task_id),
                started_at=timezone.now(),
            )

        transaction.on_commit(_submit_task)

        job.refresh_from_db()
        return job

    def get_job(self, job_id: uuid.UUID, user: Any = None) -> DocConverterJob:
        """获取转换任务。

        传入 user 时按属主过滤（superuser 豁免），非本人任务按不存在处理（安全审计 B-10）。
        """
        qs = DocConverterJob.objects.all()
        if user is not None and not getattr(user, "is_superuser", False):
            qs = qs.filter(created_by=user)
        try:
            return qs.get(id=job_id)
        except DocConverterJob.DoesNotExist:
            raise NotFoundError(message="转换任务不存在", code="DOC_CONVERTER_JOB_NOT_FOUND", errors={}) from None

    def list_jobs(
        self, *, page: int = 1, page_size: int = 20, user: Any = None
    ) -> tuple[list[DocConverterJob], int, int]:  # pragma: no cover
        """历史任务分页（最新在前），供前端历史弹窗浏览与重新下载。

        Returns:
            (当前页任务列表, 总数, 总页数)
        """
        from django.core.paginator import Paginator

        safe_size = max(1, min(page_size, 50))
        qs = DocConverterJob.objects.all().order_by("-created_at")
        if user is not None and not getattr(user, "is_superuser", False):
            qs = qs.filter(created_by=user)
        paginator = Paginator(qs, safe_size)
        page_obj = paginator.get_page(page)
        return list(page_obj.object_list), paginator.count, paginator.num_pages

    def get_job_progress(self, job_id: uuid.UUID, user: Any = None) -> tuple[DocConverterJob, list[DocConverterItem]]:
        job = self.get_job(job_id, user=user)
        items = list(job.items.all())
        return job, items

    def get_item(self, job_id: uuid.UUID, item_id: uuid.UUID) -> DocConverterItem:
        try:
            return DocConverterItem.objects.get(id=item_id, job_id=job_id)
        except DocConverterItem.DoesNotExist:
            raise NotFoundError(message="转换项不存在", code="DOC_CONVERTER_ITEM_NOT_FOUND", errors={}) from None

    def delete_job(self, *, job_id: uuid.UUID, user: Any = None) -> None:  # pragma: no cover
        """删除任务及其所有文件。

        S03-01（2026-11-23 二轮审计）：原实现在 API 函数体内直接 `job.delete()`，
        ORM 写落在接口层。现在收敛到服务；文件清理仍由 `signals.py` 的
        post_delete 处理器在事务提交后完成。
        """
        job = self.get_job(job_id, user=user)
        job.delete()

    def stage_items_for_clipboard(
        self,
        *,
        job_id: uuid.UUID,
        item_ids: list[uuid.UUID],
        user: Any = None,
    ) -> list[Path]:  # pragma: no cover
        """把已转换文件按「原名.docx」复制到剪贴板暂存目录，返回可落板的路径列表。

        产物物理文件是 UUID 命名（下载端点靠响应头改名），而粘贴方读的是路径
        basename，所以必须先按原文件名复制一份。

        S03-01（2026-11-23 二轮审计）：原来属主校验、目录创建、批量
        `shutil.copyfile` 全写在 API 函数体内，且 `shutil.copyfile` 无异常处理——
        一个文件失败即整请求 500、已复制的半成品留在暂存目录，`converted_file.path`
        还把接口层绑死在本地存储后端。现在：属主校验与文件 IO 全在本服务，
        逐个文件读 FieldFile 写入（不依赖本地绝对路径），单个失败只记 warning 跳过。
        """
        self.get_job(job_id, user=user)

        # file-url 是路径引用：粘贴方按路径读文件，临时副本不能删（用固定目录覆盖写，
        # 量小、重启由系统清理；不用 TemporaryDirectory——出 with 即删会导致粘贴 404）
        tmp = Path(tempfile.gettempdir()) / self.CLIPBOARD_DIR_NAME
        tmp.mkdir(parents=True, exist_ok=True)

        paths: list[Path] = []
        for item_id in item_ids:
            item = self.get_item(job_id=job_id, item_id=item_id)
            if item.status != DocConverterJobStatus.COMPLETED or not item.converted_file:
                continue
            named = tmp / (Path(item.original_name).stem + ".docx")
            try:
                with item.converted_file.open("rb") as src, named.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
            except OSError:
                logger.warning(
                    "剪贴板暂存复制失败（跳过该文件）: item=%s name=%s",
                    item.id,
                    item.original_name,
                    exc_info=True,
                )
                continue
            paths.append(named)
        return paths

    def request_cancel(self, *, job_id: uuid.UUID, user: Any = None) -> DocConverterJob:  # pragma: no cover
        job = self.get_job(job_id, user=user)
        if job.status in {
            DocConverterJobStatus.COMPLETED,
            DocConverterJobStatus.FAILED,
            DocConverterJobStatus.CANCELLED,
        }:
            return job

        cancel_result: dict[str, Any] = {}
        if job.task_id:
            try:
                cancel_result = build_task_submission_service().cancel(job.task_id)
            except Exception:
                logger.exception("doc_converter_cancel_failed: job=%s task=%s", job.id, job.task_id)

        updates: dict[str, Any] = {"cancel_requested": True}
        # S20-01（2026-11-23 二轮审计）：原来用「没在跑」当作「已取消」，但 Redis broker 下
        # 排队中的任务既不在 OrmQ 里、也还没有 Task 行，于是「没在跑」= True 而任务照常执行。
        # 现在只认 `dequeued`（= 确认出队成功或已结束），否则只置 `cancel_requested` 让业务侧协作取消。
        can_mark_cancelled = job.status == DocConverterJobStatus.PENDING and (
            not job.task_id or bool(cancel_result.get("dequeued"))
        )
        if can_mark_cancelled:
            updates.update(status=DocConverterJobStatus.CANCELLED, finished_at=timezone.now())
        DocConverterJob.objects.filter(id=job.id).update(**updates)
        job.refresh_from_db()
        return job

    def mark_completed(self, *, job_id: uuid.UUID, zip_relpath: str) -> None:  # pragma: no cover
        DocConverterJob.objects.filter(id=job_id).update(
            status=DocConverterJobStatus.COMPLETED,
            progress=100,
            output_zip=zip_relpath,
            finished_at=timezone.now(),
            error_message="",
        )

    def mark_failed(self, *, job_id: uuid.UUID, error_message: str) -> None:  # pragma: no cover
        DocConverterJob.objects.filter(id=job_id).update(
            status=DocConverterJobStatus.FAILED,
            error_message=error_message[:4000],
            finished_at=timezone.now(),
        )

    def build_job_payload(self, job: DocConverterJob) -> dict[str, Any]:
        download_url = ""
        if job.status == DocConverterJobStatus.COMPLETED and job.output_zip:
            download_url = f"/api/v1/doc-converter/jobs/{job.id}/download"

        return {
            "id": job.id,
            "status": job.status,
            "total_files": job.total_files,
            "converted_files": job.converted_files,
            "failed_files": job.failed_files,
            "progress": job.progress,
            "error_message": job.error_message or "",
            "download_url": download_url,
            "created_at": job.created_at,
            "finished_at": job.finished_at,
        }

    def build_item_payload(self, item: DocConverterItem) -> dict[str, Any]:
        download_url = ""
        if item.status == DocConverterJobStatus.COMPLETED and item.converted_file:
            download_url = f"/api/v1/doc-converter/jobs/{item.job_id}/items/{item.id}/download"

        return {
            "id": item.id,
            "original_name": item.original_name,
            "status": item.status,
            "error": item.error or "",
            "duration_ms": item.duration_ms,
            "download_url": download_url,
        }

    def save_job_to_directory(
        self,
        *,
        job_id: uuid.UUID,
        target_dir: str,
    ) -> dict[str, Any]:  # pragma: no cover
        job = self.get_job(job_id)
        if job.status != DocConverterJobStatus.COMPLETED:
            raise ValidationException(
                message="任务尚未完成", errors={"status": f"当前状态: {job.get_status_display()}"}
            )

        if not target_dir or not target_dir.strip():
            raise ValidationException(message="目标目录不能为空", errors={"target_dir": "请输入目录路径"})

        resolved = Path(target_dir).resolve()
        if ".." in Path(target_dir).parts:
            raise ValidationException(message="路径不合法", errors={"target_dir": "不允许包含 .."})

        media_root = Path(settings.MEDIA_ROOT).resolve()
        if resolved == media_root or media_root in resolved.parents:
            raise ValidationException(
                message="不能保存到媒体目录", errors={"target_dir": "目标目录不能在 MEDIA_ROOT 下"}
            )

        # 安全审计 B-09：目标目录仅允许在配置的浏览根内，防任意目录写入
        allowed_roots = [
            Path(r).expanduser().resolve() for r in (getattr(settings, "FOLDER_BROWSE_ROOTS", []) or []) if r
        ]
        if not allowed_roots or not any(resolved == r or r in resolved.parents for r in allowed_roots):
            raise ValidationException(message="目标目录越界", errors={"target_dir": "仅允许保存到允许的目录范围内"})

        try:
            resolved.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ValidationException(message="无法创建目录", errors={"target_dir": str(exc)}) from exc

        items = DocConverterItem.objects.filter(
            job=job,
            status=DocConverterJobStatus.COMPLETED,
        ).exclude(converted_file="")

        saved_files: list[str] = []
        for item in items:
            src = Path(item.converted_file.path)
            if not src.exists():
                continue
            dest_name = Path(item.original_name).stem + ".docx"
            dest = resolved / dest_name
            shutil.copy2(str(src), str(dest))
            saved_files.append(dest_name)

        if not saved_files:
            raise ValidationException(message="没有可保存的文件", errors={"files": "无已转换的文件"})

        return {
            "saved_files": saved_files,
            "total_saved": len(saved_files),
            "target_dir": str(resolved),
        }

    def _validate_file(self, f: UploadedFile) -> None:
        """校验 .doc 扩展名与大小。

        解耦（2026-10-19）：ext/大小校验委托 ``storage_service.validate_upload``
        （白名单与上限原样保留）；空文件检查为本服务特有语义，保留在原地。
        """
        validate_upload(f, allowed_extensions=self.ALLOWED_EXTENSIONS, max_size_bytes=self.MAX_FILE_SIZE)
        if int(f.size or 0) <= 0:
            raise ValidationException(message="上传文件为空", errors={"files": f"{f.name or ''} 为空文件"})
