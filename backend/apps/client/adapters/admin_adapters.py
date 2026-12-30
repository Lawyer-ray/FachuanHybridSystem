"""Admin 层适配器实现。

实现对 Admin 端口的具体适配，封装对外部模块的调用。
"""

from __future__ import annotations

import logging
from importlib import import_module
from typing import Any

from django.apps import apps as django_apps
from django.core.files.base import ContentFile
from django.db.models import F

logger = logging.getLogger(__name__)


def _get_gsxt_report_task_model() -> Any:
    return django_apps.get_model("automation", "GsxtReportTask")


def _get_gsxt_report_status_enum() -> Any:
    module = import_module("apps.automation.models.gsxt_report")
    return module.GsxtReportStatus


def _get_account_credential_model() -> Any:
    return django_apps.get_model("organization", "AccountCredential")


class GsxtReportAdapter:
    """企业信用报告适配器。"""

    def create_report_task(
        self,
        client_id: int,
        company_name: str,
        credit_code: str,
    ) -> int:
        """创建报告下载任务。"""
        gsxt_report_task_model = _get_gsxt_report_task_model()
        gsxt_report_status = _get_gsxt_report_status_enum()

        task = gsxt_report_task_model.objects.create(
            client_id=client_id,
            company_name=company_name,
            credit_code=credit_code,
            status=gsxt_report_status.WAITING_CAPTCHA,
        )
        logger.info("创建企业信用报告任务: client_id=%s, task_id=%s", client_id, task.id)
        return task.id  # type: ignore[no-any-return]

    def start_login(self, credential_id: int, task_id: int) -> None:
        """启动登录流程。"""
        from apps.automation.services.gsxt.gsxt_login_service import GsxtLoginError, start_login_gsxt
        from apps.core.exceptions import ValidationException

        account_credential_model = _get_account_credential_model()
        credential = account_credential_model.objects.get(pk=credential_id)
        try:
            start_login_gsxt(credential, task_id)
        except GsxtLoginError as e:
            # 跨模块异常收敛为本域 ValidationException，Admin 无需导入 automation 异常类型
            raise ValidationException(message=str(e), code="GSXT_LOGIN_FAILED") from e
        logger.info("启动国家企业信用信息公示系统登录: task_id=%s", task_id)

    def start_takeover(
        self,
        *,
        credential_id: int,
        task_id: int,
        user_id: int,
        company_name: str,
        credit_code: str = "",
    ) -> dict[str, Any]:
        """启动 GSXT 无头接管会话并挂后台推进协程。

        跨模块异常收敛为本域异常：启动失败 → ValidationException（400），
        浏览器不可用/超时 → ServiceUnavailableError（503）。
        """
        from apps.automation.services.gsxt.gsxt_takeover import GsxtTakeoverError, start_gsxt_takeover
        from apps.core.exceptions import ServiceUnavailableError, ValidationException

        account_credential_model = _get_account_credential_model()
        credential = account_credential_model.objects.get(pk=credential_id)
        try:
            session = start_gsxt_takeover(
                user_id=user_id,
                credential=credential,
                task_id=task_id,
                company_name=company_name,
                credit_code=credit_code,
            )
        except GsxtTakeoverError as e:
            raise ValidationException(message=str(e), code="GSXT_TAKEOVER_FAILED") from e
        except (OSError, TimeoutError, RuntimeError) as e:
            logger.warning("gsxt_takeover_start_failed task_id=%s", task_id)
            raise ServiceUnavailableError(
                message="浏览器启动失败，请稍后重试或检查服务端 Chromium 安装",
                code="GSXT_TAKEOVER_START_FAILED",
                service_name="automation",
            ) from e
        logger.info("启动 GSXT 远程接管会话: task_id=%s session_id=%s", task_id, session.session_id)
        return {
            "session_id": str(session.session_id),
            "status": str(session.status),
            "url": str(getattr(session, "url", "") or ""),
        }

    def get_waiting_email_task(self, client_id: int) -> Any | None:
        """获取等待邮件的任务。"""
        gsxt_report_task_model = _get_gsxt_report_task_model()
        gsxt_report_status = _get_gsxt_report_status_enum()

        return gsxt_report_task_model.objects.filter(
            client_id=client_id,
            status=gsxt_report_status.WAITING_EMAIL,
        ).first()

    def get_task(self, task_id: int) -> Any | None:
        """按任务 ID 查询任务（不存在返回 None）。"""
        gsxt_report_task_model = _get_gsxt_report_task_model()
        return gsxt_report_task_model.objects.filter(id=task_id).first()

    def list_tasks(self, client_id: int, limit: int = 20) -> list[Any]:
        """查询当事人最近的任务（最新在前，最多 limit 条）。"""
        gsxt_report_task_model = _get_gsxt_report_task_model()
        return list(gsxt_report_task_model.objects.filter(client_id=client_id).order_by("-created_at", "-id")[:limit])

    def upload_report(self, task_id: int, file_content: bytes, file_name: str) -> bool:
        """上传报告文件。"""
        gsxt_report_task_model = _get_gsxt_report_task_model()
        gsxt_report_status = _get_gsxt_report_status_enum()

        try:
            task = gsxt_report_task_model.objects.get(id=task_id)
            task.report_file.save(file_name, ContentFile(file_content), save=True)
            task.status = gsxt_report_status.SUCCESS
            task.save(update_fields=["report_file", "status", "updated_at"])
            logger.info("上传企业信用报告成功: task_id=%s", task_id)
            return True
        except Exception as e:
            logger.error("上传企业信用报告失败: task_id=%s, error=%s", task_id, e)
            return False

    def get_task_status_choices(self) -> list[tuple[str, str]]:
        """获取任务状态选项。"""
        gsxt_report_status = _get_gsxt_report_status_enum()

        return gsxt_report_status.choices  # type: ignore[no-any-return]


class CredentialAdapter:
    """账号凭证适配器。"""

    def get_gsxt_credential(self) -> Any | None:
        """获取国家企业信用信息公示系统的登录凭证。

        返回成功率最高且最近成功登录的凭证。
        """
        account_credential_model = _get_account_credential_model()
        return (
            account_credential_model.objects.filter(site_name__icontains="国家企业信用")
            .order_by(F("last_login_success_at").desc(nulls_last=True), "-login_success_count")
            .first()
        )

    def has_jtn_credential(self, lawyer_id: int) -> bool:
        """检查指定律师是否持有 OA 凭证（委托 organization 服务）。"""
        from apps.organization.services.credential.account_credential_service import AccountCredentialService

        return AccountCredentialService().has_jtn_credential(lawyer_id)


class ConflictCheckAdapter:
    """利益冲突检查适配器（封装 oa_filing 依赖）。"""

    def open_conflict_check_page(self, *, keyword: str, user: Any) -> None:
        """打开 OA 利益冲突预检页并填入当事人名称搜索。"""
        from apps.oa_filing.services.script_executor_service import ScriptExecutorService

        ScriptExecutorService().open_conflict_check_page(keyword=keyword, user=user)
