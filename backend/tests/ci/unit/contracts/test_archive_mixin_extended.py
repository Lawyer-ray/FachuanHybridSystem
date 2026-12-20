"""Extended tests for contracts.admin.mixins.archive_mixin — success/error paths."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest
from django.test import RequestFactory

from apps.contracts.admin.mixins.archive_mixin import ContractArchiveMixin
from apps.contracts.models import Contract, ContractAssignment
from apps.organization.models import Lawyer


class TestContractArchiveMixinSuccessPaths:
    """Test the success paths of archive mixin methods."""

    def _make_mixin(self):
        mixin = ContractArchiveMixin()
        mixin.has_view_permission = MagicMock(return_value=True)
        mixin.has_change_permission = MagicMock(return_value=True)
        mixin.admin_site = MagicMock()
        mixin.model = MagicMock()
        return mixin

    def test_generate_archive_docs_success(self) -> None:
        mixin = self._make_mixin()
        request = MagicMock()
        with patch("apps.contracts.admin.mixins.archive_mixin._get_contract_admin_service") as mock_svc:
            mock_contract = MagicMock()
            mock_contract.folder_binding.folder_path = "/some/path"
            mock_svc.return_value.query_service.get_contract_detail.return_value = mock_contract
            with patch("apps.contracts.models.folder_binding.ContractFolderBinding") as MockBinding:
                mock_contract.folder_binding = MagicMock()
                mock_contract.folder_binding.folder_path = "/some/path"
                with patch("apps.contracts.services.archive.ArchiveGenerationService") as mock_gen:
                    mock_gen.return_value.generate_archive_folder.return_value = {
                        "success": True,
                        "generated_docs": ["doc1.pdf"],
                        "archive_dir": "/archive",
                        "errors": [],
                    }
                    result = mixin.generate_archive_docs_view(request, 1)
                    data = json.loads(result.content)
                    assert data["success"] is True

    def test_generate_archive_docs_service_failure(self) -> None:
        mixin = self._make_mixin()
        request = MagicMock()
        with patch("apps.contracts.admin.mixins.archive_mixin._get_contract_admin_service") as mock_svc:
            mock_contract = MagicMock()
            mock_contract.folder_binding.folder_path = "/some/path"
            mock_svc.return_value.query_service.get_contract_detail.return_value = mock_contract
            with patch("apps.contracts.services.archive.ArchiveGenerationService") as mock_gen:
                mock_gen.return_value.generate_archive_folder.return_value = {
                    "success": False,
                    "error": "生成失败",
                }
                result = mixin.generate_archive_docs_view(request, 1)
                assert result.status_code == 500
                data = json.loads(result.content)
                assert data["success"] is False
                assert data["error"] == "生成失败"

    def test_generate_archive_docs_no_binding(self) -> None:
        mixin = self._make_mixin()
        request = MagicMock()
        with patch("apps.contracts.admin.mixins.archive_mixin._get_contract_admin_service") as mock_svc:
            mock_contract = MagicMock()
            mock_svc.return_value.query_service.get_contract_detail.return_value = mock_contract
            with patch("apps.contracts.models.folder_binding.ContractFolderBinding") as MockBinding:
                MockBinding.DoesNotExist = type("DoesNotExist", (Exception,), {})
                mock_contract.folder_binding = MagicMock()
                mock_contract.folder_binding.folder_path = None
                result = mixin.generate_archive_docs_view(request, 1)
                assert result.status_code == 400
                data = json.loads(result.content)
                assert data["success"] is False
                assert "绑定文件夹" in data["error"]

    def test_generate_single_archive_doc_success(self) -> None:
        mixin = self._make_mixin()
        request = MagicMock()
        request.method = "POST"
        with patch("apps.contracts.admin.mixins.archive_mixin._get_contract_admin_service") as mock_svc:
            mock_svc.return_value.query_service.get_contract_detail.return_value = MagicMock()
            with patch("apps.contracts.services.archive.ArchiveGenerationService") as mock_gen:
                mock_gen.return_value.generate_single_archive_document.return_value = {
                    "template_subtype": "cover",
                    "filename": "test.pdf",
                    "material_id": 1,
                }
                result = mixin.generate_single_archive_doc_view(request, 1, "code")
                data = json.loads(result.content)
                assert data["success"] is True

    def test_generate_single_archive_doc_error(self) -> None:
        mixin = self._make_mixin()
        request = MagicMock()
        request.method = "POST"
        with patch("apps.contracts.admin.mixins.archive_mixin._get_contract_admin_service") as mock_svc:
            mock_svc.return_value.query_service.get_contract_detail.return_value = MagicMock()
            with patch("apps.contracts.services.archive.ArchiveGenerationService") as mock_gen:
                mock_gen.return_value.generate_single_archive_document.return_value = {
                    "error": "生成失败",
                }
                result = mixin.generate_single_archive_doc_view(request, 1, "code")
                data = json.loads(result.content)
                assert data["success"] is False

    def test_detect_supervision_card_success(self) -> None:
        mixin = self._make_mixin()
        request = MagicMock()
        request.method = "POST"
        with patch("apps.contracts.admin.mixins.archive_mixin._get_contract_admin_service") as mock_svc:
            mock_svc.return_value.query_service.get_contract_detail.return_value = MagicMock()
            with patch("apps.contracts.services.archive.SupervisionCardExtractor") as mock_extractor:
                mock_extractor.return_value.detect_and_extract.return_value = {
                    "found": True,
                    "page_number": 3,
                    "material_id": 10,
                }
                result = mixin.detect_supervision_card_view(request, 1)
                data = json.loads(result.content)
                assert data["success"] is True
                assert data["found"] is True

    def test_toggle_compact_archive_success(self) -> None:
        mixin = self._make_mixin()
        request = MagicMock()
        request.method = "POST"
        with patch("apps.contracts.admin.mixins.archive_mixin._get_contract_admin_service") as mock_svc:
            mock_contract = MagicMock()
            mock_contract.compact_archive = False
            mock_svc.return_value.query_service.get_contract_detail.return_value = mock_contract
            result = mixin.toggle_compact_archive_view(request, 1)
            data = json.loads(result.content)
            assert data["success"] is True
            assert data["compact_archive"] is True

    def test_scale_to_a4_success(self) -> None:
        mixin = self._make_mixin()
        request = MagicMock()
        request.method = "POST"
        with patch("apps.contracts.admin.mixins.archive_mixin._get_contract_admin_service") as mock_svc:
            mock_svc.return_value.query_service.get_contract_detail.return_value = MagicMock()
            with patch("apps.contracts.services.archive.ArchiveGenerationService") as mock_gen:
                mock_gen.return_value.scale_pages_to_a4.return_value = {"success": True}
                result = mixin.scale_to_a4_view(request, 1)
                data = json.loads(result.content)
                assert data["success"] is True

    def test_sync_case_materials_success(self) -> None:
        mixin = self._make_mixin()
        request = MagicMock()
        request.method = "POST"
        request.body = b'{"archive_item_codes": ["code1"], "case_ids": [1]}'
        with patch("apps.contracts.admin.mixins.archive_mixin._get_contract_admin_service") as mock_svc:
            mock_svc.return_value.query_service.get_contract_detail.return_value = MagicMock()
            with patch("apps.contracts.services.archive.wiring.build_archive_checklist_service") as mock_checklist:
                mock_checklist.return_value.sync_case_materials_to_archive.return_value = {
                    "synced": [{"code": "code1"}],
                    "skipped": [],
                    "errors": [],
                }
                result = mixin.sync_case_materials_view(request, 1)
                data = json.loads(result.content)
                assert data["success"] is True
                assert data["synced_count"] == 1

    def test_reset_and_resync_success(self) -> None:
        mixin = self._make_mixin()
        request = MagicMock()
        request.method = "POST"
        request.body = b'{"archive_item_codes": ["code1"]}'
        with patch("apps.contracts.admin.mixins.archive_mixin._get_contract_admin_service") as mock_svc:
            mock_svc.return_value.query_service.get_contract_detail.return_value = MagicMock()
            with patch("apps.contracts.services.archive.wiring.build_archive_checklist_service") as mock_checklist:
                mock_checklist.return_value.reset_and_resync_case_materials.return_value = {
                    "deleted_count": 3,
                    "sync_result": {
                        "synced": [{"code": "code1"}],
                        "skipped": [],
                        "errors": [],
                    },
                }
                result = mixin.reset_and_resync_case_materials_view(request, 1)
                data = json.loads(result.content)
                assert data["success"] is True
                assert data["deleted_count"] == 3

    def test_case_material_match_map_success(self) -> None:
        mixin = self._make_mixin()
        request = MagicMock()
        with patch("apps.contracts.admin.mixins.archive_mixin._get_contract_admin_service") as mock_svc:
            mock_svc.return_value.query_service.get_contract_detail.return_value = MagicMock()
            with patch("apps.contracts.services.archive.wiring.build_archive_checklist_service") as mock_checklist:
                mock_checklist.return_value.get_case_material_match_map.return_value = {"code1": [1, 2]}
                result = mixin.case_material_match_map_view(request, 1)
                data = json.loads(result.content)
                assert data["success"] is True

    def test_reorder_archive_materials_success(self) -> None:
        mixin = self._make_mixin()
        request = MagicMock()
        request.method = "POST"
        request.body = json.dumps({"orders": {"code1": [3, 1, 2]}}).encode()
        with patch("apps.contracts.services.archive.archive_query_service.reorder_materials") as mock_reorder:
            result = mixin.reorder_archive_materials_view(request, 1)
            data = json.loads(result.content)
            assert data["success"] is True
            mock_reorder.assert_called_once_with(1, {"code1": [3, 1, 2]})

    def test_move_archive_material_missing_params(self) -> None:
        mixin = self._make_mixin()
        request = MagicMock()
        request.method = "POST"
        request.body = json.dumps({"material_id": 0, "target_code": ""}).encode()
        result = mixin.move_archive_material_view(request, 1)
        assert result.status_code == 400
        assert json.loads(result.content)["error"] == "参数不完整"

    def test_move_archive_material_not_found(self) -> None:
        mixin = self._make_mixin()
        request = MagicMock()
        request.method = "POST"
        request.body = json.dumps({"material_id": 999, "target_code": "code2"}).encode()
        with patch("apps.contracts.admin.mixins.archive_mixin.FinalizedMaterial") as mock_model:
            mock_model.objects.filter.return_value.first.return_value = None
            result = mixin.move_archive_material_view(request, 1)
            assert result.status_code == 404
            assert json.loads(result.content)["error"] == "材料不存在"

    def test_move_archive_material_success(self) -> None:
        mixin = self._make_mixin()
        request = MagicMock()
        request.method = "POST"
        request.body = json.dumps({"material_id": 1, "target_code": "code2"}).encode()
        with patch("apps.contracts.admin.mixins.archive_mixin.FinalizedMaterial") as mock_model:
            mock_material = MagicMock()
            mock_material.archive_item_code = "code1"
            mock_model.objects.filter.return_value.first.return_value = mock_material
            mock_model.objects.filter.return_value.order_by.return_value.values_list.return_value.first.return_value = 5
            result = mixin.move_archive_material_view(request, 1)
            data = json.loads(result.content)
            assert data["success"] is True

    def test_upload_archive_item_no_file(self) -> None:
        mixin = self._make_mixin()
        request = MagicMock()
        request.method = "POST"
        request.FILES = {}
        result = mixin.upload_archive_item_view(request, 1, "code")
        assert result.status_code == 400
        assert json.loads(result.content)["error"] == "未选择文件"

    def test_upload_archive_item_success(self) -> None:
        mixin = self._make_mixin()
        request = MagicMock()
        request.method = "POST"
        mock_file = MagicMock()
        request.FILES = {"file": mock_file}
        with patch("apps.contracts.admin.mixins.archive_mixin._get_contract_admin_service") as mock_svc:
            mock_svc.return_value.query_service.get_contract_detail.return_value = MagicMock()
            with patch("apps.contracts.services.archive.wiring.build_archive_checklist_service") as mock_checklist:
                mock_material = MagicMock()
                mock_material.id = 10
                mock_material.original_filename = "test.pdf"
                mock_checklist.return_value.upload_material_to_archive_item.return_value = mock_material
                result = mixin.upload_archive_item_view(request, 1, "code")
                data = json.loads(result.content)
                assert data["success"] is True

    def test_delete_archive_material_not_found(self) -> None:
        mixin = self._make_mixin()
        request = MagicMock()
        request.method = "POST"
        with patch("apps.contracts.admin.mixins.archive_mixin.FinalizedMaterial") as mock_model:
            mock_model.objects.filter.return_value.first.return_value = None
            result = mixin.delete_archive_material_view(request, 1, 999)
            assert result.status_code == 404
            assert json.loads(result.content)["error"] == "材料不存在"

    def test_delete_archive_material_success(self) -> None:
        mixin = self._make_mixin()
        request = MagicMock()
        request.method = "POST"
        with patch("apps.contracts.admin.mixins.archive_mixin.FinalizedMaterial") as mock_model:
            mock_material = MagicMock()
            mock_material.file_path = None
            mock_model.objects.filter.return_value.first.return_value = mock_material
            result = mixin.delete_archive_material_view(request, 1, 1)
            data = json.loads(result.content)
            assert data["success"] is True

    def test_clear_all_archive_materials_success(self) -> None:
        mixin = self._make_mixin()
        request = MagicMock()
        request.method = "POST"
        with patch("apps.contracts.admin.mixins.archive_mixin.FinalizedMaterial") as mock_model:
            mock_material = MagicMock()
            mock_material.file_path = None
            mock_model.objects.filter.return_value = [mock_material]
            result = mixin.clear_all_archive_materials_view(request, 1)
            data = json.loads(result.content)
            assert data["success"] is True
            assert data["deleted_count"] == 1

    def test_preview_archive_material_not_found(self) -> None:
        mixin = self._make_mixin()
        request = MagicMock()
        with patch("apps.contracts.admin.mixins.archive_mixin.FinalizedMaterial") as mock_model:
            mock_model.objects.filter.return_value.first.return_value = None
            result = mixin.preview_archive_material_view(request, 1, 999)
            assert result.status_code == 404
            assert json.loads(result.content)["error"] == "材料不存在"

    def test_download_archive_item_success(self) -> None:
        mixin = self._make_mixin()
        request = MagicMock()
        request.GET = {}
        with patch("apps.contracts.admin.mixins.archive_mixin._get_contract_admin_service") as mock_svc:
            mock_svc.return_value.query_service.get_contract_detail.return_value = MagicMock()
            with patch("apps.contracts.services.archive.ArchiveGenerationService") as mock_gen:
                mock_gen.return_value.download_archive_item.return_value = {
                    "content": b"file content",
                    "content_type": "application/pdf",
                    "filename": "test.pdf",
                }
                result = mixin.download_archive_item_view(request, 1, "code")
                assert result.status_code == 200
                # 文件响应：内容、类型与下载头都应来自 service 返回值
                assert result.content == b"file content"
                assert result["Content-Type"].startswith("application/pdf")
                assert "attachment" in result["Content-Disposition"]
                assert "test.pdf" in result["Content-Disposition"]

    def test_download_archive_item_error(self) -> None:
        mixin = self._make_mixin()
        request = MagicMock()
        request.GET = {}
        with patch("apps.contracts.admin.mixins.archive_mixin._get_contract_admin_service") as mock_svc:
            mock_svc.return_value.query_service.get_contract_detail.return_value = MagicMock()
            with patch("apps.contracts.services.archive.ArchiveGenerationService") as mock_gen:
                mock_gen.return_value.download_archive_item.return_value = {
                    "error": "文件不存在",
                }
                result = mixin.download_archive_item_view(request, 1, "code")
                assert result.status_code == 404
                assert json.loads(result.content)["error"] == "文件不存在"


@pytest.mark.django_db
class TestContractArchiveMixinRowLevelAccess:
    """admin 归档视图行级闸门回归锁定（b-0454-f3）：成功路径用例的裸 MagicMock
    request 会让 perm_open_access 恒为真，这里改用真实 RequestFactory 请求 +
    真实律师用户，删掉视图里的 ensure_admin_contract_access 即变红。
    """

    def _make_mixin(self) -> ContractArchiveMixin:
        mixin = ContractArchiveMixin()
        mixin.has_view_permission = MagicMock(return_value=True)
        mixin.has_change_permission = MagicMock(return_value=True)
        return mixin

    def _setup_contract_and_staff_lawyer(self) -> tuple[Contract, Lawyer]:
        contract = Contract.objects.create(name="他人合同", case_type="civil")
        lawyer = Lawyer.objects.create_user(
            username="archive_row_level_staff", real_name="归档行级受限律师", is_staff=True
        )
        return contract, lawyer

    def _make_request(self, user: Lawyer, *, post: bool = False) -> HttpRequest:
        factory = RequestFactory()
        path = "/admin/contracts/contract/archive-view/"
        if post:
            body = json.dumps({"material_id": 1, "target_code": "code2"})
            request = factory.post(path, data=body, content_type="application/json")
        else:
            request = factory.get(path)
        request.user = user
        return request

    def test_preview_archive_material_view_denies_staff_without_contract_access(self) -> None:
        contract, staff = self._setup_contract_and_staff_lawyer()
        with pytest.raises(PermissionDenied):
            self._make_mixin().preview_archive_material_view(self._make_request(staff), contract.pk, 1)

    def test_delete_archive_material_view_denies_staff_without_contract_access(self) -> None:
        contract, staff = self._setup_contract_and_staff_lawyer()
        with pytest.raises(PermissionDenied):
            self._make_mixin().delete_archive_material_view(self._make_request(staff, post=True), contract.pk, 1)

    def test_move_archive_material_view_denies_staff_without_contract_access(self) -> None:
        contract, staff = self._setup_contract_and_staff_lawyer()
        with pytest.raises(PermissionDenied):
            self._make_mixin().move_archive_material_view(self._make_request(staff, post=True), contract.pk)

    def test_preview_archive_material_view_allows_assigned_lawyer(self) -> None:
        contract, lawyer = self._setup_contract_and_staff_lawyer()
        ContractAssignment.objects.create(contract=contract, lawyer=lawyer)
        response = self._make_mixin().preview_archive_material_view(self._make_request(lawyer), contract.pk, 1)
        assert response.status_code == 404
        assert json.loads(response.content) == {"success": False, "error": "材料不存在"}
