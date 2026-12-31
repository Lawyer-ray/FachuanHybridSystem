"""
Contract Schemas - Party

合同当事人相关的 Schema 定义.
"""

from __future__ import annotations

from typing import Any, ClassVar

from ninja import ModelSchema, Schema

from apps.contracts.models import ContractParty, PartyRole
from apps.core.api.schemas_shared import ClientBriefOut


class ContractPartyIn(Schema):
    """合同当事人输入"""

    client_id: int
    role: str = PartyRole.PRINCIPAL
    relation: str | None = ""


class ContractPartyCreateIn(Schema):
    """合同创建时的当事人输入：未建档的只给 ``client_name``，由后端按名自动建档。

    合同/判决书识别抽出的当事人要素随请求透传：``id_number``（身份证/统一社会信用代码）、
    ``address``（住所地）、``legal_representative``（法定代表人）与主体类型
    （``client_type``，兼容识别草稿的 ``entity_type``；都缺省时按名称推断）。
    字段全部可选，只给 ``client_id`` 或 ``client_name``+``role`` 的旧请求保持兼容。
    """

    client_id: int | None = None
    client_name: str = ""
    role: str = PartyRole.PRINCIPAL
    relation: str | None = ""
    client_type: str = ""
    entity_type: str = ""
    id_number: str = ""
    address: str = ""
    legal_representative: str = ""


class ContractPartyOut(ModelSchema):
    client_detail: ClientBriefOut
    role_label: str

    class Meta:
        model = ContractParty
        fields: ClassVar = ["id", "contract", "client", "role", "relation"]

    @staticmethod
    def resolve_client_detail(obj: Any) -> ClientBriefOut:
        if isinstance(obj, dict):
            cd = obj.get("client_detail")
            if isinstance(cd, dict):
                return ClientBriefOut(**cd)
            if isinstance(cd, ClientBriefOut):
                return cd
            return ClientBriefOut()  # type: ignore[call-arg]
        return ClientBriefOut.from_model(obj.client)

    @staticmethod
    def resolve_role_label(obj: Any) -> str:
        if isinstance(obj, dict):
            return obj.get("role_label", "")  # type: ignore[no-any-return]
        return obj.get_role_display() if obj.role else ""


class ContractPartySourceOut(Schema):
    """合同当事人(含来源)输出 Schema

    用于 API 端点 /contracts/{contract_id}/all-parties/
    返回合同及其补充协议的所有当事人

    Requirements: 5.2, 5.4
    """

    id: int  # Client ID
    name: str  # Client 名称
    source: str  # 来源: "contract" | "supplementary"
    role: str | None = None  # 当事人角色: "PRINCIPAL" | "BENEFICIARY" | "OPPOSING"
