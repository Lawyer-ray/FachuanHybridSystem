"""归档材料下载 + 材料排序。"""

from __future__ import annotations

import logging
from io import BytesIO
from typing import Any

from apps.contracts.models import Contract
from apps.contracts.models.finalized_material import FinalizedMaterial, MaterialCategory

from ..category_mapping import get_archive_category
from ..constants import ARCHIVE_CHECKLIST, ARCHIVE_SUBITEM_ORDER_RULES, ChecklistItem
from .document_generator import generate_single_archive_document

logger = logging.getLogger("apps.contracts.archive")

#: 红票文件名尾标（与 ``invoice_file_service.VOIDED_NAME_MARKER`` 同一命名规则）
VOIDED_NAME_MARKER = "红字开具"


def _looks_voided(material: FinalizedMaterial) -> bool:
    """纯兜底：文件名带「红字开具」的归档材料不进卷宗。

    **不查 ``Invoice`` 表**：``FinalizedMaterial`` 只有 ``file_path``，反查不回发票记录，
    而这条规则的目的正是防住那条弱关联。判据只能是合同文件夹里的**命名事实**——
    这就是红票文件名必须带「红字开具」的第二重理由（见 ``display_filename``）。

    已进卷宗的历史脏数据不会被这里删掉（只挡新生成的下载/合并），清理由巡检脚本
    列清单后人工确认。
    """
    return VOIDED_NAME_MARKER in str(material.original_filename or "")


def download_archive_item(
    contract: Contract,
    archive_item_code: str,
) -> dict[str, Any]:
    """下载归档检查项对应的材料文件。

    模板类型项始终重新生成以确保与预览一致。
    非模板类型项直接返回已有文件。
    """
    checklist_item = _find_checklist_item(contract, archive_item_code)
    if checklist_item and checklist_item.get("template"):
        return _download_template_item(contract, archive_item_code, checklist_item)

    return _download_uploaded_item(contract, archive_item_code)


def _find_checklist_item(contract: Contract, archive_item_code: str) -> ChecklistItem | None:
    """查找检查清单中指定编号的项。"""
    archive_category = get_archive_category(contract.case_type)
    checklist_items = ARCHIVE_CHECKLIST.get(archive_category, [])
    for item in checklist_items:
        if item["code"] == archive_item_code:
            return item
    return None


def _download_template_item(
    contract: Contract,
    archive_item_code: str,
    checklist_item: ChecklistItem,
) -> dict[str, Any]:
    """下载模板类型的归档项 — 始终重新生成以确保与预览一致。"""
    gen_result = generate_single_archive_document(contract, archive_item_code)
    if gen_result.get("error"):
        return {"error": gen_result["error"]}

    content = gen_result.get("content")
    filename = gen_result.get("filename", "")
    if content:
        return {
            "content": content,
            "filename": filename,
            "content_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        }

    return {"error": "生成失败：无文件内容"}


def _download_uploaded_item(
    contract: Contract,
    archive_item_code: str,
) -> dict[str, Any]:
    """下载非模板类型的归档项（已上传的材料文件）。"""
    materials = list(
        FinalizedMaterial.objects.filter(
            contract=contract,
            archive_item_code=archive_item_code,
        ).order_by("order", "-uploaded_at")
    )
    # 闸 3：显式挂到「收费凭证」的红票也不能进卷宗（目录隔离是闸 1，这里是兜脏数据）
    materials = [m for m in materials if not _looks_voided(m)]

    if not materials:
        # B066-98：「授权委托证明材料」（nl_12/lt_20/cr_18）项名同时含「授权」与「委托」，
        # 必须先判「授权」并互斥，否则先命中「委托」分支永远取合同正本/补充协议。
        if _is_item_by_name(contract, archive_item_code, "授权"):
            materials = list(
                FinalizedMaterial.objects.filter(
                    contract=contract,
                    category=MaterialCategory.AUTHORIZATION_MATERIAL,
                ).order_by("order", "-uploaded_at")
            )
        elif _is_item_by_name(contract, archive_item_code, "委托"):
            materials = list(
                FinalizedMaterial.objects.filter(
                    contract=contract,
                    category__in=(MaterialCategory.CONTRACT_ORIGINAL, MaterialCategory.SUPPLEMENTARY_AGREEMENT),
                ).order_by("order", "-uploaded_at")
            )
        elif _is_item_by_name(contract, archive_item_code, "收费"):
            materials = list(
                FinalizedMaterial.objects.filter(
                    contract=contract,
                    category=MaterialCategory.INVOICE,
                ).order_by("order", "-uploaded_at")
            )
            # 闸 3：取「收费凭证」材料时过滤作废红票（文件名「红字开具」）
            materials = [m for m in materials if not _looks_voided(m)]

    materials = _apply_subitem_sort(materials, archive_item_code)

    if not materials:
        return {"error": "未找到对应的归档材料"}

    if len(materials) == 1:
        return _read_material_file(materials[0])

    return _merge_materials_to_pdf(materials, archive_item_code)


def _apply_subitem_sort(
    materials: list[FinalizedMaterial],
    archive_item_code: str,
) -> list[FinalizedMaterial]:
    """对有排序规则的清单项，按关键词顺序重排 order=0 的材料。"""
    keywords = ARCHIVE_SUBITEM_ORDER_RULES.get(archive_item_code)
    if not keywords or len(materials) <= 1:
        return materials

    if all(m.order > 0 for m in materials):
        return materials

    ordered_mats = [m for m in materials if m.order > 0]
    unordered_mats = [m for m in materials if m.order == 0]

    if not unordered_mats:
        return materials

    def _sort_key(mat: FinalizedMaterial) -> tuple[int, int]:
        for i, keyword in enumerate(keywords):
            if keyword in mat.original_filename:
                return (0, i)
        return (1, 0)

    unordered_mats.sort(key=_sort_key)
    return ordered_mats + unordered_mats


def _is_item_by_name(contract: Contract, archive_item_code: str, name_keyword: str) -> bool:
    """判断 archive_item_code 对应的检查项名称是否包含指定关键词。"""
    archive_category = get_archive_category(contract.case_type)
    checklist_items = ARCHIVE_CHECKLIST.get(archive_category, [])
    for item in checklist_items:
        if item["code"] == archive_item_code and name_keyword in item.get("name", ""):
            return True
    return False


def _read_material_file(material: FinalizedMaterial) -> dict[str, Any]:
    """读取单个材料文件的内容。"""
    from apps.core.exceptions import ValidationException
    from apps.core.services.storage_service import to_media_abs

    if not material.file_path:
        return {"error": f"文件路径缺失: {material.original_filename}"}

    try:
        file_path = to_media_abs(material.file_path)
    except ValidationException as e:
        return {"error": f"文件路径无效: {material.original_filename} ({e.message})"}

    if not file_path.exists():
        return {"error": f"文件不存在: {material.original_filename}"}

    content = file_path.read_bytes()
    suffix = file_path.suffix.lower()
    if suffix == ".pdf":
        content_type = "application/pdf"
    elif suffix == ".docx":
        content_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    else:
        content_type = "application/octet-stream"

    return {
        "content": content,
        "filename": material.original_filename,
        "content_type": content_type,
    }


def _merge_materials_to_pdf(
    materials: list[FinalizedMaterial],
    archive_item_code: str,
) -> dict[str, Any]:  # pragma: no cover
    """将多个材料文件合并为一个 PDF。"""
    import pymupdf as fitz  # PyMuPDF

    from apps.core.exceptions import ValidationException
    from apps.core.services.storage_service import to_media_abs

    merged_doc = fitz.open()
    filenames: list[str] = []

    try:
        from apps.contracts.adapters.documents_pdf_adapter import to_temp_pdf

        for material in materials:
            if not material.file_path:
                logger.warning("合并时文件路径缺失: %s", material.original_filename)
                continue

            try:
                file_path = to_media_abs(material.file_path)
            except ValidationException as e:
                logger.warning("合并时文件路径无效: %s (%s)", material.original_filename, e.message)
                continue

            if not file_path.exists():
                logger.warning("合并时文件不存在: %s", material.original_filename)
                continue

            pdf_path, is_temp = to_temp_pdf(file_path)
            if pdf_path is None:
                logger.warning("不支持的文件类型或转换失败: %s", material.original_filename)
                continue

            try:
                src_doc = fitz.open(str(pdf_path))
                merged_doc.insert_pdf(src_doc)
                src_doc.close()
                filenames.append(material.original_filename)
            except Exception as e:
                logger.warning("合并PDF失败: %s, error: %s", material.original_filename, e)
            finally:
                if is_temp:
                    try:
                        pdf_path.unlink(missing_ok=True)
                    except OSError:
                        logger.debug("清理合并用临时PDF失败（已忽略）: path=%s", pdf_path, exc_info=True)

        if len(merged_doc) == 0:
            return {"error": "没有可合并的文件"}

        buffer = BytesIO()
        merged_doc.save(buffer)
        content = buffer.getvalue()

        from ..category_mapping import get_archive_category
        from ..constants import ARCHIVE_CHECKLIST

        item_name = archive_item_code
        archive_category = get_archive_category(materials[0].contract.case_type)
        for item in ARCHIVE_CHECKLIST.get(archive_category, []):
            if item["code"] == archive_item_code:
                item_name = item["name"]
                break

        filename = f"{item_name}_合并.pdf"

        return {
            "content": content,
            "filename": filename,
            "content_type": "application/pdf",
        }
    finally:
        merged_doc.close()
