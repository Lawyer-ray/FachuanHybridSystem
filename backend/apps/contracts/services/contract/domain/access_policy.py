"""Business logic services."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from asgiref.sync import sync_to_async
from django.db.models import Q, QuerySet

from apps.contracts.models import Contract, ContractAssignment
from apps.core.exceptions import PermissionDenied
from apps.core.security import OrgAllowedLawyersMixin

if TYPE_CHECKING:
    from apps.core.security.access_context import AccessContext


class ContractAccessRepo:
    def has_assignment_access(self, *, contract_id: int, lawyer_ids: Iterable[int]) -> bool:  # pragma: no cover
        lawyer_ids_list = list(lawyer_ids)
        if not lawyer_ids_list:
            return False
        return ContractAssignment.objects.filter(contract_id=contract_id, lawyer_id__in=lawyer_ids_list).exists()

    def has_case_assignment_access(self, *, contract_id: int, user_id: int) -> bool:  # pragma: no cover
        return Contract.objects.filter(id=contract_id, cases__assignments__lawyer_id=user_id).exists()


class ContractAccessPolicy(OrgAllowedLawyersMixin):
    def __init__(self, contract_access_repo: ContractAccessRepo | None = None) -> None:
        self._contract_access_repo = contract_access_repo

    @property
    def contract_access_repo(self) -> ContractAccessRepo:
        if self._contract_access_repo is None:
            self._contract_access_repo = ContractAccessRepo()
        return self._contract_access_repo

    def _admin_firm_contract_access(self, *, contract_id: int, law_firm_id: int) -> bool:
        """管理员律所收敛（安全审计）：可见 = 本所指派覆盖的合同，或无任何指派的无主合同。

        law_firm_id 为空（平台级管理员未挂律所）时由调用方保持全量可见。
        """
        if ContractAssignment.objects.filter(contract_id=contract_id, lawyer__law_firm_id=law_firm_id).exists():
            return True
        return not ContractAssignment.objects.filter(contract_id=contract_id).exists()

    def has_access(
        self,
        contract_id: int,
        user: Any | None,
        org_access: dict[str, Any] | None,
        perm_open_access: bool = False,
        contract: Contract | None = None,
    ) -> bool:
        if perm_open_access:
            return True
        if not user or not getattr(user, "is_authenticated", False):
            return False
        if getattr(user, "is_admin", False):
            # 安全审计：管理员不再跨律所全放行，按律所收敛
            # （未挂律所的平台级管理员保持全量可见）
            law_firm_id = getattr(user, "law_firm_id", None)
            if law_firm_id is None:
                return True
            return self._admin_firm_contract_access(contract_id=contract_id, law_firm_id=law_firm_id)

        user_id = getattr(user, "id", None)
        allowed_lawyers = self.get_allowed_lawyer_ids(user, org_access)

        if contract is not None:
            if allowed_lawyers and contract.assignments.filter(lawyer_id__in=list(allowed_lawyers)).exists():
                return True
            if user_id and contract.cases.filter(assignments__lawyer_id=user_id).exists():
                return True
            return False

        if self.contract_access_repo.has_assignment_access(contract_id=contract_id, lawyer_ids=allowed_lawyers):
            return True

        if user_id and self.contract_access_repo.has_case_assignment_access(contract_id=contract_id, user_id=user_id):
            return True

        return False

    def ensure_access(
        self,
        *,
        contract_id: int,
        user: Any | None,
        org_access: dict[str, Any] | None,
        perm_open_access: bool = False,
        contract: Contract | None = None,
        message: str | Any = "无权限访问该合同",
    ) -> None:
        if self.has_access(
            contract_id=contract_id,
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
            contract=contract,
        ):
            return
        raise PermissionDenied(message=message, code="PERMISSION_DENIED")

    async def ahas_access(
        self,
        contract_id: int,
        user: Any | None,
        org_access: dict[str, Any] | None,
        perm_open_access: bool = False,
        contract: Contract | None = None,
    ) -> bool:  # pragma: no cover
        """Async 版 ``has_access``：**同一个实现**，不在异步侧另写一份分支。

        S13-18（2026-11-23 二轮审计）：原实现把 ``has_access`` 的分支顺序、判定
        表达式、管理员律所收敛逐行镜像了一遍（只把 repo 调用换成 ``aexists``），任何
        权限口径改动都要改两处，漏一处就是「列表可见、详情 403」这类同步/异步漂移。
        现在直接复用同步实现（``sync_to_async`` 保证不在事件循环里做 IO），口径只有
        一份。
        """
        return bool(
            await sync_to_async(self.has_access)(
                contract_id,
                user,
                org_access,
                perm_open_access=perm_open_access,
                contract=contract,
            )
        )

    async def aensure_access(
        self,
        *,
        contract_id: int,
        user: Any | None,
        org_access: dict[str, Any] | None,
        perm_open_access: bool = False,
        contract: Contract | None = None,
        message: str | Any = "无权限访问该合同",
    ) -> None:  # pragma: no cover
        """Async version of ensure_access."""
        if await self.ahas_access(
            contract_id=contract_id,
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
            contract=contract,
        ):
            return
        raise PermissionDenied(message=message, code="PERMISSION_DENIED")

    async def aensure_access_ctx(
        self,
        *,
        contract_id: int,
        ctx: AccessContext,
        contract: Contract | None = None,
        message: str | Any = "无权限访问该合同",
    ) -> None:  # pragma: no cover
        """Async version of ensure_access_ctx."""
        return await self.aensure_access(
            contract_id=contract_id,
            user=ctx.user,
            org_access=ctx.org_access,
            perm_open_access=ctx.perm_open_access,
            contract=contract,
            message=message,
        )

    def can_create_contract(self, user: Any | None) -> bool:
        return bool(user and getattr(user, "is_authenticated", False))

    # ── A-11（2026-12-27 三轮审计）高危合同变更的授权收紧 ──────────────────────
    def is_primary_lawyer(self, *, contract_id: int, user: Any | None) -> bool:
        """当前用户是否该合同的主办律师（``ContractAssignment.is_primary=True``）。"""
        if not user or not getattr(user, "is_authenticated", False):
            return False
        user_id = getattr(user, "id", None)
        if not user_id:
            return False
        return ContractAssignment.objects.filter(contract_id=contract_id, lawyer_id=user_id, is_primary=True).exists()

    def ensure_mutation_access(
        self,
        *,
        contract_id: int,
        user: Any | None,
        org_access: dict[str, Any] | None,
        perm_open_access: bool = False,
        allow_primary: bool = False,
        message: str = "无权限操作该合同",
    ) -> None:
        """高危合同变更的二次授权：先过行级访问，再要求管理员（可放宽到合同主办律师）。

        A-11 背景：合同改派（``PUT /contracts/{id}/lawyers``）与删除合同
        （``DELETE /contracts/{id}``）此前只有行级可读校验，任何能“看见”该合同的
        协办律师/团队成员都能改派或硬删除整个合同。现要求：

        - ``perm_open_access``：内部/开放调用直接放行（既有口径）；
        - 否则先走 ``ensure_access``（行级可读，兼管理员律所收敛）；
        - 再要求 ``is_admin``/``is_superuser``；``allow_primary=True`` 时额外放行
          该合同的 ``is_primary=True`` 主办律师（前端建项目失败回滚会以主办律师身份
          调用 ``DELETE /contracts/{id}``，是普通律师唯一合法入口）。
        """
        if perm_open_access:
            return
        if not user or not getattr(user, "is_authenticated", False):
            raise PermissionDenied(message=message, code="PERMISSION_DENIED")
        self.ensure_access(
            contract_id=contract_id,
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
            message="无权限操作该合同",
        )
        if self.is_admin(user):
            return
        if allow_primary and self.is_primary_lawyer(contract_id=contract_id, user=user):
            return
        raise PermissionDenied(message=message, code="PERMISSION_DENIED")

    def ensure_update_lawyers_access(
        self,
        *,
        contract_id: int,
        user: Any | None,
        org_access: dict[str, Any] | None,
        perm_open_access: bool = False,
        message: str = "仅管理员可改派合同律师",
    ) -> None:
        """合同改派：行级访问 + 管理员（前端「需管理员权限」口径，普通律师无合法入口）。"""
        self.ensure_mutation_access(
            contract_id=contract_id,
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
            allow_primary=False,
            message=message,
        )

    def ensure_delete_access(
        self,
        *,
        contract_id: int,
        user: Any | None,
        org_access: dict[str, Any] | None,
        perm_open_access: bool = False,
        message: str = "仅合同主办律师或管理员可删除合同",
    ) -> None:
        """删除合同：行级访问 + 管理员或合同主办律师（建项目失败回滚的合法主入口）。"""
        self.ensure_mutation_access(
            contract_id=contract_id,
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
            allow_primary=True,
            message=message,
        )

    def filter_queryset(
        self,
        qs: QuerySet[Contract, Contract],
        user: Any | None,
        org_access: dict[str, Any] | None,
        perm_open_access: bool = False,
    ) -> QuerySet[Contract, Contract]:
        if perm_open_access:
            return qs

        if not user or not getattr(user, "is_authenticated", False):
            return qs.none()

        if getattr(user, "is_admin", False):
            # 安全审计：管理员律所收敛——本所指派覆盖的合同 + 无任何指派的无主合同；
            # 未挂律所的平台级管理员保持全量可见（单律所部署行为不变）
            law_firm_id = getattr(user, "law_firm_id", None)
            if law_firm_id is None:
                return qs
            return qs.filter(Q(assignments__lawyer__law_firm_id=law_firm_id) | Q(assignments__isnull=True)).distinct()

        user_id = getattr(user, "id", None)
        allowed_lawyers = self.get_allowed_lawyer_ids(user, org_access)
        if not allowed_lawyers and not user_id:
            return qs.none()

        return qs.filter(
            Q(assignments__lawyer_id__in=list(allowed_lawyers)) | Q(cases__assignments__lawyer_id=user_id)
        ).distinct()

    def has_access_ctx(self, *, contract_id: int, ctx: AccessContext, contract: Contract | None = None) -> bool:
        return self.has_access(
            contract_id=contract_id,
            user=ctx.user,
            org_access=ctx.org_access,
            perm_open_access=ctx.perm_open_access,
            contract=contract,
        )

    def ensure_access_ctx(
        self,
        *,
        contract_id: int,
        ctx: AccessContext,
        contract: Contract | None = None,
        message: str | Any = "无权限访问该合同",
    ) -> None:
        return self.ensure_access(
            contract_id=contract_id,
            user=ctx.user,
            org_access=ctx.org_access,
            perm_open_access=ctx.perm_open_access,
            contract=contract,
            message=message,
        )

    def filter_queryset_ctx(self, qs: QuerySet[Contract, Contract], ctx: AccessContext) -> QuerySet[Contract, Contract]:
        return self.filter_queryset(
            qs=qs, user=ctx.user, org_access=ctx.org_access, perm_open_access=ctx.perm_open_access
        )
