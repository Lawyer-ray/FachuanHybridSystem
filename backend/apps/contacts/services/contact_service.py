"""工作人员联系方式服务."""

from __future__ import annotations

import logging
import operator
from functools import reduce
from typing import Any, cast

from django.db import IntegrityError, transaction
from django.db.models import Count, Q, QuerySet

from apps.contacts.models import CaseContact
from apps.contacts.schemas.contact_schemas import CaseContactUpdate
from apps.core.exceptions import ForbiddenError, NotFoundError, ValidationException
from apps.core.models.enums import CaseStage, ContactRole
from apps.core.security import DjangoPermsMixin

logger = logging.getLogger("apps.contacts")


class CaseContactService(DjangoPermsMixin):
    """案件工作人员联系方式服务"""

    def _can_access_case(self, case_id: int, user: Any | None, perm_open_access: bool = False) -> bool:
        """管理员律所收敛（B280-01）：superuser 放行；挂了 law_firm_id 的 is_admin 限本所
        可访问案件（复用 CaseAccessPolicy 的指派/无主口径）；未挂律所的平台管理员全量。

        ``user``/``perm_open_access`` 缺省保持既有内部调用与历史桩语义。
        """
        if perm_open_access or user is None or getattr(user, "is_superuser", False):
            return True
        if getattr(user, "law_firm_id", None) is None:
            return bool(getattr(user, "is_admin", False))
        from apps.cases.services.case.case_access_policy import CaseAccessPolicy

        return CaseAccessPolicy().has_access(case_id=case_id, user=user, org_access=None)

    def _scope_contacts(
        self, qs: QuerySet[CaseContact], user: Any | None, perm_open_access: bool = False
    ) -> QuerySet[CaseContact]:
        """联系人 queryset 按管理员律所收敛；superuser/平台管理员不动。"""
        if perm_open_access or user is None or getattr(user, "is_superuser", False):
            return qs
        if getattr(user, "law_firm_id", None) is None:
            return qs if getattr(user, "is_admin", False) else qs.none()
        from apps.cases.models import Case
        from apps.cases.services.case.case_access_policy import CaseAccessPolicy

        accessible = CaseAccessPolicy().filter_queryset(Case.objects.all(), user, None)
        return qs.filter(case_id__in=accessible.values("pk"))

    def _validate_contact_data(self, case_id: int, data: dict[str, Any]) -> None:
        """写库前校验（B280-67）：role/stage 在 choices 内、主管机关属于同一案件。"""
        if "role" in data and data["role"] not in ContactRole.values:
            raise ValidationException(
                message="工作人员角色不合法",
                code="CONTACT_INVALID_ROLE",
                errors={"role": f"不支持的角色: {data['role']}"},
            )
        if "stage" in data and data["stage"] != "" and data["stage"] not in CaseStage.values:
            raise ValidationException(
                message="所属阶段不合法",
                code="CONTACT_INVALID_STAGE",
                errors={"stage": f"不支持的阶段: {data['stage']}"},
            )
        authority_id = data.get("authority_id")
        if authority_id is not None:
            from apps.cases.models import SupervisingAuthority

            if not SupervisingAuthority.objects.filter(pk=authority_id, case_id=case_id).exists():
                raise ValidationException(
                    message="主管机关不属于该案件",
                    code="CONTACT_INVALID_AUTHORITY",
                    errors={"authority_id": "主管机关不存在或不属于当前案件"},
                )

    def list_contacts(
        self,
        case_id: int | None = None,
        stage: str | None = None,
        user: Any | None = None,
        perm_open_access: bool = False,
    ) -> QuerySet[CaseContact]:
        self.ensure_admin(user, perm_open_access=perm_open_access)

        qs = CaseContact.objects.select_related("authority").order_by("-id")
        qs = self._scope_contacts(qs, user, perm_open_access)
        if case_id:
            qs = qs.filter(case_id=case_id)
        if stage:
            qs = qs.filter(stage=stage)
        return qs

    def get_contact(
        self,
        contact_id: int,
        user: Any | None = None,
        perm_open_access: bool = False,
    ) -> CaseContact:
        self.ensure_admin(user, perm_open_access=perm_open_access)

        try:
            contact = CaseContact.objects.select_related("authority").get(id=contact_id)
        except CaseContact.DoesNotExist:
            raise NotFoundError(
                message="工作人员不存在",
                code="CONTACT_NOT_FOUND",
                errors={"contact_id": f"ID 为 {contact_id} 的工作人员不存在"},
            ) from None
        if not self._can_access_case(contact.case_id, user, perm_open_access):
            raise ForbiddenError("无权限访问该案件的联系人")
        return contact

    def create_contact(
        self,
        case_id: int,
        data: dict[str, Any],
        user: Any | None = None,
        perm_open_access: bool = False,
    ) -> CaseContact:  # pragma: no cover
        self.ensure_admin(user, perm_open_access=perm_open_access)
        if not self._can_access_case(case_id, user, perm_open_access):
            raise ForbiddenError("无权限访问该案件的联系人")
        self._validate_contact_data(case_id, data)

        try:
            with transaction.atomic():
                contact = CaseContact.objects.create(case_id=case_id, **data)
        except IntegrityError:
            raise ValidationException(
                message="案件不存在或关联数据无效",
                code="CONTACT_CREATE_INVALID",
                errors={"case_id": f"ID 为 {case_id} 的案件不存在"},
            ) from None

        logger.info(
            "创建工作人员成功",
            extra={
                "action": "create_contact",
                "contact_id": contact.id,
                "case_id": case_id,
            },
        )
        return contact

    @transaction.atomic
    def update_contact(
        self,
        contact_id: int,
        data: dict[str, Any],
        user: Any | None = None,
        perm_open_access: bool = False,
    ) -> CaseContact:  # pragma: no cover
        self.ensure_admin(user, perm_open_access=perm_open_access)

        try:
            contact = CaseContact.objects.get(id=contact_id)
        except CaseContact.DoesNotExist:
            raise NotFoundError(
                message="工作人员不存在",
                code="CONTACT_NOT_FOUND",
                errors={"contact_id": f"ID 为 {contact_id} 的工作人员不存在"},
            ) from None
        if not self._can_access_case(contact.case_id, user, perm_open_access):
            raise ForbiddenError("无权限访问该案件的联系人")
        self._validate_contact_data(contact.case_id, data)

        allowed_keys = CaseContactUpdate.model_fields.keys()
        for key, value in data.items():
            if key in allowed_keys:
                setattr(contact, key, value)
        contact.save()

        logger.info(
            "更新工作人员成功",
            extra={"action": "update_contact", "contact_id": contact_id},
        )
        return contact

    @transaction.atomic
    def delete_contact(
        self,
        contact_id: int,
        user: Any | None = None,
        perm_open_access: bool = False,
    ) -> dict[str, bool]:
        self.ensure_admin(user, perm_open_access=perm_open_access)

        try:
            contact = CaseContact.objects.get(id=contact_id)
        except CaseContact.DoesNotExist:
            raise NotFoundError(
                message="工作人员不存在",
                code="CONTACT_NOT_FOUND",
                errors={"contact_id": f"ID 为 {contact_id} 的工作人员不存在"},
            ) from None
        if not self._can_access_case(contact.case_id, user, perm_open_access):
            raise ForbiddenError("无权限访问该案件的联系人")

        contact.delete()

        logger.info(
            "删除工作人员成功",
            extra={"action": "delete_contact", "contact_id": contact_id},
        )
        return {"success": True}

    def search_contacts_public(
        self,
        q: str | None = None,
        court: str | None = None,
        role: str | None = None,
        limit: int = 20,
        *,
        user: Any | None = None,
        perm_open_access: bool = False,
    ) -> list[dict[str, Any]]:
        """跨案件搜索工作人员（需认证）"""
        self.ensure_admin(user, perm_open_access=perm_open_access)
        # B280-162：limit 必须夹取——负值会在切片抛 ValueError，超大值会生成 N 条 OR 巨查询
        limit = max(1, min(limit, 200))
        qs = CaseContact.objects.select_related("authority")
        qs = self._scope_contacts(qs, user, perm_open_access)

        if q:
            qs = qs.filter(name__icontains=q)
        if court:
            qs = qs.filter(authority__name__icontains=court)
        if role:
            qs = qs.filter(role=role)

        grouped: list[dict[str, Any]] = cast(
            list[dict[str, Any]],
            list(
                qs.values("authority__name", "name", "role")
                .annotate(occurrence_count=Count("id"))
                .order_by("-occurrence_count")[:limit]
            ),
        )

        if not grouped:
            return []

        # Build a single Q filter covering all (name, role, authority__name) combos
        combo_q = reduce(
            operator.or_,
            [Q(name=r["name"], role=r["role"], authority__name=r["authority__name"]) for r in grouped],
        )

        # 安全审计 065-be-contacts-1：两条补充查询必须复用同一 _scope_contacts 收敛口径，
        # 否则单所管理员按同名分组会取回他所案件 ID 与全库最新电话/地址。
        scoped_combo_qs = self._scope_contacts(CaseContact.objects.all(), user, perm_open_access).filter(combo_q)

        # Batch query 1: collect all case_ids per group
        all_contacts = scoped_combo_qs.values("name", "role", "authority__name", "case_id").distinct()
        case_id_map: dict[tuple[str, str, str], list[int]] = {}
        for cc in all_contacts:
            key: tuple[str, str, str] = (
                cc["name"],
                cc["role"],
                cc["authority__name"] or "",
            )
            case_id_map.setdefault(key, []).append(cc["case_id"])

        # Batch query 2: fetch latest contact per group (keep first per group; stop once all groups resolved)
        latest_qs = scoped_combo_qs.select_related("authority").order_by(
            "name", "role", "authority__name", "-updated_at"
        )
        latest_map: dict[tuple[str, str, str], CaseContact] = {}
        remaining: set[tuple[str, str, str]] = {
            (row["name"], row["role"], row["authority__name"] or "") for row in grouped
        }
        for contact in latest_qs:
            auth_name: str = (contact.authority.name or "") if contact.authority else ""
            key = (contact.name, contact.role, auth_name)
            if key in remaining and key not in latest_map:
                latest_map[key] = contact
                remaining.discard(key)
                if not remaining:
                    break

        # Assemble final results
        results: list[dict[str, Any]] = []
        for row in grouped:
            key = (row["name"], row["role"], row["authority__name"] or "")
            latest = latest_map.get(key)
            role_display = latest.get_role_display() if latest is not None else None
            phone = latest.phone if latest is not None else None
            address = latest.address if latest is not None else None
            results.append(
                {
                    "authority_name": row["authority__name"],
                    "name": row["name"],
                    "role": row["role"],
                    "role_display": role_display,
                    "phone": phone,
                    "address": address,
                    "occurrence_count": row["occurrence_count"],
                    "case_ids": case_id_map.get(key, []),
                }
            )

        return results
