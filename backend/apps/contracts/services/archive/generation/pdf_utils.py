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


def is_a4_size(width: float, height: float) -> bool:
    """这一页是不是 A4（含横竖两个朝向）。纯函数，报告与合并两条路共用同一判据。"""
    return (abs(width - A4_W) < TOLERANCE and abs(height - A4_H) < TOLERANCE) or (
        abs(width - A4_H) < TOLERANCE and abs(height - A4_W) < TOLERANCE
    )


def _is_a4(page: Any) -> bool:
    """判断 PDF 页面是否为 A4 尺寸（含横竖旋转）。"""
    return is_a4_size(page.rect.width, page.rect.height)


# docx 的页面设置命名空间（`sectPr/pgSz` 里的宽高是 **twips**：1 twip = 1/20 pt）
_DOCX_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def docx_page_sizes(path: Path) -> list[tuple[float, float]] | None:
    """读 docx 的页面尺寸（pt）：`word/document.xml` 里每个 `sectPr/pgSz` 一组。

    ## 为什么不转成 PDF 再量

    体检要在**生成之前**就能回答「哪份不是 A4」，而 LibreOffice 转换一份要一两秒；
    清单每次刷新都转一遍是不可接受的。docx 的纸张尺寸本来就直接写在 XML 里（twips），
    解压 + 解析一个文件是毫秒级。实测这条与我们自己的转换结果一致：
    `传统起诉状…docx` 的 `pgSz = 12240×15840`（= Letter），LibreOffice 转出来正是 612×792。

    读不出来（损坏 / 非 docx / 没有 `pgSz`）返回 None，调用方记为「没体检成」而不是「非 A4」。
    """
    import zipfile
    from xml.etree.ElementTree import ParseError

    from defusedxml import DefusedXmlException

    # defusedxml 防御 XML 实体扩展：材料 docx 可能来自对方律师 / 客户，不是我们自己生成的
    # （同 `external_template/fingerprint_service` 的口径）。bandit B314 也会盯这一条。
    from defusedxml.ElementTree import fromstring as safe_fromstring

    try:
        with zipfile.ZipFile(path) as zf:
            xml = zf.read("word/document.xml")
        tree = safe_fromstring(xml)
    # 读不出来的具体形态就这么几种：不是 zip / 缺 document.xml（`BadZipFile`、`KeyError`）、
    # XML 坏了（`ParseError`）或有实体/DTD 攻击（`DefusedXmlException`）、
    # 文件被占用或半截写入（`OSError`）。
    # 写宽了会把「代码写错了」也记成「这份材料没体检成」，A4 异形件就从体检里溜走。
    except (zipfile.BadZipFile, KeyError, ParseError, DefusedXmlException, OSError):
        logger.info("A4 体检：读完 docx 页面设置失败 %s", path.name)
        return None

    sizes: list[tuple[float, float]] = []
    for sect in tree.iter(f"{_DOCX_NS}sectPr"):
        pg_sz = sect.find(f"{_DOCX_NS}pgSz")
        if pg_sz is None:
            continue
        raw_w = pg_sz.get(f"{_DOCX_NS}w")
        raw_h = pg_sz.get(f"{_DOCX_NS}h")
        if not raw_w or not raw_h:
            continue
        sizes.append((float(raw_w) / 20.0, float(raw_h) / 20.0))
    return sizes or None


def scan_materials_a4(contract: Contract) -> dict[str, Any]:  # pragma: no cover
    """归档材料的 **A4 体检**（只读）：哪几份不是 A4、各有几页。

    ## 为什么要这个

    自动转 A4 是在**合并卷宗**时做的，那时代码已经知道转了几页，但律师看不见
    「是哪几份材料」。而「哪份不是 A4」这件事在**生成之前**就该有人知道：
    上传完一份 Letter 扫描件、或同步进来一份按 Letter 排版的 Word，清单上当场就该有小签，
    而不是等生成完才在一个数字里猜。

    ## 两类材料、两套判据（都不改文件）

    | 类型 | 判据 | 代价 |
    |:--|:--|:--|
    | PDF | 逐页 `page.rect`（`is_a4_size`，含横竖） | 打开文件数页，实测 8 份 ≈ 17ms |
    | DOCX | `word/document.xml` 的 `sectPr/pgSz`（twips → pt） | 解压 + 解析 XML，毫秒级，**不调 LibreOffice** |

    DOCX 的 `pages` / `non_a4_pages` 恒为 0：不渲染就数不出页数，界面对它只说「页面设置不是 A4」。

    读不动/加密/损坏 → 记进 `unreadable`，不当成「非 A4」，也不抛错——
    一份坏文件不该让整个清单的体检失败。
    """
    import pymupdf as fitz

    materials = list(
        FinalizedMaterial.objects.filter(contract=contract).exclude(original_filename="").order_by("order", "id")
    )

    checked = 0
    unreadable = 0
    total_pages = 0
    non_a4_pages = 0
    non_a4: list[dict[str, Any]] = []

    for material in materials:
        name = material.original_filename or ""
        lower = name.lower()
        if not (lower.endswith(".pdf") or lower.endswith(".docx")):
            continue

        if not material.file_path:
            unreadable += 1
            continue
        try:
            file_path = to_media_abs(material.file_path)
        except ValidationException:
            unreadable += 1
            continue
        if not file_path.exists():
            unreadable += 1
            continue

        if lower.endswith(".docx"):
            sizes = docx_page_sizes(file_path)
            if sizes is None:
                unreadable += 1
                continue
            checked += 1
            bad = [s for s in sizes if not is_a4_size(*s)]
            if bad:
                non_a4.append(
                    {
                        "material_id": material.id,
                        "filename": name,
                        "kind": "docx",
                        "pages": 0,
                        "non_a4_pages": 0,
                        "sizes": sorted({f"{round(w)}×{round(h)}" for w, h in bad}),
                    }
                )
            continue

        try:
            doc = fitz.open(str(file_path))
        except (RuntimeError, OSError, ValueError):
            # PyMuPDF 对损坏/加密/非 PDF 一律抛 RuntimeError（FileDataError 族）；
            # 路径不存在或权限是 OSError；扩展名与内容不符偶发 ValueError。
            # 不能写 `except Exception`：静态闸门 forbid-new-broad-except 是棘轮式的。
            logger.warning("A4 体检：无法打开 %s", name)
            unreadable += 1
            continue

        try:
            # 用 `doc.pages()` 而不是 `for page in doc`：前者在 PyMuPDF 的 type stub 里有定义，
            # 后者运行期能跑（Document 实现了 __iter__），但 stub 没写，mypy 报 attr-defined。
            bad_pages = [page for page in doc.pages() if not is_a4_size(page.rect.width, page.rect.height)]
            checked += 1
            total_pages += doc.page_count
            if bad_pages:
                non_a4_pages += len(bad_pages)
                non_a4.append(
                    {
                        "material_id": material.id,
                        "filename": name,
                        "kind": "pdf",
                        "pages": doc.page_count,
                        "non_a4_pages": len(bad_pages),
                        "sizes": sorted({f"{round(p.rect.width)}×{round(p.rect.height)}" for p in bad_pages}),
                    }
                )
        finally:
            doc.close()

    logger.info(
        "A4 体检完成: contract_id=%s checked=%d non_a4=%d pages=%d",
        contract.id,
        checked,
        len(non_a4),
        non_a4_pages,
    )

    return {
        "checked": checked,
        "unreadable": unreadable,
        "total_pages": total_pages,
        "non_a4_pages": non_a4_pages,
        "non_a4": non_a4,
    }


def to_a4_document(doc: Any) -> tuple[Any, int]:
    """把合并文档里**非 A4 的页**按比例缩进一张 A4 画布，返回 `(文档, 被转换页数)`。

    ## 为什么在**合并**这一步做，而不是只留「A4 缩放」按钮

    归档的硬要求是「整卷 A4」：法院要 A4，打印装订要 A4，混进 Letter / A5 / 截图页的卷宗
    在纸上一眼就能看出来。原来的 `scale_pages_to_a4()` 是个**手动动作**（还得先有人发现），
    而真正要紧的是「生成卷宗时不可能忘」——所以合并前自动过一遍。

    ## 语义（都是刻意选的）

    - **只缩放、不裁切**：`scale = min(目标宽/页宽, 目标高/页高)` 等比缩到能放下，
      四周留白居中。宁可留白，也不能把当事人的签字、骑缝章裁掉。
    - **保持朝向**：横向页（宽 > 高）落进 A4 横向画布，纵向页落进纵向画布——
      把横向的表格硬压成纵向 A4，字会小到看不清。
    - **A4 页原样搬过去**（`insert_pdf` 单页复制），不经过重绘：矢量、字体、书签不动。
    - **全 A4 时返回原 doc（不复制）**，页数 0：绝大多数卷宗走这条路，别为它多开一份文档。

    ⚠️ doc 的所有权仍归调用方：本函数**不关**传入的 doc；返回的若不是同一个对象，
    调用方负责关掉旧的（见 `_compile_final_archive_pdf` / `compile_case_materials_pdf`）。
    """
    import pymupdf as fitz

    if all(_is_a4(page) for page in doc):
        return doc, 0

    out_doc = fitz.open()
    scaled = 0
    for page in doc:
        if _is_a4(page):
            out_doc.insert_pdf(doc, from_page=page.number, to_page=page.number)
            continue

        page_w, page_h = page.rect.width, page.rect.height
        target_w, target_h = (A4_H, A4_W) if page_w > page_h else (A4_W, A4_H)
        scale = min(target_w / page_w, target_h / page_h)
        new_page = out_doc.new_page(width=target_w, height=target_h)
        x0 = (target_w - page_w * scale) / 2
        y0 = (target_h - page_h * scale) / 2
        new_page.show_pdf_page(fitz.Rect(x0, y0, x0 + page_w * scale, y0 + page_h * scale), doc, page.number)
        scaled += 1

    return out_doc, scaled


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
            # 不把异常原文回传给前端（CodeQL py/stack-trace-exposure）：详细原因只落服务端日志
            logger.warning("PDF 缩放路径无效: %s (%s)", material.original_filename, e.message)
            errors.append(f"{material.original_filename}: 文件路径无效")
            continue

        if not file_path.exists():
            errors.append(f"{material.original_filename}: 文件不存在")
            continue

        try:
            src_doc = fitz.open(str(file_path))
        except Exception:
            # 底层异常可能带内部路径/栈信息，只记服务端日志；返回给前端的是可展示的固定文案
            logger.exception("无法打开PDF: %s", material.original_filename)
            errors.append(f"{material.original_filename}: 无法打开PDF")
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

        except Exception:
            errors.append(f"{material.original_filename}: 缩放失败")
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

        # 先统一成 A4 再打页码：页码画在最终画布上，否则缩放会把页码一起缩掉/挪位
        a4_doc, a4_pages = to_a4_document(merged_doc)
        if a4_doc is not merged_doc:
            merged_doc.close()
            merged_doc = a4_doc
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
            # 自动转成 A4 的页数（0 = 本来就是全 A4，最常见的路径）
            "a4_pages": a4_pages,
        }

    except Exception as e:
        logger.exception("合并案卷材料PDF失败")
        return {"written": False, "skipped": False, "page_count": 0, "error": str(e)}
    finally:
        merged_doc.close()
