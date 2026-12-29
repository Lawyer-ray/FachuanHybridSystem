"""客户导入 API。"""

from __future__ import annotations

import logging
import os
from typing import Any

from django.http import HttpRequest
from ninja import Router

from apps.oa_filing.schemas.client_import_schemas import ClientImportSessionOut
from apps.oa_filing.services.oa_firm_registry import DEFAULT_SITE_NAME

logger = logging.getLogger("apps.oa_filing.api.client_import")
router = Router()

# Django-Q 默认 timeout=600 秒；OA 客户导入通常需要更长时间。
# 保持小于默认 retry(1200) 以降低重复执行风险。
CLIENT_IMPORT_TASK_TIMEOUT_SECONDS = int(os.environ.get("OA_CLIENT_IMPORT_TASK_TIMEOUT_SECONDS", "1100") or "1100")


@router.post("/client-import", response=ClientImportSessionOut)
def trigger_client_import(request: HttpRequest, site_name: str = DEFAULT_SITE_NAME) -> Any:  # pragma: no cover
    """触发从OA导入客户。路由挂载时已带 JWTOrSessionAuth，进入本函数即已认证。

    site_name 可选：query 参数 ?site_name=xxx，或 JSON body 里的 site_name（body 优先）；
    缺省为 DEFAULT_SITE_NAME。
    """
    import json

    from apps.core.exceptions import ValidationException
    from apps.oa_filing.services.import_session_service import get_credential

    lawyer_id = getattr(request.user, "id", None)
    if lawyer_id is None:  # pragma: no cover — 路由已认证，防御性分支
        raise ValidationException("无效用户", code="INVALID_USER")

    headless = True
    limit: int | None = None
    raw_body = (request.body or b"").strip()
    if raw_body:
        try:
            payload = json.loads(raw_body)
            if isinstance(payload, dict):
                if "headless" in payload:
                    headless = bool(payload.get("headless"))
                if "limit" in payload:
                    raw_limit = payload.get("limit")
                    if raw_limit not in (None, "", 0, "0"):
                        try:
                            parsed_limit = int(raw_limit)
                        except (TypeError, ValueError):
                            raise ValidationException("导入数量必须是大于 0 的整数", code="INVALID_LIMIT")
                        if parsed_limit <= 0:
                            raise ValidationException("导入数量必须是大于 0 的整数", code="INVALID_LIMIT")
                        limit = parsed_limit
                raw_site = payload.get("site_name")
                if isinstance(raw_site, str) and raw_site.strip():
                    site_name = raw_site.strip()
        except json.JSONDecodeError:
            # 非 JSON 请求体时使用默认值
            headless = True
            limit = None

    # 查找用户的 OA 凭证
    credential = get_credential(lawyer_id, site_name)

    if not credential:
        raise ValidationException("未找到OA账号凭证", code="OA_CREDENTIAL_NOT_FOUND")

    # 创建导入会话
    from apps.oa_filing.services.import_session_service import create_client_session, get_lawyer

    lawyer = get_lawyer(lawyer_id)
    session = create_client_session(lawyer=lawyer, credential=credential)

    # 启动后台任务
    from apps.core.tasking import submit_task

    submit_task(
        "apps.oa_filing.tasks.run_client_import_task",
        session.id,
        kwargs={"headless": headless, "limit": limit},
        timeout=CLIENT_IMPORT_TASK_TIMEOUT_SECONDS,
        task_name=f"oa_client_import_{session.id}",
    )

    logger.info("创建客户导入会话: session_id=%d headless=%s limit=%s", session.id, headless, limit)
    return session


@router.get("/client-import/{session_id}", response=ClientImportSessionOut)
def get_client_import_session(request: HttpRequest, session_id: int) -> Any:  # pragma: no cover
    """查询客户导入会话状态。"""
    from apps.core.security.admin_access import get_request_user
    from apps.oa_filing.services.import_session_service import get_client_session_or_none

    session = get_client_session_or_none(session_id, lawyer_id=getattr(get_request_user(request), "id", None))
    if session is None:
        from django.http import Http404

        raise Http404("会话不存在")
    return session


@router.post("/client-import/{session_id}/batch-create")
def batch_create_clients(request: HttpRequest, session_id: int) -> dict[str, Any]:  # pragma: no cover
    """批量创建客户。

    同步校验请求数据后，将实际的批量处理逻辑提交给后台任务执行，避免大批次请求阻塞 HTTP 线程。
    """
    import json

    from apps.core.exceptions import NotFoundError, ValidationException

    # 获取会话
    from apps.core.security.admin_access import get_request_user
    from apps.oa_filing.services.import_session_service import get_client_session_or_none

    session = get_client_session_or_none(session_id, lawyer_id=getattr(get_request_user(request), "id", None))
    if session is None:
        raise NotFoundError(message="会话不存在", code="SESSION_NOT_FOUND", errors={})

    # 安全审计（2026-10-19）：批量入口与正常创建客户同门槛（client.add_client），
    # 不能因走后台任务绕过权限校验；载荷仅接受条目形态约束，防任意字段注入
    from apps.client.services.client_access_policy import ClientAccessPolicy

    ClientAccessPolicy().ensure_can_create_client(get_request_user(request))

    # 解析请求体
    try:
        body = json.loads(request.body)
        customers = body.get("customers", [])
    except json.JSONDecodeError:
        raise ValidationException("无效的请求数据", code="INVALID_BODY")

    if not customers:
        raise ValidationException("客户列表为空", code="EMPTY_CUSTOMERS")
    if (
        not isinstance(customers, list)
        or len(customers) > 500
        or not all(
            isinstance(c, dict) and isinstance(c.get("name"), str) and c.get("name", "").strip() for c in customers
        )
    ):
        raise ValidationException(
            "客户条目格式无效（每项需含非空 name，单批最多 500 条）", code="INVALID_CUSTOMER_ENTRY"
        )

    # 提交后台任务
    from apps.core.tasking import submit_task

    task_id = submit_task(
        "apps.oa_filing.tasks.run_batch_create_clients_task",
        session_id,
        customers,
        timeout=CLIENT_IMPORT_TASK_TIMEOUT_SECONDS,
        task_name=f"oa_batch_create_clients_{session_id}",
    )

    logger.info("启动批量创建客户任务: session_id=%d customers=%d task_id=%s", session_id, len(customers), task_id)

    return {
        "message": "批量创建任务已启动",
        "task_id": task_id,
        "session_id": session_id,
        "total": len(customers),
    }


def _enrich_enterprise_data(company_name: str) -> dict[str, Any] | None:
    """调用企业数据API补全企业信息。"""
    from apps.client.services.client_enterprise_prefill_service import ClientEnterprisePrefillService

    try:
        service = ClientEnterprisePrefillService()

        # 1. 搜索企业获取company_id
        search_result = service.search_companies(keyword=company_name, limit=5)
        items = search_result.get("items", [])

        if not items:
            logger.info("  -> 未找到企业: %s", company_name)
            return None

        # 2. 找到最匹配的企业
        matched_item = None
        for item in items:
            item_name = item.get("company_name", "")
            if item_name == company_name:
                matched_item = item
                break

        if not matched_item:
            # 如果没有精确匹配，取第一个
            matched_item = items[0]
            logger.info("  -> 未精确匹配，使用第一个候选: %s", matched_item.get("company_name"))

        company_id = matched_item.get("company_id")
        if not company_id:
            return None

        # 3. 获取企业详细信息
        prefill_result = service.build_prefill(company_id=company_id)
        prefill = prefill_result.get("prefill", {})

        # 安全审计：证件号/电话不入日志明文（只记有无，保留可排查性）
        logger.info(
            "  -> 获取到企业信息: %s, has_id_number=%s, has_phone=%s",
            prefill.get("name"),
            bool(prefill.get("id_number")),
            bool(prefill.get("phone")),
        )

        return prefill  # type: ignore[no-any-return]

    except Exception as exc:
        logger.warning("  -> 企业数据查询失败: %s", exc)
        return None
