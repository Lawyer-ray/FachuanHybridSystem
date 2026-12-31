"""受保护 ``/media/`` 的对象级 ACL 解析（安全审计 A-02）。

``apps/core/api/media_protected.py`` 只负责认证、路径收敛与发送文件；「这个路径
属于哪个业务对象、当前用户能不能读」是**跨业务域**的知识，放在 core 会引入
core→业务 app 的反向依赖（``tests/ci/structure/test_core_no_business_deps.py``
禁止新增），因此收在项目层 ``apiSystem``，由媒体视图按需调用。

设计口径：

- **按 ``MEDIA_ROOT`` 相对路径的顶级目录 + 业务主键解析归属**，逐域对齐现有策略：
  案件/证据/案件日志/生成文书走 ``CaseAccessPolicy``；合同归档/发票/回款凭证走
  ``ContractAccessPolicy``；客户证件/财产线索走 ``ClientAccessPolicy`` 权限；
  收件箱走 ``inbox_access.can_view_message / can_view_source``；个人任务类
  （合同审查/PDF 拆分/DOC 转换/图片旋转/快递查询/续封留痕/聊天记录/Agent 附件等）
  按 ``created_by``（或会话属主）收敛；管理员口径逐个对齐各域现有实现；
- **未知或无法归属的前缀 fail-closed**（拒绝）；
- 解析失败（缺对象、坏路径段、DB 异常）一律拒绝，不把异常带成 500，也不泄露
  路径是否存在；
- 管理员口径沿用各域现有实现（``is_admin_user`` 或 ``is_superuser``），不在这里
  额外放宽。

返回值是 ``MediaAccessDecision``：``allowed`` + 便于日志排障的 ``reason``（只记
原因代号，不记文件名）。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.db import DatabaseError
from django.db.models import Q

if TYPE_CHECKING:
    from django.http import HttpRequest

logger = logging.getLogger("apps.core.media")


@dataclass(frozen=True)
class MediaAccessDecision:
    allowed: bool
    reason: str


def _allow(reason: str) -> MediaAccessDecision:
    return MediaAccessDecision(allowed=True, reason=reason)


def _deny(reason: str) -> MediaAccessDecision:
    return MediaAccessDecision(allowed=False, reason=reason)


def authorize_media_access(
    *,
    request: HttpRequest | Any,
    user: Any,
    rel_path: str,
    abs_path: Path,
) -> MediaAccessDecision:
    """判定 ``user`` 能否读取 ``rel_path`` 对应的受保护媒体文件。

    ``rel_path`` 是已收敛在 ``MEDIA_ROOT`` 内的 POSIX 相对路径（由
    ``serve_protected_media`` 经 ``to_media_abs`` 后算得）。
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return _deny("unauthenticated")

    rel = (rel_path or "").strip("/")
    parts = [part for part in rel.split("/") if part]
    if not parts:
        return _deny("empty_path")

    from apps.core.security.admin_access import is_admin_user

    if bool(getattr(settings, "PERM_OPEN_ACCESS", False)) or bool(getattr(request, "perm_open_access", False)):
        return _allow("perm_open_access")

    try:
        org_access = _resolve_org_access(request, user)
    except (DatabaseError, AttributeError, TypeError, ValueError):
        logger.warning("media_acl_org_access_failed", exc_info=True)
        org_access = None
    ctx = _AclContext(
        request=request,
        user=user,
        rel=rel,
        abs_path=abs_path,
        abs_str=str(abs_path),
        parts=parts,
        org_access=org_access,
        is_admin=is_admin_user(user),
    )
    try:
        decision = _dispatch(ctx)
        decision = _apply_client_media_owner_scope(ctx, decision)
        return _apply_client_media_scope(ctx, decision)
    except (ObjectDoesNotExist, DatabaseError, ValueError, TypeError, IndexError, KeyError):
        # 解析失败一律 fail-closed；日志只记固定文案（不记用户可控路径，防 py/log-injection）
        logger.warning("media_acl_resolution_error", exc_info=True)
        return _deny("resolution_error")


def _resolve_org_access(request: Any, user: Any) -> dict[str, Any] | None:
    """与 API 层同口径补算 org_access（团队案件授权、显式案件授权）。"""
    from apps.core.dependencies.business_organization import resolve_request_org_access

    if request is None:
        from apps.organization.middleware import get_or_compute_org_access

        return get_or_compute_org_access(user)
    return resolve_request_org_access(request, user)


@dataclass(frozen=True)
class _AclContext:
    request: Any
    user: Any
    rel: str
    abs_path: Path
    abs_str: str
    parts: list[str]
    org_access: dict[str, Any] | None
    is_admin: bool


# ── 通用策略封装 ─────────────────────────────────────────────────────────────


def _case_access(ctx: _AclContext, case_id: Any) -> bool:
    try:
        cid = int(case_id)
    except (TypeError, ValueError):
        return False
    if cid <= 0:
        return False
    from apps.cases.services.case.case_access_policy import CaseAccessPolicy

    return CaseAccessPolicy().has_access(
        case_id=cid,
        user=ctx.user,
        org_access=ctx.org_access,
        perm_open_access=False,
    )


def _contract_access(ctx: _AclContext, contract_id: Any) -> bool:
    try:
        cid = int(contract_id)
    except (TypeError, ValueError):
        return False
    if cid <= 0:
        return False
    from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy

    return ContractAccessPolicy().has_access(
        contract_id=cid,
        user=ctx.user,
        org_access=ctx.org_access,
        perm_open_access=False,
    )


def _has_client_perm(ctx: _AclContext) -> bool:
    """客户功能权限；可选的案件范围校验在分派后统一收紧。"""
    from apps.client.services.client_access_policy import ClientAccessPolicy

    return bool(ClientAccessPolicy().has_perm(ctx.user, "client.view_client"))


_CLIENT_MEDIA_ROOTS = {
    "client_docs",
    "client_identity_docs",
    "client_id_cards",
    "property_clue_attachments",
    "gsxt_reports",
}


def _client_media_owners(ctx: _AclContext) -> set[int | None]:
    """只认数据库归属，不凭目录名推断。最多取两个不同值即可识别歧义。"""
    paths = _path_candidates(ctx)
    if ctx.parts[0] == "property_clue_attachments":
        from apps.client.models import PropertyClueAttachment

        clues = PropertyClueAttachment.objects.filter(file_path__in=paths)
        return set(clues.order_by().values_list("property_clue__client_id", flat=True).distinct()[:2])
    if ctx.parts[0] == "gsxt_reports":
        from apps.automation.models import GsxtReportTask

        tasks = GsxtReportTask.objects.filter(report_file__in=paths)
        return set(tasks.order_by().values_list("client_id", flat=True).distinct()[:2])

    from apps.client.models import ClientIdentityDoc

    docs = ClientIdentityDoc.objects.filter(file_path__in=paths)
    return set(docs.order_by().values_list("client_id", flat=True).distinct()[:2])


def _client_has_visible_case(ctx: _AclContext, client_id: int) -> bool:
    from apps.cases.models import Case
    from apps.cases.services.case.case_access_policy import CaseAccessPolicy

    cases = Case.objects.filter(parties__client_id=client_id)
    return CaseAccessPolicy().filter_queryset(cases, ctx.user, ctx.org_access).exists()


def _apply_client_media_owner_scope(ctx: _AclContext, decision: MediaAccessDecision) -> MediaAccessDecision:
    """客户媒体按负责人（``Client.owner``）做行级收紧（2026-12-30 owner 决定）。

    规则：
    - 功能权限 ``client.view_client`` 已由各 resolver 前置校验，本函数不改变其拒绝分支；
    - 无法唯一解析客户（无 DB 归属 / 歧义）或存量客户 ``owner`` 为空 → 保持原决策；
    - 管理员（``is_admin`` / ``is_superuser``）→ 保持原决策（放行）；
    - 负责人本人 → 放行（``client_media_owner``）；
    - 其他仍持有权限的用户 → 拒绝（``client_media_not_owner``）。
    """
    if not decision.allowed or ctx.parts[0] not in _CLIENT_MEDIA_ROOTS:
        return decision
    owners = _client_media_owners(ctx)
    if len(owners) != 1:
        return decision
    client_id = next(iter(owners))
    if client_id is None:
        return decision

    from apps.client.models import Client

    owner_id = Client.objects.filter(pk=client_id).values_list("owner_id", flat=True).first()
    if owner_id is None:
        return decision
    if ctx.is_admin or _is_superuser(ctx):
        return decision
    if owner_id == getattr(ctx.user, "id", None):
        return _allow("client_media_owner")
    return _deny("client_media_not_owner")


def _apply_client_media_scope(ctx: _AclContext, decision: MediaAccessDecision) -> MediaAccessDecision:
    if not decision.allowed or ctx.parts[0] not in _CLIENT_MEDIA_ROOTS:
        return decision
    if not getattr(settings, "CLIENT_MEDIA_REQUIRE_CASE_ACCESS", False):
        return decision

    owners = _client_media_owners(ctx)
    if len(owners) != 1:
        return _deny("client_media_unmapped")
    client_id = next(iter(owners))
    if client_id is None:
        return _deny("client_media_unmapped")
    if not _client_has_visible_case(ctx, client_id):
        return _deny("client_media_case_denied")
    return decision


def _is_superuser(ctx: _AclContext) -> bool:
    return bool(getattr(ctx.user, "is_superuser", False))


def _int_segment(value: str) -> int | None:
    if not value or not value.isascii() or not value.isdigit():
        return None
    return int(value)


def _path_candidates(ctx: _AclContext) -> list[str]:
    """同一物理文件的常见 DB 存储形态（相对 / 带 /media/ / 绝对）。"""
    rel = ctx.rel
    return list(
        dict.fromkeys(
            [
                rel,
                f"media/{rel}",
                f"/media/{rel}",
                ctx.abs_str,
                str(Path(settings.MEDIA_ROOT) / rel),
            ]
        )
    )


# ── 分发 ─────────────────────────────────────────────────────────────────────


def _dispatch(ctx: _AclContext) -> MediaAccessDecision:
    top = ctx.parts[0]
    if top == "case_logs":
        return _resolve_case_logs(ctx)
    if top == "case_documents":
        return _resolve_case_documents(ctx)
    if top == "evidence":
        return _resolve_evidence(ctx)
    if top == "contracts":
        return _resolve_contracts(ctx)
    if top in {"client_docs", "client_identity_docs"}:
        return _resolve_client_docs(ctx)
    if top == "client_id_cards":
        return _allow_by_perm(_has_client_perm(ctx), "client_id_cards")
    if top == "property_clue_attachments":
        return _resolve_property_clue_attachments(ctx)
    if top in {"avatars", "lawyers"}:
        return _resolve_lawyer_files(ctx)
    if top == "message_hub":
        return _resolve_message_hub(ctx)
    if top == "inbox_thumbnails":
        return _resolve_inbox_thumbnail(ctx)
    if top == "automation":
        return _resolve_automation(ctx)
    if top == "court_sms":
        return _resolve_court_sms_entry(ctx)
    if top == "generated_documents":
        return _resolve_generated_documents(ctx)
    if top == "documents":
        return _resolve_documents(ctx)
    if top == "preservation_renewal":
        return _resolve_preservation_renewal(ctx)
    if top == "doc_snapshots":
        return _resolve_doc_snapshots(ctx)
    if top == "contract_review":
        return _resolve_contract_review(ctx)
    if top == "doc_converter" or top in {"doc_converter_source", "doc_converter_output", "doc_converter_zip"}:
        return _resolve_doc_converter(ctx)
    if top == "doc_convert":
        return _resolve_doc_convert(ctx)
    if top == "chat_records":
        return _resolve_chat_records(ctx)
    if top == "agent_attachments":
        return _resolve_agent_attachments(ctx)
    if top == "agent_attachment_cache":
        return _deny("agent_attachment_cache_not_directly_served")
    if top == "image_rotation":
        return _resolve_image_rotation(ctx)
    if top == "pdf_splitting":
        return _resolve_pdf_splitting(ctx)
    if top == "batch_printing":
        return _resolve_batch_printing(ctx)
    if top == "express_query":
        return _resolve_express_query(ctx)
    if top == "legal_research":
        return _resolve_legal_research(ctx)
    if top == "legal_solution":
        return _resolve_legal_solution(ctx)
    if top == "labor_arbitration":
        return _allow_by_perm(ctx.is_admin, "labor_arbitration_admin_only")
    if top == "gsxt_reports":
        return _resolve_gsxt_reports(ctx)
    if top == "document_parsing":
        return _resolve_document_parsing(ctx)
    if top == "document_recognition":
        return _resolve_document_recognition(ctx)
    if top == "temp":
        return _resolve_temp(ctx)
    if top in {"evidence_sorting", "oa_imports", "workbench_batch", "workbench_summary", "workbench_detail"}:
        return _allow_by_perm(ctx.is_admin, f"{top}_admin_only")
    # 未登记的前缀（含 demo-sessions / 未知目录）fail-closed
    return _deny("unknown_prefix")


def _allow_by_perm(allowed: bool, reason: str) -> MediaAccessDecision:
    return _allow(reason) if allowed else _deny(f"{reason}_denied")


# ── 案件域 ───────────────────────────────────────────────────────────────────


def _resolve_case_logs(ctx: _AclContext) -> MediaAccessDecision:
    from apps.automation.models import CourtDocument, ScraperTask
    from apps.cases.models import CaseLogAttachment

    attachment = CaseLogAttachment.objects.select_related("log").filter(file__in=_path_candidates(ctx)).first()
    if attachment is not None:
        return (
            _allow("case_log_attachment")
            if _case_access(ctx, attachment.log.case_id)
            else _deny("case_log_attachment_denied")
        )

    court_doc = (
        CourtDocument.objects.select_related("case", "scraper_task")
        .filter(local_file_path__in=_path_candidates(ctx))
        .first()
    )
    if court_doc is not None:
        case_id = court_doc.case_id or getattr(court_doc.scraper_task, "case_id", None)
        if case_id is not None:
            return _allow("court_document") if _case_access(ctx, case_id) else _deny("court_document_denied")
        return _allow("court_document_unbound_admin") if ctx.is_admin else _deny("court_document_unbound")

    # case_logs/{scraper_task_id}/documents/...：下载目录按任务 id 建
    if len(ctx.parts) >= 3 and ctx.parts[2] == "documents":
        task_id = _int_segment(ctx.parts[1])
        if task_id is not None:
            task = ScraperTask.objects.filter(pk=task_id).only("case_id").first()
            if task is not None:
                if task.case_id is not None:
                    return (
                        _allow("scraper_task_document")
                        if _case_access(ctx, task.case_id)
                        else _deny("scraper_task_document_denied")
                    )
                return (
                    _allow("scraper_task_document_unbound_admin")
                    if ctx.is_admin
                    else _deny("scraper_task_document_unbound")
                )

    sms_decision = _resolve_by_court_sms_path(ctx)
    if sms_decision is not None:
        return sms_decision
    return _deny("case_logs_unmapped")


def _resolve_case_documents(ctx: _AclContext) -> MediaAccessDecision:
    from apps.cases.models import CaseNumber

    # 裁判文书解析临时目录按上传人分目录（admin mixin 同款归属判定）
    if len(ctx.parts) >= 3 and ctx.parts[1] == "temp":
        owner = _int_segment(ctx.parts[2])
        if owner is not None and owner == getattr(ctx.user, "id", None):
            return _allow("case_document_temp_owner")
        return _deny("case_document_temp_denied")

    case_number = CaseNumber.objects.filter(document_file__in=_path_candidates(ctx)).first()
    if case_number is not None:
        return (
            _allow("case_number_document")
            if _case_access(ctx, case_number.case_id)
            else _deny("case_number_document_denied")
        )
    return _deny("case_documents_unmapped")


def _resolve_evidence(ctx: _AclContext) -> MediaAccessDecision:
    from apps.evidence.models import EvidenceItem, EvidenceList

    if len(ctx.parts) >= 2 and ctx.parts[1] == "files":
        item = EvidenceItem.objects.select_related("evidence_list").filter(file__in=_path_candidates(ctx)).first()
        if item is not None:
            return (
                _allow("evidence_item")
                if _case_access(ctx, item.evidence_list.case_id)
                else _deny("evidence_item_denied")
            )
        return _deny("evidence_item_unmapped")
    if len(ctx.parts) >= 2 and ctx.parts[1] == "merged":
        ev_list = EvidenceList.objects.filter(merged_pdf__in=_path_candidates(ctx)).first()
        if ev_list is not None:
            return _allow("evidence_merged") if _case_access(ctx, ev_list.case_id) else _deny("evidence_merged_denied")
        return _deny("evidence_merged_unmapped")
    return _deny("evidence_unmapped")


# ── 合同域 ───────────────────────────────────────────────────────────────────


def _resolve_contracts(ctx: _AclContext) -> MediaAccessDecision:
    from apps.contracts.models import ClientPaymentRecord, ContractPayment, Invoice

    if len(ctx.parts) < 2:
        return _deny("contracts_unmapped")
    sub = ctx.parts[1]

    if sub == "finalized":
        finalized_contract_id = _int_segment(ctx.parts[2]) if len(ctx.parts) >= 4 else None
        if finalized_contract_id is None:
            return _deny("contract_finalized_bad_path")
        return (
            _allow("contract_finalized")
            if _contract_access(ctx, finalized_contract_id)
            else _deny("contract_finalized_denied")
        )

    if sub == "invoices":
        invoice = (
            Invoice.objects.select_related("payment", "contract").filter(file_path__in=_path_candidates(ctx)).first()
        )
        contract_id: Any = None
        if invoice is not None:
            contract_id = invoice.contract_id or getattr(invoice.payment, "contract_id", None)
        if contract_id is None and len(ctx.parts) >= 4:
            owner = ctx.parts[2]
            if owner.startswith("c") and owner[1:].isdigit():
                contract_id = int(owner[1:])
            elif owner.isdigit():
                payment = ContractPayment.objects.filter(pk=int(owner)).only("contract_id").first()
                if payment is not None:
                    contract_id = payment.contract_id
        if contract_id is None:
            return _deny("contract_invoice_unmapped")
        return _allow("contract_invoice") if _contract_access(ctx, contract_id) else _deny("contract_invoice_denied")

    if sub == "client_payments":
        record_id = _int_segment(ctx.parts[2]) if len(ctx.parts) >= 4 else None
        if record_id is None:
            return _deny("contract_client_payment_bad_path")
        record = ClientPaymentRecord.objects.filter(pk=record_id).only("contract_id").first()
        if record is None:
            return _deny("contract_client_payment_missing")
        return (
            _allow("contract_client_payment")
            if _contract_access(ctx, record.contract_id)
            else _deny("contract_client_payment_denied")
        )

    # contracts/payments、contracts/edited 等常量目录当前无写入方，fail-closed
    return _deny("contracts_unmapped")


# ── 客户域 ───────────────────────────────────────────────────────────────────


def _resolve_client_docs(ctx: _AclContext) -> MediaAccessDecision:
    from apps.client.models import ClientIdentityDoc

    if not _has_client_perm(ctx):
        return _deny("client_docs_perm_denied")
    # 识别任务临时上传不可由 /media/ 直读（非用户可见 URL）
    if len(ctx.parts) >= 2 and ctx.parts[1] == "recognize":
        return _allow("client_docs_recognize_admin") if ctx.is_admin else _deny("client_docs_recognize_denied")

    # 客户证件目录（client_docs / client_identity_docs）一律以 DB 登记归属为准：
    # 证件与工商报告落库时都会写 ClientIdentityDoc.file_path（含 GSXT 保存路径
    # 与上传后改名回写）；不再按「目录里有已存在客户 id」推断，避免目录内孤儿/
    # 临时产物被任意持有 client.view_client 的用户读取。
    doc = ClientIdentityDoc.objects.filter(file_path__in=_path_candidates(ctx)).only("client_id").first()
    if doc is not None:
        return _allow("client_identity_doc")
    return _deny("client_docs_unmapped")


def _resolve_property_clue_attachments(ctx: _AclContext) -> MediaAccessDecision:
    from apps.client.models import PropertyClue, PropertyClueAttachment

    if not _has_client_perm(ctx):
        return _deny("property_clue_perm_denied")
    attachment = (
        PropertyClueAttachment.objects.select_related("property_clue")
        .filter(file_path__in=_path_candidates(ctx))
        .first()
    )
    if attachment is not None:
        return _allow("property_clue_attachment")
    clue_id = _int_segment(ctx.parts[1]) if len(ctx.parts) >= 3 else None
    if clue_id is not None and PropertyClue.objects.filter(pk=clue_id).exists():
        return _allow("property_clue_by_id")
    return _deny("property_clue_unmapped")


def _resolve_lawyer_files(ctx: _AclContext) -> MediaAccessDecision:
    from apps.organization.models import Lawyer
    from apps.organization.services.access.organization_access_policy import OrganizationAccessPolicy

    candidates = _path_candidates(ctx)
    lawyer = (
        Lawyer.objects.filter(Q(avatar__in=candidates) | Q(license_pdf__in=candidates))
        .only("id", "law_firm_id")
        .first()
    )
    if lawyer is None:
        return _deny("lawyer_file_unmapped")
    if lawyer.id == getattr(ctx.user, "id", None) or OrganizationAccessPolicy().can_read_lawyer(ctx.user, lawyer):
        return _allow("lawyer_profile_file")
    return _deny("lawyer_file_denied")


# ── 收件箱 / 消息 ────────────────────────────────────────────────────────────


def _resolve_message_hub(ctx: _AclContext) -> MediaAccessDecision:
    from apps.message_hub.models import ClientUploadLink, InboxMessage, MessageSource
    from apps.message_hub.services.inbox_access import can_view_message, can_view_source

    if len(ctx.parts) < 2:
        return _deny("message_hub_unmapped")
    sub = ctx.parts[1]

    if sub in {"imap", "ews"}:
        source_id = _int_segment(ctx.parts[2]) if len(ctx.parts) >= 4 else None
        if source_id is None:
            return _deny("message_hub_source_bad_path")
        source = MessageSource.objects.select_related("credential").filter(pk=source_id).first()
        if source is None:
            return _deny("message_hub_source_missing")
        return _allow("message_source") if can_view_source(ctx.user, source) else _deny("message_source_denied")

    if sub == "client":
        link_id = _int_segment(ctx.parts[2]) if len(ctx.parts) >= 4 else None
        if link_id is not None:
            link = ClientUploadLink.objects.filter(pk=link_id).only("created_by_id").first()
            if link is not None:
                if ctx.is_admin or link.created_by_id == getattr(ctx.user, "id", None):
                    return _allow("client_upload_link")
                return _deny("client_upload_link_denied")

    if sub == "manual":
        # manual 来源是所有律师共用一行 MessageSource，归属在 InboxMessage.uploaded_by 上
        decision = _resolve_inbox_message_by_path(ctx)
        if decision is not None:
            return decision
        return _deny("message_hub_manual_unmapped")

    if sub == "court_inbox" and len(ctx.parts) >= 4:
        # 一张网历史目录：路径第二段是 32hex 消息标识，不是主键，需查 attachments_meta
        decision = _resolve_inbox_message_by_path(ctx)
        if decision is not None:
            return decision
        return _deny("message_hub_court_inbox_unmapped")

    # 其余子目录同样尝试按 attachments_meta 归属；找不到则 fail-closed
    decision = _resolve_inbox_message_by_path(ctx)
    if decision is not None:
        return decision
    return _deny("message_hub_unmapped")


def _inbox_messages_by_json_contains(candidates: list[str]) -> list[Any]:
    """按 ``attachments_meta`` 里的 ``local_path`` 找消息。

    PostgreSQL 用 JSONB ``@>`` 精确命中；SQLite（本地单测/开发）不支持 JSON
    contains，回退到 Python 侧扫描（只取判定所需列，限制上限避免全表载入）。
    """
    from django.db import NotSupportedError

    from apps.message_hub.models import InboxMessage

    base = (
        InboxMessage.objects.select_related("source__credential")
        .only("id", "uploaded_by_id", "source_id", "attachments_meta", "received_at")
        .order_by("-received_at", "-id")
    )
    found: list[Any] = []
    seen: set[int] = set()
    try:
        for candidate in candidates:
            for msg in base.filter(attachments_meta__contains=[{"local_path": candidate}])[:50]:
                if msg.pk not in seen:
                    seen.add(msg.pk)
                    found.append(msg)
        return found
    except NotSupportedError:
        scanned = 0
        for msg in base.iterator():
            scanned += 1
            if _message_has_local_path(msg, candidates):
                found.append(msg)
                if len(found) >= 50:
                    break
            if scanned >= 5000:
                break
        return found


def _resolve_inbox_message_by_path(ctx: _AclContext) -> MediaAccessDecision | None:
    from apps.message_hub.models import InboxMessage
    from apps.message_hub.services.inbox_access import can_view_message

    candidates = _path_candidates(ctx)
    messages = _inbox_messages_by_json_contains(candidates)
    if not messages and len(ctx.parts) >= 3 and ctx.parts[1] == "manual":
        # 兜底：manual 来源目录第二段是共享 source id，按来源扫描确认归属
        source_id = _int_segment(ctx.parts[2])
        if source_id is not None:
            messages = [
                msg
                for msg in InboxMessage.objects.select_related("source__credential")
                .filter(source_id=source_id)
                .only("id", "uploaded_by_id", "source_id", "attachments_meta")
                .order_by("-received_at", "-id")[:1000]
                if _message_has_local_path(msg, candidates)
            ]
    if not messages:
        return None
    for msg in messages:
        if can_view_message(ctx.user, msg):
            return _allow("inbox_message")
    return _deny("inbox_message_denied")


def _message_has_local_path(msg: Any, candidates: list[str]) -> bool:
    metas = getattr(msg, "attachments_meta", None) or []
    for meta in metas:
        if not isinstance(meta, dict):
            continue
        local = str(meta.get("local_path") or "").strip()
        if not local:
            continue
        if local in candidates:
            return True
        normalized = local.replace("\\", "/")
        if "/media/" in normalized and normalized.split("/media/", 1)[1] == candidates[0]:
            return True
    return False


def _resolve_inbox_thumbnail(ctx: _AclContext) -> MediaAccessDecision:
    from apps.message_hub.models import InboxMessage
    from apps.message_hub.services.inbox_access import can_view_message

    msg_id = _int_segment(ctx.parts[1]) if len(ctx.parts) >= 3 else None
    if msg_id is None:
        return _deny("inbox_thumbnail_bad_path")
    msg = InboxMessage.objects.select_related("source__credential").filter(pk=msg_id).first()
    if msg is None:
        return _deny("inbox_thumbnail_missing")
    return _allow("inbox_thumbnail") if can_view_message(ctx.user, msg) else _deny("inbox_thumbnail_denied")


# ── 自动化 / 法院短信 ─────────────────────────────────────────────────────────


def _resolve_automation(ctx: _AclContext) -> MediaAccessDecision:
    from apps.automation.models import InvoiceRecognitionTask

    if len(ctx.parts) < 2:
        return _deny("automation_unmapped")
    sub = ctx.parts[1]

    if sub == "invoices":
        task_id = _int_segment(ctx.parts[2]) if len(ctx.parts) >= 4 else None
        if task_id is None:
            return _deny("automation_invoice_bad_path")
        task = InvoiceRecognitionTask.objects.filter(pk=task_id).only("created_by_id").first()
        if task is None:
            return _deny("automation_invoice_missing")
        if _is_superuser(ctx) or task.created_by_id == getattr(ctx.user, "id", None):
            return _allow("automation_invoice")
        return _deny("automation_invoice_denied")

    if sub in {"processed", "screenshots", "captcha_pending"}:
        return _allow("automation_admin_tool") if ctx.is_admin else _deny("automation_admin_tool_denied")

    # automation/uploads：客户转交材料/收件箱桥接落盘，归属记在 CourtSMS.document_file_paths
    if sub == "uploads":
        decision = _resolve_by_court_sms_path(ctx)
        if decision is not None:
            return decision
        return _deny("automation_uploads_unmapped")

    # automation/downloads/{task_x}/...：旧版法院文书下载落点，归属记在 CourtDocument.local_file_path
    if sub == "downloads":
        from apps.automation.models import CourtDocument

        court_doc = (
            CourtDocument.objects.select_related("case", "scraper_task")
            .filter(local_file_path__in=_path_candidates(ctx))
            .first()
        )
        if court_doc is not None:
            case_id = court_doc.case_id or getattr(court_doc.scraper_task, "case_id", None)
            if case_id is not None:
                return _allow("court_document") if _case_access(ctx, case_id) else _deny("court_document_denied")
            return _allow("court_document_unbound_admin") if ctx.is_admin else _deny("court_document_unbound")
        return _deny("automation_downloads_unmapped")

    return _deny("automation_unmapped")


def _court_sms_by_json_paths(candidates: list[str]) -> list[Any]:
    """按 ``CourtSMS.document_file_paths`` 反查短信记录（JSON 数组里存绝对/相对路径）。

    PostgreSQL 用 JSONB ``@>`` 命中；SQLite 不支持 JSON contains，回退到 Python
    侧扫描（只取判定所需列，限制扫描上限）。
    """
    from django.db import NotSupportedError

    from apps.automation.models import CourtSMS

    base = CourtSMS.objects.only("id", "case_id", "created_by_id", "document_file_paths").order_by("-id")
    found: list[Any] = []
    seen: set[int] = set()
    try:
        for candidate in candidates:
            for sms in base.filter(document_file_paths__contains=[candidate])[:20]:
                if sms.pk not in seen:
                    seen.add(sms.pk)
                    found.append(sms)
        return found
    except NotSupportedError:
        scanned = 0
        for sms in base.iterator():
            scanned += 1
            raw_paths = sms.document_file_paths if isinstance(sms.document_file_paths, list) else []
            normalized = [str(item).replace("\\", "/") for item in raw_paths]
            matched = False
            for candidate in candidates:
                if candidate in normalized:
                    matched = True
                    break
                if "/media/" in candidate:
                    tail = candidate.split("/media/", 1)[1]
                    if any("/media/" in p and p.split("/media/", 1)[1] == tail for p in normalized):
                        matched = True
                        break
            if matched:
                found.append(sms)
                if len(found) >= 20:
                    break
            if scanned >= 5000:
                break
        return found


def _court_sms_unbound_allowed(ctx: _AclContext, sms: Any) -> bool:
    """未绑案短信：仅管理员或创建人本人可读（无主历史行仅管理员可见）。"""
    if ctx.is_admin or _is_superuser(ctx):
        return True
    created_by_id = getattr(sms, "created_by_id", None)
    return created_by_id is not None and created_by_id == getattr(ctx.user, "id", None)


def _resolve_by_court_sms_path(ctx: _AclContext) -> MediaAccessDecision | None:
    """按 ``CourtSMS.document_file_paths`` 反查归属（存绝对路径或相对路径）。"""
    sms_list = _court_sms_by_json_paths(_path_candidates(ctx))
    if not sms_list:
        return None
    for sms in sms_list:
        if sms.case_id is None:
            if _court_sms_unbound_allowed(ctx, sms):
                return _allow("court_sms_owner")
            continue
        if _case_access(ctx, sms.case_id):
            return _allow("court_sms_document")
    return _deny("court_sms_document_denied")


def _resolve_court_sms_entry(ctx: _AclContext) -> MediaAccessDecision:
    from apps.automation.models import CourtSMS

    if len(ctx.parts) < 3 or ctx.parts[1] != "entry":
        return _deny("court_sms_unmapped")
    sms_id = _int_segment(ctx.parts[2])
    if sms_id is None:
        return _deny("court_sms_bad_path")
    sms = CourtSMS.objects.filter(pk=sms_id).only("id", "case_id", "created_by_id").first()
    if sms is None:
        return _deny("court_sms_missing")
    if sms.case_id is None:
        return _allow("court_sms_owner") if _court_sms_unbound_allowed(ctx, sms) else _deny("court_sms_entry_denied")
    return _allow("court_sms_entry") if _case_access(ctx, sms.case_id) else _deny("court_sms_entry_denied")


# ── 文书生成 / 模板 / 文档工作面 ──────────────────────────────────────────────


def _resolve_generated_documents(ctx: _AclContext) -> MediaAccessDecision:
    from apps.documents.models import GenerationTask

    task = (
        GenerationTask.objects.filter(result_file__in=_path_candidates(ctx))
        .only("case_id", "contract_id", "created_by_id")
        .first()
    )
    if task is not None:
        if task.case_id is not None:
            return (
                _allow("generation_task_case")
                if _case_access(ctx, task.case_id)
                else _deny("generation_task_case_denied")
            )
        if task.contract_id is not None:
            return (
                _allow("generation_task_contract")
                if _contract_access(ctx, task.contract_id)
                else _deny("generation_task_contract_denied")
            )
        if task.created_by_id is not None and task.created_by_id == getattr(ctx.user, "id", None):
            return _allow("generation_task_owner")
        return _allow("generation_task_admin") if ctx.is_admin else _deny("generation_task_denied")

    # generated_documents/case_{case_id}/...（LitigationAI 生成链路）
    if len(ctx.parts) >= 2 and ctx.parts[1].startswith("case_"):
        case_id = _int_segment(ctx.parts[1][len("case_") :])
        if case_id is not None:
            return (
                _allow("generated_documents_case")
                if _case_access(ctx, case_id)
                else _deny("generated_documents_case_denied")
            )
    return _deny("generated_documents_unmapped")


def _resolve_documents(ctx: _AclContext) -> MediaAccessDecision:
    from apps.documents.models import ExternalTemplate

    if len(ctx.parts) < 2:
        return _deny("documents_unmapped")

    if ctx.parts[1] == "external_templates":
        template = ExternalTemplate.objects.filter(file_path__in=_path_candidates(ctx)).only("law_firm_id").first()
        if template is None:
            return _deny("external_template_unmapped")
        if _is_superuser(ctx) or (
            getattr(ctx.user, "law_firm_id", None) is not None
            and template.law_firm_id == getattr(ctx.user, "law_firm_id", None)
        ):
            return _allow("external_template")
        return _deny("external_template_denied")

    if ctx.parts[1] == "external_filled":
        case_id = _int_segment(ctx.parts[2]) if len(ctx.parts) >= 4 else None
        if case_id is None:
            return _deny("external_filled_bad_path")
        return _allow("external_filled") if _case_access(ctx, case_id) else _deny("external_filled_denied")

    return _deny("documents_unmapped")


def _resolve_preservation_renewal(ctx: _AclContext) -> MediaAccessDecision:
    from apps.documents.models import PreservationRenewalRecord

    if len(ctx.parts) < 2:
        return _deny("preservation_renewal_unmapped")

    record = None
    if ctx.parts[1] == "output":
        record = (
            PreservationRenewalRecord.objects.filter(output_file__in=_path_candidates(ctx))
            .only("created_by_id")
            .first()
        )
    elif ctx.parts[1] == "source" and len(ctx.parts) >= 4:
        record_id = _int_segment(ctx.parts[2])
        if record_id is not None:
            record = PreservationRenewalRecord.objects.filter(pk=record_id).only("created_by_id").first()
    if record is None:
        return _deny("preservation_renewal_unmapped")
    if ctx.is_admin or record.created_by_id == getattr(ctx.user, "id", None):
        return _allow("preservation_renewal_record")
    return _deny("preservation_renewal_denied")


def _resolve_doc_snapshots(ctx: _AclContext) -> MediaAccessDecision:
    from apps.doc_workspace.models import DocSnapshot

    snapshots = list(
        DocSnapshot.objects.filter(storage_path__in=_path_candidates(ctx))
        .only("owner_kind", "owner_id")
        .order_by("id")[:20]
    )
    if not snapshots:
        return _deny("doc_snapshot_unmapped")
    for snap in snapshots:
        if snap.owner_kind == "case" and _case_access(ctx, snap.owner_id):
            return _allow("doc_snapshot_case")
        if snap.owner_kind == "contract" and _contract_access(ctx, snap.owner_id):
            return _allow("doc_snapshot_contract")
    return _deny("doc_snapshot_denied")


# ── 合同审查 / 转换 / 拆分 / 图片旋转 ─────────────────────────────────────────


def _resolve_contract_review(ctx: _AclContext) -> MediaAccessDecision:
    from apps.contract_review.models import DocumentVersion, ReviewTask

    candidates = _path_candidates(ctx)
    tasks = list(
        ReviewTask.objects.filter(
            Q(original_file__in=candidates) | Q(output_file__in=candidates) | Q(pdf_cache_file__in=candidates)
        ).only("user_id")[:50]
    )
    if not tasks:
        tasks = [
            version.task
            for version in DocumentVersion.objects.select_related("task").filter(file_path__in=candidates)[:50]
        ]
    if not tasks:
        return _deny("contract_review_unmapped")
    user_id = getattr(ctx.user, "id", None)
    if _is_superuser(ctx) or any(task.user_id == user_id for task in tasks if user_id is not None):
        return _allow("contract_review_task")
    return _deny("contract_review_denied")


def _resolve_doc_converter(ctx: _AclContext) -> MediaAccessDecision:
    from apps.doc_converter.models import DocConverterItem, DocConverterJob

    candidates = _path_candidates(ctx)
    job: Any = None
    item = (
        DocConverterItem.objects.select_related("job")
        .filter(Q(source_file__in=candidates) | Q(converted_file__in=candidates))
        .first()
    )
    if item is not None:
        job = item.job
    if job is None:
        job = DocConverterJob.objects.filter(output_zip__in=candidates).only("created_by_id").first()
    if job is None and ctx.parts[0] == "doc_converter" and len(ctx.parts) >= 3 and ctx.parts[1] == "jobs":
        job_id = ctx.parts[2]
        try:
            import uuid

            uuid.UUID(job_id)
        except ValueError:
            job_id = ""
        if job_id:
            job = DocConverterJob.objects.filter(pk=job_id).only("created_by_id").first()
    if job is None:
        return _deny("doc_converter_unmapped")
    if _is_superuser(ctx) or job.created_by_id == getattr(ctx.user, "id", None):
        return _allow("doc_converter_job")
    return _deny("doc_converter_denied")


def _resolve_doc_convert(ctx: _AclContext) -> MediaAccessDecision:
    from apps.doc_convert.models import DocConvertRecord

    record = DocConvertRecord.objects.filter(output_file__in=_path_candidates(ctx)).only("created_by_id").first()
    if record is None:
        return _deny("doc_convert_unmapped")
    if _is_superuser(ctx) or record.created_by_id == getattr(ctx.user, "id", None):
        return _allow("doc_convert_record")
    return _deny("doc_convert_denied")


def _resolve_pdf_splitting(ctx: _AclContext) -> MediaAccessDecision:
    from apps.pdf_splitting.models import PdfSplitJob

    if len(ctx.parts) < 4 or ctx.parts[1] != "jobs":
        # ocr_cache 等内部目录不直接对外
        return _deny("pdf_splitting_not_job_path")
    job_id = ctx.parts[2]
    try:
        import uuid

        uuid.UUID(job_id)
    except ValueError:
        return _deny("pdf_splitting_bad_job_id")
    job = PdfSplitJob.objects.filter(pk=job_id).only("created_by_id").first()
    if job is None:
        return _deny("pdf_splitting_job_missing")
    if ctx.is_admin or job.created_by_id == getattr(ctx.user, "id", None):
        return _allow("pdf_splitting_job")
    return _deny("pdf_splitting_denied")


def _resolve_batch_printing(ctx: _AclContext) -> MediaAccessDecision:
    from apps.batch_printing.models import BatchPrintJob

    if len(ctx.parts) < 4 or ctx.parts[1] != "jobs":
        return _deny("batch_printing_unmapped")
    job_id = ctx.parts[2]
    try:
        import uuid

        uuid.UUID(job_id)
    except ValueError:
        return _deny("batch_printing_bad_job_id")
    job = BatchPrintJob.objects.filter(pk=job_id).only("created_by_id").first()
    if job is None:
        return _deny("batch_printing_job_missing")
    if ctx.is_admin or job.created_by_id == getattr(ctx.user, "id", None):
        return _allow("batch_printing_job")
    return _deny("batch_printing_denied")


def _resolve_image_rotation(ctx: _AclContext) -> MediaAccessDecision:
    from apps.image_rotation.models import ImageRotationJob

    if len(ctx.parts) >= 4 and ctx.parts[1] == "jobs":
        job_id = ctx.parts[2]
        try:
            import uuid

            uuid.UUID(job_id)
        except ValueError:
            return _deny("image_rotation_bad_job_id")
        job = ImageRotationJob.objects.filter(pk=job_id).only("created_by_id").first()
        if job is None:
            return _deny("image_rotation_job_missing")
        if _is_superuser(ctx) or job.created_by_id == getattr(ctx.user, "id", None):
            return _allow("image_rotation_job")
        return _deny("image_rotation_denied")

    # 旧版导出产物（image_rotation/{filename}）由无状态 /export 生成，按导出 URL 反查任务
    candidates = _path_candidates(ctx)
    job = (
        ImageRotationJob.objects.filter(Q(export_zip_url__in=candidates) | Q(export_pdf_url__in=candidates))
        .only("created_by_id")
        .first()
    )
    if job is not None:
        if _is_superuser(ctx) or job.created_by_id == getattr(ctx.user, "id", None):
            return _allow("image_rotation_export")
        return _deny("image_rotation_export_denied")
    # 无任务归属的即时导出（管理页面工具）：仅管理员可直读
    return _allow("image_rotation_legacy_admin") if ctx.is_admin else _deny("image_rotation_legacy_denied")


# ── 其他域 ───────────────────────────────────────────────────────────────────


def _resolve_chat_records(ctx: _AclContext) -> MediaAccessDecision:
    from apps.chat_records.models import ChatRecordExportTask, ChatRecordRecording, ChatRecordScreenshot

    if len(ctx.parts) < 3:
        return _deny("chat_records_unmapped")
    sub = ctx.parts[1]
    candidates = _path_candidates(ctx)
    project = None
    if sub == "screenshots":
        row = ChatRecordScreenshot.objects.select_related("project").filter(image__in=candidates).first()
        if row is None and len(ctx.parts) >= 4:
            row = ChatRecordScreenshot.objects.select_related("project").filter(pk=_uuid_or_none(ctx.parts[2])).first()
        project = getattr(row, "project", None)
    elif sub == "recordings":
        row = ChatRecordRecording.objects.select_related("project").filter(video__in=candidates).first()
        if row is None and len(ctx.parts) >= 4:
            row = ChatRecordRecording.objects.select_related("project").filter(pk=_uuid_or_none(ctx.parts[2])).first()
        project = getattr(row, "project", None)
    elif sub == "exports":
        row = ChatRecordExportTask.objects.select_related("project").filter(output_file__in=candidates).first()
        if row is None and len(ctx.parts) >= 4:
            row = ChatRecordExportTask.objects.select_related("project").filter(pk=_uuid_or_none(ctx.parts[2])).first()
        project = getattr(row, "project", None)
    else:
        return _deny("chat_records_unmapped")

    if project is None:
        return _deny("chat_records_unmapped")
    if ctx.is_admin or project.created_by_id == getattr(ctx.user, "id", None):
        return _allow("chat_record_project")
    return _deny("chat_records_denied")


def _uuid_or_none(raw: str) -> Any:
    import uuid

    try:
        return uuid.UUID(raw)
    except ValueError:
        return None


def _resolve_agent_attachments(ctx: _AclContext) -> MediaAccessDecision:
    from apps.agent.models import AgentAttachment

    attachment = (
        AgentAttachment.objects.select_related("session")
        .filter(storage_path__in=_path_candidates(ctx))
        .only("session__user_id")
        .first()
    )
    if attachment is None:
        return _deny("agent_attachment_unmapped")
    owner_id = attachment.session.user_id
    if owner_id is not None and owner_id == getattr(ctx.user, "id", None):
        return _allow("agent_attachment_session_owner")
    # 与 get_attachment_for_user 同口径：非会话属主一律拒绝（管理员也不豁免）
    return _deny("agent_attachment_denied")


def _resolve_express_query(ctx: _AclContext) -> MediaAccessDecision:
    from apps.express_query.models import ExpressQueryTask

    candidates = _path_candidates(ctx)
    task = (
        ExpressQueryTask.objects.filter(Q(waybill_image__in=candidates) | Q(result_pdf__in=candidates))
        .only("created_by_id")
        .first()
    )
    if task is None:
        return _deny("express_query_unmapped")
    if ctx.is_admin or task.created_by_id == getattr(ctx.user, "id", None):
        return _allow("express_query_task")
    return _deny("express_query_denied")


def _resolve_legal_research(ctx: _AclContext) -> MediaAccessDecision:
    from apps.legal_research.models import CaseDownloadTask, LegalResearchResult

    if len(ctx.parts) >= 3 and ctx.parts[1] == "case_download":
        task_id = _int_segment(ctx.parts[2])
        if task_id is None:
            return _deny("legal_research_case_download_bad_path")
        task = CaseDownloadTask.objects.filter(pk=task_id).only("created_by_id").first()
        if task is None:
            return _deny("legal_research_case_download_missing")
        if ctx.is_admin or task.created_by_id == getattr(ctx.user, "id", None):
            return _allow("legal_research_case_download")
        return _deny("legal_research_case_download_denied")

    candidates = _path_candidates(ctx)
    result = (
        LegalResearchResult.objects.select_related("task__credential__lawyer").filter(pdf_file__in=candidates).first()
    )
    if result is None and len(ctx.parts) >= 3:
        result_id = _int_segment(ctx.parts[1])
        if result_id is not None:
            result = LegalResearchResult.objects.select_related("task__credential__lawyer").filter(pk=result_id).first()
    if result is None:
        return _deny("legal_research_unmapped")

    task = result.task
    if _is_superuser(ctx) or task.created_by_id == getattr(ctx.user, "id", None):
        return _allow("legal_research_result")
    # 安全专项 R2-10：取消「同所即可读他人法律检索 PDF」——检索结果含个案策略/案情
    # 摘要，按创建人（或 credential 的律师本人）做行级收敛；同所共享需产品明确并补审计。
    credential = task.credential if task.credential_id else None
    if credential is not None:
        lawyer = getattr(credential, "lawyer", None)
        if lawyer is not None and lawyer.id == getattr(ctx.user, "id", None):
            return _allow("legal_research_credential_owner")
        if lawyer is not None and lawyer.law_firm_id == getattr(ctx.user, "law_firm_id", None):
            return _deny("legal_research_same_firm_not_shared")
    return _deny("legal_research_denied")


def _resolve_legal_solution(ctx: _AclContext) -> MediaAccessDecision:
    from apps.legal_solution.models import SolutionTask

    task = SolutionTask.objects.filter(pdf_file__in=_path_candidates(ctx)).only("created_by_id").first()
    if task is None:
        return _deny("legal_solution_unmapped")
    if _is_superuser(ctx) or task.created_by_id == getattr(ctx.user, "id", None):
        return _allow("legal_solution_task")
    return _deny("legal_solution_denied")


def _resolve_gsxt_reports(ctx: _AclContext) -> MediaAccessDecision:
    from apps.automation.models import GsxtReportTask

    task = GsxtReportTask.objects.filter(report_file__in=_path_candidates(ctx)).only("client_id").first()
    if task is None:
        return _deny("gsxt_report_unmapped")
    if _has_client_perm(ctx):
        return _allow("gsxt_report_client_perm")
    return _deny("gsxt_report_denied")


def _resolve_document_parsing(ctx: _AclContext) -> MediaAccessDecision:
    from apps.document_parsing.models import DocumentParsingTask

    if len(ctx.parts) < 2 or ctx.parts[1] != "uploads":
        return _deny("document_parsing_unmapped")
    task = DocumentParsingTask.objects.filter(file_path__in=_path_candidates(ctx)).only("created_by_id").first()
    if task is None:
        return _deny("document_parsing_unmapped")
    # 安全专项 R2-10：NULL 归属任务（存量/后台创建）不再对任意登录用户放行——
    # 只有管理员可读，普通用户必须确认任务归属本人。API 侧已从 2026 起记录
    # created_by（parsing_api.py），新任务不再为 NULL。
    if ctx.is_admin or task.created_by_id == getattr(ctx.user, "id", None):
        return _allow("document_parsing_task")
    if task.created_by_id is None:
        return _deny("document_parsing_unowned_task")
    return _deny("document_parsing_denied")


def _resolve_document_recognition(ctx: _AclContext) -> MediaAccessDecision:
    from apps.document_recognition.models import DocumentRecognitionTask

    if len(ctx.parts) >= 2 and ctx.parts[1] == "ocr_cache":
        return _deny("document_recognition_cache_not_directly_served")
    candidates = _path_candidates(ctx)
    task = (
        DocumentRecognitionTask.objects.filter(
            Q(file_path__in=candidates) | Q(renamed_file_path__in=candidates) | Q(source_document_path__in=candidates)
        )
        .only("created_by_id")
        .first()
    )
    if task is None:
        return _deny("document_recognition_unmapped")
    # 安全专项 R2-10：与 document_parsing 同口径——NULL 归属存量任务仅管理员可读，
    # 不再对任意已登录用户放行（API 侧已记录 created_by）。
    if ctx.is_admin or task.created_by_id == getattr(ctx.user, "id", None):
        return _allow("document_recognition_task")
    if task.created_by_id is None:
        return _deny("document_recognition_unowned_task")
    return _deny("document_recognition_denied")


def _resolve_temp(ctx: _AclContext) -> MediaAccessDecision:
    # 身份证合并临时图按上传人目录存放（temp/{user_id}/...），仅本人可读
    if len(ctx.parts) >= 3:
        owner = _int_segment(ctx.parts[1])
        if owner is not None and owner == getattr(ctx.user, "id", None):
            return _allow("temp_owner")
    return _deny("temp_denied")
