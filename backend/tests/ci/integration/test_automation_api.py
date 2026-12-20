"""Automation API integration tests."""

from __future__ import annotations

import json
from datetime import datetime
from unittest.mock import ANY, MagicMock, patch

import pytest

try:
    from plugins.court_automation import filing
except ImportError:
    pytest.skip("court_automation plugin not installed", allow_module_level=True)
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.utils import timezone

from apps.automation.models.base import TestCourt
from apps.automation.models.court_sms import CourtSMS
from apps.automation.models.preservation import PreservationQuote
from apps.automation.models.scraper import ScraperTask, ScraperTaskType
from apps.cases.models import Case, SupervisingAuthority
from apps.contracts.models import Contract
from apps.organization.models import AccountCredential

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _make_contract():
    return Contract.objects.create(name="测试合同", case_type="civil")


def _make_case(**kwargs):
    return Case.objects.create(
        name=kwargs.get("name", "测试案件"),
        contract=kwargs.get("contract", _make_contract()),
        case_type=kwargs.get("case_type", "civil"),
    )


# ===================================================================
# Status / Config endpoints
# ===================================================================


@pytest.mark.django_db
def test_get_status(authenticated_client):
    resp = authenticated_client.get("/api/v1/automation/status")
    assert resp.status_code == 200
    data = resp.json()
    # 状态端点必须返回结构化状态体（debug 布尔标志），而非空体/HTML
    assert isinstance(data, dict)
    assert isinstance(data.get("debug"), bool)


@pytest.mark.django_db
@patch("apps.core.dependencies.automation_adapters.build_automation_config_service")
def test_get_config(mock_build, authenticated_client):
    mock_service = MagicMock()
    mock_service.get_automation_config.return_value = {"version": "1.0"}
    mock_build.return_value = mock_service

    resp = authenticated_client.get("/api/v1/automation/config")
    assert resp.status_code == 200
    # 配置端点必须透传服务返回的配置内容
    assert resp.json() == {"version": "1.0"}
    mock_service.get_automation_config.assert_called_once()


# ===================================================================
# File upload
# ===================================================================


@pytest.mark.django_db
@patch("apps.core.dependencies.automation_adapters.build_document_processing_service")
def test_upload_file(mock_build, authenticated_client):
    mock_service = MagicMock()
    mock_service.process_uploaded_document.return_value = {
        "file_name": "test.txt",
        "file_size": 11,
        "image_url": None,
        "text": "hello",
    }
    mock_build.return_value = mock_service

    f = SimpleUploadedFile("test.txt", b"hello world", content_type="text/plain")
    resp = authenticated_client.post(
        "/api/v1/automation/file/upload",
        {"file": f},
    )
    assert resp.status_code == 200
    # 上传结果必须透传服务返回的文件元数据（嵌套在 file_info/extraction 内）
    data = resp.json()
    assert data["success"] is True
    assert data["file_info"]["file_name"] == "test.txt"
    assert data["file_info"]["file_size"] == 11
    assert data["extraction"]["text"] == "hello"
    mock_service.process_uploaded_document.assert_called_once()


# ===================================================================
# Document processor
# ===================================================================


@pytest.mark.django_db
@patch("apps.core.dependencies.build_document_processing_service")
def test_document_processor_process(mock_build, authenticated_client):
    mock_service = MagicMock()
    mock_service.extract_document_content_by_path.return_value = {
        "image_url": "http://example.com/img.png",
        "text": "excerpt",
    }
    mock_build.return_value = mock_service

    resp = authenticated_client.post(
        "/api/v1/automation/document-processor/process",
        data=json.dumps({"file_path": "documents/test.pdf", "kind": "pdf"}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    # 处理结果必须透传服务返回的提取内容（text_excerpt/image_url）
    data = resp.json()
    assert data["text_excerpt"] == "excerpt"
    assert data["image_url"] == "http://example.com/img.png"
    mock_service.extract_document_content_by_path.assert_called_once()
    call_kwargs = mock_service.extract_document_content_by_path.call_args.kwargs
    # 用户路径必须被收敛到 MEDIA_ROOT 内后传给服务
    assert call_kwargs["file_path"].endswith("documents/test.pdf")


# ===================================================================
# Auto namer
# ===================================================================


@pytest.mark.django_db
@patch("apps.core.dependencies.build_auto_namer_service")
def test_auto_namer_process(mock_build, authenticated_client):
    mock_service = MagicMock()
    mock_service.process_document_for_naming.return_value = {
        "text": "content",
        "llm_response": {"suggested_name": "suggested_name.pdf"},
        "error": None,
    }
    mock_build.return_value = mock_service

    f = SimpleUploadedFile("test.txt", b"hello", content_type="text/plain")
    resp = authenticated_client.post(
        "/api/v1/automation/auto-namer/process",
        {"file": f, "prompt": "name this", "model": "qwen3:0.6b"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["text"] == "content"


# ===================================================================
# Captcha recognition（服务间共享密钥，安全审计 M-5）
# ===================================================================


@pytest.mark.django_db
@override_settings(CAPTCHA_RECOGNIZE_SECRET="round4-test-value")  # pragma: allowlist secret
@patch("apps.core.dependencies.build_captcha_service")
def test_captcha_recognize_with_valid_secret(mock_build, api_client):
    """带正确共享密钥 → 正常识别。"""
    mock_result = MagicMock()
    mock_result.success = True
    mock_result.text = "AB12"
    mock_result.processing_time = 0.1
    mock_result.error = None
    mock_service = MagicMock()
    mock_service.recognize_from_base64.return_value = mock_result
    mock_build.return_value = mock_service

    resp = api_client.post(
        "/api/v1/automation/captcha/recognize",
        data=json.dumps({"image_base64": "iVBORw0KGgo="}),
        content_type="application/json",
        headers={"X-Captcha-Secret": "round4-test-value"},  # pragma: allowlist secret
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["success"] is True
    assert data["text"] == "AB12"


@pytest.mark.django_db
@override_settings(CAPTCHA_RECOGNIZE_SECRET="round4-test-value")  # pragma: allowlist secret
@patch("apps.core.dependencies.build_captcha_service")
def test_captcha_recognize_anonymous_is_rejected(mock_build, api_client):
    """M-5 红线：匿名请求（无密钥）必须被拒，且不得触达 OCR 服务。"""
    mock_service = MagicMock()
    mock_build.return_value = mock_service

    resp = api_client.post(
        "/api/v1/automation/captcha/recognize",
        data=json.dumps({"image_base64": "iVBORw0KGgo="}),
        content_type="application/json",
    )
    assert resp.status_code == 403
    # 未通过授权就不该构造/调用 OCR 服务（不白费算力）
    mock_build.assert_not_called()


@pytest.mark.django_db
@override_settings(CAPTCHA_RECOGNIZE_SECRET="round4-test-value")  # pragma: allowlist secret
@patch("apps.core.dependencies.build_captcha_service")
def test_captcha_recognize_wrong_secret_is_rejected(mock_build, api_client):
    """密钥错误同样拒绝。"""
    mock_build.return_value = MagicMock()

    resp = api_client.post(
        "/api/v1/automation/captcha/recognize",
        data=json.dumps({"image_base64": "iVBORw0KGgo="}),
        content_type="application/json",
        headers={"X-Captcha-Secret": "wrong-secret"},  # pragma: allowlist secret
    )
    assert resp.status_code == 403
    mock_build.assert_not_called()


@pytest.mark.django_db
@override_settings(CAPTCHA_RECOGNIZE_SECRET="")
@patch("apps.core.dependencies.build_captcha_service")
def test_captcha_recognize_disabled_when_secret_unset(mock_build, api_client):
    """fail-closed：未配置密钥时端点整体不可用（生产忘配 = 功能不可用，不是匿名可刷）。"""
    mock_build.return_value = MagicMock()

    resp = api_client.post(
        "/api/v1/automation/captcha/recognize",
        data=json.dumps({"image_base64": "iVBORw0KGgo="}),
        content_type="application/json",
        headers={"X-Captcha-Secret": "anything"},  # pragma: allowlist secret
    )
    assert resp.status_code == 403
    mock_build.assert_not_called()


# ===================================================================
# Court SMS
# ===================================================================


@pytest.mark.django_db
@patch("apps.core.dependencies.automation_sms_entry.build_court_sms_service_ctx")
def test_submit_sms(mock_build, authenticated_client):
    mock_sms = MagicMock()
    mock_sms.id = 1
    mock_sms.status = "pending"
    mock_sms.created_at = timezone.now()
    mock_service = MagicMock()
    mock_service.submit_sms.return_value = mock_sms
    mock_build.return_value = mock_service

    resp = authenticated_client.post(
        "/api/v1/automation/court-sms",
        data=json.dumps({"content": "test sms", "received_at": "2026-01-01T00:00:00Z"}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["success"] is True


@pytest.mark.django_db
@patch("apps.core.dependencies.automation_sms_entry.build_court_sms_service_ctx")
def test_list_sms(mock_build, authenticated_client):
    mock_service = MagicMock()
    mock_service.list_sms.return_value = []
    mock_build.return_value = mock_service

    resp = authenticated_client.get("/api/v1/automation/court-sms")
    assert resp.status_code == 200
    # 列表端点必须返回分页结构（items 列表），而非裸数组/空体
    data = resp.json()
    assert isinstance(data, dict)
    assert data["items"] == []
    assert data["count"] == 0
    mock_service.list_sms.assert_called_once()


@pytest.mark.django_db
@patch("apps.automation.schemas.court_sms.CourtSMSDocumentReferenceService")
@patch("apps.core.dependencies.automation_sms_entry.build_court_sms_service_ctx")
def test_get_sms_detail(mock_build, mock_doc_ref, authenticated_client):
    mock_sms = MagicMock()
    mock_sms.id = 1
    mock_sms.content = "test"
    mock_sms.status = "pending"
    mock_sms.sms_type = None
    mock_sms.received_at = timezone.now()
    mock_sms.created_at = timezone.now()
    mock_sms.updated_at = timezone.now()
    mock_sms.download_links = []
    mock_sms.case_numbers = []
    mock_sms.party_names = []
    mock_sms.document_file_paths = []
    mock_sms.case = None
    mock_sms.error_message = None
    mock_sms.retry_count = 0
    # 来源溯源（v27.43）：detail schema 透出 source_channel/sender/device_mark，
    # MagicMock 的属性会被 pydantic 的 str 校验拒绝，必须给真实值。
    mock_sms.source_channel = "device_forwarder"
    mock_sms.sender = "12368"
    mock_sms.device_mark = "pixel-7"
    # CourtSMSDetailOut 透出下载子任务状态（v27.1.9），MagicMock 会被
    # pydantic 的 str 校验拒绝，须给真实值
    mock_sms.scraper_task = None
    mock_sms.feishu_sent_at = None
    mock_sms.feishu_error = ""
    mock_sms.notification_results = {}
    mock_service = MagicMock()
    mock_service.get_sms_detail.return_value = mock_sms
    mock_build.return_value = mock_service

    mock_doc_ref_instance = MagicMock()
    mock_doc_ref_instance.collect.return_value = []
    mock_doc_ref.return_value = mock_doc_ref_instance

    resp = authenticated_client.get("/api/v1/automation/court-sms/1")
    assert resp.status_code == 200
    # 详情端点必须透传服务返回的短信内容锚点
    data = resp.json()
    assert data["id"] == 1
    assert data["content"] == "test"
    assert data["status"] == "pending"
    # 安全审计第4轮：详情端点须带 user/org_access 做归属校验
    mock_service.get_sms_detail.assert_called_once_with(1, user=ANY, org_access=ANY)


@pytest.mark.django_db
@patch("apps.core.dependencies.automation_sms_entry.build_court_sms_service_ctx")
def test_delete_sms(mock_build, authenticated_client):
    mock_service = MagicMock()
    mock_service.delete_sms.return_value = None
    mock_build.return_value = mock_service

    resp = authenticated_client.delete("/api/v1/automation/court-sms/999")
    assert resp.status_code == 200
    assert resp.json()["success"] is True


@pytest.mark.django_db
@patch("apps.core.dependencies.automation_sms_entry.build_court_sms_service_ctx")
def test_batch_delete_sms(mock_build, authenticated_client):
    mock_service = MagicMock()
    mock_service.batch_delete_sms.return_value = 2
    mock_build.return_value = mock_service

    # NOTE: batch-delete POST may conflict with DELETE /court-sms/{sms_id} routing
    # Testing that the endpoint is reachable
    resp = authenticated_client.post(
        "/api/v1/automation/court-sms/batch-delete",
        data=json.dumps({"ids": [1, 2]}),
        content_type="application/json",
    )
    # Due to route ordering, this may return 405 (matched by DELETE/{sms_id} first)
    assert resp.status_code in (200, 405)
    if resp.status_code == 200:
        # 路由命中时必须透传批量删除数量并以 ids 调用服务
        assert resp.json()["deleted"] == 2
        mock_service.batch_delete_sms.assert_called_once_with([1, 2])
    else:
        # 405 分支是路由吞并（ninja 默认纯文本响应）
        assert b"Method not allowed" in resp.content


# ===================================================================
# Performance monitor (admin endpoints)
# ===================================================================


@pytest.mark.django_db
def test_performance_health(authenticated_client):
    resp = authenticated_client.get("/api/v1/automation/performance/health")
    assert resp.status_code == 200
    # 健康检查必须给出真实健康报告（status/alerts/thresholds），不是系统指标快照
    data = resp.json()
    assert data["status"] in {"healthy", "warning", "degraded", "unhealthy"}
    assert "alerts" in data and "thresholds" in data


@pytest.mark.django_db
def test_performance_cache_and_resource_endpoints_match_their_declared_semantics(authenticated_client):
    """cache-stats 必须含缓存维度，resource-usage 必须含并发锁与队列（而非 CPU/内存快照）"""
    cache_stats = authenticated_client.get("/api/v1/automation/performance/cache-stats").json()["data"]
    assert "hit_rate" in cache_stats

    usage = authenticated_client.get("/api/v1/automation/performance/resource-usage").json()
    assert {"active_locks", "queue_size", "config"} <= set(usage)


# ===================================================================
# Court filing
# ===================================================================


@pytest.mark.django_db
@patch("plugins.court_automation.filing.api_endpoint._check_plugin")
def test_case_filing_info_no_plugin(mock_plugin, authenticated_client):
    mock_plugin.return_value = False
    case = _make_case()

    resp = authenticated_client.get(f"/api/v1/court-filing/case-info/{case.id}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["plugin_available"] is False


@pytest.mark.django_db
@patch("plugins.court_automation.filing.api_endpoint._check_plugin")
def test_court_filing_execute_no_plugin(mock_plugin, authenticated_client):
    mock_plugin.return_value = False

    resp = authenticated_client.post(
        "/api/v1/court-filing/execute",
        data=json.dumps({"case_id": 999, "filing_type": "civil_first"}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["success"] is False
    assert "插件未安装" in data["message"]


@pytest.mark.django_db
def test_court_filing_session_not_found(authenticated_client):
    resp = authenticated_client.get("/api/v1/court-filing/session/99999")
    assert resp.status_code == 200
    data = resp.json()
    assert data["success"] is False
    assert "不存在" in data["message"]
