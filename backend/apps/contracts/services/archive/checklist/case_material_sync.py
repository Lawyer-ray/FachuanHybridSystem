"""案件材料同步到归档。"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Any

from django.db import transaction

from apps.contracts.models import Contract
from apps.contracts.models.finalized_material import FinalizedMaterial, MaterialCategory
from apps.core.exceptions import ValidationException
from apps.core.filesystem.upload_paths import MediaEntity
from apps.core.services.storage_service import to_media_abs

from ..category_mapping import get_archive_category
from ..constants import ARCHIVE_CHECKLIST, ARCHIVE_SUBITEM_ORDER_RULES, CASE_MATERIAL_KEYWORD_MAPPING
from .material_mapping import match_type_name_to_code

logger = logging.getLogger("apps.contracts.archive")


def _convert_to_pdf_if_needed(
    rel_path: str,
    safe_name: str,
    contract_id: int,
) -> tuple[str, str]:
    """将 doc/docx/image 文件自动转为 PDF，已是 PDF 则不处理。

    转换成功后原文件被删除，返回新的 (rel_path, safe_name)。
    转换失败时保留原文件，graceful degradation。
    """
    from apps.contracts.adapters.documents_pdf_adapter import to_temp_pdf

    abs_path = to_media_abs(rel_path)
    if not abs_path.exists():
        return rel_path, safe_name

    pdf_path, is_temp = to_temp_pdf(abs_path)
    if pdf_path is None or not is_temp:
        # 已是 PDF 或转换失败，不处理
        return rel_path, safe_name

    try:
        # 保留原目录和 UUID 文件名，只改后缀
        new_abs = abs_path.with_suffix(".pdf")
        shutil.move(str(pdf_path), str(new_abs))

        # 删除原文件
        try:
            abs_path.unlink()
        except OSError:
            logger.debug("转PDF后删除原文件失败（已忽略）: path=%s", abs_path, exc_info=True)

        new_rel = rel_path.rsplit(".", 1)[0] + ".pdf"
        new_name = safe_name.rsplit(".", 1)[0] + ".pdf" if "." in safe_name else safe_name + ".pdf"

        logger.info(
            "归档材料已自动转PDF: %s → %s (contract_id=%s)",
            safe_name,
            new_name,
            contract_id,
        )
        return new_rel, new_name

    except Exception as e:
        logger.warning(
            "归档材料转PDF后保存失败: %s, error=%s (contract_id=%s)",
            safe_name,
            e,
            contract_id,
        )
        # 清理临时文件
        try:
            pdf_path.unlink(missing_ok=True)
        except OSError:
            logger.debug("清理转PDF临时文件失败（已忽略）: path=%s", pdf_path, exc_info=True)
        return rel_path, safe_name


def get_case_material_match_map(
    contract: Contract,
) -> dict[str, Any]:
    """获取合同关联案件中 CaseMaterial → archive_item_code 的匹配映射。"""
    archive_category = get_archive_category(contract.case_type)
    keyword_map = CASE_MATERIAL_KEYWORD_MAPPING.get(archive_category, {})
    checklist_items = ARCHIVE_CHECKLIST.get(archive_category, [])

    case_source_items = {item["code"]: item for item in checklist_items if item["source"] == "case"}

    existing_codes = set(
        FinalizedMaterial.objects.filter(
            contract=contract,
            archive_item_code__in=case_source_items.keys(),
        ).values_list("archive_item_code", flat=True)
    )

    synced_case_material_codes = set(
        FinalizedMaterial.objects.filter(
            contract=contract,
            archive_item_code__in=case_source_items.keys(),
            category=MaterialCategory.CASE_MATERIAL,
        ).values_list("archive_item_code", flat=True)
    )

    from apps.cases.models import CaseMaterial

    cases = list(contract.cases.all().only("id", "name"))

    cases_result: list[dict[str, Any]] = []
    summary_code_to_info: dict[str, dict[str, Any]] = {}
    all_matched_material_ids: set[int] = set()
    all_unmatched: list[dict[str, Any]] = []

    # 一次查询批量取回全部案件的材料，再按案件分组，消除逐案查询
    case_ids = [c.id for c in cases]
    materials_by_case: dict[int, list[Any]] = {}
    for cm in CaseMaterial.objects.filter(case_id__in=case_ids).only("id", "type_name", "category", "case_id"):
        materials_by_case.setdefault(cm.case_id, []).append(cm)

    for case in cases:
        case_materials = materials_by_case.get(case.id, [])

        case_matches: list[dict[str, Any]] = []
        case_code_to_material_ids: dict[str, list[int]] = {}

        for cm in case_materials:
            matched_code = match_type_name_to_code(cm.type_name, keyword_map)
            if matched_code and matched_code in case_source_items:
                case_code_to_material_ids.setdefault(matched_code, []).append(cm.id)
                all_matched_material_ids.add(cm.id)
            else:
                all_unmatched.append(
                    {
                        "id": cm.id,
                        "type_name": cm.type_name,
                        "category": cm.category,
                        "case_id": case.id,
                        "case_name": case.name,
                    }
                )

        for code, item in case_source_items.items():
            cm_ids = case_code_to_material_ids.get(code, [])
            if cm_ids:
                case_matches.append(
                    {
                        "archive_item_code": code,
                        "archive_item_name": item["name"],
                        "case_material_ids": cm_ids,
                        "already_synced": code in existing_codes,
                    }
                )

                if code not in summary_code_to_info:
                    summary_code_to_info[code] = {
                        "archive_item_code": code,
                        "archive_item_name": item["name"],
                        "total_count": 0,
                        "case_count": 0,
                        "already_synced": code in existing_codes,
                        "has_case_material_sync": code in synced_case_material_codes,
                    }
                summary_code_to_info[code]["total_count"] += len(cm_ids)
                summary_code_to_info[code]["case_count"] += 1

        if case_matches:
            cases_result.append(
                {
                    "case_id": case.id,
                    "case_name": case.name,
                    "matches": case_matches,
                }
            )

    summary = [summary_code_to_info[code] for code in case_source_items if code in summary_code_to_info]

    synced_count = sum(1 for s in summary if s["already_synced"])
    matchable_count = len(all_matched_material_ids)

    return {
        "archive_category": archive_category,
        "cases": cases_result,
        "summary": summary,
        "unmatched_case_materials": all_unmatched,
        "synced_count": synced_count,
        "matchable_count": matchable_count,
    }


def _collect_matching_materials(
    cases: Any, keyword_map: dict[str, list[str]], case_source_items: dict[str, Any]
) -> dict[str, list[Any]]:
    """收集所有案件中匹配的材料，聚合全部命中案件的材料（与预览 get_case_material_match_map 口径一致）。"""
    from apps.cases.models import CaseMaterial

    code_to_case_materials: dict[str, list[Any]] = {}

    cases_list = list(cases)
    case_ids = [c.id for c in cases_list]
    if not case_ids:
        return code_to_case_materials

    # 一次查询批量取回全部案件的材料，再按案件分组，消除逐案查询
    materials_by_case: dict[int, list[Any]] = {}
    materials = (
        CaseMaterial.objects.filter(case_id__in=case_ids)
        .select_related("source_attachment")
        .only("id", "type_name", "category", "source_attachment_id", "source_attachment__file", "case_id")
    )
    for cm in materials:
        materials_by_case.setdefault(cm.case_id, []).append(cm)

    for case in cases_list:
        case_materials = materials_by_case.get(case.id, [])
        for cm in case_materials:
            matched_code = match_type_name_to_code(cm.type_name, keyword_map)
            if not matched_code or matched_code not in case_source_items:
                continue
            code_to_case_materials.setdefault(matched_code, []).append(cm)

    return code_to_case_materials


def sync_case_materials_to_archive(
    contract: Contract,
    archive_item_codes: list[str] | None = None,
    case_ids: list[int] | None = None,
) -> dict[str, Any]:  # pragma: no cover
    """将案件材料同步到归档材料（FinalizedMaterial）。"""
    archive_category = get_archive_category(contract.case_type)
    keyword_map = CASE_MATERIAL_KEYWORD_MAPPING.get(archive_category, {})
    checklist_items = ARCHIVE_CHECKLIST.get(archive_category, [])
    case_source_items = {item["code"]: item for item in checklist_items if item["source"] == "case"}

    if archive_item_codes is not None:
        case_source_items = {k: v for k, v in case_source_items.items() if k in archive_item_codes}

    existing_codes = set(
        FinalizedMaterial.objects.filter(
            contract=contract,
            archive_item_code__in=case_source_items.keys(),
        ).values_list("archive_item_code", flat=True)
    )

    cases_qs = contract.cases.all()
    if case_ids is not None:
        cases_qs = cases_qs.filter(id__in=case_ids)
    cases = list(cases_qs.only("id", "name"))

    case_name_map: dict[int, str] = {c.id: c.name for c in cases}

    code_to_case_materials = _collect_matching_materials(cases, keyword_map, case_source_items)

    synced: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    for code, item in case_source_items.items():
        if code in existing_codes:
            skipped.append({"archive_item_code": code, "reason": "已有归档材料"})
            continue

        cms = code_to_case_materials.get(code, [])
        if not cms:
            skipped.append({"archive_item_code": code, "reason": "案件无匹配材料"})
            continue

        for cm in cms:
            # 材料可能聚合自多个案件，归属按每条材料自身的案件报告
            source_case_id = cm.case_id
            source_case_name = case_name_map.get(source_case_id, "")
            try:
                material = _copy_case_material_to_finalized(
                    contract=contract,
                    case_material=cm,
                    archive_item_code=code,
                )
                if material:
                    synced.append(
                        {
                            "archive_item_code": code,
                            "material_id": material.id,
                            "filename": material.original_filename,
                            "case_id": source_case_id,
                            "case_name": source_case_name,
                        }
                    )
                else:
                    errors.append(
                        {
                            "archive_item_code": code,
                            "error": "文件不存在或无法复制",
                            "case_id": source_case_id,
                        }
                    )
            except Exception as e:
                logger.exception("同步案件材料失败: code=%s, cm_id=%s", code, cm.id)
                errors.append(
                    {
                        "archive_item_code": code,
                        "error": str(e),
                        "case_id": source_case_id,
                    }
                )

    _apply_initial_order_for_synced(synced)

    return {"synced": synced, "skipped": skipped, "errors": errors}


def reset_and_resync_case_materials(
    contract: Contract,
    archive_item_codes: list[str] | None = None,
) -> dict[str, Any]:  # pragma: no cover
    """重置并重新同步案件材料到归档。"""
    archive_category = get_archive_category(contract.case_type)
    checklist_items = ARCHIVE_CHECKLIST.get(archive_category, [])
    case_source_items = {item["code"]: item for item in checklist_items if item["source"] == "case"}

    if archive_item_codes is not None:
        target_codes = {c for c in archive_item_codes if c in case_source_items}
    else:
        target_codes = set(
            FinalizedMaterial.objects.filter(
                contract=contract,
                category=MaterialCategory.CASE_MATERIAL,
                archive_item_code__in=case_source_items.keys(),
            ).values_list("archive_item_code", flat=True)
        )

    if not target_codes:
        return {
            "deleted_count": 0,
            "deleted_files": [],
            "sync_result": {"synced": [], "skipped": [], "errors": []},
        }

    materials_to_delete = list(
        FinalizedMaterial.objects.filter(
            contract=contract,
            archive_item_code__in=target_codes,
            category=MaterialCategory.CASE_MATERIAL,
        ).only("id", "file_path", "archive_item_code")
    )

    # S49-15（2026-11-23 二轮审计）：原实现「先把文件 unlink、再删行」，且两层调用
    # 方（api / admin）都没有事务——中途抛错就停在「文件与行都已没了」的不可恢复
    # 中间态（连原来有哪些文件都无从得知）。现在 DB 是权威：行删除在同一事务内
    # 完成，物理文件推迟到行提交之后再删（删文件失败只留孤寡文件，不丢数据）。
    # B086-387：删旧行与重建新行必须同一事务；重建出任何错误（如源文件缺失）
    # 整体回滚，旧归档行与磁盘副本原样保留，提交成功后才删旧文件。
    deleted_count = len(materials_to_delete)
    mat_ids = [m.id for m in materials_to_delete]
    with transaction.atomic():
        FinalizedMaterial.objects.filter(id__in=mat_ids).delete()
        sync_result = sync_case_materials_to_archive(
            contract,
            archive_item_codes=list(target_codes),
        )
        if sync_result["errors"]:
            transaction.set_rollback(True)
            deleted_count = 0
            sync_result = {
                "synced": [],
                "skipped": sync_result["skipped"],
                "errors": sync_result["errors"],
            }

    deleted_files: list[str] = []
    if deleted_count:
        for mat in materials_to_delete:
            if not mat.file_path:
                continue
            try:
                abs_file = to_media_abs(mat.file_path)
            except ValidationException as e:
                logger.warning("重置同步：归档文件路径无效 %s: %s", mat.file_path, e.message)
                continue
            if abs_file.exists():
                try:
                    abs_file.unlink()
                    deleted_files.append(mat.file_path)
                    logger.info(
                        "重置同步：删除归档文件 %s (material_id=%s, code=%s)",
                        mat.file_path,
                        mat.id,
                        mat.archive_item_code,
                    )
                except OSError as e:
                    logger.warning("重置同步：删除归档文件失败 %s: %s", mat.file_path, e)

    logger.info(
        "重置同步：已删除 %d 个归档材料 (codes=%s)",
        deleted_count,
        target_codes,
        extra={"contract_id": contract.id},
    )

    return {
        "deleted_count": deleted_count,
        "deleted_files": deleted_files,
        "sync_result": sync_result,
    }


def upload_material_to_archive_item(
    contract: Contract,
    archive_item_code: str,
    uploaded_file: Any,
) -> FinalizedMaterial:  # pragma: no cover
    """将用户上传的文件保存为归档材料，关联到指定清单项。"""
    from apps.core.services import storage_service as storage

    archive_category = get_archive_category(contract.case_type)
    checklist_items = ARCHIVE_CHECKLIST.get(archive_category, [])

    valid_codes = {item["code"] for item in checklist_items}
    if archive_item_code not in valid_codes:
        raise ValueError(f"无效的归档清单编号: {archive_item_code}")

    rel_path, safe_name = storage.save_uploaded_file(
        uploaded_file=uploaded_file,
        rel_dir=f"{MediaEntity.CONTRACT_FINALIZED}/{contract.id}",
        allowed_extensions=[".pdf", ".docx", ".doc", ".jpg", ".jpeg", ".png", ".xlsx", ".xls"],
        max_size_bytes=50 * 1024 * 1024,
    )

    rel_path, safe_name = _convert_to_pdf_if_needed(rel_path, safe_name, contract.id)

    max_order = (
        FinalizedMaterial.objects.filter(
            contract=contract,
            archive_item_code=archive_item_code,
        )
        .order_by("-order")
        .values_list("order", flat=True)
        .first()
        or 0
    )

    material = FinalizedMaterial.objects.create(
        contract=contract,
        file_path=rel_path,
        original_filename=safe_name,
        category=MaterialCategory.ARCHIVE_UPLOAD,
        archive_item_code=archive_item_code,
        order=max_order + 1,
    )

    logger.info(
        "归档材料上传成功: %s → %s",
        safe_name,
        archive_item_code,
        extra={"contract_id": contract.id, "material_id": material.id},
    )

    return material


def _copy_case_material_to_finalized(
    contract: Contract,
    case_material: Any,
    archive_item_code: str,
) -> FinalizedMaterial | None:  # pragma: no cover
    """将 CaseMaterial 的附件文件复制为 FinalizedMaterial。"""
    attachment = case_material.source_attachment
    if not attachment:
        return None

    file_field = attachment.file
    file_path = getattr(file_field, "name", "")
    if not file_path:
        return None

    try:
        abs_path = to_media_abs(file_path)
    except ValidationException as e:
        logger.warning("案件材料文件路径无效: %s (%s)", file_path, e.message)
        return None
    if not abs_path.exists():
        logger.warning("案件材料文件不存在: %s", abs_path)
        return None

    file_content = abs_path.read_bytes()
    original_filename = Path(file_path).name

    from django.core.files.base import ContentFile

    from apps.core.services import storage_service as storage

    rel_path, safe_name = storage.save_uploaded_file(
        uploaded_file=ContentFile(file_content, name=original_filename),
        rel_dir=f"{MediaEntity.CONTRACT_FINALIZED}/{contract.id}",
        allowed_extensions=[".docx", ".pdf", ".doc", ".jpg", ".jpeg", ".png", ".xlsx", ".xls"],
        max_size_bytes=50 * 1024 * 1024,
    )

    rel_path, safe_name = _convert_to_pdf_if_needed(rel_path, safe_name, contract.id)

    material = FinalizedMaterial.objects.create(
        contract=contract,
        file_path=rel_path,
        original_filename=safe_name,
        category=MaterialCategory.CASE_MATERIAL,
        archive_item_code=archive_item_code,
    )

    logger.info(
        "案件材料已同步到归档: %s → %s",
        original_filename,
        archive_item_code,
        extra={
            "contract_id": contract.id,
            "case_material_id": case_material.id,
            "material_id": material.id,
        },
    )

    return material


def _apply_initial_order_for_synced(synced: list[dict[str, Any]]) -> None:  # pragma: no cover
    """同步完成后，按排序规则为每个 archive_item_code 的材料设置初始 order。"""
    if not synced:
        return

    material_ids = [item["material_id"] for item in synced]
    materials_by_id = {m.pk: m for m in FinalizedMaterial.objects.filter(pk__in=material_ids)}

    code_to_materials: dict[str, list[FinalizedMaterial]] = {}
    for item in synced:
        code = item["archive_item_code"]
        material = materials_by_id.get(item["material_id"])
        if material:
            code_to_materials.setdefault(code, []).append(material)

    to_update: list[FinalizedMaterial] = []
    for code, materials in code_to_materials.items():
        keywords = ARCHIVE_SUBITEM_ORDER_RULES.get(code)
        if not keywords or len(materials) <= 1:
            continue

        def _sort_key(mat: FinalizedMaterial, _keywords: tuple[str, ...] = tuple(keywords)) -> tuple[int, int]:
            for i, keyword in enumerate(_keywords):
                if keyword in mat.original_filename:
                    return (0, i)
            return (1, 0)

        materials.sort(key=_sort_key)

        for i, mat in enumerate(materials):
            mat.order = i + 1
            to_update.append(mat)

        logger.info(
            "同步材料设置初始排序: code=%s, order=%s",
            code,
            [(m.original_filename, m.order) for m in materials],
        )

    if to_update:
        FinalizedMaterial.objects.bulk_update(to_update, ["order"])
