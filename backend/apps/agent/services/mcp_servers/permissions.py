"""外部 MCP 服务权限判定（个人 / 律所两级隔离，同口径对齐 ``services/skills/permissions.py``）。"""

from __future__ import annotations

from typing import Any


def _firm_id(lawyer: Any) -> int | None:
    value = getattr(lawyer, "law_firm_id", None)
    return int(value) if value is not None else None


def can_manage_firm(lawyer: Any) -> bool:
    """是否拥有所在律所的共享 MCP 管理权限（须同时满足 ``is_admin`` 且归属具体律所）。"""
    return bool(lawyer is not None and getattr(lawyer, "is_admin", False) and _firm_id(lawyer) is not None)


def same_firm(lawyer: Any, server: Any) -> bool:
    firm_id = _firm_id(lawyer)
    if firm_id is None:
        return False
    return getattr(server, "law_firm_id", None) == firm_id


def can_view(lawyer: Any, server: Any) -> bool:
    """能否查看该外部 MCP：个人仅本人；所内仅同所成员。"""
    if lawyer is None or server is None:
        return False
    scope = str(getattr(server, "scope", ""))
    if scope == "lawyer":
        return getattr(server, "lawyer_id", None) == getattr(lawyer, "pk", None)
    if scope == "law_firm":
        return same_firm(lawyer, server)
    return False


def can_edit(lawyer: Any, server: Any) -> bool:
    """能否修改/删除该外部 MCP：个人仅本人；所内仅同所管理员。"""
    if lawyer is None or server is None:
        return False
    scope = str(getattr(server, "scope", ""))
    if scope == "lawyer":
        return getattr(server, "lawyer_id", None) == getattr(lawyer, "pk", None)
    if scope == "law_firm":
        return same_firm(lawyer, server) and can_manage_firm(lawyer)
    return False


def can_create_in_scope(lawyer: Any, scope: str) -> bool:
    if lawyer is None:
        return False
    if scope == "lawyer":
        return getattr(lawyer, "pk", None) is not None
    if scope == "law_firm":
        return can_manage_firm(lawyer)
    return False
