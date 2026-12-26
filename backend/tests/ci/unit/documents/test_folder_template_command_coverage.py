"""Tests for documents/services/folder_template/command_service.py — full branch coverage.

Covers: FolderTemplateCommandService create/update/delete/get_template_or_404.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apps.core.exceptions import NotFoundError, ValidationException

#: 安全审计 A-06：服务层写操作（fail-closed）要求管理员上下文
_ADMIN = SimpleNamespace(is_authenticated=True, is_admin=True, is_superuser=False)


class TestFolderTemplateCommandServiceCreateTemplate:
    @pytest.mark.django_db
    def test_create_success(self):
        from apps.documents.services.folder_template.command_service import FolderTemplateCommandService

        mock_repo = MagicMock()
        mock_validation = MagicMock()
        mock_validation.validate_structure.return_value = (True, "")
        mock_rules = MagicMock()
        mock_rules.validate_structure_ids.return_value = (True, [])
        mock_repo.create.return_value = MagicMock()
        svc = FolderTemplateCommandService(
            repo=mock_repo,
            validation_service=mock_validation,
            structure_rules=mock_rules,
        )
        result = svc.create_template(
            name="test",
            case_type="civil",
            case_stage="trial",
            structure={"nodes": []},
            user=_ADMIN,
        )
        assert result is not None

    @pytest.mark.django_db
    def test_create_validation_fails(self):
        from apps.documents.services.folder_template.command_service import FolderTemplateCommandService

        mock_repo = MagicMock()
        mock_validation = MagicMock()
        mock_validation.validate_structure.return_value = (False, "结构无效")
        mock_rules = MagicMock()
        svc = FolderTemplateCommandService(
            repo=mock_repo,
            validation_service=mock_validation,
            structure_rules=mock_rules,
        )
        with pytest.raises(ValidationException) as exc_info:
            svc.create_template(
                name="test",
                case_type="civil",
                case_stage="trial",
                structure={"nodes": []},
                user=_ADMIN,
            )
        assert "结构无效" in str(exc_info.value.message)

    @pytest.mark.django_db
    def test_create_structure_ids_fails(self):
        from apps.documents.services.folder_template.command_service import FolderTemplateCommandService

        mock_repo = MagicMock()
        mock_validation = MagicMock()
        mock_validation.validate_structure.return_value = (True, "")
        mock_rules = MagicMock()
        mock_rules.validate_structure_ids.return_value = (False, {"id_dup": "重复"})
        svc = FolderTemplateCommandService(
            repo=mock_repo,
            validation_service=mock_validation,
            structure_rules=mock_rules,
        )
        with pytest.raises(ValidationException):
            svc.create_template(
                name="test",
                case_type="civil",
                case_stage="trial",
                structure={"nodes": []},
                user=_ADMIN,
            )


class TestFolderTemplateCommandServiceUpdateStructure:
    @pytest.mark.django_db
    def test_update_success(self):
        from apps.documents.services.folder_template.command_service import FolderTemplateCommandService

        mock_repo = MagicMock()
        mock_validation = MagicMock()
        mock_validation.validate_structure.return_value = (True, "")
        mock_rules = MagicMock()
        mock_rules.validate_structure_ids.return_value = (True, [])
        mock_template = MagicMock()
        mock_repo.get_by_id.return_value = mock_template
        svc = FolderTemplateCommandService(
            repo=mock_repo,
            validation_service=mock_validation,
            structure_rules=mock_rules,
        )
        with patch.object(FolderTemplateCommandService, "_clear_folder_template_cache"):
            result = svc.update_structure(template_id=1, structure={"nodes": []}, user=_ADMIN)
            assert result is mock_template

    @pytest.mark.django_db
    def test_update_not_found(self):
        from apps.documents.models import FolderTemplate
        from apps.documents.services.folder_template.command_service import FolderTemplateCommandService

        mock_repo = MagicMock()
        mock_repo.get_by_id.side_effect = FolderTemplate.DoesNotExist()
        mock_validation = MagicMock()
        mock_rules = MagicMock()
        svc = FolderTemplateCommandService(
            repo=mock_repo,
            validation_service=mock_validation,
            structure_rules=mock_rules,
        )
        with pytest.raises(NotFoundError):
            svc.update_structure(template_id=999, structure={"nodes": []}, user=_ADMIN)

    @pytest.mark.django_db
    def test_update_validation_fails(self):
        from apps.documents.services.folder_template.command_service import FolderTemplateCommandService

        mock_repo = MagicMock()
        mock_template = MagicMock()
        mock_repo.get_by_id.return_value = mock_template
        mock_validation = MagicMock()
        mock_validation.validate_structure.return_value = (False, "无效结构")
        mock_rules = MagicMock()
        svc = FolderTemplateCommandService(
            repo=mock_repo,
            validation_service=mock_validation,
            structure_rules=mock_rules,
        )
        with pytest.raises(ValidationException):
            svc.update_structure(template_id=1, structure={"nodes": []}, user=_ADMIN)

    @pytest.mark.django_db
    def test_update_structure_ids_fails(self):
        from apps.documents.services.folder_template.command_service import FolderTemplateCommandService

        mock_repo = MagicMock()
        mock_template = MagicMock()
        mock_repo.get_by_id.return_value = mock_template
        mock_validation = MagicMock()
        mock_validation.validate_structure.return_value = (True, "")
        mock_rules = MagicMock()
        mock_rules.validate_structure_ids.return_value = (False, {"dup": "dup"})
        svc = FolderTemplateCommandService(
            repo=mock_repo,
            validation_service=mock_validation,
            structure_rules=mock_rules,
        )
        with pytest.raises(ValidationException):
            svc.update_structure(template_id=1, structure={"nodes": []}, user=_ADMIN)


class TestFolderTemplateCommandServiceDeleteTemplate:
    @pytest.mark.django_db
    def test_delete_success(self):
        from apps.documents.services.folder_template.command_service import FolderTemplateCommandService

        mock_repo = MagicMock()
        mock_template = MagicMock()
        mock_template.is_active = True
        mock_repo.get_by_id.return_value = mock_template
        mock_validation = MagicMock()
        mock_rules = MagicMock()
        svc = FolderTemplateCommandService(
            repo=mock_repo,
            validation_service=mock_validation,
            structure_rules=mock_rules,
        )
        with patch.object(FolderTemplateCommandService, "_clear_folder_template_cache"):
            result = svc.delete_template(template_id=1, user=_ADMIN)
            assert result is True
            assert mock_template.is_active is False

    @pytest.mark.django_db
    def test_delete_not_found(self):
        from apps.documents.models import FolderTemplate
        from apps.documents.services.folder_template.command_service import FolderTemplateCommandService

        mock_repo = MagicMock()
        mock_repo.get_by_id.side_effect = FolderTemplate.DoesNotExist()
        mock_validation = MagicMock()
        mock_rules = MagicMock()
        svc = FolderTemplateCommandService(
            repo=mock_repo,
            validation_service=mock_validation,
            structure_rules=mock_rules,
        )
        with pytest.raises(NotFoundError):
            svc.delete_template(template_id=999, user=_ADMIN)


class TestFolderTemplateCommandServiceCreateFromDict:
    @pytest.mark.django_db
    def test_create_from_dict(self):
        from apps.documents.services.folder_template.command_service import FolderTemplateCommandService

        mock_repo = MagicMock()
        mock_validation = MagicMock()
        mock_validation.validate_structure.return_value = (True, "")
        mock_rules = MagicMock()
        mock_rules.validate_structure_ids.return_value = (True, [])
        mock_repo.create.return_value = MagicMock()
        svc = FolderTemplateCommandService(
            repo=mock_repo,
            validation_service=mock_validation,
            structure_rules=mock_rules,
        )
        result = svc.create_template_from_dict(
            data={
                "name": "template",
                "case_type": "civil",
                "case_stage": "trial",
                "structure": {"nodes": []},
                "is_default": True,
                "is_active": True,
            },
            user=_ADMIN,
        )
        assert result is not None

    @pytest.mark.django_db
    def test_create_from_dict_with_extra_fields(self):
        from apps.documents.services.folder_template.command_service import FolderTemplateCommandService

        mock_repo = MagicMock()
        mock_validation = MagicMock()
        mock_validation.validate_structure.return_value = (True, "")
        mock_rules = MagicMock()
        mock_rules.validate_structure_ids.return_value = (True, [])
        mock_repo.create.return_value = MagicMock()
        svc = FolderTemplateCommandService(
            repo=mock_repo,
            validation_service=mock_validation,
            structure_rules=mock_rules,
        )
        result = svc.create_template_from_dict(
            data={
                "name": "template2",
                "case_type": "criminal",
                "case_stage": "investigation",
                "structure": {"nodes": []},
                "template_type": "contract",
                "case_types": ["criminal"],
                "case_stages": ["investigation"],
                "contract_types": ["labor"],
            },
            user=_ADMIN,
        )
        assert result is not None


class TestFolderTemplateCommandServiceUpdateFromDict:
    @pytest.mark.django_db
    def test_update_with_structure(self):
        from apps.documents.services.folder_template.command_service import FolderTemplateCommandService

        mock_repo = MagicMock()
        mock_validation = MagicMock()
        mock_validation.validate_structure.return_value = (True, "")
        mock_rules = MagicMock()
        mock_rules.validate_structure_ids.return_value = (True, [])
        mock_template = MagicMock()
        mock_repo.get_by_id.return_value = mock_template
        svc = FolderTemplateCommandService(
            repo=mock_repo,
            validation_service=mock_validation,
            structure_rules=mock_rules,
        )
        with patch.object(FolderTemplateCommandService, "_clear_folder_template_cache"):
            result = svc.update_template_from_dict(
                template_id=1,
                data={"structure": {"nodes": []}, "name": "updated"},
                user=_ADMIN,
            )
            assert result is not None

    @pytest.mark.django_db
    def test_update_without_structure(self):
        from apps.documents.services.folder_template.command_service import FolderTemplateCommandService

        mock_repo = MagicMock()
        mock_template = MagicMock()
        mock_repo.get_by_id.return_value = mock_template
        mock_validation = MagicMock()
        mock_rules = MagicMock()
        svc = FolderTemplateCommandService(
            repo=mock_repo,
            validation_service=mock_validation,
            structure_rules=mock_rules,
        )
        result = svc.update_template_from_dict(
            template_id=1,
            data={"name": "updated_name"},
            user=_ADMIN,
        )
        assert result is not None

    @pytest.mark.django_db
    def test_update_template_not_found(self):
        from apps.documents.models import FolderTemplate
        from apps.documents.services.folder_template.command_service import FolderTemplateCommandService

        mock_repo = MagicMock()
        mock_repo.get_by_id.side_effect = FolderTemplate.DoesNotExist()
        mock_validation = MagicMock()
        mock_rules = MagicMock()
        svc = FolderTemplateCommandService(
            repo=mock_repo,
            validation_service=mock_validation,
            structure_rules=mock_rules,
        )
        with pytest.raises(NotFoundError):
            svc.update_template_from_dict(template_id=999, data={"name": "x"}, user=_ADMIN)


class TestFolderTemplateCommandServiceGetTemplateOr404:
    @pytest.mark.django_db
    def test_found(self):
        from apps.documents.services.folder_template.command_service import FolderTemplateCommandService

        mock_repo = MagicMock()
        mock_template = MagicMock()
        mock_repo.get_by_id.return_value = mock_template
        mock_validation = MagicMock()
        mock_rules = MagicMock()
        svc = FolderTemplateCommandService(
            repo=mock_repo,
            validation_service=mock_validation,
            structure_rules=mock_rules,
        )
        assert svc.get_template_or_404(1) is mock_template

    @pytest.mark.django_db
    def test_not_found(self):
        from apps.documents.models import FolderTemplate
        from apps.documents.services.folder_template.command_service import FolderTemplateCommandService

        mock_repo = MagicMock()
        mock_repo.get_by_id.side_effect = FolderTemplate.DoesNotExist()
        mock_validation = MagicMock()
        mock_rules = MagicMock()
        svc = FolderTemplateCommandService(
            repo=mock_repo,
            validation_service=mock_validation,
            structure_rules=mock_rules,
        )
        with pytest.raises(NotFoundError):
            svc.get_template_or_404(999)


class TestUpdateStructureSyncsBindings:
    """update_structure 后联动重算绑定路径：改名更新路径、删节点停用绑定。"""

    def _make_service(self):
        from apps.documents.services.folder_template.command_service import FolderTemplateCommandService
        from apps.documents.services.folder_template.repo import FolderTemplateRepo

        mock_validation = MagicMock()
        mock_validation.validate_structure.return_value = (True, "")
        mock_rules = MagicMock()
        mock_rules.validate_structure_ids.return_value = (True, [])
        return FolderTemplateCommandService(
            repo=FolderTemplateRepo(),
            validation_service=mock_validation,
            structure_rules=mock_rules,
        )

    @pytest.mark.django_db
    def test_rename_node_updates_binding_path(self):
        from apps.documents.models import DocumentTemplate, DocumentTemplateFolderBinding, FolderTemplate

        template = FolderTemplate.objects.create(
            name="案件文件夹",
            template_type="case",
            structure={"children": [{"id": "folder_a", "name": "1-立案材料", "children": []}]},
        )
        doc = DocumentTemplate.objects.create(name="起诉状模板", file_path="templates/complaint.docx")
        binding = DocumentTemplateFolderBinding.objects.create(
            document_template=doc,
            folder_template=template,
            folder_node_id="folder_a",
        )
        assert binding.folder_node_path == "1-立案材料"

        from apps.documents.services.folder_template.command_service import FolderTemplateCommandService

        svc = self._make_service()
        with patch.object(FolderTemplateCommandService, "_clear_folder_template_cache"):
            svc.update_structure(
                template_id=template.id,
                structure={"children": [{"id": "folder_a", "name": "2-庭审材料", "children": []}]},
                user=_ADMIN,
            )

        binding.refresh_from_db()
        assert binding.folder_node_path == "2-庭审材料"
        assert binding.is_active is True

    @pytest.mark.django_db
    def test_removed_node_deactivates_binding(self):
        from apps.documents.models import DocumentTemplate, DocumentTemplateFolderBinding, FolderTemplate

        template = FolderTemplate.objects.create(
            name="案件文件夹",
            template_type="case",
            structure={
                "children": [
                    {"id": "folder_a", "name": "1-立案材料", "children": []},
                    {"id": "folder_b", "name": "2-庭审材料", "children": []},
                ]
            },
        )
        doc = DocumentTemplate.objects.create(name="起诉状模板", file_path="templates/complaint.docx")
        binding_a = DocumentTemplateFolderBinding.objects.create(
            document_template=doc,
            folder_template=template,
            folder_node_id="folder_a",
        )
        binding_b = DocumentTemplateFolderBinding.objects.create(
            document_template=doc,
            folder_template=template,
            folder_node_id="folder_b",
        )

        from apps.documents.services.folder_template.command_service import FolderTemplateCommandService

        svc = self._make_service()
        # 新结构删除 folder_b 节点
        with patch.object(FolderTemplateCommandService, "_clear_folder_template_cache"):
            svc.update_structure(
                template_id=template.id,
                structure={"children": [{"id": "folder_a", "name": "1-立案材料", "children": []}]},
                user=_ADMIN,
            )

        binding_a.refresh_from_db()
        binding_b.refresh_from_db()
        # 存活节点保持启用，被删节点的绑定失活（不物理删除）
        assert binding_a.is_active is True
        assert binding_a.folder_node_path == "1-立案材料"
        assert binding_b.is_active is False
        assert DocumentTemplateFolderBinding.objects.filter(id=binding_b.id).exists()
