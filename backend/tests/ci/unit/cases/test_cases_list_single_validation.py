"""``GET /api/v1/cases/cases`` 单次序列化门禁：直出字节 = Ninja 二次校验路径的字节。

背景：端点先把每行序列化成 dict（``CaseOut`` / ``CaseSlimOut``），Ninja 又对这份 dict 跑一遍
``model_validate(ResponseObject(result)) + model_dump()``（``ninja/operation.py:426-464``）。
快路径要求「response 注解是单一类 **且** 端点返回该 BaseModel 实例」，而
``list[CaseOut] | list[CaseSlimOut]`` 是 GenericAlias、端点给的是 dict → 永远走不到。
200 行实测二次校验 34ms（slim 占该端点 65–76% CPU）。现在端点自己渲染 HttpResponse
直出（``case_api._render_json``），Ninja 对 HttpResponse 原样放行（``operation.py:384``）。

红线是「不传新增参数时响应逐字节不变」，所以本文件不复述期望 JSON，而是把端点渲染前的
同一份 payload 喂回 Ninja 的慢路径，两边逐字节对比（键序、中文转义、分隔符、空值格式
全部在对比范围内）。

反向验证（确认门禁是真门禁）：把 ``case_api._render_json`` 里的站点渲染器换成
``json.dumps(payload)``（默认 ensure_ascii=True + 带空格分隔符），本文件三个用例立即变红。
"""

from __future__ import annotations

from typing import Any

import pytest
from django.http import HttpRequest
from ninja.operation import ResponseObject

from apps.cases.api import case_api
from apps.cases.models import CaseParty
from apps.client.models import ClientIdentityDoc
from apps.testing.factories import CaseFactory, CaseLogFactory, ClientFactory, ClientIdentityDocFactory, ContractFactory

LIST_URL = "/api/v1/cases/cases"
CASE_COUNT = 3


def _seed(count: int = CASE_COUNT) -> int:
    """一个合同下 N 个案件，每件带当事人 + 证件 + 日志（全量响应里 7 个嵌套集合的真实现场）。"""
    contract = ContractFactory()
    for i in range(count):
        case = CaseFactory(contract=contract, name=f"单次校验案件-{contract.pk}-{i}", current_stage="first_trial")
        client = ClientFactory(name=f"单次校验当事人-{contract.pk}-{i}")
        CaseParty.objects.create(case=case, client=client, legal_status="plaintiff")
        ClientIdentityDocFactory(client=client, doc_type=ClientIdentityDoc.ID_CARD)
        CaseLogFactory(case=case)
    return contract.pk


def _ninja_slow_path_content(payload: Any) -> str:
    """复刻 ``ninja/operation.py:452-464`` 的慢路径，返回它渲染出的 JSON 文本。"""
    from apiSystem.api import UTF8JSONRenderer

    operation = case_api.list_cases._ninja_operation
    validated = operation.response_models[200].model_validate(ResponseObject(payload))
    revalidated = validated.model_dump(
        by_alias=operation.by_alias,
        exclude_unset=operation.exclude_unset,
        exclude_defaults=operation.exclude_defaults,
        exclude_none=operation.exclude_none,
    )["response"]
    return UTF8JSONRenderer().render(None, revalidated, response_status=200)


@pytest.fixture
def rendered_payload(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """记录端点渲染前的 payload，供本文件复算 Ninja 慢路径本该产出的字节。"""
    captured: dict[str, Any] = {}
    real_render = case_api._render_json

    def _spy_render(request: HttpRequest, payload: Any) -> str:
        captured["payload"] = payload
        return real_render(request, payload)

    monkeypatch.setattr(case_api, "_render_json", _spy_render)
    return captured


@pytest.mark.django_db
class TestCasesListSingleValidation:
    def test_full_response_bytes_match_ninja_revalidation_path(
        self, authenticated_client: Any, rendered_payload: dict[str, Any]
    ) -> None:
        contract_id = _seed()
        resp = authenticated_client.get(f"{LIST_URL}?contract_id={contract_id}")

        assert resp.status_code == 200
        assert resp.headers["Content-Type"] == "application/json; charset=utf-8"
        assert resp.content.decode() == _ninja_slow_path_content(rendered_payload["payload"])

    def test_slim_response_bytes_match_ninja_revalidation_path(
        self, authenticated_client: Any, rendered_payload: dict[str, Any]
    ) -> None:
        contract_id = _seed()
        resp = authenticated_client.get(f"{LIST_URL}?contract_id={contract_id}&slim=true")

        assert resp.status_code == 200
        assert resp.content.decode() == _ninja_slow_path_content(rendered_payload["payload"])
        assert "单次校验案件" in resp.content.decode()  # 中文不转义（站点渲染器口径）

    def test_total_header_still_prefixes_body_unchanged(
        self, authenticated_client: Any, rendered_payload: dict[str, Any]
    ) -> None:
        """with_total 走响应头；直出不能把体或头的任一边弄丢。"""
        contract_id = _seed()
        resp = authenticated_client.get(f"{LIST_URL}?contract_id={contract_id}&with_total=true")

        assert resp.status_code == 200
        assert resp.headers["X-Total-Count"] == str(CASE_COUNT)
        assert len(resp.json()) == CASE_COUNT
        assert resp.content.decode() == _ninja_slow_path_content(rendered_payload["payload"])
