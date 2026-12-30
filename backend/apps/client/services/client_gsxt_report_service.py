"""企业信用报告（GSXT）任务服务。

薄编排层：权限/对象级校验、主体类型与凭证校验、端口调用（``GsxtReportPort`` /
``CredentialPort``）与响应摘要装配。不直接访问 automation 模型，跨模块依赖全部走端口。
"""

from __future__ import annotations

from typing import Any

from apps.client.models import Client
from apps.client.services.client_access_policy import ClientAccessPolicy
from apps.client.services.client_internal_query_service import ClientInternalQueryService
from apps.client.services.wiring import get_credential_port, get_gsxt_report_port
from apps.client.utils.media import resolve_media_url
from apps.core.exceptions import NotFoundError, ValidationException

_NON_LEGAL_MESSAGE = "仅法人/非法人组织当事人支持获取企业信用报告"
_CREDENTIAL_MISSING_MESSAGE = "未找到国家企业信用信息公示系统账号，请先在账号密码管理中添加"
#: 与 GsxtReportAdapter.create_report_task 写入的初始状态一致（未取到任务行时的兜底）
_DEFAULT_TASK_STATUS = "waiting_captcha"


class ClientGsxtReportService:
    """企业信用报告任务提交与查询。"""

    def __init__(self) -> None:
        self._access_policy = ClientAccessPolicy()
        self._internal_query = ClientInternalQueryService()

    def _get_client_or_404(self, client_id: int) -> Client:
        client = self._internal_query.get_client(client_id=client_id)
        if client is None:
            raise NotFoundError(
                message="当事人不存在",
                code="CLIENT_NOT_FOUND",
                errors={"client_id": "ID 为 %(id)s 的当事人不存在" % {"id": client_id}},
            )
        return client

    def _validate_and_create_task(self, *, client_id: int, user: Any) -> tuple[int, Any]:
        """权限 / 主体类型 / 凭证校验 → 创建报告任务，返回 (task_id, credential)。"""
        self._access_policy.ensure_has_perm(user, "client.change_client", "无权限获取企业信用报告")
        client = self._get_client_or_404(client_id)
        self._access_policy.ensure_can_view_client(user, client, "无权限获取企业信用报告")
        if client.client_type != Client.LEGAL:
            raise ValidationException(
                message=_NON_LEGAL_MESSAGE,
                code="CLIENT_NOT_LEGAL",
                errors={"client_type": "仅法人当事人支持"},
            )

        credential = get_credential_port().get_gsxt_credential()
        if credential is None:
            raise ValidationException(message=_CREDENTIAL_MISSING_MESSAGE, code="GSXT_CREDENTIAL_MISSING")

        gsxt_port = get_gsxt_report_port()
        task_id = gsxt_port.create_report_task(
            client_id=client.id,
            company_name=client.name,
            credit_code=client.id_number or "",
        )
        return int(task_id), credential

    def submit_report(self, *, client_id: int, user: Any) -> dict[str, Any]:
        """校验权限/主体类型/凭证后创建报告任务并非阻塞启动登录。"""
        task_id, credential = self._validate_and_create_task(client_id=client_id, user=user)
        gsxt_port = get_gsxt_report_port()
        # 非阻塞语义同 admin 视图：start_login 优先直接登录，失败则起后台线程跑浏览器流程；
        # 适配器已把 GsxtLoginError 收敛为 ValidationException（code=GSXT_LOGIN_FAILED）。
        gsxt_port.start_login(credential_id=credential.id, task_id=task_id)
        task = gsxt_port.get_task(task_id=task_id)
        status = str(getattr(task, "status", "") or _DEFAULT_TASK_STATUS)
        return {"task_id": task_id, "status": status}

    def submit_report_takeover(self, *, client_id: int, user: Any) -> dict[str, Any]:
        """校验权限/主体类型/凭证后创建任务并启动无头远程接管会话（不走旧有头/CDP 链路）。"""
        task_id, credential = self._validate_and_create_task(client_id=client_id, user=user)
        gsxt_port = get_gsxt_report_port()
        client = self._get_client_or_404(client_id)
        user_id = getattr(user, "id", None)
        if user_id is None:
            raise ValidationException(
                message="未登录或会话已失效，无法启动远程接管",
                code="GSXT_TAKEOVER_NO_USER",
            )
        takeover = gsxt_port.start_takeover(
            credential_id=credential.id,
            task_id=task_id,
            user_id=int(user_id),
            company_name=client.name,
            credit_code=client.id_number or "",
        )
        return {
            "task_id": task_id,
            "session_id": str(takeover.get("session_id", "")),
            "status": str(takeover.get("status", "") or _DEFAULT_TASK_STATUS),
            "url": str(takeover.get("url", "")),
        }

    def list_reports(self, *, client_id: int, user: Any, limit: int = 20) -> list[dict[str, Any]]:
        """查询当事人最近的企业信用报告任务摘要（最新在前）。"""
        self._access_policy.ensure_has_perm(user, "client.view_client", "无权限查看客户企业信用报告")
        client = self._get_client_or_404(client_id)
        self._access_policy.ensure_can_view_client(user, client, "无权限查看客户企业信用报告")
        tasks = get_gsxt_report_port().list_tasks(client_id=client.id, limit=limit)
        return [self._to_summary(task) for task in tasks]

    def get_report(self, *, task_id: int, user: Any) -> dict[str, Any]:
        """查询单个企业信用报告任务摘要（不存在 404 不泄露无关信息）。"""
        self._access_policy.ensure_has_perm(user, "client.view_client", "无权限查看企业信用报告")
        task = get_gsxt_report_port().get_task(task_id=task_id)
        if task is None:
            raise NotFoundError(
                message="企业信用报告任务不存在",
                code="GSXT_REPORT_NOT_FOUND",
                errors={"task_id": "ID 为 %(id)s 的任务不存在" % {"id": task_id}},
            )
        client = self._get_client_or_404(int(task.client_id))
        self._access_policy.ensure_can_view_client(user, client, "无权限查看企业信用报告")
        return self._to_summary(task)

    def _to_summary(self, task: Any) -> dict[str, Any]:
        """装配任务摘要：只含状态/时间/受保护媒体 URL，不回磁盘路径与敏感字段。"""
        file_name = str(getattr(task, "report_file", "") or "")
        get_display = getattr(task, "get_status_display", None)
        status = str(task.status)
        return {
            "id": task.id,
            "status": status,
            "status_display": str(get_display()) if callable(get_display) else status,
            "created_at": task.created_at,
            "updated_at": task.updated_at,
            "has_report": bool(file_name),
            "report_url": resolve_media_url(file_name) if file_name else None,
        }
