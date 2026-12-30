"""AI 智能导入合同（拖一份合同 → LLM 解析 → 回填新建表单）。

## 为什么从 admin 搬到 REST

admin 的新建页早就有「AI 智能导入合同」拖拽区（`auto-intake/options|analyze` +
`static/contracts/js/contract_intake.js`）。前端新建项目对话框一直没有这个入口，
律师只能手填十几个字段——而合同本身就摆在他手上。

## 刻意**不落业务表**

分析结果只是草稿：文件进 `MEDIA_ROOT/tmp/contract_intake/`（定时任务按 mtime 清理），
不建合同、不建当事人。回填由前端做，用户复核后再走正常的 `POST /contracts/full`。
这样「解析错了」最坏结果只是表单里几个字段不对，不会产生脏数据。
"""

from __future__ import annotations

import logging
from typing import Any

from asgiref.sync import sync_to_async
from django.db import DatabaseError
from django.http import HttpRequest
from ninja import File, Form, Router, Schema, UploadedFile

from apps.contracts.services.contract.intake.party_schema import IntakePartyAnalyzeOut

from apps.core.security import get_request_access_context

logger = logging.getLogger("apps.contracts.api")
router = Router()


class IntakeOptionsOut(Schema):
    models: list[Any] = []
    default_model: str = ""
    accept: str = ""
    max_upload_mb: int = 20
    llm_ready: bool = False


class IntakeAnalyzeOut(Schema):
    draft: dict[str, Any] = {}
    document: dict[str, Any] = {}
    warnings: list[str] = []
    model: str = ""


@router.post("/intake/analyze-parties", response=IntakePartyAnalyzeOut)
async def intake_analyze_parties_view(
    request: HttpRequest,
    file: UploadedFile = File(...),
    model: str = Form(""),
) -> Any:  # pragma: no cover
    """多当事人文书（判决书图片/扫描 PDF/起诉状/合同）→ 当事人结构化抽取（不落库）。

    只解析：不创建 Client/Case/Contract，不决定我方/对方（律师在前端手动选择）。
    返回每个当事人的地位、主体类型、证照/住所/法代/代理人、库内精确匹配结果。
    """
    await sync_to_async(_ensure_can_create)(request)

    from apps.contracts.services.contract.intake.party_extract import (
        MAX_UPLOAD_BYTES,
        SUPPORTED_SUFFIXES,
        PartyExtractionError,
        analyze_document_parties,
        save_temp_upload,
    )
    from apps.core.exceptions import ValidationException
    from apps.core.services.storage_service import validate_upload

    filename = str(getattr(file, "name", "") or "")
    await sync_to_async(validate_upload)(
        file, allowed_extensions=SUPPORTED_SUFFIXES, max_size_bytes=MAX_UPLOAD_BYTES, field="file"
    )
    try:
        temp_path = await sync_to_async(save_temp_upload)(file, filename=filename)
        result = await sync_to_async(analyze_document_parties)(
            path=temp_path, filename=filename, model_id=(model or "").strip()
        )
    except PartyExtractionError as exc:
        raise ValidationException(message=str(exc)) from exc
    except (OSError, RuntimeError, ValueError, KeyError, DatabaseError):
        logger.exception("多当事人文书分析失败", extra={"upload_name": filename, "llm_model": model})
        raise ValidationException(message="分析失败，请稍后重试或联系管理员") from None
    return IntakePartyAnalyzeOut(**result)


def _ensure_can_create(request: HttpRequest) -> Any:
    """与 `POST /contracts/full` 同一权限口径：能建合同才能导入合同。"""
    from apps.contracts.services.contract import wiring
    from apps.core.exceptions import PermissionDenied

    ctx = get_request_access_context(request)
    policy = wiring.get_contract_domain_service().access_policy
    if not policy.can_create_contract(ctx.user):
        raise PermissionDenied(message="无权限创建合同", code="PERMISSION_DENIED")
    return ctx


@router.get("/intake/options", response=IntakeOptionsOut)
async def intake_options_view(request: HttpRequest) -> Any:  # pragma: no cover
    """可选模型 / 支持的文件类型 / 大小上限（前端据此渲染拖拽区）。"""
    await sync_to_async(_ensure_can_create)(request)

    from apps.contracts.services.contract.intake.intake_service import intake_options

    try:
        data = await sync_to_async(intake_options)()
    except (OSError, RuntimeError, ValueError, KeyError):
        # 服务层已自行降级（读不到 LLM 平台配置时返回空列表）；这里只兜真实故障。
        # 异常详情只进服务端日志，不回显（CodeQL py/stack-trace-exposure 同口径）
        logger.exception("读取合同导入选项失败")
        from apps.core.exceptions import ValidationException

        raise ValidationException(message="读取模型列表失败，请稍后重试") from None
    return IntakeOptionsOut(**data)


@router.post("/intake/analyze", response=IntakeAnalyzeOut)
async def intake_analyze_view(
    request: HttpRequest,
    file: UploadedFile = File(...),
    model: str = Form(""),
) -> Any:  # pragma: no cover
    """接收一份合同文件，LLM 解析成「可回填新建表单」的草稿（不写业务表）。"""
    ctx = await sync_to_async(_ensure_can_create)(request)

    from apps.contracts.services.contract.intake.intake_service import (
        MAX_UPLOAD_BYTES,
        ContractIntakeError,
        analyze_contract,
        save_temp_upload,
    )
    from apps.core.exceptions import ValidationException

    if int(getattr(file, "size", 0) or 0) > MAX_UPLOAD_BYTES:
        limit_mb = MAX_UPLOAD_BYTES // (1024 * 1024)
        raise ValidationException(message=f"文件超过 {limit_mb}MB 上限")

    filename = str(getattr(file, "name", "") or "")
    try:
        temp_path = await sync_to_async(save_temp_upload)(file, filename=filename)
        result = await sync_to_async(analyze_contract)(
            path=temp_path, filename=filename, model_id=(model or "").strip(), user=ctx.user
        )
    except ContractIntakeError as exc:
        # 可预期错误（格式不支持 / 无文字层 / LLM 失败）：文案本就面向用户，原样透传
        raise ValidationException(message=str(exc)) from exc
    except (OSError, RuntimeError, ValueError, KeyError, DatabaseError):
        # 服务层已把预期失败转成 ContractIntakeError；这里兜的是落盘 / 查库 / 归一化
        # 这类意外故障，同样不回显细节
        logger.exception("合同自动分析失败", extra={"upload_name": filename, "llm_model": model})
        raise ValidationException(message="分析失败，请稍后重试或联系管理员") from None

    return IntakeAnalyzeOut(**result)
