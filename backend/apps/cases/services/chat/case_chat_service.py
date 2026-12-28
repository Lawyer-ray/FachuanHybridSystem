"""
案件群聊服务

本模块实现案件群聊的业务逻辑,包括群聊创建、管理和消息推送功能.
采用服务层模式,协调群聊提供者工厂和数据持久化操作.

设计原则:
- 单一职责:专注于案件群聊业务逻辑
- 依赖注入:通过工厂模式获取群聊提供者
- 事务一致性:确保群聊创建和数据库操作的一致性
- 错误处理:统一的异常处理和日志记录

主要功能:
- 为案件创建群聊
- 自动生成群聊名称
- 发送文书通知到群聊
- 管理群聊绑定关系
- 支持多平台群聊
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from apps.cases.services.case.case_access_policy import CaseAccessPolicy
from apps.core.exceptions import (
    ChatCreationException,
    ConfigurationException,
    MessageSendException,
    ValidationException,
)
from apps.core.exceptions.error_codes import CHAT_CREATION_FAILED, SYSTEM_ERROR
from apps.core.models.enums import ChatPlatform
from apps.core.security import AccessContext

from .naming import ChatNameBuilder
from .notification_usecase import SendNotificationUsecase
from .provider_facade import ChatProviderFacade
from .recreate_policy import ChatRecreatePolicy
from .repo import CaseChatRepository

logger = logging.getLogger(__name__)


class CaseChatService:
    def __init__(
        self,
        *,
        repo: CaseChatRepository | None = None,
        name_builder: ChatNameBuilder | None = None,
        provider_facade: ChatProviderFacade | None = None,
        recreate_policy: ChatRecreatePolicy | None = None,
        access_policy: CaseAccessPolicy | None = None,
    ) -> None:
        self.repo = repo or CaseChatRepository()
        self.name_builder = name_builder or ChatNameBuilder()
        self.provider_facade = provider_facade or ChatProviderFacade()
        self.recreate_policy = recreate_policy or ChatRecreatePolicy()
        self._access_policy = access_policy
        self._send_notification_usecase: SendNotificationUsecase | None = None
        # 构建上面用例时绑定的访问上下文；上下文变了必须重建，否则重建群聊会顶着
        # 上一个调用方的身份去鉴权（S15-01）。配对读写必须互斥：两个字段非原子写
        # 会让并发调用方拿到与自身身份不匹配的用例。
        self._usecase_access: tuple[Any, ...] | None = None
        self._usecase_lock = threading.Lock()

    @property
    def access_policy(self) -> CaseAccessPolicy:
        if self._access_policy is None:
            self._access_policy = CaseAccessPolicy()
        return self._access_policy

    def _resolve_access(
        self, *, user: Any, org_access: Any, perm_open_access: bool, ctx: AccessContext | None
    ) -> tuple[Any, ...]:
        if ctx is not None:
            return (ctx.user, ctx.org_access, ctx.perm_open_access)
        return (user, org_access, perm_open_access)

    def _require_case_access(
        self, case: Any, *, user: Any, org_access: Any, perm_open_access: bool, ctx: AccessContext | None
    ) -> None:
        user, org_access, perm_open_access = self._resolve_access(
            user=user, org_access=org_access, perm_open_access=perm_open_access, ctx=ctx
        )
        self.access_policy.ensure_access(
            case_id=case.id,
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
            case=case,
            message="无权限访问此案件",
        )

    def _resolve_owner_id(self) -> Any:
        from apps.core.config import get_config

        return get_config("features.case_chat.default_owner_id", None)

    def _resolve_default_platform(self) -> ChatPlatform:
        """自动选择第一个可用的官方 API 平台（排除个人电脑版微信），无可用平台时回退到飞书"""
        try:
            from apps.automation.services.chat.factory import ChatProviderFactory

            available = [p for p in ChatProviderFactory.get_available_platforms() if p != ChatPlatform.WECHAT_LOCAL]
            return available[0] if available else ChatPlatform.FEISHU
        except Exception as exc:
            logger.warning("聊天平台探测失败，回退默认 FEISHU: %s", exc)
            return ChatPlatform.FEISHU

    def _create_chat_via_provider(
        self,
        *,
        provider: Any,
        platform: ChatPlatform,
        chat_name: str,
        owner_id: str | None,
        case_id: int,
    ) -> Any:
        """调 provider 建群；微信（本机）走专用分支

        个人微信没有「建群」接口，`chat_name`（案件群名「【阶段】案件名」）在微信里不存在，
        必须按案件重新解析真实会话（客户 `Client.wechat_alias` → 配置的默认会话），因此要把
        `case_id` 透传给 provider。`ChatProviderFacade.create_chat` 的签名里没有案件信息，
        这里直接调 provider——本通道只做一次本地 DB 查询，不走网络，无需 facade 的超时包装。
        """
        if platform == ChatPlatform.WECHAT_LOCAL:
            return provider.create_chat(chat_name, owner_id, case_id=case_id)
        return self.provider_facade.create_chat(provider=provider, chat_name=chat_name, owner_id=owner_id)

    def _creation_audit_log(self, *, chat_name: str, owner_id: str | None, result: Any) -> dict[str, Any]:
        """建群审计日志：额外记下投递目标来源与原始请求名（微信本机会话名与群名不同）"""
        audit: dict[str, Any] = {"chat_name": chat_name, "owner_id": owner_id or ""}
        raw_response = result.raw_response if isinstance(result.raw_response, dict) else {}
        target_source = raw_response.get("target_source")
        if target_source:
            audit["target_source"] = target_source
        requested_chat_name = raw_response.get("requested_chat_name")
        if requested_chat_name and requested_chat_name != chat_name:
            audit["requested_chat_name"] = requested_chat_name
        return audit

    def create_chat_for_case(
        self,
        case_id: int,
        platform: ChatPlatform | None = None,
        owner_id: str | None = None,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
        ctx: AccessContext | None = None,
    ) -> Any:
        """为案件创建群聊

        通过群聊提供者工厂获取对应平台的提供者,创建群聊并保存记录.
        平台建群与本地绑定不在同一事务：平台建群成功后 create_binding 失败会留平台侧
        孤儿群（重试会再建一个新群），本方法不做平台侧删除/补偿。

            case_id: 案件ID
            platform: 群聊平台,默认为飞书
            owner_id: 群主ID(可选,某些平台需要)

            CaseChat: 创建的群聊记录

            NotFoundError: 当案件不存在时
            ChatCreationException: 当群聊创建失败时
            ValidationException: 当参数无效时

        Requirements: 4.1, 4.2, 4.5

        Example:
            service = CaseChatService()
            chat = service.create_chat_for_case(
                case_id=123,
                platform=ChatPlatform.FEISHU
            )
            logger.info("创建群聊成功: %s", chat.name)
        """
        logger.info("开始为案件创建群聊: case_id=%s, platform=%s", case_id, platform.value if platform else "auto")
        if platform is None:
            platform = self._resolve_default_platform()
        case = self.repo.get_case(case_id=case_id)
        self._require_case_access(case, user=user, org_access=org_access, perm_open_access=perm_open_access, ctx=ctx)
        chat_name = self.name_builder.build(case=case)
        owner_id = owner_id or self._resolve_owner_id()
        provider = self.provider_facade.get_provider_for_creation(platform=platform)
        try:
            result = self._create_chat_via_provider(
                provider=provider,
                platform=platform,
                chat_name=chat_name,
                owner_id=owner_id,
                case_id=case.id,
            )
            if not result.success:
                raise ChatCreationException(
                    message=result.message or "群聊创建失败",
                    code=CHAT_CREATION_FAILED,
                    platform=platform.value,
                    error_code=result.error_code,
                    errors={"provider_response": result.raw_response, "chat_name": chat_name},
                )
            case_chat = self.repo.create_binding(
                case=case,
                platform=platform,
                chat_id=result.chat_id,
                name=result.chat_name or chat_name,
                is_active=True,
                owner_id=owner_id,
                creation_audit_log=self._creation_audit_log(
                    chat_name=result.chat_name or chat_name, owner_id=owner_id, result=result
                ),
            )
            logger.info(
                "群聊创建成功: case_id=%s, chat_id=%s, platform=%s, name=%s",
                case_id,
                result.chat_id,
                platform.value,
                case_chat.name,
            )
            return case_chat
        except ChatCreationException:
            raise
        except Exception as e:
            raise ChatCreationException(
                message="创建群聊时发生系统错误",
                code=SYSTEM_ERROR,
                platform=platform.value,
                errors={"case_id": case_id, "original_error": str(e)},
            ) from e

    def get_or_create_chat(
        self,
        case_id: int,
        platform: ChatPlatform | None = None,
        owner_id: str | None = None,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
        ctx: AccessContext | None = None,
    ) -> Any:
        """获取或创建案件群聊

        检查指定案件和平台是否已存在活跃的群聊记录.
        如果存在则直接返回,不存在则自动创建新的群聊.

            case_id: 案件ID
            platform: 群聊平台,默认为飞书
            owner_id: 群主ID(仅在创建时使用)

            CaseChat: 现有或新创建的群聊记录

            NotFoundError: 当案件不存在时
            ChatCreationException: 当群聊创建失败时
            ValidationException: 当参数无效时

        Requirements: 6.1, 6.2

        Example:
            service = CaseChatService()
            # 第一次调用会创建群聊
            chat1 = service.get_or_create_chat(case_id=123)
            # 第二次调用会返回相同的群聊
            chat2 = service.get_or_create_chat(case_id=123)
            assert chat1.id == chat2.id
        """
        logger.debug("获取或创建群聊: case_id=%s, platform=%s", case_id, platform.value if platform else "auto")
        if platform is None:
            platform = self._resolve_default_platform()
        case = self.repo.get_case(case_id=case_id)
        self._require_case_access(case, user=user, org_access=org_access, perm_open_access=perm_open_access, ctx=ctx)
        existing_chat = self.repo.get_active_chat(case_id=case_id, platform=platform)
        if existing_chat:
            logger.debug("找到现有群聊: chat_id=%s, name=%s", existing_chat.chat_id, existing_chat.name)
            return existing_chat
        logger.info("未找到现有群聊,开始创建新群聊: case_id=%s, platform=%s", case_id, platform.value)
        return self.create_chat_for_case(
            case_id,
            platform,
            owner_id,
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
            ctx=ctx,
        )

    def send_document_notification(
        self,
        case_id: int,
        sms_content: str,
        document_paths: list[Any] | None = None,
        platform: ChatPlatform | None = None,
        title: str = "📋 法院文书通知",
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
        ctx: AccessContext | None = None,
    ) -> Any:
        """发送文书通知到群聊

        获取或创建指定案件的群聊,然后发送文书通知消息.
        支持同时发送文本消息和多个文件附件.

            case_id: 案件ID
            sms_content: 短信内容(作为消息正文)
            document_paths: 文书文件路径列表(可选)
            platform: 群聊平台,默认为飞书
            title: 消息标题,默认为"📋 法院文书通知"

            ChatResult: 消息发送结果

            NotFoundError: 当案件不存在时
            MessageSendException: 当消息发送失败时
            ChatCreationException: 当群聊创建失败时
            ValidationException: 当参数无效时

        Requirements: 6.3, 8.1, 8.2

        Example:
            service = CaseChatService()
            result = service.send_document_notification(
                case_id=123,
                sms_content="您有新的法院文书,请及时查看.",
                document_paths=["/path/to/document1.pd", "/path/to/document2.pdf"]
            )
            if result.success:
            logger.info("通知发送成功")
        """
        logger.info(
            "发送文书通知: case_id=%s, platform=%s, file_count=%s",
            case_id,
            platform.value if platform else "auto",
            len(document_paths) if document_paths else 0,
        )
        if platform is None:
            platform = self._resolve_default_platform()
        if not sms_content or not sms_content.strip():
            raise ValidationException(
                message="短信内容不能为空",
                code="INVALID_SMS_CONTENT",
                errors={"sms_content": "短信内容为必填项"},
            )
        case = self.repo.get_case(case_id=case_id)
        self._require_case_access(case, user=user, org_access=org_access, perm_open_access=perm_open_access, ctx=ctx)
        chat = None
        try:
            chat = self.get_or_create_chat(
                case_id, platform, user=user, org_access=org_access, perm_open_access=perm_open_access, ctx=ctx
            )
            from apps.cases.dependencies import create_message_content

            content = create_message_content(title=title, text=sms_content.strip(), file_path=None)
            usecase = self._get_send_notification_usecase(
                user=user, org_access=org_access, perm_open_access=perm_open_access, ctx=ctx
            )
            result = usecase.execute(
                case_id=case_id, platform=platform, chat=chat, content=content, document_paths=document_paths
            )
            logger.info(
                "文书通知发送完成: case_id=%s, chat_id=%s, success=%s",
                case_id,
                getattr(chat, "chat_id", ""),
                result.success,
            )
            return result
        except (MessageSendException, ChatCreationException, ConfigurationException):
            raise
        except Exception as e:
            raise MessageSendException(
                message="发送文书通知时发生系统错误",
                code=SYSTEM_ERROR,
                platform=platform.value,
                chat_id=getattr(chat, "chat_id", "") if chat else "",
                errors={"case_id": case_id, "original_error": str(e)},
            ) from e

    def _get_send_notification_usecase(
        self,
        *,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
        ctx: AccessContext | None = None,
    ) -> SendNotificationUsecase:
        """取文书通知发送用例（同一访问上下文下复用）。

        S15-01（2026-11-23 二轮审计）：原实现的 chat_creator 是
        `lambda case_id, platform: self.create_chat_for_case(case_id, platform)`，
        把调用方的 user/org_access/ctx 全丢掉。于是「群聊已解散 → 重建群聊」这条
        回收路径上 create_chat_for_case 以 user=None 鉴定权限，CaseAccessPolicy 直接
        判无权限并抛 ForbiddenError，重建永远失败。现在把调用方的访问上下文绑进
        chat_creator，并在上下文变化时重建用例（原缓存会把首个调用方的身份复用到
        后面的调用方）。
        """
        access: tuple[Any, ...] = (user, org_access, perm_open_access, ctx)
        with self._usecase_lock:
            if self._send_notification_usecase is not None and self._usecase_access == access:
                return self._send_notification_usecase

            usecase = SendNotificationUsecase(
                repo=self.repo,
                provider_facade=self.provider_facade,
                recreate_policy=self.recreate_policy,
                chat_creator=lambda case_id, platform: self.create_chat_for_case(
                    case_id,
                    platform,
                    user=user,
                    org_access=org_access,
                    perm_open_access=perm_open_access,
                    ctx=ctx,
                ),
            )
            self._send_notification_usecase = usecase
            self._usecase_access = access
            return usecase

    def unbind_chat(self, chat_id: int) -> bool:
        """解除群聊绑定(软删除)

        将指定的群聊记录标记为非活跃状态,但不删除数据库记录.
        这样可以保留历史记录,同时使群聊不再参与业务逻辑.

            chat_id: 群聊记录ID(不是平台的chat_id)

            bool: 是否成功解除绑定

            ValidationException: 当chat_id无效时

        Requirements: 5.2

        Example:
            service = CaseChatService()
            success = service.unbind_chat(chat_id=456)
            if success:
                logger.info("群聊绑定已解除")
        """
        try:
            return self.repo.unbind_chat(chat_id=chat_id)
        except ValidationException:
            raise
        except Exception as e:
            raise ValidationException(
                message="解除群聊绑定时发生系统错误",
                code=SYSTEM_ERROR,
                errors={"chat_id": chat_id, "original_error": str(e)},
            ) from e

    def bind_existing_chat(
        self,
        case_id: int,
        platform: ChatPlatform,
        chat_id: str,
        chat_name: str | None = None,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
        ctx: AccessContext | None = None,
    ) -> Any:
        """手动绑定已存在的群聊

        将已存在的群聊(通过chat_id标识)绑定到指定案件.
        适用于手动管理群聊绑定关系的场景.

            case_id: 案件ID
            platform: 群聊平台
            chat_id: 平台群聊ID
            chat_name: 群聊名称(可选,如果不提供会尝试从平台获取)

            CaseChat: 创建的群聊绑定记录

            NotFoundError: 当案件不存在时
            ValidationException: 当参数无效或群聊已绑定时
            ChatCreationException: 当无法获取群聊信息时

        Requirements: 5.3

        Example:
            service = CaseChatService()
            chat = service.bind_existing_chat(
                case_id=123,
                platform=ChatPlatform.FEISHU,
                chat_id="oc_abc123def456",
                chat_name="【一审】张三诉李四合同纠纷案"
            )
        """
        logger.info("绑定已存在的群聊: case_id=%s, platform=%s, chat_id=%s", case_id, platform.value, chat_id)
        if not chat_id or not chat_id.strip():
            raise ValidationException(
                message="群聊ID不能为空", code="INVALID_CHAT_ID", errors={"chat_id": "群聊ID为必填项"}
            )
        chat_id = chat_id.strip()
        case = self.repo.get_case(case_id=case_id)
        self._require_case_access(case, user=user, org_access=org_access, perm_open_access=perm_open_access, ctx=ctx)
        self.repo.ensure_not_bound(case_id=case_id, platform=platform, chat_id=chat_id)
        if not chat_name:
            chat_name = self.provider_facade.try_get_chat_name(platform=platform, chat_id=chat_id)
        if not chat_name:
            chat_name = self.name_builder.build(case=case)
        try:
            case_chat = self.repo.create_binding(
                case=case, platform=platform, chat_id=chat_id, name=chat_name, is_active=True
            )
            logger.info(
                "群聊绑定成功: case_id=%s, chat_id=%s, platform=%s, name=%s",
                case_id,
                chat_id,
                platform.value,
                chat_name,
            )
            return case_chat
        except ValidationException:
            raise
        except Exception as e:
            raise ValidationException(
                message="创建群聊绑定记录失败",
                code="BINDING_CREATION_ERROR",
                errors={"case_id": case_id, "chat_id": chat_id, "original_error": str(e)},
            ) from e
