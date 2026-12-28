"""案件命令服务 - 负责所有案件写操作（创建、更新、删除）。"""

from __future__ import annotations

import logging
from typing import Any

from django.db import transaction

from apps.cases.models import Case
from apps.core.config.business_config import business_config
from apps.core.exceptions import NotFoundError, PermissionDenied, ValidationException
from apps.core.interfaces import IContractService
from apps.core.security.admin_access import is_admin_user
from apps.core.security.permissions import AccessContext, PermissionMixin

from .case_access_policy import CaseAccessPolicy
from .case_queryset import get_case_queryset

logger = logging.getLogger("apps.cases")


class CaseCommandService(PermissionMixin):
    """案件命令服务，封装所有案件写操作业务逻辑。"""

    def __init__(
        self,
        contract_service: IContractService | None = None,
        access_policy: CaseAccessPolicy | None = None,
    ) -> None:
        self._contract_service = contract_service
        self._access_policy = access_policy or CaseAccessPolicy()

    # ------------------------------------------------------------------
    # 内部辅助
    # ------------------------------------------------------------------

    def _validate_stage(
        self,
        stage: str,
        case_type: str | None,
        representation_stages: list[str] | None = None,
    ) -> str:
        """验证案件阶段是否合法。"""
        if case_type and not business_config.is_stage_valid_for_case_type(stage, case_type):
            raise ValidationException(
                "该案件类型不支持此阶段",
                errors={"current_stage": "阶段不适用于此案件类型"},
            )
        if representation_stages and stage not in representation_stages:
            raise ValidationException(
                "当前阶段必须属于代理阶段集合",
                errors={"current_stage": "阶段不在代理范围内"},
            )
        return stage

    def _resolve_stage_from_contract(
        self,
        contract_id: int | None,
        stage: str,
    ) -> str:
        """根据合同解析并验证阶段。"""
        case_type: str | None = None
        rep_stages: list[str] | None = None
        if contract_id and self._contract_service:
            contract = self._contract_service.get_contract(contract_id)
            if contract:
                case_type = contract.case_type
                rep_stages = contract.representation_stages
        return self._validate_stage(stage, case_type, rep_stages)

    def _validate_previous_case(
        self,
        previous_case_id: int,
        *,
        contract_id: int | None,
        case_id: int | None = None,
    ) -> None:
        """校验案件血缘：前序案件必须存在、同属一个委托，且不会成环。

        为什么要在服务层拦（而不是只靠前端下拉框）：
        - **跨委托的血缘**会把「一个委托下有几条程序线」算成跨委托的树，详情页分线直接错；
        - **成环**（A 的前序是 B、B 的前序又是 A）让前端的连通分量退化，判形态的代码只能
          防御性截断。建关系时就挡住，比事后猜便宜。
        这两种脏数据落库都不会报错——只是把归属画错，所以宁可 422。
        """
        previous = Case.objects.filter(id=previous_case_id).only("id", "contract_id").first()
        if previous is None:
            raise ValidationException(
                message="前序案件不存在",
                code="PREVIOUS_CASE_NOT_FOUND",
                errors={"previous_case_id": f"无效的案件 ID: {previous_case_id}"},
            )
        if case_id is not None and previous.id == case_id:
            raise ValidationException(
                message="不能把案件自己设为前序案件",
                code="PREVIOUS_CASE_SELF",
                errors={"previous_case_id": "前序案件不能是本案"},
            )
        if contract_id is not None and previous.contract_id != contract_id:
            raise ValidationException(
                message="前序案件属于其他项目",
                code="PREVIOUS_CASE_OTHER_CONTRACT",
                errors={"previous_case_id": "前序案件必须属于同一个项目（合同）"},
            )
        if case_id is not None and self._would_cycle(case_id, previous.id):
            raise ValidationException(
                message="前序案件会形成环",
                code="PREVIOUS_CASE_CYCLE",
                errors={"previous_case_id": "本案已在这条前序链上游，再接就成环了"},
            )

    def _would_cycle(self, case_id: int, previous_case_id: int, *, max_hops: int = 64) -> bool:
        """把 case 的前序改指向 previous 会不会成环：沿 previous 往上走，遇见 case 就是环。

        只查 id 链、不 join（实际前序链就几跳）；max_hops 是防御——库里可能已经躺着环，
        没有上限就会死循环。

        写成实例方法而不是静态方法：`tests/ci/structure/test_four_layer_architecture.py`
        对 service 层的静态方法数量有棘轮（service 里堆静态工具是四层架构开始漏的信号），
        而且那个扫描是**按文本**数的——注释里写装饰器全名也会被算进去。这条本来就是
        服务内的规则，不该为它抬棘轮基线。
        """
        cursor: int | None = previous_case_id
        seen: set[int] = set()
        for _ in range(max_hops):
            if cursor is None:
                return False
            if cursor == case_id:
                return True
            if cursor in seen:
                return False  # 上游已有环，但和本案无关
            seen.add(cursor)
            cursor = Case.objects.filter(id=cursor).values_list("previous_case_id", flat=True).first()
        # 超过 max_hops 仍未走完：不能 fail-open，宁可拒写入也不放行潜在成环
        return True

    def _ensure_contract_access(
        self,
        contract_id: int,
        *,
        user: Any | None,
        org_access: dict[str, Any] | None,
        perm_open_access: bool,
    ) -> None:
        """合同级行级权限：建案/改挂合同前校验当前用户对该合同有访问权。"""
        from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy

        ContractAccessPolicy().ensure_access(
            contract_id=contract_id,
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
        )

    def _validate_contract(self, contract_id: int) -> None:
        """验证合同存在且处于激活状态。

        **先走轻量判定**：`validate_contract_active` 只取一条 contract 行，而
        `get_contract` 会把当事人/收付款/提醒/指派/补充协议…全都 prefetch 出来（8+ 条查询）。
        建案成功路径只需要一个「行不行」的答案，没必要为此把整棵合同树拉一遍——
        只有判定失败、要区分「不存在 / 未激活」时才付那次重查询。
        """
        if not self._contract_service:
            return
        # 先走一条 EXISTS 的轻量判定（同口径），失败时才付重查询去区分错因
        light = getattr(self._contract_service, "is_contract_active", None)
        if light is not None and light(contract_id):
            return
        if light is None and self._contract_service.validate_contract_active(contract_id):
            return
        contract = self._contract_service.get_contract(contract_id)
        if not contract:
            raise ValidationException(
                message="合同不存在",
                code="CONTRACT_NOT_FOUND",
                errors={"contract_id": f"无效的合同 ID: {contract_id}"},
            )
        if not self._contract_service.validate_contract_active(contract_id):
            raise ValidationException(
                message="合同未激活",
                code="CONTRACT_INACTIVE",
                errors={"contract_id": "合同状态不是 active"},
            )

    # ------------------------------------------------------------------
    # 公开命令方法
    # ------------------------------------------------------------------

    @transaction.atomic
    def create_case(
        self,
        data: dict[str, Any],
        *,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> Case:  # pragma: no cover
        """创建案件。

        ForbiddenError: 用户未认证
        ValidationException: 合同无效或阶段不合法
        """
        ctx = AccessContext(user=user, org_access=org_access, perm_open_access=perm_open_access)
        self.check_authenticated(ctx)

        # 「不填」= 用模型默认值。入参里留空会带一个 None 进来，而 start_date
        # 是 NOT NULL（模型默认 date.today）——直接 create(start_date=None) 会 500。
        if data.get("start_date") is None:
            data.pop("start_date", None)

        contract_id: int | None = data.get("contract_id")
        if contract_id:
            self._validate_contract(contract_id)
            self._ensure_contract_access(
                contract_id,
                user=user,
                org_access=org_access,
                perm_open_access=perm_open_access,
            )

        current_stage: str | None = data.get("current_stage")
        if current_stage:
            data["current_stage"] = self._resolve_stage_from_contract(contract_id, current_stage)

        previous_case_id: int | None = data.get("previous_case_id")
        if previous_case_id:
            self._validate_previous_case(previous_case_id, contract_id=contract_id)
        else:
            data.pop("previous_case_id", None)

        logger.info(
            "创建案件",
            extra={
                "action": "create_case",
                "case_name": data.get("name"),
                "contract_id": contract_id,
                "user_id": getattr(user, "id", None) if user else None,
            },
        )
        case = Case.objects.create(**data)
        self._try_fill_filing_number(case)
        return case

    def _try_fill_filing_number(self, case: Case) -> None:
        """REST 建案时若已建档且尚无编号，补生成建档编号。

        与 admin 的 handle_case_filing_change 口径一致（start_date 年份 + case_type）。
        生成失败只记 error 日志、不阻断建案（编号留空，admin 保存时可自愈）；
        用独立 atomic（savepoint）包裹，避免序列表缺失等 DB 错误毒化外层建案事务。
        """
        if not case.is_filed or case.filing_number:
            return

        from apps.cases.services.number import CaseFilingNumberService

        try:
            with transaction.atomic():
                case.filing_number = CaseFilingNumberService().generate_case_filing_number_internal(
                    case_id=case.id,
                    case_type=str(case.case_type or ""),
                    created_year=case.start_date.year,
                )
                case.save(update_fields=["filing_number"])
        except Exception as e:
            case.filing_number = None
            logger.exception(
                "案件 %s 建案时生成建档编号失败（编号留空，可在 admin 保存时自愈）: %s",
                case.id,
                e,
                extra={"case_id": case.id, "action": "create_case_fill_filing_number"},
            )

    @transaction.atomic
    def create_case_ctx(self, *, data: dict[str, Any], ctx: AccessContext) -> Case:
        """创建案件（AccessContext 版本）。"""
        return self.create_case(
            data,
            user=ctx.user,
            org_access=ctx.org_access,
            perm_open_access=ctx.perm_open_access,
        )

    @transaction.atomic
    def update_case(
        self,
        case_id: int,
        data: dict[str, Any],
        *,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> Case:  # pragma: no cover
        """更新案件。

        NotFoundError: 案件不存在
        ForbiddenError: 无权限
        ValidationException: 合同无效或阶段不合法
        """
        try:
            # 行锁：前序判环与写入同一事务内串行，避免两笔并发请求各设一半成环
            # of=("self",)：contract 可空（LEFT OUTER JOIN），PG 不允许 FOR UPDATE 锁外连接可空侧
            case = get_case_queryset().select_for_update(of=("self",)).select_related("contract").get(id=case_id)
        except Case.DoesNotExist:
            raise NotFoundError("案件 %(id)s 不存在" % {"id": case_id}) from None

        ctx = AccessContext(user=user, org_access=org_access, perm_open_access=perm_open_access)
        if not perm_open_access:
            self.check_authenticated(ctx)
            self._access_policy.ensure_access(
                case_id=case.id,
                user=user,
                org_access=org_access,
                perm_open_access=perm_open_access,
                case=case,
                message="无权限访问此案件",
            )

        contract_id: int | None = data.get("contract_id")
        if contract_id:
            self._validate_contract(contract_id)
            if contract_id != case.contract_id:
                self._ensure_contract_access(
                    contract_id,
                    user=user,
                    org_access=org_access,
                    perm_open_access=perm_open_access,
                )

        current_stage: str | None = data.get("current_stage")
        if current_stage:
            check_contract_id = contract_id if contract_id else case.contract_id
            data["current_stage"] = self._resolve_stage_from_contract(check_contract_id, current_stage)

        # 血缘补录/修正：显式 null 表示「解除关联」（允许），给了 id 就一路校验（含判环）
        if "previous_case_id" in data:
            new_previous: int | None = data.get("previous_case_id")
            if new_previous is not None:
                self._validate_previous_case(
                    new_previous,
                    contract_id=contract_id if contract_id else case.contract_id,
                    case_id=case.id,
                )

        # 案组两列是 NOT NULL 的 CharField：显式 null 的语义是「解除归组」，收敛成空串再写，
        # 别让 None 撞 NOT NULL（模型 blank=True + default=""）。
        for group_field in ("group_key", "group_name"):
            if group_field in data and data[group_field] is None:
                data[group_field] = ""

        from apps.cases.schemas import CaseUpdate

        updatable_fields = CaseUpdate.model_fields.keys()
        for key, value in data.items():
            if key in updatable_fields:
                setattr(case, key, value)
        case.save()

        logger.info(
            "更新案件成功",
            extra={
                "action": "update_case",
                "case_id": case_id,
                "user_id": getattr(user, "id", None) if user else None,
            },
        )
        return case

    @transaction.atomic
    def update_case_ctx(self, *, case_id: int, data: dict[str, Any], ctx: AccessContext) -> Case:
        """更新案件（AccessContext 版本）。"""
        return self.update_case(
            case_id,
            data,
            user=ctx.user,
            org_access=ctx.org_access,
            perm_open_access=ctx.perm_open_access,
        )

    def ensure_delete_authorized(
        self,
        *,
        case_id: int,
        user: Any | None,
        org_access: dict[str, Any] | None,
        perm_open_access: bool = False,
        case: Any | None = None,
    ) -> None:
        """删案授权校验（A-11）：行级可读 + 管理员（`is_admin`/`is_superuser`）。

        此前 `delete_case` 只做行级访问校验，任一能看见该案的协办律师都能硬删除
        整份案件档案；现收紧为仅管理员（`perm_open_access=True` 的内部/开放调用保持
        放行）。API 层 `ensure_admin_request` 已经先拦一次，这里是服务层纵深防御。
        """
        if perm_open_access:
            return
        ctx = AccessContext(user=user, org_access=org_access, perm_open_access=perm_open_access)
        self.check_authenticated(ctx)
        self._access_policy.ensure_access(
            case_id=case_id,
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
            case=case,
            message="无权限访问此案件",
        )
        if not is_admin_user(user):
            raise PermissionDenied(message="仅管理员可删除案件", code="PERMISSION_DENIED")

    @transaction.atomic
    def delete_case(
        self,
        case_id: int,
        *,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> None:
        """删除案件。

        NotFoundError: 案件不存在
        ForbiddenError: 无权限
        """
        try:
            case = Case.objects.get(id=case_id)
        except Case.DoesNotExist:
            raise NotFoundError("案件 %(id)s 不存在" % {"id": case_id}) from None

        self.ensure_delete_authorized(
            case_id=case.id,
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
            case=case,
        )

        logger.info(
            "删除案件",
            extra={
                "action": "delete_case",
                "case_id": case_id,
                "user_id": getattr(user, "id", None) if user else None,
            },
        )
        case.delete()

    @transaction.atomic
    def delete_case_ctx(self, *, case_id: int, ctx: AccessContext) -> None:
        """删除案件（AccessContext 版本）。"""
        return self.delete_case(
            case_id,
            user=ctx.user,
            org_access=ctx.org_access,
            perm_open_access=ctx.perm_open_access,
        )

    def create_case_full(
        self,
        data: dict[str, Any],
        actor_id: int | None = None,
        user: Any | None = None,
    ) -> dict[str, Any]:
        """创建完整案件（包含当事人、指派、日志）。

        ValidationException: 数据验证失败
        ForbiddenError: 权限不足
        """
        from .workflows.case_full_create_workflow import CaseFullCreateWorkflow

        result = CaseFullCreateWorkflow(case_service=self).run(data=data, actor_id=actor_id, user=user)
        if not isinstance(result, dict):
            raise TypeError(f"CaseFullCreateWorkflow.run() 返回了非 dict 类型: {type(result)}")
        return result

    # ------------------------------------------------------------------
    # Internal (cross-module) mutations
    # ------------------------------------------------------------------

    def unbind_cases_from_contract_internal(self, contract_id: int) -> int:  # pragma: no cover
        return int(Case.objects.filter(contract_id=contract_id).update(contract=None))

    def close_cases_by_contract_internal(self, contract_id: int) -> int:
        """将合同下所有在办案件状态设为已结案"""
        from apps.core.models.enums import CaseStatus

        count = int(
            Case.objects.filter(
                contract_id=contract_id,
                status=CaseStatus.ACTIVE,
            ).update(status=CaseStatus.CLOSED)
        )
        if count:
            logger.info(
                "合同 %s 下 %d 个在办案件已自动结案",
                contract_id,
                count,
                extra={"contract_id": contract_id, "closed_case_count": count},
            )
        return count

    def count_cases_by_contract(self, contract_id: int) -> int:  # pragma: no cover
        return int(Case.objects.filter(contract_id=contract_id).count())
