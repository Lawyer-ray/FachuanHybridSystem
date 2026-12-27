"""B-INJ-23：绑定文件夹浏览拒网络路径（`smb://` / UNC / `//host/share`）。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from apps.core.exceptions import ValidationException

_NETWORK_PATHS = [
    "smb://server/share",
    "\\\\server\\share",
    "//server/share",
]


class TestNetworkPathRejectedInBrowseRoots:
    @pytest.mark.parametrize("raw", _NETWORK_PATHS)
    def test_case_folder_browse_rejects_network_root(self, raw: str):
        """落库的绑定路径是网络路径时，浏览入口直接拒（不把 /host/share 当本地目录）。"""
        from apps.cases.services.material.case_folder_browse_service import CaseFolderBrowseService

        svc = CaseFolderBrowseService()
        fake_binding = SimpleNamespace(
            resolved_folder_path=raw,
            folder_path=raw,
            folder_path_display=raw,
            storage_type="local",
        )
        with (
            patch("apps.cases.services.material.case_folder_browse_service.CaseFolderBinding") as mock_model,
            pytest.raises(ValidationException) as excinfo,
        ):
            mock_model.objects.filter.return_value.first.return_value = fake_binding
            svc._local_root(owner_id=1)
        assert getattr(excinfo.value, "code", "") == "FOLDER_NETWORK_PATH_UNSUPPORTED"

    @pytest.mark.parametrize("raw", _NETWORK_PATHS)
    def test_contract_folder_browse_rejects_network_root(self, raw: str):
        from apps.contracts.services.contract.integrations.folder_browse_service import ContractFolderBrowseService

        svc = ContractFolderBrowseService()
        fake_binding = SimpleNamespace(folder_path=raw, storage_type="local")
        with (
            patch(
                "apps.contracts.services.contract.integrations.folder_browse_service.ContractFolderBinding"
            ) as mock_model,
            pytest.raises(ValidationException) as excinfo,
        ):
            mock_model.objects.filter.return_value.first.return_value = fake_binding
            svc._local_root(owner_id=1)
        assert getattr(excinfo.value, "code", "") == "FOLDER_NETWORK_PATH_UNSUPPORTED"

    def test_regular_absolute_path_still_allowed(self, tmp_path):
        from apps.cases.services.material.case_folder_browse_service import CaseFolderBrowseService

        svc = CaseFolderBrowseService()
        fake_binding = SimpleNamespace(
            resolved_folder_path=str(tmp_path),
            folder_path=str(tmp_path),
            storage_type="local",
        )
        with patch("apps.cases.services.material.case_folder_browse_service.CaseFolderBinding") as mock_model:
            mock_model.objects.filter.return_value.first.return_value = fake_binding
            assert svc._local_root(owner_id=1) == tmp_path.resolve()
