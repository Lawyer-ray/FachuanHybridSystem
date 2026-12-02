"""把留痕里的续封申请书发到本机微信（默认「文件传输助手」）。

为什么走这条通道：这份文书是**律师自己拿去盖章、寄法院**的，最常见的动作是「先发到手机
/ 发给自己，再用打印店或手机转发」。走本机微信（`ChatPlatform.WECHAT_LOCAL`）不用配任何
开放平台账号，落地的也正是律师已经在用的那个客户端。

**绝不在请求线程里碰 GUI，也不自己起子进程**：`WeChatLocalProvider.send_file` 只做两件事
——落一条 `WeChatDeliveryJob(PENDING)`、把 `apps.automation.workers.wechat_tasks.
deliver_wechat_job` 投进 django-q。键盘流水线与三道 OCR 闸门全在 worker 里跑，结果异步回写
job 的 g1/g2/g3。请求线程里按键盘会把 web 进程卡死（provider 模块顶部有同样的告诫）。
"""

from __future__ import annotations

import logging
from pathlib import Path
from platform import system as platform_system
from typing import Any

from apps.automation.services.chat.factory import ChatProviderFactory
from apps.automation.services.chat.wechat_local_provider import (
    DEFAULT_CHAT_NAME,
    DEFAULT_HELPER_PATH,
    WECHAT_LOCAL_DEFAULT_CHAT_KEY,
    WECHAT_LOCAL_ENABLED_KEY,
    WECHAT_LOCAL_HELPER_PATH_KEY,
    parse_wechat_local_bool,
)
from apps.core.config.utils import get_wechat_local_category_configs
from apps.core.exceptions import NotFoundError, ValidationException
from apps.core.models.enums import ChatPlatform
from apps.documents.models import PreservationRenewalRecord
from apps.documents.services.preservation_renewal_record_service import get_visible_record

logger = logging.getLogger("apps.documents")


def resolve_target_chat(chat_id: str = "") -> str:
    """投递目标会话名：显式传入 → 配置的默认会话 → 「文件传输助手」。

    provider 自己的 `_default_chat()` 在未配置时返回空串（法院短信链路必须拒绝投递，
    绝不能「发给自己还记成功」）。本端点相反：律师是**主动点了发送**，兜底到
    「文件传输助手」正是他要的效果——文件发到自己手机，再手动转发给法官或打印店，
    不会误发给第三人。
    """
    explicit = str(chat_id or "").strip()
    if explicit:
        return explicit
    configured = str(get_wechat_local_category_configs().get(WECHAT_LOCAL_DEFAULT_CHAT_KEY) or "").strip()
    return configured or DEFAULT_CHAT_NAME


def unavailable_reason() -> str:
    """本机微信通道不可用的**具体**原因；可用时返回空串。

    provider 的 `is_available()` 只回答「能不能用」，回给律师的是「总开关关闭或 helper 未就绪」
    这种二选一文案，装环境的人看不出到底缺哪一项。这里与它的三个条件一一对应（平台 /
    总开关 / helper），先报第一个不满足的，并在文案里带上要改的配置键。
    """
    current_platform = platform_system()
    if current_platform != "Darwin":
        return f"本机微信通道只支持 macOS，当前系统是 {current_platform}"
    config = get_wechat_local_category_configs()
    if not parse_wechat_local_bool(config.get(WECHAT_LOCAL_ENABLED_KEY)):
        return f"本机微信通道未开启：请把系统配置 {WECHAT_LOCAL_ENABLED_KEY} 设为 true"
    helper = Path(str(config.get(WECHAT_LOCAL_HELPER_PATH_KEY) or "").strip() or DEFAULT_HELPER_PATH)
    if not helper.exists():
        return f"本机微信 helper 不存在：{helper}（编译 scripts/wechat/wechatsend.swift 后用 {WECHAT_LOCAL_HELPER_PATH_KEY} 指过去）"
    return ""


def _local_output_path(record: PreservationRenewalRecord) -> str:
    """产物的本机绝对路径。helper 只认本机文件，所以非本地存储要当场说清楚。"""
    try:
        path = record.output_file.path
    except (NotImplementedError, ValueError) as exc:
        raise ValidationException(
            message="产物不在本机磁盘上，无法通过本机微信发送",
            code="PRESERVATION_RENEWAL_OUTPUT_NOT_LOCAL",
        ) from exc
    if not Path(path).exists():
        raise NotFoundError(
            message="产物文件已丢失（media 目录里找不到），请重新生成后再发送",
            code="PRESERVATION_RENEWAL_OUTPUT_MISSING",
        )
    return path


def send_record_to_wechat(record_id: int, *, chat_id: str = "", user: Any = None) -> dict[str, Any]:
    """把某条留痕的产物发到指定微信会话，返回 ``{success,message,chat_id,file_count}``。

    ``success=True`` 只代表**已入队**：真实投递由 worker 完成，是否送达看
    `WeChatDeliveryJob` 的三道闸门。通道不可用时返回 ``success=False`` + 具体原因，
    并且**不落 job**（provider 在入队前就拒绝），所以不会留下注定失败的任务。
    """
    record = get_visible_record(record_id, user=user)
    if record.status != PreservationRenewalRecord.Status.SUCCESS or not record.output_file:
        raise NotFoundError(
            message="该记录没有可发送的产物（只做过识别，或生成已失败）",
            code="PRESERVATION_RENEWAL_NO_OUTPUT",
        )

    target = resolve_target_chat(chat_id)
    reason = unavailable_reason()
    if reason:
        logger.warning("续封申请书微信投递不可用: record=%s 原因=%s", record.id, reason)
        return {"success": False, "message": reason, "chat_id": target, "file_count": 0}

    file_path = _local_output_path(record)
    provider = ChatProviderFactory.get_provider(ChatPlatform.WECHAT_LOCAL)
    result = provider.send_file(target, file_path)
    if not result.success:
        logger.warning(
            "续封申请书微信投递未入队: record=%s 会话=%s 错误码=%s 原因=%s",
            record.id,
            target,
            result.error_code,
            result.message,
        )
        return {"success": False, "message": str(result.message or "微信投递失败"), "chat_id": target, "file_count": 0}

    logger.info(
        "续封申请书微信投递已入队: record=%s 会话=%s job=%s",
        record.id,
        target,
        (result.raw_response or {}).get("job_id"),
    )
    return {
        "success": True,
        "message": f"已入队，稍后由本机微信发到「{target}」（实际投递结果见「微信本机投递任务」）",
        "chat_id": str(result.chat_id or target),
        "file_count": 1,
    }
