"""Invoice recognition API integration tests."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.automation.models.invoice_recognition import InvoiceRecognitionTask, InvoiceRecognitionTaskStatus

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _make_invoice_task(**kwargs):
    return InvoiceRecognitionTask.objects.create(
        name=kwargs.get("name", "测试发票任务"),
        status=kwargs.get("status", InvoiceRecognitionTaskStatus.PENDING),
    )


# ===================================================================
# Quick recognize
# ===================================================================


@pytest.mark.django_db
@patch("apps.invoice_recognition.api.invoice_recognition_api._get_quick_recognition_service")
def test_quick_recognize(mock_get_svc, authenticated_client):
    mock_result = MagicMock()
    mock_result.filename = "invoice.pdf"
    mock_result.success = True
    mock_result.data = MagicMock()
    mock_result.data.invoice_code = "123456"
    mock_result.data.invoice_number = "789012"
    mock_result.data.invoice_date = "2026-01-01"
    mock_result.data.amount = "1000.00"
    mock_result.data.tax_amount = "130.00"
    mock_result.data.total_amount = "1130.00"
    mock_result.data.buyer_name = "买方公司"
    mock_result.data.seller_name = "卖方公司"
    mock_result.data.project_name = "咨询服务"
    mock_result.data.category = "vat_special"
    mock_result.error = None

    mock_svc = MagicMock()
    mock_svc.recognize_files.return_value = [mock_result]
    mock_get_svc.return_value = mock_svc

    f = SimpleUploadedFile("invoice.pdf", b"fake pdf", content_type="application/pdf")
    resp = authenticated_client.post(
        "/api/v1/invoice-recognition/quick-recognize",
        {"files": f},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data["items"], list)
    assert len(data["items"]) == 1
    assert data["items"][0]["success"] is True
    assert data["total"] == 1
    assert data["page"] == 1
    assert data["total_pages"] == 1


# ===================================================================
# Upload invoices to task
# ===================================================================


@pytest.mark.django_db
@patch("apps.invoice_recognition.api.invoice_recognition_api._get_recognition_service")
def test_upload_invoices(mock_get_svc, authenticated_client):
    task = _make_invoice_task()

    mock_record = MagicMock()
    mock_record.id = 1
    mock_record.original_filename = "invoice.pdf"
    mock_record.status = "success"
    mock_record.invoice_code = "123456"
    mock_record.invoice_number = "789012"
    mock_record.is_duplicate = False
    mock_record.category = "vat_special"

    mock_svc = MagicMock()
    mock_svc.upload_and_recognize.return_value = [mock_record]
    mock_get_svc.return_value = mock_svc

    f = SimpleUploadedFile("invoice.pdf", b"fake pdf", content_type="application/pdf")
    resp = authenticated_client.post(
        f"/api/v1/invoice-recognition/{task.id}/upload",
        {"files": f},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data["items"], list)
    assert len(data["items"]) == 1
    assert data["total"] == 1
    assert data["page"] == 1
    assert data["page_size"] == 1
    assert data["total_pages"] == 1


# ===================================================================
# Task status
# ===================================================================


@pytest.mark.django_db
@patch("apps.invoice_recognition.api.invoice_recognition_api._get_recognition_service")
def test_get_task_status(mock_get_svc, authenticated_client):
    task = _make_invoice_task(status=InvoiceRecognitionTaskStatus.COMPLETED)

    mock_svc = MagicMock()
    mock_svc.get_task_status.return_value = {
        "task_id": task.id,
        "name": task.name,
        "status": "completed",
        "records": [],
    }
    mock_get_svc.return_value = mock_svc

    resp = authenticated_client.get(f"/api/v1/invoice-recognition/{task.id}/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "completed"


@pytest.mark.django_db
@patch("apps.invoice_recognition.api.invoice_recognition_api._get_recognition_service")
def test_get_task_status_not_found(mock_get_svc, authenticated_client):
    from django.core.exceptions import ObjectDoesNotExist

    mock_svc = MagicMock()
    mock_svc.get_task_status.side_effect = ObjectDoesNotExist("Task not found")
    mock_get_svc.return_value = mock_svc

    resp = authenticated_client.get("/api/v1/invoice-recognition/99999/status")
    assert resp.status_code == 404
    body = resp.json()
    assert body["code"] == "HTTP_ERROR"  # 通用 HTTP 错误信封
    assert body["message"]  # 有明确错误信息
    assert body["errors"] == {}  # 不泄露任务数据


@pytest.mark.django_db
def test_get_task_status_hides_task_owned_by_another_user(api_client, db):
    """非超管读别人的任务按不存在处理（超管客户端跳过 created_by 过滤，故另起非超管登录）."""
    from apps.invoice_recognition.models import InvoiceRecognitionTask as IrTask
    from apps.testing.factories import LawyerFactory

    owner, intruder = LawyerFactory(), LawyerFactory()
    task = IrTask.objects.create(name="归属测试任务", created_by=owner)
    api_client.force_login(intruder)
    assert api_client.get(f"/api/v1/invoice-recognition/{task.id}/status").status_code == 404
    api_client.force_login(owner)
    assert api_client.get(f"/api/v1/invoice-recognition/{task.id}/status").status_code == 200


# ===================================================================
# Download
# ===================================================================


@pytest.mark.django_db
@patch("apps.invoice_recognition.api.invoice_recognition_api._get_download_service")
def test_download_invoices_all(mock_get_svc, authenticated_client):
    task = _make_invoice_task(status=InvoiceRecognitionTaskStatus.COMPLETED)

    mock_svc = MagicMock()
    mock_svc.download_all.return_value = (b"fake zip data", "invoices.zip")
    mock_get_svc.return_value = mock_svc

    resp = authenticated_client.get(f"/api/v1/invoice-recognition/{task.id}/download?scope=all&fmt=zip")
    assert resp.status_code == 200
    assert resp["Content-Disposition"].startswith("attachment")


# ===================================================================
# Delete a single record（剔除不属于本次报销的票）
# ===================================================================


def _make_ir_task(name: str = "删除测试任务") -> Any:
    """建任务要用 *invoice_recognition* 侧的表模型。

    本 app 与 ``apps.automation.models.invoice_recognition`` 是同一张表的两套
    模型类（后者 managed、前者 managed=False），FK 只能跨同类赋值——用错类
    会得到 ``ValueError: must be a "InvoiceRecognitionTask" instance``。
    """
    from apps.invoice_recognition.models import InvoiceRecognitionTask, InvoiceRecognitionTaskStatus

    return InvoiceRecognitionTask.objects.create(name=name, status=InvoiceRecognitionTaskStatus.PENDING)


@pytest.mark.django_db(transaction=True)
def test_delete_invoice_record(authenticated_client, tmp_path, settings):
    """删单张发票：库里的记录消失、原件文件也删掉，其余记录不受影响。"""
    from decimal import Decimal

    from apps.invoice_recognition.models import InvoiceRecord

    settings.MEDIA_ROOT = tmp_path
    (tmp_path / "automation" / "invoices").mkdir(parents=True)
    kept_file = tmp_path / "automation" / "invoices" / "keep.pdf"
    kept_file.write_bytes(b"keep")
    doomed_file = tmp_path / "automation" / "invoices" / "doomed.pdf"
    doomed_file.write_bytes(b"doomed")

    task = _make_ir_task()
    kept = InvoiceRecord.objects.create(
        task=task,
        file_path="automation/invoices/keep.pdf",
        original_filename="keep.pdf",
        status="success",
        total_amount=Decimal("100.00"),
    )
    doomed = InvoiceRecord.objects.create(
        task=task,
        file_path="automation/invoices/doomed.pdf",
        original_filename="doomed.pdf",
        status="success",
        total_amount=Decimal("10.00"),
    )

    resp = authenticated_client.delete(f"/api/v1/invoice-recognition/{task.id}/records/{doomed.id}")

    assert resp.status_code == 200
    assert resp.json()["success"] is True
    assert not InvoiceRecord.objects.filter(pk=doomed.id).exists()
    assert InvoiceRecord.objects.filter(pk=kept.id).exists()
    assert not doomed_file.exists()  # 原件一并删除，不留孤儿文件
    assert kept_file.exists()


@pytest.mark.django_db(transaction=True)
def test_delete_invoice_record_clears_dangling_duplicate_reference(authenticated_client, tmp_path, settings):
    """删掉「重复判定基准」时，指向它的 duplicate_of_id 一并清空，不留悬空 ID。"""
    from apps.invoice_recognition.models import InvoiceRecord

    settings.MEDIA_ROOT = tmp_path
    task = _make_ir_task("删除基准任务")
    origin = InvoiceRecord.objects.create(task=task, file_path="", original_filename="origin.pdf", status="success")
    dup = InvoiceRecord.objects.create(
        task=task,
        file_path="",
        original_filename="dup.pdf",
        status="success",
        is_duplicate=True,
        duplicate_of_id=origin.id,
    )

    resp = authenticated_client.delete(f"/api/v1/invoice-recognition/{task.id}/records/{origin.id}")

    assert resp.status_code == 200
    dup.refresh_from_db()
    assert dup.duplicate_of_id is None
    assert dup.is_duplicate is True  # 重复标记保留，只是没有基准可指了


@pytest.mark.django_db(transaction=True)
def test_delete_invoice_record_missing_returns_404(authenticated_client):
    from apps.invoice_recognition.models import InvoiceRecord

    task = _make_ir_task()
    kept = InvoiceRecord.objects.create(task=task, file_path="", original_filename="kept.pdf", status="success")

    resp = authenticated_client.delete(f"/api/v1/invoice-recognition/{task.id}/records/999999")

    assert resp.status_code == 404
    assert "不存在" in resp.json()["message"]
    assert InvoiceRecord.objects.filter(pk=kept.id).exists()


@pytest.mark.django_db(transaction=True)
def test_delete_invoice_record_cannot_cross_task(authenticated_client):
    """别的任务下的记录不能被本任务路径删掉（越权防线）。"""
    from apps.invoice_recognition.models import InvoiceRecord

    task_a = _make_ir_task(name="任务A")
    task_b = _make_ir_task(name="任务B")
    foreign = InvoiceRecord.objects.create(
        task=task_b,
        file_path="",
        original_filename="foreign.pdf",
        status="success",
    )

    resp = authenticated_client.delete(f"/api/v1/invoice-recognition/{task_a.id}/records/{foreign.id}")

    assert resp.status_code == 404
    assert InvoiceRecord.objects.filter(pk=foreign.id).exists()


# ===================================================================
# 单张发票预览（任务页内看原件）
# ===================================================================


def _make_record_with_file(task: Any, settings: Any, tmp_path: Any, *, rel: str, filename: str, data: bytes) -> Any:
    from apps.invoice_recognition.models import InvoiceRecord

    settings.MEDIA_ROOT = tmp_path
    stored = tmp_path / rel
    stored.parent.mkdir(parents=True, exist_ok=True)
    stored.write_bytes(data)
    return InvoiceRecord.objects.create(task=task, file_path=rel, original_filename=filename, status="success")


@pytest.mark.django_db
def test_preview_single_pdf_is_inline(authenticated_client, tmp_path, settings):
    task = _make_ir_task("预览PDF")
    record = _make_record_with_file(
        task, settings, tmp_path, rel="automation/invoices/p1.pdf", filename="酒店发票.pdf", data=b"%PDF-1.4 fake"
    )

    resp = authenticated_client.get(f"/api/v1/invoice-recognition/{task.id}/preview?invoice_id={record.id}")

    assert resp.status_code == 200
    assert resp["Content-Type"] == "application/pdf"
    # inline 才能让浏览器内嵌显示；attachment 会直接弹下载
    assert resp["Content-Disposition"].startswith("inline")
    assert resp["X-Content-Type-Options"] == "nosniff"
    assert b"".join(resp.streaming_content) == b"%PDF-1.4 fake"


@pytest.mark.django_db
def test_preview_single_pdf_supports_range(authenticated_client, tmp_path, settings):
    """浏览器内置 PDF 阅读器先发 Range 探测，必须回 206 而不是整份 200。"""
    task = _make_ir_task("预览Range")
    record = _make_record_with_file(
        task, settings, tmp_path, rel="automation/invoices/p2.pdf", filename="行程单.pdf", data=b"0123456789"
    )

    resp = authenticated_client.get(
        f"/api/v1/invoice-recognition/{task.id}/preview?invoice_id={record.id}",
        headers={"Range": "bytes=2-5"},
    )

    assert resp.status_code == 206
    assert resp["Content-Range"] == "bytes 2-5/10"
    assert b"".join(resp.streaming_content) == b"2345"


@pytest.mark.django_db
def test_preview_single_image_is_inline(authenticated_client, tmp_path, settings):
    task = _make_ir_task("预览图片")
    record = _make_record_with_file(
        task, settings, tmp_path, rel="automation/invoices/p3.png", filename="票.png", data=b"\x89PNG fake"
    )

    resp = authenticated_client.get(f"/api/v1/invoice-recognition/{task.id}/preview?invoice_id={record.id}")

    assert resp.status_code == 200
    assert resp["Content-Type"] == "image/png"
    assert resp["Content-Disposition"].startswith("inline")


@pytest.mark.django_db
def test_preview_unsupported_type_falls_back_to_attachment(authenticated_client, tmp_path, settings):
    """不在白名单里的格式不能 inline（同源执行脚本风险），转成附件下载。"""
    task = _make_ir_task("预览不支持的格式")
    record = _make_record_with_file(
        task, settings, tmp_path, rel="automation/invoices/p4.html", filename="伪装.html", data=b"<script>x</script>"
    )

    resp = authenticated_client.get(f"/api/v1/invoice-recognition/{task.id}/preview?invoice_id={record.id}")

    assert resp.status_code == 200
    assert resp["Content-Type"] == "application/octet-stream"
    assert resp["Content-Disposition"].startswith("attachment")


@pytest.mark.django_db
def test_preview_missing_file_returns_404(authenticated_client, tmp_path, settings):
    from apps.invoice_recognition.models import InvoiceRecord

    settings.MEDIA_ROOT = tmp_path
    task = _make_ir_task("预览丢件")
    record = InvoiceRecord.objects.create(
        task=task, file_path="automation/invoices/gone.pdf", original_filename="gone.pdf", status="success"
    )

    resp = authenticated_client.get(f"/api/v1/invoice-recognition/{task.id}/preview?invoice_id={record.id}")

    assert resp.status_code == 404
    assert "不存在" in resp.json()["message"]


@pytest.mark.django_db
def test_preview_other_task_returns_404(authenticated_client, tmp_path, settings):
    from apps.invoice_recognition.models import InvoiceRecord

    task_a = _make_ir_task("预览任务A")
    task_b = _make_ir_task("预览任务B")
    record = _make_record_with_file(
        task_b, settings, tmp_path, rel="automation/invoices/p5.pdf", filename="别的任务.pdf", data=b"%PDF"
    )

    resp = authenticated_client.get(f"/api/v1/invoice-recognition/{task_a.id}/preview?invoice_id={record.id}")

    assert resp.status_code == 404
    assert "不存在" in resp.json()["message"]
    # 越权拿不到内容：既没 inline 也没把字节吐出去，原记录也还在
    assert "Content-Disposition" not in resp
    assert InvoiceRecord.objects.filter(pk=record.id).exists()


@pytest.mark.django_db(transaction=True)
def test_delete_invoice_record_drops_it_from_every_total(authenticated_client, tmp_path, settings):
    """删除必须"剔除统计"：总额、分组小计、状态列表里都不再算它。

    现场语义（任务 14 这类报销单）：删掉一张不属于本次报销的票 = 这张票既不该
    出现在明细里，也不该再进"非重复发票总金额 / 分组小计 / 中文大写"。
    任务表本身不存合计（都是现算的 aggregate），这里把三层都钉住。
    """
    from decimal import Decimal
    from unittest.mock import MagicMock

    from apps.invoice_recognition.models import InvoiceRecord
    from apps.invoice_recognition.services.invoice_recognition_service import InvoiceRecognitionService

    settings.MEDIA_ROOT = tmp_path
    task = _make_ir_task("统计剔除任务")
    kept = InvoiceRecord.objects.create(
        task=task,
        file_path="",
        original_filename="留下.pdf",
        project_name="差旅费",
        status="success",
        total_amount=Decimal("1000.00"),
    )
    doomed = InvoiceRecord.objects.create(
        task=task,
        file_path="",
        original_filename="剔掉.pdf",
        project_name="差旅费",
        status="success",
        total_amount=Decimal("200.00"),
    )
    service = InvoiceRecognitionService(ocr_service=MagicMock(), pdf_extractor=MagicMock(), parser=MagicMock())

    assert service.get_total_amount(task.id) == Decimal("1200.00")
    grouped_before = service.get_grouped_records(task.id)
    assert grouped_before["total"] == Decimal("1200.00")
    assert grouped_before["groups"][0]["subtotal"] == Decimal("1200.00")

    resp = authenticated_client.delete(f"/api/v1/invoice-recognition/{task.id}/records/{doomed.id}")
    assert resp.status_code == 200

    # 1) 任务级非重复总额
    assert service.get_total_amount(task.id) == Decimal("1000.00")
    # 2) 分组小计（同一项目名下少了一张）
    grouped_after = service.get_grouped_records(task.id)
    assert grouped_after["total"] == Decimal("1000.00")
    assert len(grouped_after["groups"]) == 1
    assert grouped_after["groups"][0]["subtotal"] == Decimal("1000.00")
    # 3) 页面/接口用的明细列表
    status = authenticated_client.get(f"/api/v1/invoice-recognition/{task.id}/status").json()
    ids = [r["id"] for r in status["records"]]
    assert ids == [kept.id]
    # 4) 任务列表页的「发票数量 / 非重复总金额」（annotate 现算）
    from apps.organization.models import Lawyer

    # 不需要密码：force_login 只认会话，create_superuser 会落 unusable password
    staff = Lawyer.objects.create_superuser(username="ir_totals_admin")
    authenticated_client.force_login(staff)
    listing = authenticated_client.get("/admin/invoice_recognition/invoicerecognitiontask/")
    assert listing.status_code == 200
    html = listing.content.decode("utf-8")
    assert "¥1000.00" in html
    assert "¥1200.00" not in html


# ===================================================================
# 费用科目自动分类（服务端下发 expense_subject + 有效分组配置）
# ===================================================================


def _make_record(task: Any, *, project_name: str, seller_name: str = "", amount: str = "100.00") -> Any:
    from decimal import Decimal

    from apps.invoice_recognition.models import InvoiceRecord

    return InvoiceRecord.objects.create(
        task=task,
        file_path="",
        original_filename=f"{project_name or 'x'}.pdf",
        project_name=project_name,
        seller_name=seller_name,
        status="success",
        total_amount=Decimal(amount),
    )


@pytest.mark.django_db
def test_status_payload_carries_expense_subject(authenticated_client):
    """任务页靠 /status 里的 expense_subject 自动分组：碎键各归各的科目。"""
    from apps.invoice_recognition.services.invoice_recognition_service import reset_subject_map_cache

    reset_subject_map_cache()
    task = _make_ir_task("科目任务")
    _make_record(task, project_name="机票款")
    _make_record(task, project_name="餐饮费")
    _make_record(task, project_name="*汽油*95号")
    _make_record(task, project_name="男衬衫")  # 认不出 → None，不硬塞
    _make_record(task, project_name="", seller_name="佛山市某餐饮服务有限公司")  # 项目名缺失 → 销方兜底

    data = authenticated_client.get(f"/api/v1/invoice-recognition/{task.id}/status").json()
    subjects = {record["project_key"]: record["expense_subject"] for record in data["records"]}

    assert subjects["机票款"] == "差旅费"
    assert subjects["餐饮费"] == "餐饮费"
    assert subjects["*汽油*95号"] == "汽油费"
    assert subjects["男衬衫"] is None
    assert subjects["other"] == "餐饮费"  # key 落到类目，科目由销方名判定


@pytest.mark.django_db
def test_status_uses_learned_mapping_from_past_tasks(authenticated_client):
    """历史任务里手调过的分组要变成下一次的默认（学习复用）。"""
    from apps.invoice_recognition.services.invoice_recognition_service import reset_subject_map_cache

    old = _make_ir_task("上一单")
    old.merge_config = [{"id": "男衬衫", "name": "员工福利", "keys": ["男衬衫"]}]
    old.save(update_fields=["merge_config"])
    reset_subject_map_cache()

    task = _make_ir_task("这一单")
    _make_record(task, project_name="男衬衫")

    data = authenticated_client.get(f"/api/v1/invoice-recognition/{task.id}/status").json()

    assert data["records"][0]["expense_subject"] == "员工福利"


@pytest.mark.django_db
def test_effective_merge_config_fills_new_keys_into_existing_subject_group():
    """任务页首屏配置：已保存配置原样保留，新 key 自动并进同名科目组。"""
    from unittest.mock import MagicMock

    from apps.invoice_recognition.services.invoice_recognition_service import (
        InvoiceRecognitionService,
        reset_subject_map_cache,
    )

    reset_subject_map_cache()
    task = _make_ir_task("有效配置")
    task.merge_config = [{"id": "餐费", "name": "餐饮费", "keys": ["餐费"]}]
    task.save(update_fields=["merge_config"])
    _make_record(task, project_name="餐费")
    _make_record(task, project_name="餐饮服务")  # 新变体，用户还没调过
    _make_record(task, project_name="机票款")

    service = InvoiceRecognitionService(ocr_service=MagicMock(), pdf_extractor=MagicMock(), parser=MagicMock())
    config = service.get_effective_merge_config(task.id)

    names = {group["name"]: group["keys"] for group in config}
    assert names["餐饮费"] == ["餐费", "餐饮服务"]
    assert names["差旅费"] == ["机票款"]
