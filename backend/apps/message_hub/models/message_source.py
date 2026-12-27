"""MessageSource — 消息来源配置。"""

from __future__ import annotations

from typing import ClassVar

from django.db import models


class SourceType(models.TextChoices):
    IMAP = "imap", "IMAP 邮箱"
    MANUAL_UPLOAD = "manual_upload", "前端手动上传"
    COURT = "court", "一张网"
    # 一张网站内消息（znxx）：立案审核 / 事项申请 / 阅卷申请 / 核实代理关系 / 沟通交流。
    # 与 COURT（送达 + 日程 + 通知统一通道）分开建源，便于只对站内消息打立案退回补正红灯。
    COURT_NOTICE = "court_notice", "一张网站内消息"
    CLIENT_UPLOAD = "client_upload", "客户链接上传"


class SyncStatus(models.TextChoices):
    PENDING = "pending", "待同步"
    RUNNING = "running", "同步中"
    SUCCESS = "success", "同步成功"
    FAILED = "failed", "同步失败"


class MailProtocol(models.TextChoices):
    AUTO = "auto", "自动选择（EWS / IMAP）"
    IMAP = "imap", "IMAP"
    EWS = "ews", "Exchange EWS"


class MessageSource(models.Model):
    """消息来源配置，关联 AccountCredential，描述如何拉取消息。"""

    credential = models.ForeignKey(
        "organization.AccountCredential",
        on_delete=models.CASCADE,
        related_name="message_sources",
        null=True,
        blank=True,
        verbose_name="账号凭证",
    )
    source_type = models.CharField(
        max_length=32,
        choices=SourceType.choices,
        default=SourceType.IMAP,
        verbose_name="来源类型",
    )
    display_name = models.CharField(max_length=128, verbose_name="显示名称")
    is_enabled = models.BooleanField(default=True, verbose_name="启用")
    poll_interval_minutes = models.PositiveIntegerField(default=30, verbose_name="轮询间隔（分钟）")
    sync_since = models.DateTimeField(verbose_name="同步起始时间", help_text="只拉取此时间之后的消息")
    auto_sms_since = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="自动提交短信流程起始时间",
        help_text="收到时间不早于该时刻的收件箱消息会自动提交到法院短信处理流程；留空=不自动",
    )
    auto_archive_root = models.CharField(
        max_length=512,
        blank=True,
        default="",
        verbose_name="自动归档根目录",
        help_text="附件自动归档到该本地文件夹下新建的子文件夹；留空=不自动",
    )
    auto_archive_since = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="自动归档起始时间",
        help_text="收到时间不早于该时刻的邮件才会自动归档；留空=不自动",
    )
    # 与 auto_archive_since 分开配：自动归档只是「把附件复制进本地文件夹」这个无害动作，
    # 而自动归位会**切分 + 认案 + 往案件卷宗写文件**。两者的开启时机要能分开控制，
    # 否则想试一下归位就必须先开归档。
    auto_case_file_since = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="自动归位起始时间",
        help_text="收到时间不早于该时刻的扫描件邮件会自动认案并归档到案件文件夹；留空=不自动",
    )
    # 同样与前两个起点分开配：自动转材料包会在收件箱里**新建一条材料包**并复制附件
    # 字节，它不落案件卷宗、也不认案，想试的代价最小，不该被归位的开关绑住。
    auto_convert_since = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="自动转材料包起始时间",
        help_text="收到时间不早于该时刻、附件已在本地的邮箱邮件会自动转成材料包；留空=不自动",
    )

    # 邮件协议与连接参数（IMAP / Exchange EWS）
    mail_protocol = models.CharField(
        max_length=16,
        choices=MailProtocol.choices,
        default=MailProtocol.IMAP,
        verbose_name="邮件协议",
    )
    imap_host = models.CharField(
        max_length=255,
        blank=True,
        verbose_name="IMAP 主机",
    )
    imap_port = models.PositiveIntegerField(
        default=993,
        verbose_name="IMAP 端口",
    )
    imap_use_ssl = models.BooleanField(
        default=True,
        verbose_name="使用 SSL/TLS",
        help_text="关闭时使用 STARTTLS（如 143 端口）",
    )
    imap_account = models.CharField(
        max_length=255,
        blank=True,
        verbose_name="IMAP 账号",
    )
    ews_url = models.CharField(
        max_length=512,
        blank=True,
        default="",
        verbose_name="Exchange EWS 地址",
        help_text="留空按主机自动推断 https://<host>/EWS/Exchange.asmx",
    )
    watched_folders = models.JSONField(
        default=list,
        blank=True,
        verbose_name="监听文件夹",
        help_text="留空默认仅 INBOX，如 ['INBOX', '法院通知']",
    )
    last_synced_uid = models.PositiveIntegerField(null=True, blank=True, verbose_name="最后同步 UID")
    imap_uid_validity = models.PositiveIntegerField(null=True, blank=True, verbose_name="IMAP UIDVALIDITY")
    sync_cursor = models.JSONField(
        default=dict,
        blank=True,
        verbose_name="协议增量游标",
        help_text="按文件夹存 UID 水位 / UIDVALIDITY / EWS SyncState",
    )
    failed_uids = models.JSONField(
        default=list,
        blank=True,
        verbose_name="待重试失败消息",
        help_text="记录单封偶发失败的 UID/ItemId 及重试次数，不因推进水位永久丢信",
    )

    # 发件人过滤（邮箱或名称，每行一个，大小写不敏感）
    sender_whitelist = models.TextField(
        blank=True,
        verbose_name="只同步这些发件人",
    )
    sender_blacklist = models.TextField(
        blank=True,
        verbose_name="不同步这些发件人",
    )

    last_sync_at = models.DateTimeField(null=True, blank=True, verbose_name="最后同步时间")
    last_sync_status = models.CharField(
        max_length=16,
        choices=SyncStatus.choices,
        default=SyncStatus.PENDING,
        verbose_name="同步状态",
    )
    last_sync_error = models.TextField(blank=True, verbose_name="同步错误信息")
    last_sync_new_count = models.PositiveIntegerField(default=0, verbose_name="最近同步新增数")
    last_sync_duration_ms = models.PositiveIntegerField(default=0, verbose_name="最近同步耗时（毫秒）")
    consecutive_failures = models.PositiveIntegerField(default=0, verbose_name="连续失败次数")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")

    class Meta:
        verbose_name = "消息来源"
        verbose_name_plural = "消息来源"
        ordering: ClassVar = ["-created_at"]
        indexes: ClassVar = [
            models.Index(fields=["source_type"]),
        ]

    def __str__(self) -> str:
        return f"{self.display_name} ({self.source_type})"
