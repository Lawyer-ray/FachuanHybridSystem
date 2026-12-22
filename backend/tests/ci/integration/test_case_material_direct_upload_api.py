"""案件详情页材料拖拽直传：`POST /api/v1/cases/{case_id}/materials/direct-upload`。

覆盖：
1. 拖到具体分组（带 type_id）→ 附件 + 材料绑定一次完成，材料归属于指定类型；
2. 拖到列内空白（不带 type_id）→ 材料落入默认分组「其他材料」；
3. 非当事人材料按主管机关归属；
4. 绑定校验失败 → 事务回滚，不留下空日志与孤儿附件。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from apps.cases.models import (
    Case,
    CaseLog,
    CaseLogAttachment,
    CaseMaterial,
    CaseMaterialCategory,
    CaseMaterialType,
    SupervisingAuthority,
)
from apps.contracts.models import Contract


def _make_case() -> Case:
    contract = Contract.objects.create(name="直传测试合同", case_type="civil")
    return Case.objects.create(name="直传测试案件", contract=contract, case_type="civil")


def _upload(name: str = "test.pdf") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, b"%PDF-1.4 synthetic bytes", content_type="application/pdf")


@pytest.mark.django_db(transaction=True)
class TestCaseMaterialDirectUploadApi:
    def test_party_group_upload_binds_selected_type(self, authenticated_client, tmp_path: Path) -> None:
        case = _make_case()
        material_type = CaseMaterialType.objects.create(
            category=CaseMaterialCategory.PARTY, name="直传测试-起诉状", law_firm=None
        )
        with override_settings(MEDIA_ROOT=tmp_path):
            resp = authenticated_client.post(
                f"/api/v1/cases/{case.id}/materials/direct-upload",
                {
                    "files": [_upload("起诉状.pdf")],
                    "category": "party",
                    "side": "our",
                    "type_id": str(material_type.id),
                },
            )
        assert resp.status_code == 200, resp.content
        data = resp.json()
        assert data["saved_count"] == 1
        material = CaseMaterial.objects.get(id=data["material_ids"][0])
        assert material.case_id == case.id
        assert material.category == CaseMaterialCategory.PARTY
        assert material.side == "our"
        assert material.type_id == material_type.id
        assert material.type_name == material_type.name
        assert material.source_attachment_id == data["attachment_ids"][0]
        assert CaseLog.objects.filter(case=case, content="上传材料").count() == 1

    def test_column_drop_without_type_falls_back_to_default_group(self, authenticated_client, tmp_path: Path) -> None:
        case = _make_case()
        with override_settings(MEDIA_ROOT=tmp_path):
            resp = authenticated_client.post(
                f"/api/v1/cases/{case.id}/materials/direct-upload",
                {
                    "files": [_upload("散件.pdf")],
                    "category": "party",
                    "side": "opponent",
                },
            )
        assert resp.status_code == 200, resp.content
        data = resp.json()
        assert data["saved_count"] == 1
        material = CaseMaterial.objects.get(id=data["material_ids"][0])
        assert material.category == CaseMaterialCategory.PARTY
        assert material.side == "opponent"
        assert material.type_id is not None
        assert material.type_name in {"其他材料", "其它材料"}
        assert CaseMaterialType.objects.get(id=material.type_id).category == CaseMaterialCategory.PARTY

    def test_non_party_upload_binds_authority(self, authenticated_client, tmp_path: Path) -> None:
        case = _make_case()
        authority = SupervisingAuthority.objects.create(case=case, name="直传测试法院")
        material_type = CaseMaterialType.objects.create(
            category=CaseMaterialCategory.NON_PARTY, name="直传测试-传票", law_firm=None
        )
        with override_settings(MEDIA_ROOT=tmp_path):
            resp = authenticated_client.post(
                f"/api/v1/cases/{case.id}/materials/direct-upload",
                {
                    "files": [_upload("传票.pdf")],
                    "category": "non_party",
                    "supervising_authority_id": str(authority.id),
                    "type_id": str(material_type.id),
                },
            )
        assert resp.status_code == 200, resp.content
        data = resp.json()
        material = CaseMaterial.objects.get(id=data["material_ids"][0])
        assert material.category == CaseMaterialCategory.NON_PARTY
        assert material.supervising_authority_id == authority.id
        assert material.type_id == material_type.id

    def test_multiple_files_upload_in_one_request(self, authenticated_client, tmp_path: Path) -> None:
        case = _make_case()
        material_type = CaseMaterialType.objects.create(
            category=CaseMaterialCategory.PARTY, name="直传测试-多文件", law_firm=None
        )
        with override_settings(MEDIA_ROOT=tmp_path):
            resp = authenticated_client.post(
                f"/api/v1/cases/{case.id}/materials/direct-upload",
                {
                    "files": [_upload("甲.pdf"), _upload("乙.pdf")],
                    "category": "party",
                    "side": "our",
                    "type_id": str(material_type.id),
                },
            )
        assert resp.status_code == 200, resp.content
        data = resp.json()
        assert data["saved_count"] == 2
        assert len(data["material_ids"]) == 2
        assert set(CaseMaterial.objects.filter(case=case).values_list("type_id", flat=True)) == {material_type.id}

    def test_invalid_side_rejected_before_upload(self, authenticated_client, tmp_path: Path) -> None:
        case = _make_case()
        before_logs = CaseLog.objects.filter(case=case).count()
        with override_settings(MEDIA_ROOT=tmp_path):
            resp = authenticated_client.post(
                f"/api/v1/cases/{case.id}/materials/direct-upload",
                {
                    "files": [_upload("坏请求.pdf")],
                    "category": "party",
                    "side": "invalid-side",
                },
            )
        assert resp.status_code == 400, resp.content
        assert CaseLog.objects.filter(case=case).count() == before_logs
        assert CaseLogAttachment.objects.filter(log__case=case).count() == 0
        assert not list(tmp_path.rglob("*.pdf"))

    def test_bind_failure_rolls_back_log_and_attachment(
        self, authenticated_client, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from apps.cases.services.material.case_material_binding_workflow import CaseMaterialBindingWorkflow
        from apps.core.exceptions import ValidationException

        case = _make_case()
        before_logs = CaseLog.objects.filter(case=case).count()

        def _fail_bind(self, *args, **kwargs):
            raise ValidationException(message="绑定阶段故意失败")

        monkeypatch.setattr(CaseMaterialBindingWorkflow, "bind_materials", _fail_bind)
        with override_settings(MEDIA_ROOT=tmp_path):
            resp = authenticated_client.post(
                f"/api/v1/cases/{case.id}/materials/direct-upload",
                {
                    "files": [_upload("回滚.pdf")],
                    "category": "party",
                    "side": "our",
                },
            )
        assert resp.status_code == 400, resp.content
        assert CaseLog.objects.filter(case=case).count() == before_logs
        assert CaseLogAttachment.objects.filter(log__case=case).count() == 0
        assert CaseMaterial.objects.filter(case=case).count() == 0
        assert not list(tmp_path.rglob("*.pdf"))
