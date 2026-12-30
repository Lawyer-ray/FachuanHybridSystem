"""客户主体 Schema。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, ClassVar, Literal

from ninja import ModelSchema, Schema

from apps.core.api.schemas import SchemaMixin
from apps.core.utils.id_card_utils import IdCardUtils

from ..models import Client, ClientIdentityDoc
from .identity_doc_schemas import ClientIdentityDocOut


def _mask_phone(phone: str | None) -> str:
    """手机号脱敏（幂等）：保留前 3 后 4，短号与前端 ``maskPhone`` 同口径保守遮罩。

    已含 ``*`` 的值原样返回，供 schema 在 ``from_orm().model_dump()`` 后的
    Ninja dict 二次校验中重复调用而不二次脱敏。
    """
    if not phone:
        return ""
    value = str(phone).strip()
    if not value:
        return ""
    if "*" in value:
        return value
    if len(value) >= 11:
        return f"{value[:3]}****{value[-4:]}"
    tail = min(2, max(0, len(value) - 1))
    head = min(2, max(0, len(value) - tail - 1))
    stars = len(value) - head - tail
    tail_part = value[-tail:] if tail else ""
    return f"{value[:head]}{'*' * stars}{tail_part}"


class PartyListOut(Schema):
    """当事人检索精简输出（仅供检索填报，不携带证件文档，规避证件序列化缺陷）"""

    id: int
    name: str
    phone: str | None = None
    is_our_client: bool = False


class ClientListItemOut(Schema):
    """当事人库列表行（GET /clients/paged）

    列表批量出参的 phone / id_number 在服务端脱敏（保留头尾，幂等）；
    完整值只在详情端点 GET /clients/{id} 返回（已有负责人行级 ACL）。
    刻意不含证件档案：case_count / contract_count / identity_doc_status /
    duplicate_group 均来自查询侧 annotate，列表页不会因行数增长多打 SQL。
    """

    id: int
    name: str
    phone: str
    client_type: str
    is_our_client: bool
    id_number: str | None = None
    case_count: int
    contract_count: int
    identity_doc_status: Literal["complete", "expiring", "none"]
    duplicate_group: str | None = None
    updated_at: datetime

    @staticmethod
    def _read_field(obj: Any, key: str) -> Any:
        return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)

    @staticmethod
    def resolve_phone(obj: Any) -> str:
        """列表批量出参只给脱敏手机号；原值仅留在库内与详情 360 出参（已有 owner ACL）。"""
        return _mask_phone(ClientListItemOut._read_field(obj, "phone"))

    @staticmethod
    def resolve_id_number(obj: Any) -> str | None:
        """列表批量出参只给脱敏证件号；复用 ``IdCardUtils.mask_id_number`` 并跳过已掩码值。"""
        value = ClientListItemOut._read_field(obj, "id_number")
        if not value:
            return value
        text = str(value)
        if "*" in text:
            return text
        return IdCardUtils.mask_id_number(text)


class ClientFacetsOut(Schema):
    """当事人库筛选 chips 计数（与合同列表同口径：全库口径）"""

    total: int
    ours: int
    theirs: int
    with_cases: int
    duplicates: int


class ClientPagedOut(Schema):
    """当事人库分页信封（GET /clients/paged）"""

    items: list[ClientListItemOut]
    total: int
    page: int
    page_size: int
    facets: ClientFacetsOut


class PartyRelationsOut(Schema):
    """当事人关联影响面（5 类业务关联 + 可删性）

    与删除守卫共用 ``ClientRelationService.build_blockers``：deletable=false 时
    blockers 就是守卫会拦住删除的那些关联，不存在「页面说能删、删时被拦」。
    明细行用 dict 而非独立 Schema：这几个形状只此一处使用，且 OpenAPI 类名
    全局唯一（撞名会静默覆盖），不为一次性形状再造顶层类。因此字段以
    ``ClientRelationService`` 的输出为准——合同行除 id/name/case_type/status/role
    外还回 ``manager_name``（主办律师姓名，没主办律师时为 null）。
    """

    cases: list[dict[str, Any]]
    contracts: list[dict[str, Any]]
    supplementary_agreements: list[dict[str, Any]]
    gsxt_tasks: list[dict[str, Any]]
    property_clues: list[dict[str, Any]]
    deletable: bool
    blockers: list[dict[str, Any]]


class ClientHistoryOut(Schema):
    """当事人变更历史（SimpleHistory 字段级 old→new）"""

    items: list[dict[str, Any]]
    total: int


class ClientOut(ModelSchema, SchemaMixin):
    """客户输出 Schema

    证件号原样出参（2026-10 产品决策：本机部署、律师办案需要完整证件号填文书，
    此前安全审计加的「前 3 后 4」打码已撤除）。

    2026-12 当事人 360 上线时扩了 case_count / contract_count /
    identity_doc_status / created_at / updated_at：新增字段只加不删，
    旧消费方（MCP）按既有键读不受影响。计数与证件状态由查询侧 annotate 提供，
    未走标注路径（如创建/更新返回）时用默认值兜底，避免为单条响应多打聚合查询。
    """

    # 客户微信会话名（本机投递定位会话）：列 Not Null 空串语义，dict 回填缺失时兜底空串
    wechat_alias: str = ""
    client_type_label: str
    identity_docs: list[ClientIdentityDocOut]
    identity_doc_status: Literal["complete", "expiring", "none"] = "none"
    case_count: int = 0
    contract_count: int = 0

    class Meta:
        model = Client
        fields: ClassVar[list[str]] = [
            "id",
            "name",
            "is_our_client",
            "phone",
            "wechat_alias",
            "address",
            "client_type",
            "id_number",
            "legal_representative",
            "legal_representative_id_number",
            "created_at",
            "updated_at",
        ]

    @staticmethod
    def resolve_client_type_label(obj: Any) -> str:
        # API 侧先 from_orm(...).model_dump()，Ninja 再拿 dict 校验一次；dict 分支
        # 直接回填已生成的 label，否则 _get_display 对 dict 取不到属性会退成 ""。
        if isinstance(obj, dict):
            label = obj.get("client_type_label")
            if label:
                return str(label)
            return str(dict(Client.CLIENT_TYPE_CHOICES).get(obj.get("client_type", ""), ""))
        return SchemaMixin._get_display(obj, "client_type") or ""

    @staticmethod
    def resolve_identity_docs(obj: Any) -> list[ClientIdentityDocOut]:
        # When called via DjangoGetter on a dict (model_validate re-validation)
        if isinstance(obj, dict):
            docs = obj.get("identity_docs", [])
            if docs and isinstance(docs[0], dict):
                return [ClientIdentityDocOut(**d) for d in docs]
            return docs  # type: ignore[no-any-return]  # already ClientIdentityDocOut instances
        items: list[ClientIdentityDoc] = list(obj.identity_docs.all())
        return [
            ClientIdentityDocOut(
                id=item.id,
                doc_type=item.doc_type,
                doc_type_label=SchemaMixin._get_display(item, "doc_type") or "",
                file_path=item.file_path,
                expiry_date=item.expiry_date,
                uploaded_at=item.uploaded_at,
                media_url=item.media_url,
            )
            for item in items
        ]


class OACredentialCheckOut(Schema):
    """检查 OA 凭证结果"""

    has_credential: bool


class ClientIn(Schema):
    """客户创建输入 Schema"""

    name: str
    is_our_client: bool | None = True
    # 这些列已归一为 NOT NULL（空字符串语义），默认 '' 而非 None
    phone: str | None = ""
    wechat_alias: str | None = ""
    address: str | None = ""
    client_type: str
    # id_number 是 unique 列：未填写保持 None（PG 多 NULL 共存）
    id_number: str | None = None
    legal_representative: str | None = ""
    legal_representative_id_number: str | None = ""


class ClientUpdateIn(Schema):
    """客户更新输入 Schema"""

    name: str | None = None
    is_our_client: bool | None = None
    phone: str | None = None
    wechat_alias: str | None = None
    address: str | None = None
    client_type: str | None = None
    id_number: str | None = None
    legal_representative: str | None = None
    legal_representative_id_number: str | None = None


class ParseTextIn(Schema):
    """当事人文本解析请求体"""

    text: str
    parse_multiple: bool = False


class IdCardValidateIn(Schema):
    """身份证号校验请求体"""

    id_number: str


class IdCardValidateOut(Schema):
    """身份证号校验结果"""

    valid: bool
    message: str
