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
