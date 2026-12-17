"""Module for access context."""

import asyncio
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class AccessContext:
    user: Any | None
    org_access: dict[str, Any] | None
    perm_open_access: bool = False


def _resolve_missing_org_access(request: Any, user: Any) -> dict[str, Any] | None:
    """为纯 JWT/票据请求补算 org_access。

    OrgAccessMiddleware 在中间件期只见到 AnonymousUser（JWT/票据认证发生在视图期），
    request.org_access 仍未设置；不补算时团队授权数据会 fail-closed 退化为仅本人。
    只在同步上下文、且 user 是已持久化的 User 模型实例时补算：async 视图里直接做
    同步 ORM 会抛 SynchronousOnlyOperation（async 调用方需自行 sync_to_async 后再取）。
    """
    if getattr(user, "is_authenticated", False) is not True:
        return None
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        return None

    from django.contrib.auth import get_user_model
    from django.http import HttpRequest

    if not isinstance(request, HttpRequest) or not isinstance(user, get_user_model()):
        return None
    if getattr(user, "pk", None) is None:
        return None

    from apps.core.dependencies.business_organization import resolve_request_org_access

    return resolve_request_org_access(request, user)


def get_request_access_context(request: Any) -> AccessContext:
    existing = getattr(request, "access_ctx", None)
    if isinstance(existing, AccessContext):
        return existing

    user = getattr(request, "user", None)
    org_access = getattr(request, "org_access", None)
    if org_access is None:
        org_access = _resolve_missing_org_access(request, user)

    return AccessContext(
        user=user,
        org_access=org_access,
        perm_open_access=bool(getattr(request, "perm_open_access", False)),
    )
