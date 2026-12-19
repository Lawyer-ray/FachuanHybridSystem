from __future__ import annotations

import logging
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar

from django.conf import settings
from django.core.cache import cache
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import UploadedFile
from django.db.models import Sum
from django.utils import timezone

from apps.automation.services.ocr.pdf_text_extractor import PDFTextExtractor
from apps.core.exceptions import ValidationException
from apps.core.protocols import IOcrService
from apps.core.services.storage_service import delete_media_file, validate_upload
from apps.invoice_recognition.models import (
    InvoiceCategory,
    InvoiceRecognitionTask,
    InvoiceRecognitionTaskStatus,
    InvoiceRecord,
    InvoiceRecordStatus,
)

from .expense_classifier import build_merge_config, classify_record_subject, learn_subject_map
from .invoice_parser import InvoiceParser, ParsedInvoice

logger = logging.getLogger(__name__)

#: 「历史任务里用户手调过的科目」学习结果缓存。任务页 /status 在识别期间每 3 秒轮询
#: 一次，不能每次都去扫全表 JSON；保存任务时（admin.save_model）主动失效。
_SUBJECT_MAP_CACHE_KEY = "invoice_recognition:subject_map:v1"
_SUBJECT_MAP_CACHE_TTL = 300


def reset_subject_map_cache() -> None:
    """清掉学习结果缓存（任务保存 / 人工修正科目后调用）。"""
    cache.delete(_SUBJECT_MAP_CACHE_KEY)


def learned_subject_map() -> dict[str, str]:
    """从历史任务的 merge_config 学 ``项目名 → 科目``（结果缓存 5 分钟）。"""
    cached = cache.get(_SUBJECT_MAP_CACHE_KEY)
    if isinstance(cached, dict):
        return cached

    configs = (
        InvoiceRecognitionTask.objects.exclude(merge_config=[]).order_by("id").values_list("merge_config", flat=True)
    )
    learned = learn_subject_map(config for config in configs if isinstance(config, list))
    cache.set(_SUBJECT_MAP_CACHE_KEY, learned, _SUBJECT_MAP_CACHE_TTL)
    logger.info("学习历史分组: 任务数=%s, 学到的项目名=%s", len(configs), len(learned))
    return learned


def _grouping_key(record: InvoiceRecord) -> str:
    """任务页分组的键：项目名 → 类目 → other（与前端 rebuildGroups 同口径）。"""
    return record.project_name or record.category or "other"


class InvoiceRecognitionService:
    """发票识别核心服务：任务管理、文件处理、OCR 调用、解析、去重、统计。"""

    ALLOWED_EXTENSIONS: ClassVar[set[str]] = {".pdf", ".jpg", ".jpeg", ".png"}
    MAX_FILE_SIZE: ClassVar[int] = 20 * 1024 * 1024  # 20 MB

    def __init__(
        self,
        ocr_service: IOcrService,
        pdf_extractor: PDFTextExtractor,
        parser: InvoiceParser,
    ) -> None:
        self._ocr = ocr_service
        self._pdf_extractor = pdf_extractor
        self._parser = parser

    def _validate_file(self, file: UploadedFile) -> None:
        """校验扩展名与大小。

        解耦（2026-10-19）：委托 ``storage_service.validate_upload``（白名单与上限
        原样保留）；错误类型由 Django ``ValidationError`` 统一为 ``ValidationException``。
        """
        validate_upload(file, allowed_extensions=self.ALLOWED_EXTENSIONS, max_size_bytes=self.MAX_FILE_SIZE)

    def _save_file(self, task_id: int, file: UploadedFile) -> tuple[Path, str]:  # pragma: no cover
        name: str = file.name or "unknown"
        ext = Path(name).suffix.lower()
        filename = f"{uuid.uuid4().hex}{ext}"

        rel_path = f"automation/invoices/{task_id}/{filename}"
        saved_name = default_storage.save(rel_path, file)
        abs_path = Path(settings.MEDIA_ROOT) / saved_name

        return abs_path, saved_name

    def _process_pdf(self, file_path: Path) -> str:  # pragma: no cover
        text = self._pdf_extractor.extract(file_path)
        if text is not None:
            return text

        image_paths, img_tmp_dir = self._pdf_extractor.pdf_to_images(file_path)
        try:
            parts: list[str] = []
            for img_path in image_paths:
                parts.append(self._ocr.recognize(str(img_path)))
            return "\n".join(parts)
        finally:
            import shutil

            if img_tmp_dir is not None:
                shutil.rmtree(img_tmp_dir, ignore_errors=True)

    def _process_image(self, file_path: Path) -> str:
        return self._ocr.recognize(str(file_path))

    def _check_duplicate(self, record: InvoiceRecord) -> tuple[bool, int | None]:
        if record.invoice_number:
            orig = InvoiceRecord.objects.filter(
                task_id=record.task_id,
                invoice_number=record.invoice_number,
                id__lt=record.id,
            ).first()
            if orig:
                return True, orig.id
            # 跨任务查重只在本人的任务范围内比：不同用户各自上传同号票不互为重复，
            # 也避免把他人记录主键写进 duplicate_of_id 经 /status 回传。
            orig = (
                InvoiceRecord.objects.filter(
                    invoice_number=record.invoice_number,
                    task__created_by=record.task.created_by,
                )
                .exclude(task_id=record.task_id)
                .first()
            )
            if orig:
                return True, orig.id

        if record.total_amount and record.invoice_date:
            orig = InvoiceRecord.objects.filter(
                task_id=record.task_id,
                total_amount=record.total_amount,
                invoice_date=record.invoice_date,
                original_filename=record.original_filename,
                id__lt=record.id,
            ).first()
            if orig:
                return True, orig.id

        return False, None

    def _get_task_for_user(self, task_id: int, user: Any | None) -> InvoiceRecognitionTask:
        """按 ID 取任务；user 非空且非 superuser 时校验任务归属（否则视为不存在）."""
        qs = InvoiceRecognitionTask.objects.all()
        if user is not None and not getattr(user, "is_superuser", False):
            qs = qs.filter(created_by=user)
        return qs.get(pk=task_id)

    def upload_and_recognize(
        self, task_id: int, files: list[UploadedFile], *, user: Any | None = None
    ) -> list[InvoiceRecord]:  # pragma: no cover
        task = self._get_task_for_user(task_id, user)
        task.status = InvoiceRecognitionTaskStatus.PROCESSING
        task.save(update_fields=["status"])

        records: list[InvoiceRecord] = []

        for file in files:
            record: InvoiceRecord | None = None
            try:
                try:
                    self._validate_file(file)
                except ValidationException as exc:
                    # 解耦（2026-10-19）：_validate_file 错误类型统一为 ValidationException，语义不变
                    logger.error(
                        "文件校验失败: %s, 文件: %s",
                        exc.message,
                        file.name,
                    )
                    failed_record = InvoiceRecord.objects.create(
                        task=task,
                        file_path="",
                        original_filename=file.name or "",
                        status=InvoiceRecordStatus.FAILED,
                        raw_text=str(exc.message),
                    )
                    records.append(failed_record)
                    continue

                abs_path, rel_path = self._save_file(task_id, file)

                record = InvoiceRecord.objects.create(
                    task=task,
                    file_path=rel_path,
                    original_filename=file.name or "",
                    status=InvoiceRecordStatus.PENDING,
                )

                ext = Path(file.name or "").suffix.lower()
                if ext == ".pdf":
                    raw_text = self._process_pdf(abs_path)
                else:
                    raw_text = self._process_image(abs_path)
                if not raw_text.strip():
                    # B273-204：PDF 文本层与 OCR 均失败/为空时 _process_pdf 返回 ""，
                    # 不能 parse("") 后置 SUCCESS 产出字段全空的「识别成功」记录。
                    raise ValidationException("未识别到发票内容，请确认文件未损坏或已加密")

                parsed: ParsedInvoice = self._parser.parse(raw_text)

                record.invoice_code = parsed.invoice_code
                record.invoice_number = parsed.invoice_number
                record.invoice_date = parsed.invoice_date
                record.amount = parsed.amount
                record.tax_amount = parsed.tax_amount
                record.total_amount = parsed.total_amount
                record.buyer_name = parsed.buyer_name
                record.seller_name = parsed.seller_name
                record.project_name = parsed.project_name
                record.category = parsed.category
                record.raw_text = raw_text
                record.status = InvoiceRecordStatus.SUCCESS

                record.save()
                is_dup, dup_of_id = self._check_duplicate(record)
                record.is_duplicate = is_dup
                record.duplicate_of_id = dup_of_id
                record.save(update_fields=["is_duplicate", "duplicate_of_id"])

            except Exception as exc:
                logger.exception("发票识别失败: %s, 文件: %s", exc, getattr(file, "name", "unknown"))
                if record is not None:
                    record.status = InvoiceRecordStatus.FAILED
                    record.save(update_fields=["status"])

            if record is not None:
                records.append(record)

        # S40-02（2026-11-23 二轮审计）：原实现无条件写 COMPLETED，一批文件全部扩展名
        # 非法/超限或全部识别异常时任务仍显示「已完成、finished_at 已填」，前端凭
        # task.status == completed 会认定「发票已识别入库」→ 现在按记录结果回算：
        # 一条都没成功就写 FAILED，否则（含未传入文件、无可写记录）保持 COMPLETED。
        all_failed = bool(records) and not any(r.status == InvoiceRecordStatus.SUCCESS for r in records)
        task.status = InvoiceRecognitionTaskStatus.FAILED if all_failed else InvoiceRecognitionTaskStatus.COMPLETED
        task.finished_at = timezone.now()
        task.save(update_fields=["status", "finished_at"])

        return records

    def get_task_status(self, task_id: int, *, user: Any | None = None) -> dict[str, Any]:
        qs = InvoiceRecognitionTask.objects.prefetch_related("records")
        if user is not None and not getattr(user, "is_superuser", False):
            qs = qs.filter(created_by=user)
        task = qs.get(pk=task_id)
        task_dict: dict[str, Any] = {
            "id": task.id,
            "name": task.name,
            "status": task.status,
            "created_at": task.created_at,
            "finished_at": task.finished_at,
        }
        learned = learned_subject_map()
        record_list: list[dict[str, Any]] = []
        for r in task.records.all():
            project_key = _grouping_key(r)
            record_list.append(
                {
                    "id": r.id,
                    "file_path": r.file_path,
                    "original_filename": r.original_filename,
                    "invoice_code": r.invoice_code,
                    "invoice_number": r.invoice_number,
                    "invoice_date": r.invoice_date,
                    "amount": r.amount,
                    "tax_amount": r.tax_amount,
                    "total_amount": r.total_amount,
                    "buyer_name": r.buyer_name,
                    "seller_name": r.seller_name,
                    "project_name": r.project_name,
                    "category": r.category,
                    "raw_text": r.raw_text,
                    "is_duplicate": r.is_duplicate,
                    "duplicate_of_id": r.duplicate_of_id,
                    "status": r.status,
                    "created_at": r.created_at,
                    # 费用科目（差旅费/餐饮费/…）：先看用户调过的历史（learned），再按
                    # 关键词表（项目名认不出就看销方名）。认不出为 null，前端就按
                    # 项目名单独成组，不硬塞进任何科目。
                    "project_key": project_key,
                    "expense_subject": learned.get(project_key)
                    or classify_record_subject(r.project_name, r.seller_name),
                }
            )
        return {"task": task_dict, "records": record_list}

    def get_grouped_records(self, task_id: int) -> dict[str, Any]:
        non_dup = InvoiceRecord.objects.filter(task_id=task_id, is_duplicate=False).order_by("category", "id")
        duplicates = list(InvoiceRecord.objects.filter(task_id=task_id, is_duplicate=True))

        groups_map: dict[str, list[InvoiceRecord]] = {}
        for record in non_dup:
            groups_map.setdefault(record.category, []).append(record)

        groups: list[dict[str, Any]] = []
        total = Decimal("0")
        for category_value, recs in groups_map.items():
            subtotal = sum(
                (r.total_amount for r in recs if r.total_amount is not None),
                Decimal("0"),
            )
            total += subtotal
            try:
                label: str = str(InvoiceCategory(category_value).label)
            except ValueError:
                label = category_value
            groups.append(
                {
                    "category": category_value,
                    "label": label,
                    "records": recs,
                    "subtotal": subtotal,
                }
            )

        dup_list: list[dict[str, Any]] = [
            {
                "id": r.id,
                "file_path": r.file_path,
                "original_filename": r.original_filename,
                "invoice_code": r.invoice_code,
                "invoice_number": r.invoice_number,
                "invoice_date": r.invoice_date,
                "amount": r.amount,
                "tax_amount": r.tax_amount,
                "total_amount": r.total_amount,
                "buyer_name": r.buyer_name,
                "seller_name": r.seller_name,
                "category": r.category,
                "status": r.status,
            }
            for r in duplicates
        ]

        return {"groups": groups, "total": total, "duplicates": dup_list}

    def delete_record(self, task_id: int, record_id: int, *, user: Any | None = None) -> str:
        """删除单张发票记录（原件文件一并删），返回被删记录的原始文件名。

        业务背景：一批票里混进一张不属于本次报销的票（如开到别家所的），必须能
        单独剔掉——否则只能整任务重传，而重传会把已确认的分组、合并全部冲掉。

        顺序是「先删库、再删文件」：库删失败时文件还在，不会出现「文件没了但记录
        还在」的残废行；文件删失败（被删/被占用）只留一个孤儿文件并打日志，不影响
        已经完成的删除语义。

        归属校验与其它接口同口径：非 superuser 只能删自己任务下的记录。
        """
        task = self._get_task_for_user(task_id, user)
        record = InvoiceRecord.objects.filter(task=task, pk=record_id).first()
        if record is None:
            raise InvoiceRecord.DoesNotExist(record_id)

        filename = record.original_filename
        file_path = record.file_path
        record.delete()
        # 删掉的若正好是别人的「重复判定基准」，指向它的行会留下悬空 ID
        # （页面会显示「与记录#N重复」但 N 已不存在），顺手清掉引用。
        # 去重是跨任务比对的（同号票可能落在别的任务里），所以这里不按 task 过滤。
        cleared = InvoiceRecord.objects.filter(duplicate_of_id=record_id).update(duplicate_of_id=None)
        if cleared:
            logger.info("清理悬空的重复引用: task_id=%s, deleted_record_id=%s, rows=%s", task_id, record_id, cleared)
        if file_path and not delete_media_file(file_path):
            logger.warning("发票记录已删，但原件文件未能删除: %s", file_path)
        logger.info("已删除发票记录: task_id=%s, record_id=%s, file=%s", task_id, record_id, filename)
        return filename

    def get_effective_merge_config(self, task_id: int, *, user: Any | None = None) -> list[dict[str, Any]]:
        """任务页首次渲染用的分组配置：用户保存的配置 + 按科目自动补齐的新 key。

        与 /status 下发的 ``expense_subject`` 同一个口径（都走 learned + 关键词表），
        所以首屏（服务端渲染）与后续轮询刷新不会两个样。
        """
        task = self._get_task_for_user(task_id, user)
        keys: list[str] = []
        seen: set[str] = set()
        for record in InvoiceRecord.objects.filter(task=task, is_duplicate=False).order_by("category", "id"):
            key = _grouping_key(record)
            if key not in seen:
                seen.add(key)
                keys.append(key)
        saved = task.merge_config if isinstance(task.merge_config, list) else []
        return build_merge_config(keys, saved=saved, learned=learned_subject_map())

    def get_category_subtotal(self, task_id: int, category: str) -> Decimal:
        result = InvoiceRecord.objects.filter(
            task_id=task_id,
            category=category,
            is_duplicate=False,
        ).aggregate(total=Sum("total_amount"))
        return result["total"] or Decimal("0")

    def get_total_amount(self, task_id: int) -> Decimal:
        result = InvoiceRecord.objects.filter(
            task_id=task_id,
            is_duplicate=False,
        ).aggregate(total=Sum("total_amount"))
        return result["total"] or Decimal("0")
