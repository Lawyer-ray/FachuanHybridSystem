"""系统配置元数据、全量列表与运维端点（init-defaults / clear-cache）单测。"""

from __future__ import annotations

from typing import Any

import pytest
from django.core.cache import cache

from apps.core.config.metadata import describe_config_item_meta, sort_category_keys
from apps.core.models.system_config import SystemConfig
from apps.core.security.secret_codec import SecretCodec

CONFIG_PREFIX = "/config/system-configs"


def _create_user(*, is_admin: bool) -> Any:
    from apps.organization.models import LawFirm, Lawyer

    firm = LawFirm.objects.create(name=f"配置元数据测试所-{Lawyer.objects.count()}")
    return Lawyer.objects.create(
        username=f"cfg_meta_{Lawyer.objects.count()}",
        is_admin=is_admin,
        is_superuser=is_admin,
        law_firm=firm,
    )


@pytest.fixture
def api_client() -> Any:
    from ninja.testing import TestClient

    from apiSystem.api import api_v1

    return TestClient(api_v1)


class TestConfigMetadata:
    def test_enum_and_non_standard_fallback(self) -> None:
        meta = describe_config_item_meta("OCR_PROVIDER", "custom_legacy", is_secret=False, db_description="旧说明")
        assert meta.value_kind == "enum"
        assert meta.description_locked is True
        values = [val for val, _label in meta.options]
        assert "paddleocr_api" in values
        assert "custom_legacy" in values

    def test_boolean_and_number_and_url_and_template(self) -> None:
        bool_meta = describe_config_item_meta("OCR_JUDGE_ENABLED", "0", is_secret=False)
        assert bool_meta.value_kind == "boolean"
        assert bool_meta.boolean_values == ("1", "0")

        num_meta = describe_config_item_meta("EMAIL_PORT", "465", is_secret=False)
        assert num_meta.value_kind == "number"

        url_meta = describe_config_item_meta("ONLYOFFICE_DOCSERVER_URL", "http://127.0.0.1:9980", is_secret=False)
        assert url_meta.value_kind == "url"

        tpl_meta = describe_config_item_meta("FILENAME_TEMPLATE_COURT_DOC", "{title}", is_secret=False)
        assert tpl_meta.value_kind == "template"

    def test_multi_key_secret_masks_segments_without_plaintext(self) -> None:
        encrypted = SecretCodec().encrypt("sk-alpha-1234567890\nsk-beta-9876543210")
        meta = describe_config_item_meta("YUANDIAN_API_KEYS", encrypted, is_secret=True)
        assert meta.value_kind == "multi_key"
        assert meta.is_multi_key is True
        assert meta.segment_count == 2
        assert meta.masked_display == "已配置 2 个值"
        assert len(meta.masked_segments) == 2
        assert "sk-alpha-1234567890" not in " ".join(meta.masked_segments)
        assert "sk-beta-9876543210" not in " ".join(meta.masked_segments)

    def test_sort_category_keys_preserves_enum_order_and_appends_unknown(self) -> None:
        ordered = sort_category_keys(["zebra_custom", "general", "feishu", "alpha_custom", "ocr"])
        assert ordered == ["feishu", "ocr", "general", "alpha_custom", "zebra_custom"]


@pytest.mark.django_db
class TestSystemConfigAdminEndpoints:
    def test_include_inactive_returns_disabled_items_and_categories(self, api_client: Any) -> None:
        admin_user = _create_user(is_admin=True)
        SystemConfig.objects.create(key="META_ACTIVE", value="1", category="general", is_active=True)
        SystemConfig.objects.create(key="META_INACTIVE", value="0", category="general", is_active=False)

        active_only = api_client.get(CONFIG_PREFIX, user=admin_user).json()
        active_keys = {item["key"] for g in active_only["groups"] for item in g["items"]}
        assert "META_ACTIVE" in active_keys
        assert "META_INACTIVE" not in active_keys

        with_inactive = api_client.get(f"{CONFIG_PREFIX}?include_inactive=true", user=admin_user).json()
        all_keys = {item["key"] for g in with_inactive["groups"] for item in g["items"]}
        assert "META_ACTIVE" in all_keys
        assert "META_INACTIVE" in all_keys
        assert len(with_inactive["categories"]) >= 10
        general_group = next(g for g in with_inactive["groups"] if g["category"] == "general")
        assert general_group["label"] == "通用配置"

    def test_init_defaults_and_clear_cache_admin_only(self, api_client: Any) -> None:
        normal_user = _create_user(is_admin=False)
        admin_user = _create_user(is_admin=True)

        assert api_client.post(f"{CONFIG_PREFIX}/init-defaults", user=normal_user).status_code == 403
        assert api_client.post(f"{CONFIG_PREFIX}/clear-cache", user=normal_user).status_code == 403

        init_res = api_client.post(f"{CONFIG_PREFIX}/init-defaults", user=admin_user)
        assert init_res.status_code == 200
        init_body = init_res.json()
        assert init_body["success"] is True
        assert init_body["created_count"] >= 1
        assert not SystemConfig.objects.filter(category__in=("ai", "document_parsing")).exists()

        # 再跑一次应幂等
        init_again = api_client.post(f"{CONFIG_PREFIX}/init-defaults", user=admin_user).json()
        assert init_again["created_count"] == 0

        cache.set("system_config:all", "cached", timeout=60)
        cache.set("system_config:OCR_PROVIDER", "auto", timeout=60)
        clear_res = api_client.post(f"{CONFIG_PREFIX}/clear-cache", user=admin_user)
        assert clear_res.status_code == 200
        assert clear_res.json()["success"] is True
        assert cache.get("system_config:all") is None
        assert cache.get("system_config:OCR_PROVIDER") is None

    def test_patch_empty_string_clears_secret_cleanly(self, api_client: Any) -> None:
        admin_user = _create_user(is_admin=True)
        SystemConfig.objects.create(
            key="META_CLEAR_SECRET",
            value=SecretCodec().encrypt("old-secret-value"),
            category="general",
            is_secret=True,
            is_active=True,
        )

        res = api_client.patch(
            f"{CONFIG_PREFIX}/META_CLEAR_SECRET",
            json={"value": ""},
            user=admin_user,
        )
        assert res.status_code == 200
        body = res.json()
        assert body["has_value"] is False
        assert body["value"] == "******"
        assert SystemConfig.objects.get(key="META_CLEAR_SECRET").value == ""
