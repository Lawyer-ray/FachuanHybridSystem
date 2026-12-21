"""当事人列表的 OR 每一支都有对应的 PostgreSQL 表达式索引。"""

import pytest
from django.db import connection

from apps.client.models import Client
from apps.client.services.client_query_builder import ClientQueryBuilder


@pytest.mark.skipif(connection.vendor != "postgresql", reason="PostgreSQL trigram 索引")
def test_client_search_index_matches_party_filters() -> None:
    queryset = ClientQueryBuilder().build_party_base_queryset(keyword="example")
    sql, params = queryset.query.sql_with_params()
    index = next(i for i in Client._meta.indexes if i.name == "cases_client_upper_trgm")
    ddl = str(index.create_sql(Client, connection.schema_editor(collect_sql=True)))

    assert "USING gin" in ddl
    assert params == ("%example%",) * 4
    for field in ("name", "phone", "wechat_alias", "id_number"):
        assert f'UPPER("{Client._meta.db_table}"."{field}"::text) LIKE UPPER(%s)' in sql
        assert f'(UPPER("{field}")) gin_trgm_ops' in ddl
