"""``GET /api/v1/contracts/contracts`` 单次序列化门禁：直出字节 = Ninja 二次校验路径的字节。

背景：``ContractListPageOut`` 虽是单一类，但端点返回的是 dict（不是该 BaseModel 实例），
Ninja 的快路径（``ninja/operation.py:426-447``）仍走不到，会对 ``items`` 里每行已序列化的
dict 再做一遍 ``model_validate(ResponseObject(result)) + model_dump()``。现在端点自己渲染
HttpResponse 直出（``contract_api._render_json``），Ninja 对 HttpResponse 原样放行
（``operation.py:384``），``response=ContractListPageOut`` 声明不变（OpenAPI 形状不变）。

红线：响应逐字节不变——包括 ``exclude_unset=True`` 一个键都剔不掉的口径（slim 时
``finalized_materials`` 仍是 ``[]``）、Decimal/datetime 经 ``default=str`` 的文本形式、
科目计数与 facets 计数。所以本文件把端点渲染前的同一份 payload 喂回 Ninja 慢路径逐字节对比。

反向验证（确认门禁是真门禁）：把 ``contract_api._render_json`` 换成
``json.dumps(payload)``（默认 ensure_ascii=True + 带空格分隔符），下面两个用例立即变红。
"""

from __future__ import annotations

from typing import Any

import pytest
from django.http import HttpRequest
from ninja.operation import ResponseObject

from apps.client.models import ClientIdentityDoc
from apps.contracts.api import contract_api
from apps.contracts.models import ContractParty, FinalizedMaterial
from apps.testing.factories import ClientFactory, ClientIdentityDocFactory, ContractFactory

LIST_URL = "/api/v1/contracts/contracts"
CONTRACT_COUNT = 2


def _seed(count: int = CONTRACT_COUNT) -> None:
    """N 份合同，每份带当事人 + 证件 + 一份归档材料（全量响应的重负载现场）。"""
    for i in range(count):
        contract = ContractFactory(name=f"单次校验合同-{i}")
        client = ClientFactory(name=f"单次校验合同当事人-{i}")
        ContractParty.objects.create(contract=contract, client=client, role="委托方")
        ClientIdentityDocFactory(client=client, doc_type=ClientIdentityDoc.ID_CARD)
        FinalizedMaterial.objects.create(
            contract=contract,
            file_path=f"contracts/single-validation/{i}.pdf",
            original_filename=f"{i}.pdf",
        )


def _ninja_slow_path_content(payload: Any) -> str:
    """复刻 ``ninja/operation.py:452-464`` 的慢路径，返回它渲染出的 JSON 文本。"""
    from apiSystem.api import UTF8JSONRenderer

    operation = contract_api.list_contracts._ninja_operation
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
    real_render = contract_api._render_json

    def _spy_render(request: HttpRequest, payload: Any) -> str:
        captured["payload"] = payload
        return real_render(request, payload)

    monkeypatch.setattr(contract_api, "_render_json", _spy_render)
    return captured


@pytest.mark.django_db
class TestContractsListSingleValidation:
    def test_full_response_bytes_match_ninja_revalidation_path(
        self, authenticated_client: Any, rendered_payload: dict[str, Any]
    ) -> None:
        _seed()
        resp = authenticated_client.get(f"{LIST_URL}?page=1&page_size=50")

        assert resp.status_code == 200
        assert resp.headers["Content-Type"] == "application/json; charset=utf-8"
        assert resp.content.decode() == _ninja_slow_path_content(rendered_payload["payload"])

    def test_slim_response_bytes_match_ninja_revalidation_path(
        self, authenticated_client: Any, rendered_payload: dict[str, Any]
    ) -> None:
        _seed()
        resp = authenticated_client.get(f"{LIST_URL}?page=1&page_size=50&slim=true")

        assert resp.status_code == 200
        assert resp.content.decode() == _ninja_slow_path_content(rendered_payload["payload"])
        assert "单次校验合同" in resp.content.decode()  # 中文不转义（站点渲染器口径）
