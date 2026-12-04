"""当事人列表查询服务。"""

from typing import Any

from django.db.models import QuerySet

from apps.client.models import Client
from apps.client.services.client_query_builder import ClientQueryBuilder
from apps.core.api.pagination import paginate_queryset


class ClientListQueryService:
    def __init__(self, query_builder: ClientQueryBuilder | None = None) -> None:
        self.query_builder = query_builder or ClientQueryBuilder()

    def list_clients(
        self,
        *,
        client_type: str | None = None,
        is_our_client: bool | None = None,
        search: str | None = None,
        user: Any | None = None,
    ) -> QuerySet[Client, Client]:
        return self.query_builder.build_queryset(
            client_type=client_type,
            is_our_client=is_our_client,
            search=search,
        )

    def list_parties_paged(
        self,
        *,
        keyword: str | None = None,
        side: str | None = None,
        client_type: str | None = None,
        has_cases: bool = False,
        duplicates: bool = False,
        include_archived: bool = False,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """当事人库分页列表：服务端分页 + 全库 facets（与合同列表同口径）。"""
        queryset = self.query_builder.build_party_list_queryset(
            keyword=keyword,
            side=side,
            client_type=client_type,
            has_cases=has_cases,
            duplicates=duplicates,
            include_archived=include_archived,
        )
        page_data = paginate_queryset(queryset, page=page, page_size=page_size)
        return {
            "items": page_data["items"],
            "total": page_data["total"],
            "page": page_data["page"],
            "page_size": page_data["page_size"],
            "facets": self.query_builder.build_party_facets(include_archived=include_archived),
        }
