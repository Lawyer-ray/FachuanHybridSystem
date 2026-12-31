"""法院短信相关模型"""

# mypy: ignore-errors

from __future__ import annotations

from typing import ClassVar

from django.conf import settings
from django.contrib.postgres.indexes import GinIndex
from django.db import models
from django.db.models import Q


class CourtSMSStatus(models.TextChoices):
    """短信处理状态"""

    PENDING = "pending", "待处理"
    PARSING = "parsing", "解析中"
    DOWNLOADING = "downloading", "下载中"
    DOWNLOAD_FAILED = "download_failed", "下载失败"
    MATCHING = "matching", "匹配中"
    PENDING_MANUAL = "pending_manual", "待人工处理"
    RENAMING = "renaming", "重命名中"
    NOTIFYING = "notifying", "通知中"
    COMPLETED = "completed", "已完成"
    FAILED = "failed", "处理失败"


class CourtSMSSource(models.TextChoices):
    """短信来源通道。

    为什么要单列：同一条法院短信可能从五条路进来（手机转发器 / 网页手工提交 /
    收件箱桥接 / 客户转交材料 / 手机号代收），而历史弹窗与 admin 需要能把它们分开看：
    - 手机转发器可能把**非法院**短信（测试短信、验证码）一起送进来，需要能筛掉；
    - 排查「为什么这条没自动归档」时，第一件事就是确认它从哪条通道进来；
    - 仲裁等其他机构的短信同样从转发器进来，来源是一期区分它们的最低成本手段。

    ``COURT_COLLECT``（2026-12-05）是「短信 + 手机号后四位」那条路：正文就是短信原文，
    但文书是系统拿后四位过了一趟法院身份核验才取到的。单列一个来源是因为排查时
    要知道「这条是谁取的、怎么过的核验」，而不是靠猜。
    """

    COURT_SMS = "court_sms", "网页提交"
    DEVICE_FORWARDER = "device_forwarder", "手机转发器"
    INBOX = "inbox", "收件箱桥接"
    MATERIALS = "materials", "客户转交材料"
    COURT_COLLECT = "court_collect", "手机号后四位代收"


class CourtSMSType(models.TextChoices):
    """短信类型"""

    DOCUMENT_DELIVERY = "document_delivery", "文书送达"
    INFO_NOTIFICATION = "info_notification", "信息通知"
    FILING_NOTIFICATION = "filing_notification", "立案通知"


class CourtSMS(models.Model):
    """法院短信记录"""

    id: int
    # 原始内容
    content = models.TextField(verbose_name="短信内容")
    received_at = models.DateTimeField(verbose_name="收到时间")

    # 解析结果
    sms_type = models.CharField(
        max_length=32, choices=CourtSMSType.choices, blank=True, default="", verbose_name="短信类型"
    )
    download_links = models.JSONField(default=list, verbose_name="下载链接列表")
    case_numbers = models.JSONField(default=list, verbose_name="案号列表")
    party_names = models.JSONField(default=list, verbose_name="当事人名称列表")
    document_file_paths = models.JSONField(default=list, verbose_name="文书文件路径列表")
    delivery_event_id = models.CharField(
        max_length=128,
        null=True,
        blank=True,
        db_index=True,
        verbose_name="送达事件标识",
    )
    delivery_event_key = models.CharField(
        max_length=64,
        null=True,
        blank=True,
        db_index=True,
        verbose_name="送达事件去重键",
    )
    # 来源溯源：哪条通道送进来的 + 原始发送方号码（仅设备通道有）。
    # sender 加索引是为了「按某个法院号码排查漏转」和「一键清理某来源的垃圾短信」。
    source_channel = models.CharField(
        max_length=32,
        choices=CourtSMSSource.choices,
        blank=True,
        default=CourtSMSSource.COURT_SMS,
        verbose_name="来源通道",
    )
    sender = models.CharField(max_length=64, blank=True, default="", db_index=True, verbose_name="发送方号码")
    device_mark = models.CharField(max_length=64, blank=True, default="", verbose_name="来源设备")

    # 收件箱桥接溯源：一张网 / IMAP 消息提交进短信流程时回指 InboxMessage.pk。
    # 不用 FK——inbox 消息可硬删，这里只做历史指针与幂等键，查找侧容忍消息已删。
    inbox_message_id = models.PositiveBigIntegerField(
        null=True, blank=True, db_index=True, verbose_name="来源收件箱消息 ID"
    )

    # 处理状态
    status = models.CharField(
        max_length=32, choices=CourtSMSStatus.choices, default=CourtSMSStatus.PENDING, verbose_name="处理状态"
    )
    error_message = models.TextField(blank=True, default="", verbose_name="错误信息")
    retry_count = models.IntegerField(default=0, verbose_name="重试次数")

    # 归属：谁提交/创建了这条短信。未绑案时仅管理员或创建人本人可读。
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="court_sms_created",
        verbose_name="创建人",
    )

    # 关联
    scraper_task = models.ForeignKey(
        "automation.ScraperTask",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="court_sms_records",
        verbose_name="下载任务",
    )
    case = models.ForeignKey(
        "cases.Case",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="court_sms_records",
        verbose_name="关联案件",
    )
    case_log = models.ForeignKey(
        "cases.CaseLog",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="court_sms_records",
        verbose_name="案件日志",
    )

    # 飞书通知（保留字段，向后兼容）
    feishu_sent_at = models.DateTimeField(null=True, blank=True, verbose_name="飞书发送时间")
    feishu_error = models.TextField(blank=True, default="", verbose_name="飞书发送错误")

    # 多平台通知结果
    notification_results = models.JSONField(null=True, blank=True, default=None, verbose_name="多平台通知结果")

    # 时间戳
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "automation"
        verbose_name = "法院短信"
        verbose_name_plural = "法院短信"
        ordering: ClassVar = ["-received_at"]
        indexes: ClassVar = [
            models.Index(fields=["status", "-received_at"]),
            models.Index(fields=["sms_type"]),
            # case 为 FK 自带索引，勿重复声明
            # 全局搜索 content__icontains 走 trigram（短信正文模糊检索）
            GinIndex(fields=["content"], name="courtsms_content_trgm", opclasses=["gin_trgm_ops"]),
        ]
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["delivery_event_key"],
                condition=Q(delivery_event_key__isnull=False) & ~Q(delivery_event_key=""),
                name="uniq_courtsms_delivery_event_key",
            ),
            # 一条收件箱消息最多进一次短信流程（并发重复提交的兜底；软引用为空的存量行不参与）
            models.UniqueConstraint(
                fields=["inbox_message_id"],
                condition=Q(inbox_message_id__isnull=False),
                name="uniq_courtsms_inbox_message",
            ),
        ]

    def __str__(self) -> str:
        return "短信 #{} - {} - {}".format(self.id, self.get_sms_type_display() or "未分类", self.get_status_display())
