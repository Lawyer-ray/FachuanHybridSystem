"""ensure_binding_for_contract：按 PROJECT_FOLDER_ROOTS 映射落点、命名、去重与错误分支。

全部虚构数据（合同名 / 目录名均为测试用示例），真实 DB 写入只落测试库。
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from django.core.cache import cache

from apps.contracts.models import ContractFolderBinding
from apps.contracts.services.folder.folder_binding_service import FolderBindingService
from apps.core.exceptions import ValidationException
from apps.core.models import SystemConfig
from apps.testing.factories import ContractFactory

pytestmark = pytest.mark.django_db

_SERVICE = FolderBindingService()


def _set_roots(value: str) -> None:
    """写入 PROJECT_FOLDER_ROOTS 并清 SystemConfig 缓存（get_value 300s 缓存）。"""
    SystemConfig.objects.update_or_create(
        key="PROJECT_FOLDER_ROOTS",
        defaults={"value": value, "category": "general", "is_secret": False, "is_active": True},
    )
    cache.delete("system_config:PROJECT_FOLDER_ROOTS")


def _roots_json(tmp_path: Path) -> tuple[str, Path, Path, Path]:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    litigation = allowed / "200-诉讼"
    advisor = allowed / "300-常法"
    special = allowed / "400-非诉"
    for root in (litigation, advisor, special):
        root.mkdir()
    value = json.dumps({"litigation": str(litigation), "advisor": str(advisor), "special": str(special)})
    return value, litigation, advisor, special


@pytest.fixture(autouse=True)
def _clear_config_cache() -> Any:
    cache.delete("system_config:PROJECT_FOLDER_ROOTS")
    yield
    cache.delete("system_config:PROJECT_FOLDER_ROOTS")


class TestEnsureWithProjectRoots:
    def test_civil_lands_in_litigation_civil_subdir_with_dated_name(self, tmp_path: Path, settings: Any) -> None:
        value, litigation, _, _ = _roots_json(tmp_path)
        _set_roots(value)
        settings.FOLDER_BROWSE_ROOTS = [str(tmp_path / "allowed")]
        contract = ContractFactory(
            name="虚构合同甲",
            case_type="civil",
            specified_date=date(2026, 12, 31),
        )

        result = _SERVICE.ensure_binding_for_contract(contract_id=contract.id)

        expected = litigation / "1-民商事" / "2026.12.31-[民商事]虚构合同甲"
        assert Path(result.binding.folder_path) == expected
        assert expected.is_dir()
        assert result.created is True
        assert ContractFolderBinding.objects.filter(contract=contract, folder_path=str(expected)).exists()

    @pytest.mark.parametrize(
        ("case_type", "subdir", "display"),
        [
            ("intl", "1-民商事", "商事仲裁"),
            ("criminal", "4-刑事", "刑事"),
            ("administrative", "6-行政", "行政"),
            ("labor", "5-劳动仲裁", "劳动仲裁"),
        ],
    )
    def test_litigation_case_types_map_to_expected_subdir(
        self, tmp_path: Path, settings: Any, case_type: str, subdir: str, display: str
    ) -> None:
        value, litigation, _, _ = _roots_json(tmp_path)
        _set_roots(value)
        settings.FOLDER_BROWSE_ROOTS = [str(tmp_path / "allowed")]
        contract = ContractFactory(name="虚构合同乙", case_type=case_type, specified_date=date(2026, 12, 28))

        result = _SERVICE.ensure_binding_for_contract(contract_id=contract.id)

        expected = litigation / subdir / f"2026.12.28-[{display}]虚构合同乙"
        assert Path(result.binding.folder_path) == expected
        assert expected.is_dir()

    def test_advisor_and_special_land_directly_in_their_roots(self, tmp_path: Path, settings: Any) -> None:
        value, _, advisor, special = _roots_json(tmp_path)
        _set_roots(value)
        settings.FOLDER_BROWSE_ROOTS = [str(tmp_path / "allowed")]
        advisor_contract = ContractFactory(name="虚构常法合同", case_type="advisor", specified_date=date(2026, 12, 24))
        special_contract = ContractFactory(name="虚构非诉合同", case_type="special", specified_date=date(2026, 12, 25))

        advisor_result = _SERVICE.ensure_binding_for_contract(contract_id=advisor_contract.id)
        special_result = _SERVICE.ensure_binding_for_contract(contract_id=special_contract.id)

        assert Path(advisor_result.binding.folder_path) == advisor / "2026.12.24-[常法顾问]虚构常法合同"
        assert Path(special_result.binding.folder_path) == special / "2026.12.25-[专项服务]虚构非诉合同"
        assert (advisor / "2026.12.24-[常法顾问]虚构常法合同").is_dir()
        assert (special / "2026.12.25-[专项服务]虚构非诉合同").is_dir()

    def test_unknown_case_type_falls_back_to_litigation_root(self, tmp_path: Path, settings: Any) -> None:
        value, litigation, _, _ = _roots_json(tmp_path)
        _set_roots(value)
        settings.FOLDER_BROWSE_ROOTS = [str(tmp_path / "allowed")]
        contract = ContractFactory(name="虚构未知类型", case_type="legacy", specified_date=date(2026, 12, 26))

        result = _SERVICE.ensure_binding_for_contract(contract_id=contract.id)

        expected = litigation / "2026.12.26-[legacy]虚构未知类型"
        assert Path(result.binding.folder_path) == expected
        assert expected.is_dir()

    def test_unknown_case_type_without_litigation_root_errors(self, tmp_path: Path, settings: Any) -> None:
        allowed = tmp_path / "allowed"
        allowed.mkdir()
        _set_roots(json.dumps({"litigation": "", "advisor": str(allowed / "300-常法"), "special": ""}))
        settings.FOLDER_BROWSE_ROOTS = [str(allowed)]
        contract = ContractFactory(name="虚构未知类型二", case_type="legacy")

        with pytest.raises(ValidationException) as exc_info:
            _SERVICE.ensure_binding_for_contract(contract_id=contract.id)

        assert exc_info.value.code == "FOLDER_ENSURE_PROJECT_ROOT_NOT_CONFIGURED"


class TestEnsureFallbackWhenUnconfigured:
    def test_unconfigured_falls_back_to_old_behavior_with_notice(self, tmp_path: Path, settings: Any) -> None:
        _set_roots("")
        allowed = tmp_path / "allowed"
        allowed.mkdir()
        downloads = allowed / "Downloads"
        downloads.mkdir()
        settings.FOLDER_BROWSE_ROOTS = [str(allowed)]
        contract = ContractFactory(name="虚构回落合同", case_type="civil")
        service = FolderBindingService()
        from unittest.mock import patch

        with patch.object(service.browse_policy, "_get_user_downloads_path", return_value=downloads):
            result = service.ensure_binding_for_contract(contract_id=contract.id)

        expected = downloads.resolve() / "虚构回落合同"
        assert Path(result.binding.folder_path) == expected
        assert expected.is_dir()
        assert "PROJECT_FOLDER_ROOTS" in result.message
        assert "设置→系统配置" in result.message

    def test_missing_specific_root_for_known_type_falls_back_with_notice(self, tmp_path: Path, settings: Any) -> None:
        allowed = tmp_path / "allowed"
        allowed.mkdir()
        litigation = allowed / "200-诉讼"
        litigation.mkdir()
        _set_roots(json.dumps({"litigation": str(litigation), "advisor": "", "special": ""}))
        settings.FOLDER_BROWSE_ROOTS = [str(allowed)]
        contract = ContractFactory(name="虚构无常法根", case_type="advisor")
        service = FolderBindingService()
        from unittest.mock import patch

        with patch.object(service.browse_policy, "_get_user_downloads_path", return_value=None):
            result = service.ensure_binding_for_contract(contract_id=contract.id)

        assert Path(result.binding.folder_path) == litigation.resolve() / "虚构无常法根"
        assert "PROJECT_FOLDER_ROOTS" in result.message


class TestEnsureIdempotencyAndDedupe:
    def test_repeat_call_is_idempotent(self, tmp_path: Path, settings: Any) -> None:
        value, litigation, _, _ = _roots_json(tmp_path)
        _set_roots(value)
        settings.FOLDER_BROWSE_ROOTS = [str(tmp_path / "allowed")]
        contract = ContractFactory(name="虚构幂等合同", case_type="civil", specified_date=date(2026, 12, 31))

        first = _SERVICE.ensure_binding_for_contract(contract_id=contract.id)
        second = _SERVICE.ensure_binding_for_contract(contract_id=contract.id)

        assert first.created is True
        assert second.created is False
        assert second.binding.folder_path == first.binding.folder_path
        assert ContractFolderBinding.objects.filter(contract=contract).count() == 1
        children = list((litigation / "1-民商事").iterdir())
        assert len(children) == 1

    def test_same_name_existing_dir_gets_numeric_suffix(self, tmp_path: Path, settings: Any) -> None:
        value, litigation, _, _ = _roots_json(tmp_path)
        _set_roots(value)
        settings.FOLDER_BROWSE_ROOTS = [str(tmp_path / "allowed")]
        first = ContractFactory(name="虚构重名合同", case_type="civil", specified_date=date(2026, 12, 31))
        second = ContractFactory(name="虚构重名合同", case_type="civil", specified_date=date(2026, 12, 31))

        first_result = _SERVICE.ensure_binding_for_contract(contract_id=first.id)
        second_result = _SERVICE.ensure_binding_for_contract(contract_id=second.id)

        parent = litigation / "1-民商事"
        assert Path(first_result.binding.folder_path) == parent / "2026.12.31-[民商事]虚构重名合同"
        assert Path(second_result.binding.folder_path) == parent / "2026.12.31-[民商事]虚构重名合同-2"
        assert second_result.created is True
        assert first_result.binding.folder_path != second_result.binding.folder_path

    def test_name_is_sanitized_and_prefixed(self, tmp_path: Path, settings: Any) -> None:
        value, _, _, _ = _roots_json(tmp_path)
        _set_roots(value)
        settings.FOLDER_BROWSE_ROOTS = [str(tmp_path / "allowed")]
        contract = ContractFactory(name="虚构/非法:字符*合同", case_type="civil", specified_date=date(2026, 12, 31))

        result = _SERVICE.ensure_binding_for_contract(contract_id=contract.id)

        name = Path(result.binding.folder_path).name
        assert name == "2026.12.31-[民商事]虚构-非法-字符-合同"
        assert "/" not in name


class TestEnsureProjectRootErrors:
    def test_missing_configured_root_errors(self, tmp_path: Path, settings: Any) -> None:
        allowed = tmp_path / "allowed"
        allowed.mkdir()
        missing = allowed / "不存在的诉讼根"
        _set_roots(json.dumps({"litigation": str(missing), "advisor": "", "special": ""}))
        settings.FOLDER_BROWSE_ROOTS = [str(allowed)]
        contract = ContractFactory(name="虚构根不存在", case_type="civil")

        with pytest.raises(ValidationException) as exc_info:
            _SERVICE.ensure_binding_for_contract(contract_id=contract.id)

        assert exc_info.value.code == "FOLDER_ENSURE_PROJECT_ROOT_NOT_FOUND"

    def test_root_outside_allowed_browse_roots_errors(self, tmp_path: Path, settings: Any) -> None:
        allowed = tmp_path / "allowed"
        allowed.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        _set_roots(json.dumps({"litigation": str(outside), "advisor": "", "special": ""}))
        settings.FOLDER_BROWSE_ROOTS = [str(allowed)]
        contract = ContractFactory(name="虚构越界根", case_type="civil")

        with pytest.raises(ValidationException) as exc_info:
            _SERVICE.ensure_binding_for_contract(contract_id=contract.id)

        assert exc_info.value.code == "FOLDER_ENSURE_ROOT_FORBIDDEN"

    def test_unwritable_root_errors(self, tmp_path: Path, settings: Any) -> None:
        allowed = tmp_path / "allowed"
        allowed.mkdir()
        litigation = allowed / "200-诉讼"
        litigation.mkdir()
        _set_roots(json.dumps({"litigation": str(litigation), "advisor": "", "special": ""}))
        settings.FOLDER_BROWSE_ROOTS = [str(allowed)]
        contract = ContractFactory(name="虚构只读根", case_type="civil")

        from unittest.mock import patch

        with (
            patch("apps.contracts.services.folder.folder_binding_service.os.access", return_value=False),
            pytest.raises(ValidationException) as exc_info,
        ):
            _SERVICE.ensure_binding_for_contract(contract_id=contract.id)

        assert exc_info.value.code == "FOLDER_ENSURE_ROOT_NOT_WRITABLE"

    def test_existing_binding_branch_kept(self, tmp_path: Path, settings: Any) -> None:
        value, litigation, _, _ = _roots_json(tmp_path)
        _set_roots(value)
        settings.FOLDER_BROWSE_ROOTS = [str(tmp_path / "allowed")]
        contract = ContractFactory(name="虚构已绑定", case_type="civil", specified_date=date(2026, 12, 31))
        existing = tmp_path / "allowed" / "手绑目录"
        existing.mkdir()
        ContractFolderBinding.objects.create(contract=contract, folder_path=str(existing))

        result = _SERVICE.ensure_binding_for_contract(contract_id=contract.id)

        assert result.created is False
        assert result.binding.folder_path == str(existing)
        assert not (litigation / "1-民商事").exists()
