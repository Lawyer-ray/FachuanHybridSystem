"""发票下载服务。"""

from __future__ import annotations

import io
import logging
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pymupdf as fitz
from django.conf import settings
from django.utils import timezone

from apps.invoice_recognition.models import InvoiceCategory, InvoiceRecognitionTask, InvoiceRecord

logger = logging.getLogger(__name__)

_ILLEGAL_CHARS_RE = re.compile(r'[\\/:*?"<>|]')


def _sanitize_zip_entry_name(raw_name: str, *, fallback_stem: str) -> str:
    """ZIP 条目名清洗（安全审计 154-be-invoice_recognition-1）。

    ``UploadedFile.name`` 经 ``os.path.basename`` 只处理 POSIX 分隔符，反斜杠与盘符会原样
    带入 ``zf.write(arcname=...)``；统一分隔符后只取最后一段，并去盘符、``..`` 与非法字符，
    空名回退为 ``fallback_stem`` + 原扩展名，杜绝 Zip Slip。
    """
    name = (raw_name or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"^[A-Za-z]:", "", name)
    name = _ILLEGAL_CHARS_RE.sub("_", name).replace("..", "_").strip().strip(".")
    suffix = Path(name).suffix if name else Path((raw_name or "").replace("\\", "/")).suffix
    if not name:
        return f"{fallback_stem}{suffix}"
    return name


# 允许在浏览器里 inline 预览的扩展名 —— 只收「渲染不出来也执行不了脚本」的类型。
# 不在此表里的（html/svg/xml/js 等）一律 application/octet-stream + 附件下载，
# 否则同源返回会被浏览器当页面执行（存储型 XSS）。
_INLINE_PREVIEW_CONTENT_TYPES: dict[str, str] = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
}


@dataclass(frozen=True)
class InvoicePreviewTarget:
    """单张发票预览目标：定位到磁盘上的原件 + 安全的响应类型。"""

    path: Path
    filename: str
    content_type: str
    inline: bool


class InvoiceDownloadService:
    """发票下载服务：单张/类目/全部，支持 PDF 合并和 ZIP 压缩。"""

    def _get_task_for_user(self, task_id: int, user: Any | None) -> InvoiceRecognitionTask:
        """按 ID 取任务；user 非空且非 superuser 时校验任务归属（否则视为不存在）."""
        qs = InvoiceRecognitionTask.objects.all()
        if user is not None and not getattr(user, "is_superuser", False):
            qs = qs.filter(created_by=user)
        return qs.get(pk=task_id)

    def download_single(
        self,
        invoice_id: int,
        task_id: int | None = None,
        *,
        user: Any | None = None,
    ) -> tuple[Path, str]:
        qs = InvoiceRecord.objects.select_related("task")
        if task_id is not None:
            qs = qs.filter(task_id=task_id)
        if user is not None and not getattr(user, "is_superuser", False):
            qs = qs.filter(task__created_by=user)
        record = qs.get(pk=invoice_id)
        # S40-01（2026-11-23 二轮审计）：原实现只看 `exists()`，而校验失败的记录
        # `file_path=""`（见 upload_and_recognize），`Path(MEDIA_ROOT) / ""` 就是
        # MEDIA_ROOT 目录、`exists()` 为真 → 调用方 `Path(...).open("rb")` 抛
        # IsADirectoryError 落到全局兜底变成 500。现在空路径与目录都按「文件不存在」
        # 提前拒绝，由 API 层转 404。
        if not record.file_path:
            logger.warning("发票记录没有关联文件（file_path 为空）: id=%s", record.id)
            raise FileNotFoundError(f"文件不存在: 发票记录 {record.id} 没有关联文件")
        abs_path = Path(settings.MEDIA_ROOT) / record.file_path
        if not abs_path.is_file():
            logger.warning("发票文件不存在: %s", abs_path)
            raise FileNotFoundError(f"文件不存在: {abs_path}")
        return abs_path, record.original_filename

    def build_preview(
        self,
        invoice_id: int,
        task_id: int | None = None,
        *,
        user: Any | None = None,
    ) -> InvoicePreviewTarget:
        """定位单张发票原件，给出浏览器可 inline 渲染的响应类型。

        与下载共用 ``download_single`` 的定位与归属校验（不存在 / 越权 / 文件被清理
        一律在那里抛 FileNotFoundError / DoesNotExist，由 API 层转 404）。
        白名单外的扩展名不报错——转为 ``application/octet-stream`` + 附件下载，
        调用方根据 ``inline`` 字段决定 Content-Disposition。
        """
        abs_path, filename = self.download_single(invoice_id, task_id, user=user)
        content_type = _INLINE_PREVIEW_CONTENT_TYPES.get(abs_path.suffix.lower())
        if content_type is None:
            logger.info("发票格式不支持在线预览，转为下载: id=%s, file=%s", invoice_id, abs_path.name)
            return InvoicePreviewTarget(
                path=abs_path, filename=filename, content_type="application/octet-stream", inline=False
            )
        return InvoicePreviewTarget(path=abs_path, filename=filename, content_type=content_type, inline=True)

    def download_by_category(
        self, task_id: int, category: str, fmt: str = "zip", *, user: Any | None = None
    ) -> tuple[bytes, str]:
        task = self._get_task_for_user(task_id, user)
        records = list(
            InvoiceRecord.objects.filter(
                task_id=task_id,
                category=category,
                is_duplicate=False,
            )
        )
        task_name: str = task.name

        try:
            category_label: str = str(InvoiceCategory(category).label)
        except ValueError:
            category_label = category

        data = self._merge_to_pdf(records) if fmt == "pdf" else self._pack_to_zip(records)
        filename = self._generate_filename(task_name, category_label, fmt)
        return data, filename

    def download_all(self, task_id: int, fmt: str = "zip", *, user: Any | None = None) -> tuple[bytes, str]:
        task = self._get_task_for_user(task_id, user)
        records = list(
            InvoiceRecord.objects.filter(
                task_id=task_id,
                is_duplicate=False,
            )
        )
        task_name: str = task.name

        data = self._merge_to_pdf(records) if fmt == "pdf" else self._pack_to_zip(records)
        filename = self._generate_filename(task_name, None, fmt)
        return data, filename

    def _merge_to_pdf(self, records: list[InvoiceRecord]) -> bytes:  # pragma: no cover
        dest: fitz.Document = fitz.open()
        for record in records:
            abs_path = Path(settings.MEDIA_ROOT) / record.file_path
            if not abs_path.exists():
                logger.warning("合并 PDF 时文件不存在，跳过: %s", abs_path)
                continue
            try:
                suffix = abs_path.suffix.lower()
                if suffix in {".jpg", ".jpeg", ".png"}:
                    img_doc: fitz.Document = fitz.open(str(abs_path))
                    dest.insert_pdf(img_doc)
                    img_doc.close()
                else:
                    pdf_doc: fitz.Document = fitz.open(str(abs_path))
                    dest.insert_pdf(pdf_doc)
                    pdf_doc.close()
            except Exception:
                logger.warning("合并 PDF 时处理文件失败，跳过: %s", abs_path, exc_info=True)
        result: bytes = dest.tobytes()
        dest.close()
        return result

    def _pack_to_zip(self, records: list[InvoiceRecord]) -> bytes:  # pragma: no cover
        buf = io.BytesIO()
        seen_names: dict[str, int] = {}
        with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for record in records:
                abs_path = Path(settings.MEDIA_ROOT) / record.file_path
                # B273-171：校验失败记录 file_path=""，Path(MEDIA_ROOT)/"" 是目录、
                # exists() 为真，zf.write 会抛 IsADirectoryError 把整包下载打成 500。
                if not abs_path.is_file():
                    logger.warning("打包 ZIP 时文件不存在或不是常规文件，跳过: %s", abs_path)
                    continue
                arcname = _sanitize_zip_entry_name(record.original_filename, fallback_stem=str(record.id))
                if arcname in seen_names:
                    seen_names[arcname] += 1
                    stem = Path(arcname).stem
                    suffix = Path(arcname).suffix
                    arcname = f"{stem}_{seen_names[record.original_filename]}{suffix}"
                else:
                    seen_names[arcname] = 0
                zf.write(str(abs_path), arcname=arcname)
        return buf.getvalue()

    def _generate_filename(self, task_name: str, category: str | None, fmt: str) -> str:
        category_part = category if category is not None else "全部"
        today = timezone.localdate().strftime("%Y%m%d")
        raw = f"{task_name}_{category_part}_{today}.{fmt}"
        return _ILLEGAL_CHARS_RE.sub("_", raw)
