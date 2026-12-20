"""回归：``smoke_check`` 临时提升既有非 staff 的 ``smoke_admin`` 后必须还原（安全审计 C-03）。

旧实现：``_ensure_smoke_superuser`` 命中库中既有 ``username=smoke_admin`` 且 ``is_staff=False``
的账号时把它置 ``is_staff=True`` 并落库，但返回 ``(user, False)``；``handle`` 的 ``finally``
只在「本次新建」时才清理，于是这个既有账号被永久提权为 staff。修法：记录本次是否临时提升，
命令结束时把 ``is_staff`` 还原为 ``False``。
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model

from apps.automation.management.commands.smoke_check import Command

#: 除「建/取 smoke 用户」以外的每一步冒烟都跳过（migrate 单独 mock），只看账号状态。
_SKIP_EVERYTHING: dict[str, Any] = {
    "yes": True,
    "skip_admin": True,
    "skip_upload": True,
    "skip_websocket": True,
    "skip_q": True,
    "skip_capabilities": True,
    "skip_disk": True,
}


@pytest.mark.django_db
def test_existing_non_staff_smoke_admin_is_restored_after_handle() -> None:
    """既有非 staff 的 smoke_admin 跑完命令后必须仍是 is_staff=False，且账号没被删。"""
    User = get_user_model()
    User.objects.create_user(username="smoke_admin", password="smoke-test-only", is_staff=False)

    with patch("apps.automation.management.commands.smoke_check.call_command"):
        Command().handle(**_SKIP_EVERYTHING)

    restored = User.objects.get(username="smoke_admin")
    assert restored.is_staff is False
