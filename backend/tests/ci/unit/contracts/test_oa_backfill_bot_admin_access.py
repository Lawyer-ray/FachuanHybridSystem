"""OA 案号回填机器人 Admin 行级访问控制测试（审计 b-0096-f1）.

机器人语义是「每律师一个」（`owner` 唯一），因此该 ModelAdmin 的行级口径只能是
owner 归属：非管理员的 staff 既不能在 changelist 看到他人机器人，也不能改他人的
`is_enabled`（改掉等于用一次点击停掉他人的 OA 案号回填）。
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest
from django.contrib.admin.sites import AdminSite
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied
from django.test import RequestFactory
from django.utils import timezone

from apps.contracts.admin.contract_oa_backfill_bot_admin import ContractOaBackfillBotAdmin
from apps.contracts.models import ContractOaBackfillBot

User = get_user_model()

_CHANGELIST_PATH = "/admin/contracts/contractoabackfillbot/"


def _make_bot(owner: Any) -> ContractOaBackfillBot:
    return ContractOaBackfillBot.objects.create(
        owner=owner,
        watch_since=timezone.now() - timedelta(days=1),
    )


def _staff(username: str, *, is_admin: bool = False) -> Any:
    """staff 用户 + view/change_contractoabackfillbot 权限（非 superuser）。"""
    user = User.objects.create_user(username=username, is_staff=True, is_admin=is_admin)
    user.user_permissions.add(
        *Permission.objects.filter(
            content_type__app_label="contracts",
            codename__in=["view_contractoabackfillbot", "change_contractoabackfillbot"],
        )
    )
    return User.objects.get(pk=user.pk)


def _request(user: Any) -> Any:
    request = RequestFactory().get(_CHANGELIST_PATH)
    request.user = user
    return request


def _admin() -> ContractOaBackfillBotAdmin:
    return ContractOaBackfillBotAdmin(ContractOaBackfillBot, AdminSite())


@pytest.mark.django_db
class TestBackfillBotAdminOwnerScoping:
    def test_changelist_queryset_excludes_other_owner_bot(self) -> None:
        """非管理员 staff 的 changelist 只含自己的机器人（is_admin 保持全量）。"""
        staff_a = _staff("bot_admin_staff_a")
        staff_b = _staff("bot_admin_staff_b")
        bot_a = _make_bot(staff_a)
        bot_b = _make_bot(staff_b)

        assert list(_admin().get_queryset(_request(staff_a)).values_list("id", flat=True)) == [bot_a.pk]

        platform_admin = _staff("bot_admin_platform", is_admin=True)
        assert set(_admin().get_queryset(_request(platform_admin)).values_list("id", flat=True)) == {
            bot_a.pk,
            bot_b.pk,
        }

    def test_change_permission_denied_for_other_owner_bot(self) -> None:
        """他人机器人的变更权限必须为 False，本人的为 True。"""
        staff_a = _staff("bot_admin_perm_a")
        staff_b = _staff("bot_admin_perm_b")
        bot_a = _make_bot(staff_a)
        bot_b = _make_bot(staff_b)

        assert _admin().has_change_permission(_request(staff_a), bot_a) is True
        assert _admin().has_change_permission(_request(staff_a), bot_b) is False

    def test_save_model_denies_other_owner_bot(self) -> None:
        """保存他人机器人 → PermissionDenied，且 is_enabled 不被改写。"""
        staff_a = _staff("bot_admin_save_a")
        staff_b = _staff("bot_admin_save_b")
        bot_b = _make_bot(staff_b)
        bot_b.is_enabled = False

        with pytest.raises(PermissionDenied):
            _admin().save_model(_request(staff_a), bot_b, MagicMock(), True)

        assert ContractOaBackfillBot.objects.get(pk=bot_b.pk).is_enabled is True

    def test_save_model_allows_own_bot(self) -> None:
        """本人机器人仍可在后台翻开关（保持既有运维能力）。"""
        staff_a = _staff("bot_admin_own_a")
        bot_a = _make_bot(staff_a)
        bot_a.is_enabled = False

        _admin().save_model(_request(staff_a), bot_a, MagicMock(), True)

        assert ContractOaBackfillBot.objects.get(pk=bot_a.pk).is_enabled is False
