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
**上游传进来的 `chat_name` 是案件群名（`【{stage}】{case_name}`），微信里不存在这种会话**，
所以 `create_chat` 必须按案件重新解析目标会话（客户 `Client.wechat_alias` → 配置的默认会话），
解析不出来就失败，绝不能让上游把「已入队」记成「已通知客户」。
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from platform import system as platform_system
from typing import Any

from django.db import DatabaseError, IntegrityError, transaction
from django.utils import timezone

from apps.automation.models import WeChatDeliveryJob
from apps.core.config.utils import get_wechat_local_category_configs
from apps.core.models.enums import ChatPlatform, LegalStatus
from apps.core.tasking import submit_task

from ._common import build_text_message
from .base import ChatProvider, ChatResult, MessageContent

logger = logging.getLogger("apps.automation")

WECHAT_LOCAL_ENABLED_KEY = "WECHAT_LOCAL_ENABLED"
WECHAT_LOCAL_HELPER_PATH_KEY = "WECHAT_LOCAL_HELPER_PATH"
WECHAT_LOCAL_DEFAULT_CHAT_KEY = "WECHAT_LOCAL_DEFAULT_CHAT"

#: helper 未配置时的默认安装路径
DEFAULT_HELPER_PATH = "/usr/local/bin/wechatsend"
#: `WECHAT_LOCAL_DEFAULT_CHAT` 的建议值：发给自己（手机端可再转发），几乎不会误发给第三人
DEFAULT_CHAT_NAME = "文件传输助手"
#: worker 入口的 dotted path（django-q 按字符串反射导入）
DELIVER_TASK_PATH = "apps.automation.workers.wechat_tasks.deliver_wechat_job"

#: `WeChatDeliveryJob.Meta.constraints` 里条件唯一约束的名字：判重冲突只认它，
#: 其它完整性错误必须继续上抛（当成去重会把真故障报成「已在队列中」）
IDEMPOTENCY_CONSTRAINT_NAME = "wechat_job_active_idem_uniq"

#: 解析不出真实微信会话时的错误码：上游据此把这次通知记成「未发出」，且不产生任何 job
NO_TARGET_ERROR_CODE = "WECHAT_LOCAL_NO_TARGET"
NO_TARGET_MESSAGE = "未配置客户微信会话名，已跳过（请先在 Client 填 wechat_alias）"
#: 通道不可用（总开关关闭 / helper 未就绪）时的错误码：不落 job
DISABLED_ERROR_CODE = "WECHAT_LOCAL_DISABLED"

#: 投递目标来源，写进 `ChatResult.raw_response` 与 `CaseChat.creation_audit_log`
TARGET_SOURCE_CLIENT_ALIAS = "client_alias"
TARGET_SOURCE_DEFAULT_CHAT = "default_chat"

_IDEMPOTENCY_KEY_MAX_LENGTH = 120
_ACTIVE_STATUSES = (WeChatDeliveryJob.Status.PENDING, WeChatDeliveryJob.Status.RUNNING)

#: 同一案件有多名我方当事人时，优先当作法院短信收件人的诉讼地位（主动方优先）
_PRIORITY_LEGAL_STATUSES = (
    LegalStatus.PLAINTIFF,
    LegalStatus.APPLICANT,
    LegalStatus.ORIGINAL_PLAINTIFF,
    LegalStatus.APPELLANT,
    LegalStatus.VICTIM,
)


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


def find_client_wechat_alias(case_id: int) -> str:
    """取案件我方当事人在微信里的会话名（`Client.wechat_alias`），取不到返回空串

    关系路径：`Case.parties`（= `CaseParty.case`）→ `CaseParty.client` → `Client.wechat_alias`。
    「我方」以 `Client.is_our_client` 为准；**只在我方当事人里找，绝不回落到对方当事人**
    —— 把法院文书投到被告微信是数据泄露。同一案件有多名我方当事人时，原告/申请人/
    上诉人等主动方（`_PRIORITY_LEGAL_STATUSES`）优先，其余按录入顺序。
    """
    from apps.cases.models import CaseParty  # 延迟导入：provider 在 app 加载期就可能被 import

    our_parties = CaseParty.objects.filter(case_id=case_id, client__is_our_client=True).select_related("client")
    preferred: list[str] = []
    others: list[str] = []
    for party in our_parties.order_by("id"):
        alias = str(getattr(party.client, "wechat_alias", "") or "").strip()
        if not alias:
            continue
        if party.legal_status in _PRIORITY_LEGAL_STATUSES:
            preferred.append(alias)
        else:
            others.append(alias)
    return (preferred or others or [""])[0]


def resolve_wechat_chat_name(case_id: int, *, default_chat: str = "") -> tuple[str | None, str]:
    """按案件解析本机投递的微信会话名，返回 `(会话名, 来源)`

    微信里不存在「【一审】张三诉李四合同纠纷案」这种案件群名，投递目标只能按真实会话解析：

    1. 案件我方当事人的 `Client.wechat_alias`（客户微信备注名）→ `client_alias`
    2. 配置 `WECHAT_LOCAL_DEFAULT_CHAT`（建议值 `DEFAULT_CHAT_NAME`）→ `default_chat`
    3. 都没有 → `(None, "")`：调用方必须拒绝投递，而不是拿案件群名顶上
    """
    alias = find_client_wechat_alias(case_id)
    if alias:
        return alias, TARGET_SOURCE_CLIENT_ALIAS
    configured = str(default_chat or "").strip()
    if configured:
        return configured, TARGET_SOURCE_DEFAULT_CHAT
    return None, ""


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
        # 每次实时读配置，不用 self.config 快照：ChatProviderFactory 会缓存 provider 实例，
        # 若用构造期快照，运维在 admin 把开关改成 false 后必须重启 gunicorn/qcluster 才生效——
        # 而这条开关是合规底线（“一键关闭”），不能变成纸面上的。
        config = self._load_config()
        self.config = config
        if not parse_wechat_local_bool(config.get(WECHAT_LOCAL_ENABLED_KEY)):
            return False
        if platform_system() != "Darwin":
            return False
        return Path(self._helper_path()).exists()

    def create_chat(self, chat_name: str, owner_id: str | None = None, *, case_id: int | None = None) -> ChatResult:
        """个人微信没有「建群」接口：把上游的案件群名换成真实存在的微信会话名

        `chat_name` 是上游的案件群名（默认模板 `【{stage}】{case_name}`），微信里没有这种会话，
        **绝不能**当 chat_id 用。目标只按 `case_id` 解析（客户 wechat_alias → 配置的默认会话）；
        解析不出来就返回失败，让上游把这次通知记成「未发出」，而不是入队一批注定失败的任务
        再记「已通知客户」。

        `owner_id` 只用于满足 ChatProvider 接口，本机投递与群主无关。
        """
        if case_id is None:
            logger.warning("微信（本机）缺少 case_id，无法解析客户会话，拒绝投递: 群名=%s", chat_name)
            return ChatResult(
                success=False,
                chat_name=chat_name,
                message="个人微信投递需要案件信息（case_id）才能解析客户会话名，已跳过",
                error_code=NO_TARGET_ERROR_CODE,
                raw_response={"target_source": "", "requested_chat_name": chat_name},
            )
        target, source = resolve_wechat_chat_name(case_id=case_id, default_chat=self._default_chat())
        if not target:
            logger.warning(
                "微信（本机）无法解析投递会话，已跳过: case_id=%s 群名=%s（请在 Client 填 wechat_alias，"
                "或把 %s 配成「%s」）",
                case_id,
                chat_name,
                WECHAT_LOCAL_DEFAULT_CHAT_KEY,
                DEFAULT_CHAT_NAME,
            )
            return ChatResult(
                success=False,
                chat_name=chat_name,
                message=NO_TARGET_MESSAGE,
                error_code=NO_TARGET_ERROR_CODE,
                raw_response={"target_source": "", "requested_chat_name": chat_name, "case_id": case_id},
            )
        logger.info("微信（本机）无需建群，投递会话已解析: case_id=%s 会话=%s 来源=%s", case_id, target, source)
        return ChatResult(
            success=True,
            chat_id=target,
            chat_name=target,
            message="个人微信没有建群接口，已定位到真实微信会话",
            raw_response={"target_source": source, "requested_chat_name": chat_name, "case_id": case_id},
        )

    def send_message(self, chat_id: str, content: MessageContent) -> ChatResult:
        """落 job + 投递队列，不触发任何 GUI 操作"""
        unavailable = self._unavailable_result(chat_id)
        if unavailable is not None:
            return unavailable
        return self._enqueue_job(
            chat_id=chat_id, text=build_text_message(content), file_path=str(content.file_path or "")
        )

    def send_file(self, chat_id: str, file_path: str) -> ChatResult:
        """落 job + 投递队列，不触发任何 GUI 操作"""
        unavailable = self._unavailable_result(chat_id)
        if unavailable is not None:
            return unavailable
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

    def _default_chat(self) -> str:
        """`WECHAT_LOCAL_DEFAULT_CHAT` 的值；未配置时返回空串（= 没有兜底目标）

        播种配置把这个键的建议值写成「文件传输助手」（`DEFAULT_CHAT_NAME`），但配置行本身不预填
        值。空值必须当成「没配兜底会话」：否则客户别名漏填会被静默变成「发给自己并记成功」，
        也就是 review 里要堵的那条「配置漏填表现为已送达」。要兜底请显式填「文件传输助手」。
        """
        return str(self.config.get(WECHAT_LOCAL_DEFAULT_CHAT_KEY) or "").strip()

    def _resolve_chat_name(self, chat_id: str) -> str:
        """会话名规范化：显式 chat_id 优先，为空时用配置的默认会话（可能为空串）"""
        return str(chat_id or "").strip() or self._default_chat()

    def _unavailable_result(self, chat_id: str) -> ChatResult | None:
        """通道不可用时返回失败结果，调用方据此不落 job

        落一条注定被 worker 记为 SKIPPED 的 job，上游只会看到「已入队」并把这次通知记成
        「已通知客户」，客户一封都收不到。
        """
        if self.is_available():
            return None
        name = self._resolve_chat_name(chat_id)
        logger.warning("微信（本机）投递通道不可用，已拒绝入队: 会话=%s", name)
        return ChatResult(
            success=False,
            chat_id=name or None,
            chat_name=name or None,
            message="微信（本机）投递通道不可用（总开关关闭或本机 helper 未就绪），未入队",
            error_code=DISABLED_ERROR_CODE,
            raw_response={"platform": self.platform.value, "available": False},
        )

    def _enqueue_job(self, chat_id: str, text: str, file_path: str) -> ChatResult:
        """唯一的「发送」实现：PENDING → 幂等去重 → 入队 → 回 ChatResult

        同一幂等键且状态仍是 PENDING/RUNNING 时不重复入队（法院短信重试、API 重试都会
        打到同一条投递）；其它状态（SENT/FAILED/SKIPPED）允许重新投递。
        """
        chat_name = self._resolve_chat_name(chat_id)
        if not chat_name:
            logger.warning("微信（本机）投递目标为空，已拒绝入队: chat_id=%r file=%r", chat_id, file_path)
            return ChatResult(
                success=False,
                message=NO_TARGET_MESSAGE,
                error_code=NO_TARGET_ERROR_CODE,
                raw_response={"target_source": ""},
            )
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
        created = False
        job = WeChatDeliveryJob.objects.filter(idempotency_key=idempotency_key, status__in=_ACTIVE_STATUSES).first()
        if job is None:
            try:
                with transaction.atomic():
                    job = WeChatDeliveryJob.objects.create(
                        chat_name=chat_name,
                        text=content_text,
                        file_path=target_file,
                        idempotency_key=idempotency_key,
                    )
                    created = True
            except IntegrityError as exc:
                # 并发窗口：另一个请求在本请求查空之后、插入之前先落了同键 PENDING 行，
                # 部分唯一约束（IDEMPOTENCY_CONSTRAINT_NAME）拦下本行 → 回查复用它的
                # job。不兜底就是两条 PENDING 各投递一次，客户收到两份、不可撤销。
                if IDEMPOTENCY_CONSTRAINT_NAME not in str(exc):
                    raise
                job = WeChatDeliveryJob.objects.filter(
                    idempotency_key=idempotency_key, status__in=_ACTIVE_STATUSES
                ).first()
                if job is None:
                    raise
        if not created:
            logger.info("微信（本机）同一投递已在队列中，复用 job=%s 会话=%s", job.id, chat_name)
            return ChatResult(
                success=True,
                chat_id=chat_name,
                chat_name=chat_name,
                message="已入队",
                raw_response={"job_id": job.id, "reused": True},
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
