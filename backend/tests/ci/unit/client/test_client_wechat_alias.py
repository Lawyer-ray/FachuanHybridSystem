"""Client.wechat_alias 字段契约测试（法院短信 → 客户个人微信本机投递）。

该字段是本机投递时定位客户微信会话的唯一依据，取值语义按仓库既有 CharField 约定：
空值用 ``default=""`` + ``blank=True``，**不用 ``null=True``**（否则同一「未填」有两种
落库形态，按会话名查客户时会漏查）。
"""

from __future__ import annotations

import pytest
from django.db.models import CharField

from apps.client.models import Client


def _wechat_alias_field() -> CharField:
    field = Client._meta.get_field("wechat_alias")
    assert isinstance(field, CharField)
    return field


class TestWechatAliasFieldDefinition:
    """字段定义必须与实现契约一致（长度 100、可空、默认空串）。"""

    def test_field_options(self) -> None:
        field = _wechat_alias_field()
        assert field.max_length == 100
        assert field.blank is True
        assert field.null is False
        assert field.default == ""


@pytest.mark.django_db
class TestWechatAliasPersistence:
    """落库行为：默认空串；填写后原样读回（同时验证迁移已建成该列）。"""

    def test_defaults_to_empty_string(self) -> None:
        client = Client.objects.create(name="未填微信的客户", client_type="natural")
        client.refresh_from_db()
        assert client.wechat_alias == ""

    def test_session_name_round_trips(self) -> None:
        client = Client.objects.create(name="张三", client_type="natural", wechat_alias="张三-当事人")
        client.refresh_from_db()
        assert client.wechat_alias == "张三-当事人"


class TestWechatAliasSchemas:
    """API 输入输出 Schema 必须暴露 wechat_alias（创建 / 更新 / 响应）。"""

    def test_client_in_accepts_wechat_alias(self) -> None:
        from apps.client.schemas import ClientIn

        payload = ClientIn(name="张三", client_type="natural", wechat_alias="张三-当事人")
        assert payload.wechat_alias == "张三-当事人"

    def test_client_in_defaults_to_empty_string(self) -> None:
        from apps.client.schemas import ClientIn

        payload = ClientIn(name="张三", client_type="natural")
        assert payload.wechat_alias == ""

    def test_client_update_in_accepts_wechat_alias(self) -> None:
        from apps.client.schemas import ClientUpdateIn

        payload = ClientUpdateIn(wechat_alias="张三-当事人")
        assert payload.wechat_alias == "张三-当事人"

    def test_client_update_in_omitted_is_unset(self) -> None:
        from apps.client.schemas import ClientUpdateIn

        payload = ClientUpdateIn(name="张三")
        assert payload.wechat_alias is None
        assert "wechat_alias" not in payload.model_dump(exclude_unset=True)

    @pytest.mark.django_db
    def test_client_out_dumps_wechat_alias(self) -> None:
        from apps.client.schemas import ClientOut

        client = Client.objects.create(name="张三", client_type="natural", wechat_alias="张三-当事人")
        data = ClientOut.from_orm(client).model_dump()
        assert data["wechat_alias"] == "张三-当事人"

    @pytest.mark.django_db
    def test_client_out_wechat_alias_defaults_to_empty_string(self) -> None:
        from apps.client.schemas import ClientOut

        client = Client.objects.create(name="未填微信的客户", client_type="natural")
        data = ClientOut.from_orm(client).model_dump()
        assert data["wechat_alias"] == ""


def test_update_whitelist_includes_wechat_alias() -> None:
    from apps.client.services.client_mutation_service import ClientMutationService

    assert "wechat_alias" in ClientMutationService._UPDATABLE_FIELDS


@pytest.mark.django_db
class TestWechatAliasSearch:
    """检索链路：ClientQueryBuilder 的 search / keyword 过滤都能被 wechat_alias 命中。"""

    def test_build_queryset_search_hits_wechat_alias(self) -> None:
        from apps.client.services.client_query_builder import ClientQueryBuilder

        client = Client.objects.create(name="张三", client_type="natural", wechat_alias="张三-当事人会话")
        hits = ClientQueryBuilder().build_queryset(search="当事人会话")
        assert client.pk in list(hits.values_list("pk", flat=True))

    def test_build_party_base_queryset_keyword_hits_wechat_alias(self) -> None:
        from apps.client.services.client_query_builder import ClientQueryBuilder

        client = Client.objects.create(name="李四", client_type="natural", wechat_alias="李四-微信备注")
        hits = ClientQueryBuilder().build_party_base_queryset(keyword="微信备注")
        assert client.pk in list(hits.values_list("pk", flat=True))

    def test_apply_party_filters_keyword_hits_wechat_alias(self) -> None:
        from apps.client.services.client_query_builder import ClientQueryBuilder

        client = Client.objects.create(name="王五", client_type="natural", wechat_alias="王五-微信备注")
        builder = ClientQueryBuilder()
        hits = builder.apply_party_filters(builder.build_party_queryset(), keyword="王五-微信")
        assert client.pk in list(hits.values_list("pk", flat=True))
