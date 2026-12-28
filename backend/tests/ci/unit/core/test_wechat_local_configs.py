"""微信（本机）投递的配置面：分类枚举、种子配置、读取封装、迁移 choices。

契约：``docs/analysis/wechat-delivery/13-impl-contract.md`` §1 / §2 / §7（lane A）。

为什么值得钉死这几条：

- 分类字符串 ``wechat_local`` 是三方共用的一份暗号——``SystemConfig.Category``（admin
  分组与编辑页下拉）、``ChatPlatform``（provider 报平台）、provider / worker 读配置时
  用的字面量。任一处改字都会表现为「admin 里看不到这组配置」或「配置读了半天全是空」，
  而代码看起来完全正确。
- 配置的默认值只写在 description 里（``value`` 留空），运维靠这段中文判断该填什么。
  改了数字却忘了改描述，admin 页面就会长期挂着错的建议值，这里用「描述必须包含该默认值」
  把两者焊在一起。
- 迁移 0044 的 choices 必须与模型逐项一致，且 onlyoffice 必须还在：0038 曾因整份重抄
  choices 抹掉 onlyoffice，3 条活配置因此在 admin 列表页隐形、编辑页下拉里也没有当前值
  （见 ``0042_restore_onlyoffice_category_and_purge_tts_configs`` 的模块注释）。
"""

from __future__ import annotations

import importlib
from typing import Any

import pytest
from django.db import migrations

from apps.core.admin._system_config_data import get_default_configs
from apps.core.config.utils import get_wechat_local_category_configs
from apps.core.models import SystemConfig
from apps.core.models.enums import ChatPlatform

pytestmark = pytest.mark.django_db

#: 读取封装、provider、worker 三处共用的分类字面量（契约 §2）
CATEGORY = "wechat_local"

#: 契约 §2 的 8 条配置键 + 修复轮新增的 2 条「忙/锁重试」参数
EXPECTED_KEYS = {
    "WECHAT_LOCAL_ENABLED",
    "WECHAT_LOCAL_HELPER_PATH",
    "WECHAT_LOCAL_DEFAULT_CHAT",
    "WECHAT_LOCAL_ALLOW_SWITCH_CHAT",
    "WECHAT_LOCAL_IDLE_WAIT_SECONDS",
    "WECHAT_LOCAL_SEND_TIMEOUT_SECONDS",
    "WECHAT_LOCAL_MIN_INTERVAL_SECONDS",
    "WECHAT_LOCAL_DRY_RUN",
    # 修复轮（review P0 并发-3）：一次短信扇出会并发投递多条，抢不到 helper 锁时要有限重试，
    # 否则抢不到的那几条直接 SKIPPED 且永不重投 = 丢件。
    "WECHAT_LOCAL_BUSY_RETRY_TIMES",
    "WECHAT_LOCAL_BUSY_RETRY_DELAY_SECONDS",
}

#: 每条描述里必须出现的「建议默认值」片段（契约 §2 默认值那一列）
EXPECTED_DEFAULT_HINTS = {
    "WECHAT_LOCAL_ENABLED": "默认 false",
    "WECHAT_LOCAL_HELPER_PATH": "默认 /usr/local/bin/wechatsend",
    "WECHAT_LOCAL_DEFAULT_CHAT": "默认「文件传输助手」",
    "WECHAT_LOCAL_ALLOW_SWITCH_CHAT": "默认 false",
    "WECHAT_LOCAL_IDLE_WAIT_SECONDS": "默认 2",
    "WECHAT_LOCAL_SEND_TIMEOUT_SECONDS": "默认 180",
    "WECHAT_LOCAL_MIN_INTERVAL_SECONDS": "默认 3",
    "WECHAT_LOCAL_DRY_RUN": "默认 false",
}

#: 模块名以数字开头，只能走 importlib（`from ... import` 语法不接受）
MIGRATION = importlib.import_module("apps.core.migrations.0044_add_wechat_local_category")


def _seeded_items() -> list[dict[str, Any]]:
    """默认配置里属于微信（本机）分类的种子项。"""
    return [item for item in get_default_configs() if item["category"] == CATEGORY]


def _migration_category_choices() -> list[Any]:
    """迁移 0044 里 SystemConfig.category 的 choices（迁移内的字段定义）。"""
    alter_field = next(
        operation
        for operation in MIGRATION.Migration.operations
        if isinstance(operation, migrations.AlterField) and operation.name == "category"
    )
    return list(alter_field.field.choices or [])


class TestCategoryEnum:
    def test_system_config_category_value_and_label(self) -> None:
        """admin 分组与编辑页下拉都按枚举渲染；值必须就是 provider 读配置用的字符串。"""
        assert SystemConfig.Category.WECHAT_LOCAL.value == CATEGORY
        assert dict(SystemConfig.Category.choices)[CATEGORY] == "微信（本机）配置"

    def test_chat_platform_value_and_label(self) -> None:
        """群聊 provider 的 platform 枚举，值同样必须是 ``wechat_local``。"""
        assert ChatPlatform.WECHAT_LOCAL.value == CATEGORY
        assert dict(ChatPlatform.choices)[CATEGORY] == "微信（本机）"


class TestSeedConfigs:
    def test_all_contract_keys_are_seeded(self) -> None:
        """少一条 key，投递链路上某个配置就只能靠代码硬编码兜底，admin 里改不了。"""
        seeded_keys = {item["key"] for item in _seeded_items()}
        assert seeded_keys == EXPECTED_KEYS

    def test_all_items_are_in_wechat_local_category(self) -> None:
        assert {item["category"] for item in _seeded_items()} == {CATEGORY}

    def test_no_item_is_secret(self) -> None:
        """这些配置没有凭证（路径、会话名、秒数、开关），标成 secret 只会让 admin 掩码掉可读值。"""
        assert [item["key"] for item in _seeded_items() if item["is_secret"]] == []

    def test_wechat_local_enabled_defaults_to_false(self) -> None:
        """个人电脑版微信推送开关在种子配置中必须显式默认关闭（false）。"""
        enabled_item = next(item for item in _seeded_items() if item["key"] == "WECHAT_LOCAL_ENABLED")
        assert enabled_item.get("value") == "false"

    @pytest.mark.parametrize(("key", "hint"), sorted(EXPECTED_DEFAULT_HINTS.items()))
    def test_description_states_the_default_value(self, key: str, hint: str) -> None:
        """默认值只写在描述里（``value`` 留空），描述与契约默认值必须一致。"""
        description = next(item["description"] for item in _seeded_items() if item["key"] == key)
        assert hint in description


class TestReadBack:
    """``get_wechat_local_category_configs()`` 必须按分类读回全部配置（走真实 ORM 口径）。"""

    def _store(self, key: str, value: str, category: str = CATEGORY) -> None:
        SystemConfig.objects.update_or_create(
            key=key,
            defaults={"value": value, "category": category, "description": "", "is_secret": False},
        )

    def test_reads_back_by_category(self) -> None:
        for index, key in enumerate(sorted(EXPECTED_KEYS)):
            self._store(key, f"v{index}")
        self._store("WECHAT_LOCAL_OTHER_CATEGORY", "nope", category=SystemConfig.Category.GENERAL)

        # 断言常量从常量本身推出来，避免手抄一份期望值掩盖分类拼错
        expected = {key: f"v{index}" for index, key in enumerate(sorted(EXPECTED_KEYS))}
        assert get_wechat_local_category_configs() == expected

    def test_returns_empty_dict_when_nothing_stored(self) -> None:
        """库里还没「初始化默认配置」时是空字典，不是异常——provider 据此判「未配置」。"""
        assert get_wechat_local_category_configs() == {}


class TestMigrationChoices:
    """迁移 0044 与模型枚举不许分叉（分叉后 admin 下拉与库内取值就不一致）。"""

    def test_choices_match_model(self) -> None:
        assert [tuple(choice) for choice in _migration_category_choices()] == [
            tuple(choice) for choice in SystemConfig.Category.choices
        ]

    def test_onlyoffice_category_survives(self) -> None:
        """0038 的教训：整份重抄 choices 会把别人的分类抹掉。"""
        assert dict(_migration_category_choices())["onlyoffice"] == "OnlyOffice 编辑器配置"
