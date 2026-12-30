"""当事人权限策略。"""

from typing import Any

from apps.core.security import DjangoPermsMixin


class ClientAccessPolicy(DjangoPermsMixin):
    def can_view_client(self, user: Any | None, client: Any) -> bool:
        """客户行级访问：管理员、负责人，或存量未设负责人（保持原功能权限行为）。"""
        if user is None or not getattr(user, "is_authenticated", False):
            return False
        if self.is_admin(user):
            return True
        owner_id = getattr(client, "owner_id", None)
        if owner_id is None:
            return True
        return bool(owner_id == getattr(user, "id", None))

    def ensure_can_view_client(self, user: Any | None, client: Any, message: str = "无权限访问该当事人") -> None:
        if self.can_view_client(user, client):
            return
        from apps.core.exceptions import ForbiddenError

        raise ForbiddenError(message)

    def can_create_client(self, user: Any | None) -> bool:
        return bool(self.has_perm(user, "client.add_client"))

    def ensure_can_create_client(self, user: Any | None) -> None:
        self.ensure_has_perm(user, "client.add_client", "无权限创建客户")

    def can_update_client(self, user: Any | None) -> bool:
        return bool(self.has_perm(user, "client.change_client"))

    def ensure_can_update_client(self, user: Any | None) -> None:
        self.ensure_has_perm(user, "client.change_client", "无权限更新该客户")

    def can_delete_client(self, user: Any | None) -> bool:
        return bool(self.has_perm(user, "client.delete_client"))

    def ensure_can_delete_client(self, user: Any | None) -> None:
        self.ensure_has_perm(user, "client.delete_client", "无权限删除该客户")
