"""Business logic services."""

from __future__ import annotations

import contextlib
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from django.db import transaction

from apps.core.constants import LARGE_FILE_MAX_SIZE
from apps.core.exceptions import ValidationException

if TYPE_CHECKING:
    from apps.evidence.models import EvidenceItem

logger = logging.getLogger(__name__)


class EvidenceFileService:
    SUPPORTED_FORMATS: ClassVar = [".pdf", ".doc", ".docx", ".jpg", ".jpeg", ".png", ".gif", ".bmp"]
    MAX_FILE_SIZE = LARGE_FILE_MAX_SIZE

    @transaction.atomic
    def upload_file(self, *, item: EvidenceItem, file: Any) -> EvidenceItem:  # pragma: no cover
        file_name = getattr(file, "name", "")
        file_size = getattr(file, "size", 0)

        ext = Path(file_name).suffix.lower()
        if ext not in self.SUPPORTED_FORMATS:
            raise ValidationException(
                message="不支持的文件格式",
                code="UNSUPPORTED_FILE_FORMAT",
                errors={
                    "file": f"不支持 {ext} 格式",
                    "supported_formats": self.SUPPORTED_FORMATS,
                },
            )

        if file_size > self.MAX_FILE_SIZE:
            raise ValidationException(
                message="文件过大",
                code="FILE_TOO_LARGE",
                errors={
                    "file": f"文件大小 {file_size / (1024 * 1024):.1f}MB 超过限制 50MB",
                    "max_size": self.MAX_FILE_SIZE,
                },
            )

        old_file = item.file if item.file else None
        old_file_storage = old_file.storage if old_file else None
        old_file_name = old_file.name if old_file else ""

        item.file = file
        item.file_name = file_name
        item.file_size = file_size
        item.page_count = self._get_page_count(ext=ext, file=file)
        item.file_hash = _compute_hash(file)
        item.ocr_text = ""
        item.save()

        if old_file_storage is not None and old_file_name:
            # 旧物理文件只能在事务提交后删除：提前删若后续异常回滚，DB 仍指向已删旧文件
            # （对比 signals.py 的 on_commit 删除口径）
            transaction.on_commit(lambda: _delete_stored_file(old_file_storage, old_file_name))

        # 异步 OCR 提取
        # S37-04（2026-11-23 二轮审计）：原实现在 @transaction.atomic 内直接入队，worker 可能
        # 在提交前取到尚未落库的 EvidenceItem（读不到 → OCR 随机失败且无重试）。现在改成
        # transaction.on_commit：提交后才投递任务。
        transaction.on_commit(lambda: _schedule_ocr(item.pk))

        return item

    @transaction.atomic
    def delete_file(self, *, item: EvidenceItem) -> bool:  # pragma: no cover
        if item.file:
            with contextlib.suppress(Exception):
                item.file.delete(save=False)

        item.file = ""
        item.file_name = ""
        item.file_size = 0
        item.page_count = 0
        item.page_start = None
        item.page_end = None
        item.file_hash = ""
        item.ocr_text = ""
        item.save()
        return True

    def _get_page_count(self, *, ext: str, file: Any) -> int:
        if ext == ".pdf":
            from apps.evidence.services.infrastructure.pdf_utils import get_pdf_page_count

            return get_pdf_page_count(file, default=1)
        return 1


# ↓↓ 由 EvidenceFileService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _compute_hash(file: Any) -> str:
    import hashlib

    h = hashlib.sha256()
    file.seek(0)
    for chunk in file.chunks() if hasattr(file, "chunks") else iter(lambda: file.read(8192), b""):
        h.update(chunk)
    file.seek(0)
    return h.hexdigest()


# ↓↓ 由 EvidenceFileService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _delete_stored_file(storage: Any, name: str) -> None:
    with contextlib.suppress(Exception):
        storage.delete(name)


# ↓↓ 由 EvidenceFileService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _schedule_ocr(item_id: int) -> None:
    try:
        from apps.core.tasking import submit_task

        submit_task("apps.evidence.tasks.ocr_evidence_item_task", item_id)
    except (TypeError, ValueError):
        logger.warning("提交证据 OCR 任务失败（已忽略，证据将不执行 OCR）: item_id=%s", item_id, exc_info=True)
