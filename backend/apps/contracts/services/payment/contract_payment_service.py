"""
合同收款服务层
处理合同收款相关的业务逻辑,符合三层架构规范
"""

from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal
from typing import Any

from django.db import transaction
from django.db.models import Q, QuerySet, Sum
from django.utils import timezone

from apps.contracts.models import Contract, ContractFinanceLog, ContractPayment, InvoiceStatus
from apps.core.exceptions import NotFoundError, ValidationException
from apps.core.security import DjangoPermsMixin

logger = logging.getLogger("apps.contracts")


class ContractPaymentService(DjangoPermsMixin):
    """
    合同收款服务

    职责:
    - 收款记录的 CRUD 操作
    - 金额校验(累计收款不超过合同固定金额)
    - 发票状态自动计算
    - 权限检查(管理员权限)
    - 财务日志记录
    """

    def __init__(self) -> None:
        """构造函数,预留依赖注入扩展"""

    def list_payments(
        self,
        contract_id: int | None = None,
        invoice_status: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        user: Any | None = None,
        perm_open_access: bool = False,
        org_access: dict[str, Any] | None = None,
    ) -> QuerySet[ContractPayment, ContractPayment]:
        """
        获取收款列表

        Args:
            contract_id: 合同 ID(可选)
            invoice_status: 开票状态筛选(可选)
            start_date: 开始日期筛选(可选)
            end_date: 结束日期筛选(可选)
            user: 当前用户
            perm_open_access: 是否开放访问权限
            org_access: 组织访问上下文（用于合同访问范围过滤）

        Returns:
            收款记录查询集
        """
        qs = ContractPayment.objects.all().select_related("contract").order_by("-id")

        # 合同访问范围过滤（管理员见全量，普通律师仅见自己可访问合同的收款）
        if not perm_open_access:
            from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy

            if not user or not getattr(user, "is_authenticated", False):
                return qs.none()
            policy = ContractAccessPolicy()
            accessible_ids = policy.filter_queryset(Contract.objects.all(), user, org_access).values_list(
                "id", flat=True
            )
            qs = qs.filter(contract_id__in=accessible_ids)

        # 构建筛选条件
        filters = Q()
        if contract_id:
            filters &= Q(contract_id=contract_id)
        if invoice_status:
            filters &= Q(invoice_status=invoice_status)
        if start_date:
            filters &= Q(received_at__gte=start_date)
        if end_date:
            filters &= Q(received_at__lte=end_date)

        if filters:
            qs = qs.filter(filters)

        return qs

    def get_payment(
        self,
        payment_id: int,
        user: Any | None = None,
        perm_open_access: bool = False,
    ) -> ContractPayment:
        """
        获取单个收款记录

        Args:
            payment_id: 收款 ID
            user: 当前用户
            perm_open_access: 是否开放访问权限

        Returns:
            收款对象

        Raises:
            NotFoundError: 收款不存在

        传入 user 时与 list_payments 同口径按合同访问策略过滤；user 为空的内部调用
        （update/delete 已先 ensure_admin）保持原行为。
        """
        qs = ContractPayment.objects.select_related("contract")
        if not perm_open_access and user is not None:
            if not getattr(user, "is_authenticated", False):
                raise NotFoundError("收款记录 %(id)s 不存在" % {"id": payment_id})
            from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy

            accessible_ids = (
                ContractAccessPolicy().filter_queryset(Contract.objects.all(), user, None).values_list("id", flat=True)
            )
            qs = qs.filter(contract_id__in=accessible_ids)
        try:
            payment: ContractPayment = qs.get(id=payment_id)
            return payment
        except ContractPayment.DoesNotExist:
            raise NotFoundError("收款记录 %(id)s 不存在" % {"id": payment_id}) from None

    def _ensure_contract_finance_access(
        self,
        contract_id: int,
        user: Any | None,
        org_access: dict[str, Any] | None,
        perm_open_access: bool,
    ) -> None:
        """收款写操作的管理员律所收敛（安全审计 083-be-contracts-1）。

        ``ensure_admin`` 只判全局 is_admin/is_superuser；挂律所的管理员可见范围
        必须与 ``ContractAccessPolicy`` 同口径（本所指派合同 + 无主合同），否则
        可跨律所增/改/删收款。``perm_open_access`` 内部调用保持放行。
        """
        if perm_open_access:
            return
        from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy

        ContractAccessPolicy().ensure_access(
            contract_id=contract_id,
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
            message="无权限操作该合同的收款",
        )

    @transaction.atomic
    def create_payment(
        self,
        contract_id: int,
        amount: Decimal,
        received_at: date | None = None,
        invoice_status: str | None = None,
        invoiced_amount: Decimal | None = None,
        note: str | None = "",
        user: Any | None = None,
        perm_open_access: bool = False,
        confirm: bool = False,
        org_access: dict[str, Any] | None = None,
    ) -> ContractPayment:  # pragma: no cover
        """
        创建收款记录

        Args:
            contract_id: 合同 ID
            amount: 收款金额
            received_at: 收款日期
            invoice_status: 开票状态
            invoiced_amount: 已开票金额
            note: 备注
            user: 当前用户
            perm_open_access: 是否开放访问权限
            confirm: 是否二次确认

        Returns:
            创建的收款对象

        Raises:
            PermissionDenied: 无管理员权限
            ValidationException: 数据验证失败
            NotFoundError: 合同不存在
        """
        self.ensure_admin(user, perm_open_access=perm_open_access, message="无权限")
        self._ensure_contract_finance_access(contract_id, user, org_access, perm_open_access)

        # 二次确认检查
        if not confirm:
            raise ValidationException("关键操作需二次确认")

        # 获取合同（使用行锁防止并发超付）
        contract = Contract.objects.select_for_update().get(pk=contract_id)

        # 金额校验
        if amount <= 0:
            raise ValidationException("收款金额需大于0")

        # 合规性校验:累计收款不超过合同固定金额
        total_received = self._get_total_received(contract_id)
        if contract.fixed_amount is not None and amount + total_received > contract.fixed_amount:
            self._log_finance(
                contract.id,
                self._get_user_id(user),
                "create_payment_over_fixed",
                "WARN",
                {
                    "amount": str(amount),
                    "total_received": str(total_received),
                    "fixed_amount": str(contract.fixed_amount),
                },
            )
            raise ValidationException("累计收款超过合同固定金额")

        # 发票校验和状态计算
        invoiced_amount_dec = Decimal(str(invoiced_amount or 0))
        if invoiced_amount_dec < 0 or invoiced_amount_dec > amount:
            raise ValidationException("开票金额不能大于收款金额")

        inv_status = self._calculate_invoice_status(invoiced_amount_dec, amount, invoice_status)

        received_date = received_at or timezone.localdate()
        if ContractPayment.objects.filter(contract_id=contract.id, received_at=received_date, amount=amount).exists():
            raise ValidationException("该合同在同一收款日期已存在相同金额的收款记录")

        # 创建收款记录
        obj = ContractPayment.objects.create(
            contract=contract,
            amount=amount,
            received_at=received_date,
            invoice_status=inv_status,
            invoiced_amount=invoiced_amount_dec,
            note=note or "",
        )

        # 记录财务日志
        self._log_finance(
            contract.id,
            self._get_user_id(user),
            "create_payment",
            "INFO",
            {"payment_id": obj.id, "amount": str(amount)},
        )

        return obj

    @transaction.atomic
    def update_payment(
        self,
        payment_id: int,
        data: dict[str, Any],
        user: Any | None = None,
        perm_open_access: bool = False,
        confirm: bool = False,
        org_access: dict[str, Any] | None = None,
    ) -> ContractPayment:  # pragma: no cover
        """
        更新收款记录

        Args:
            payment_id: 收款 ID
            data: 更新数据
            user: 当前用户
            perm_open_access: 是否开放访问权限
            confirm: 是否二次确认

        Returns:
            更新后的收款对象

        Raises:
            PermissionDenied: 无管理员权限
            ValidationException: 数据验证失败
            NotFoundError: 收款不存在
        """
        self.ensure_admin(user, perm_open_access=perm_open_access, message="无权限")

        # 二次确认检查
        if not confirm:
            raise ValidationException("关键操作需二次确认")

        # 获取收款记录
        obj = self.get_payment(payment_id)
        self._ensure_contract_finance_access(obj.contract_id, user, org_access, perm_open_access)

        # 记录旧值
        old = {
            "amount": str(obj.amount),
            "received_at": str(obj.received_at),
            "invoice_status": obj.invoice_status,
            "invoiced_amount": str(obj.invoiced_amount),
            "note": obj.note,
        }

        # 更新金额
        if "amount" in data:
            if data["amount"] is None:
                raise ValidationException("收款金额需大于0")
            new_amount = Decimal(str(data["amount"]))
            if new_amount <= 0:
                raise ValidationException("收款金额需大于0")
            if new_amount < obj.invoiced_amount:
                raise ValidationException("开票金额不能大于收款金额")

            # 合规校验:替换后累计不超过固定金额（先取行锁再聚合，防并发超付）
            contract = Contract.objects.select_for_update().get(pk=obj.contract_id)
            total_except = self._get_total_received(obj.contract_id, exclude_id=obj.id)
            if contract.fixed_amount is not None and new_amount + total_except > contract.fixed_amount:
                self._log_finance(
                    contract.id,
                    self._get_user_id(user),
                    "update_payment_over_fixed",
                    "WARN",
                    {
                        "amount": str(new_amount),
                        "total_except": str(total_except),
                        "fixed_amount": str(contract.fixed_amount),
                    },
                )
                raise ValidationException("累计收款超过合同固定金额")
            obj.amount = new_amount
            obj.invoice_status = self._calculate_invoice_status(obj.invoiced_amount, new_amount, obj.invoice_status)

        # 更新收款日期
        if data.get("received_at"):
            obj.received_at = data["received_at"]

        # 更新发票信息
        if "invoiced_amount" in data or "invoice_status" in data:
            raw_invoiced = data.get("invoiced_amount", obj.invoiced_amount)
            if raw_invoiced is None:
                raise ValidationException("开票金额不能为空")
            new_invoiced = Decimal(str(raw_invoiced))
            if new_invoiced < 0 or new_invoiced > obj.amount:
                raise ValidationException("开票金额不能大于收款金额")

            inv_status = self._calculate_invoice_status(
                new_invoiced,
                obj.amount,
                data.get("invoice_status", obj.invoice_status),
            )
            obj.invoiced_amount = new_invoiced
            obj.invoice_status = inv_status

        # 更新备注
        if "note" in data:
            obj.note = data["note"] or ""

        if (
            ContractPayment.objects.filter(contract_id=obj.contract_id, received_at=obj.received_at, amount=obj.amount)
            .exclude(id=obj.id)
            .exists()
        ):
            raise ValidationException("该合同在同一收款日期已存在相同金额的收款记录")

        obj.save()

        # 记录财务日志
        self._log_finance(
            obj.contract_id,
            self._get_user_id(user),
            "update_payment",
            "INFO",
            {"payment_id": obj.id, "old": old},
        )

        return obj

    @transaction.atomic
    def delete_payment(
        self,
        payment_id: int,
        user: Any | None = None,
        perm_open_access: bool = False,
        confirm: bool = False,
        org_access: dict[str, Any] | None = None,
    ) -> dict[str, bool]:
        """
        删除收款记录

        Args:
            payment_id: 收款 ID
            user: 当前用户
            perm_open_access: 是否开放访问权限
            confirm: 是否二次确认

        Returns:
            {"success": True}

        Raises:
            PermissionDenied: 无管理员权限
            ValidationException: 未二次确认
            NotFoundError: 收款不存在
        """
        self.ensure_admin(user, perm_open_access=perm_open_access, message="无权限")

        # 二次确认检查
        if not confirm:
            raise ValidationException("关键操作需二次确认")

        # 获取收款记录
        obj = self.get_payment(payment_id)
        self._ensure_contract_finance_access(obj.contract_id, user, org_access, perm_open_access)
        cid = obj.contract_id
        pid = obj.id

        obj.delete()

        # 记录财务日志
        self._log_finance(
            cid,
            self._get_user_id(user),
            "delete_payment",
            "INFO",
            {"payment_id": pid},
        )

        return {"success": True}

    # ==================== 内部方法 ====================

    def _get_contract(self, contract_id: int) -> Contract:
        """
        获取合同

        Args:
            contract_id: 合同 ID

        Returns:
            合同对象

        Raises:
            NotFoundError: 合同不存在
        """
        try:
            return Contract.objects.get(id=contract_id)
        except Contract.DoesNotExist:
            raise NotFoundError("合同 %(id)s 不存在" % {"id": contract_id}) from None

    def _get_total_received(self, contract_id: int, exclude_id: int | None = None) -> Decimal:
        """
        获取合同累计收款金额

        Args:
            contract_id: 合同 ID
            exclude_id: 排除的收款 ID(用于更新时计算)

        Returns:
            累计收款金额
        """
        qs = ContractPayment.objects.filter(contract_id=contract_id)
        if exclude_id:
            qs = qs.exclude(id=exclude_id)
        result = qs.aggregate(s=Sum("amount"))["s"]
        return Decimal(str(result)) if result else Decimal("0")

    def _calculate_invoice_status(
        self,
        invoiced_amount: Decimal,
        amount: Decimal,
        current_status: str | None = None,
    ) -> str:
        if invoiced_amount == 0:
            if current_status == InvoiceStatus.VOIDED_PENDING_REISSUE:
                return InvoiceStatus.VOIDED_PENDING_REISSUE
            return InvoiceStatus.UNINVOICED
        elif 0 < invoiced_amount < amount:
            return InvoiceStatus.INVOICED_PARTIAL
        else:
            return InvoiceStatus.INVOICED_FULL

    def _get_user_id(self, user: Any) -> int | None:
        """
        获取用户 ID

        Args:
            user: 用户对象

        Returns:
            用户 ID 或 None
        """
        return getattr(user, "id", None)

    def _log_finance(
        self,
        contract_id: int,
        actor_id: int | None,
        action: str,
        level: str = "INFO",
        payload: dict[str, Any] | None = None,
    ) -> None:  # pragma: no cover
        """
        记录财务日志

        Args:
            contract_id: 合同 ID
            actor_id: 操作人 ID
            action: 操作类型
            level: 日志级别
            payload: 操作数据
        """
        if actor_id is None:
            logger.warning(
                "财务日志缺少操作人，跳过记录 (contract_id=%s, action=%s)",
                contract_id,
                action,
            )
            return
        try:
            # S43-27（2026-11-23 二轮审计）：本方法总在调用方的 atomic 内被调，且常在
            # `return` 前最后一条语句（如 create_payment）。原实现裸 try 吞掉日志 INSERT
            # 的 DatabaseError：PostgreSQL 上该语句已让整个事务进入 aborted 状态，而
            # Django 6.1 不再置 needs_rollback → 外层 atomic 走 commit()（PG 等价
            # ROLLBACK）→ 收款记录根本没落库、函数却正常返回一个 DB 里不存在的对象。
            # 现在把日志写入包进 savepoint：失败只回滚这一步，外层事务与主流程不受污染。
            with transaction.atomic():
                ContractFinanceLog.objects.create(
                    contract_id=contract_id,
                    action=action,
                    level=level,
                    actor_id=actor_id,
                    payload=payload or {},
                )
        except Exception as e:
            logger.warning("财务日志记录失败 (contract_id=%s, action=%s): %s", contract_id, action, e)
