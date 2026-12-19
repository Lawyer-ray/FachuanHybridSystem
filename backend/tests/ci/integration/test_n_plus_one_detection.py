"""N+1 query detection tests.

These tests verify that critical API endpoints don't generate excessive
database queries. They capture queries and assert an upper bound to
catch N+1 regressions.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.cases.models import Case
from apps.client.models import Client
from apps.contracts.models import Contract
from apps.reminders.models import Reminder


def _make_contract(**kwargs):
    return Contract.objects.create(
        name=kwargs.get("name", "N+1测试合同"),
        case_type=kwargs.get("case_type", "civil"),
    )


def _make_case(contract=None, **kwargs):
    return Case.objects.create(
        name=kwargs.get("name", "N+1测试案件"),
        contract=contract or _make_contract(),
        case_type=kwargs.get("case_type", "civil"),
    )


def _make_client(**kwargs):
    return Client.objects.create(
        name=kwargs.get("name", "N+1测试客户"),
        client_type=kwargs.get("client_type", Client.NATURAL),
        is_our_client=kwargs.get("is_our_client", True),
    )


#: 连接/事务控制语句，不是业务数据查询：statement_timeout 中间件的 set_config、
#: Django `transaction.atomic` 在测试事务内生成的 SAVEPOINT/RELEASE 等。
#: 它们只随「嵌套事务层数」变化，不随数据行数增长，不算 N+1。
_INFRA_SQL_PREFIXES = (
    "SELECT SET_CONFIG",
    "SET ",
    "SAVEPOINT ",
    "RELEASE SAVEPOINT ",
    "ROLLBACK TO SAVEPOINT ",
)


def _count_queries(func):
    """Execute func and return (result, query_count).

    只统计本次捕获区间内的查询：`connection.queries_log` 不会被
    CaptureQueriesContext 清理（捕获期间 reset_queries 已断开），直接读它会把
    同一用例里上一次测量的查询也算进来，基线对比因此失真。

    连接/事务控制语句（statement_timeout 中间件的 set_config、Django
    `transaction.atomic` 产生的 SAVEPOINT/RELEASE 等）不计入业务查询预算。
    """
    with CaptureQueriesContext(connection) as ctx:
        result = func()
    business = [q for q in ctx.captured_queries if not q["sql"].lstrip().upper().startswith(_INFRA_SQL_PREFIXES)]
    return result, len(business)


# ===================================================================
# Query Count Budgets (upper bounds)
# ===================================================================


@pytest.mark.django_db
def test_list_cases_query_budget(authenticated_client):
    """Listing cases should not generate excessive queries."""
    for i in range(5):
        _make_case(name=f"N+1案件{i}")
    resp, count = _count_queries(lambda: authenticated_client.get("/api/v1/cases/cases"))
    assert resp.status_code == 200
    assert count <= 20, f"list_cases used {count} queries (budget: 20)"


@pytest.mark.django_db
def test_list_clients_query_budget(authenticated_client):
    """Listing clients should not generate excessive queries."""
    for i in range(5):
        _make_client(name=f"N+1客户{i}")
    resp, count = _count_queries(lambda: authenticated_client.get("/api/v1/client/clients"))
    assert resp.status_code == 200
    assert count <= 15, f"list_clients used {count} queries (budget: 15)"


@pytest.mark.django_db
def test_list_contracts_query_budget(authenticated_client):
    """Listing contracts should not generate excessive queries."""
    for i in range(5):
        _make_contract(name=f"N+1合同{i}")
    resp, count = _count_queries(lambda: authenticated_client.get("/api/v1/contracts/contracts"))
    assert resp.status_code == 200
    assert count <= 25, f"list_contracts used {count} queries (budget: 25)"


@pytest.mark.django_db
def test_list_reminders_query_budget(authenticated_client):
    """Listing reminders should not generate excessive queries."""
    case = _make_case()
    for i in range(5):
        Reminder.objects.create(
            case=case,
            reminder_type="hearing",
            content=f"提醒{i}",
            due_at=datetime.now() + timedelta(days=i + 1),
        )
    resp, count = _count_queries(lambda: authenticated_client.get("/api/v1/reminders/list", {"case_id": case.id}))
    assert resp.status_code == 200
    assert count <= 15, f"list_reminders used {count} queries (budget: 15)"


@pytest.mark.django_db
def test_get_case_detail_query_budget(authenticated_client):
    """Getting a single case detail should use a bounded number of queries."""
    case = _make_case(name="详情测试案件")
    resp, count = _count_queries(lambda: authenticated_client.get(f"/api/v1/cases/cases/{case.id}"))
    assert resp.status_code == 200
    assert count <= 25, f"get_case_detail used {count} queries (budget: 25)"


@pytest.mark.django_db
def test_create_case_query_budget(authenticated_client, contract):
    """Creating a case should use a bounded number of queries."""
    resp, count = _count_queries(
        lambda: authenticated_client.post(
            "/api/v1/cases/cases",
            data=json.dumps(
                {
                    "name": "新建N+1测试案件",
                    "contract_id": contract.id,
                    "case_type": "civil",
                }
            ),
            content_type="application/json",
        )
    )
    assert resp.status_code == 200
    assert count <= 15, f"create_case used {count} queries (budget: 15)"


@pytest.mark.django_db
def test_list_cases_scales_linearly(authenticated_client):
    """Query count should not grow linearly with number of cases."""
    # 首次请求带 session/user 等一次性查询，先预热，基线才可比
    _count_queries(lambda: authenticated_client.get("/api/v1/cases/cases"))

    for i in range(5):
        _make_case(name=f"规模基线{i}")
    _, count_5 = _count_queries(lambda: authenticated_client.get("/api/v1/cases/cases"))

    for i in range(5, 20):
        _make_case(name=f"规模测试{i}")
    _, count_20 = _count_queries(lambda: authenticated_client.get("/api/v1/cases/cases"))

    # 5 条与 20 条走同一批 prefetch：行数翻 4 倍，查询数差值只允许小幅抖动
    growth = count_20 - count_5
    assert growth <= 2, f"查询数随行数增长：5 条 {count_5} 条查询 → 20 条 {count_20} 条查询（增 {growth}，允许 <= 2）"
    assert count_20 <= 25, f"20 cases used {count_20} queries (budget: 25)"
