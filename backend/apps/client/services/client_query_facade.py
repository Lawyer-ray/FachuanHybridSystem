"""当事人查询门面（含权限检查）。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db.models import QuerySet

from .client_access_policy import ClientAccessPolicy
from .client_history_service import ClientHistoryService
from .client_query_service import ClientQueryService
from .client_relation_service import ClientRelationService

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser as User

    from apps.client.models import Client
    from apps.client.ports import RelatedItemsPort

    from .client_co_party_service import ClientCoPartyService
    from .client_query_builder import PartyListSort


class ClientQueryFacade:
    def __init__(
        self,
        query_service: ClientQueryService | None = None,
        access_policy: ClientAccessPolicy | None = None,
        related_items_port: RelatedItemsPort | None = None,
        relation_service: ClientRelationService | None = None,
        history_service: ClientHistoryService | None = None,
        co_party_service: ClientCoPartyService | None = None,
    ) -> None:
        self._query_service = query_service
        self._access_policy = access_policy
        self._related_items_port = related_items_port
        self._relation_service = relation_service
        self._history_service = history_service
        self._co_party_service = co_party_service

    @property
    def query_service(self) -> ClientQueryService:
        if self._query_service is None:
            self._query_service = ClientQueryService()
        return self._query_service

    @property
    def access_policy(self) -> ClientAccessPolicy:
        if self._access_policy is None:
            self._access_policy = ClientAccessPolicy()
        return self._access_policy

    @property
    def relation_service(self) -> ClientRelationService:
        if self._relation_service is None:
            self._relation_service = ClientRelationService()
        return self._relation_service

    @property
    def history_service(self) -> ClientHistoryService:
        if self._history_service is None:
            self._history_service = ClientHistoryService()
        return self._history_service

    @property
    def co_party_service(self) -> ClientCoPartyService:
        if self._co_party_service is None:
            from .client_co_party_service import ClientCoPartyService

            self._co_party_service = ClientCoPartyService()
        return self._co_party_service

    @property
    def related_items_port(self) -> RelatedItemsPort:
        if self._related_items_port is None:
            from .wiring import get_related_items_port

            self._related_items_port = get_related_items_port()
        return self._related_items_port

    def list_clients(
        self,
        *,
        client_type: str | None = None,
        is_our_client: bool | None = None,
        search: str | None = None,
        user: User | None = None,
    ) -> QuerySet[Client, Client]:
        if user is not None:
            self.access_policy.ensure_has_perm(user, "client.view_client", "无权限查看客户")
        return self.query_service.list_clients(
            client_type=client_type,
            is_our_client=is_our_client,
            search=search,
            user=user,
        )

    def list_parties_paged(
        self,
        *,
        keyword: str | None = None,
        side: str | None = None,
        client_type: str | None = None,
        has_cases: bool = False,
        duplicates: bool = False,
        # sort 白名单由 API 层 Literal 卡住（越界 422）；这里只透传
        sort: PartyListSort | None = None,
        page: int = 1,
        page_size: int = 20,
        user: User | None = None,
    ) -> dict[str, Any]:
        if user is not None:
            self.access_policy.ensure_has_perm(user, "client.view_client", "无权限查看客户")
        return self.query_service.list_parties_paged(
            keyword=keyword,
            side=side,
            client_type=client_type,
            has_cases=has_cases,
            duplicates=duplicates,
            sort=sort,
            page=page,
            page_size=page_size,
            user=user,
        )

    def _ensure_client_row_access(self, user: User | None, client: Any) -> None:
        if user is None:
            return
        self.access_policy.ensure_can_view_client(user, client, "无权限查看该客户")

    def get_client(self, *, client_id: int, user: User | None = None) -> Client:
        if user is not None:
            self.access_policy.ensure_has_perm(user, "client.view_client", "无权限查看客户")
        client = self.query_service.get_client(client_id=client_id, user=user)
        self._ensure_client_row_access(user, client)
        return client

    def get_client_with_party_fields(self, *, client_id: int, user: User | None = None) -> Client:
        """360 详情：带计数/证件状态标注的客户（GET/PUT 响应共用同一形状）。"""
        if user is not None:
            self.access_policy.ensure_has_perm(user, "client.view_client", "无权限查看客户")
        client = self.query_service.get_client_with_party_fields(client_id=client_id)
        self._ensure_client_row_access(user, client)
        return client

    def get_party_relations(self, *, client_id: int, user: User | None = None) -> dict[str, Any]:
        """关联影响面：与删除守卫共用 ClientRelationService 的 blocker 口径。"""
        if user is not None:
            self.access_policy.ensure_has_perm(user, "client.view_client", "无权限查看客户")
        client = self.query_service.get_client(client_id=client_id)
        self._ensure_client_row_access(user, client)
        return self.relation_service.build(client)

    def get_party_co_parties(self, *, client_id: int, user: User | None = None) -> dict[str, Any]:
        """对手方聚合：与本当事人同合同的 OPPOSING 当事人（合同级 ACL 经 CoPartyPort 过滤）。"""
        if user is not None:
            self.access_policy.ensure_has_perm(user, "client.view_client", "无权限查看客户")
        client = self.query_service.get_client(client_id=client_id)
        self._ensure_client_row_access(user, client)
        return self.co_party_service.build(client_id=client_id, user=user)

    def get_party_history(
        self, *, client_id: int, page: int = 1, page_size: int = 20, user: User | None = None
    ) -> dict[str, Any]:
        if user is not None:
            self.access_policy.ensure_has_perm(user, "client.view_client", "无权限查看客户")
        client = self.query_service.get_client(client_id=client_id)
        self._ensure_client_row_access(user, client)
        return self.history_service.list_history(client_id=client_id, page=page, page_size=page_size)

    def get_clients_by_ids(self, *, client_ids: list[int], user: User | None = None) -> list[Client]:
        if user is not None:
            self.access_policy.ensure_has_perm(user, "client.view_client", "无权限查看客户")
        clients = self.query_service.get_clients_by_ids(client_ids=client_ids)
        if user is None:
            return clients
        return [c for c in clients if self.access_policy.can_view_client(user, c)]

    def get_related_items(self, *, client_id: int, user: User | None = None) -> dict[str, list[dict[str, Any]]]:
        """获取客户关联的案件和合同（安全审计：按查询用户过滤越权条目）。

        跨模块（cases/contracts）查询经 RelatedItemsPort 委托适配器，
        本门面只负责客户查看权限校验。
        """
        if user is not None:
            self.access_policy.ensure_has_perm(user, "client.view_client", "无权限查看客户")
        client = self.query_service.get_client(client_id=client_id)
        self._ensure_client_row_access(user, client)
        return self.related_items_port.get_related_items(client_id=client_id, user=user)
