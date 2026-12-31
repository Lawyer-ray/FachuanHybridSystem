"""PROJECT_FOLDER_ROOTS 配置解析 + 浏览默认起点/根顺序（不依赖 DB 的纯单测）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from apps.core.filesystem.browse_policy import FolderBrowsePolicy
from apps.core.filesystem.project_folder_roots import (
    ADVISOR,
    LITIGATION,
    SPECIAL,
    ProjectFolderRootConfig,
    case_type_display_name,
    configured_root_paths,
    parse_project_folder_roots,
    resolve_folder_location,
)


def _config(
    litigation: Path | None, advisor: Path | None = None, special: Path | None = None
) -> ProjectFolderRootConfig:
    return ProjectFolderRootConfig(litigation=litigation, advisor=advisor, special=special)


# ── 配置解析 ───────────────────────────────────────────────────────────────


class TestParseProjectFolderRoots:
    def test_empty_text_is_unconfigured(self) -> None:
        config = parse_project_folder_roots("")
        assert config.is_empty() is True
        assert configured_root_paths(config) == []

    def test_valid_json_parses_all_three_roots(self, tmp_path: Path) -> None:
        raw = json.dumps(
            {
                "litigation": str(tmp_path / "200-诉讼"),
                "advisor": str(tmp_path / "300-常法"),
                "special": str(tmp_path / "400-非诉"),
            }
        )
        config = parse_project_folder_roots(raw)
        assert config.litigation == tmp_path / "200-诉讼"
        assert config.advisor == tmp_path / "300-常法"
        assert config.special == tmp_path / "400-非诉"

    def test_empty_string_values_are_unconfigured(self, tmp_path: Path) -> None:
        raw = json.dumps({"litigation": "", "advisor": str(tmp_path / "300-常法"), "special": "  "})
        config = parse_project_folder_roots(raw)
        assert config.litigation is None
        assert config.advisor == tmp_path / "300-常法"
        assert config.special is None

    @pytest.mark.parametrize("raw", ["not json", "[]", '"str"', "123", "null"])
    def test_invalid_json_or_shape_is_unconfigured(self, raw: str) -> None:
        assert parse_project_folder_roots(raw).is_empty() is True

    def test_relative_path_ignored(self) -> None:
        config = parse_project_folder_roots(json.dumps({"litigation": "relative/dir"}))
        assert config.litigation is None

    def test_configured_root_paths_order_and_dedupe(self, tmp_path: Path) -> None:
        shared = tmp_path / "shared"
        config = _config(shared, shared, tmp_path / "400-非诉")
        assert configured_root_paths(config) == [shared, tmp_path / "400-非诉"]


# ── case_type → 根/子目录映射 ───────────────────────────────────────────────


class TestResolveFolderLocation:
    @pytest.fixture
    def config(self, tmp_path: Path) -> ProjectFolderRootConfig:
        return _config(tmp_path / "200-诉讼", tmp_path / "300-常法", tmp_path / "400-非诉")

    @pytest.mark.parametrize(
        ("case_type", "kind", "subdir"),
        [
            ("civil", LITIGATION, "1-民商事"),
            ("intl", LITIGATION, "1-民商事"),
            ("criminal", LITIGATION, "4-刑事"),
            ("administrative", LITIGATION, "6-行政"),
            ("tax", LITIGATION, "6-行政"),
            ("labor", LITIGATION, "5-劳动仲裁"),
            ("advisor", ADVISOR, ""),
            ("special", SPECIAL, ""),
        ],
    )
    def test_known_case_types(self, config: ProjectFolderRootConfig, case_type: str, kind: str, subdir: str) -> None:
        location = resolve_folder_location(case_type, config)
        assert location is not None
        assert location.kind == kind
        assert location.subdir == subdir
        assert location.root == config.root_for(kind)
        expected_parent = location.root / subdir if subdir else location.root
        assert location.parent == expected_parent

    def test_unknown_case_type_falls_back_to_litigation_root(self, config: ProjectFolderRootConfig) -> None:
        location = resolve_folder_location("something-else", config)
        assert location is not None
        assert location.kind == LITIGATION
        assert location.root == config.litigation
        assert location.subdir == ""

    def test_empty_case_type_falls_back_to_litigation_root(self, config: ProjectFolderRootConfig) -> None:
        location = resolve_folder_location("", config)
        assert location is not None
        assert location.root == config.litigation

    def test_unknown_case_type_without_litigation_root_returns_none(self, tmp_path: Path) -> None:
        config = _config(None, tmp_path / "300-常法", tmp_path / "400-非诉")
        assert resolve_folder_location("something-else", config) is None

    def test_known_type_with_missing_root_returns_none(self, tmp_path: Path) -> None:
        config = _config(tmp_path / "200-诉讼", None, None)
        assert resolve_folder_location("advisor", config) is None
        assert resolve_folder_location("special", config) is None

    def test_advisor_and_special_map_to_their_own_roots(self, config: ProjectFolderRootConfig) -> None:
        advisor = resolve_folder_location("advisor", config)
        special = resolve_folder_location("special", config)
        assert advisor is not None and advisor.parent == config.advisor
        assert special is not None and special.parent == config.special
        assert "300" in str(advisor.parent) and "400" in str(special.parent)


class TestCaseTypeDisplayName:
    @pytest.mark.parametrize(
        ("case_type", "expected"),
        [
            ("civil", "民商事"),
            ("intl", "商事仲裁"),
            ("criminal", "刑事"),
            ("administrative", "行政"),
            ("tax", "行政"),
            ("labor", "劳动仲裁"),
            ("special", "专项服务"),
            ("advisor", "常法顾问"),
        ],
    )
    def test_display_names(self, case_type: str, expected: str) -> None:
        assert case_type_display_name(case_type) == expected

    def test_unknown_type_keeps_raw_value(self) -> None:
        assert case_type_display_name("weird") == "weird"
        assert case_type_display_name("") == ""


# ── 浏览根顺序 / 默认起点 ───────────────────────────────────────────────────


class TestBrowseRootsWithProjectRoots:
    def _policy(self) -> FolderBrowsePolicy:
        return FolderBrowsePolicy(roots_setting_name="FOLDER_BROWSE_ROOTS")

    def test_configured_roots_come_before_downloads(self, tmp_path: Path, settings: Any) -> None:
        allowed = tmp_path / "allowed"
        allowed.mkdir()
        litigation = allowed / "200-诉讼"
        advisor = allowed / "300-常法"
        special = allowed / "400-非诉"
        for root in (litigation, advisor, special):
            root.mkdir()
        downloads = allowed / "Downloads"
        downloads.mkdir()
        settings.FOLDER_BROWSE_ROOTS = [str(allowed)]

        policy = self._policy()
        config = _config(litigation, advisor, special)
        with (
            patch("apps.core.filesystem.browse_policy.load_project_folder_roots", return_value=config),
            patch.object(policy, "_get_user_downloads_path", return_value=downloads),
        ):
            roots = policy.get_browse_roots()

        assert roots[:3] == [litigation.resolve(), advisor.resolve(), special.resolve()]
        assert downloads.resolve() in roots
        assert roots.index(downloads.resolve()) > roots.index(litigation.resolve())

    def test_configured_root_outside_allowed_roots_is_ignored(self, tmp_path: Path, settings: Any) -> None:
        allowed = tmp_path / "allowed"
        allowed.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        settings.FOLDER_BROWSE_ROOTS = [str(allowed)]

        policy = self._policy()
        with patch("apps.core.filesystem.browse_policy.load_project_folder_roots", return_value=_config(outside)):
            roots = policy.get_browse_roots()

        assert outside.resolve() not in roots

    def test_default_browse_path_prefers_configured_litigation(self, tmp_path: Path, settings: Any) -> None:
        allowed = tmp_path / "allowed"
        allowed.mkdir()
        litigation = allowed / "200-诉讼"
        advisor = allowed / "300-常法"
        litigation.mkdir()
        advisor.mkdir()
        downloads = allowed / "Downloads"
        downloads.mkdir()
        settings.FOLDER_BROWSE_ROOTS = [str(allowed)]

        policy = self._policy()
        config = _config(litigation, advisor, None)
        with (
            patch("apps.core.filesystem.browse_policy.load_project_folder_roots", return_value=config),
            patch.object(policy, "_get_user_downloads_path", return_value=downloads),
        ):
            default = policy.get_default_browse_path()

        assert default == litigation.resolve()

    def test_default_browse_path_falls_back_to_downloads_when_unconfigured(self, tmp_path: Path, settings: Any) -> None:
        allowed = tmp_path / "allowed"
        allowed.mkdir()
        downloads = allowed / "Downloads"
        downloads.mkdir()
        settings.FOLDER_BROWSE_ROOTS = [str(allowed)]

        policy = self._policy()
        with (
            patch("apps.core.filesystem.browse_policy.load_project_folder_roots", return_value=_config(None)),
            patch.object(policy, "_get_user_downloads_path", return_value=downloads),
        ):
            default = policy.get_default_browse_path()

        assert default == downloads

    def test_default_browse_path_falls_back_when_litigation_missing(self, tmp_path: Path, settings: Any) -> None:
        allowed = tmp_path / "allowed"
        allowed.mkdir()
        downloads = allowed / "Downloads"
        downloads.mkdir()
        settings.FOLDER_BROWSE_ROOTS = [str(allowed)]

        policy = self._policy()
        config = _config(allowed / "不存在的诉讼根")
        with (
            patch("apps.core.filesystem.browse_policy.load_project_folder_roots", return_value=config),
            patch.object(policy, "_get_user_downloads_path", return_value=downloads),
        ):
            default = policy.get_default_browse_path()

        assert default == downloads

    def test_base_folder_binding_service_delegates_default_browse_path(self, tmp_path: Path) -> None:
        from apps.core.filesystem.folder_binding_base import BaseFolderBindingService

        svc = BaseFolderBindingService()
        sentinel = tmp_path / "sentinel"
        with patch.object(svc.browse_policy, "get_default_browse_path", return_value=sentinel):
            assert svc.get_default_browse_path() == sentinel


# ── 默认系统配置项 ──────────────────────────────────────────────────────────


def test_default_configs_contains_project_folder_roots() -> None:
    from apps.core.admin._system_config_data import get_default_configs

    items = [item for item in get_default_configs() if item["key"] == "PROJECT_FOLDER_ROOTS"]
    assert len(items) == 1
    item = items[0]
    assert item["category"] == "general"
    assert item["value"] == ""
    assert item["is_secret"] is False
    assert len(item["description"]) <= 255
    assert "PROJECT_FOLDER_ROOTS" in item["description"] or "litigation" in item["description"]
