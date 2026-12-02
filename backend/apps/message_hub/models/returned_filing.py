"""ReturnedFiling — 回传件（客户盖章后扫描件）自动归位的台账。"""

from __future__ import annotations

from typing import ClassVar

from django.db import models


class ReturnedFiling(models.Model):
    """一条收件箱消息的回传件被切成单份、认案、归档到案件文件夹的结果。

    **为什么是 FK 而不是 OneToOne**：认案与落盘都会失败（认不出案件、案件没绑文件夹、
    附件取不到），失败也必须留痕；OneToOne 会让同一条消息的第二次尝试在写台账时撞唯一
    约束，把「重试」变成「先去 admin 手工删掉那条记录」。FK 下每次尝试各是一条历史，
    读方按 ``status`` 取最新那条。

    **为什么 case_id / contract_id 是裸 BigIntegerField 而不是外键**：台账的用途是「这封
    邮件里的回传件最后去了哪个案件 / 哪个项目」，它必须能在案件或合同被删之后仍然看得
    懂。外键会在删除时被 CASCADE 连带抹掉（等于把审计线索一起删了），SET_NULL 又同样丢
    信息；要保留的是「当时认到了哪个目标」，所以连同名字快照一起存下来。

    **为什么目标分两类**：库里「案件」与「委托合同（项目）」是两张表，而非诉专项
    （``case_type=special``，例如「发律师函」）**只有合同、没有案件**。归位曾经只认案件，
    于是这类项目寄回来的盖章件 100% 认不出——不是猜错，是这条链路上根本没有那个实体。
    """

    class Status(models.TextChoices):
        FILED = "filed", "已归位"
        NEEDS_CONFIRM = "needs_confirm", "待确认"
        FAILED = "failed", "失败"

    class TargetKind(models.TextChoices):
        """归位目标的实体类型。空串 = 还没认出来（历史行也全是空串）。"""

        CASE = "case", "案件"
        CONTRACT = "contract", "项目（委托合同）"

    class MatchedBy(models.TextChoices):
        CASE_NUMBER = "case_number", "案号命中"
        PARTY = "party", "当事人命中"
        CONTRACT_PARTY = "contract_party", "项目当事人命中"
        CONTRACT_NAME = "contract_name", "项目名命中"
        NONE = "none", "未命中"

    class ReviewReason(models.TextChoices):
        """为什么停在「待确认」——三种缘由对人的处置完全不同，不能混成一句话。

        - ``target_not_found``：真的没认出是哪个案件/项目；
        - ``ambiguous_target``：认出了好几个，猜一个会把材料塞进别人卷宗；
        - ``version_drift``：**认出来了，但盖章件与卷宗里的当前版本对不上**
          （客户盖的是旧版）。这一档以前不存在，于是它要么被当新文书静默落盘，
          要么被含糊地报成「认不出案件」——两种都让人查错方向。
        """

        TARGET_NOT_FOUND = "target_not_found", "认不出案件或项目"
        AMBIGUOUS_TARGET = "ambiguous_target", "多个候选，等你指定"
        VERSION_DRIFT = "version_drift", "盖章件与卷宗版本不一致"

    inbox_message = models.ForeignKey(
        "message_hub.InboxMessage",
        on_delete=models.CASCADE,
        related_name="returned_filings",
        verbose_name="收件箱消息",
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        # 默认「待确认」而不是「已归位」：任何没有显式写状态的行都不可能声称文件已落盘。
        default=Status.NEEDS_CONFIRM,
        verbose_name="状态",
    )
    target_kind = models.CharField(
        max_length=8,
        choices=TargetKind.choices,
        blank=True,
        default="",
        verbose_name="目标类型",
    )
    case_id = models.BigIntegerField(null=True, blank=True, verbose_name="案件 ID")
    contract_id = models.BigIntegerField(null=True, blank=True, verbose_name="项目（委托合同）ID")
    # 语义自 2026-12-02 起扩成「目标名称」：`target_kind=contract` 时它存的是合同名。
    # 不改列名是为了不动历史行与前端已有的 `case_name` 读取点（改名的收益只是好看，
    # 代价是一次全院迁移 + 前后端同步改）。
    case_name = models.CharField(max_length=255, blank=True, default="", verbose_name="目标名称（案件名/项目名）")
    matched_by = models.CharField(
        max_length=24,
        choices=MatchedBy.choices,
        default=MatchedBy.NONE,
        verbose_name="认案依据",
    )
    review_reason = models.CharField(
        max_length=24,
        choices=ReviewReason.choices,
        blank=True,
        default="",
        verbose_name="待确认缘由",
    )
    folder_path = models.CharField(max_length=1024, blank=True, default="", verbose_name="落地目录")
    files = models.JSONField(default=list, blank=True, verbose_name="已写入文件名")
    segments = models.JSONField(
        default=list,
        blank=True,
        verbose_name="分段摘要",
        help_text="每项 {order, page_start, page_end, label}；人工确认靠它重放切份",
    )
    candidates = models.JSONField(
        default=list,
        blank=True,
        verbose_name="案件候选",
        help_text="每项 {case_id, name, reason, score}；人工确认时按它点",
    )
    version_findings = models.JSONField(
        default=list,
        blank=True,
        verbose_name="版本差异",
        help_text="每项 {label, code, title, severity, expected, actual}；`review_reason=version_drift` 时才有内容",
    )
    error = models.TextField(blank=True, default="", verbose_name="失败原因")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")

    class Meta:
        verbose_name = "回传件归位台账"
        verbose_name_plural = "回传件归位台账"
        ordering: ClassVar = ["-created_at"]
        indexes: ClassVar = [
            models.Index(fields=["inbox_message"]),
        ]

    @property
    def target_id(self) -> int | None:
        """本次归位目标的主键（按 ``target_kind`` 取 case_id 或 contract_id）。"""
        if self.target_kind == self.TargetKind.CONTRACT:
            return self.contract_id
        if self.target_kind == self.TargetKind.CASE:
            return self.case_id
        return None

    def __str__(self) -> str:
        return f"[{self.get_status_display()}] {self.case_name or self.folder_path or '(未归位)'}"
