"""只编译 PostgreSQL 查询和索引 SQL，不连接数据库。"""

import re

import pytest
from django.db import connection

from apps.cases.models import Case, CaseNumber
from apps.cases.services.case.case_search_service import CaseSearchService


@pytest.mark.skipif(connection.vendor != "postgresql", reason="PostgreSQL trigram 索引")
def test_case_search_indexes_match_icontains() -> None:
    service = CaseSearchService()
    cases = service.list_cases(search="example", perm_open_access=True, slim=True)
    numbers = service.search_by_case_number("12345", perm_open_access=True, slim=True)

    for model, queryset, fields in (
        (Case, cases, {"name", "cause_of_action"}),
        (CaseNumber, numbers, {"number"}),
    ):
        sql, _ = queryset.query.sql_with_params()
        # 案号在 IN 子查询内，表别名由 ORM 分配。
        assert set(re.findall(r'UPPER\("[^"]+"\."([^"]+)"::text\) LIKE UPPER\(%s\)', sql)) == fields
        index = next(i for i in model._meta.indexes if i.name == f"{model._meta.db_table}_upper_trgm")
        ddl = str(index.create_sql(model, connection.schema_editor(collect_sql=True)))
        assert "USING gin" in ddl
        for field in fields:
            assert f'(UPPER("{field}")) gin_trgm_ops' in ddl
