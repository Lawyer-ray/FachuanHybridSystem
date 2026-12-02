"""续封申请书的法院联系人：从案件档案（`CaseContact`）取书记员 / 法官 / 执行员。

为什么值得做：续封申请书是**盖章寄回法院的纸质件**，法官/书记员收到后要打电话核对冻结
起止日。联系方式抄错一位，文书就得重寄一轮，而到期日不会等——档案里本来就有这些信息
（`CaseContact`），让律师在生成的文书里照着再手打一遍纯属自找错。

口径：
1. **只取这三类角色**，一类最多一位，按 ``CONTACT_ROLE_PRIORITY`` 排序（书记员在前：
   收件与电话确认通常由书记员负责；执行员常只有姓名，排最后）。
2. **同类角色取最近录入的那条**（``-id``）：换过承办法官、或不同阶段各录一遍时，
   档案里最后补的才是现在的承办人。续封发生在当下，不是历史。
3. 档案没录的角色直接跳过——不编、不猜。
"""

from __future__ import annotations

import logging

from apps.cases.models import Case
from apps.contacts.models import CaseContact
from apps.core.exceptions import NotFoundError
from apps.core.models.enums import ContactRole
from apps.documents.models import PreservationRenewalRecord
from apps.documents.services.generation.preservation_renewal.schema import (
    CourtContact,
    RenewalDraft,
    court_contact_role_label,
)

logger = logging.getLogger("apps.documents")

#: 写进文书的联系人角色，顺序即正文输出顺序
CONTACT_ROLE_PRIORITY: tuple[str, ...] = (
    ContactRole.CLERK.value,
    ContactRole.JUDGE.value,
    ContactRole.EXECUTION_OFFICER.value,
)


def case_court_contacts(case_id: int) -> list[CourtContact]:
    """一条案件的三类联系人（缺的角色跳过），按 ``CONTACT_ROLE_PRIORITY`` 排序。

    案件不存在时抛 ``NotFoundError``：调用方拿到的是 404 而不是等到落库时吃一个外键
    ``IntegrityError``（那会变成 500，还看不见是哪来的 id）。
    """
    if not Case.objects.filter(pk=case_id).exists():
        raise NotFoundError(
            message=f"案件不存在: ID={case_id}",
            code="PRESERVATION_RENEWAL_CASE_NOT_FOUND",
        )

    contacts: list[CourtContact] = []
    for role in CONTACT_ROLE_PRIORITY:
        row = CaseContact.objects.filter(case_id=case_id, role=role).exclude(name="").order_by("-id").first()
        if row is None:
            continue
        contacts.append(
            CourtContact(
                role=role,
                role_label=court_contact_role_label(role),
                name=row.name or "",
                phone=row.phone or "",
                address=row.address or "",
            )
        )
    return contacts


def attach_court_contacts(
    draft: RenewalDraft,
    case_id: int | None = None,
    *,
    record: PreservationRenewalRecord | None = None,
) -> RenewalDraft:
    """把案件联系人写进草稿；找不到案件时原样返回（无案件的路径行为不变）。

    ``case_id`` 优先；为空时退回 ``record`` 已绑定的案件（记录级兜底）。

    为什么需要兜底：前端页面路径从不传 ``case_id``，从识别留痕继续生成时（``/render/attached``
    会把 record_id 带回来），唯一能知道「这份文书属于哪个案件」的地方就是留痕自己 ——
    不兜底，文书正文里永远没有书记员的电话与收件地址。
    """
    effective_case_id = case_id or getattr(record, "case_id", None)
    if not effective_case_id:
        return draft
    draft.court_contacts = case_court_contacts(int(effective_case_id))
    logger.info("续封申请书补入法院联系人: case_id=%s, contacts=%s", effective_case_id, len(draft.court_contacts))
    return draft
