"""归档材料管理 API 端点"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest, HttpResponse
from ninja import Router

from apps.contracts.schemas.archive_schemas import (
    ArchiveA4ReportOut,
    ArchiveProductsOut,
    CaseMaterialMatchMapOut,
    ChecklistItemOut,
    ChecklistOut,
    ClearAllOut,
    ConfirmArchiveOut,
    DetectSupervisionCardOut,
    ExportRulesCodeOut,
    GenerateArchiveFolderOut,
    GenerateSingleDocOut,
    GenerateWorkLogOut,
    LearnRulesOut,
    MoveIn,
    ReorderIn,
    ScaleToA4Out,
    SuccessOut,
    SyncCaseMaterialsOut,
    ToggleCompactOut,
    UploadArchiveItemOut,
)
from apps.contracts.services.archive.checklist.checklist_query import get_checklist_with_status

logger = logging.getLogger("apps.contracts.api")
router = Router()


async def _ensure_contract_access(request: HttpRequest, contract_id: int) -> Any | None:
    """取合同并校验当前用户的访问权（安全审计 A-03）。

    与 contract_api 的 aensure_access 同口径：无权限抛 PermissionDenied；
    合同不存在返回 None（调用方按 404 处理）。
    """
    from apps.contracts.services.archive.archive_query_service import get_contract_or_none
    from apps.core.dto.request_context import extract_request_context

    contract = await sync_to_async(get_contract_or_none)(contract_id)
    if not contract:
        return None

    from apps.contracts.services.contract.wiring import get_contract_domain_service

    ctx = await sync_to_async(extract_request_context)(request)
    policy = get_contract_domain_service().access_policy
    await policy.aensure_access_ctx(contract_id=contract_id, ctx=ctx, contract=contract)
    return contract


async def _ensure_write_not_multi_lane(request: HttpRequest, endpoint: str) -> None:
    """R2-11 / 073-be-contracts-2：归档写端点统一过「多栏并答拒写」闸门（409）。"""
    from apps.agent.services.approval.write_guard import ensure_request_not_multi_lane

    await ensure_request_not_multi_lane(request, endpoint=endpoint)


# ── Endpoints ──


@router.post("/archive/learn-rules", response=LearnRulesOut)
async def learn_archive_rules(request: HttpRequest) -> Any:  # pragma: no cover
    """从已归档材料中学习分类规则（全局操作，仅管理员）"""
    from apps.contracts.services.archive.wiring import build_archive_learning_service
    from apps.core.security.admin_access import ensure_admin_request

    ensure_admin_request(request, message="仅管理员可执行归档规则学习", code="PERMISSION_DENIED")

    service = build_archive_learning_service()
    result = await sync_to_async(service.learn_from_archived_materials_safe)()
    return LearnRulesOut(
        success=result["success"],
        learned=result.get("learned", 0),
        updated=result.get("updated", 0),
        skipped=result.get("skipped", 0),
        message=result["message"],
    )


@router.post("/archive/export-rules-code", response=ExportRulesCodeOut)
async def export_archive_rules_code(request: HttpRequest) -> Any:  # pragma: no cover
    """把学到的分类规则导出成数据文件（`_learned_rules.json`），供提交后共享。

    与 admin 的 `export-to-code` 同一个服务；同样是**全局 + 仅管理员**（写出的是仓内文件）。
    """
    from apps.contracts.services.archive.wiring import build_archive_learning_service
    from apps.core.security.admin_access import ensure_admin_request

    ensure_admin_request(request, message="仅管理员可导出归档分类规则", code="PERMISSION_DENIED")

    service = build_archive_learning_service()
    result = await sync_to_async(service.export_rules_to_code)()
    return ExportRulesCodeOut(
        success=True,
        message=f"导出完成：{result.get('rule_count', 0)} 条规则，{result.get('category_count', 0)} 个分类",
        rule_count=result.get("rule_count", 0),
        category_count=result.get("category_count", 0),
        path=str(result.get("path") or "") or None,
    )


@router.get("/{contract_id}/archive/download-item/{archive_item_code}")
async def download_archive_item(
    request: HttpRequest, contract_id: int, archive_item_code: str
) -> Any:  # pragma: no cover
    """下载归档检查项材料（多文件自动合并为 PDF）"""
    from apps.agent.services.approval.write_guard import ensure_request_not_multi_lane

    # 模板项会生成文书并写库写盘（写动作藏在 GET），多栏并答时必须同样拒绝
    await ensure_request_not_multi_lane(request, endpoint="contracts.archive.download_item")

    contract = await _ensure_contract_access(request, contract_id)
    if not contract:
        return HttpResponse(status=404)

    from apps.contracts.services.archive.wiring import build_archive_generation_service

    gen_service = build_archive_generation_service()
    result = await sync_to_async(gen_service.download_archive_item)(contract, archive_item_code)

    if result.get("error"):
        return HttpResponse(status=404)

    import urllib.parse

    response = HttpResponse(result["content"], content_type=result["content_type"])
    encoded_filename = urllib.parse.quote(result["filename"].encode("utf-8"))
    disposition = "inline" if request.GET.get("preview") == "1" else "attachment"
    response["Content-Disposition"] = f"{disposition}; filename*=UTF-8''{encoded_filename}"
    return response


@router.get("/{contract_id}/archive/checklist", response=ChecklistOut)
async def get_archive_checklist(request: HttpRequest, contract_id: int) -> Any:  # pragma: no cover
    """获取合同的归档检查清单及各项完成状态"""
    contract = await _ensure_contract_access(request, contract_id)
    if not contract:
        return HttpResponse(status=404)

    result = await sync_to_async(get_checklist_with_status)(contract)
    result["archive_category_label"] = str(result["archive_category_label"])
    return ChecklistOut(**result)


@router.post("/{contract_id}/archive/generate-folder", response=GenerateArchiveFolderOut)
async def generate_archive_folder(request: HttpRequest, contract_id: int) -> Any:  # pragma: no cover
    """生成归档文件夹：模板文书 + 合并 PDF"""
    from apps.agent.services.approval.write_guard import ensure_request_not_multi_lane

    # 入口 C 兜底：多栏并答时 agent 不得整批重建绑定目录（会盖掉其它栏正在改的文件）
    await ensure_request_not_multi_lane(request, endpoint="contracts.archive.generate_folder")

    contract = await _ensure_contract_access(request, contract_id)
    if not contract:
        return HttpResponse(status=404)

    from apps.contracts.services.archive.archive_query_service import get_folder_binding_or_none
    from apps.contracts.services.archive.wiring import build_archive_generation_service

    binding = await sync_to_async(get_folder_binding_or_none)(contract)
    if not binding or not binding.folder_path:
        return GenerateArchiveFolderOut(
            success=False,
            errors=["请先在「文档与提醒」中绑定文件夹"],
        )

    gen_service = build_archive_generation_service()
    result = await sync_to_async(gen_service.generate_archive_folder)(contract)

    if not result["success"]:
        return GenerateArchiveFolderOut(
            success=False,
            errors=[result.get("error", "未知错误")],
        )

    return GenerateArchiveFolderOut(
        success=True,
        generated_docs=result.get("generated_docs", []),
        archive_dir=result.get("archive_dir", ""),
        errors=result.get("errors", []),
        # 「生成了但不完整」必须原样往上传（案卷材料缺文件时卷宗是残的），
        # 这一行漏了就等于把警告丢在了服务层
        warnings=result.get("warnings", []),
        a4_normalized_pages=int(result.get("a4_normalized_pages") or 0),
    )


@router.get("/{contract_id}/archive/products", response=ArchiveProductsOut)
async def get_archive_products(request: HttpRequest, contract_id: int) -> Any:  # pragma: no cover
    """归档文件夹里**已经生成**的产物（只读盘，不生成）。

    为什么不能只看 `generate-folder` 的回包：回包只活在这一次请求里，前端把它放组件状态，
    刷新/重开工作台就只剩「还没有生成归档文件夹」——而盘上的 `5-Final案卷材料…pdf` 明明在。
    工作台打开时必须能自己读到「上次生成了什么、最新那份多少页」，否则想核对完整卷宗
    就得先跑一次几十秒的生成（还会覆盖绑定目录里的同名产物）。
    """
    contract = await _ensure_contract_access(request, contract_id)
    if not contract:
        return HttpResponse(status=404)

    from apps.contracts.services.archive.wiring import build_archive_generation_service

    gen_service = build_archive_generation_service()
    result = await sync_to_async(gen_service.list_archive_products)(contract)
    return ArchiveProductsOut(**result)


@router.get("/{contract_id}/archive/a4-report", response=ArchiveA4ReportOut)
async def get_archive_a4_report(request: HttpRequest, contract_id: int) -> Any:  # pragma: no cover
    """归档材料的 A4 体检：哪几份 PDF 里混着非 A4 页。

    **只读**（打开数页面尺寸，不改文件、不写库）。生成卷宗时这些页会被自动缩进 A4 画布；
    这个端点存在的意义是「让律师在生成之前就看见」——上传/同步进来一份 Letter 扫描件，
    清单上当场就该有小签，而不是等生成完才在一个数字里猜。
    """
    contract = await _ensure_contract_access(request, contract_id)
    if not contract:
        return HttpResponse(status=404)

    from apps.contracts.services.archive.generation.pdf_utils import scan_materials_a4

    result = await sync_to_async(scan_materials_a4)(contract)
    return ArchiveA4ReportOut(**result)


@router.get("/{contract_id}/archive/final-pdf")
async def download_final_archive_pdf(request: HttpRequest, contract_id: int) -> Any:  # pragma: no cover
    """打开/下载归档文件夹里最新的「5-Final案卷材料」整卷 PDF。

    `?preview=1` 走 inline（新建标签页里直接看整卷），否则 attachment（落盘）。
    与 `download-item` 同一口径：前端不能直接 open，要先经 `withDownloadTicket()` 换票据。

    定位沿用 OA 提交那一条链路的 `resolve_latest_final_archive_file()`：
    本地读盘、云存储先取回本地，所以「界面看到的」与「提交到 OA 的」永远是同一份文件。
    """
    contract = await _ensure_contract_access(request, contract_id)
    if not contract:
        return HttpResponse(status=404)

    from apps.contracts.services.archive.generation.folder_builder import resolve_latest_final_archive_file

    pdf_path = await sync_to_async(resolve_latest_final_archive_file)(contract)
    if pdf_path is None:
        # 还没生成过（或云侧列不出目录）：让界面自己去说「先生成」
        return HttpResponse(status=404)

    content = await asyncio.to_thread(pdf_path.read_bytes)

    import urllib.parse

    response = HttpResponse(content, content_type="application/pdf")
    encoded_filename = urllib.parse.quote(pdf_path.name.encode("utf-8"))
    disposition = "inline" if request.GET.get("preview") == "1" else "attachment"
    response["Content-Disposition"] = f"{disposition}; filename*=UTF-8''{encoded_filename}"
    return response


@router.post("/{contract_id}/archive/toggle-compact", response=ToggleCompactOut)
async def toggle_compact_archive(request: HttpRequest, contract_id: int) -> Any:  # pragma: no cover
    """切换精简视图状态"""
    await _ensure_write_not_multi_lane(request, "contracts.archive.toggle_compact")

    contract = await _ensure_contract_access(request, contract_id)
    if not contract:
        return HttpResponse(status=404)

    from apps.contracts.services.archive.archive_query_service import toggle_compact_archive as toggle_compact_service

    compact_archive = await sync_to_async(toggle_compact_service)(contract)
    return ToggleCompactOut(success=True, compact_archive=compact_archive)


@router.post("/{contract_id}/archive/sync-case-materials", response=SyncCaseMaterialsOut)
async def sync_case_materials(request: HttpRequest, contract_id: int) -> Any:  # pragma: no cover
    """从案件材料同步到归档"""
    from apps.agent.services.approval.write_guard import ensure_request_not_multi_lane

    # 入口 C 兜底：同步会重写归档目录里的整批文件（与 generate-folder 同一风险）
    await ensure_request_not_multi_lane(request, endpoint="contracts.archive.sync_case_materials")

    contract = await _ensure_contract_access(request, contract_id)
    if not contract:
        return HttpResponse(status=404)

    from apps.contracts.services.archive.wiring import build_archive_checklist_service

    checklist_service = build_archive_checklist_service()
    result = await sync_to_async(checklist_service.sync_case_materials_to_archive)(contract)

    synced_count = len(result.get("synced", []))
    return SyncCaseMaterialsOut(
        success=True,
        synced_count=synced_count,
        message=f"同步完成，{synced_count} 个文件",
    )


@router.post("/{contract_id}/archive/reset-and-resync", response=SyncCaseMaterialsOut)
async def reset_and_resync_case_materials(request: HttpRequest, contract_id: int) -> Any:  # pragma: no cover
    """重置并重新同步案件材料到归档"""
    from apps.agent.services.approval.write_guard import ensure_request_not_multi_lane

    await ensure_request_not_multi_lane(request, endpoint="contracts.archive.reset_and_resync")

    contract = await _ensure_contract_access(request, contract_id)
    if not contract:
        return HttpResponse(status=404)

    from apps.contracts.services.archive.wiring import build_archive_checklist_service

    checklist_service = build_archive_checklist_service()
    result = await sync_to_async(checklist_service.reset_and_resync_case_materials)(contract)

    sync_result = result.get("sync_result", {})
    synced_count = len(sync_result.get("synced", []))
    return SyncCaseMaterialsOut(
        success=True,
        synced_count=synced_count,
        message=f"重置并重新同步完成，{synced_count} 个文件",
    )


@router.post("/{contract_id}/archive/generate-doc/{archive_item_code}", response=GenerateSingleDocOut)
async def generate_single_archive_doc(
    request: HttpRequest, contract_id: int, archive_item_code: str
) -> Any:  # pragma: no cover
    """单独重出某一个模板项的归档文书（admin 行内「生成」的同名动作）。"""
    from apps.agent.services.approval.write_guard import ensure_request_not_multi_lane

    await ensure_request_not_multi_lane(request, endpoint="contracts.archive.generate_single_doc")

    contract = await _ensure_contract_access(request, contract_id)
    if not contract:
        return HttpResponse(status=404)

    from apps.contracts.services.archive.wiring import build_archive_generation_service

    service = build_archive_generation_service()
    result = await sync_to_async(service.generate_single_archive_document)(contract, archive_item_code)
    if result.get("error"):
        return GenerateSingleDocOut(success=False, error=str(result["error"]))
    return GenerateSingleDocOut(
        success=True,
        template_subtype=result.get("template_subtype"),
        filename=result.get("filename"),
        material_id=result.get("material_id"),
    )


@router.get("/{contract_id}/archive/case-material-match-map", response=CaseMaterialMatchMapOut)
async def case_material_match_map(request: HttpRequest, contract_id: int) -> Any:  # pragma: no cover
    """案件材料 → 归档项的映射预览：同步之前先让人看清会落到哪一项。"""
    contract = await _ensure_contract_access(request, contract_id)
    if not contract:
        return HttpResponse(status=404)

    from apps.contracts.services.archive.wiring import build_archive_checklist_service

    service = build_archive_checklist_service()
    data = await sync_to_async(service.get_case_material_match_map)(contract)
    return CaseMaterialMatchMapOut(success=True, data=data)


@router.post("/{contract_id}/archive/generate-work-log", response=GenerateWorkLogOut)
async def generate_work_log(request: HttpRequest, contract_id: int) -> Any:  # pragma: no cover
    """生成「律师办案工作日记」正文并落成替换词覆盖（仅常法顾问合同）。"""
    await _ensure_write_not_multi_lane(request, "contracts.archive.generate_work_log")

    contract = await _ensure_contract_access(request, contract_id)
    if not contract:
        return HttpResponse(status=404)

    from django.core.exceptions import ValidationError

    from apps.contracts.services.archive.override_service import generate_lawyer_work_log_override

    try:
        result = await sync_to_async(generate_lawyer_work_log_override)(contract)
    except (ValueError, ValidationError) as exc:
        # 前置条件不满足（非常法 / 缺起止日期）是**用户可修**的，报 400 并把原话说清
        from ninja.errors import HttpError

        raise HttpError(400, str(exc)) from exc
    return GenerateWorkLogOut(success=True, content_preview=result["content_preview"], is_real=result["is_real"])


@router.post("/{contract_id}/archive/detect-supervision-card", response=DetectSupervisionCardOut)
async def detect_supervision_card(request: HttpRequest, contract_id: int) -> Any:  # pragma: no cover
    """检测并提取办案质量监督卡（把合同 PDF 里那一页归入「办案质量监督卡」归档项）

    与 admin 的同名动作同一个服务（`SupervisionCardExtractor`）：
    前端工作台原先只在这一项上挂一句「可从监督卡自动识别（在后台执行）」，
    等于把律师赶回后台点一下——这就是补的那个端点。
    """
    await _ensure_write_not_multi_lane(request, "contracts.archive.detect_supervision_card")

    contract = await _ensure_contract_access(request, contract_id)
    if not contract:
        return HttpResponse(status=404)

    from apps.contracts.services.archive import SupervisionCardExtractor

    result = await sync_to_async(SupervisionCardExtractor().detect_and_extract)(contract)
    return DetectSupervisionCardOut(
        # 检测失败（PDF 解析/OCR 异常）不是「没有监督卡」：success=False + 独立的 error 文案
        success=not result.get("detection_failed"),
        found=bool(result.get("found")),
        page_number=result.get("page_number"),
        material_id=result.get("material_id"),
        error=result.get("error"),
    )


@router.post("/{contract_id}/archive/scale-to-a4", response=ScaleToA4Out)
async def scale_to_a4(request: HttpRequest, contract_id: int) -> Any:  # pragma: no cover
    """将所有非A4尺寸的PDF页面缩放为A4大小"""
    await _ensure_write_not_multi_lane(request, "contracts.archive.scale_to_a4")

    contract = await _ensure_contract_access(request, contract_id)
    if not contract:
        return HttpResponse(status=404)

    from apps.contracts.services.archive.wiring import build_archive_generation_service

    gen_service = build_archive_generation_service()
    result = await sync_to_async(gen_service.scale_pages_to_a4)(contract)

    return ScaleToA4Out(
        success=result.get("success", False),
        scaled_count=result.get("scaled_count", 0),
        message=result.get("message", ""),
    )


@router.post("/{contract_id}/archive/confirm", response=ConfirmArchiveOut)
async def confirm_archive(request: HttpRequest, contract_id: int) -> Any:  # pragma: no cover
    """确认归档：将合同状态改为已归档，并自动结案关联案件"""
    await _ensure_write_not_multi_lane(request, "contracts.archive.confirm")

    contract = await _ensure_contract_access(request, contract_id)
    if not contract:
        return HttpResponse(status=404)

    from apps.contracts.services.archive.archive_query_service import confirm_archive as confirm_archive_service

    await sync_to_async(confirm_archive_service)(contract_id=contract_id)
    return ConfirmArchiveOut(success=True, message="归档确认成功")


@router.post("/{contract_id}/archive/upload", response=UploadArchiveItemOut)
async def upload_archive_item(request: HttpRequest, contract_id: int) -> Any:  # pragma: no cover
    """上传文件到归档检查清单项"""
    await _ensure_write_not_multi_lane(request, "contracts.archive.upload")

    contract = await _ensure_contract_access(request, contract_id)
    if not contract:
        return HttpResponse(status=404)

    uploaded_file = request.FILES.get("file")
    category = request.POST.get("category", "")
    if not uploaded_file:
        return HttpResponse(status=400)

    from apps.contracts.services.archive.archive_query_service import validate_upload_file_or_error
    from apps.contracts.services.archive.wiring import build_archive_checklist_service

    error = await sync_to_async(validate_upload_file_or_error)(uploaded_file)
    if error:
        return HttpResponse(error, status=400)

    checklist_service = build_archive_checklist_service()
    try:
        material = await sync_to_async(checklist_service.upload_material_to_archive_item)(
            contract=contract,
            archive_item_code=category,
            uploaded_file=uploaded_file,
        )
    except ValueError:
        # 非法清单 code 是用户可修参数错误，必须回 400 而非 500；不回显异常原文避免泄露内部信息
        logger.warning("归档清单编号非法: contract_id=%s category=%s", contract_id, category)
        return HttpResponse("无效的归档清单编号", status=400)

    return UploadArchiveItemOut(id=material.id, filename=material.original_filename)


@router.delete("/{contract_id}/archive/materials/{material_id}", response=SuccessOut)
async def delete_archive_material(request: HttpRequest, contract_id: int, material_id: int) -> Any:  # pragma: no cover
    """删除归档材料"""
    await _ensure_write_not_multi_lane(request, "contracts.archive.delete_material")

    from apps.contracts.services.archive.archive_query_service import delete_material, get_material_or_none

    if not await _ensure_contract_access(request, contract_id):
        return HttpResponse(status=404)
    material = await sync_to_async(get_material_or_none)(material_id, contract_id)

    if not material:
        return HttpResponse(status=404)

    await sync_to_async(delete_material)(material)
    logger.info("已删除归档材料: material_id=%s, contract_id=%s", material_id, contract_id)
    return SuccessOut()


@router.post("/{contract_id}/archive/reorder", response=SuccessOut)
async def reorder_archive_materials(request: HttpRequest, contract_id: int, body: ReorderIn) -> Any:  # pragma: no cover
    """按归档清单项分组排序子项"""
    await _ensure_write_not_multi_lane(request, "contracts.archive.reorder")

    from apps.contracts.services.archive.archive_query_service import reorder_materials

    if not await _ensure_contract_access(request, contract_id):
        return HttpResponse(status=404)
    await sync_to_async(reorder_materials)(contract_id, body.orders)

    logger.info("归档材料排序已保存: contract_id=%s", contract_id)
    return SuccessOut()


@router.post("/{contract_id}/archive/materials/{material_id}/move", response=SuccessOut)
async def move_archive_material(
    request: HttpRequest, contract_id: int, material_id: int, body: MoveIn
) -> Any:  # pragma: no cover
    """移动归档材料到另一个清单项"""
    await _ensure_write_not_multi_lane(request, "contracts.archive.move_material")

    from apps.contracts.services.archive.archive_query_service import get_material_or_none, move_material

    contract = await _ensure_contract_access(request, contract_id)
    if not contract:
        return HttpResponse(status=404)
    material = await sync_to_async(get_material_or_none)(material_id, contract_id)

    if not material:
        return HttpResponse(status=404)

    checklist = await sync_to_async(get_checklist_with_status)(contract)
    valid_codes = {item["code"] for item in checklist.get("items", [])}
    if body.target_code not in valid_codes:
        return HttpResponse(f"无效的归档清单编号: {body.target_code}", status=400)

    old_code = material.archive_item_code
    await sync_to_async(move_material)(material, body.target_code)

    logger.info(
        "归档材料已移动: material_id=%s, %s → %s, contract_id=%s",
        material_id,
        old_code,
        body.target_code,
        contract_id,
    )
    return SuccessOut()


@router.get("/{contract_id}/archive/materials/{material_id}/preview")
async def preview_archive_material(request: HttpRequest, contract_id: int, material_id: int) -> Any:  # pragma: no cover
    """预览单个归档材料"""
    if not await _ensure_contract_access(request, contract_id):
        return HttpResponse(status=404)

    from apps.contracts.services.archive.archive_query_service import get_material_or_none, resolve_archive_preview_file

    material = await sync_to_async(get_material_or_none)(material_id, contract_id)
    if not material:
        return HttpResponse(status=404)

    # 路径收敛与安全校验下沉到 Service；越界/非法/不存在一律 None → 404
    file_path = await sync_to_async(resolve_archive_preview_file)(material, contract_id)
    if file_path is None:
        return HttpResponse(status=404)

    content = await asyncio.to_thread(file_path.read_bytes)
    suffix = file_path.suffix.lower()
    if suffix == ".pdf":
        content_type = "application/pdf"
    elif suffix == ".docx":
        content_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    elif suffix in (".jpg", ".jpeg"):
        content_type = "image/jpeg"
    elif suffix == ".png":
        content_type = "image/png"
    else:
        content_type = "application/octet-stream"

    import urllib.parse

    response = HttpResponse(content, content_type=content_type)
    encoded_filename = urllib.parse.quote(material.original_filename.encode("utf-8"))
    response["Content-Disposition"] = f"inline; filename*=UTF-8''{encoded_filename}"
    return response


@router.post("/{contract_id}/archive/clear-all", response=ClearAllOut)
async def clear_all_archive_materials(request: HttpRequest, contract_id: int) -> Any:  # pragma: no cover
    """清空全部归档材料"""
    from apps.agent.services.approval.write_guard import ensure_request_not_multi_lane
    from apps.contracts.services.archive.archive_query_service import delete_all_materials

    await ensure_request_not_multi_lane(request, endpoint="contracts.archive.clear_all")

    if not await _ensure_contract_access(request, contract_id):
        return HttpResponse(status=404)

    # S22-03（2026-11-23 二轮审计）：原实现在这里逐条 `sync_to_async(delete_material)`，
    # 每条各自一个事务，中途抛错就停在「前面删了、后面还在」且不可回滚的半清空状态。
    # 现在整批交给 service 在同一事务内完成（文件删除推迟到提交之后）。
    deleted_count = await sync_to_async(delete_all_materials)(contract_id)

    logger.info("已清空全部归档材料: contract_id=%s, count=%s", contract_id, deleted_count)
    return ClearAllOut(deleted_count=deleted_count)
