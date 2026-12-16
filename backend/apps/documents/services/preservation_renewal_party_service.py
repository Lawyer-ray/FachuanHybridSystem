"""当事人比对与写回：识别结果 vs 系统档案。

为什么值得做：同一家公司/同一个人，律师在不同案件里手打十几遍地址与证件号，写法必然漂移
（「佛山市南海区…」写成「南海区…」、统一社会信用代码少一位）。续封申请书是**要盖章寄给法院**
的文书，这里的差异不只是脏数据，是能不能被立案的问题。

两条纪律：

1. **只提示、不自动改。** 识别结果可能是 OCR 错、也可能是系统档案旧了，谁对只有律师知道。
2. **写回只补不覆盖空值。** 识别没抓住的字段一律跳过——拿"没抽到"去覆盖档案，
   等于用缺失值破坏已有数据，比不写回更糟。
"""

from __future__ import annotations

import logging
from typing import Any

from apps.client.models import Client

from .generation.preservation_renewal.schema import Person, RenewalDraft

logger = logging.getLogger("apps.documents")

#: 参与比对的字段 → 中文标签。只比这几个：其余（信用代码/身份证号）命中即视为同一个人，
#: 拿来做匹配键而不是比对项，否则永远"不一致"。
_COMPARE_FIELDS: dict[str, str] = {
    "name": "名称/姓名",
    "address": "地址",
    "phone": "联系电话",
    "legal_rep": "法定代表人",
}

#: 允许写回的字段。name 也在内——识别出的名字更完整时（「示例第三人有限公司」
#: vs 档案里的「森力热能」）律师确实想改。
_SYNCABLE = frozenset({"name", "address", "phone", "legal_rep"})


def _ensure_client_permission(user: Any | None, perm: str, message: str) -> None:
    """端点带 user 时校验客户模块功能权限（Client 无行级归属字段，权限即门禁）。

    不传 user 的进程内/单测调用保持旧行为（与 ``ClientQueryFacade`` 的 ``user is None``
    口径一致）；HTTP 端点必须把请求用户传进来。
    """
    if user is None:
        return
    from apps.client.services.client_access_policy import ClientAccessPolicy

    ClientAccessPolicy().ensure_has_perm(user, perm, message)


def _normalize(value: str) -> str:
    """比对前归一化：全角/半角空格、多余空白、常见标点差异一律抹平。

    「示例省 示例市 示例路 2 号」和「示例省示例市示例路2号」是同一个地址，
    逐字符比对会把它们报成不一致——满屏红字等于没有提示。
    """
    text = (value or "").strip()
    for char in (" ", "\u3000", "\t", "\n"):
        text = text.replace(char, "")
    return text.replace("（", "(").replace("）", ")").replace("－", "-")


def _match_client(person: Person) -> tuple[Client | None, str]:
    """先按证件号/信用代码精确匹配，再按名称匹配。

    证件号优先：名字可能重名（自然人）或换过字（公司改名），号码不会。
    """
    id_number = (person.id_number or "").strip()
    if id_number:
        matched = Client.objects.filter(id_number=id_number).first()
        if matched is not None:
            return matched, "id_number"
    name = (person.name or "").strip()
    if name:
        matched = Client.objects.filter(name=name).first()
        if matched is not None:
            return matched, "name"
    return None, ""


#: 契约字段名 → ``Client`` 上的真实字段名。契约里叫 ``legal_rep``（文书写法），
#: 模型上是 ``legal_representative``——两边都改不了，只能在这里显式对一次。
_CLIENT_ATTR: dict[str, str] = {
    "name": "name",
    "address": "address",
    "phone": "phone",
    "legal_rep": "legal_representative",
}


def _client_value(client: Client, field: str) -> str:
    attr = _CLIENT_ATTR.get(field)
    if attr is None:
        return ""
    return str(getattr(client, attr, "") or "")


def _diff_one(person: Person, role: str, index: int) -> dict[str, Any] | None:
    client, matched_by = _match_client(person)
    if client is None:
        return None
    fields: list[dict[str, str]] = []
    for field, label in _COMPARE_FIELDS.items():
        incoming = str(getattr(person, field, "") or "")
        current = _client_value(client, field)
        # 识别没抽到就不算差异：缺项已经在 missing 里提示过了，这里再报一次是噪音
        if not incoming.strip():
            continue
        if _normalize(incoming) == _normalize(current):
            continue
        fields.append({"field": field, "label": label, "current": current, "incoming": incoming})
    if not fields:
        return None
    return {
        "role": role,
        # 前端靠 (role, index) 把差异挂回对应的当事人卡片：applicant 恒为 -1
        "index": index,
        "client_id": client.id,
        "client_name": str(client.name or ""),
        "matched_by": matched_by,
        "fields": fields,
    }


def diff_parties(draft: RenewalDraft, *, user: Any | None = None) -> list[dict[str, Any]]:
    """列出识别结果与系统档案不一致的当事人（不一致才返回）。"""
    _ensure_client_permission(user, "client.view_client", "无权限查看客户")
    items: list[dict[str, Any]] = []
    applicant = _diff_one(draft.applicant, "applicant", -1)
    if applicant:
        items.append(applicant)
    for index, person in enumerate(draft.respondents):
        row = _diff_one(person, "respondent", index)
        if row:
            items.append(row)
    return items


def apply_party_updates(items: list[dict[str, Any]], *, user: Any | None = None) -> dict[str, Any]:
    """按律师勾选的结果写回当事人档案，返回实际改了哪些字段。

    空值一律跳过（``_SYNCABLE`` 之外的字段也跳过）：这个函数唯一的破坏性风险就是
    "用缺失值覆盖已有数据"，所以入口处就把这条路堵死。
    """
    _ensure_client_permission(user, "client.change_client", "无权限更新该客户")
    updated: list[dict[str, Any]] = []
    for item in items:
        client_id = item.get("client_id")
        fields = item.get("fields") or {}
        if not isinstance(client_id, int) or not isinstance(fields, dict):
            continue
        client = Client.objects.filter(id=client_id).first()
        if client is None:
            continue

        changed: list[str] = []
        for field, value in fields.items():
            if field not in _SYNCABLE:
                continue
            incoming = str(value or "").strip()
            if not incoming:
                continue
            if _normalize(incoming) == _normalize(_client_value(client, field)):
                continue
            setattr(client, _CLIENT_ATTR[field], incoming)
            changed.append(_CLIENT_ATTR[field])

        if changed:
            client.save(update_fields=[*changed, "updated_at"])
            updated.append({"client_id": client.id, "fields": changed})

    if updated:
        logger.info("续封申请书写回当事人档案: %s", updated)
    return {"updated": len(updated), "items": updated}
