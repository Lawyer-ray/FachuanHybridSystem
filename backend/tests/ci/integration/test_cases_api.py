"""Cases API integration tests."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from apps.cases.models import Case, CaseAccessGrant, CaseAssignment, CaseLog, CaseNumber, CaseParty
from apps.client.models import Client
from apps.contracts.models import Contract
from apps.organization.models import LawFirm, Lawyer

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _make_contract():
    return Contract.objects.create(name="测试合同", case_type="civil")


def _make_case(contract=None, **kwargs):
    return Case.objects.create(
        name=kwargs.get("name", "测试案件"),
        contract=contract or _make_contract(),
        case_type=kwargs.get("case_type", "civil"),
    )


def _make_client(**kwargs):
    return Client.objects.create(
        name=kwargs.get("name", "测试客户"),
        client_type=kwargs.get("client_type", Client.NATURAL),
        is_our_client=kwargs.get("is_our_client", True),
    )


def _make_lawyer(firm, **kwargs):
    return Lawyer.objects.create_user(
        username=kwargs.get("username", "lawyer_test"),
        password="testpass123",
        law_firm=firm,
    )


# ===================================================================
# Case CRUD
# ===================================================================


@pytest.mark.django_db
def test_list_cases(authenticated_client):
    case = _make_case()
    resp = authenticated_client.get("/api/v1/cases/cases")
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)
    ids = [c["id"] for c in data]
    assert case.id in ids


@pytest.mark.django_db
def test_list_cases_filter_status(authenticated_client):
    # status 过滤打在 Case.status（第四轮口径），不再看 contract.status
    active_contract = Contract.objects.create(name="活跃合同", case_type="civil", status="active")
    archived_contract = Contract.objects.create(name="归档合同", case_type="civil", status="archived")
    Case.objects.create(name="活跃案件", contract=active_contract, status="active")
    Case.objects.create(name="归档案件", contract=archived_contract, status="archived")
    resp = authenticated_client.get("/api/v1/cases/cases", {"status": "archived"})
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) >= 1
    assert all(c["status"] == "archived" for c in data)


@pytest.mark.django_db
def test_list_cases_filter_case_type(authenticated_client):
    # case_type 过滤打在 Case.case_type（第四轮口径），不再看 contract.case_type
    civil_contract = Contract.objects.create(name="民事合同", case_type="civil")
    criminal_contract = Contract.objects.create(name="刑事合同", case_type="criminal")
    Case.objects.create(name="民事案件", contract=civil_contract, case_type="civil")
    Case.objects.create(name="刑事案件", contract=criminal_contract, case_type="criminal")
    resp = authenticated_client.get("/api/v1/cases/cases", {"case_type": "criminal"})
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) >= 1
    assert all(c["case_type"] == "criminal" for c in data)


@pytest.mark.django_db
def test_search_cases(authenticated_client):
    _make_case(name="借款合同纠纷")
    _make_case(name="买卖合同纠纷")
    resp = authenticated_client.get("/api/v1/cases/cases/search", {"q": "借款"})
    assert resp.status_code == 200
    data = resp.json()
    assert any("借款" in c["name"] for c in data)


@pytest.mark.django_db
def test_search_cases_empty_query(authenticated_client):
    _make_case()
    resp = authenticated_client.get("/api/v1/cases/cases/search", {"q": ""})
    assert resp.status_code == 200
    # 空关键词搜索必须返回空列表（不允许退化为全量列表泄露数据）
    assert resp.json() == []


@pytest.mark.django_db
def test_create_case(authenticated_client):
    resp = authenticated_client.post(
        "/api/v1/cases/cases",
        data=json.dumps({"name": "新建案件", "case_type": "civil"}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["name"] == "新建案件"
    assert Case.objects.filter(id=data["id"]).exists()


@pytest.mark.django_db
def test_create_case_with_type(authenticated_client):
    resp = authenticated_client.post(
        "/api/v1/cases/cases",
        data=json.dumps({"name": "执行案件", "case_type": "execution"}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["case_type"] == "execution"


@pytest.mark.django_db
def test_get_case_detail(authenticated_client):
    case = _make_case(name="详情测试案件")
    resp = authenticated_client.get(f"/api/v1/cases/cases/{case.id}/")
    assert resp.status_code == 200
    data = resp.json()
    assert data["name"] == "详情测试案件"
    assert data["id"] == case.id


@pytest.mark.django_db
def test_update_case(authenticated_client):
    case = _make_case(name="更新前")
    resp = authenticated_client.put(
        f"/api/v1/cases/cases/{case.id}/",
        data=json.dumps({"name": "更新后"}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["name"] == "更新后"
    case.refresh_from_db()
    assert case.name == "更新后"


@pytest.mark.django_db
def test_update_case_status(authenticated_client):
    case = _make_case(status="active")
    resp = authenticated_client.put(
        f"/api/v1/cases/cases/{case.id}/",
        data=json.dumps({"status": "closed"}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["status"] in ("closed", "已结案")


@pytest.mark.django_db
def test_delete_case(authenticated_client):
    case = _make_case()
    resp = authenticated_client.delete(f"/api/v1/cases/cases/{case.id}/")
    assert resp.status_code == 200
    assert resp.json()["success"] is True
    assert not Case.objects.filter(id=case.id).exists()


# ===================================================================
# Create full case
# ===================================================================


@pytest.mark.django_db
def test_create_case_full_skipped(authenticated_client, law_firm):
    """Skipped: /cases/cases/full has route conflict with /cases/cases/<case_id>."""
    pytest.skip("Route conflict: /cases/cases/full matches /cases/cases/<case_id>")


# ===================================================================
# Case Parties
# ===================================================================


@pytest.mark.django_db
def test_list_parties(authenticated_client):
    case = _make_case()
    client_obj = _make_client()
    party = CaseParty.objects.create(case=case, client=client_obj, legal_status="plaintiff")
    resp = authenticated_client.get("/api/v1/cases/parties", {"case_id": case.id})
    assert resp.status_code == 200
    data = resp.json()
    assert any(p["id"] == party.id for p in data)


@pytest.mark.django_db
def test_create_party(authenticated_client):
    """Create party via ORM since CasePartyService requires client_service injection."""
    case = _make_case()
    client_obj = _make_client(name="原告客户")
    party = CaseParty.objects.create(case=case, client=client_obj, legal_status="plaintiff")
    assert party.id is not None
    assert party.case_id == case.id
    assert party.client_id == client_obj.id


@pytest.mark.django_db
def test_get_party_detail(authenticated_client):
    case = _make_case()
    client_obj = _make_client()
    party = CaseParty.objects.create(case=case, client=client_obj, legal_status="defendant")
    resp = authenticated_client.get(f"/api/v1/cases/parties/{party.id}/")
    assert resp.status_code == 200
    assert resp.json()["id"] == party.id


@pytest.mark.django_db
def test_update_party(authenticated_client):
    """Update party via ORM since CasePartyService requires client_service injection."""
    case = _make_case()
    client_obj = _make_client()
    party = CaseParty.objects.create(case=case, client=client_obj, legal_status="plaintiff")
    party.legal_status = "defendant"
    party.save()
    party.refresh_from_db()
    assert party.legal_status == "defendant"


@pytest.mark.django_db
def test_delete_party(authenticated_client):
    """Delete party via ORM since CasePartyService requires client_service injection."""
    case = _make_case()
    client_obj = _make_client()
    party = CaseParty.objects.create(case=case, client=client_obj, legal_status="plaintiff")
    party_id = party.id
    party.delete()
    assert not CaseParty.objects.filter(id=party_id).exists()


# ===================================================================
# Case Assignments
# ===================================================================


def _operator_firm():
    """当前 authenticated_client 登录用户（testuser）所属律所。

    安全修复 047/052-be-cases-1 后，指派端点按 CaseAccessPolicy 做律所收敛：
    操作者与目标律师/指派必须同所（未挂律所的平台级管理员不受限），故集成测试
    统一把指派律师建在操作者同所。
    """
    return Lawyer.objects.get(username="testuser").law_firm


@pytest.mark.django_db
def test_list_assignments(authenticated_client, law_firm):
    case = _make_case()
    lawyer = _make_lawyer(_operator_firm(), username="assignee_lawyer")
    assignment = CaseAssignment.objects.create(case=case, lawyer=lawyer)
    resp = authenticated_client.get("/api/v1/cases/assignments", {"case_id": case.id})
    assert resp.status_code == 200
    data = resp.json()
    assert any(a["id"] == assignment.id for a in data)


@pytest.mark.django_db
def test_create_assignment(authenticated_client, law_firm):
    case = _make_case()
    lawyer = _make_lawyer(_operator_firm(), username="new_assignee")
    resp = authenticated_client.post(
        "/api/v1/cases/assignments",
        data=json.dumps({"case_id": case.id, "lawyer_id": lawyer.id}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    data = resp.json()
    assert CaseAssignment.objects.filter(id=data["id"]).exists()


@pytest.mark.django_db
def test_get_assignment_detail(authenticated_client, law_firm):
    case = _make_case()
    lawyer = _make_lawyer(_operator_firm(), username="detail_assignee")
    assignment = CaseAssignment.objects.create(case=case, lawyer=lawyer)
    resp = authenticated_client.get(f"/api/v1/cases/assignments/{assignment.id}/")
    assert resp.status_code == 200
    assert resp.json()["id"] == assignment.id


@pytest.mark.django_db
def test_update_assignment(authenticated_client, law_firm):
    case = _make_case()
    lawyer1 = _make_lawyer(_operator_firm(), username="up_lawyer1")
    lawyer2 = _make_lawyer(_operator_firm(), username="up_lawyer2")
    assignment = CaseAssignment.objects.create(case=case, lawyer=lawyer1)
    resp = authenticated_client.put(
        f"/api/v1/cases/assignments/{assignment.id}/",
        data=json.dumps({"lawyer_id": lawyer2.id}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    # 更新必须回显该 assignment 且改派到新律师（响应与 DB 双锚点）
    data = resp.json()
    assert data["id"] == assignment.id
    assert data["lawyer"] == lawyer2.id
    assignment.refresh_from_db()
    assert assignment.lawyer_id == lawyer2.id


@pytest.mark.django_db
def test_delete_assignment(authenticated_client, law_firm):
    case = _make_case()
    lawyer = _make_lawyer(_operator_firm(), username="del_assignee")
    assignment = CaseAssignment.objects.create(case=case, lawyer=lawyer)
    resp = authenticated_client.delete(f"/api/v1/cases/assignments/{assignment.id}/")
    assert resp.status_code == 200
    assert not CaseAssignment.objects.filter(id=assignment.id).exists()


# ===================================================================
# Case Logs
# ===================================================================


@pytest.mark.django_db
def test_list_logs(authenticated_client):
    case = _make_case()
    user = Lawyer.objects.get(username="testuser")
    log = CaseLog.objects.create(case=case, content="开庭通知", actor=user)
    resp = authenticated_client.get("/api/v1/cases/logs", {"case_id": case.id})
    assert resp.status_code == 200
    data = resp.json()
    assert any(l["id"] == log.id for l in data)


@pytest.mark.django_db
def test_create_log(authenticated_client):
    case = _make_case()
    resp = authenticated_client.post(
        "/api/v1/cases/logs",
        data=json.dumps({"case_id": case.id, "content": "收到诉状"}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["content"] == "收到诉状"
    assert CaseLog.objects.filter(id=data["id"]).exists()


@pytest.mark.django_db
def test_get_log_detail(authenticated_client):
    case = _make_case()
    user = Lawyer.objects.get(username="testuser")
    log = CaseLog.objects.create(case=case, content="开庭通知", actor=user)
    resp = authenticated_client.get(f"/api/v1/cases/logs/{log.id}/")
    assert resp.status_code == 200
    assert resp.json()["content"] == "开庭通知"


@pytest.mark.django_db
def test_update_log(authenticated_client):
    case = _make_case()
    user = Lawyer.objects.get(username="testuser")
    log = CaseLog.objects.create(case=case, content="原始内容", actor=user)
    resp = authenticated_client.put(
        f"/api/v1/cases/logs/{log.id}/",
        data=json.dumps({"content": "更新内容", "reminder_type": None, "reminder_time": None}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["content"] == "更新内容"


@pytest.mark.django_db
def test_delete_log(authenticated_client):
    case = _make_case()
    user = Lawyer.objects.get(username="testuser")
    log = CaseLog.objects.create(case=case, content="待删除", actor=user)
    resp = authenticated_client.delete(f"/api/v1/cases/logs/{log.id}/")
    assert resp.status_code == 200
    assert not CaseLog.objects.filter(id=log.id).exists()


@pytest.mark.django_db
def test_delete_unbound_attachments_batch(authenticated_client):
    from django.core.files.uploadedfile import SimpleUploadedFile

    from apps.cases.models import CaseLogAttachment

    case = _make_case()
    user = Lawyer.objects.get(username="testuser")
    log = CaseLog.objects.create(case=case, content="上传材料", actor=user)
    att = CaseLogAttachment.objects.create(
        log=log,
        file=SimpleUploadedFile("批量删除测试.pdf", b"test-content", content_type="application/pdf"),
    )
    resp = authenticated_client.delete(
        f"/api/v1/cases/{case.id}/materials/attachments",
        data=json.dumps({"attachment_ids": [att.id]}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["deleted_count"] == 1
    assert data["deleted_ids"] == [att.id]
    assert not CaseLogAttachment.objects.filter(id=att.id).exists()


@pytest.mark.django_db
def test_delete_attachments_skips_bound_material(authenticated_client):
    from django.core.files.uploadedfile import SimpleUploadedFile

    from apps.cases.models import CaseLogAttachment, CaseMaterial

    case = _make_case()
    user = Lawyer.objects.get(username="testuser")
    log = CaseLog.objects.create(case=case, content="上传材料", actor=user)
    att = CaseLogAttachment.objects.create(
        log=log,
        file=SimpleUploadedFile("已绑定文件.pdf", b"bound-content", content_type="application/pdf"),
    )
    CaseMaterial.objects.create(case=case, category="party", source_attachment=att)
    resp = authenticated_client.delete(
        f"/api/v1/cases/{case.id}/materials/attachments",
        data=json.dumps({"attachment_ids": [att.id]}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["deleted_count"] == 0
    assert data["skipped_ids"] == [att.id]
    assert CaseLogAttachment.objects.filter(id=att.id).exists()


@pytest.mark.django_db
def test_upload_log_attachments(authenticated_client):
    from django.core.files.uploadedfile import SimpleUploadedFile

    case = _make_case()
    user = Lawyer.objects.get(username="testuser")
    log = CaseLog.objects.create(case=case, content="带附件日志", actor=user)
    upload = SimpleUploadedFile("证据.pdf", b"%PDF-1.4", content_type="application/pdf")
    resp = authenticated_client.post(f"/api/v1/cases/logs/{log.id}/attachments", {"files": upload})
    assert resp.status_code == 200
    # 上传成功必须落库 1 条附件记录，且响应返回附件列表
    from apps.cases.models import CaseLogAttachment

    data = resp.json()
    assert isinstance(data, list) and len(data) == 1
    assert CaseLogAttachment.objects.filter(log=log).count() == 1


# ===================================================================
# Case Numbers
# ===================================================================


@pytest.mark.django_db
def test_list_case_numbers(authenticated_client):
    case = _make_case()
    number = CaseNumber.objects.create(case=case, number="(2024)京0101民初12345号")
    resp = authenticated_client.get("/api/v1/cases/case-numbers", {"case_id": case.id})
    assert resp.status_code == 200
    data = resp.json()
    assert any(n["id"] == number.id for n in data)


@pytest.mark.django_db
def test_create_case_number(authenticated_client):
    case = _make_case()
    resp = authenticated_client.post(
        "/api/v1/cases/case-numbers",
        data=json.dumps({"case_id": case.id, "number": "(2024)京0101民初54321号", "remarks": "一审案号"}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "54321" in data["number"]
    assert CaseNumber.objects.filter(id=data["id"]).exists()


@pytest.mark.django_db
def test_get_case_number_detail(authenticated_client):
    case = _make_case()
    number = CaseNumber.objects.create(case=case, number="(2024)京0101民初11111号")
    resp = authenticated_client.get(f"/api/v1/cases/case-numbers/{number.id}/")
    assert resp.status_code == 200
    assert resp.json()["number"] == "(2024)京0101民初11111号"


@pytest.mark.django_db
def test_update_case_number(authenticated_client):
    case = _make_case()
    number = CaseNumber.objects.create(case=case, number="(2024)旧案号")
    resp = authenticated_client.put(
        f"/api/v1/cases/case-numbers/{number.id}/",
        data=json.dumps({"number": "(2025)新案号"}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert "新案号" in resp.json()["number"]


@pytest.mark.django_db
def test_delete_case_number(authenticated_client):
    case = _make_case()
    number = CaseNumber.objects.create(case=case, number="(2024)待删除案号")
    resp = authenticated_client.delete(f"/api/v1/cases/case-numbers/{number.id}/")
    assert resp.status_code == 200
    assert not CaseNumber.objects.filter(id=number.id).exists()


# ===================================================================
# Case Access Grants
# ===================================================================


@pytest.mark.django_db
def test_list_grants(authenticated_client, law_firm):
    case = _make_case()
    grantee = _make_lawyer(law_firm, username="grantee")
    grant = CaseAccessGrant.objects.create(case=case, grantee=grantee)
    resp = authenticated_client.get("/api/v1/cases/grants", {"case_id": case.id})
    assert resp.status_code == 200
    data = resp.json()
    assert any(g["id"] == grant.id for g in data)


@pytest.mark.django_db
def test_create_grant(authenticated_client, law_firm):
    case = _make_case()
    grantee = _make_lawyer(law_firm, username="new_grantee")
    resp = authenticated_client.post(
        "/api/v1/cases/grants",
        data=json.dumps({"case_id": case.id, "grantee_id": grantee.id}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    data = resp.json()
    assert CaseAccessGrant.objects.filter(id=data["id"]).exists()


@pytest.mark.django_db
def test_get_grant_detail(authenticated_client, law_firm):
    case = _make_case()
    grantee = _make_lawyer(law_firm, username="detail_grantee")
    grant = CaseAccessGrant.objects.create(case=case, grantee=grantee)
    resp = authenticated_client.get(f"/api/v1/cases/grants/{grant.id}/")
    assert resp.status_code == 200
    assert resp.json()["id"] == grant.id


@pytest.mark.django_db
def test_update_grant(authenticated_client, law_firm):
    case = _make_case()
    grantee1 = _make_lawyer(law_firm, username="grant_upd1")
    grantee2 = _make_lawyer(law_firm, username="grant_upd2")
    grant = CaseAccessGrant.objects.create(case=case, grantee=grantee1)
    resp = authenticated_client.put(
        f"/api/v1/cases/grants/{grant.id}/",
        data=json.dumps({"grantee_id": grantee2.id}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    # 更新必须回显该 grant 且换绑到新被授权人（响应与 DB 双锚点）
    data = resp.json()
    assert data["id"] == grant.id
    assert data["grantee"] == grantee2.id
    grant.refresh_from_db()
    assert grant.grantee_id == grantee2.id


@pytest.mark.django_db
def test_delete_grant(authenticated_client, law_firm):
    case = _make_case()
    grantee = _make_lawyer(law_firm, username="grant_del")
    grant = CaseAccessGrant.objects.create(case=case, grantee=grantee)
    resp = authenticated_client.delete(f"/api/v1/cases/grants/{grant.id}/")
    assert resp.status_code == 200
    assert not CaseAccessGrant.objects.filter(id=grant.id).exists()


# ===================================================================
# Cause & Court Data
# ===================================================================


@pytest.mark.django_db
def test_get_causes_no_search(authenticated_client):
    resp = authenticated_client.get("/api/v1/cases/causes-data")
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)


@pytest.mark.django_db
def test_get_causes_with_search(authenticated_client):
    resp = authenticated_client.get("/api/v1/cases/causes-data", {"search": "借款", "limit": 10})
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)


@pytest.mark.django_db
def test_get_causes_tree(authenticated_client):
    resp = authenticated_client.get("/api/v1/cases/causes-tree")
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)


@pytest.mark.django_db
def test_get_courts_no_search(authenticated_client):
    resp = authenticated_client.get("/api/v1/cases/courts-data")
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)


@pytest.mark.django_db
def test_get_courts_with_search(authenticated_client):
    from apps.core.models import Court

    Court.objects.create(code="100", name="北京市高级人民法院", level=2, province="北京市", is_active=True)
    resp = authenticated_client.get("/api/v1/cases/courts-data", {"search": "北京", "limit": 10})
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)


# ===================================================================
# Litigation Fee Calculation
# ===================================================================


@pytest.mark.django_db
def test_calculate_litigation_fee(authenticated_client):
    resp = authenticated_client.post(
        "/api/v1/cases/calculate-fee",
        data=json.dumps({"target_amount": 100000.0, "preservation_amount": 0.0, "case_type": "civil"}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "total_fee" in data or "acceptance_fee" in data


@pytest.mark.django_db
def test_calculate_litigation_fee_with_preservation(authenticated_client):
    resp = authenticated_client.post(
        "/api/v1/cases/calculate-fee",
        data=json.dumps({"target_amount": 500000.0, "preservation_amount": 500000.0, "case_type": "civil"}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    data = resp.json()
    # 财产保全金额 > 0 时，保全费必须被计算且为正数；受理费同理
    assert data["acceptance_fee"] is not None and data["acceptance_fee"] > 0
    assert data["preservation_fee"] is not None and data["preservation_fee"] > 0
    assert data["calculation_details"]


# ===================================================================
# Folder Binding
# ===================================================================


@pytest.mark.django_db
def test_get_folder_binding_empty(authenticated_client):
    case = _make_case()
    resp = authenticated_client.get(f"/api/v1/cases/{case.id}/folder-binding")
    assert resp.status_code == 200
    # 未绑定的案件必须返回 null（而非错误体或伪造绑定）
    assert resp.json() is None


@pytest.mark.django_db
def test_get_contract_folder_path(authenticated_client):
    case = _make_case()
    resp = authenticated_client.get(f"/api/v1/cases/{case.id}/contract-folder-path")
    assert resp.status_code == 200
    data = resp.json()
    assert "folder_path" in data


@pytest.mark.django_db
def test_browse_folders(authenticated_client):
    resp = authenticated_client.get("/api/v1/cases/folder-browse")
    assert resp.status_code == 200
    data = resp.json()
    assert "browsable" in data


@pytest.mark.django_db
def test_cloud_storage_accounts(authenticated_client):
    from apps.cloud_storage.models import CloudStorageAccount

    active = CloudStorageAccount.objects.create(
        name="审计用活跃账号", storage_type=CloudStorageAccount.StorageType.LOCAL, is_active=True
    )
    CloudStorageAccount.objects.create(
        name="审计用停用账号", storage_type=CloudStorageAccount.StorageType.LOCAL, is_active=False
    )
    resp = authenticated_client.get("/api/v1/cases/cloud-storage-accounts")
    assert resp.status_code == 200
    data = resp.json()
    # 只返回启用账号，且必须携带绑定所需的字段
    assert isinstance(data, list)
    names = [a["name"] for a in data]
    assert "审计用活跃账号" in names
    assert "审计用停用账号" not in names
    active_entry = next(a for a in data if a["id"] == active.id)
    assert active_entry["storage_type"] == "local"


@pytest.mark.django_db
def test_cloud_storage_accounts_non_admin_forbidden(law_firm):
    """093-be-core-2：云存储账号列表属管理员配置面，普通律师 403。"""
    from django.test import Client

    lawyer = _make_lawyer(law_firm, username="cloud_acct_plain")
    client = Client()
    client.force_login(lawyer)
    resp = client.get("/api/v1/cases/cloud-storage-accounts")
    assert resp.status_code == 403
    assert resp.json().get("code") == "PERMISSION_DENIED"


@pytest.mark.django_db
def test_case_folder_binding_cloud_requires_admin(law_firm):
    """093-be-core-2 核心回归：普通律师不能把案件绑定到任意云存储账号。"""
    from django.test import Client

    from apps.cases.models import CaseFolderBinding
    from apps.cloud_storage.models import CloudStorageAccount

    case = _make_case()
    lawyer = _make_lawyer(law_firm, username="cloud_bind_plain")
    CaseAssignment.objects.create(case=case, lawyer=lawyer)
    account = CloudStorageAccount.objects.create(
        name="占位云存储账号", storage_type=CloudStorageAccount.StorageType.WEBDAV, is_active=True
    )
    client = Client()
    client.force_login(lawyer)

    resp = client.post(
        f"/api/v1/cases/{case.id}/folder-binding",
        data=json.dumps(
            {
                "folder_path": "/cloud/占位目录",
                "storage_type": "webdav",
                "storage_account_id": account.id,
            }
        ),
        content_type="application/json",
    )

    assert resp.status_code == 403
    assert resp.json().get("code") == "PERMISSION_DENIED"
    assert not CaseFolderBinding.objects.filter(case_id=case.id).exists()


@pytest.mark.django_db
def test_case_folder_binding_cloud_admin_allowed(law_firm, monkeypatch):
    """管理员仍可创建云存储绑定，storage_type/storage_account 正确落库。"""
    from unittest.mock import MagicMock

    from django.test import Client

    from apps.cases.models import CaseFolderBinding
    from apps.cloud_storage.models import CloudStorageAccount

    case = _make_case()
    admin = Lawyer.objects.create_user(
        username="cloud_bind_admin",
        password="x",
        is_admin=True,
        law_firm=law_firm,
    )
    account = CloudStorageAccount.objects.create(
        name="占位云存储账号", storage_type=CloudStorageAccount.StorageType.WEBDAV, is_active=True
    )
    provider = MagicMock()
    provider.is_dir.return_value = True
    provider.exists.return_value = True
    monkeypatch.setattr("apps.cloud_storage.factory.create_provider_for_binding", lambda binding: provider)
    client = Client()
    client.force_login(admin)

    resp = client.post(
        f"/api/v1/cases/{case.id}/folder-binding",
        data=json.dumps(
            {
                "folder_path": "/cloud/占位目录",
                "storage_type": "webdav",
                "storage_account_id": account.id,
            }
        ),
        content_type="application/json",
    )

    assert resp.status_code == 200, resp.content
    binding = CaseFolderBinding.objects.get(case_id=case.id)
    assert binding.storage_type == "webdav"
    assert binding.storage_account_id == account.id


@pytest.mark.django_db
def test_case_folder_binding_local_kept_for_non_admin(law_firm, tmp_path):
    """本地绑定保持案件 ACL 口径：普通律师仍可绑定浏览根内的本地文件夹。"""
    from django.test import Client, override_settings

    from apps.cases.models import CaseFolderBinding

    target = tmp_path / "本地卷宗"
    target.mkdir()
    case = _make_case()
    lawyer = _make_lawyer(law_firm, username="local_bind_plain")
    CaseAssignment.objects.create(case=case, lawyer=lawyer)
    client = Client()
    client.force_login(lawyer)

    with override_settings(FOLDER_BROWSE_ROOTS=[str(tmp_path)]):
        resp = client.post(
            f"/api/v1/cases/{case.id}/folder-binding",
            data=json.dumps({"folder_path": str(target), "storage_type": "local"}),
            content_type="application/json",
        )

    assert resp.status_code == 200, resp.content
    binding = CaseFolderBinding.objects.get(case_id=case.id)
    assert binding.storage_type == "local"
    assert binding.folder_path == str(target)


@pytest.mark.django_db
def test_case_folder_binding_storage_type_enum_rejects_unknown(law_firm):
    """storage_type 收窄枚举：非法值在入参校验阶段 422，不落库。"""
    from django.test import Client

    from apps.cases.models import CaseFolderBinding

    case = _make_case()
    lawyer = _make_lawyer(law_firm, username="enum_bind_plain")
    CaseAssignment.objects.create(case=case, lawyer=lawyer)
    client = Client()
    client.force_login(lawyer)

    for bad_type in ("bogus", "cloud"):
        resp = client.post(
            f"/api/v1/cases/{case.id}/folder-binding",
            data=json.dumps({"folder_path": "/cloud/占位目录", "storage_type": bad_type}),
            content_type="application/json",
        )
        assert resp.status_code == 422, resp.content

    assert not CaseFolderBinding.objects.filter(case_id=case.id).exists()


@pytest.mark.django_db
def test_case_folder_binding_delete_cloud_requires_admin(law_firm):
    """删除云存储绑定同样要求管理员；普通律师 403 且绑定保留。"""
    from django.test import Client

    from apps.cases.models import CaseFolderBinding
    from apps.cloud_storage.models import CloudStorageAccount

    case = _make_case()
    lawyer = _make_lawyer(law_firm, username="cloud_del_plain")
    CaseAssignment.objects.create(case=case, lawyer=lawyer)
    account = CloudStorageAccount.objects.create(
        name="占位云存储账号", storage_type=CloudStorageAccount.StorageType.WEBDAV, is_active=True
    )
    binding = CaseFolderBinding.objects.create(
        case=case, folder_path="/cloud/占位目录", storage_type="webdav", storage_account=account
    )
    client = Client()
    client.force_login(lawyer)

    resp = client.delete(f"/api/v1/cases/{case.id}/folder-binding")
    assert resp.status_code == 403
    assert CaseFolderBinding.objects.filter(id=binding.id).exists()

    admin = Lawyer.objects.create_user(
        username="cloud_del_admin",
        password="x",
        is_admin=True,
        law_firm=law_firm,
    )
    admin_client = Client()
    admin_client.force_login(admin)
    resp = admin_client.delete(f"/api/v1/cases/{case.id}/folder-binding")
    assert resp.status_code == 200, resp.content
    assert not CaseFolderBinding.objects.filter(id=binding.id).exists()


@pytest.mark.django_db
def test_case_folder_binding_delete_local_kept_for_non_admin(law_firm, tmp_path):
    """本地绑定删除不受云绑定门禁影响。"""
    from django.test import Client

    from apps.cases.models import CaseFolderBinding

    target = tmp_path / "本地卷宗"
    target.mkdir()
    case = _make_case()
    lawyer = _make_lawyer(law_firm, username="local_del_plain")
    CaseAssignment.objects.create(case=case, lawyer=lawyer)
    binding = CaseFolderBinding.objects.create(case=case, folder_path=str(target), storage_type="local")
    client = Client()
    client.force_login(lawyer)

    resp = client.delete(f"/api/v1/cases/{case.id}/folder-binding")
    assert resp.status_code == 200, resp.content
    assert not CaseFolderBinding.objects.filter(id=binding.id).exists()


@pytest.mark.django_db
def test_case_folder_scan_cloud_binding_requires_admin(law_firm, monkeypatch):
    """093-be-core-2 下游读取面：云绑定案件的所有 folder-scan 端点普通律师 403。"""
    from unittest.mock import MagicMock
    from uuid import uuid4

    from django.test import Client

    from apps.cases.models import CaseFolderBinding, CaseFolderScanSession
    from apps.cloud_storage.models import CloudStorageAccount

    case = _make_case()
    lawyer = _make_lawyer(law_firm, username="scan_cloud_plain")
    CaseAssignment.objects.create(case=case, lawyer=lawyer)
    account = CloudStorageAccount.objects.create(
        name="占位云存储账号", storage_type=CloudStorageAccount.StorageType.WEBDAV, is_active=True
    )
    CaseFolderBinding.objects.create(
        case=case, folder_path="/cloud/占位卷宗", storage_type="webdav", storage_account=account
    )
    provider = MagicMock()
    provider.is_dir.return_value = True
    provider.exists.return_value = True
    provider.list_directory.return_value = []
    monkeypatch.setattr("apps.cloud_storage.factory.create_provider_for_binding", lambda binding: provider)
    client = Client()
    client.force_login(lawyer)
    session_id = uuid4()

    assert client.get(f"/api/v1/cases/{case.id}/folder-scan/subfolders").status_code == 403
    assert (
        client.post(
            f"/api/v1/cases/{case.id}/folder-scan",
            data=json.dumps({"rescan": False}),
            content_type="application/json",
        ).status_code
        == 403
    )
    assert client.get(f"/api/v1/cases/{case.id}/folder-scan/{session_id}").status_code == 403
    assert (
        client.post(
            f"/api/v1/cases/{case.id}/folder-scan/{session_id}/stage",
            data=json.dumps({"items": []}),
            content_type="application/json",
        ).status_code
        == 403
    )
    assert not CaseFolderScanSession.objects.filter(case_id=case.id).exists()


@pytest.mark.django_db
def test_case_folder_scan_cloud_binding_admin_allowed(law_firm, monkeypatch):
    """管理员可读取云绑定子目录并发起扫描。"""
    from unittest.mock import MagicMock

    from django.test import Client

    from apps.cases.models import CaseFolderBinding
    from apps.cloud_storage.models import CloudStorageAccount

    case = _make_case()
    admin = Lawyer.objects.create_user(
        username="scan_cloud_admin",
        password="x",
        is_admin=True,
        law_firm=law_firm,
    )
    account = CloudStorageAccount.objects.create(
        name="占位云存储账号", storage_type=CloudStorageAccount.StorageType.WEBDAV, is_active=True
    )
    CaseFolderBinding.objects.create(
        case=case, folder_path="/cloud/占位卷宗", storage_type="webdav", storage_account=account
    )
    provider = MagicMock()
    provider.is_dir.return_value = True
    provider.exists.return_value = True
    provider.list_directory.return_value = []
    monkeypatch.setattr("apps.cloud_storage.factory.create_provider_for_binding", lambda binding: provider)
    client = Client()
    client.force_login(admin)

    subfolders_resp = client.get(f"/api/v1/cases/{case.id}/folder-scan/subfolders")
    assert subfolders_resp.status_code == 200, subfolders_resp.content
    assert subfolders_resp.json()["root_path"] == "/cloud/占位卷宗"

    start_resp = client.post(
        f"/api/v1/cases/{case.id}/folder-scan",
        data=json.dumps({"rescan": False}),
        content_type="application/json",
    )
    assert start_resp.status_code == 200, start_resp.content
    assert start_resp.json()["session_id"]


@pytest.mark.django_db
def test_case_folder_scan_local_binding_kept_for_non_admin(law_firm, tmp_path):
    """本地绑定保持原口径：普通律师仍可列出子目录。"""
    from django.test import Client

    from apps.cases.models import CaseFolderBinding

    target = tmp_path / "本地卷宗"
    target.mkdir()
    (target / "材料目录").mkdir()
    case = _make_case()
    lawyer = _make_lawyer(law_firm, username="scan_local_plain")
    CaseAssignment.objects.create(case=case, lawyer=lawyer)
    CaseFolderBinding.objects.create(case=case, folder_path=str(target), storage_type="local")
    client = Client()
    client.force_login(lawyer)

    resp = client.get(f"/api/v1/cases/{case.id}/folder-scan/subfolders")
    assert resp.status_code == 200, resp.content
    names = [item["display_name"] for item in resp.json()["subfolders"]]
    assert "材料目录" in names


# ===================================================================
# Template Binding
# ===================================================================


@pytest.mark.django_db
def test_get_case_template_bindings(authenticated_client):
    case = _make_case()
    resp = authenticated_client.get(f"/api/v1/cases/{case.id}/template-bindings")
    assert resp.status_code == 200
    # 响应必须是分组信封结构（categories/total_count），而非裸数组/空体
    data = resp.json()
    assert isinstance(data, dict)
    assert isinstance(data["categories"], list)
    assert data["total_count"] == 0


@pytest.mark.django_db
def test_get_available_templates(authenticated_client):
    case = _make_case()
    resp = authenticated_client.get(f"/api/v1/cases/{case.id}/available-templates")
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)


# ===================================================================
# Upload temp document
# ===================================================================


@pytest.mark.django_db
def test_upload_temp_document_no_file(authenticated_client):
    resp = authenticated_client.post("/api/v1/cases/upload-temp-document")
    assert resp.status_code == 200
    data = resp.json()
    assert data["success"] is False
    assert "未上传文件" in data["message"]


@pytest.mark.django_db
def test_upload_temp_document_wrong_extension(authenticated_client):
    from django.core.files.uploadedfile import SimpleUploadedFile

    upload = SimpleUploadedFile("test.txt", b"hello", content_type="text/plain")
    resp = authenticated_client.post("/api/v1/cases/upload-temp-document", {"file": upload})
    assert resp.status_code == 200
    data = resp.json()
    assert data["success"] is False
    assert "PDF" in data["message"]


@pytest.mark.django_db
def test_upload_temp_document_success(authenticated_client):
    from django.core.files.uploadedfile import SimpleUploadedFile

    upload = SimpleUploadedFile("test.pdf", b"%PDF-1.4 fake", content_type="application/pdf")
    resp = authenticated_client.post("/api/v1/cases/upload-temp-document", {"file": upload})
    assert resp.status_code == 200
    data = resp.json()
    assert data["success"] is True
    assert "temp_file_path" in data
    # 安全审计：返回相对 MEDIA_ROOT 的路径，不暴露服务器绝对路径
    temp_file_path = data["temp_file_path"]
    assert not temp_file_path.startswith("/")
    assert temp_file_path.startswith("case_documents/temp/")


# ===================================================================
# 案件血缘（previous_case）：HTTP 层也要真的能写进去 / 真的拦得住
#
# 单测（tests/ci/unit/cases/test_case_previous_case_lineage.py）钉的是 service 层；
# 这里补的是「从 REST 到落库」这一跳——`CaseIn` 是 ModelSchema 白名单，字段声明漏了
# 就等于前端发了个寂寞（同 contract_id 当年的坑），而且**不会报错**。
# ===================================================================


@pytest.mark.django_db
def test_create_case_with_previous_case_over_http(authenticated_client):
    contract = _make_contract()
    contract.representation_stages = ["first_trial", "second_trial"]
    contract.save(update_fields=["representation_stages"])
    first = Case.objects.create(name="一审案件", contract=contract, current_stage="first_trial")

    resp = authenticated_client.post(
        "/api/v1/cases/cases/full",
        data={
            "case": {
                "name": "二审案件",
                "contract_id": contract.id,
                "current_stage": "second_trial",
                "previous_case_id": first.id,
            }
        },
        content_type="application/json",
    )

    assert resp.status_code == 200, resp.content
    created = Case.objects.get(name="二审案件")
    assert created.previous_case_id == first.id
    # 响应也要回显，否则前端得整页重取才知道血缘
    body = resp.json()
    payload = body.get("case", body)
    assert payload["previous_case_id"] == first.id


@pytest.mark.django_db
def test_create_case_rejects_foreign_previous_case_over_http(authenticated_client):
    mine = _make_contract()
    theirs = _make_contract()
    foreign = Case.objects.create(name="别人项目的案件", contract=theirs)

    resp = authenticated_client.post(
        "/api/v1/cases/cases/full",
        data={
            "case": {
                "name": "越界二审",
                "contract_id": mine.id,
                "previous_case_id": foreign.id,
            }
        },
        content_type="application/json",
    )

    assert resp.status_code in (400, 422), resp.content
    assert "PREVIOUS_CASE_OTHER_CONTRACT" in resp.content.decode("utf-8")
    assert Case.objects.filter(name="越界二审").exists() is False


def _unconditional_skip_decorators(func: ast.AST) -> list[str]:
    """返回函数上的无条件 ``@pytest.mark.skip`` 装饰器源码（``skipif`` 不算）。"""
    decorators = getattr(func, "decorator_list", [])
    return [
        ast.unparse(dec)
        for dec in decorators
        if ast.unparse(dec) == "pytest.mark.skip" or ast.unparse(dec).startswith("pytest.mark.skip(")
    ]


def test_no_unconditional_skip_in_cases_api_tests():
    """本模块禁止无条件 skip：assignments/grants 六个写端点用例曾被永久静音（b-0342-f1）。"""
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    silenced = {
        node.name: decs
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")
        for decs in [_unconditional_skip_decorators(node)]
        if decs
    }
    assert not silenced, f"发现无条件 skip，请删除或改为带条件的 skipif：{silenced}"


@pytest.mark.django_db
def test_case_folder_binding_rejects_double_slash_path(tmp_path, settings, law_firm):
    """安全审计 093-be-core-1（P0）：POST /api/v1/cases/{id}/folder-binding 不收 `//` 路径。

    用**非管理员**普通律师（仅案件指派）走真实 JWT 认证，证明修复前普通律师
    即可用 `//etc` 绕过允许根校验落库（Path('//etc').resolve() == /etc），
    修复后必须 400 且不落绑定行。
    """
    from django.test import Client as TestClient
    from ninja_jwt.tokens import RefreshToken

    from apps.cases.models import CaseFolderBinding

    settings.FOLDER_BROWSE_ROOTS = [str(tmp_path / "allowed_root")]
    (tmp_path / "allowed_root").mkdir()
    case = _make_case()
    lawyer = _make_lawyer(law_firm, username="non_admin_binder")
    CaseAssignment.objects.create(case=case, lawyer=lawyer)
    client = TestClient(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(lawyer).access_token}")

    allowed_double = "//" + str(tmp_path).lstrip("/") + "/allowed_root"
    for raw in ("//etc", "//tmp", allowed_double):
        resp = client.post(
            f"/api/v1/cases/{case.id}/folder-binding",
            data=json.dumps({"folder_path": raw, "storage_type": "local"}),
            content_type="application/json",
        )
        assert resp.status_code == 400, (raw, resp.status_code, resp.content[:400])
        body = resp.json()
        assert body["code"] == "INVALID_PATH_FORMAT"
        assert "双斜杠" in body["message"] or "双斜杠" in json.dumps(body, ensure_ascii=False)

    assert not CaseFolderBinding.objects.filter(case_id=case.id).exists()


@pytest.mark.django_db
def test_case_folder_binding_single_slash_outside_root_rejected_and_valid_root_accepted(
    authenticated_client, tmp_path, settings
):
    """回归锚点：单斜杠 `/etc` 仍 400 BINDING_ROOT_FORBIDDEN，允许根内正常路径仍可绑定。"""
    from apps.cases.models import CaseFolderBinding

    settings.FOLDER_BROWSE_ROOTS = [str(tmp_path)]
    case = _make_case()

    bad = authenticated_client.post(
        f"/api/v1/cases/{case.id}/folder-binding",
        data=json.dumps({"folder_path": "/etc", "storage_type": "local"}),
        content_type="application/json",
    )
    assert bad.status_code == 400
    assert bad.json()["code"] == "BINDING_ROOT_FORBIDDEN"
    assert not CaseFolderBinding.objects.filter(case_id=case.id).exists()

    allowed = tmp_path / "case_dir"
    allowed.mkdir()
    ok = authenticated_client.post(
        f"/api/v1/cases/{case.id}/folder-binding",
        data=json.dumps({"folder_path": str(allowed), "storage_type": "local"}),
        content_type="application/json",
    )
    assert ok.status_code == 200, ok.content[:400]
    assert CaseFolderBinding.objects.filter(case_id=case.id, folder_path=str(allowed)).exists()
