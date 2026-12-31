"""当事人列表查询服务。"""

import math
from typing import Any

from django.db.models import QuerySet

from apps.client.models import Client
from apps.client.services.client_query_builder import ClientQueryBuilder, PartyListSort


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
        kwargs: dict[str, Any] = {
            "client_type": client_type,
            "is_our_client": is_our_client,
            "search": search,
        }
        if user is not None:
            kwargs["user"] = user
        return self.query_builder.build_queryset(**kwargs)

    def list_parties_paged(
        self,
        *,
        keyword: str | None = None,
        side: str | None = None,
        client_type: str | None = None,
        has_cases: bool = False,
        duplicates: bool = False,
        # sort 白名单由 API 层 Literal 卡住（越界 422）；本层只透传，解释权在 apply_party_list_order
        sort: PartyListSort | None = None,
        page: int = 1,
        page_size: int = 20,
        user: Any | None = None,
    ) -> dict[str, Any]:
        """当事人库分页列表：服务端分页 + 全库 facets（与合同列表同口径）。

        两段式：先在**不带派生列**的查询上分页（快），再只给这一页补
        case_count / identity_doc_status / duplicate_group（20 行 × 两个 EXISTS）。
        旧写法把注解和分页放同一条 SQL，`.count()` 被包成带 EXISTS 的子查询，
        497 条当事人实测 520ms —— 分母只是页头一行字。

        排序（``sort``）作用在**补完派生列**的那条查询上：``case_desc`` 排的是 case_count，
        只有注解之后才存在；排序与取页仍是同一条 SQL。
        """
        base = self.query_builder.build_party_base_queryset(
            keyword=keyword,
            side=side,
            client_type=client_type,
            has_cases=has_cases,
            duplicates=duplicates,
            user=user,
        )
        # 计数走不带派生列的查询；取页时才补派生列，且 LIMIT 先生效——
        # 两个 EXISTS 只对**这一页的 20 行**求值，而不是对全库。
        page = max(1, page)
        page_size = max(1, min(page_size, 100))
        total = base.count()
        offset = (page - 1) * page_size
        display_qs = self.query_builder.apply_party_list_order(
            self.query_builder.annotate_party_fields(base, user=user).distinct(), sort=sort
        )
        items = list(display_qs[offset : offset + page_size])
        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": max(1, math.ceil(total / page_size)),
            "facets": self.query_builder.build_party_facets(user=user),
        }
