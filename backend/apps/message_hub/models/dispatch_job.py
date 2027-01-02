"""DispatchJob & DispatchFollowUp — 统一机器人分诊与长周期跟进编排台账。

设计原则（收编而非推翻旧表）：
- ``ReturnedFiling`` / ``InboxArchive`` / ``InvoiceIntake`` / ``ExpressQueryTask`` 保留为各领域专业详情表；
- ``DispatchJob`` 负责「每条来件只看一次、唯一分诊归属、留痕视觉信号与人工拍板/改判」；
- ``DispatchFollowUp`` 负责长周期异步跟进（如寄出后延时查顺丰/EMS 签收并回填物流 PDF）。
"""

from __future__ import annotations

from typing import ClassVar

from django.conf import settings
from django.db import models


class DispatchJob(models.Model):
    """统一分诊与派单主表。"""

    class Intent(models.TextChoices):
        INVOICE_BYPASS = "invoice_bypass", "发票直通拦截"
        COURT_NOTICE = "court_notice", "法院送达/短信"
        SCAN_OUT_MAIL = "scan_out_mail", "寄出留痕"
        FIRM_STAMPED_ARCHIVE = "firm_stamped_archive", "盖章定稿"
        SCAN_IN_RAW = "scan_in_raw", "收到仅留底"
        SCAN_IN_FILING = "scan_in_filing", "收到立案材料"
        ANOMALY_HYBRID = "anomaly_hybrid", "信号冲突待拍板"
        UNCLASSIFIED = "unclassified", "待人工分类"

    class Status(models.TextChoices):
        TRIAGED = "triaged", "已分诊"
        WAITING_HUMAN = "waiting_human", "待拍板"
        RUNNING = "running", "执行中"
        WAITING_FOLLOWUP = "waiting_followup", "跟进中"
        DONE = "done", "已完成"
        FAILED = "failed", "失败"
        IGNORED = "ignored", "已忽略"

    class TargetKind(models.TextChoices):
        CASE = "case", "案件"
        CONTRACT = "contract", "常法/委托合同"
        MULTI = "multi", "多项目"
        UNASSIGNED = "unassigned", "未归属"

    inbox_message = models.ForeignKey(
        "message_hub.InboxMessage",
        on_delete=models.CASCADE,
        related_name="dispatch_jobs",
        verbose_name="收件箱消息",
    )
    part_index = models.IntegerField(default=0, verbose_name="附件序号")
    filename = models.CharField(max_length=255, blank=True, default="", verbose_name="附件文件名")
    page_count = models.PositiveIntegerField(default=0, verbose_name="总页数")
    dedupe_key = models.CharField(max_length=160, unique=True, verbose_name="幂等防重键")

    intent = models.CharField(
        max_length=32,
        choices=Intent.choices,
        default=Intent.UNCLASSIFIED,
        verbose_name="分诊意图",
    )
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.TRIAGED,
        verbose_name="执行状态",
    )
    confidence = models.FloatField(default=0.0, verbose_name="置信度")
    signals = models.JSONField(default=dict, blank=True, verbose_name="正交识别特征")
    conflict_flags = models.JSONField(default=list, blank=True, verbose_name="信号冲突标记")
    reason = models.CharField(max_length=500, blank=True, default="", verbose_name="分诊简述")
    sampled_pages = models.JSONField(
        default=list,
        blank=True,
        verbose_name="采样关键页",
        help_text="每项 {page, label, highlight_box}，供前端 PDF 预览直达",
    )

    target_kind = models.CharField(
        max_length=16,
        choices=TargetKind.choices,
        default=TargetKind.UNASSIGNED,
        verbose_name="目标类型",
    )
    case_id = models.BigIntegerField(null=True, blank=True, verbose_name="案件 ID")
    contract_id = models.BigIntegerField(null=True, blank=True, verbose_name="合同/项目 ID")
    target_name = models.CharField(max_length=255, blank=True, default="", verbose_name="目标项目/案件名")
    candidates = models.JSONField(default=list, blank=True, verbose_name="候选项目列表")

    folder_path = models.CharField(max_length=1024, blank=True, default="", verbose_name="主落盘目录")
    dest_paths = models.JSONField(default=list, blank=True, verbose_name="全部落盘路径清单")
    files = models.JSONField(default=list, blank=True, verbose_name="已写入文件名")

    handler_key = models.CharField(max_length=64, blank=True, default="", verbose_name="执行剧本键")
    handler_ref_id = models.BigIntegerField(null=True, blank=True, verbose_name="下游专业台账 ID")

    human_override_intent = models.CharField(
        max_length=32,
        blank=True,
        default="",
        verbose_name="人工改判意图",
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="decided_dispatch_jobs",
        verbose_name="拍板人",
    )
    decided_at = models.DateTimeField(null=True, blank=True, verbose_name="拍板时间")
    error = models.TextField(blank=True, default="", verbose_name="失败原因")

    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        verbose_name = "统一分诊派单"
        verbose_name_plural = "统一分诊派单"
        ordering: ClassVar = ["-created_at"]
        indexes: ClassVar = [
            models.Index(fields=["status", "-created_at"]),
            models.Index(fields=["intent", "-created_at"]),
            models.Index(fields=["inbox_message"]),
        ]

    @property
    def effective_intent(self) -> str:
        """生效意图（有人工改判取改判值，否则取自动分诊值）。"""
        return self.human_override_intent or self.intent

    @property
    def ui_bucket(self) -> str:
        """映射到首页分诊中枢的 4 个前台页签（发票直通归 bypass，不在前台展示）。"""
        if self.status == self.Status.WAITING_HUMAN:
            return "waiting_human"
        eff = self.effective_intent
        if eff in (self.Intent.INVOICE_BYPASS, self.Intent.COURT_NOTICE):
            return "bypass"
        if eff == self.Intent.SCAN_OUT_MAIL:
            return "outbound"
        if eff == self.Intent.FIRM_STAMPED_ARCHIVE:
            return "stamped"
        if eff in (self.Intent.SCAN_IN_RAW, self.Intent.SCAN_IN_FILING):
            return "inbound"
        return "waiting_human"

    def __str__(self) -> str:
        return f"[{self.get_status_display()}] {self.filename or f'msg#{self.inbox_message_id}'} -> {self.effective_intent}"


class DispatchFollowUp(models.Model):
    """分诊任务派生的长周期跟进项（快递签收巡检、待补单号等）。"""

    class Kind(models.TextChoices):
        FILL_TRACKING_NO = "fill_tracking_no", "待补运单号"
        EXPRESS_POLL = "express_poll", "快递签收追踪"
        EXPRESS_LOGIN_SCAN = "express_login_scan", "快递扫码登录"
        MANUAL_REVIEW = "manual_review", "人工复核"

    class Status(models.TextChoices):
        PENDING = "pending", "待执行"
        WAITING_HUMAN = "waiting_human", "待人工"
        SCHEDULED = "scheduled", "已排期"
        RUNNING = "running", "执行中"
        DONE = "done", "已完成"
        CANCELLED = "cancelled", "已取消"

    parent_job = models.ForeignKey(
        DispatchJob,
        on_delete=models.CASCADE,
        related_name="follow_ups",
        verbose_name="所属分诊单",
    )
    kind = models.CharField(max_length=32, choices=Kind.choices, verbose_name="跟进类型")
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.PENDING, verbose_name="状态")
    next_run_at = models.DateTimeField(null=True, blank=True, verbose_name="下次执行时间")
    attempts = models.PositiveIntegerField(default=0, verbose_name="已尝试次数")
    payload = models.JSONField(default=dict, blank=True, verbose_name="跟进载荷")
    last_error = models.TextField(blank=True, default="", verbose_name="最近错误")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        verbose_name = "分诊派生跟进"
        verbose_name_plural = "分诊派生跟进"
        ordering: ClassVar = ["-created_at"]
        indexes: ClassVar = [
            models.Index(fields=["status", "next_run_at"]),
            models.Index(fields=["parent_job"]),
        ]

    def __str__(self) -> str:
        return f"[{self.get_status_display()}] {self.get_kind_display()} (job#{self.parent_job_id})"
