from __future__ import annotations

import logging

from django.contrib.auth import password_validation
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from ninja.files import UploadedFile

from apps.core.exceptions import ConflictError, PermissionDenied, ValidationException
from apps.core.infrastructure import invalidate_users_access_context
from apps.core.security.admin_access import is_admin_user
from apps.organization.dtos import LawyerCreateDTO, LawyerUpdateDTO
from apps.organization.models import LawFirm, Lawyer, Team, TeamType
from apps.organization.services.access.organization_access_policy import OrganizationAccessPolicy

from .upload import LawyerUploadService

logger = logging.getLogger("apps.organization")


class LawyerMutationService:
    def __init__(
        self, access_policy: OrganizationAccessPolicy, upload_service: LawyerUploadService | None = None
    ) -> None:
        self.access_policy = access_policy
        self.upload_service = upload_service or LawyerUploadService()

    @transaction.atomic
    def create_lawyer(
        self,
        data: LawyerCreateDTO,
        user: Lawyer,
        license_pdf: UploadedFile | None = None,
        avatar: UploadedFile | None = None,
    ) -> Lawyer:  # pragma: no cover
        if not self.access_policy.can_create(user):
            logger.warning(
                "用户 %s 尝试创建律师但权限不足",
                user.pk,
                extra={"user_id": user.pk, "action": "create_lawyer"},
            )
            raise PermissionDenied(message="无权限创建律师", code="PERMISSION_DENIED")

        self._validate_create_data(data)
        self._enforce_privilege_fields_on_create(user, data)

        law_firm = None
        if data.law_firm_id:
            law_firm = LawFirm.objects.filter(id=data.law_firm_id).first()
            if law_firm is None:
                raise ValidationException(
                    message="律所不存在", code="LAWFIRM_NOT_FOUND", errors={"law_firm_id": "无效的律所 ID"}
                )

        lawyer = Lawyer(
            username=data.username,
            real_name=data.real_name or "",
            phone=data.phone,
            license_no=data.license_no or "",
            id_card=data.id_card or "",
            law_firm=law_firm,
            is_admin=data.is_admin,
        )
        self._validate_password_strength(data.password, lawyer)
        lawyer.set_password(data.password)
        self.upload_service.attach_license_pdf(lawyer, license_pdf)
        self.upload_service.attach_avatar(lawyer, avatar)
        lawyer.save()

        if data.lawyer_team_ids is not None:
            self._set_lawyer_teams(lawyer, data.lawyer_team_ids, law_firm)

        if data.biz_team_ids is not None:
            self._set_biz_teams(lawyer, data.biz_team_ids, law_firm)

        logger.info(
            "律师创建成功",
            extra={"lawyer_id": lawyer.pk, "user_id": user.pk, "action": "create_lawyer"},
        )
        return lawyer

    @transaction.atomic
    def update_lawyer(
        self,
        lawyer: Lawyer,
        data: LawyerUpdateDTO,
        user: Lawyer,
        license_pdf: UploadedFile | None = None,
        avatar: UploadedFile | None = None,
    ) -> Lawyer:
        if not self.access_policy.can_update_lawyer(user=user, lawyer=lawyer):
            logger.warning(
                "用户 %s 尝试更新律师 %s 但权限不足",
                user.pk,
                lawyer.pk,
                extra={"user_id": user.pk, "lawyer_id": lawyer.pk, "action": "update_lawyer"},
            )
            raise PermissionDenied(message="无权限更新该律师信息", code="PERMISSION_DENIED")

        self._enforce_privilege_fields_on_update(user=user, lawyer=lawyer, data=data)
        self._validate_update_data(lawyer, data)
        updated_fields = self._apply_field_updates(lawyer, data)
        self.upload_service.attach_license_pdf(lawyer, license_pdf)
        if license_pdf is not None:
            updated_fields.append("license_pdf")
        self.upload_service.attach_avatar(lawyer, avatar)
        if avatar is not None:
            updated_fields.append("avatar")
        if updated_fields:
            lawyer.save(update_fields=updated_fields)

        if data.lawyer_team_ids is not None:
            self._set_lawyer_teams(lawyer, data.lawyer_team_ids, lawyer.law_firm)

        if data.biz_team_ids is not None:
            self._set_biz_teams(lawyer, data.biz_team_ids, lawyer.law_firm)

        logger.info(
            "律师更新成功",
            extra={"lawyer_id": lawyer.pk, "user_id": user.pk, "action": "update_lawyer"},
        )
        return lawyer

    def _enforce_privilege_fields_on_create(self, user: Lawyer, data: LawyerCreateDTO) -> None:
        """非 superuser 只能在本所创建律师，且不能授予管理员（安全审计 A-02/C-06）。"""
        if bool(getattr(user, "is_superuser", False)):
            return
        if data.is_admin:
            raise PermissionDenied(message="仅超级管理员可授予管理员权限", code="ADMIN_GRANT_FORBIDDEN")
        if data.law_firm_id is not None and data.law_firm_id != getattr(user, "law_firm_id", None):
            raise PermissionDenied(message="仅可在本律所范围内创建律师", code="CROSS_FIRM_FORBIDDEN")

    def _enforce_privilege_fields_on_update(self, user: Lawyer, lawyer: Lawyer, data: LawyerUpdateDTO) -> None:
        """特权字段（is_admin/law_firm_id/团队归属）的变更管制（安全审计 A-02/C-06、b-0248-f1）。

        - self 更新不得改 is_admin / law_firm_id（防自我提权、防跳所）；
        - 非 superuser 一律不得变更 law_firm_id（跨所迁移仅 superuser）；
        - 非管理员不得变更 lawyer_team_ids / biz_team_ids（团队归属即可见范围）。
        """
        is_superuser = bool(getattr(user, "is_superuser", False))
        if is_superuser:
            return
        # 复审结论：is_admin 变更（任意方向）整体收紧为仅超管，与 create 口径对齐，
        # 防所管理员经 UPDATE 路径互相授予/撤销管理员绕过 create 拦截。
        if data.is_admin is not None and data.is_admin != lawyer.is_admin:
            raise PermissionDenied(message="仅超级管理员可变更管理员权限", code="ADMIN_CHANGE_FORBIDDEN")
        if data.law_firm_id is not None and data.law_firm_id != getattr(lawyer, "law_firm_id", None):
            raise PermissionDenied(message="仅超级管理员可变更律师所属律所", code="CROSS_FIRM_FORBIDDEN")
        # 团队归属决定 org_access 可见律师集合（案件/合同/凭证访问边界）；自更新不得变更（安全审计 b-0248-f1）。
        if not is_admin_user(user):
            for team_ids, current_teams in (
                (data.lawyer_team_ids, lawyer.lawyer_teams),
                (data.biz_team_ids, lawyer.biz_teams),
            ):
                if team_ids is not None and set(team_ids) != set(current_teams.values_list("id", flat=True)):
                    raise PermissionDenied(message="仅管理员可变更律师团队归属", code="TEAM_CHANGE_FORBIDDEN")

    def _apply_field_updates(self, lawyer: Lawyer, data: LawyerUpdateDTO) -> list[str]:
        updated: list[str] = []

        if data.real_name is not None:
            lawyer.real_name = data.real_name
            updated.append("real_name")
        if data.phone is not None:
            lawyer.phone = data.phone
            updated.append("phone")
        if data.license_no is not None:
            lawyer.license_no = data.license_no
            updated.append("license_no")
        if data.id_card is not None:
            lawyer.id_card = data.id_card
            updated.append("id_card")
        if data.is_admin is not None:
            lawyer.is_admin = data.is_admin
            updated.append("is_admin")

        if data.law_firm_id is not None:
            law_firm = LawFirm.objects.filter(id=data.law_firm_id).first()
            if law_firm is None:
                raise ValidationException(
                    message="律所不存在", code="LAWFIRM_NOT_FOUND", errors={"law_firm_id": "无效的律所 ID"}
                )
            lawyer.law_firm = law_firm
            updated.append("law_firm_id")

        if data.password:
            self._validate_password_strength(data.password, lawyer)
            lawyer.set_password(data.password)
            updated.append("password")

        return updated

    def _validate_password_strength(self, password: str, user: Lawyer) -> None:
        """管理员建号/改号统一走 AUTH_PASSWORD_VALIDATORS（安全审计：密码策略统一）。

        Raises:
            ValidationException: 密码不满足 settings.AUTH_PASSWORD_VALIDATORS。
        """
        try:
            password_validation.validate_password(password, user=user)
        except DjangoValidationError as exc:
            raise ValidationException(
                message="密码不符合安全策略",
                code="WEAK_PASSWORD",
                errors={"password": "; ".join(exc.messages)},
            ) from None

    @transaction.atomic
    def delete_lawyer(self, lawyer: Lawyer, user: Lawyer) -> None:
        if not self.access_policy.can_delete_lawyer(user=user, lawyer=lawyer):
            logger.warning(
                "用户 %s 尝试删除律师 %s 但权限不足",
                user.pk,
                lawyer.pk,
                extra={"user_id": user.pk, "lawyer_id": lawyer.pk, "action": "delete_lawyer"},
            )
            raise PermissionDenied(message="无权限删除该律师", code="PERMISSION_DENIED")

        if hasattr(lawyer, "created_cases") and lawyer.created_cases.exists():
            raise ConflictError(message="该律师创建了案件,无法删除", code="LAWYER_HAS_CASES")

        affected_team_ids = set(lawyer.lawyer_teams.values_list("id", flat=True))
        affected_user_ids = set(
            Lawyer.objects.filter(lawyer_teams__id__in=affected_team_ids).values_list("id", flat=True).distinct()
        )
        affected_user_ids.add(lawyer.pk)

        lawyer.delete()

        invalidate_users_access_context(list(affected_user_ids), org_access=True, case_grants=False)
        logger.info(
            "律师删除成功",
            extra={"lawyer_id": lawyer.pk, "user_id": user.pk, "action": "delete_lawyer"},
        )

    def _validate_create_data(self, data: LawyerCreateDTO) -> None:  # pragma: no cover
        if Lawyer.objects.filter(username=data.username).exists():
            raise ValidationException(
                message="用户名已存在", code="DUPLICATE_USERNAME", errors={"username": "该用户名已被使用"}
            )

        if data.phone and Lawyer.objects.filter(phone=data.phone).exists():
            raise ValidationException(
                message="手机号已存在", code="DUPLICATE_PHONE", errors={"phone": "该手机号已被使用"}
            )

    def _validate_update_data(self, lawyer: Lawyer, data: LawyerUpdateDTO) -> None:  # pragma: no cover
        if data.phone and data.phone != lawyer.phone and Lawyer.objects.filter(phone=data.phone).exists():
            raise ValidationException(
                message="手机号已存在", code="DUPLICATE_PHONE", errors={"phone": "该手机号已被使用"}
            )

    def _set_lawyer_teams(
        self, lawyer: Lawyer, team_ids: list[int], law_firm: LawFirm | None
    ) -> None:  # pragma: no cover
        teams = list(Team.objects.filter(id__in=team_ids, team_type=TeamType.LAWYER))

        if not teams:
            raise ValidationException(
                message="律师必须至少关联一个律师团队",
                code="NO_LAWYER_TEAMS",
                errors={"lawyer_team_ids": "至少需要一个律师团队"},
            )

        if law_firm and any(t.law_firm_id != law_firm.pk for t in teams):
            raise ValidationException(
                message="团队所属律所必须与律师所属律所一致",
                code="TEAM_LAWFIRM_MISMATCH",
                errors={"lawyer_team_ids": "团队律所不匹配"},
            )

        old_team_ids = set(lawyer.lawyer_teams.values_list("id", flat=True))
        lawyer.lawyer_teams.set(teams)

        affected_team_ids = old_team_ids | {t.id for t in teams}
        affected_user_ids = set(
            Lawyer.objects.filter(lawyer_teams__id__in=affected_team_ids).values_list("id", flat=True).distinct()
        )

        invalidate_users_access_context(list(affected_user_ids), org_access=True, case_grants=False)

    def _set_biz_teams(self, lawyer: Lawyer, team_ids: list[int], law_firm: LawFirm | None) -> None:  # pragma: no cover
        teams = list(Team.objects.filter(id__in=team_ids, team_type=TeamType.BIZ))

        if law_firm and any(t.law_firm_id != law_firm.pk for t in teams):
            raise ValidationException(
                message="团队所属律所必须与律师所属律所一致",
                code="TEAM_LAWFIRM_MISMATCH",
                errors={"biz_team_ids": "团队律所不匹配"},
            )

        lawyer.biz_teams.set(teams)
