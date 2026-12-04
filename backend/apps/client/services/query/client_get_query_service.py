"""当事人单条查询服务。"""

from typing import Any

from django.db.models import QuerySet

from apps.client.models import Client
from apps.client.services.client_internal_query_service import ClientInternalQueryService
from apps.client.services.client_query_builder import ClientQueryBuilder
from apps.core.exceptions import NotFoundError


class ClientGetQueryService:
    def __init__(
        self,
        internal_query_service: ClientInternalQueryService | None = None,
        query_builder: ClientQueryBuilder | None = None,
    ) -> None:
        self._internal_query_service = internal_query_service
        self._query_builder = query_builder

    @property
    def internal_query_service(self) -> ClientInternalQueryService:
        if self._internal_query_service is None:
            self._internal_query_service = ClientInternalQueryService()
        return self._internal_query_service

    @property
    def query_builder(self) -> ClientQueryBuilder:
        if self._query_builder is None:
            self._query_builder = ClientQueryBuilder()
        return self._query_builder

    def get_client(self, *, client_id: int, user: Any | None = None) -> Client:
        client = self.internal_query_service.get_client(client_id=client_id)
        if not client:
            raise NotFoundError(message="客户不存在", code="CLIENT_NOT_FOUND")
        return client

    def get_client_with_party_fields(self, *, client_id: int) -> Client:
        """360 详情：带 case_count / contract_count / identity_doc_status 等标注列。"""
        queryset: QuerySet[Client, Client] = self.query_builder.build_party_detail_queryset()
        client = queryset.filter(id=client_id).first()
        if not client:
            raise NotFoundError(message="客户不存在", code="CLIENT_NOT_FOUND")
        return client
