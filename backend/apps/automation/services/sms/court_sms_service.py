"""
法院短信处理核心服务

负责协调整个短信处理流程，包括短信提交、异步处理、状态管理等。
"""

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from django.core.cache import cache
from django.db import DatabaseError, IntegrityError, OperationalError, transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.automation.models import CourtSMS, CourtSMSSource, CourtSMSStatus
from apps.core.exceptions import ForbiddenError, NotFoundError, ValidationException
from apps.core.exceptions.error_codes import CASE_ASSIGNMENT_FAILED, SMS_RETRY_FAILED, SMS_SUBMIT_FAILED
from apps.core.security.admin_access import is_admin_user
from apps.core.tasking import submit_task

from ._sms_case_binding_mixin import SMSCaseBindingMixin
from ._sms_document_mixin import SMSDocumentMixin
from ._sms_download_mixin import SMSDownloadMixin
from .case_matcher import CaseMatcher
from .court_sms_content_dedup import CourtSMSContentDedupService, case_dedup_lock
from .court_sms_delivery_dedup import (
    build_delivery_event_key,
    build_lookup_keys,
    extract_delivery_event_id_from_content,
    find_active_delivery_duplicate,
)
from .court_sms_document_intake import CourtSMSDocumentIntakeService
from .preservation_term_notice import PreservationTermNotice, detect_term_notice
from .sms_parser_service import SMSParserService

if TYPE_CHECKING:
    from apps.automation.services.sms.case_folder_archive_service import CaseFolderArchiveService
    from apps.automation.services.sms.matching.case_number_extractor_service import CaseNumberExtractorService
    from apps.automation.services.sms.matching.document_attachment_service import DocumentAttachmentService
    from apps.automation.services.sms.matching.sms_notification_service import SMSNotificationService
    from apps.core.interfaces import ICaseChatService, ICaseService, IClientService, ILawyerService

logger = logging.getLogger("apps.automation")

#: 处理互斥：同一条短信在同一时刻只允许一个 worker 处理。
#:
#: 为什么不用状态字段做 CAS：本状态机**没有**「占位中」这个态，每个状态都表示
#: 「该做下一步了」（PENDING→解析、PARSING→下载、MATCHING→匹配…）。把 PENDING
#: 原子改成 PARSING 会让调度器直接跳进下载分支、拿不到解析结果。所以互斥放在
#: 缓存层，状态机本身不动。TTL 要显著大于最慢一次处理（下载+OCR+匹配通常分钟级）。
COURT_SMS_PROCESS_LOCK_KEY = "court_sms:process:{sms_id}"
COURT_SMS_PROCESS_LOCK_TTL_SECONDS = 60 * 60


def _process_lock_key(sms_id: int) -> str:
    return COURT_SMS_PROCESS_LOCK_KEY.format(sms_id=sms_id)


def try_acquire_process_lock(sms_id: int, owner: str | None = None) -> bool:
    """非阻塞独占；False = 已有 worker 在处理同一条短信。"""
    return bool(cache.add(_process_lock_key(sms_id), owner or "1", timeout=COURT_SMS_PROCESS_LOCK_TTL_SECONDS))


def release_process_lock(sms_id: int, owner: str | None = None) -> None:
    key = _process_lock_key(sms_id)
    if owner is not None and cache.get(key) != owner:
        # 锁已过期并被别的 worker 重新持有：不能误删别人的锁
        return
    cache.delete(key)


def _log_skipped_by_lock(sms_id: int) -> None:
    logger.warning(
        "短信 %s 正在被另一个 worker 处理，本次跳过（幂等）",
        sms_id,
        extra={"action": "court_sms_process_skipped_locked", "sms_id": sms_id},
    )


@contextmanager
def _process_lock(sms_id: int) -> Iterator[bool]:
    """``with _process_lock(id) as acquired:`` —— 拿不到锁时 yield False；
    拿到时**保证**在退出（含异常）时释放。"""
    owner = uuid.uuid4().hex
    if not try_acquire_process_lock(sms_id, owner):
        yield False
        return
    try:
        yield True
    finally:
        release_process_lock(sms_id, owner)


# 前端历史弹窗的状态组视图：needs_action = 点开即可继续处理的
STATUS_GROUP_STATUSES: dict[str, list[str]] = {
    "needs_action": [
        CourtSMSStatus.PENDING_MANUAL,
        CourtSMSStatus.FAILED,
        CourtSMSStatus.DOWNLOAD_FAILED,
    ],
    "completed": [CourtSMSStatus.COMPLETED],
}


class CourtSMSService(SMSCaseBindingMixin, SMSDocumentMixin, SMSDownloadMixin):
    """法院短信处理服务"""

    def __init__(
        self,
        parser: SMSParserService | None = None,
        matcher: CaseMatcher | None = None,
        case_number_extractor: "CaseNumberExtractorService | None" = None,
        document_attachment: "DocumentAttachmentService | None" = None,
        notification: "SMSNotificationService | None" = None,
        case_service: "ICaseService | None" = None,
        client_service: "IClientService | None" = None,
        lawyer_service: "ILawyerService | None" = None,
        case_chat_service: "ICaseChatService | None" = None,
        case_folder_archive: "CaseFolderArchiveService | None" = None,
        document_processing_service: Any | None = None,
        case_number_service: Any | None = None,
    ):
        self.parser = parser or SMSParserService()
        self._matcher = matcher or CaseMatcher()
        self._case_number_extractor = case_number_extractor
        self._document_attachment = document_attachment
        self._notification = notification
        self._case_service = case_service
        self._client_service = client_service
        self._lawyer_service = lawyer_service
        self._case_chat_service = case_chat_service
        self._case_folder_archive = case_folder_archive
        self._document_processing_service = document_processing_service
        self._case_number_service = case_number_service

    @property
    def matcher(self) -> "CaseMatcher":
        return self._matcher

    @property
    def case_service(self) -> "ICaseService":
        if self._case_service is None:
            from apps.core.dependencies.automation_sms_wiring import build_sms_case_service

            self._case_service = build_sms_case_service()
        return self._case_service

    @property
    def client_service(self) -> "IClientService":
        if self._client_service is None:
            from apps.core.dependencies.automation_sms_wiring import build_sms_client_service

            self._client_service = build_sms_client_service()
        return self._client_service

    @property
    def lawyer_service(self) -> "ILawyerService":
        if self._lawyer_service is None:
            from apps.core.dependencies.automation_sms_wiring import build_sms_lawyer_service

            self._lawyer_service = build_sms_lawyer_service()
        return self._lawyer_service

    @property
    def case_chat_service(self) -> "ICaseChatService":
        if self._case_chat_service is None:
            from apps.core.dependencies.automation_sms_wiring import build_sms_case_chat_service

            self._case_chat_service = build_sms_case_chat_service()
        return self._case_chat_service

    @property
    def case_folder_archive(self) -> "CaseFolderArchiveService":
        if self._case_folder_archive is None:
            from .case_folder_archive_service import CaseFolderArchiveService

            self._case_folder_archive = CaseFolderArchiveService()
        return self._case_folder_archive

    @property
    def case_number_extractor(self) -> "CaseNumberExtractorService":
        if self._case_number_extractor is None:
            from .case_number_extractor_service import CaseNumberExtractorService

            self._case_number_extractor = CaseNumberExtractorService()
        return self._case_number_extractor

    @property
    def document_attachment(self) -> "DocumentAttachmentService":
        if self._document_attachment is None:
            from .document_attachment_service import DocumentAttachmentService

            self._document_attachment = DocumentAttachmentService()
        return self._document_attachment

    @property
    def notification(self) -> "SMSNotificationService":
        if self._notification is None:
            from .sms_notification_service import SMSNotificationService

            self._notification = SMSNotificationService()
        return self._notification

    def get_sms_detail(
        self,
        sms_id: int,
        *,
        user: Any = None,
        org_access: dict[str, Any] | None = None,
        internal: bool = False,
    ) -> CourtSMS:
        """获取短信处理详情

        传入 user 时执行归属校验：绑定了案件的短信按 CaseAccessPolicy 校验案件
        访问权；未绑案件短信仅管理员或创建人本人可读（无主行仅管理员可见）。
        user 为 None 仅允许显式 ``internal=True`` 的内部可信调用（worker / 管线），
        否则 fail-closed 抛 ForbiddenError。
        """
        if user is None and not internal:
            raise ForbiddenError("未认证用户无权访问法院短信")
        try:
            sms = (
                CourtSMS.objects.select_related("case", "scraper_task", "case_log")
                .prefetch_related("scraper_task__documents", "case_log__attachments")
                .get(id=sms_id)
            )
        except CourtSMS.DoesNotExist as e:
            raise NotFoundError(f"短信记录不存在: ID={sms_id}") from e
        if user is not None:
            self.ensure_sms_case_access(sms, user=user, org_access=org_access)
        return sms

    def ensure_sms_case_access(self, sms: CourtSMS, *, user: Any, org_access: dict[str, Any] | None = None) -> None:
        """短信归属校验：绑案按案件 ACL；未绑案仅管理员或创建人本人放行（无主仅管理员）。"""
        if sms.case_id is None:
            if is_admin_user(user):
                return
            created_by_id = getattr(sms, "created_by_id", None)
            if created_by_id is not None and created_by_id == getattr(user, "id", None):
                return
            raise ForbiddenError("无权限访问该法院短信")
        from apps.cases.services.case.case_access_policy import CaseAccessPolicy

        CaseAccessPolicy().ensure_access(
            case_id=sms.case_id,
            user=user,
            org_access=org_access,
            message="无权限访问该短信关联的案件",
        )

    def list_sms(
        self,
        *,
        status: str | None = None,
        status_group: str | None = None,
        sms_type: str | None = None,
        source: str | None = None,
        has_case: bool | None = None,
        date_from: Any = None,
        date_to: Any = None,
        user: Any = None,
        org_access: dict[str, Any] | None = None,
        internal: bool = False,
    ) -> Any:  # pragma: no cover
        """查询短信列表

        status_group 是面向前端历史弹窗的状态组视图：
        needs_action = 待人工分配 / 处理失败 / 下载失败（点开即可继续处理的），
        completed = 已完成。与单 status 互斥使用时 group 优先。

        传入 user 时执行归属过滤：绑定了案件的短信仅保留用户可访问的案件；
        未绑案件短信仅创建人本人可见（管理员不受限，无主行仅管理员可见）。
        user 为 None 仅允许显式 ``internal=True`` 的内部可信调用，否则 fail-closed。
        """
        if user is None and not internal:
            raise ForbiddenError("未认证用户无权查询法院短信")
        qs = (
            CourtSMS.objects.all()
            .select_related("case", "scraper_task", "case_log")
            .prefetch_related("scraper_task__documents", "case_log__attachments")
            .order_by("-received_at")
        )
        if user is not None:
            qs = self._filter_by_case_access(qs, user=user, org_access=org_access)
        group_statuses = STATUS_GROUP_STATUSES.get(status_group or "")
        if group_statuses:
            qs = qs.filter(status__in=group_statuses)
        elif status:
            qs = qs.filter(status=status)
        if sms_type:
            qs = qs.filter(sms_type=sms_type)
        if source:
            qs = qs.filter(source_channel=source)
        if has_case is True:
            qs = qs.filter(case__isnull=False)
        elif has_case is False:
            qs = qs.filter(case__isnull=True)
        if date_from:
            qs = qs.filter(received_at__gte=date_from)
        if date_to:
            qs = qs.filter(received_at__lte=date_to)
        return qs

    def _filter_by_case_access(
        self, qs: Any, *, user: Any, org_access: dict[str, Any] | None
    ) -> Any:  # pragma: no cover
        """绑案按案件 ACL 过滤；未绑案仅创建人本人可见（管理员全量，无主行仅管理员）。"""
        from apps.cases.models import Case
        from apps.cases.services.case.case_access_policy import CaseAccessPolicy

        policy = CaseAccessPolicy()
        if policy.is_superuser(user):
            return qs
        accessible_case_ids = policy.filter_queryset(Case.objects.all(), user, org_access).values("id")
        user_id = getattr(user, "id", None)
        unbound_own = Q(case__isnull=True, created_by_id=user_id) if user_id is not None else Q(pk__in=[])
        return qs.filter(unbound_own | Q(case_id__in=accessible_case_ids))

    def submit_sms(
        self,
        content: str,
        received_at: datetime | None = None,
        materials: list[Any] | None = None,
        source_channel: str = CourtSMSSource.COURT_SMS,
        sender: str = "",
        device_mark: str = "",
        materials_label: str = "客户转交材料",
        process_options: dict[str, Any] | None = None,
        created_by: Any = None,
    ) -> CourtSMS:  # pragma: no cover
        """提交短信/客户转交材料，创建记录并触发异步处理

        两条来源共用同一套下游流程（解析→下载→匹配→重命名归档→通知）：

        - **法院短信通道**：``content`` 为短信原文，下载链接由解析阶段产出；
        - **客户转交通道**：``content`` 可留空，材料由 ``materials``（UploadedFile
          列表）落盘后直接写入 ``document_file_paths``。无下载链接时流程自动跳过
          下载阶段进入匹配，重命名/归档/通知与短信通道完全一致。

        来源溯源（2026-12-01）：`source_channel` / `sender` / `device_mark` 只做记录，
        不参与任何判定分支——它们的用途是让历史弹窗与 admin 能区分「网页提交 / 手机转发器 /
        收件箱桥接 / 客户转交材料」，从而筛掉转发器误送的测试短信与验证码、并按发送方
        号码排查漏转。幂等命中既有记录时**不改写**其来源（首见者为准，避免同一送达事件
        在通道间反复改写溯源字段）。

        幂等保护：同一内容短时间内重复提交（转发器重试/重复点击）直接返回
        已有记录，不重复触发处理，避免重复下载/CaseLog/群通知等副作用。
        客户转交通道的正文是「文件名清单 + 时间戳」，天然不会被误判为重复。

        ``process_options`` 是本次提交的临时参数（如手工补输的手机号后四位），
        只随异步任务进内存、不落库；传 None 时行为与之前完全一致。
        """
        # `materials_label` 是正文里「这批文件是什么」的前缀：客户转交是默认口径，
        # 手机号代收（一张网送达）传「送达文书」——写错会让归档 markdown 把法院送达
        # 说成客户转交的材料。
        intake = CourtSMSDocumentIntakeService()
        if (not content or not content.strip()) and not materials:
            raise ValidationException(
                message="短信内容不能为空", code="EMPTY_SMS_CONTENT", errors={"content": "短信内容不能为空"}
            )

        if received_at is None:
            received_at = timezone.now()
        elif timezone.is_naive(received_at):
            # naive 时间必须在这里补齐 Django 默认时区：幂等桶用 ``received_at.timestamp()``，
            # 而 naive 的 timestamp() 按**进程 OS 时区**取 epoch，与落库时 Django 按
            # ``TIME_ZONE`` 猜不同源——进程时区≠TIME_ZONE（UTC 的 CI runner 等）时，同一条
            # 送达事件用 naive 与 aware 两种写法提交会落进相差 8 小时的两个桶，10 分钟去重
            # 失效。入口归一化口径与 ``apps/contracts/api/oa_backfill_bot_api.py`` 一致。
            received_at = timezone.make_aware(received_at)

        normalized_content = (content or "").strip()

        if materials:
            # 材料清单先算正文，让幂等键覆盖文件集合：同一批材料重复提交会被
            # 10 分钟窗口拦下，避免重复归档与重复群通知。
            names = [str(getattr(upload, "name", "") or "（未命名）") for upload in materials]
            if not normalized_content:
                normalized_content = intake.build_content_placeholder(names)
            else:
                normalized_content = f"{normalized_content}\n\n【{materials_label}】{'、'.join(names)}"

        try:
            # 1. 跨通道送达事件 ID 查重（一张网 sdbh / 地方送达平台 ID）：
            #    与收件箱桥接、后四位代收共用同一 delivery_event_id 口径；
            #    失败记录不阻挡后续通道补救，有效/已完成记录直接幂等返回。
            delivery_event_id = extract_delivery_event_id_from_content(normalized_content)
            if delivery_event_id:
                duplicate_by_event = find_active_delivery_duplicate(
                    delivery_event_id,
                    incoming_has_documents=bool(materials),
                    model_cls=CourtSMS,
                )
                if duplicate_by_event is not None:
                    logger.info(
                        "法院送达命中跨通道去重（delivery_event_id=%s），复用既有记录: SMS ID=%s",
                        delivery_event_id,
                        duplicate_by_event.id,
                    )
                    duplicate_by_event.material_intake_result = None  # type: ignore[attr-defined]
                    return duplicate_by_event

            # 2. 窗口内同内容查重（转发器短时重试 / 重复点击）
            duplicate = (
                CourtSMS.objects.filter(delivery_event_key__in=build_lookup_keys(normalized_content, received_at))
                .order_by("id")
                .first()
            )
            if duplicate is not None:
                logger.info("法院短信重复提交，已忽略并返回既有记录: 既有 SMS ID=%s", duplicate.id)
                duplicate.material_intake_result = None  # type: ignore[attr-defined]
                return duplicate

            sms = CourtSMS.objects.create(
                content=normalized_content,
                received_at=received_at,
                status=CourtSMSStatus.PENDING,
                document_file_paths=[],
                delivery_event_id=delivery_event_id,
                delivery_event_key=build_delivery_event_key(normalized_content, received_at),
                source_channel=source_channel or CourtSMSSource.COURT_SMS,
                sender=(sender or "").strip()[:64],
                device_mark=(device_mark or "").strip()[:64],
                created_by=created_by,
            )

            logger.info("创建短信记录成功: ID=%s, 长度=%s", sms.id, len(normalized_content))

            # S37-03（2026-11-23 二轮审计）：原实现建记录/落盘/入队三步各自提交，
            # 后两步任一失败就留下一条 status=PENDING、无文书的记录，而重试会被上面的
            # 幂等分支直接返回（既不补落盘也不重新入队）→ 对外表现为「提交成功」，实际
            # 永远停在 PENDING。现在落盘/入队失败就删掉刚建的记录（post_delete 信号会
            # 清掉落盘材料），重试于是能重新走完整流程。
            try:
                if materials:
                    # 先落盘再入队：qcluster 是独立进程，异步任务启动时文件必须已就位，
                    # 否则匹配阶段读不到文书会直接判「无材料」进待人工。
                    intake_result = intake.save_materials(sms.id, materials)
                    logger.info(
                        "客户转交材料入库: SMS ID=%s, 成功=%s, 跳过=%s",
                        sms.id,
                        intake_result["saved"],
                        intake_result["skipped"],
                    )
                    sms.refresh_from_db(fields=["document_file_paths", "status", "content"])
                    # 入库明细不回写库（它是本次请求的瞬时结果），挂在实例上供
                    # API 层拼进响应；不新增数据库字段，也不污染模型的业务语义。
                    sms.material_intake_result = intake_result  # type: ignore[attr-defined]

                task_id = submit_task(
                    "apps.automation.workers.court_sms_tasks.process_sms",
                    sms.id,
                    process_options,
                    task_name=f"court_sms_processing_{sms.id}",
                )
                logger.info("提交异步处理任务: SMS ID=%s, Task ID=%s", sms.id, task_id)
            except (DatabaseError, OperationalError, RuntimeError, ValueError, ValidationException):
                logger.exception("短信落盘/入队失败，回滚刚创建的记录: SMS ID=%s", sms.id)
                try:
                    sms.delete()
                except (DatabaseError, OperationalError):
                    # 删不掉也要把原始错误抛出去：否则会留下一条无任务、无错误信息的 PENDING 行
                    logger.exception("回滚未处理的短信记录失败: SMS ID=%s", sms.id)
                raise

            # 短信通道没有材料明细，显式给 None，保持 getattr 语义一致
            if not materials:
                sms.material_intake_result = None  # type: ignore[attr-defined]

            return sms

        except IntegrityError as e:
            # 并发重复提交：唯一约束兜底，转成幂等返回已有记录
            duplicate = (
                CourtSMS.objects.filter(delivery_event_key=build_delivery_event_key(normalized_content, received_at))
                .order_by("id")
                .first()
            )
            if duplicate is not None:
                logger.info("法院短信并发重复提交，已忽略并返回既有记录: 既有 SMS ID=%s", duplicate.id)
                return duplicate
            logger.error("提交短信处理失败: %s", e)
            raise ValidationException(
                message=f"提交短信处理失败: {e!s}", code=SMS_SUBMIT_FAILED, errors={"error": str(e)}
            ) from e
        except Exception as e:
            logger.error("提交短信处理失败: %s", e)
            raise ValidationException(
                message=f"提交短信处理失败: {e!s}", code=SMS_SUBMIT_FAILED, errors={"error": str(e)}
            ) from e

    @transaction.atomic
    def assign_case(self, sms_id: int, case_id: int) -> CourtSMS:  # pragma: no cover
        """手动指定案件"""
        try:
            sms = CourtSMS.objects.get(id=sms_id)
        except CourtSMS.DoesNotExist as e:
            raise NotFoundError(f"短信记录不存在: ID={sms_id}") from e

        case_dto = self.case_service.get_case_by_id_internal(case_id)
        if not case_dto:
            raise NotFoundError(f"案件不存在: ID={case_id}")

        try:
            sms.case_id = case_id
            sms.error_message = ""
            sms.save()

            logger.info("手动指定案件成功: SMS ID=%s, Case ID=%s", sms_id, case_id)

            with case_dedup_lock(case_id):
                dedup_result = self._apply_content_dedup_before_binding(sms)
                if dedup_result == "skip_all":
                    return sms

                success = self._create_case_binding(sms)
                if success:
                    # 检查文书是否已完成重命名，避免重复执行 renaming 阶段
                    has_renamed_files = self._has_renamed_documents(sms)
                    if has_renamed_files:
                        # 文书已重命名，只需将附件重新绑定到新的 case_log
                        self._reattach_existing_documents(sms)
                        sms.status = CourtSMSStatus.NOTIFYING
                        sms.save()
                        logger.info("案件绑定创建成功，文书已重命名，跳过重命名阶段: SMS ID=%s", sms_id)
                    else:
                        sms.status = CourtSMSStatus.RENAMING
                        sms.save()
                        logger.info("案件绑定创建成功，进入重命名阶段: SMS ID=%s", sms_id)
                else:
                    sms.status = CourtSMSStatus.FAILED
                    sms.error_message = "创建案件绑定失败"
                    sms.save()
                    logger.error("案件绑定创建失败: SMS ID=%s", sms_id)
                    return sms

            # 入队必须等事务提交后再发：本方法整体在 @transaction.atomic 里，
            # 若在此期间就把任务推给 worker，worker 可能在事务未提交前就读 DB，
            # 看到的还是旧 status（甚至读不到刚建的 case binding），导致
            # 「手动指定案件后处理失败」这种偶发、极难复现的问题。
            # on_commit 保证只在事务真正落库后才入队；事务回滚则任务压根不发，
            # 不会出现「DB 回滚但任务已跑」的脏状态。
            sms_id_for_task = sms.id

            def _enqueue_continue_processing() -> None:
                try:
                    task_id = submit_task(
                        "apps.automation.workers.court_sms_tasks.process_sms_from_renaming",
                        sms_id_for_task,
                        task_name=f"court_sms_continue_{sms_id_for_task}",
                    )
                    logger.info("触发后续处理任务: SMS ID=%s, Task ID=%s", sms_id_for_task, task_id)
                except (DatabaseError, OperationalError, OSError, RuntimeError, ValueError) as exc:
                    # 回调在事务提交后执行，裸异常会直接 500 且无法回滚；落 FAILED 保留原因，
                    # 让用户在「待处理」里看得到并重新重试，而不是停在 RENAMING 等恢复命令。
                    logger.exception("绑案后入队失败: SMS ID=%s", sms_id_for_task)
                    CourtSMS.objects.filter(pk=sms_id_for_task).update(
                        status=CourtSMSStatus.FAILED,
                        error_message=f"案件绑定成功，但后续处理任务入队失败: {exc}",
                    )

            transaction.on_commit(_enqueue_continue_processing)

            return sms

        except Exception as e:
            logger.error("手动指定案件失败: SMS ID=%s, Case ID=%s, 错误: %s", sms_id, case_id, e)
            raise ValidationException(
                message=f"手动指定案件失败: {e!s}", code=CASE_ASSIGNMENT_FAILED, errors={"error": str(e)}
            ) from e

    def _has_renamed_documents(self, sms: CourtSMS) -> bool:
        """检查文书是否已完成重命名"""
        if not sms.scraper_task:
            return False
        result = sms.scraper_task.result
        if not isinstance(result, dict):
            return False
        renamed_files = result.get("renamed_files", [])
        if not renamed_files:
            return False
        # 检查重命名后的文件是否实际存在
        from pathlib import Path

        return any(Path(f).exists() for f in renamed_files if f)

    def _reattach_existing_documents(self, sms: CourtSMS) -> None:
        """将已重命名的文书重新绑定到新的 case_log"""
        if not sms.case_log or not sms.scraper_task:
            return

        result = sms.scraper_task.result
        if not isinstance(result, dict):
            return

        renamed_files = result.get("renamed_files", [])
        if not renamed_files:
            return

        self.document_attachment.add_to_case_log(sms, renamed_files)
        logger.info("已将 %s 个已有文书重新绑定到新案件日志: SMS ID=%s", len(renamed_files), sms.id)

    def retry_processing(self, sms_id: int) -> CourtSMS:  # pragma: no cover
        """重新处理短信

        如果已手动绑定案件，保留关联，仅重新执行下载/重命名/通知流程。
        否则重置全部状态，重新执行完整处理流程（含匹配）。
        """
        try:
            sms = CourtSMS.objects.get(id=sms_id)
        except CourtSMS.DoesNotExist as e:
            raise NotFoundError(f"短信记录不存在: ID={sms_id}") from e

        try:
            has_manual_case = sms.case_id is not None

            sms.status = CourtSMSStatus.PENDING
            # 不清空 error_message：清空会让用户点了「重试」就再也不知道上次为什么失败。
            # 新一次失败会覆盖它，展示层（CourtSmsFlowDialog）只在失败终态读它。
            sms.scraper_task = None
            sms.notification_results = None
            if has_manual_case:
                # 保留手动绑定的案件关联，仅清除 case_log（由后续流程重新创建）
                sms.case_log = None
            else:
                sms.case = None
                sms.case_log = None
            # retry_count 用 F() 原子自增：并发点两次「重试」时，读改写会互相覆盖
            # 导致计数丢失（审计轨迹对不上）。同 scraping_tasks.py 的口径。
            sms.retry_count = F("retry_count") + 1
            sms.save()
            sms.refresh_from_db(fields=["retry_count"])

            logger.info(
                "重置短信状态成功: SMS ID=%s, 重试次数=%s, 保留案件关联=%s", sms_id, sms.retry_count, has_manual_case
            )

            if has_manual_case:
                # 已有案件，跳过匹配，从重命名阶段开始
                task_id = submit_task(
                    "apps.automation.workers.court_sms_tasks.process_sms_from_renaming",
                    sms.id,
                    task_name=f"court_sms_retry_{sms.id}_{sms.retry_count}",
                )
            else:
                task_id = submit_task(
                    "apps.automation.workers.court_sms_tasks.process_sms",
                    sms.id,
                    task_name=f"court_sms_retry_{sms.id}_{sms.retry_count}",
                )

            logger.info("重新提交处理任务: SMS ID=%s, Task ID=%s", sms.id, task_id)

            return sms

        except Exception as e:
            logger.error("重新处理短信失败: SMS ID=%s, 错误: %s", sms_id, e)
            raise ValidationException(
                message=f"重新处理短信失败: {e!s}", code=SMS_RETRY_FAILED, errors={"error": str(e)}
            ) from e

    def delete_sms(self, sms_id: int) -> None:
        """删除单条短信"""
        try:
            sms = CourtSMS.objects.get(id=sms_id)
        except CourtSMS.DoesNotExist as e:
            raise NotFoundError(f"短信记录不存在: ID={sms_id}") from e
        sms.delete()
        logger.info("删除短信记录: ID=%s", sms_id)

    def batch_delete_sms(self, sms_ids: list[int]) -> int:  # pragma: no cover
        """批量删除短信，返回删除数量"""
        deleted_count, _ = CourtSMS.objects.filter(id__in=sms_ids).delete()
        logger.info("批量删除短信记录: 请求=%s条, 实际删除=%s条", len(sms_ids), deleted_count)
        return deleted_count

    def process_sms(self, sms_id: int, process_options: dict[str, Any] | None = None) -> CourtSMS:  # pragma: no cover
        """处理短信（异步任务入口）。

        **同一条短信在同一时刻只允许一个 worker 处理**：django-q 重投、人工点重跑、
        恢复命令同时打到同一条记录时，不加互斥会有两个 worker 都读到 PENDING、
        都跑一遍解析/下载/重命名（重复抓取、重复命名、重复通知）。
        """
        try:
            CourtSMS.objects.get(id=sms_id)
        except CourtSMS.DoesNotExist as e:
            raise NotFoundError(f"短信记录不存在: ID={sms_id}") from e

        with _process_lock(sms_id) as acquired:
            if not acquired:
                _log_skipped_by_lock(sms_id)
                # 重新读一次：另一个 worker 可能已经推进了状态，调用方能拿到最新值
                return CourtSMS.objects.get(id=sms_id)

            # 持锁后重读：拿锁前的快照可能已被前一个 worker / 人工操作改写
            sms = CourtSMS.objects.get(id=sms_id)
            logger.info("开始处理短信: ID=%s, 状态=%s", sms_id, sms.status)
            return self._dispatch_sms(sms, sms_id, process_options=process_options)

    def _dispatch_sms(
        self, sms: CourtSMS, sms_id: int, process_options: dict[str, Any] | None = None
    ) -> CourtSMS:  # pragma: no cover
        """按当前状态把短信推进到下一个阶段（调用方已持有处理锁）。"""

        try:
            if sms.status == CourtSMSStatus.PENDING:
                sms = self._process_parsing(sms)

            if sms.status in (CourtSMSStatus.PARSING, CourtSMSStatus.MATCHING):
                # MATCHING 也走这里：客户转交通道建记录即置 MATCHING，没有解析/下载
                # 两步可走，必须能直接在匹配分支被消费。
                sms = self._process_downloading_or_matching(sms, process_options=process_options)

            if sms.status == CourtSMSStatus.DOWNLOADING:
                logger.info("短信 %s 进入下载阶段，等待下载完成", sms_id)
                return sms

            if sms.status == CourtSMSStatus.MATCHING:
                sms = self._process_matching(sms)

            if sms.status == CourtSMSStatus.RENAMING:
                sms = self._process_renaming(sms)

            if sms.status == CourtSMSStatus.NOTIFYING:
                sms = self._process_notifying(sms)

            sms = self._hold_term_notice_for_manual(sms)

            logger.info("短信处理完成: ID=%s, 最终状态=%s", sms_id, sms.status)
            return sms

        except Exception as e:
            logger.error("处理短信失败: ID=%s, 错误: %s", sms_id, e)
            sms.status = CourtSMSStatus.FAILED
            sms.error_message = str(e)
            sms.save()
            raise ValidationException(
                message=f"处理短信失败: {e!s}",
                code="SMS_PROCESSING_FAILED",
                errors={"sms_id": sms_id, "error": str(e)},
            ) from e

    def _process_from_matching(self, sms_id: int) -> CourtSMS:
        """从匹配阶段开始处理"""
        try:
            CourtSMS.objects.get(id=sms_id)
        except CourtSMS.DoesNotExist as e:
            raise NotFoundError(f"短信记录不存在: ID={sms_id}") from e

        with _process_lock(sms_id) as acquired:
            if not acquired:
                _log_skipped_by_lock(sms_id)
                return CourtSMS.objects.get(id=sms_id)
            sms = CourtSMS.objects.get(id=sms_id)
            return self._process_matching_chain(sms, sms_id)

    def _process_matching_chain(self, sms: CourtSMS, sms_id: int) -> CourtSMS:
        logger.info("从匹配阶段开始处理短信: ID=%s", sms_id)

        try:
            if sms.status == CourtSMSStatus.MATCHING:
                sms = self._process_matching(sms)
            if sms.status == CourtSMSStatus.RENAMING:
                sms = self._process_renaming(sms)
            if sms.status == CourtSMSStatus.NOTIFYING:
                sms = self._process_notifying(sms)
            sms = self._hold_term_notice_for_manual(sms)
            return sms
        except Exception as e:
            logger.error("从匹配阶段处理短信失败: ID=%s, 错误: %s", sms_id, e)
            raise

    def _process_from_renaming(self, sms_id: int) -> CourtSMS:  # pragma: no cover
        """从重命名阶段开始处理"""
        try:
            CourtSMS.objects.get(id=sms_id)
        except CourtSMS.DoesNotExist as e:
            raise NotFoundError(f"短信记录不存在: ID={sms_id}") from e

        with _process_lock(sms_id) as acquired:
            if not acquired:
                _log_skipped_by_lock(sms_id)
                return CourtSMS.objects.get(id=sms_id)
            sms = CourtSMS.objects.get(id=sms_id)
            return self._process_renaming_chain(sms, sms_id)

    def _process_renaming_chain(self, sms: CourtSMS, sms_id: int) -> CourtSMS:
        logger.info("从重命名阶段开始处理短信: ID=%s", sms_id)

        try:
            # retry_processing 对已绑案短信会先置 PENDING 再入队本链路：
            # PENDING 与 RENAMING 同等视作「从重命名阶段开始」，否则空跑返回卡在 PENDING。
            if sms.status in (CourtSMSStatus.PENDING, CourtSMSStatus.RENAMING):
                sms = self._process_renaming(sms)
            if sms.status == CourtSMSStatus.NOTIFYING:
                sms = self._process_notifying(sms)
            sms = self._hold_term_notice_for_manual(sms)
            logger.info("手动关联案件处理完成: ID=%s, 最终状态=%s", sms_id, sms.status)
            return sms
        except Exception as e:
            logger.error("从重命名阶段处理短信失败: ID=%s, 错误: %s", sms_id, e)
            sms.status = CourtSMSStatus.FAILED
            sms.error_message = str(e)
            sms.save()
            raise

    def _process_parsing(self, sms: CourtSMS) -> CourtSMS:  # pragma: no cover
        """处理解析阶段

        客户转交通道的记录由 ``CourtSMSDocumentIntakeService`` 直接置为 MATCHING
        （材料已落盘、无需解析正文），永远不进入本方法；而短信通道的记录若被
        重复投递到本方法（重试队列补投），``retry_processing`` 已把状态重置为
        PENDING，同样走完整解析。
        """
        logger.info("开始解析短信: ID=%s", sms.id)

        try:
            sms.status = CourtSMSStatus.PARSING
            sms.save()

            parse_result = self.parser.parse(sms.content)

            sms.sms_type = parse_result.sms_type
            sms.download_links = parse_result.download_links
            if not getattr(sms, "delivery_event_id", None):
                extracted_event_id = extract_delivery_event_id_from_content(sms.content, parse_result.download_links)
                if extracted_event_id:
                    sms.delivery_event_id = extracted_event_id
            # 客户转交材料没有可解析的短信原文，案号/当事人由匹配阶段的文书抽取补齐。
            # 解析器对占位清单只会返回空列表，这里只在「本通道来源」上避免把后
            # 续文书抽取的结果覆盖掉（同一方法可能被重复进入）。
            if not sms.document_file_paths:
                sms.case_numbers = parse_result.case_numbers
                sms.party_names = parse_result.party_names
            sms.save()

            self._record_term_notice(sms, parse_result.term_notice)

            logger.info("短信解析完成: ID=%s, 类型=%s", sms.id, parse_result.sms_type)
            return sms

        except Exception as e:
            logger.error("短信解析失败: ID=%s, 错误: %s", sms.id, e)
            raise

    def _record_term_notice(self, sms: CourtSMS, notice: PreservationTermNotice | None) -> None:
        """把「保全期限告知」的识别结果写成人工可见的一段话。

        为什么写 `error_message` 而不是新字段：这个字段在本模块里的实际语义就是
        「这条为什么需要人看」（`_process_matching` 往里面写「未能匹配到唯一的在办案件」
        就是同一用法），前端 / Admin / MCP 详情都已展示它。新字段要迁移，本轮不引入。

        这里**只写备注，不改状态**：这条短信能不能自己跑完，由流程末尾的
        `_hold_term_notice_for_manual` 统一决定（那里才是状态迁移的唯一出口）。
        """
        if notice is None:
            return
        summary = notice.manual_summary()
        sms.error_message = summary
        sms.save()
        logger.warning(
            "短信 %s 识别为保全期限告知（提前量=%s，文书入口=%s）：已写入人工待办说明",
            sms.id,
            notice.lead_days,
            "有" if notice.has_document_entry else "无",
        )

    def _hold_term_notice_for_manual(self, sms: CourtSMS) -> CourtSMS:
        """保全期限告知类短信**不得停在「已完成」**。

        背景：这类短信没有法院平台下载链接，会跳过下载 → 直接匹配 → 发一条纯文本群通知
        → `COMPLETED`。而它唯一值钱的东西（「届满前 N 日须申请续封」）没有任何人接住，
        列表里的「已完成」恰好是让人不再回看它的理由。

        所以：归档链路照旧（能绑案就绑、能通知就通知），但最终状态回退到
        `PENDING_MANUAL`，列表里它依旧是个待办。

        为什么重新 `detect` 而不是传参：重试路径（`_process_from_matching`）不会重跑解析，
        传参拿不到值；识别器是纯函数且只跑一次正则，重算比维护一份状态便宜也可靠。
        """
        if sms.status != CourtSMSStatus.COMPLETED:
            return sms
        notice = detect_term_notice(sms.content)
        if notice is None:
            return sms

        sms.status = CourtSMSStatus.PENDING_MANUAL
        sms.error_message = self._compose_term_notice_message(sms, notice)
        sms.save()
        logger.warning(
            "短信 %s 为保全期限告知，归档已完成但状态回退为待人工处理（避免「已完成」埋掉续封期限）",
            sms.id,
        )
        return sms

    def _compose_term_notice_message(self, sms: CourtSMS, notice: PreservationTermNotice) -> str:
        """拼最终的人工待办文案：以**当前库内事实**为准，而不是解析时的快照。

        - 已自动取回文书 → 文案改成「请核对取到的是不是那份告知书」（不再叫人去点入口）
        - 自动获取失败 → 把失败原因原样保留在后面（它比「请人工上传」有用得多）

        保留失败行的写法：`_resolve_entry_documents` 把它写在 `error_message` 里，
        而这里会整段重写，不显式捡回来就丢了。
        """
        fetched = [Path(p).name for p in (sms.document_file_paths or []) if p]
        message = notice.manual_summary(fetched_documents=fetched)
        carried = [line for line in (sms.error_message or "").splitlines() if line.startswith("自动获取未成功：")]
        return "\n".join([message, *carried]) if carried else message

    def _process_matching(self, sms: CourtSMS) -> CourtSMS:  # pragma: no cover
        """处理案件匹配阶段"""
        logger.info("开始匹配案件: SMS ID=%s", sms.id)

        try:
            # 仅在状态不是 MATCHING 时才更新（避免无意义的 save 刷新 updated_at，
            # 导致任务恢复服务的卡住检测失效）
            #
            # 注意：此处不递增 retry_count。正常首过流程（解析后进入匹配、下载完成后
            # 续跑匹配）也会以 status==MATCHING 进入本方法，若在此 +1 会与
            # retry_processing 的人工重试 +1 叠加，一次重试即达熔断阈值并误报
            # 「反复失败」。重试计数只由 retry_processing 递增。
            if sms.status != CourtSMSStatus.MATCHING:
                sms.status = CourtSMSStatus.MATCHING
                sms.save()

            # 匹配重试次数保护：人工重试达到阈值后转待人工处理，
            # 避免无限循环（OCR → OOM → 人工重试 → OCR → OOM → ...）
            # 语义已确认：retry_count 现只由人工 retry_processing 自增（下载失败已不再自动排程重试），
            # 故这里的阈值就是「人工重试次数」上限，不会再被下载重试污染。
            matching_retry_limit = 3
            if sms.retry_count >= matching_retry_limit:
                logger.warning(
                    "短信 %s 匹配重试次数已达 %s 次（上限 %s），标记为待人工处理",
                    sms.id,
                    sms.retry_count,
                    matching_retry_limit,
                )
                sms.status = CourtSMSStatus.PENDING_MANUAL
                sms.error_message = (
                    "案件匹配已重试%(count)d次仍未成功（上限%(limit)d次），可能因OCR内存不足等原因导致处理中断，需要人工处理"
                    % {"count": sms.retry_count, "limit": matching_retry_limit}
                )
                sms.save()
                return sms

            if sms.case:
                logger.info("短信 %s 已手动指定案件: %s", sms.id, sms.case.id)
                self._bind_case_with_dedup(sms)
                return sms

            should_wait = self._should_wait_for_document_download(sms)
            logger.info("短信 %s 下载等待检查结果: %s", sms.id, should_wait)

            if should_wait:
                logger.info("短信 %s 需要等待文书下载完成后再进行匹配，保持 MATCHING 状态", sms.id)
                return sms

            self._extract_and_update_sms_from_documents(sms)

            logger.info("开始自动匹配案件: SMS ID=%s, 只匹配状态为'在办'的案件", sms.id)
            matched_case_dto = self.matcher.match(sms)

            if matched_case_dto:
                sms.case_id = matched_case_dto.id
                sms.save()
                logger.info("案件匹配成功: SMS ID=%s, Case ID=%s", sms.id, matched_case_dto.id)
                self._bind_case_with_dedup(sms)
            else:
                logger.info("案件匹配失败，标记为待人工处理: SMS ID=%s", sms.id)
                sms.status = CourtSMSStatus.PENDING_MANUAL
                # 期限告知类：人工待办说明比「匹配失败」有用得多，两者一起给
                notice = detect_term_notice(sms.content)
                if notice is not None:
                    sms.error_message = (
                        f"{self._compose_term_notice_message(sms, notice)}\n未能匹配到唯一的在办案件，需要人工挂案"
                    )
                else:
                    sms.error_message = "未能匹配到唯一的在办案件，需要人工处理"
                sms.save()

            return sms

        except Exception as e:
            logger.error("案件匹配失败: SMS ID=%s, 错误: %s", sms.id, e)
            sms.status = CourtSMSStatus.FAILED
            sms.error_message = f"案件匹配过程中发生错误: {e!s}"
            sms.save()
            raise

    def _apply_content_dedup_before_binding(self, sms: CourtSMS) -> str:
        """在创建 CaseLog / 重命名归档 / 群通知前执行同案件文书 SHA-256 去重。"""
        content_dedup = CourtSMSContentDedupService()
        dedup_result = content_dedup.evaluate(sms)
        if dedup_result.action == "skip_all":
            content_dedup.apply_skip_all(sms, dedup_result)
            return "skip_all"
        if dedup_result.action == "filter_partial":
            logger.info(
                "短信 %s 命中部分文书重复（%s 份已归档），仅保留 %s 份新文书继续处理",
                sms.id,
                len(dedup_result.skipped_paths),
                len(dedup_result.kept_paths),
            )
            if isinstance(sms.document_file_paths, list) and sms.document_file_paths:
                sms.document_file_paths = dedup_result.kept_paths
                sms.save()
            return "filter_partial"
        return "keep"

    def _bind_case_with_dedup(self, sms: CourtSMS) -> None:
        """加同案件互斥锁后执行内容去重，再创建案件绑定并推进到 RENAMING。"""
        case_id = getattr(sms, "case_id", None) or getattr(getattr(sms, "case", None), "id", None)
        with case_dedup_lock(case_id):
            if self._apply_content_dedup_before_binding(sms) == "skip_all":
                return

            success = self._create_case_binding(sms)
            if success:
                sms.status = CourtSMSStatus.RENAMING
                sms.save()
                logger.info("案件自动绑定成功: SMS ID=%s", sms.id)
            else:
                sms.status = CourtSMSStatus.FAILED
                sms.error_message = "创建案件绑定失败"
                sms.save()
                logger.error("案件绑定失败: SMS ID=%s", sms.id)

    def _process_notifying(self, sms: CourtSMS) -> CourtSMS:  # pragma: no cover
        """处理通知阶段"""
        logger.info("开始发送案件群聊通知: SMS ID=%s", sms.id)

        try:
            sms.status = CourtSMSStatus.NOTIFYING
            sms.save()

            document_paths = self.document_attachment.get_paths_for_notification(sms)
            logger.info("准备发送 %s 个文件到群聊: SMS ID=%s", len(document_paths), sms.id)

            notification_is_optional = bool(sms.case)
            if sms.case:
                result = self.notification.send_case_chat_notification(sms, document_paths)

                # 持久化多平台通知结果
                sms.notification_results = result.to_notification_results()

                if result.any_success:
                    logger.info("案件群聊通知成功: SMS ID=%s, 成功平台=%s", sms.id, result.successful_platforms)
                else:
                    error_detail = "; ".join(f"{r.platform}: {r.error}" for r in result.attempts if not r.success)
                    logger.error("案件群聊通知失败: SMS ID=%s, 原因: %s", sms.id, error_detail)
            else:
                error_detail = "短信未绑定案件，无法发送群聊通知"
                logger.warning("%s: SMS ID=%s", error_detail, sms.id)
                sms.notification_results = {"none": {"success": False, "error": error_detail}}

            # 判断最终状态：检查 notification_results 中是否有任何平台成功
            notification_results = sms.notification_results or {}
            any_platform_success = any(
                v.get("success", False) for v in notification_results.values() if isinstance(v, dict)
            )

            if any_platform_success:
                sms.status = CourtSMSStatus.COMPLETED
                logger.info("案件群聊通知发送成功，短信处理完成: SMS ID=%s", sms.id)
            elif notification_is_optional:
                sms.status = CourtSMSStatus.COMPLETED
                sms.error_message = "案件群聊通知发送失败（不影响文书归档）"
                logger.warning("案件群聊通知发送失败，但文书已归档，短信标记为完成: SMS ID=%s", sms.id)
            else:
                sms.status = CourtSMSStatus.FAILED
                sms.error_message = "案件群聊通知发送失败"
                logger.error("案件群聊通知发送失败，短信标记为失败: SMS ID=%s", sms.id)

            sms.save()
            return sms

        except Exception as e:
            logger.error("案件群聊通知发送失败: SMS ID=%s, 错误: %s", sms.id, e)
            sms.notification_results = sms.notification_results or {}
            sms.notification_results["_exception"] = {"success": False, "error": str(e)}
            if sms.case:
                sms.status = CourtSMSStatus.COMPLETED
                sms.error_message = f"案件群聊通知发送失败（不影响文书归档）: {e!s}"
            else:
                sms.status = CourtSMSStatus.FAILED
                sms.error_message = f"案件群聊通知发送失败: {e!s}"
            sms.save()
            return sms
