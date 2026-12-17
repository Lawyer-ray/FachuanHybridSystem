"""
Contract Schemas - Contract

合同核心 CRUD 相关的 Schema 定义.
"""

from __future__ import annotations

import logging
from typing import Any, ClassVar, cast

from ninja import ModelSchema, Schema
from pydantic import field_validator, model_validator

from apps.contracts.models import Contract, FeeMode

# 模块级 import：resolve_can_archive 曾把它写在 try 内，于是 ImportError/循环 import
# 会被 blanket except 吞成「不可归档」——排查时只看到 can_archive 恒 False。提到模块级
# 后这类错误在导入期就炸（列表接口不会带着错误口径静默跑）。
# 无循环依赖：apps.contracts.models 顶层已在此 import。
from apps.contracts.models.finalized_material import MaterialCategory
from apps.core.api.schemas_shared import ReminderLiteOut as ReminderOut
from apps.core.models.enums import CaseStage

from .lawyer_schemas import ContractLawyerOut

# 兼容别名：resolve_* 函数体经此名字调用（运行时查模块全局），存量测试
# patch("apps.contracts.schemas.contract_schemas.LawyerOut") 仍可拦截；
# 类本体更名 ContractLawyerOut 以避免与 organization.LawyerOut 的 OpenAPI 组件名冲突
LawyerOut = ContractLawyerOut
from .party_schemas import ContractPartyCreateIn, ContractPartyIn, ContractPartyOut
from .payment_schemas import ContractPaymentOut
from .supplementary_schemas import SupplementaryAgreementInput, SupplementaryAgreementOut


class FinalizedMaterialOut(Schema):
    """归档材料输出 Schema"""

    id: int
    category: str
    category_label: str = ""
    filename: str = ""
    original_filename: str
    file_url: str = ""
    file_size: int | None = None
    source: str = ""
    source_label: str = ""
    order: int = 0
    archive_item_code: str = ""
    remark: str = ""
    uploaded_at: str | None = None
    created_at: str | None = None

    @staticmethod
    def resolve_category_label(obj: Any) -> str:
        if isinstance(obj, dict):
            # re-validation：列表端点 dump 后二次过 schema，直接取预计算值
            return str(obj.get("category_label") or "")
        try:
            return str(obj.get_category_display())
        except (AttributeError, ValueError):
            return obj.category or ""

    @staticmethod
    def resolve_filename(obj: Any) -> str:
        from pathlib import Path

        if isinstance(obj, dict):
            return str(obj.get("filename") or "")
        return Path(obj.file_path).name if obj.file_path else ""

    @staticmethod
    def resolve_file_url(obj: Any) -> str:
        from django.conf import settings

        if isinstance(obj, dict):
            return str(obj.get("file_url") or "")
        if obj.file_path:
            media_url = getattr(settings, "MEDIA_URL", "/media/")
            return f"{media_url}{obj.file_path}"
        return ""

    @staticmethod
    def resolve_uploaded_at(obj: Any) -> str | None:
        if isinstance(obj, dict):
            return obj.get("uploaded_at")
        if obj.uploaded_at:
            return str(obj.uploaded_at.isoformat())
        return None

    @staticmethod
    def resolve_created_at(obj: Any) -> str | None:
        if isinstance(obj, dict):
            return obj.get("created_at")
        if hasattr(obj, "created_at") and obj.created_at:
            return str(obj.created_at.isoformat())
        return None


class ClientPaymentRecordOut(Schema):
    """客户回款记录输出 Schema"""

    id: int
    contract: int
    amount: float
    image_path: str | None = None
    note: str | None = None
    created_at: str | None = None

    @staticmethod
    def resolve_contract(obj: Any) -> int:
        if isinstance(obj, dict):
            return int(obj["contract"])
        return int(obj.contract_id)

    @staticmethod
    def resolve_amount(obj: Any) -> float:
        if isinstance(obj, dict):
            return float(obj.get("amount") or 0)
        return float(obj.amount or 0)

    @staticmethod
    def resolve_created_at(obj: Any) -> str | None:
        if isinstance(obj, dict):
            return obj.get("created_at")
        if obj.created_at:
            return str(obj.created_at.isoformat())
        return None


logger = logging.getLogger(__name__)


def _normalize_fee_mode(value: Any) -> Any:
    """收费模式统一成 FeeMode 枚举值（兼容历史小写写法）并拒绝未知值。"""
    if isinstance(value, str):
        value = value.strip().upper()
    if value not in FeeMode.values:
        raise ValueError("收费模式无效")
    return value


class UpdateLawyersIn(Schema):
    """更新合同律师指派输入 Schema"""

    lawyer_ids: list[int]

    @field_validator("lawyer_ids")
    @classmethod
    def validate_lawyer_ids(cls, v: Any) -> Any:
        """验证律师 ID 列表非空"""
        if not v:
            raise ValueError("至少需要指派一个律师")
        return v


class ContractIn(ModelSchema):
    specified_date: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    fee_mode: str | None = FeeMode.FIXED
    fixed_amount: float | None = None
    risk_rate: float | None = None
    custom_terms: str | None = None
    representation_stages: list[str] | None = None  # 代理阶段列表
    lawyer_ids: list[int]  # 律师 ID 列表,第一个为主办律师
    parties: list[ContractPartyCreateIn] | None = None  # 当事人列表(含身份；未建档给名称自动创建)
    supplementary_agreements: list[SupplementaryAgreementInput] | None = None  # 补充协议列表

    class Meta:
        model = Contract
        fields: ClassVar = [
            "name",
            "case_type",
            "status",
            "specified_date",
            "start_date",
            "end_date",
            "is_filed",
            "fee_mode",
            "fixed_amount",
            "risk_rate",
            "custom_terms",
            "representation_stages",
        ]

    @field_validator("lawyer_ids")
    @classmethod
    def validate_lawyer_ids(cls, v: Any) -> Any:
        """验证律师 ID 列表非空"""
        if not v:
            raise ValueError("至少需要指派一个律师")
        return v

    @field_validator("fee_mode", mode="before")
    @classmethod
    def validate_fee_mode(cls, v: Any) -> Any:
        return _normalize_fee_mode(v)

    @model_validator(mode="after")
    def validate_fee(self) -> Any:
        m = getattr(self, "fee_mode", None)
        fa = getattr(self, "fixed_amount", None)
        rr = getattr(self, "risk_rate", None)
        ct = getattr(self, "custom_terms", None)
        if m == FeeMode.FIXED:
            if not (fa is not None and float(fa) > 0):
                raise ValueError("固定收费需填写金额")
        elif m == FeeMode.SEMI_RISK:
            if not (fa is not None and float(fa) > 0):
                raise ValueError("半风险需填写前期金额")
            if not (rr is not None and float(rr) > 0):
                raise ValueError("半风险需填写风险比例")
        elif m == FeeMode.FULL_RISK:
            if not (rr is not None and float(rr) > 0):
                raise ValueError("全风险需填写风险比例")
        elif m == FeeMode.CUSTOM:
            if not (ct and str(ct).strip()):
                raise ValueError("自定义收费需填写条款文本")
        else:
            raise ValueError("收费模式无效")
        return self


class ContractAssignmentOut(Schema):
    """合同律师指派输出 Schema"""

    id: int
    lawyer_id: int
    lawyer_name: str
    is_primary: bool
    order: int

    @staticmethod
    def from_assignment(obj: Any) -> ContractAssignmentOut:
        """从 ContractAssignment 对象创建 Schema"""
        return ContractAssignmentOut(
            id=obj.id,
            lawyer_id=obj.lawyer_id,
            lawyer_name=(
                obj.lawyer.real_name
                if obj.lawyer and obj.lawyer.real_name
                else (obj.lawyer.username if obj.lawyer else "")
            ),
            is_primary=obj.is_primary,
            order=obj.order,
        )


class ContractOut(ModelSchema):
    """合同序列化输出。

    cases 不再整表内嵌（144 合同 × 案件嵌套曾是列表接口的体积/耗时大头），
    只给 case_count 计数；案件明细由 /cases/cases?contract_id= 按需拉取。
    """

    contract_parties: list[ContractPartyOut]
    case_count: int
    case_type_label: str | None
    status_label: str | None
    reminders: list[ReminderOut]
    payments: list[ContractPaymentOut]
    supplementary_agreements: list[SupplementaryAgreementOut]
    total_received: float
    total_invoiced: float
    unpaid_amount: float | None
    assignments: list[ContractAssignmentOut]
    primary_lawyer: ContractLawyerOut | None
    # 新增显示字段 (Requirements: 1.4, 7.1)
    matched_document_template: str | None = None
    matched_folder_templates: str | None = None
    has_matched_templates: bool = False
    # 归档与客户回款
    client_payment_records: list[ClientPaymentRecordOut] = []
    finalized_materials: list[FinalizedMaterialOut] = []
    can_archive: bool = False

    class Meta:
        model = Contract
        fields: ClassVar = [
            "id",
            "name",
            "case_type",
            "status",
            "specified_date",
            "start_date",
            "end_date",
            "is_filed",
            "filing_number",
            "fee_mode",
            "fixed_amount",
            "risk_rate",
            "custom_terms",
            "representation_stages",
            "law_firm_oa_url",
            "law_firm_oa_case_number",
            # 律所ID（OA 案件 GUID）。2026-11 暴露给前端：有了它，开票 / 归档页 / 用印
            # 都能在**本机浏览器**直拼 OA 地址秒开，不用再等服务端 Playwright 登录+搜案。
            # 以前前端只能从 law_firm_oa_url 的 keyid= 参数里抠，份合同没落 url 时就抠不到。
            "law_firm_oa_guid",
        ]

    @staticmethod
    def resolve_case_count(obj: Any) -> int:
        if isinstance(obj, dict):
            if "case_count" in obj:
                return int(obj["case_count"])
            return len(obj.get("cases", []))
        dtos = getattr(obj, "case_dtos", None)
        if dtos is not None:
            return len(dtos)
        annotated = getattr(obj, "_case_count", None)
        if annotated is not None:
            return int(annotated)
        return cast(int, obj.cases.count())

    @staticmethod
    def resolve_fee_mode(obj: Any) -> str:
        if isinstance(obj, dict):
            return obj.get("fee_mode", "")  # type: ignore[no-any-return]
        return str(obj.get_fee_mode_display())

    @staticmethod
    def resolve_contract_parties(obj: Any) -> list:
        if isinstance(obj, dict):
            return obj.get("contract_parties", [])  # type: ignore[no-any-return]
        contract_parties = obj.contract_parties
        return list(contract_parties.all())

    @staticmethod
    def resolve_representation_stages(obj: Any) -> list:
        if isinstance(obj, dict):
            return obj.get("representation_stages", [])  # type: ignore[no-any-return]
        label_map = {m.value: m.label for m in CaseStage}
        return [label_map.get(code, code) for code in (obj.representation_stages or [])]

    @staticmethod
    def resolve_case_type_label(obj: Any) -> str | None:
        if isinstance(obj, dict):
            return obj.get("case_type_label", None)
        try:
            return str(obj.get_case_type_display())
        except (AttributeError, ValueError):
            return None

    @staticmethod
    def resolve_status_label(obj: Any) -> str | None:
        if isinstance(obj, dict):
            return obj.get("status_label", None)
        try:
            return str(obj.get_status_display())
        except (AttributeError, ValueError):
            return None

    @staticmethod
    def resolve_reminders(obj: Any) -> list:
        if isinstance(obj, dict):
            return obj.get("reminders", [])  # type: ignore[no-any-return]
        # 优先使用上游已预取的 reminders 数据（ContractQuerySetManager 已包含 "reminders"）
        # 只处理直接关联到合同的提醒（case_log_id 为空），与 export_contract_reminders_internal 逻辑一致
        reminders = [r for r in obj.reminders.all() if r.case_log_id is None]
        # H3 修复：due_at 可能为 None，Python 3 不能比较 None 与 datetime
        reminders.sort(key=lambda r: (r.due_at is None, r.due_at or "", r.id))
        # 补充 reminder_type_label（_enrich_export_row 逻辑）
        from apps.reminders.models import ReminderType

        type_label_map = {k: str(v) for k, v in ReminderType.choices}
        return [
            {
                "id": r.id,
                "contract_id": r.contract_id,
                "case_id": r.case_id,
                "case_log_id": r.case_log_id,
                "reminder_type": r.reminder_type,
                "content": r.content,
                "due_at": r.due_at,
                "metadata": r.metadata,
                # C1 修复：reminder_type 为 None 时 fallback 应返回 "" 而非 None
                "reminder_type_label": type_label_map.get(r.reminder_type, r.reminder_type or ""),
            }
            for r in reminders
        ]

    @staticmethod
    def resolve_payments(obj: Any) -> list:
        if isinstance(obj, dict):
            return obj.get("payments", [])  # type: ignore[no-any-return]
        try:
            return list(obj.payments.all())
        except (AttributeError, TypeError):
            # 预期内、且是**设计路径**（不是失败）：slim 序列化代理故意不暴露 payments
            # 之外的形状，投影 dict 也走这里。静默返回空列表——这里的语义是「没有这条
            # 关系」，不是「取数失败」，记日志只会把真故障淹没。
            return []
        except Exception:
            logger.exception("resolve_payments: 未知异常，按空列表降级")
            return []

    @staticmethod
    def resolve_total_received(obj: Any) -> float:
        if isinstance(obj, dict):
            return float(obj.get("total_received", 0.0))
        # 优先使用 queryset 层 annotate 的 _total_received（见 contract_api.py）
        annotated = getattr(obj, "_total_received", None)
        if annotated is not None:
            return float(annotated or 0)
        try:
            return float(sum(p.amount or 0 for p in obj.payments.all()))
        except (TypeError, ValueError) as exc:
            # 预期内：金额字段为 None/非数值，求和或 float() 失败
            logger.debug("resolve_total_received: payments 金额不可求和（%s），按 0 降级", exc)
            return 0.0

    @staticmethod
    def resolve_total_invoiced(obj: Any) -> float:
        if isinstance(obj, dict):
            return float(obj.get("total_invoiced", 0.0))
        # 优先使用 queryset 层 annotate 的 _total_invoiced
        annotated = getattr(obj, "_total_invoiced", None)
        if annotated is not None:
            return float(annotated or 0)
        try:
            return float(sum(p.invoiced_amount or 0 for p in obj.payments.all()))
        except (TypeError, ValueError) as exc:
            # 预期内：开票金额为 None/非数值，求和或 float() 失败
            logger.debug("resolve_total_invoiced: payments 开票金额不可求和（%s），按 0 降级", exc)
            return 0.0

    @staticmethod
    def resolve_unpaid_amount(obj: Any) -> float | None:
        if isinstance(obj, dict):
            return obj.get("unpaid_amount", None)
        try:
            if obj.fixed_amount is None:
                return None
            val = float(obj.fixed_amount) - ContractOut.resolve_total_received(obj)
            return float(val) if val >= 0 else 0.0
        except (TypeError, ValueError) as exc:
            # 预期内：fixed_amount / 已收金额任一不是数值
            logger.debug("resolve_unpaid_amount: fixed_amount 或已收金额不可运算（%s），按 None 降级", exc)
            return None

    @staticmethod
    def resolve_supplementary_agreements(obj: Any) -> list:
        if isinstance(obj, dict):
            return obj.get("supplementary_agreements", [])  # type: ignore[no-any-return]
        return list(obj.supplementary_agreements.all())

    @staticmethod
    def resolve_assignments(obj: Any) -> list:
        if isinstance(obj, dict):
            return obj.get("assignments", [])  # type: ignore[no-any-return]
        return [ContractAssignmentOut.from_assignment(a) for a in obj.assignments.all()]

    @staticmethod
    def resolve_primary_lawyer(obj: Any) -> ContractLawyerOut | None:
        if isinstance(obj, dict):
            return obj.get("primary_lawyer", None)
        dto = getattr(obj, "primary_lawyer_dto", None)
        if dto is not None:
            return LawyerOut.from_dto(dto)
        # 使用预取的 assignments 数据，避免额外查询
        primary = None
        fallback = None
        for assignment in obj.assignments.all():
            if assignment.is_primary:
                primary = assignment
                break
            if fallback is None or (assignment.order, assignment.id) < (fallback.order, fallback.id):
                fallback = assignment
        chosen = primary or fallback
        if chosen is None or chosen.lawyer is None:
            return None
        return LawyerOut.from_model(chosen.lawyer)

    @staticmethod
    def resolve_matched_document_template(obj: Any) -> str | None:
        if isinstance(obj, dict):
            return obj.get("matched_document_template", None)
        value = getattr(obj, "_computed_matched_document_template", None)
        return None if value is None else str(value)

    @staticmethod
    def resolve_matched_folder_templates(obj: Any) -> str | None:
        if isinstance(obj, dict):
            return obj.get("matched_folder_templates", None)
        value = getattr(obj, "_computed_matched_folder_templates", None)
        return None if value is None else str(value)

    @staticmethod
    def resolve_has_matched_templates(obj: Any) -> bool:
        if isinstance(obj, dict):
            return bool(obj.get("has_matched_templates", False))
        return bool(getattr(obj, "_computed_has_matched_templates", False))

    @staticmethod
    def resolve_client_payment_records(obj: Any) -> list:
        if isinstance(obj, dict):
            return obj.get("client_payment_records", [])  # type: ignore[no-any-return]
        try:
            return list(obj.client_payment_records.all())
        except (AttributeError, TypeError):
            # 预期内且是设计路径：slim 代理不暴露该关系（理由同 resolve_payments）
            return []
        except Exception:
            logger.exception("resolve_client_payment_records: 未知异常，按空列表降级")
            return []

    @staticmethod
    def resolve_finalized_materials(obj: Any) -> list:
        if isinstance(obj, dict):
            if "finalized_materials" not in obj:
                # 投影 dict 未带归档材料：抛 AttributeError 走下面的降级分支（回 []）。
                # 注意别再写「响应不含该键」——实测 slim 响应里这个键就在、值是 []
                # （`_serialize_contract` 不带 exclude_unset，端点上的 exclude_unset 无键可剔）。
                raise AttributeError("finalized_materials")
            return obj["finalized_materials"]  # type: ignore[no-any-return]
        try:
            return list(obj.finalized_materials.all())
        except (AttributeError, TypeError):
            # 预期内且是设计路径：slim 代理不暴露该关系（理由同 resolve_payments）
            return []
        except Exception:
            logger.exception("resolve_finalized_materials: 未知异常，按空列表降级")
            return []

    @staticmethod
    def resolve_can_archive(obj: Any) -> bool:
        if isinstance(obj, dict):
            return bool(obj.get("can_archive", False))
        try:
            required_categories = {
                MaterialCategory.CONTRACT_ORIGINAL,
                MaterialCategory.ARCHIVE_DOCUMENT,
                MaterialCategory.AUTHORIZATION_MATERIAL,
            }
            # 使用预取的 finalized_materials 数据，避免额外查询
            existing = {m.category for m in obj.finalized_materials.all() if m.category in required_categories}
            return required_categories.issubset(existing)
        except (AttributeError, TypeError):
            # 预期内且是设计路径：slim 代理不暴露 finalized_materials（理由同 resolve_payments）。
            # 语义上「拿不到材料清单」= 无法证明可归档 = False，与旧口径一致。
            return False
        except Exception:
            logger.exception("resolve_can_archive: 未知异常，按 False 降级")
            return False


class ContractUpdate(Schema):
    name: str | None = None
    case_type: str | None = None
    status: str | None = None
    specified_date: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    assigned_lawyer: int | None = None
    is_filed: bool | None = None
    fee_mode: str | None = None
    fixed_amount: float | None = None
    risk_rate: float | None = None
    custom_terms: str | None = None
    representation_stages: list[Any] | None = None
    parties: list[ContractPartyIn] | None = None  # 当事人列表(含身份)
    supplementary_agreements: list[SupplementaryAgreementInput] | None = None  # 补充协议列表

    @field_validator("fee_mode", mode="before")
    @classmethod
    def validate_fee_mode(cls, v: Any) -> Any:
        return _normalize_fee_mode(v)

    @model_validator(mode="after")
    def validate_fee_fields(self) -> Any:
        """局部更新只发脏字段时也要校验收费字段本身，不能绕过收费规则。"""
        fa = self.fixed_amount
        if fa is not None and float(fa) <= 0:
            raise ValueError("固定收费金额需大于 0")
        rr = self.risk_rate
        if rr is not None and (float(rr) < 0 or (float(rr) == 0 and self.fee_mode != FeeMode.FIXED)):
            raise ValueError("风险比例需大于 0")
        ct = self.custom_terms
        if ct is not None and self.fee_mode == FeeMode.CUSTOM and not str(ct).strip():
            raise ValueError("自定义收费需填写条款文本")
        return self


class ContractPaginatedOut(Schema):
    """合同分页输出 Schema"""

    items: list[ContractOut]
    total: int
    page: int
    page_size: int
    total_pages: int


class ContractFacetCountOut(Schema):
    """筛选 chips 计数行（value 供过滤参数、label 供展示）"""

    value: str
    label: str
    n: int


class ContractListPageOut(Schema):
    """合同分页列表输出 Schema（GET /contracts/contracts 实际返回形状）。

    与 ContractPaginatedOut 不同：本 Schema 按 list_contracts_page 服务返回定形
    （facets 计数而非 total_pages）；slim=true 时不再查/构建 finalized_materials，
    但该键仍以 [] 出现在响应里（端点 exclude_unset=True 实测无键可剔，见
    `_serialize_contract` 注释）——判 slim 请看请求参数，不要看键是否存在。
    """

    items: list[ContractOut]
    total: int
    page: int
    page_size: int
    status_counts: dict[str, int]
    cat_counts: list[ContractFacetCountOut]
    fee_counts: list[ContractFacetCountOut]
