"""PDF 工具：A4 缩放、页码、PDF 合并。"""

from __future__ import annotations

import contextlib
import logging
from io import BytesIO
from pathlib import Path
from typing import Any

from apps.contracts.models import Contract
from apps.contracts.models.finalized_material import FinalizedMaterial
from apps.core.exceptions import ValidationException
from apps.core.services.storage_service import delete_media_file, normalize_to_media_rel, to_media_abs

from ..category_mapping import get_archive_category
from ..constants import ARCHIVE_CHECKLIST, ARCHIVE_SKIP_CODES, ARCHIVE_SKIP_TEMPLATES

logger = logging.getLogger("apps.contracts.archive")

A4_W, A4_H = 595.0, 842.0
TOLERANCE = 1.0


def _replace_material_file(material: FinalizedMaterial, new_content: bytes) -> None:
    """以「先存新文件、再删旧文件」的方式替换材料文件。

    避免就地覆盖用户原件导致不可逆丢失；新文件写入成功后才删除旧文件，
    并将 FinalizedMaterial.file_path 回写为新路径。
    """
    from django.core.files.base import ContentFile
    from django.core.files.storage import default_storage

    old_path = material.file_path
    old_rel = normalize_to_media_rel(old_path)
    new_rel = default_storage.save(old_rel, ContentFile(new_content))
    if new_rel != old_rel:
        delete_media_file(old_path)
    material.file_path = new_rel
    material.save(update_fields=["file_path"])


def _is_a4(page: Any) -> bool:
    """判断 PDF 页面是否为 A4 尺寸（含横竖旋转）。"""
    w, h = page.rect.width, page.rect.height
    return (  # type: ignore[no-any-return]
        (abs(w - A4_W) < TOLERANCE and abs(h - A4_H) < TOLERANCE)
        or (abs(w - A4_H) < TOLERANCE and abs(h - A4_W) < TOLERANCE)
    )


def scale_pages_to_a4(contract: Contract) -> dict[str, Any]:  # pragma: no cover
    """将合同所有已上传的归档 PDF 材料按 A4 尺寸缩放。"""
    import pymupdf as fitz

    pdf_materials = list(
        FinalizedMaterial.objects.filter(
            contract=contract,
            original_filename__iendswith=".pdf",
        ).order_by("order", "-uploaded_at")
    )

    if not pdf_materials:
        return {"success": True, "scaled_count": 0, "skipped_count": 0, "errors": []}

    scaled_count = 0
    skipped_count = 0
    errors: list[str] = []

    for material in pdf_materials:
        if not material.file_path:
            errors.append(f"{material.original_filename}: 文件路径缺失")
            continue

        try:
            file_path = to_media_abs(material.file_path)
        except ValidationException as e:
            errors.append(f"{material.original_filename}: 文件路径无效 - {e.message}")
            continue

        if not file_path.exists():
            errors.append(f"{material.original_filename}: 文件不存在")
            continue

        try:
            src_doc = fitz.open(str(file_path))
        except Exception as e:
            errors.append(f"{material.original_filename}: 无法打开PDF - {e}")
            continue

        try:
            # 检查是否有非 A4 页面，无需缩放则跳过
            if all(_is_a4(page) for page in src_doc.pages()):
                skipped_count += 1
                continue

            out_doc = fitz.open()

            for page in src_doc.pages():
                page_w, page_h = page.rect.width, page.rect.height

                if _is_a4(page):
                    out_doc.insert_pdf(src_doc, from_page=page.number, to_page=page.number)
                else:
                    if page_w > page_h:
                        target_w, target_h = A4_H, A4_W
                    else:
                        target_w, target_h = A4_W, A4_H

                    scale = min(target_w / page_w, target_h / page_h)
                    new_page = out_doc.new_page(width=target_w, height=target_h)

                    x0 = (target_w - page_w * scale) / 2
                    y0 = (target_h - page_h * scale) / 2
                    target_rect = fitz.Rect(x0, y0, x0 + page_w * scale, y0 + page_h * scale)

                    new_page.show_pdf_page(target_rect, src_doc, page.number)

            buffer = BytesIO()
            out_doc.save(buffer, deflate=True)
            out_doc.close()

            # 写新文件后替换旧文件，避免就地覆盖用户原件不可逆
            _replace_material_file(material, buffer.getvalue())
            scaled_count += 1

            logger.info(
                "PDF页面缩放为A4: %s",
                material.original_filename,
                extra={"contract_id": contract.id, "material_id": material.id},
            )

        except Exception as e:
            errors.append(f"{material.original_filename}: 缩放失败 - {e}")
            logger.exception("PDF缩放A4失败: %s", material.original_filename)
        finally:
            src_doc.close()

    logger.info(
        "A4裁切完成: contract_id=%s, scaled=%d, skipped=%d, errors=%d",
        contract.id,
        scaled_count,
        skipped_count,
        len(errors),
    )

    return {
        "success": True,
        "scaled_count": scaled_count,
        "skipped_count": skipped_count,
        "errors": errors,
    }


def add_page_numbers(doc: Any, start_page: int = 1) -> None:  # pragma: no cover
    """为PDF文档的每一页添加页码（居中底部，带白色背景）。

    支持旋转页面（rotation=90/180/270），使用 derotation_matrix 进行坐标转换。
    参考: https://github.com/pymupdf/PyMuPDF/discussions/3366
    """
    import pymupdf as fitz

    fontsize = 9
    margin = 4  # 白色背景边距(px)

    for i, page in enumerate(doc):
        page_num = start_page + i
        rect = page.rect
        text = str(page_num)
        rotation = page.rotation

        # 计算文本宽度以正确居中
        text_width = fitz.get_text_length(text, fontname="helv", fontsize=fontsize)

        # 可见坐标系中的页码位置（底部居中）
        x_center = rect.width / 2
        y_baseline = rect.height - 20  # 基线距底部20px

        # 白色背景矩形（可见坐标系）
        bg_rect = fitz.Rect(
            x_center - text_width / 2 - margin,
            y_baseline - fontsize - margin,
            x_center + text_width / 2 + margin,
            y_baseline + margin,
        )

        if rotation == 0:
            # 无旋转：直接操作
            page.draw_rect(bg_rect, color=(1, 1, 1), fill=(1, 1, 1), width=0, overlay=True)
            point = fitz.Point(x_center - text_width / 2, y_baseline)
            page.insert_text(
                point,
                text,
                fontname="helv",
                fontsize=fontsize,
                color=(0, 0, 0),
                overlay=True,
            )
        else:
            # 有旋转：使用 derotation_matrix 转换坐标
            # PyMuPDF 官方推荐方案: point * page.derotation_matrix + rotate=rotation
            derot = page.derotation_matrix

            # 转换背景矩形四角到未旋转坐标系，取轴对齐外接矩形
            corners = [
                fitz.Point(bg_rect.x0, bg_rect.y0) * derot,
                fitz.Point(bg_rect.x1, bg_rect.y0) * derot,
                fitz.Point(bg_rect.x0, bg_rect.y1) * derot,
                fitz.Point(bg_rect.x1, bg_rect.y1) * derot,
            ]
            bg_rect_unrotated = fitz.Rect(
                min(p.x for p in corners),
                min(p.y for p in corners),
                max(p.x for p in corners),
                max(p.y for p in corners),
            )
            page.draw_rect(
                bg_rect_unrotated,
                color=(1, 1, 1),
                fill=(1, 1, 1),
                width=0,
                overlay=True,
            )

            # 转换文本插入点并旋转文本以匹配页面旋转
            text_point = fitz.Point(x_center - text_width / 2, y_baseline) * derot
            page.insert_text(
                text_point,
                text,
                fontname="helv",
                fontsize=fontsize,
                color=(0, 0, 0),
                rotate=rotation,
                overlay=True,
            )


def merge_materials_to_single_pdf(materials: list[FinalizedMaterial]) -> dict[str, Any]:  # pragma: no cover
    """将多个材料文件合并为一个 PDF（通用工具方法）。"""
    import pymupdf as fitz

    merged_doc = fitz.open()

    try:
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

            suffix = file_path.suffix.lower()

            if suffix == ".pdf":
                try:
                    src_doc = fitz.open(str(file_path))
                    merged_doc.insert_pdf(src_doc)
                    src_doc.close()
                except Exception as e:
                    logger.warning("合并PDF失败: %s, error: %s", material.original_filename, e)
            elif suffix == ".docx":
                try:
                    from apps.contracts.adapters.documents_pdf_adapter import to_pdf

                    pdf_result = to_pdf(str(file_path))
                    if pdf_result and Path(pdf_result).exists():
                        src_doc = fitz.open(pdf_result)
                        merged_doc.insert_pdf(src_doc)
                        src_doc.close()
                        try:
                            Path(pdf_result).unlink()
                        except OSError:
                            logger.debug("清理 DOCX 转换临时PDF失败（已忽略）: path=%s", pdf_result, exc_info=True)
                    else:
                        logger.warning("DOCX转PDF失败: %s", material.original_filename)
                except (OSError, ValueError) as e:
                    logger.warning("DOCX转PDF失败: %s, error: %s", material.original_filename, e)
            else:
                logger.warning("不支持的文件类型: %s (%s)", suffix, material.original_filename)

        if len(merged_doc) == 0:
            return {"success": False, "error": "没有可合并的文件"}

        buffer = BytesIO()
        merged_doc.save(buffer)
        content = buffer.getvalue()

        return {"success": True, "content": content}
    finally:
        merged_doc.close()


def compile_case_materials_pdf(
    contract: Contract,
    archive_dir: Path,
) -> dict[str, Any]:  # pragma: no cover
    """将归档检查清单中非1-3号的已上传材料合并为"4-案卷材料.pdf"。

    archive_dir 为本地组装（staging）目录：产物先在本地组装完成，
    由 folder_builder 统一经 save_file_to_bound_folder 写入绑定目录。

    Returns:
        {"written": bool, "page_count": int, "skipped": bool, "error": str|None,
         "missing": [{"filename": str, "reason": str}], "material_count": int}

    `missing` 是**真实存在但没能并进去**的材料（文件丢失 / 路径越界 / 类型不支持 / 合并报错）。
    它不能只写日志：案卷材料是最终入卷的正本，少 18 份却回 `success: true` 等于让人
    拿着一份两页的「案卷材料」去归档（2026-12-02 项目 10 实况）。
    """
    import pymupdf as fitz

    from apps.contracts.services.archive import ArchiveChecklistService

    checklist_service = ArchiveChecklistService()
    checklist = checklist_service.get_checklist_with_status(contract)
    checklist_items = checklist.get("items", [])

    materials_to_merge: list[FinalizedMaterial] = []
    missing: list[dict[str, str]] = []
    seen_ids: set[int] = set()

    for item in checklist_items:
        code = item.get("code", "")
        template = item.get("template")

        if code in ARCHIVE_SKIP_CODES or template in ARCHIVE_SKIP_TEMPLATES:
            continue

        material_ids = item.get("material_ids", [])
        if not material_ids:
            continue

        id_to_material: dict[int, FinalizedMaterial] = {
            m.id: m for m in FinalizedMaterial.objects.filter(id__in=material_ids)
        }
        for mid in material_ids:
            m = id_to_material.get(mid)
            if m and m.id not in seen_ids:
                seen_ids.add(m.id)
                materials_to_merge.append(m)

    if not materials_to_merge:
        return {"written": False, "skipped": True, "page_count": 0, "error": None}

    merged_doc = fitz.open()

    try:
        from apps.contracts.adapters.documents_pdf_adapter import to_temp_pdf

        for material in materials_to_merge:
            if not material.file_path:
                logger.warning("案卷材料文件路径缺失: %s", material.original_filename)
                missing.append({"filename": material.original_filename, "reason": "文件路径缺失"})
                continue

            try:
                file_path = to_media_abs(material.file_path)
            except ValidationException as e:
                logger.warning("案卷材料文件路径无效: %s (%s)", material.original_filename, e.message)
                missing.append({"filename": material.original_filename, "reason": "文件路径无效"})
                continue

            if not file_path.exists():
                logger.warning("案卷材料文件不存在: %s", material.original_filename)
                missing.append({"filename": material.original_filename, "reason": "文件不存在"})
                continue

            pdf_path, is_temp = to_temp_pdf(file_path)
            if pdf_path is None:
                logger.warning("不支持的文件类型或转换失败: %s", material.original_filename)
                missing.append({"filename": material.original_filename, "reason": "类型不支持或转换失败"})
                continue

            try:
                src_doc = fitz.open(str(pdf_path))
                merged_doc.insert_pdf(src_doc)
                src_doc.close()
            except Exception as e:
                logger.warning("合并PDF失败: %s, error: %s", material.original_filename, e)
                missing.append({"filename": material.original_filename, "reason": f"合并失败：{e}"})
            finally:
                if is_temp:
                    try:
                        pdf_path.unlink(missing_ok=True)
                    except OSError:
                        logger.debug("清理合并用临时PDF失败（已忽略）: path=%s", pdf_path, exc_info=True)

        if len(merged_doc) == 0:
            return {
                "written": False,
                "skipped": True,
                "page_count": 0,
                "error": "没有可合并的文件",
                "missing": missing,
                "material_count": len(materials_to_merge),
            }

        add_page_numbers(merged_doc)

        from django.utils import timezone

        contract_name = contract.name or "未命名合同"
        today_str = timezone.localdate().strftime("%Y%m%d")
        dest_pdf = archive_dir / f"4-案卷材料（{contract_name}）_{today_str}.pdf"
        merged_doc.save(str(dest_pdf))
        page_count = len(merged_doc)

        logger.info(
            "案卷材料PDF生成完成: %d 页, %d 份材料",
            page_count,
            len(materials_to_merge),
            extra={"contract_id": contract.id, "dest": str(dest_pdf)},
        )

        return {
            "written": True,
            "page_count": page_count,
            "skipped": False,
            "error": None,
            "missing": missing,
            "material_count": len(materials_to_merge),
        }

    except Exception as e:
        logger.exception("合并案卷材料PDF失败")
        return {"written": False, "skipped": False, "page_count": 0, "error": str(e)}
    finally:
        merged_doc.close()
