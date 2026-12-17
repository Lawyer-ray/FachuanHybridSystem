"""绑定文件夹扫描服务。"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Callable

from apps.core.exceptions import ValidationException

from .material_classification_service import MaterialClassificationService

if TYPE_CHECKING:
    from apps.document_recognition.services.text_extraction_service import TextExtractionService

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[str, int, str | None], None]


@dataclass(frozen=True)
class _VersionInfo:
    base_name: str
    version_token: str
    version_rank: int


class BoundFolderScanService:
    """扫描绑定目录中的 PDF，并生成分类建议。"""

    _MAX_TEXT_EXCERPT = 2000
    _SCAN_MAX_PAGES = 3

    _PATTERN_V = re.compile(r"^(?P<base>.*?)[\s._-]*[Vv](?P<num>\d+)$")
    _PATTERN_BRACKET = re.compile(r"^(?P<base>.*?)[\s._-]*[（(](?P<num>\d+)[）)]$")
    _PATTERN_COPY = re.compile(r"^(?P<base>.*?)[\s._-]*(?P<label>副本|复制)$")

    # 合同域扫描时，除 PDF 外也扫描的文件扩展名
    _CONTRACT_EXTRA_EXTENSIONS: frozenset[str] = frozenset({".docx", ".doc"})

    # 合同域扫描时，识别为案件子文件夹的关键词
    _CASE_SUBFOLDER_KEYWORDS: tuple[str, ...] = (
        "一审",
        "二审",
        "执行",
        "再审",
        "会见辩护",
        "立案材料",
        "递交给法院",
        "提交给法院",
        "法院反馈",
    )

    # 常法项目办案子文件夹关键词
    _NON_LITIGATION_WORK_KEYWORDS: tuple[str, ...] = ("办案",)

    def __init__(
        self,
        *,
        max_candidates: int = 0,
        text_extraction_service: TextExtractionService | None = None,
        classification_service: MaterialClassificationService | None = None,
    ) -> None:
        self._max_candidates = max_candidates  # 0 表示不限制数量
        if text_extraction_service is not None:
            self._text_extraction_service = text_extraction_service
        else:
            from apps.document_recognition.services.text_extraction_service import TextExtractionService

            self._text_extraction_service = TextExtractionService(
                text_limit=self._MAX_TEXT_EXCERPT,
                max_pages=self._SCAN_MAX_PAGES,
            )
        self._classification_service = classification_service or MaterialClassificationService()

    def scan_folder(
        self,
        *,
        folder_path: str,
        domain: str,
        progress_callback: ProgressCallback | None = None,
        enable_recognition: bool = True,
        classification_context: dict[str, Any] | None = None,
        scan_subfolder: str = "",
        storage_provider: Any | None = None,
        exclude_dir_keywords: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        # ── Cloud storage path ──
        if storage_provider is not None:
            return self._scan_cloud(
                folder_path=folder_path,
                domain=domain,
                progress_callback=progress_callback,
                enable_recognition=enable_recognition,
                classification_context=classification_context,
                scan_subfolder=scan_subfolder,
                storage_provider=storage_provider,
                exclude_dir_keywords=exclude_dir_keywords,
            )

        # ── Local filesystem path (existing logic) ──
        root = Path(folder_path).expanduser()
        if not root.exists() or not root.is_dir():
            raise ValidationException(
                message="绑定文件夹不可访问",
                code="FOLDER_NOT_ACCESSIBLE",
                errors={"folder_path": str(root)},
            )

        _notify(progress_callback, "scanning", 5, None)
        all_pdf_files = _collect_pdf_files(root)
        if exclude_dir_keywords:
            # 按文件夹段排除（如全局扫描默认跳过"客户资料"），只看目录名不看文件名
            all_pdf_files = [
                p
                for p in all_pdf_files
                if not _is_under_excluded_dir(p.relative_to(root).as_posix(), exclude_dir_keywords)
            ]
        deduped = self._deduplicate_files(all_pdf_files)

        if self._max_candidates > 0 and len(deduped) > self._max_candidates:
            deduped = deduped[: self._max_candidates]

        candidates: list[dict[str, Any]] = []

        # 合同域：仅凭文件名分类，无需提取 PDF 内容
        is_contract_domain = domain == "contract"

        total = len(deduped)
        for idx, item in enumerate(deduped, start=1):
            current_file = item["path"].name
            progress = _calc_progress(idx=idx, total=total)

            extraction_method = "none"
            text_excerpt = ""
            if enable_recognition and not is_contract_domain:
                _notify(progress_callback, "extracting", progress, current_file)
                try:
                    extraction = self._text_extraction_service.extract_text(item["path"].as_posix())
                    extraction_method = extraction.extraction_method if extraction.success else "none"
                    text_excerpt = (extraction.text or "")[: self._MAX_TEXT_EXCERPT]
                except Exception:
                    logger.exception("scan_extract_failed", extra={"path": item["path"].as_posix()})

            _notify(progress_callback, "classifying", progress, current_file)

            # 从文件路径中提取相对于扫描根目录的父文件夹名，作为类型提示
            parent_folder_hint = _extract_parent_folder_hint(
                file_path=item["path"],
                scan_root=root,
            )

            candidate = self._build_candidate(
                path=item["path"],
                base_name=item["base_name"],
                version_token=item["version_token"],
                extraction_method=extraction_method,
                text_excerpt=text_excerpt,
                domain=domain,
                enable_recognition=enable_recognition,
                classification_context=classification_context,
                scan_subfolder=scan_subfolder,
                parent_folder_hint=parent_folder_hint,
            )
            candidates.append(candidate)

        _notify(progress_callback, "completed", 100, None)

        return {
            "summary": {
                "total_files": len(all_pdf_files),
                "deduped_files": len(deduped),
                "classified_files": len(candidates),
            },
            "candidates": candidates,
        }

    def _build_candidate(
        self,
        *,
        path: Path,
        base_name: str,
        version_token: str,
        extraction_method: str,
        text_excerpt: str,
        domain: str,
        enable_recognition: bool,
        classification_context: dict[str, Any] | None,
        scan_subfolder: str = "",
        parent_folder_hint: str = "",
    ) -> dict[str, Any]:
        stat = path.stat()
        modified_at = datetime.fromtimestamp(stat.st_mtime, tz=UTC).isoformat()
        candidate: dict[str, Any] = {
            "source_path": path.as_posix(),
            "filename": path.name,
            "file_size": int(stat.st_size),
            "modified_at": modified_at,
            "base_name": base_name,
            "version_token": version_token,
            "extract_method": extraction_method,
            "text_excerpt": text_excerpt,
            "selected": True,
        }

        if domain == "contract":
            # 合同域仅凭文件名关键词 + 文件夹路径分类，不使用 AI
            suggestion = self._classification_service.classify_contract_material(
                filename=path.name,
                text_excerpt="",
                source_path=path.as_posix(),
                enable_ai=False,
            )
            candidate.update(
                {
                    "suggested_category": suggestion.get("category", "archive_document"),
                    "confidence": float(suggestion.get("confidence", 0.0) or 0.0),
                    "reason": str(suggestion.get("reason") or ""),
                }
            )
            return candidate

        if domain == "case":
            suggestion = self._classification_service.classify_case_material(
                filename=path.name,
                text_excerpt=text_excerpt,
                source_path=path.as_posix(),
                enable_ai=enable_recognition,
                context=classification_context,
                scan_subfolder=scan_subfolder,
                parent_folder_hint=parent_folder_hint,
            )
            candidate.update(
                {
                    "suggested_category": suggestion.get("category", "unknown"),
                    "suggested_side": suggestion.get("side", "unknown"),
                    "type_name_hint": suggestion.get("type_name_hint", ""),
                    "suggested_supervising_authority_id": suggestion.get("suggested_supervising_authority_id"),
                    "suggested_party_ids": suggestion.get("suggested_party_ids", []),
                    "confidence": float(suggestion.get("confidence", 0.0) or 0.0),
                    "reason": str(suggestion.get("reason") or ""),
                }
            )
            return candidate

        raise ValidationException(message="不支持的扫描领域", code="UNSUPPORTED_SCAN_DOMAIN", errors={"domain": domain})

    def _deduplicate_files(self, files: list[Path]) -> list[dict[str, Any]]:
        grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for file_path in files:
            stem = file_path.stem
            version = self._parse_version(stem)
            # 同名文件只在同一父目录内视为同文档的不同版本；不同子目录的同名文件
            # （如 1-一审/证据目录.pdf 与 2-二审/证据目录.pdf）是两个独立文书。
            group_key = (file_path.parent.as_posix(), _normalize_group_key(version.base_name))
            grouped.setdefault(group_key, []).append(
                {
                    "path": file_path,
                    "base_name": version.base_name,
                    "version_token": version.version_token,
                    "version_rank": version.version_rank,
                    "mtime": file_path.stat().st_mtime,
                }
            )

        deduped: list[dict[str, Any]] = []
        for group_items in grouped.values():
            group_items.sort(key=lambda x: (-x["version_rank"], -x["mtime"], x["path"].as_posix()))
            deduped.append(group_items[0])

        deduped.sort(key=lambda x: x["path"].as_posix())
        return deduped

    def _parse_version(self, stem: str) -> _VersionInfo:
        candidate = stem.strip()

        match_v = self._PATTERN_V.match(candidate)
        if match_v:
            num = int(match_v.group("num"))
            base_name = _clean_base_name(match_v.group("base"))
            return _VersionInfo(base_name=base_name, version_token=f"V{num}", version_rank=100 + num)

        match_bracket = self._PATTERN_BRACKET.match(candidate)
        if match_bracket:
            num = int(match_bracket.group("num"))
            base_name = _clean_base_name(match_bracket.group("base"))
            return _VersionInfo(base_name=base_name, version_token=f"({num})", version_rank=100 + num)

        match_copy = self._PATTERN_COPY.match(candidate)
        if match_copy:
            base_name = _clean_base_name(match_copy.group("base"))
            return _VersionInfo(base_name=base_name, version_token=str(match_copy.group("label")), version_rank=0)

        return _VersionInfo(base_name=_clean_base_name(candidate), version_token="", version_rank=1)

    # ── Cloud storage scan ─────────────────────────────────────

    def _scan_cloud(
        self,
        *,
        folder_path: str,
        domain: str,
        progress_callback: ProgressCallback | None,
        enable_recognition: bool,
        classification_context: dict[str, Any] | None,
        scan_subfolder: str,
        storage_provider: Any,
        exclude_dir_keywords: tuple[str, ...] = (),
    ) -> dict[str, Any]:  # pragma: no cover
        """Scan a cloud storage folder using CloudFolderScanner."""
        from apps.cloud_storage.scanner_adapter import CloudFolderScanner

        scanner = CloudFolderScanner(provider=storage_provider, root_path=folder_path)

        _notify(progress_callback, "scanning", 5, None)
        all_scanned = scanner.collect_pdf_files()
        if exclude_dir_keywords:
            # ScannedFile.as_posix 是相对扫描根目录的路径，与本地分支同一套目录段判定
            all_scanned = [s for s in all_scanned if not _is_under_excluded_dir(s.as_posix, exclude_dir_keywords)]

        deduped = self._deduplicate_scanned_files(all_scanned)

        if self._max_candidates > 0 and len(deduped) > self._max_candidates:
            deduped = deduped[: self._max_candidates]

        candidates: list[dict[str, Any]] = []
        is_contract_domain = domain == "contract"
        total = len(deduped)

        for idx, item in enumerate(deduped, start=1):
            scanned = item["scanned"]
            current_file = scanned.name
            progress = _calc_progress(idx=idx, total=total)

            extraction_method = "none"
            text_excerpt = ""
            if enable_recognition and not is_contract_domain:
                _notify(progress_callback, "extracting", progress, current_file)
                try:
                    file_bytes = scanner.read_file_bytes(scanned)
                    extraction_method, text_excerpt = self._extract_text_from_bytes(file_bytes)
                except Exception:
                    logger.exception("scan_extract_failed_cloud", extra={"path": scanned.as_posix})

            _notify(progress_callback, "classifying", progress, current_file)

            parent_folder_hint = _extract_parent_folder_hint_cloud(scanned, folder_path)

            candidate = self._build_candidate_cloud(
                scanned=scanned,
                base_name=item["base_name"],
                version_token=item["version_token"],
                extraction_method=extraction_method,
                text_excerpt=text_excerpt,
                domain=domain,
                enable_recognition=enable_recognition,
                classification_context=classification_context,
                scan_subfolder=scan_subfolder,
                parent_folder_hint=parent_folder_hint,
            )
            candidates.append(candidate)

        _notify(progress_callback, "completed", 100, None)

        return {
            "summary": {
                "total_files": len(all_scanned),
                "deduped_files": len(deduped),
                "classified_files": len(candidates),
            },
            "candidates": candidates,
        }

    def _deduplicate_scanned_files(self, files: list) -> list[dict[str, Any]]:
        """Deduplicate ScannedFile objects using the same logic as local dedup."""
        grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for scanned in files:
            stem = scanned.stem
            version = self._parse_version(stem)
            parent_dir = PurePosixPath(str(scanned.as_posix or "")).parent.as_posix()
            group_key = (parent_dir, _normalize_group_key(version.base_name))
            grouped.setdefault(group_key, []).append(
                {
                    "scanned": scanned,
                    "base_name": version.base_name,
                    "version_token": version.version_token,
                    "version_rank": version.version_rank,
                    "mtime": scanned.stat.mtime,
                }
            )

        deduped: list[dict[str, Any]] = []
        for group_items in grouped.values():
            group_items.sort(key=lambda x: (-x["version_rank"], -x["mtime"], x["scanned"].as_posix))
            deduped.append(group_items[0])

        deduped.sort(key=lambda x: x["scanned"].as_posix)
        return deduped

    def _extract_text_from_bytes(self, file_bytes: bytes) -> tuple[str, str]:
        """从 PDF 字节流中提取文本，返回 (extraction_method, text_excerpt)。"""
        import os
        import tempfile

        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp.write(file_bytes)
            tmp_path = tmp.name
        try:
            extraction = self._text_extraction_service.extract_text(tmp_path)
            method = extraction.extraction_method if extraction.success else "none"
            text = (extraction.text or "")[: self._MAX_TEXT_EXCERPT]
            return method, text
        finally:
            os.unlink(tmp_path)

    def _build_candidate_cloud(
        self,
        *,
        scanned: Any,
        base_name: str,
        version_token: str,
        extraction_method: str,
        text_excerpt: str,
        domain: str,
        enable_recognition: bool,
        classification_context: dict[str, Any] | None,
        scan_subfolder: str = "",
        parent_folder_hint: str = "",
    ) -> dict[str, Any]:
        """Build a candidate dict from a ScannedFile (cloud storage)."""
        from datetime import UTC, datetime

        modified_at = datetime.fromtimestamp(scanned.stat.mtime, tz=UTC).isoformat() if scanned.stat.mtime else ""
        candidate: dict[str, Any] = {
            "source_path": scanned.as_posix,
            "filename": scanned.name,
            "file_size": scanned.stat.size,
            "modified_at": modified_at,
            "base_name": base_name,
            "version_token": version_token,
            "extract_method": extraction_method,
            "text_excerpt": text_excerpt,
            "selected": True,
        }

        if domain == "contract":
            suggestion = self._classification_service.classify_contract_material(
                filename=scanned.name,
                text_excerpt="",
                source_path=scanned.as_posix,
                enable_ai=False,
            )
            candidate.update(
                {
                    "suggested_category": suggestion.get("category", "archive_document"),
                    "confidence": float(suggestion.get("confidence", 0.0) or 0.0),
                    "reason": str(suggestion.get("reason") or ""),
                }
            )
            return candidate

        if domain == "case":
            suggestion = self._classification_service.classify_case_material(
                filename=scanned.name,
                text_excerpt=text_excerpt,
                source_path=scanned.as_posix,
                enable_ai=enable_recognition,
                context=classification_context,
                scan_subfolder=scan_subfolder,
                parent_folder_hint=parent_folder_hint,
            )
            candidate.update(
                {
                    "suggested_category": suggestion.get("category", "unknown"),
                    "suggested_side": suggestion.get("side", "unknown"),
                    "type_name_hint": suggestion.get("type_name_hint", ""),
                    "suggested_supervising_authority_id": suggestion.get("suggested_supervising_authority_id"),
                    "suggested_party_ids": suggestion.get("suggested_party_ids", []),
                    "confidence": float(suggestion.get("confidence", 0.0) or 0.0),
                    "reason": str(suggestion.get("reason") or ""),
                }
            )
            return candidate

        raise ValidationException(message="不支持的扫描领域", code="UNSUPPORTED_SCAN_DOMAIN", errors={"domain": domain})


# ↓↓ 由 BoundFolderScanService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _extract_parent_folder_hint(file_path: Path, scan_root: Path) -> str:
    """从文件路径中提取相对于扫描根目录的直接父文件夹名，作为类型提示。

    例如扫描根目录为 "2-立案材料"，文件位于 "2-立案材料/执行申请书/xxx.pdf"，
    则返回 "执行申请书"；若文件直接在根目录下，则返回 ""。
    """
    try:
        relative = file_path.parent.relative_to(scan_root)
    except ValueError:
        return ""
    # 如果文件直接在扫描根目录下（relative 是 "."），无父文件夹提示
    if str(relative) == ".":
        return ""
    # 取最靠近文件的父目录名（relative 可能是 "执行申请书" 或 "子目录A/子目录B"）
    # 对于多级，取第一级（用户命名的分组目录）
    first_part = Path(relative).parts[0] if Path(relative).parts else ""
    # 去掉编号前缀：2-立案材料 → 立案材料
    return re.sub(r"^[\d]+[\s.\-_]*[\)）]?\s*", "", first_part).strip() or first_part


# ↓↓ 由 BoundFolderScanService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _notify(callback: ProgressCallback | None, status: str, progress: int, current_file: str | None) -> None:
    if callback is None:
        return
    callback(status, progress, current_file)


# ↓↓ 由 BoundFolderScanService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _calc_progress(*, idx: int, total: int) -> int:
    if total <= 0:
        return 100
    return min(99, max(10, int((idx / total) * 90) + 9))


# ↓↓ 由 BoundFolderScanService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _collect_pdf_files(root: Path) -> list[Path]:
    files = [p for p in root.rglob("*") if p.is_file() and p.suffix.lower() == ".pdf"]
    files.sort(key=lambda x: x.as_posix())
    return files


def _is_under_excluded_dir(rel_path: str, keywords: tuple[str, ...]) -> bool:
    """相对路径是否位于被排除的文件夹下（只看目录段，末段是文件名不参与）。"""
    segments = [seg for seg in str(rel_path or "").replace("\\", "/").split("/") if seg]
    if not segments:
        return False
    dir_segments = segments[:-1]
    return any(kw in segment for segment in dir_segments for kw in keywords)


# ↓↓ 由 BoundFolderScanService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _clean_base_name(base_name: str) -> str:
    value = (base_name or "").strip()
    value = re.sub(r"[\s._-]+", " ", value)
    return value.strip() or (base_name or "").strip()


# ↓↓ 由 BoundFolderScanService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _normalize_group_key(base_name: str) -> str:
    normalized = re.sub(r"[\s._-]+", " ", (base_name or "").strip().lower())
    return normalized or "_"


# ↓↓ 由 BoundFolderScanService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _extract_parent_folder_hint_cloud(scanned: Any, scan_root: str) -> str:
    """Extract parent folder hint from cloud file path."""
    from pathlib import PurePosixPath

    try:
        file_path = PurePosixPath(scanned.as_posix)
        root_path = PurePosixPath(scan_root)
        relative = file_path.parent.relative_to(root_path)
    except (ValueError, IndexError):
        return ""
    if str(relative) == ".":
        return ""
    first_part = relative.parts[0] if relative.parts else ""
    return re.sub(r"^[\d]+[\s.\-_]*[\)）]?\s*", "", first_part).strip() or first_part
