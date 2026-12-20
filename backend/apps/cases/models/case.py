"""Module for case."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any, ClassVar

from django.contrib.postgres.indexes import GinIndex, OpClass
from django.db import models
from django.db.models.functions import Upper
from django.utils.translation import gettext_lazy as _
from simple_history.models import HistoricalRecords

from apps.core.filesystem.upload_paths import DatedUUIDPath, MediaEntity
from apps.core.models.enums import AuthorityType, CaseStage, CaseStatus, SimpleCaseType

if TYPE_CHECKING:
    from django.db.models.fields.related_descriptors import RelatedManager

    from apps.contacts.models import CaseContact

    from .chat import CaseChat, ChatAuditLog
    from .log import CaseLog
    from .material import CaseFolderBinding, CaseMaterial, CaseMaterialGroupOrder
    from .party import CaseAccessGrant, CaseAssignment, CaseParty
    from .template_binding import CaseTemplateBinding


class Case(models.Model):
    id: int
    contract = models.ForeignKey(
        # PROTECT：删除合同不得静默级联抹掉案件及其日志、附件、证据、提醒（业务数据），
        # 须先处理案件后再删合同（delete_contract 服务层同样阻断）
        "contracts.Contract",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="cases",
        verbose_name=_("关联合同"),
    )
    is_filed = models.BooleanField(default=False, verbose_name=_("是否已建档"))
    filing_number = models.CharField(
        max_length=50,
        blank=True,
        null=True,
        unique=True,
        verbose_name=_("建档编号"),
        help_text=_("格式: {年份}_{案件类型}_{AJ}_{序号}"),
    )
    name = models.CharField(max_length=255, verbose_name=_("案件名称"))
    status = models.CharField(
        max_length=32, choices=CaseStatus.choices, default=CaseStatus.ACTIVE, verbose_name=_("案件状态")
    )
    start_date = models.DateField(default=date.today, verbose_name=_("收案日期"))
    effective_date = models.DateField(blank=True, null=True, verbose_name=_("生效日期"))
    specified_date = models.DateField(blank=True, null=True, verbose_name=_("指定日期"))
    cause_of_action = models.CharField(max_length=128, blank=True, default="", verbose_name=_("案由"))
    target_amount = models.DecimalField(
        max_digits=14, decimal_places=2, blank=True, null=True, verbose_name=_("涉案金额")
    )
    preservation_amount = models.DecimalField(
        max_digits=14, decimal_places=2, blank=True, null=True, verbose_name=_("财产保全金额")
    )
    case_type = models.CharField(
        max_length=32,
        choices=SimpleCaseType.choices,
        default=SimpleCaseType.CIVIL,
        blank=True,
        verbose_name=_("案件类型"),
    )
    current_stage = models.CharField(
        max_length=64, choices=CaseStage.choices, blank=True, default="", verbose_name=_("当前阶段")
    )
    previous_case = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="next_cases",
        verbose_name=_("前序案件"),
    )
    yz_wid = models.CharField(
        max_length=64,
        blank=True,
        default="",
        db_index=True,
        verbose_name=_("一张网ID"),
        help_text=_("全国法院一张网案件标识（ajbh），用于从一张网同步案号与审判组织成员"),
    )
    # 案组：把「同一桩事儿」的多个 Case 串在一起（一审/二审/执行各自是独立 Case）。
    #
    # 为什么不用 FK 建 CaseGroup 表：
    #   绝大多数委托只有一桩事儿，建表+关联会让每次建案都要先建组，成本大于收益；
    #   group_key 是「同 key 即同组」的约定，单案场景留空即可（全部归到默认组），
    #   将来若要升级成实体表（需要组级字段如组名审批、组级期限），
    #   可以用 group_key 做数据迁移的来源，不会白做。
    group_key = models.CharField(
        max_length=64,
        blank=True,
        default="",
        db_index=True,
        verbose_name=_("案组标识"),
        help_text=_("同 key 视为同一案组（一案多审级、系列案）。单案留空。"),
    )
    group_name = models.CharField(
        max_length=255,
        blank=True,
        default="",
        verbose_name=_("案组名称"),
        help_text=_("系列案时的子案名，如「某某诉某某买卖合同纠纷」；单案留空。"),
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("创建时间"))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_("更新时间"))

    history = HistoricalRecords()

    if TYPE_CHECKING:
        case_numbers: RelatedManager[CaseNumber]
        supervising_authorities: RelatedManager[SupervisingAuthority]
        parties: RelatedManager[CaseParty]
        assignments: RelatedManager[CaseAssignment]
        access_grants: RelatedManager[CaseAccessGrant]
        logs: RelatedManager[CaseLog]
        chats: RelatedManager[CaseChat]
        chat_audit_logs: RelatedManager[ChatAuditLog]
        materials: RelatedManager[CaseMaterial]
        material_group_orders: RelatedManager[CaseMaterialGroupOrder]
        folder_binding: CaseFolderBinding
        template_bindings: RelatedManager[CaseTemplateBinding]

    class Meta:
        verbose_name = _("案件")
        verbose_name_plural = _("案件")
        # 注意：FK（contract）与 unique 字段（filing_number）自带索引，勿重复声明；
        # PG 可反向扫描单列索引，故只保留 start_date 一个方向
        indexes: ClassVar = [
            models.Index(fields=["is_filed"]),
            models.Index(fields=["start_date"]),
            models.Index(fields=["current_stage"]),
            models.Index(fields=["status"]),
            GinIndex(fields=["name"], name="cases_case_name_trgm", opclasses=["gin_trgm_ops"]),
            # icontains 在 PostgreSQL 上比较 UPPER(列::text)，列表的 OR 两侧都要能走索引。
            GinIndex(
                OpClass(Upper("name"), name="gin_trgm_ops"),
                OpClass(Upper("cause_of_action"), name="gin_trgm_ops"),
                name="cases_case_upper_trgm",
            ),
        ]
        constraints: ClassVar = [
            # NULL 不参与校验（PG check 约束对 NULL 放行）
            models.CheckConstraint(condition=models.Q(target_amount__gte=0), name="chk_case_target_amount_nonneg"),
        ]

    def __str__(self) -> str:
        return f"{self.name}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        # filing_number 是唯一字段：空值必须存 NULL 而不是 ''（PG 多 NULL 共存，
        # '' 会与存量空串互撞唯一约束）。同 Client.id_number 的既有范式
        if self.filing_number == "":
            self.filing_number = None
        super().save(*args, **kwargs)

    def clean(self) -> None:
        """
        基础数据验证
        复杂业务逻辑已移至 CaseService
        """
        from django.core.exceptions import ValidationError

        if self.current_stage:
            valid_stages = {c[0] for c in CaseStage.choices}
            if self.current_stage not in valid_stages:
                raise ValidationError({"current_stage": _("无效的案件阶段")})


class CaseFilingNumberSequence(models.Model):
    id: int
    year = models.IntegerField(unique=True, verbose_name=_("年份"))
    next_value = models.IntegerField(default=1, verbose_name=_("下一个序号"))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_("更新时间"))

    class Meta:
        verbose_name = _("案件建档编号序列")
        verbose_name_plural = _("案件建档编号序列")

        # year 已 unique=True，自带唯一索引

    def __str__(self) -> str:
        return f"{self.year}（下一个序号 {self.next_value}）"


class ExecutionYearDays(models.IntegerChoices):
    """利息计算年基准天数（数据库值不变，仅枚举化）"""

    DAYS_360 = 360, "360天"
    DAYS_365 = 365, "365天"
    ACTUAL = 0, "按实际天数"


class ExecutionDateInclusion(models.TextChoices):
    """利息计算起止日期计入方式（数据库值不变，仅枚举化）"""

    BOTH = "both", "起止日都计入"
    START_ONLY = "start_only", "仅计入起始日"
    END_ONLY = "end_only", "仅计入截止日"
    NEITHER = "neither", "起止日都不计入"


class CaseNumber(models.Model):
    # 枚举化前的历史常量别名（数据库值不变），消费方仍可 CaseNumber.YEAR_DAYS_CHOICES 引用
    YEAR_DAYS_CHOICES: ClassVar = ExecutionYearDays.choices
    DATE_INCLUSION_CHOICES: ClassVar = ExecutionDateInclusion.choices

    id: int
    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name="case_numbers", verbose_name=_("案件"))
    number = models.CharField(max_length=128, verbose_name=_("案号"))
    document_name = models.CharField(
        max_length=128,
        blank=True,
        default="",
        verbose_name=_("文书名称"),
        help_text=_("如：民事判决书、民事调解书、执行证书等"),
    )
    document_file = models.FileField(
        upload_to=DatedUUIDPath(MediaEntity.CASE_DOCUMENTS),
        blank=True,
        default="",
        verbose_name=_("裁判文书文件"),
        help_text=_("上传PDF格式的裁判文书，用于自动提取执行依据主文"),
    )
    document_content = models.TextField(
        blank=True,
        default="",
        verbose_name=_("执行依据主文"),
        help_text=_("从裁判文书自动提取的判决/调解主文内容"),
    )
    is_active = models.BooleanField(default=False, verbose_name=_("是否已生效"))
    execution_cutoff_date = models.DateField(
        blank=True,
        null=True,
        verbose_name=_("执行事项截止日"),
        help_text=_("申请执行事项中利息计算截至日期；为空时优先按案件“指定日期”计算，未填写指定日期时按当天计算"),
    )
    execution_paid_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=0,
        verbose_name=_("已付款金额"),
        help_text=_("用于按抵扣顺序重算未付款项，默认 0"),
    )
    execution_use_deduction_order = models.BooleanField(
        default=False,
        verbose_name=_("启用抵扣顺序"),
        help_text=_("启用后按文书条款中的抵扣顺序处理已付款"),
    )
    execution_year_days = models.PositiveSmallIntegerField(
        choices=ExecutionYearDays.choices,
        default=ExecutionYearDays.DAYS_360,
        verbose_name="年基准天数",
        help_text="利息计算参数：360 / 365 / 按实际天数",
    )
    execution_date_inclusion = models.CharField(
        max_length=16,
        choices=ExecutionDateInclusion.choices,
        default=ExecutionDateInclusion.BOTH,
        verbose_name="日期包含方式",
        help_text="利息计算参数：起止日期是否计入",
    )
    execution_manual_text = models.TextField(
        blank=True,
        default="",
        verbose_name=_("申请执行事项（手工最终文本）"),
        help_text=_("有值时模板生成优先使用该文本"),
    )
    remarks = models.TextField(blank=True, default="", verbose_name=_("备注"))
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("创建时间"))

    history = HistoricalRecords()

    class Meta:
        verbose_name = _("案件案号")
        verbose_name_plural = _("案件案号")
        ordering: ClassVar = ["created_at"]
        indexes: ClassVar = [
            models.Index(fields=["number"]),
            GinIndex(OpClass(Upper("number"), name="gin_trgm_ops"), name="cases_casenumber_upper_trgm"),
        ]

    def __str__(self) -> str:
        return f"{self.number}"

    def get_full_number(self) -> str:
        """获取完整案号（案号+文书名称）"""
        if self.document_name:
            return f"{self.number}《{self.document_name}》"
        return self.number


class SupervisingAuthority(models.Model):
    """主管机关"""

    id: int
    case = models.ForeignKey(
        Case, on_delete=models.CASCADE, related_name="supervising_authorities", verbose_name=_("案件")
    )
    name = models.CharField(max_length=255, blank=True, default="", verbose_name=_("名称"))
    authority_type = models.CharField(
        max_length=32,
        choices=AuthorityType.choices,
        default=AuthorityType.TRIAL,
        blank=True,
        verbose_name=_("性质"),
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("创建时间"))

    if TYPE_CHECKING:
        materials: RelatedManager[CaseMaterial]
        material_group_orders: RelatedManager[CaseMaterialGroupOrder]

    class Meta:
        verbose_name = _("主管机关")
        verbose_name_plural = _("主管机关")
        ordering: ClassVar = ["created_at"]
        constraints: ClassVar = [
            # 与原 unique_together ("case", "name") 语义一致（name 为 NULL 时 PG 不参与唯一）
            models.UniqueConstraint(fields=["case", "name"], name="uniq_supervising_authority_case_name"),
        ]
        indexes: ClassVar = [
            models.Index(fields=["authority_type"]),
        ]

    def __str__(self) -> str:
        authority_type_display = self.get_authority_type_display()
        if self.name and self.authority_type:
            return f"{authority_type_display} - {self.name}"
        elif self.name:
            return self.name
        elif self.authority_type:
            return str(authority_type_display)
        return f"主管机关 #{self.id}"
