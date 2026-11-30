"""微信（本机）群聊提供者实现

个人微信没有可用的开放 API，唯一可落地的投递路径是本机 macOS GUI 键盘流水线：
helper 可执行文件（`scripts/wechat/wechatsend.swift` 的编译产物）负责 ⌘F 搜索会话、
剪贴板投递、以及 G1/G2/G3 三道 OCR 闸门。

本 provider 只做两件事：
1. 落一条 `WeChatDeliveryJob`（PENDING）——「发给谁、发什么」的唯一事实；
2. 用仓库统一任务入口投递 `apps.automation.workers.wechat_tasks.deliver_wechat_job`：
   `apps.core.tasking.submit_task` → `apps/core/tasking/submission.py` 的 `TaskSubmissionService`
   （不直接 import django-q）。

**provider 内绝不调用 GUI**：请求线程里跑键盘流水线会卡住 web 进程，而且 helper 需要
「等用户空闲 / 单窗口 / 未锁屏」这些只能在后台慢慢等的条件。

chat_id 语义 = 微信里的会话显示名（如「张三」「文件传输助手」），不是平台侧 ID。
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from platform import system as platform_system
from typing import Any

from django.db import DatabaseError
from django.utils import timezone

from apps.automation.models import WeChatDeliveryJob
from apps.core.config.utils import get_wechat_local_category_configs
from apps.core.models.enums import ChatPlatform
from apps.core.tasking import submit_task

from ._common import build_text_message
from .base import ChatProvider, ChatResult, MessageContent

logger = logging.getLogger("apps.automation")

WECHAT_LOCAL_ENABLED_KEY = "WECHAT_LOCAL_ENABLED"
WECHAT_LOCAL_HELPER_PATH_KEY = "WECHAT_LOCAL_HELPER_PATH"
WECHAT_LOCAL_DEFAULT_CHAT_KEY = "WECHAT_LOCAL_DEFAULT_CHAT"

#: helper 未配置时的默认安装路径（与 deploy/bin/wechat-helper.sh 一致）
DEFAULT_HELPER_PATH = "/usr/local/bin/wechatsend"
#: 未指定会话时的兜底目标：发给自己（手机端可再转发），几乎不会误发给第三人
DEFAULT_CHAT_NAME = "文件传输助手"
#: worker 入口的 dotted path（django-q 按字符串反射导入）
DELIVER_TASK_PATH = "apps.automation.workers.wechat_tasks.deliver_wechat_job"

_IDEMPOTENCY_KEY_MAX_LENGTH = 120
_ACTIVE_STATUSES = (WeChatDeliveryJob.Status.PENDING, WeChatDeliveryJob.Status.RUNNING)


def parse_wechat_local_bool(value: Any) -> bool:
    """把 `wechat_local` 分类里的开关值解析成布尔

    SystemConfig 存的是文本（`"true"` / `"1"` / `"yes"` / `"on"`），也允许直接写布尔
    或数字。空值 / 未配置一律为 False —— 总开关的安全缺省必须是「不发」。
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if value is None:
        return False
    return str(value).strip().lower() in {"true", "1", "yes", "on"}


def parse_wechat_local_int(value: Any, default: int) -> int:
    """把 `wechat_local` 分类里的数值配置解析成 int（非法/空值回落 default）"""
    if value is None or str(value).strip() == "":
        return default
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        logger.warning("微信（本机）配置数值非法，按默认值处理: value=%r, default=%s", value, default)
        return default


def build_idempotency_key(chat_name: str, file_path: str, text: str) -> str:
    """稳定幂等键：会话名 + 文件路径 + 文本 → 摘要

    用 sha256 而不是内置 `hash()`：后者按进程加盐，qcluster 重启后同一段文本会算出
    不同的键，重复入队去重直接失效。会话名保留可读前缀，够按会话排查即可。
    """
    digest = hashlib.sha256(f"{chat_name}\x00{file_path}\x00{text}".encode()).hexdigest()
    max_prefix = _IDEMPOTENCY_KEY_MAX_LENGTH - len(digest) - 1
    return f"{chat_name[:max_prefix]}:{digest}"


class WeChatLocalProvider(ChatProvider):
    """微信（本机）投递通道

    没有建群概念、没有平台侧 chat_id、没有同步回执：所有「发送」都退化成一条待投递
    任务，真实结果异步回写到 `WeChatDeliveryJob`（g1_pass / g2_pass / g3_pass）。
    """

    def __init__(self) -> None:
        self.config = self._load_config()
        if not self.is_available():
            logger.warning(
                "微信（本机）投递通道不可用：需要 %s=true、%s 指向已存在的 helper、且当前是 macOS",
                WECHAT_LOCAL_ENABLED_KEY,
                WECHAT_LOCAL_HELPER_PATH_KEY,
            )

    @property
    def platform(self) -> ChatPlatform:
        return ChatPlatform.WECHAT_LOCAL

    def is_available(self) -> bool:
        """总开关 + helper 存在 + macOS，三者缺一不可

        任一不满足就返回 False：`ChatProviderFactory.get_available_platforms()` 会据此
        把微信（本机）从法院短信的扇出列表里摘掉，不留下「入队了但永远投不出去」的任务。
        """
        if not parse_wechat_local_bool(self.config.get(WECHAT_LOCAL_ENABLED_KEY)):
            return False
        if platform_system() != "Darwin":
            return False
        return Path(self._helper_path()).exists()

    def create_chat(self, chat_name: str, owner_id: str | None = None) -> ChatResult:
        """个人微信没有「建群」接口：会话名即 chat_id

        `owner_id` 只用于满足 ChatProvider 接口，本机投递与群主无关。
        """
        name = self._resolve_chat_name(chat_name)
        logger.info("微信（本机）无需建群，按会话名直接投递: %s", name)
        return ChatResult(success=True, chat_id=name, chat_name=name, message="个人微信没有建群接口，已按会话名投递")

    def send_message(self, chat_id: str, content: MessageContent) -> ChatResult:
        """落 job + 投递队列，不触发任何 GUI 操作"""
        return self._enqueue_job(
            chat_id=chat_id, text=build_text_message(content), file_path=str(content.file_path or "")
        )

    def send_file(self, chat_id: str, file_path: str) -> ChatResult:
        """落 job + 投递队列，不触发任何 GUI 操作"""
        return self._enqueue_job(chat_id=chat_id, text="", file_path=str(file_path or ""))

    def get_chat_info(self, chat_id: str) -> ChatResult:
        name = self._resolve_chat_name(chat_id)
        available = self.is_available()
        return ChatResult(
            success=available,
            chat_id=name,
            chat_name=name,
            message="本机会话，可直接投递" if available else "微信（本机）投递通道不可用",
            error_code=None if available else "WECHAT_LOCAL_UNAVAILABLE",
            raw_response={"platform": self.platform.value, "available": available},
        )

    def _load_config(self) -> dict[str, Any]:
        return get_wechat_local_category_configs()

    def _helper_path(self) -> str:
        configured = str(self.config.get(WECHAT_LOCAL_HELPER_PATH_KEY) or "").strip()
        return configured or DEFAULT_HELPER_PATH

    def _resolve_chat_name(self, chat_id: str) -> str:
        name = str(chat_id or "").strip()
        if name:
            return name
        configured = str(self.config.get(WECHAT_LOCAL_DEFAULT_CHAT_KEY) or "").strip()
        return configured or DEFAULT_CHAT_NAME

    def _enqueue_job(self, chat_id: str, text: str, file_path: str) -> ChatResult:
        """唯一的「发送」实现：PENDING → 幂等去重 → 入队 → 回 ChatResult

        同一幂等键且状态仍是 PENDING/RUNNING 时不重复入队（法院短信重试、API 重试都会
        打到同一条投递）；其它状态（SENT/FAILED/SKIPPED）允许重新投递。
        """
        chat_name = self._resolve_chat_name(chat_id)
        content_text = text.strip()
        target_file = file_path.strip()
        if not content_text and not target_file:
            return ChatResult(
                success=False,
                chat_id=chat_name,
                chat_name=chat_name,
                message="没有可投递的内容（文本与文件都为空）",
                error_code="WECHAT_LOCAL_EMPTY_CONTENT",
            )

        idempotency_key = build_idempotency_key(chat_name, target_file, content_text)
        existing = WeChatDeliveryJob.objects.filter(
            idempotency_key=idempotency_key, status__in=_ACTIVE_STATUSES
        ).first()
        if existing is not None:
            logger.info("微信（本机）同一投递已在队列中，复用 job=%s 会话=%s", existing.id, chat_name)
            return ChatResult(
                success=True,
                chat_id=chat_name,
                chat_name=chat_name,
                message="已入队",
                raw_response={"job_id": existing.id, "reused": True},
            )

        job = WeChatDeliveryJob.objects.create(
            chat_name=chat_name,
            text=content_text,
            file_path=target_file,
            idempotency_key=idempotency_key,
        )
        try:
            task_id = submit_task(DELIVER_TASK_PATH, job.id, task_name=f"wechat_delivery_{job.id}")
        except (DatabaseError, OSError, RuntimeError, ValueError, ImportError) as exc:
            # 入队失败必须把 job 标成 FAILED：否则它会一直占着幂等键（PENDING），
            # 同一条投递后续再也排不进去。
            job.status = WeChatDeliveryJob.Status.FAILED
            job.last_error = f"入队失败: {exc}"
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "last_error", "finished_at"])
            logger.exception("微信（本机）投递入队失败: job=%s 会话=%s", job.id, chat_name)
            return ChatResult(
                success=False,
                chat_id=chat_name,
                chat_name=chat_name,
                message="投递任务入队失败",
                error_code="WECHAT_LOCAL_ENQUEUE_FAILED",
                raw_response={"job_id": job.id},
            )

        logger.info("微信（本机）投递已入队: job=%s 会话=%s task=%s", job.id, chat_name, task_id)
        return ChatResult(
            success=True,
            chat_id=chat_name,
            chat_name=chat_name,
            message="已入队",
            raw_response={"job_id": job.id, "task_id": task_id},
        )
