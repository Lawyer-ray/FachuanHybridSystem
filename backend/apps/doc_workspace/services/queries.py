"""API 层要用的**只读查询**集中在这里。

## 为什么单独一个模块

四层架构的守门（`tests/ci/structure/test_four_layer_architecture.py`）禁止 API 层
直接写 `Model.objects.filter(...)`：接口层只做「参数 → service → 响应」的翻译，
数据访问下沉，才能保证同一套房口径（租户/权限/软删）只有一处实现。

这里的函数刻意只做查询、不带业务判断——带判断的（状态迁移、落笔、统计）都在
`review_model` / `write_service` 里。
"""

from __future__ import annotations

from typing import Any

from apps.core.exceptions import PermissionDenied, ValidationException

from ..models import Finding, FindingStatus, Playbook, ReviewRun


def ensure_owner_access(*, kind: str, owner_id: int, user: Any, org_access: Any) -> None:
    """按 `(owner_kind, owner_id)` 做行级 ACL（复用合同/案件既有策略，未登录直接 403）。"""
    if user is None:
        raise PermissionDenied(message="未登录，无法访问该审查轮次", code="UNAUTHENTICATED")
    if kind == "case":
        from apps.cases.services.case.case_access_policy import CaseAccessPolicy

        CaseAccessPolicy().ensure_access(case_id=owner_id, user=user, org_access=org_access)
        return
    if kind == "contract":
        from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy

        ContractAccessPolicy().ensure_access(contract_id=owner_id, user=user, org_access=org_access)
        return
    raise ValidationException(message=f"不支持的所属类型：{kind}", errors={"kind": kind})


def get_playbook(playbook_id: int) -> Playbook | None:
    return Playbook.objects.filter(id=playbook_id).first()


def latest_run(*, kind: str, owner_id: int, subpath: str, user: Any = None, org_access: Any = None) -> ReviewRun | None:
    ensure_owner_access(kind=kind, owner_id=owner_id, user=user, org_access=org_access)
    return (
        ReviewRun.objects.filter(owner_kind=kind, owner_id=owner_id, subpath=subpath)
        .order_by("-created_at", "-id")
        .first()
    )


def get_run(run_id: int, user: Any = None, org_access: Any = None) -> ReviewRun | None:
    run = ReviewRun.objects.filter(id=run_id).first()
    if run is None:
        return None
    ensure_owner_access(kind=run.owner_kind, owner_id=run.owner_id, user=user, org_access=org_access)
    return run


def get_finding(finding_id: int, user: Any = None, org_access: Any = None) -> Finding | None:
    finding = Finding.objects.filter(id=finding_id).select_related("run").first()
    if finding is None:
        return None
    ensure_owner_access(
        kind=finding.run.owner_kind,
        owner_id=finding.run.owner_id,
        user=user,
        org_access=org_access,
    )
    return finding


def proposed_findings(run: ReviewRun, *, severity: str = "", kinds: list[str] | None = None) -> list[Finding]:
    qs = Finding.objects.filter(run=run, status=FindingStatus.PROPOSED)
    if severity:
        qs = qs.filter(severity=severity)
    if kinds:
        qs = qs.filter(kind__in=kinds)
    return list(qs.select_related("run"))


def document_template_file(template_id: int) -> tuple[Any | None, str]:
    """取模板对象与它的磁盘路径（路径不可用时返回空串）。"""
    from pathlib import Path

    from apps.documents.models import DocumentTemplate

    template = DocumentTemplate.objects.filter(id=template_id).first()
    if template is None:
        return None, ""
    location = template.get_file_location()
    if not location or not Path(location).exists():
        return template, ""
    return template, str(location)


__all__ = [
    "document_template_file",
    "ensure_owner_access",
    "get_finding",
    "get_playbook",
    "get_run",
    "latest_run",
    "proposed_findings",
]
