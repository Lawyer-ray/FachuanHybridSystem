"""
短信通知服务

本模块实现短信通知的业务逻辑，专门负责发送案件群聊通知。
从 CourtSMSService 中解耦出来，遵循单一职责原则。

设计原则：
- 单一职责：专注于通知发送逻辑
- 依赖注入：支持构造函数注入和延迟加载
- 多平台扇出：发现所有可用平台，逐个发送，聚合结果
- 错误处理：任一平台成功即为成功，全部失败才返回失败
- 日志记录：详细记录操作过程和错误信息

主要功能：
- 多平台群聊通知扇出
- 获取或创建群聊
- 处理通知失败场景
- 聚合多平台通知结果
"""

import asyncio
import logging
import re
from datetime import datetime

from asgiref.sync import sync_to_async

from apps.automation.models import CourtSMS
from apps.core.dto.chat import MultiPlatformNotificationResult, PlatformNotificationResult
from apps.core.interfaces import ICaseChatService, ServiceLocator
from apps.core.models.enums import ChatPlatform

logger = logging.getLogger(__name__)

_PARTIAL_FILES_SENT_RE = re.compile(r"部分文件发送成功 \((\d+)/\d+ 个文件\)")

#: 法院短信自动通知默认排除的平台：
#: 个人电脑版微信（WECHAT_LOCAL）通过本机 GUI 键盘/剪贴板驱动，高频自动扇出有封号风险，
#: 默认不纳入自动推送（保留飞书、企业微信、钉钉、Telegram 等官方 API 通道）。
_EXCLUDED_AUTO_NOTIFY_PLATFORMS: frozenset[ChatPlatform] = frozenset({ChatPlatform.WECHAT_LOCAL})


def _resolve_sent_file_count(message: str, total_files: int) -> int:
    """从通知结果文案解析实际送达的文件数。

    SendNotificationUsecase 在文件部分/全部失败时仍返回 success=True，
    失败只体现在 message 里；直接取 len(document_paths) 会把失败文件记成已送达。
    """
    if total_files <= 0:
        return 0
    if "所有文件发送失败" in message:
        return 0
    partial = _PARTIAL_FILES_SENT_RE.search(message)
    if partial:
        return min(int(partial.group(1)), total_files)
    return total_files


class SMSNotificationService:
    """短信通知服务 - 多平台群聊通知扇出

    负责将短信内容和文书附件发送到案件群聊。
    支持依赖注入和延迟加载模式。
    自动发现所有可用平台，逐个发送通知，聚合结果。

    主要职责：
    - 发现所有可用的群聊平台
    - 对每个平台：获取或创建群聊 → 发送文本 → 发送文件
    - 聚合多平台通知结果
    - 任一平台成功即为整体成功
    """

    def __init__(
        self,
        case_chat_service: ICaseChatService | None = None,
    ):
        self._case_chat_service = case_chat_service
        logger.debug("SMSNotificationService 初始化完成")

    @property
    def case_chat_service(self) -> ICaseChatService:
        if self._case_chat_service is None:
            self._case_chat_service = ServiceLocator.get_case_chat_service()
        return self._case_chat_service

    def send_case_chat_notification(
        self, sms: CourtSMS, document_paths: list[str] | None = None
    ) -> MultiPlatformNotificationResult:
        """发送案件群聊通知（多平台扇出）

        自动发现所有可用平台，逐个发送通知，聚合结果。
        任一平台成功即为整体成功；全部失败才为失败。

        Args:
            sms: CourtSMS 实例（必须已绑定案件）
            document_paths: 文书文件路径列表（可选）

        Returns:
            MultiPlatformNotificationResult: 多平台通知聚合结果
        """
        if not sms.case:
            error_msg = "短信未绑定案件，无法发送群聊通知"
            logger.warning("%s: SMS ID=%s", error_msg, sms.id)
            return MultiPlatformNotificationResult(
                attempts=[
                    PlatformNotificationResult(
                        platform="none",
                        success=False,
                        error=error_msg,
                    )
                ]
            )

        # 发现可用平台
        available_platforms = self._get_available_platforms()
        if not available_platforms:
            error_msg = "没有可用的群聊平台"
            logger.warning("%s: SMS ID=%s", error_msg, sms.id)
            return MultiPlatformNotificationResult(
                attempts=[
                    PlatformNotificationResult(
                        platform="none",
                        success=False,
                        error=error_msg,
                    )
                ]
            )

        logger.info(
            "开始多平台群聊通知: SMS ID=%s, Case ID=%s, 可用平台=%s",
            sms.id,
            sms.case.id,
            [p.value for p in available_platforms],
        )

        # 顺序扇出
        result = MultiPlatformNotificationResult()
        for platform in available_platforms:
            platform_result = self._notify_single_platform(
                sms=sms,
                platform=platform,
                document_paths=document_paths or [],
            )
            result.attempts.append(platform_result)

            if platform_result.success:
                logger.info("平台 %s 通知成功: SMS ID=%s, Chat ID=%s", platform.value, sms.id, platform_result.chat_id)
            else:
                logger.warning("平台 %s 通知失败: SMS ID=%s, 错误=%s", platform.value, sms.id, platform_result.error)

        # 汇总日志
        if result.any_success:
            logger.info(
                "多平台通知完成（有成功）: SMS ID=%s, 成功平台=%s, 失败平台=%s",
                sms.id,
                result.successful_platforms,
                result.failed_platforms,
            )
        else:
            logger.error("多平台通知全部失败: SMS ID=%s, 失败平台=%s", sms.id, result.failed_platforms)

        return result

    def _notify_single_platform(
        self,
        sms: CourtSMS,
        platform: ChatPlatform,
        document_paths: list[str],
    ) -> PlatformNotificationResult:
        """对单个平台执行通知流程：获取或创建群聊 → 发送文本 → 发送文件

        Args:
            sms: CourtSMS 实例
            platform: 目标平台
            document_paths: 文书文件路径列表

        Returns:
            PlatformNotificationResult: 单平台通知结果
        """
        chat_id: str | None = None
        try:
            chat_service = self.case_chat_service

            # 1. 获取或创建群聊
            try:
                chat = chat_service.get_or_create_chat(  # type: ignore[attr-defined]
                    case_id=sms.case.id,  # type: ignore[union-attr]
                    platform=platform,
                )
                chat_id = getattr(chat, "chat_id", None)
                logger.info("获取或创建群聊成功: SMS ID=%s, Platform=%s, Chat ID=%s", sms.id, platform.value, chat_id)
            except Exception as e:
                error_msg = f"获取或创建群聊失败: {e!s}"
                logger.error("%s: SMS ID=%s, Platform=%s", error_msg, sms.id, platform.value)
                return PlatformNotificationResult(
                    platform=platform.value,
                    success=False,
                    chat_id=chat_id,
                    error=error_msg,
                )

            # 2. 发送文书通知
            try:
                send_result = chat_service.send_document_notification(
                    case_id=sms.case.id,  # type: ignore[union-attr]
                    sms_content=sms.content,
                    document_paths=document_paths,
                    platform=platform,
                    title="📋 法院文书通知",
                )

                if send_result.success:
                    now = datetime.now().isoformat()
                    sent_file_count = _resolve_sent_file_count(
                        str(getattr(send_result, "message", "") or ""), len(document_paths)
                    )
                    return PlatformNotificationResult(
                        platform=platform.value,
                        success=True,
                        chat_id=chat_id,
                        sent_at=now,
                        file_count=len(document_paths),
                        sent_file_count=sent_file_count,
                    )
                else:
                    error_msg = f"消息发送失败: {getattr(send_result, 'message', '未知错误')}"
                    return PlatformNotificationResult(
                        platform=platform.value,
                        success=False,
                        chat_id=chat_id,
                        file_count=len(document_paths),
                        error=error_msg,
                    )

            except Exception as e:
                error_msg = f"发送通知异常: {e!s}"
                logger.error("%s: SMS ID=%s, Platform=%s, Chat ID=%s", error_msg, sms.id, platform.value, chat_id)
                return PlatformNotificationResult(
                    platform=platform.value,
                    success=False,
                    chat_id=chat_id,
                    file_count=len(document_paths),
                    error=error_msg,
                )

        except Exception as e:
            error_msg = f"平台通知处理失败: {e!s}"
            logger.error("%s: SMS ID=%s, Platform=%s", error_msg, sms.id, platform.value)
            return PlatformNotificationResult(
                platform=platform.value,
                success=False,
                chat_id=chat_id,
                error=error_msg,
            )

    def _get_available_platforms(self) -> list[ChatPlatform]:
        """获取所有可用于法院短信自动通知的群聊平台（默认排除个人电脑版微信）。"""
        try:
            from apps.automation.services.chat.factory import ChatProviderFactory

            platforms = list(ChatProviderFactory.get_available_platforms())
        except Exception as e:
            logger.warning("获取可用平台失败，回退到飞书: %s", e)
            return [ChatPlatform.FEISHU]

        filtered = [p for p in platforms if p not in _EXCLUDED_AUTO_NOTIFY_PLATFORMS]
        if len(filtered) != len(platforms):
            excluded = [p.value for p in platforms if p in _EXCLUDED_AUTO_NOTIFY_PLATFORMS]
            logger.info("法院短信自动通知已默认排除个人微信推送平台: %s", excluded)
        return filtered

    async def asend_case_chat_notification(
        self, sms: CourtSMS, document_paths: list[str] | None = None
    ) -> MultiPlatformNotificationResult:
        """异步发送案件群聊通知（多平台并行扇出）

        使用 asyncio.gather() 并行调用所有平台，比同步版本更高效。
        适用于异步上下文（如 Ninja API view），避免阻塞事件循环。

        Args:
            sms: CourtSMS 实例（必须已绑定案件）
            document_paths: 文书文件路径列表（可选）

        Returns:
            MultiPlatformNotificationResult: 多平台通知聚合结果
        """
        # async 里禁同步 ORM：惰性 FK 与平台可用性探测（读 SystemConfig）都必须进 sync_to_async
        case = await sync_to_async(lambda: sms.case)()
        if not case:
            error_msg = "短信未绑定案件，无法发送群聊通知"
            logger.warning("%s: SMS ID=%s", error_msg, sms.id)
            return MultiPlatformNotificationResult(
                attempts=[
                    PlatformNotificationResult(
                        platform="none",
                        success=False,
                        error=error_msg,
                    )
                ]
            )

        # 发现可用平台
        available_platforms = await sync_to_async(self._get_available_platforms)()
        if not available_platforms:
            error_msg = "没有可用的群聊平台"
            logger.warning("%s: SMS ID=%s", error_msg, sms.id)
            return MultiPlatformNotificationResult(
                attempts=[
                    PlatformNotificationResult(
                        platform="none",
                        success=False,
                        error=error_msg,
                    )
                ]
            )

        logger.info(
            "开始异步多平台群聊通知: SMS ID=%s, Case ID=%s, 可用平台=%s",
            sms.id,
            case.id,
            [p.value for p in available_platforms],
        )

        # 并行扇出：所有平台同时发送
        tasks = [
            self._async_notify_single_platform(
                sms=sms,
                platform=platform,
                document_paths=document_paths or [],
            )
            for platform in available_platforms
        ]

        platform_results = await asyncio.gather(*tasks, return_exceptions=True)

        result = MultiPlatformNotificationResult()
        for platform, platform_result in zip(available_platforms, platform_results):
            if isinstance(platform_result, BaseException):
                # gather 中某个 task 抛了未捕获异常
                logger.error("平台 %s 通知异常: %s", platform.value, platform_result)
                platform_result = PlatformNotificationResult(
                    platform=platform.value,
                    success=False,
                    error=str(platform_result),
                )
            result.attempts.append(platform_result)

            if platform_result.success:
                logger.info("平台 %s 通知成功: SMS ID=%s, Chat ID=%s", platform.value, sms.id, platform_result.chat_id)
            else:
                logger.warning("平台 %s 通知失败: SMS ID=%s, 错误=%s", platform.value, sms.id, platform_result.error)

        # 汇总日志
        if result.any_success:
            logger.info(
                "异步多平台通知完成（有成功）: SMS ID=%s, 成功平台=%s, 失败平台=%s",
                sms.id,
                result.successful_platforms,
                result.failed_platforms,
            )
        else:
            logger.error("异步多平台通知全部失败: SMS ID=%s, 失败平台=%s", sms.id, result.failed_platforms)

        return result

    async def _async_notify_single_platform(
        self,
        sms: CourtSMS,
        platform: ChatPlatform,
        document_paths: list[str],
    ) -> PlatformNotificationResult:
        """异步版本：对单个平台执行通知流程

        使用 sync_to_async 包装现有的同步方法，
        配合 asyncio.gather 实现多平台并行。
        """
        return await sync_to_async(self._notify_single_platform)(
            sms=sms,
            platform=platform,
            document_paths=document_paths,
        )
