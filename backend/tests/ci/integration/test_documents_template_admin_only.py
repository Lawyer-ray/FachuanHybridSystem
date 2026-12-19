"""文书模板写端点管理员收敛测试（安全审计 b-0171-f1）。

文书模板是**全局**配置（一份模板决定全所律师后续文书生成），
历史上三个写端点只挂了 ``JWTOrSessionAuth()``，任何登录用户都能改写。
本文件显式构造普通律师（非管理员），验证写端点被 403 拒绝、数据未被改动，
而列表读端点对普通用户保持开放（模板列表页需要）。
"""

from __future__ import annotations

import json

import pytest
from django.test import Client

from apps.documents.models import DocumentTemplate
from apps.organization.models import LawFirm, Lawyer


def _make_lawyer(username: str, *, is_admin: bool = False) -> Lawyer:
    firm, _ = LawFirm.objects.get_or_create(name=f"律所-{username}")
    return Lawyer.objects.create_user(
        username=username,
        password="testpass123",  # pragma: allowlist secret
        law_firm=firm,
        is_admin=is_admin,
    )


def _login(username: str) -> Client:
    client = Client()
    assert client.login(username=username, password="testpass123")  # pragma: allowlist secret
    return client


@pytest.mark.django_db
class TestDocumentTemplateAdminOnly:
    def test_non_admin_cannot_create_template(self) -> None:
        """b-0171-f1 核心：普通律师不能新增全局文书模板。"""
        _make_lawyer("dt_plain1")

        resp = _login("dt_plain1").post(
            "/api/v1/documents/templates",
            data=json.dumps({"name": "越权模板", "template_type": "case", "is_active": True}),
            content_type="application/json",
        )

        assert resp.status_code == 403
        assert not DocumentTemplate.objects.filter(name="越权模板").exists()

    def test_non_admin_cannot_update_template(self) -> None:
        """改全局模板同样越权，原数据必须保持不动。"""
        _make_lawyer("dt_plain2")
        template = DocumentTemplate.objects.create(name="原标题", template_type="case", is_active=True)

        resp = _login("dt_plain2").put(
            f"/api/v1/documents/templates/{template.id}",
            data=json.dumps({"name": "被篡改"}),
            content_type="application/json",
        )

        assert resp.status_code == 403
        template.refresh_from_db()
        assert template.name == "原标题"

    def test_non_admin_cannot_delete_template(self) -> None:
        """删除全局模板同样越权，模板必须保持启用。"""
        _make_lawyer("dt_plain3")
        template = DocumentTemplate.objects.create(name="待删模板", template_type="case", is_active=True)

        resp = _login("dt_plain3").delete(f"/api/v1/documents/templates/{template.id}")

        assert resp.status_code == 403
        template.refresh_from_db()
        assert template.is_active is True

    def test_admin_can_create_template(self) -> None:
        """管理员写路径不受影响。"""
        _make_lawyer("dt_admin", is_admin=True)

        resp = _login("dt_admin").post(
            "/api/v1/documents/templates",
            data=json.dumps({"name": "管理员模板", "template_type": "case", "is_active": True}),
            content_type="application/json",
        )

        assert resp.status_code == 200
        assert DocumentTemplate.objects.filter(name="管理员模板").exists()

    def test_plain_lawyer_can_still_list_templates(self) -> None:
        """读端点保持登录即可访问（模板列表页需要）。"""
        _make_lawyer("dt_plain4")
        DocumentTemplate.objects.create(name="公开模板", template_type="case", is_active=True)

        resp = _login("dt_plain4").get("/api/v1/documents/templates")

        assert resp.status_code == 200
        assert isinstance(resp.json(), list)
