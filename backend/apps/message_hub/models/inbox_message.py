"""InboxMessage — 统一消息模型。"""

from __future__ import annotations

from typing import Any, ClassVar

from django.conf import settings
from django.contrib.postgres.indexes import GinIndex
from django.db import models


def _safe_int(value: Any, default: int = -1) -> int:
    """安全转换为 int，失败返回 default。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class UrgencyTag(models.TextChoices):
    """收件箱消息结构化紧急标签（拉取时按正文语义打标；空串 = 无）。"""

    FILING_CORRECTION = "filing_correction", "立案退回补正"


class InboxMessage(models.Model):
    """统一收件箱消息，来自各数据源的消息聚合到此表。"""

    source = models.ForeignKey(
        "message_hub.MessageSource",
        on_delete=models.CASCADE,
        related_name="messages",
        verbose_name="来源",
    )
    # 原始消息 ID（IMAP UID / 平台消息 ID），用于去重
    message_id = models.CharField(max_length=512, verbose_name="原始消息 ID")

    subject = models.CharField(max_length=512, blank=True, verbose_name="主题")
    sender = models.CharField(max_length=512, blank=True, verbose_name="发件人")
    received_at = models.DateTimeField(verbose_name="接收时间")

    body_text = models.TextField(blank=True, verbose_name="正文（纯文本）")
    body_html = models.TextField(blank=True, verbose_name="正文（HTML）")

    # 结构化紧急标签（当前由一张网站内消息拉取器写入）：正文含「退回补充材料 /
    # 待补正 / 不予立案」→ filing_correction，前端据此置顶红色警示并在菜单栏
    # 角标给高优权重；空串 = 无。放显式字段而不是搜索关键词，避免列表要扫正文。
    urgency_tag = models.CharField(
        max_length=32,
        choices=UrgencyTag.choices,
        blank=True,
        default="",
        verbose_name="紧急标签",
    )

    has_attachments = models.BooleanField(default=False, verbose_name="有附件")
    # [{"filename": "xxx.pdf", "original_filename": "xxx.pdf", "custom_filename": "新名字.pdf", "size": 12345, "content_type": "application/pdf", "part_index": 0}]
    attachments_meta = models.JSONField(default=list, verbose_name="附件元信息")

    # 前端材料预处理进行中的拆分草稿（纯 UI 状态，语义由前端定义）
    draft_state = models.JSONField(default=dict, blank=True, verbose_name="拆分草稿")

    # 手动上传来源记录上传律师；外部拉取消息无上传人
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="uploaded_inbox_messages",
        verbose_name="上传人",
    )
    # 客户链接上传的包指向来源链接（归属=链接创建律师，项目绑定徽标/归案预选用）
    upload_link = models.ForeignKey(
        "message_hub.ClientUploadLink",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="messages",
        verbose_name="来源上传链接",
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name="入库时间")

    # 读过时间（null = 未读）。放在模型字段而不是 draft_state JSON 里，原因：
    # draft_state 的语义由材料预处理（前端）定义，且只有 manual_upload 会写；
    # 收件箱 338 条里绝大多数来自一张网 / IMAP，若把已读塞进 draft_state，
    # 那两类永远读不到自己的已读态，未读计数也就恒等于总量。见 migrations/0017。
    read_at = models.DateTimeField(null=True, blank=True, verbose_name="首次阅读时间")

    # 是否已「转材料包」：非 manual_upload 消息经转换链路生成 manual_upload 后，
    # 原消息指向新包。收件箱据此展示「已转」并直达材料预处理，避免重复转换。
    converted_message = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="converted_from",
        verbose_name="转换生成的材料包",
    )

    class Meta:
        verbose_name = "收件箱消息"
        verbose_name_plural = "收件箱消息"
        ordering: ClassVar = ["-received_at"]
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["source", "message_id"], name="uniq_inbox_message_source_msgid"),
        ]
        indexes: ClassVar = [
            models.Index(fields=["source", "-received_at"]),
            # 搜索路径 subject/sender/body_text 均为 icontains（全表扫），
            # pg_trgm GIN 让 LIKE '%kw%' 走索引，消息量增长后保持搜索延迟稳定。
            # 三列独立索引：OR 组合查询（Q(subject)|Q(sender)|Q(body)）可各取 bitmap 再合并。
            GinIndex(fields=["subject"], name="inbox_msg_subject_trgm", opclasses=["gin_trgm_ops"]),
            GinIndex(fields=["sender"], name="inbox_msg_sender_trgm", opclasses=["gin_trgm_ops"]),
            GinIndex(fields=["body_text"], name="inbox_msg_body_trgm", opclasses=["gin_trgm_ops"]),
            # 未读筛选（read_at IS NULL）与收件箱默认视图：部分索引只收未读行，
            # 随读过的消息增长不膨胀
            models.Index(
                fields=["-received_at"],
                name="inbox_msg_unread_recent",
                condition=models.Q(read_at__isnull=True),
            ),
        ]

    def get_public_attachments_meta(self) -> list[dict[str, Any]]:
        """返回对外展示可用的附件元信息（去除本地路径与源下载链接等敏感字段）。"""
        public_items: list[dict[str, Any]] = []
        if not isinstance(self.attachments_meta, list):
            return public_items

        for item in self.attachments_meta:
            if not isinstance(item, dict) or item.get("is_inline"):
                continue

            filename = str(item.get("filename") or item.get("original_filename") or "").strip()
            if not filename:
                part_idx = _safe_int(item.get("part_index", -1))
                filename = f"attachment_{part_idx if part_idx >= 0 else 0}"

            size = _safe_int(item.get("size", 0), default=0)
            part_index = _safe_int(item.get("part_index", -1))
            page_count = _safe_int(item.get("page_count", 0), default=0)

            # 「转材料包时这份附件被跳过」的对外投影。
            #
            # 只放**异常类名**（`reason` 冒号前那一段），不放出消息体：取回失败的消息里
            # 常带着签名下载地址与本地路径，而这是发给浏览器的字段。律师只需要知道
            # 「这份没进来、是哪一类失败」，具体堆栈留在服务端日志里。
            skip = item.get("convert_skipped")
            skip_public: dict[str, str] | None = None
            if isinstance(skip, dict) and skip:
                reason = str(skip.get("reason") or "")
                code = reason.split(":", 1)[0].strip() or "unknown"
                skip_public = {"at": str(skip.get("at") or ""), "code": code}

            public_items.append(
                {
                    "filename": filename,
                    "original_filename": str(item.get("original_filename") or filename),
                    "custom_filename": str(item.get("custom_filename") or "") or None,
                    "size": max(size, 0),
                    "content_type": str(item.get("content_type") or "application/octet-stream"),
                    "part_index": part_index,
                    "page_count": page_count if page_count > 0 else None,
                    "expanded_from": str(item.get("expanded_from") or "") or None,
                    # 内容指纹：前端拿它判断「这是不是同一个文件」，决定能否复用上次识别。
                    # 只给 sha256 十六进制串，不含任何路径。缺省 null（老数据没有这一项）。
                    "sha256": str(item.get("sha256") or "") or None,
                    "convert_skipped": skip_public,
                }
            )

        return public_items

    def __str__(self) -> str:
        return f"[{self.source.display_name}] {self.subject or '(无主题)'}"
