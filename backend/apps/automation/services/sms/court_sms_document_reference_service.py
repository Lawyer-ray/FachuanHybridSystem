"""法院短信文书引用解析服务。"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.db import transaction

from apps.automation.models import CourtSMS
from apps.core.services.storage_service import resolve_media_path

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CourtSMSDocumentReference:  # pragma: no cover
    """法院短信文书引用信息。"""

    display_name: str
    file_path: str
    source: str
    court_document_id: int | None = None
    download_status_display: str | None = None


class CourtSMSDocumentReferenceService:  # pragma: no cover
    """聚合 CourtSMS 文书引用（多来源 + 去重）。"""

    def collect(
        self,
        sms: CourtSMS,
        *,
        include_case_log_attachments: bool = True,
    ) -> list[CourtSMSDocumentReference]:  # pragma: no cover
        """聚合本短信的文书引用。

        Args:
            sms: 短信记录
            include_case_log_attachments: 是否把**案件日志下的全部附件**也算进来。
                默认 True 仅用于「详情展示」——律师看到同案件的文书是有帮助的。
                **送识别/送记一笔必须传 False**：案件日志会长期累积同一案件多次送达的
                全部文书，把别人那条短信的判决书当成这条短信的文书去识别，会把上诉期/
                缴费期限写进错误的上下文（2026-11-14 实测 57/63 条短信被这样错配）。
        """
        refs: list[CourtSMSDocumentReference] = []
        seen_paths: set[str] = set()
        seen_names: set[str] = set()
        seen_digests: set[str] = set()

        self._collect_from_court_documents(sms, refs, seen_paths, seen_names, seen_digests)
        self._collect_from_sms_paths(sms, refs, seen_paths, seen_names, seen_digests)
        self._collect_from_task_result(sms, refs, seen_paths, seen_names, seen_digests)
        if include_case_log_attachments:
            self._collect_from_case_log_attachments(sms, refs, seen_paths, seen_names, seen_digests)

        return refs

    def _accept_path(
        self,
        raw_path: str | None,
        seen_paths: set[str],
        seen_names: set[str],
        seen_digests: set[str],
        *,
        sms_id: int | None,
    ) -> str | None:  # pragma: no cover
        """路径规范化后做三重去重（绝对路径 / 文件名 / 内容 SHA-256），通过则登记并返回。

        同一份文书会以多副本存在：下载原件（task_result）+ 归档到案件日志的复制件
        （case_log_attachment，重名时带 _N 后缀），路径与文件名都不同，必须按内容
        哈希判同，否则详情里同一份文书出现两次。
        """
        normalized = self._normalize_existing_path(raw_path, sms_id=sms_id)
        if not normalized or normalized in seen_paths:
            return None

        file_name = Path(normalized).name
        if file_name in seen_names:
            return None

        digest = self._file_digest(Path(normalized))
        if digest is not None and digest in seen_digests:
            return None

        seen_paths.add(normalized)
        seen_names.add(file_name)
        if digest is not None:
            seen_digests.add(digest)
        return normalized

    def _file_digest(self, path: Path) -> str | None:  # pragma: no cover
        """文件内容 SHA-256（流式读取）；读不到不阻断收集，返回 None。"""
        try:
            if not path.is_file():
                return None
            digest = hashlib.sha256()
            with path.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    digest.update(chunk)
            return digest.hexdigest()
        except OSError:
            logger.debug("计算文件 SHA-256 摘要失败（已忽略）", exc_info=True)
            return None

    def has_any_references(self, sms: CourtSMS) -> bool:  # pragma: no cover
        """快速检查是否有文书引用（不做文件系统 I/O，适用于列表页）。"""
        if sms.document_file_paths:
            return True
        if sms.scraper_task:
            if hasattr(sms.scraper_task, "documents") and sms.scraper_task.documents.exists():
                return True
            result = sms.scraper_task.result
            if isinstance(result, dict) and (result.get("renamed_files") or result.get("files")):
                return True
        if sms.case_log:
            attachments = getattr(sms.case_log, "attachments", None)
            if attachments is not None and attachments.exists():
                return True
        return False

    def _collect_from_court_documents(  # pragma: no cover
        self,
        sms: CourtSMS,
        refs: list[CourtSMSDocumentReference],
        seen_paths: set[str],
        seen_names: set[str],
        seen_digests: set[str],
    ) -> None:
        if not sms.scraper_task or not hasattr(sms.scraper_task, "documents"):
            return

        # 用 .all() 走 prefetch 缓存再在内存过滤；对关联直接 .filter() 会绕过缓存
        # 发新查询（async 调用方会因此抛 SynchronousOnlyOperation）
        for doc in sms.scraper_task.documents.all():
            if doc.download_status != "success":
                continue
            normalized = self._accept_path(
                doc.local_file_path, seen_paths, seen_names, seen_digests, sms_id=getattr(sms, "id", None)
            )
            if not normalized:
                continue
            refs.append(
                CourtSMSDocumentReference(
                    display_name=Path(normalized).name,
                    file_path=normalized,
                    source="court_document",
                    court_document_id=int(doc.id),
                    download_status_display=doc.get_download_status_display(),
                )
            )

    def _collect_from_sms_paths(  # pragma: no cover
        self,
        sms: CourtSMS,
        refs: list[CourtSMSDocumentReference],
        seen_paths: set[str],
        seen_names: set[str],
        seen_digests: set[str],
    ) -> None:
        paths = sms.document_file_paths if isinstance(sms.document_file_paths, list) else []
        for raw_path in paths:
            normalized = self._accept_path(
                raw_path, seen_paths, seen_names, seen_digests, sms_id=getattr(sms, "id", None)
            )
            if not normalized:
                continue
            refs.append(
                CourtSMSDocumentReference(
                    display_name=Path(normalized).name,
                    file_path=normalized,
                    source="sms_reference",
                )
            )

    def _collect_from_task_result(  # pragma: no cover
        self,
        sms: CourtSMS,
        refs: list[CourtSMSDocumentReference],
        seen_paths: set[str],
        seen_names: set[str],
        seen_digests: set[str],
    ) -> None:
        if not sms.scraper_task or not isinstance(sms.scraper_task.result, dict):
            return

        result = sms.scraper_task.result
        candidate_paths = [*result.get("renamed_files", []), *result.get("files", [])]
        for raw_path in candidate_paths:
            normalized = self._accept_path(
                raw_path, seen_paths, seen_names, seen_digests, sms_id=getattr(sms, "id", None)
            )
            if not normalized:
                continue
            refs.append(
                CourtSMSDocumentReference(
                    display_name=Path(normalized).name,
                    file_path=normalized,
                    source="task_result",
                )
            )

    def _collect_from_case_log_attachments(  # pragma: no cover
        self,
        sms: CourtSMS,
        refs: list[CourtSMSDocumentReference],
        seen_paths: set[str],
        seen_names: set[str],
        seen_digests: set[str],
    ) -> None:
        if not sms.case_log:
            return

        attachments = getattr(sms.case_log, "attachments", None)
        if attachments is None:
            return

        for attachment in attachments.all():
            file_obj = getattr(attachment, "file", None)
            if not file_obj:
                continue

            raw_path = getattr(file_obj, "path", "") or getattr(file_obj, "name", "")
            normalized = self._accept_path(
                raw_path, seen_paths, seen_names, seen_digests, sms_id=getattr(sms, "id", None)
            )
            if not normalized:
                continue
            refs.append(
                CourtSMSDocumentReference(
                    display_name=Path(normalized).name,
                    file_path=normalized,
                    source="case_log_attachment",
                )
            )

    def merge_and_save_paths(self, sms: CourtSMS, paths: list[str]) -> None:  # pragma: no cover
        """将新路径写入短信统一文书引用字段（去重合并）。"""
        existing = sms.document_file_paths if isinstance(sms.document_file_paths, list) else []
        merged: list[str] = []
        seen: set[str] = set()

        for raw_path in [*existing, *paths]:
            normalized = self._normalize_existing_path(raw_path, sms_id=getattr(sms, "id", None))
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            merged.append(normalized)

        if merged == existing:
            return

        sms.document_file_paths = merged
        sms.save(update_fields=["document_file_paths", "updated_at"])

    # ------------------------------------------------------------------
    # 重命名后的引用同步（手动重命名 / 自动重命名两条路径共用）
    # ------------------------------------------------------------------

    @transaction.atomic
    def sync_document_references(
        self,
        sms: CourtSMS,
        old_path: str,
        new_path: str,
        court_document_id: int | None = None,
    ) -> None:  # pragma: no cover
        """同步重命名后的引用路径，保证后续下载命中新文件名。

        物理文件重命名后，若不回写以下引用，会出现下载 404、删除时原件成孤儿、
        兜底匹配错配等问题：
        1. CourtSMS.document_file_paths
        2. ScraperTask.result 的 files / renamed_files
        3. CaseLog 附件
        4. CourtDocument.local_file_path（court_document_id 提供时）

        四处写同一事务提交：任一处失败整体回滚，不留「部分引用新路径、部分旧路径」。
        """
        old_norm = self._normalize_path_like(old_path)
        new_norm = self._normalize_path_like(new_path)

        self._sync_sms_document_paths(sms, old_norm, new_norm)
        self._sync_scraper_result_paths(sms, old_norm, new_norm)
        self._sync_case_log_attachment_paths(sms, old_norm, new_norm)

        if court_document_id:
            from apps.automation.models import CourtDocument

            CourtDocument.objects.filter(id=court_document_id).update(local_file_path=new_norm)

    def _normalize_path_like(self, raw_path: str | Path | None) -> str:  # pragma: no cover
        """将相对/绝对路径统一为规范绝对路径（不要求文件存在）"""
        path = Path(str(raw_path or ""))
        if not path.is_absolute():
            path = Path(settings.MEDIA_ROOT) / path
        return path.resolve(strict=False).as_posix()

    def _sync_sms_document_paths(self, sms: CourtSMS, old_norm: str, new_norm: str) -> None:  # pragma: no cover
        paths = sms.document_file_paths if isinstance(sms.document_file_paths, list) else []
        changed = False
        updated_paths: list[str] = []

        for raw in paths:
            current = str(raw)
            if self._normalize_path_like(current) == old_norm:
                updated_paths.append(new_norm)
                changed = True
            else:
                updated_paths.append(current)

        if changed:
            sms.document_file_paths = updated_paths
            sms.save(update_fields=["document_file_paths", "updated_at"])

    def _sync_scraper_result_paths(self, sms: CourtSMS, old_norm: str, new_norm: str) -> None:  # pragma: no cover
        task = sms.scraper_task
        if not task or not isinstance(task.result, dict):
            return

        result = task.result
        changed = False

        for key in ("files", "renamed_files"):
            values = result.get(key)
            if not isinstance(values, list):
                continue
            updated: list[str] = []
            key_changed = False
            for raw in values:
                current = str(raw)
                if self._normalize_path_like(current) == old_norm:
                    updated.append(new_norm)
                    key_changed = True
                else:
                    updated.append(current)
            if key_changed:
                result[key] = updated
                changed = True

        if changed:
            task.result = result
            task.save(update_fields=["result", "updated_at"])

    def _sync_case_log_attachment_paths(self, sms: CourtSMS, old_norm: str, new_norm: str) -> None:  # pragma: no cover
        if not sms.case_log:
            return

        media_root = Path(settings.MEDIA_ROOT).resolve()
        new_path = Path(new_norm).resolve(strict=False)

        try:
            relative_new_path = new_path.relative_to(media_root).as_posix()
        except ValueError:
            return

        attachments = getattr(sms.case_log, "attachments", None)
        if attachments is None:
            return

        for attachment in attachments.all():
            file_obj = getattr(attachment, "file", None)
            if not file_obj:
                continue

            current_raw = getattr(file_obj, "path", "") or getattr(file_obj, "name", "")
            if self._normalize_path_like(current_raw) != old_norm:
                continue

            attachment.file.name = relative_new_path
            attachment.save(update_fields=["file"])

    def _normalize_existing_path(self, raw_path: str | None, *, sms_id: int | None = None) -> str | None:
        """把引用路径解析成规范绝对路径；**文件不存在就返回 None**。

        审计 P05-02：旧实现在路径不存在时会猜——先按 stem 前缀匹配，再兜底取「同目录同后缀
        最新文件」当成这份文书。同目录下往往躺着同一案件多次送达的多份文书，猜出来的那份
        不是短信记录的那份（2026-11-14 实测 57/63 条短信因此错配，上诉期/缴费期限被写进
        错误的上下文）。少一份文书只是详情里缺一项，猜错会改错期限——所以这里只做
        「存在性 + 规范化」，找不到就返回 None 并留 warning（写明短信 id 与目标路径）。
        """
        if not raw_path:
            return None

        path = resolve_media_path(str(raw_path))

        if path.exists():
            return path.resolve().as_posix()

        logger.warning(
            "短信 %s 的文书引用路径不存在，已跳过（不再按同目录文件兜底猜）: %s",
            sms_id,
            path,
        )
        return None
