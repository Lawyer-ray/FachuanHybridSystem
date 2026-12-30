"""网页一键固证（CapturedSource）业务服务。

职责：
1. 调用纯规则校验 URL/状态/降级字段，计算 ``content_sha256``；
2. 按 ``(lawyer, case, canonical_url, content_sha256)`` 幂等去重（Service 查重 +
   条件唯一约束并发兜底）；
3. 归档一份带 SHA-256 固证头信息的 Markdown 到 ``MEDIA_ROOT/captures/``；
4. 绑定 ``case_id / contract_id`` 且对应本地文件夹可访问时，可选同步到
   ``参考资料/网页固证/``（云存储绑定或无访问权时如实跳过，不阻断固证入库）。
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from django.apps import apps as django_apps
from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.exceptions import ValidationException
from apps.core.filesystem.path_validator import FolderPathValidator

from ..domain.captures import (
    STATUS_COMPLETE,
    CaptureValidationError,
    build_archive_filename,
    build_archive_markdown,
    compute_content_sha256,
    validate_capture_payload,
    validate_capture_url,
)
from ..models import CapturedSource

logger = logging.getLogger("apps.insight")

#: 归档目录：MEDIA_ROOT/captures/{lawyer_id}/{sha[:2]}/{sha}.md
MEDIA_CAPTURES_SUBDIR = "captures"
#: 案卷/项目绑定文件夹下的网页固证子目录
BOUND_FOLDER_SUBDIR_PARTS: tuple[str, str] = ("参考资料", "网页固证")


def create_captured_source(
    *,
    lawyer_id: int,
    payload: Mapping[str, Any],
    user: Any | None = None,
) -> dict[str, Any]:
    """保存网页固证快照（幂等），返回序列化结果。"""
    status = str(payload.get("status") or STATUS_COMPLETE).strip().lower()
    canonical_url_raw = str(payload.get("canonical_url") or "")
    page_title = str(payload.get("page_title") or "").strip()[:500]
    site_name = str(payload.get("site_name") or "").strip()[:255]
    selected_excerpt = str(payload.get("selected_excerpt") or "").strip()
    content_markdown = str(payload.get("content_markdown") or "")
    screenshot_file = str(payload.get("screenshot_file") or "").strip()[:500]
    case_id = _optional_positive_int(payload.get("case_id"), field="case_id")
    contract_id = _optional_positive_int(payload.get("contract_id"), field="contract_id")

    try:
        canonical_url = validate_capture_url(canonical_url_raw)
        validate_capture_payload(
            status=status,
            canonical_url=canonical_url,
            page_title=page_title,
            selected_excerpt=selected_excerpt,
            content_markdown=content_markdown,
        )
    except CaptureValidationError as exc:
        raise ValidationException(
            message=str(exc),
            code="CAPTURE_INVALID",
            errors={"capture": str(exc)},
        ) from exc

    _ensure_target_accessible(case_id=case_id, contract_id=contract_id, user=user)
    content_sha256 = compute_content_sha256(
        content_markdown=content_markdown,
        selected_excerpt=selected_excerpt,
    )

    existing = _find_existing(
        lawyer_id=lawyer_id,
        case_id=case_id,
        canonical_url=canonical_url,
        content_sha256=content_sha256,
    )
    if existing is not None:
        archive_path = _write_media_archive(existing)
        return _serialize_capture(
            existing,
            deduplicated=True,
            archive_path=archive_path,
            archived_to_case_folder=False,
        )

    captured_at = timezone.now()
    try:
        with transaction.atomic():
            row = CapturedSource.objects.create(
                lawyer_id=lawyer_id,
                case_id=case_id,
                contract_id=contract_id,
                canonical_url=canonical_url,
                page_title=page_title,
                site_name=site_name,
                selected_excerpt=selected_excerpt,
                content_markdown=content_markdown,
                screenshot_file=screenshot_file,
                content_sha256=content_sha256,
                captured_at=captured_at,
                status=status,
            )
    except IntegrityError:
        # 并发请求同时插入同一 (lawyer, case, url, sha)：唯一约束兜底后回读已有行
        existing = _find_existing(
            lawyer_id=lawyer_id,
            case_id=case_id,
            canonical_url=canonical_url,
            content_sha256=content_sha256,
        )
        if existing is None:
            raise
        archive_path = _write_media_archive(existing)
        return _serialize_capture(
            existing,
            deduplicated=True,
            archive_path=archive_path,
            archived_to_case_folder=False,
        )

    archive_path = _write_media_archive(row)
    archived_to_case_folder = _sync_archive_to_bound_folder(row, user=user)
    return _serialize_capture(
        row,
        deduplicated=False,
        archive_path=archive_path,
        archived_to_case_folder=archived_to_case_folder,
    )


def _optional_positive_int(value: Any, *, field: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValidationException(
            message=f"{field} 必须是正整数",
            code="CAPTURE_INVALID",
            errors={field: value},
        )
    return value


def _ensure_target_accessible(*, case_id: int | None, contract_id: int | None, user: Any | None) -> None:
    """校验绑定目标既存在、又对当前登录用户可访问（防跨案件越权探测与非法绑定）。

    存在性与访问权任一不满足时统一抛同一错误码与文案，避免向调用方泄露
    「该 ID 是否存在」的差异。
    """
    if case_id is not None:
        case_model = django_apps.get_model("cases", "Case")
        exists = case_model.objects.filter(pk=case_id).exists()
        if not exists or user is None or not _user_can_access_case(case_id, user):
            raise ValidationException(
                message="关联案件不存在或无访问权限",
                code="CAPTURE_CASE_NOT_FOUND",
                errors={"case_id": case_id},
            )
    if contract_id is not None:
        contract_model = django_apps.get_model("contracts", "Contract")
        exists = contract_model.objects.filter(pk=contract_id).exists()
        if not exists or user is None or not _user_can_access_contract(contract_id, user):
            raise ValidationException(
                message="关联合同不存在或无访问权限",
                code="CAPTURE_CONTRACT_NOT_FOUND",
                errors={"contract_id": contract_id},
            )


def _find_existing(
    *,
    lawyer_id: int,
    case_id: int | None,
    canonical_url: str,
    content_sha256: str,
) -> CapturedSource | None:
    queryset = CapturedSource.objects.filter(
        lawyer_id=lawyer_id,
        canonical_url=canonical_url,
        content_sha256=content_sha256,
    )
    # case_id 为 None 时用 isnull 查询（django-stubs 不接受把 None 直接传给 FK filter）。
    queryset = queryset.filter(case_id=case_id) if case_id is not None else queryset.filter(case_id__isnull=True)
    return queryset.order_by("id").first()


def media_archive_relative_path(lawyer_id: int, content_sha256: str) -> str:
    """归档 Markdown 相对 MEDIA_ROOT 的路径（内容寻址，天然幂等）。"""
    return f"{MEDIA_CAPTURES_SUBDIR}/{lawyer_id}/{content_sha256[:2]}/{content_sha256}.md"


def _archive_markdown_for(row: CapturedSource) -> str:
    return build_archive_markdown(
        canonical_url=row.canonical_url,
        page_title=row.page_title,
        site_name=row.site_name,
        status=row.status,
        captured_at=_local_time(row.captured_at),
        content_sha256=row.content_sha256,
        selected_excerpt=row.selected_excerpt,
        content_markdown=row.content_markdown,
    )


def _local_time(value: datetime) -> datetime:
    return timezone.localtime(value) if timezone.is_aware(value) else value


def _write_media_archive(row: CapturedSource) -> str:
    rel_path = media_archive_relative_path(row.lawyer_id, row.content_sha256)
    abs_path = Path(settings.MEDIA_ROOT) / rel_path
    try:
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        abs_path.write_text(_archive_markdown_for(row), encoding="utf-8")
    except OSError:
        logger.warning("网页固证归档文件写入失败: capture_id=%s path=%s", row.pk, rel_path, exc_info=True)
        return ""
    return rel_path


def _sync_archive_to_bound_folder(row: CapturedSource, *, user: Any | None) -> bool:
    """同步一份归档到案卷/项目绑定文件夹的 ``参考资料/网页固证/``（可选、失败不阻断）。"""
    if row.case_id is not None and _write_to_case_folder(row, user=user):
        return True
    if row.contract_id is not None and _write_to_contract_folder(row, user=user):
        return True
    return False


def _write_to_case_folder(row: CapturedSource, *, user: Any | None) -> bool:
    if row.case_id is None:
        return False
    binding_model = django_apps.get_model("cases", "CaseFolderBinding")
    binding = binding_model.objects.filter(case_id=row.case_id).first()
    if binding is None:
        logger.info("网页固证跳过案卷同步（案件未绑定文件夹）: capture_id=%s case_id=%s", row.pk, row.case_id)
        return False
    if str(getattr(binding, "storage_type", "local") or "local") != "local":
        logger.info(
            "网页固证跳过案卷同步（非本地存储绑定）: capture_id=%s case_id=%s storage=%s",
            row.pk,
            row.case_id,
            getattr(binding, "storage_type", ""),
        )
        return False
    if user is not None and not _user_can_access_case(row.case_id, user):
        logger.warning("网页固证跳过案卷同步（无案件访问权）: capture_id=%s case_id=%s", row.pk, row.case_id)
        return False
    folder_path = str(getattr(binding, "resolved_folder_path", "") or "").strip()
    return _write_archive_into(folder_path=folder_path, row=row, owner_label=f"case:{row.case_id}")


def _write_to_contract_folder(row: CapturedSource, *, user: Any | None) -> bool:
    if row.contract_id is None:
        return False
    binding_model = django_apps.get_model("contracts", "ContractFolderBinding")
    binding = binding_model.objects.filter(contract_id=row.contract_id).first()
    if binding is None:
        logger.info("网页固证跳过项目同步（合同未绑定文件夹）: capture_id=%s contract_id=%s", row.pk, row.contract_id)
        return False
    if str(getattr(binding, "storage_type", "local") or "local") != "local":
        logger.info(
            "网页固证跳过项目同步（非本地存储绑定）: capture_id=%s contract_id=%s storage=%s",
            row.pk,
            row.contract_id,
            getattr(binding, "storage_type", ""),
        )
        return False
    if user is not None and not _user_can_access_contract(row.contract_id, user):
        logger.warning("网页固证跳过项目同步（无合同访问权）: capture_id=%s contract_id=%s", row.pk, row.contract_id)
        return False
    folder_path = str(getattr(binding, "folder_path", "") or "").strip()
    return _write_archive_into(folder_path=folder_path, row=row, owner_label=f"contract:{row.contract_id}")


def _user_can_access_case(case_id: int, user: Any) -> bool:
    from apps.cases.services.case.case_access_policy import CaseAccessPolicy

    return bool(CaseAccessPolicy().has_access(case_id=case_id, user=user, org_access=None))


def _user_can_access_contract(contract_id: int, user: Any) -> bool:
    from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy

    return bool(ContractAccessPolicy().has_access(contract_id=contract_id, user=user, org_access=None))


def _write_archive_into(*, folder_path: str, row: CapturedSource, owner_label: str) -> bool:
    if not folder_path:
        return False
    # 安全审计 093-be-core-1（纵深防御）：POSIX 前导 `//` 会被 Path.resolve() 折成
    # 单斜杠本地目录，历史脏绑定可能靠它指向允许根之外；本同步入口只做失败不阻断。
    if FolderPathValidator().is_posix_double_slash_path(folder_path):
        logger.warning("网页固证跳过卷宗同步（绑定路径为双斜杠绝对路径）: %s", owner_label)
        return False
    try:
        root = Path(folder_path).expanduser().resolve()
    except OSError:
        logger.warning("网页固证跳过卷宗同步（路径无法解析）: %s capture_id=%s", owner_label, row.pk, exc_info=True)
        return False
    if not root.is_dir():
        logger.warning("网页固证跳过卷宗同步（绑定目录不可访问）: %s path=%s", owner_label, root)
        return False

    target_dir = root.joinpath(*BOUND_FOLDER_SUBDIR_PARTS).resolve()
    if not target_dir.is_relative_to(root):
        logger.warning("网页固证跳过卷宗同步（目标目录越界）: %s", owner_label)
        return False
    filename = build_archive_filename(
        captured_at=_local_time(row.captured_at),
        page_title=row.page_title,
        content_sha256=row.content_sha256,
    )
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        (target_dir / filename).write_text(_archive_markdown_for(row), encoding="utf-8")
    except OSError:
        logger.warning("网页固证卷宗同步写入失败: %s capture_id=%s", owner_label, row.pk, exc_info=True)
        return False
    logger.info("网页固证已同步到卷宗目录: %s capture_id=%s file=%s", owner_label, row.pk, filename)
    return True


def _serialize_capture(
    row: CapturedSource,
    *,
    deduplicated: bool,
    archive_path: str,
    archived_to_case_folder: bool,
) -> dict[str, Any]:
    return {
        "id": row.pk,
        "case_id": row.case_id,
        "contract_id": row.contract_id,
        "canonical_url": row.canonical_url,
        "page_title": row.page_title,
        "site_name": row.site_name,
        "selected_excerpt": row.selected_excerpt,
        "content_sha256": row.content_sha256,
        "screenshot_file": row.screenshot_file,
        "status": row.status,
        "captured_at": row.captured_at.isoformat(),
        "deduplicated": deduplicated,
        "archive_path": archive_path,
        "archived_to_case_folder": archived_to_case_folder,
    }
