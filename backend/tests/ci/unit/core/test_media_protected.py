"""受保护 media 下载视图单测。

覆盖 ``apps/core/api/media_protected.py`` 与 ``apiSystem/urls.py`` 的媒体路由逻辑：

1. 默认启用（安全默认）：``MEDIA_REQUIRE_AUTH`` 默认 True，非 DEBUG 下注册鉴权视图；
   ``media_urlpatterns()`` 返回空；
2. DEBUG 分支保持：仍返回 static 直出路由（不接管）；
3. 开启后：未认证 403；带合法用户 200（小文件流式返回）；
4. 路径穿越拒绝：``../`` 越界与绝对路径越界均 404；
5. X-Accel 模式：返回 ``X-Accel-Redirect`` 头且**不读文件**（不存在的文件也返回 200）；
6. ``?token=`` 查询参数认证（JWTOrSessionAuth 的 window.open 下载场景）；
7. 对象级 ACL（A-02）：合法归属路径放行；跨用户案件/合同媒体 403；未知前缀
   fail-closed 403；``?ticket=`` 必须与请求路径绑定，跨路径换用被拒。
"""

from __future__ import annotations

import logging
import os
from typing import Any

import pytest
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.test import RequestFactory, override_settings

from apiSystem.urls import media_urlpatterns
from apps.core.api.media_protected import serve_protected_media
from apps.core.security.download_tickets import issue_download_ticket
from apps.organization.models import LawFirm, Lawyer

SAMPLE_REL = "test_media_protected/sample.txt"
SAMPLE_CONTENT = b"protected-media-sample"


def _owned_rel(user: Any) -> str:
    """当前用户自己的临时目录（``temp/{user_id}/...``）：ACL 归属本人的放行路径。"""
    return f"temp/{user.id}/sample.txt"


# ── Fixtures / Helpers ────────────────────────────────────────────────────────


@pytest.fixture
def media_user(db: Any) -> Any:
    """已认证律师（普通用户即可——视图只校验身份，不校验权限）。"""
    firm = LawFirm.objects.create(name=f"媒体鉴权测试律所-{Lawyer.objects.count()}")
    return Lawyer.objects.create_user(
        username=f"media_protected_{Lawyer.objects.count()}",
        password="testpass123",  # pragma: allowlist secret
        law_firm=firm,
    )


@pytest.fixture
def media_root(tmp_path: Any) -> Any:
    """隔离的 MEDIA_ROOT（经 default_storage 落盘样例文件）。"""
    media = tmp_path / "media"
    with override_settings(MEDIA_ROOT=str(media)):
        default_storage.save(SAMPLE_REL, ContentFile(SAMPLE_CONTENT))
        yield media


@pytest.fixture
def owned_rel(media_root: Any, media_user: Any) -> str:
    """属于 ``media_user`` 的合法 ACL 路径（temp/{user_id}/sample.txt）。"""
    rel = _owned_rel(media_user)
    with override_settings(MEDIA_ROOT=str(media_root)):
        default_storage.save(rel, ContentFile(SAMPLE_CONTENT))
    return rel


def _get(path: str | None = None, user: Any = None, query: dict[str, str] | None = None) -> Any:
    """构造直接打到视图的 GET request（绕过 URL 路由；path 即视图收到的捕获参数）。

    ``request.path`` 同步设成 ``/media/{path}``：``?ticket=`` 现在绑定请求路径，
    路径不对会被认证层直接拒（A-02）。
    """
    resolved = path if path is not None else (_owned_rel(user) if user is not None else SAMPLE_REL)
    request = RequestFactory().get(f"/media/{resolved}", data=query or {})
    request.path = f"/media/{resolved}"
    if user is not None:
        request.user = user
    return serve_protected_media(request, resolved)


# ── 1. 默认启用（安全默认）+ 显式关闭回退 ──────────────────────────────────


class TestDefaultOn:
    def test_setting_default_true_when_env_unset(self, monkeypatch: Any) -> None:
        monkeypatch.delenv("MEDIA_REQUIRE_AUTH", raising=False)
        assert settings.MEDIA_REQUIRE_AUTH is True

    def test_setting_explicitly_disabled(self, monkeypatch: Any) -> None:
        # settings 常量在启动时已求值，这里验证的是 env 覆盖语义：
        # 显式 false 时该表达式（settings.py 同款写法）求值为 False
        monkeypatch.setenv("MEDIA_REQUIRE_AUTH", "false")
        resolved = os.environ.get("MEDIA_REQUIRE_AUTH", "true").lower() in ("1", "true", "yes")
        assert resolved is False

    def test_urlpatterns_register_protected_view_by_default(self) -> None:
        with override_settings(DEBUG=False, MEDIA_REQUIRE_AUTH=True):
            patterns = media_urlpatterns()
        assert patterns, "非 DEBUG 默认应注册鉴权媒体路由"
        assert all(getattr(p, "callback", None) is serve_protected_media for p in patterns)

    def test_no_urlpatterns_when_require_auth_explicitly_off(self) -> None:
        with override_settings(DEBUG=False, MEDIA_REQUIRE_AUTH=False):
            assert media_urlpatterns() == []

    def test_project_urlpatterns_exclude_protected_view_when_off(self) -> None:
        """显式关闭时，项目 urlpatterns 不注册 serve_protected_media（旧行为）。"""
        if settings.MEDIA_REQUIRE_AUTH:
            pytest.skip("MEDIA_REQUIRE_AUTH 环境变量已显式开启，跳过关闭断言")
        from apiSystem import urls as project_urls

        callbacks = [getattr(p, "callback", None) for p in project_urls.urlpatterns]
        assert serve_protected_media not in callbacks


# ── 2. DEBUG 分支保持 ────────────────────────────────────────────────────────


class TestDebugBranchUnchanged:
    def test_debug_returns_static_serve(self) -> None:
        from django.views.static import serve

        with override_settings(DEBUG=True):
            patterns = media_urlpatterns()
        assert patterns, "DEBUG 分支应继续注册媒体/静态路由"
        assert any(getattr(p, "callback", None) is serve for p in patterns)


# ── 3. 开启后：认证与文件返回 ────────────────────────────────────────────────


class TestServeProtectedMedia:
    def test_unauthenticated_403(self, media_root: Any) -> None:
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get(SAMPLE_REL)
        assert response.status_code == 403
        # 403 响应不携带任何路径/文件信息（不泄露路径有效性）
        assert response.content == b""

    def test_authenticated_200_small_file(self, media_root: Any, media_user: Any, owned_rel: str) -> None:
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get(owned_rel, user=media_user)
        assert response.status_code == 200
        assert b"".join(response.streaming_content) == SAMPLE_CONTENT

    def test_download_ticket_200(self, media_root: Any, media_user: Any, owned_rel: str) -> None:
        """``?ticket=`` 短时票据应认证通过（M-2 后 JWT 退出 query 的替代路径）。"""
        ticket = issue_download_ticket(media_user.id, resource=f"/media/{owned_rel}")
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get(owned_rel, user=media_user, query={"ticket": ticket})
        assert response.status_code == 200
        assert b"".join(response.streaming_content) == SAMPLE_CONTENT

    def test_download_ticket_for_other_path_rejected_403(
        self, media_root: Any, media_user: Any, owned_rel: str
    ) -> None:
        """A-02：票据绑定签发给它的那条路径，换一条路径用同一张票必须被拒。"""
        other_rel = f"temp/{media_user.id}/other.txt"
        with override_settings(MEDIA_ROOT=str(media_root)):
            default_storage.save(other_rel, ContentFile(SAMPLE_CONTENT))
        ticket = issue_download_ticket(media_user.id, resource=f"/media/{owned_rel}")
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get(other_rel, query={"ticket": ticket})
        assert response.status_code == 403
        assert response.content == b""

    def test_jwt_in_query_is_rejected_403(self, media_root: Any, media_user: Any, owned_rel: str) -> None:
        """M-2 红线：``?token=<JWT>`` 必须不再被接受——否则完整 JWT 会进 access log。"""
        from ninja_jwt.tokens import AccessToken

        token = str(AccessToken.for_user(media_user))  # type: ignore[misc]
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get(owned_rel, query={"token": token})
        assert response.status_code == 403
        assert response.content == b""

    def test_invalid_query_ticket_403(self, media_root: Any) -> None:
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get(SAMPLE_REL, query={"ticket": "not-a-ticket"})
        assert response.status_code == 403
        # 无效票据与未认证一样：403 且不泄露路径有效性
        assert response.content == b""

    def test_post_method_405(self, media_root: Any, media_user: Any) -> None:
        request = RequestFactory().post("/media/")
        request.user = media_user
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = serve_protected_media(request, SAMPLE_REL)
        assert response.status_code == 405
        # require_http_methods 应声明允许 GET/HEAD
        assert "GET" in response["Allow"]
        assert "HEAD" in response["Allow"]


# ── 4. 路径穿越拒绝 ──────────────────────────────────────────────────────────


class TestPathTraversal:
    def test_dotdot_traversal_404(self, media_root: Any, media_user: Any) -> None:
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get("../../etc/passwd", user=media_user)
        assert response.status_code == 404
        # 穿越拒绝响应不含任何回显（不泄露被拒绝的目标路径）
        assert response.content == b""

    def test_absolute_outside_root_404(self, media_root: Any, media_user: Any) -> None:
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get("/etc/passwd", user=media_user)
        assert response.status_code == 404
        assert response.content == b""

    def test_missing_file_inside_owned_prefix_404(self, media_root: Any, media_user: Any) -> None:
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get(f"temp/{media_user.id}/missing.txt", user=media_user)
        assert response.status_code == 404
        assert response.content == b""

    def test_empty_path_404(self, media_root: Any, media_user: Any) -> None:
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get("", user=media_user)
        assert response.status_code == 404
        assert response.content == b""


# ── 5. X-Accel 模式 ─────────────────────────────────────────────────────────


class TestXAccelMode:
    def test_header_set_and_file_not_read(self, media_root: Any, media_user: Any) -> None:
        """X-Accel 模式只返回响应头，不读文件——磁盘上不存在的文件也返回 200。"""
        ghost = f"temp/{media_user.id}/ghost.pdf"
        with override_settings(MEDIA_REQUIRE_AUTH=True, MEDIA_X_ACCEL_PREFIX="/protected_media/"):
            response = _get(ghost, user=media_user)
        assert response.status_code == 200
        assert response["X-Accel-Redirect"] == f"/protected_media/temp/{media_user.id}/ghost.pdf"
        assert response["Content-Type"] == "application/pdf"
        assert not response.content  # 不读文件、无响应体

    def test_accel_redirect_quotes_unsafe_chars(self, media_root: Any, media_user: Any) -> None:
        rel = f"temp/{media_user.id}/a b.pdf?q=1"
        with override_settings(MEDIA_REQUIRE_AUTH=True, MEDIA_X_ACCEL_PREFIX="/protected_media"):
            response = _get(rel, user=media_user)
        assert response["X-Accel-Redirect"] == f"/protected_media/temp/{media_user.id}/a%20b.pdf%3Fq%3D1"


# ── 5b. 危险类型强制附件下载（防 /media/ 直链同源 XSS） ────────────────────────


class TestDangerousTypeForceDownload:
    """html/svg/xml/js 等可执行类型经 /media/ 直链返回时必须强制附件下载。"""

    def _save(self, rel: str) -> None:
        default_storage.save(rel, ContentFile(b"<html><script>alert(1)</script></html>"))

    def test_html_forced_to_attachment(self, media_root: Any, media_user: Any) -> None:
        rel = f"temp/{media_user.id}/evil.html"
        self._save(rel)
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get(rel, user=media_user)
        assert response.status_code == 200
        assert response["Content-Type"] == "application/octet-stream"
        assert response["Content-Disposition"].startswith("attachment")
        assert b"".join(response.streaming_content)

    def test_svg_forced_to_attachment(self, media_root: Any, media_user: Any) -> None:
        rel = f"temp/{media_user.id}/evil.svg"
        self._save(rel)
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get(rel, user=media_user)
        assert response["Content-Type"] == "application/octet-stream"
        assert response["Content-Disposition"].startswith("attachment")

    def test_js_forced_to_attachment(self, media_root: Any, media_user: Any) -> None:
        rel = f"temp/{media_user.id}/evil.js"
        self._save(rel)
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get(rel, user=media_user)
        assert response["Content-Type"] == "application/octet-stream"
        assert response["Content-Disposition"].startswith("attachment")

    def test_safe_type_kept_inline_without_forced_download(
        self, media_root: Any, media_user: Any, owned_rel: str
    ) -> None:
        """普通类型不强制下载：Content-Type 原样、不出现 attachment。"""
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get(owned_rel, user=media_user)
        assert response["Content-Type"] == "text/plain"
        assert not str(response.get("Content-Disposition", "")).startswith("attachment")

    def test_xaccel_mode_also_forces_download_headers(self, media_root: Any, media_user: Any) -> None:
        """X-Accel 模式下同样下发 octet-stream + attachment 头（nginx 沿用后端头）。"""
        rel = f"temp/{media_user.id}/evil.html"
        self._save(rel)
        with override_settings(MEDIA_REQUIRE_AUTH=True, MEDIA_X_ACCEL_PREFIX="/protected_media/"):
            response = _get(rel, user=media_user)
        assert response["Content-Type"] == "application/octet-stream"
        assert response["Content-Disposition"].startswith("attachment")
        assert "evil.html" in response["Content-Disposition"]


# ── 6. 开启后的路由注册 ──────────────────────────────────────────────────────


class TestRequireAuthOn:
    def test_urlpatterns_route_to_protected_view(self) -> None:
        with override_settings(DEBUG=False, MEDIA_REQUIRE_AUTH=True):
            patterns = media_urlpatterns()
        assert len(patterns) == 1
        assert patterns[0].callback is serve_protected_media


# ── 7. 私有缓存头 + Range ────────────────────────────────────────────────────


class TestCacheControlAndRange:
    """受保护媒体必须私有禁缓存；流式分支要支持 Range（视频/PDF 拖动进度条）。"""

    def test_streaming_branch_sets_private_no_store(self, media_root: Any, media_user: Any, owned_rel: str) -> None:
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get(owned_rel, user=media_user)
        assert response.status_code == 200
        assert response["Cache-Control"] == "private, no-store"

    def test_xaccel_branch_sets_private_no_store(self, media_root: Any, media_user: Any) -> None:
        ghost = f"temp/{media_user.id}/ghost.pdf"
        with override_settings(MEDIA_REQUIRE_AUTH=True, MEDIA_X_ACCEL_PREFIX="/protected_media/"):
            response = _get(ghost, user=media_user)
        assert response.status_code == 200
        assert response["Cache-Control"] == "private, no-store"

    def test_range_request_returns_206(self, media_root: Any, media_user: Any, owned_rel: str) -> None:
        request = RequestFactory().get("/media/", HTTP_RANGE="bytes=0-7")
        request.user = media_user
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = serve_protected_media(request, owned_rel)
        assert response.status_code == 206
        assert response["Content-Range"] == f"bytes 0-7/{len(SAMPLE_CONTENT)}"
        assert response["Cache-Control"] == "private, no-store"
        assert b"".join(response.streaming_content) == SAMPLE_CONTENT[:8]

    def test_unsatisfiable_range_returns_416(self, media_root: Any, media_user: Any, owned_rel: str) -> None:
        request = RequestFactory().get("/media/", HTTP_RANGE="bytes=9999-10000")
        request.user = media_user
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = serve_protected_media(request, owned_rel)
        assert response.status_code == 416
        assert response["Content-Range"] == f"bytes */{len(SAMPLE_CONTENT)}"


# ── 8. 对象级 ACL（A-02） ────────────────────────────────────────────────────


@pytest.mark.django_db
class TestMediaObjectAcl:
    """受保护媒体按路径归属做对象级授权；未知前缀 fail-closed。"""

    def test_unknown_prefix_denied_403(self, media_root: Any, media_user: Any) -> None:
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get(SAMPLE_REL, user=media_user)
        assert response.status_code == 403
        assert response.content == b""

    def test_empty_source_unowned_prefix_denied_403(self, media_root: Any, media_user: Any) -> None:
        rel = "message_hub/manual/999999/20260101000000/0_a.pdf"
        with override_settings(MEDIA_ROOT=str(media_root)):
            default_storage.save(rel, ContentFile(b"%PDF-1.4"))
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get(rel, user=media_user)
        assert response.status_code == 403
        assert response.content == b""

    def test_other_users_temp_file_denied_403(self, media_root: Any, media_user: Any) -> None:
        other_rel = "temp/999999/secret.jpg"
        with override_settings(MEDIA_ROOT=str(media_root)):
            default_storage.save(other_rel, ContentFile(b"secret"))
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get(other_rel, user=media_user)
        assert response.status_code == 403
        assert response.content == b""

    def test_case_log_attachment_cross_user_denied_403(self, media_root: Any, media_user: Any) -> None:
        """用户 B 不能经 /media/ 读取用户 A 案件日志附件（对齐 CaseAccessPolicy）。"""
        from apps.cases.models import Case, CaseAssignment, CaseLog, CaseLogAttachment
        from apps.organization.models import Lawyer

        owner = Lawyer.objects.create_user(
            username=f"media_owner_{Lawyer.objects.count()}",
            password="testpass123",  # pragma: allowlist secret
            law_firm=media_user.law_firm,
        )
        case = Case.objects.create(name="A-02 跨用户案件")
        CaseAssignment.objects.create(case=case, lawyer=owner)
        log = CaseLog.objects.create(case=case, content="附件归属测试", actor=owner)
        rel = "case_logs/2026/12/a02-test.pdf"
        with override_settings(MEDIA_ROOT=str(media_root)):
            default_storage.save(rel, ContentFile(b"%PDF-1.4"))
            attachment = CaseLogAttachment.objects.create(
                log=log,
                file=rel,
                original_filename="a02.pdf",
            )
            assert attachment.file.name
            with override_settings(MEDIA_REQUIRE_AUTH=True):
                denied = _get(rel, user=media_user)
                allowed = _get(rel, user=owner)
        assert denied.status_code == 403
        assert denied.content == b""
        assert allowed.status_code == 200
        assert b"".join(allowed.streaming_content) == b"%PDF-1.4"

    def test_contract_invoice_cross_user_denied_403(self, media_root: Any, media_user: Any) -> None:
        """用户 B 不能读取用户 A 合同下的发票（对齐 ContractAccessPolicy）。"""
        from apps.contracts.models import Contract, ContractAssignment, Invoice
        from apps.organization.models import Lawyer

        owner = Lawyer.objects.create_user(
            username=f"media_contract_owner_{Lawyer.objects.count()}",
            password="testpass123",  # pragma: allowlist secret
            law_firm=media_user.law_firm,
        )
        contract = Contract.objects.create(name="A-02 合同", case_type="civil")
        ContractAssignment.objects.create(contract=contract, lawyer=owner)
        rel = f"contracts/invoices/c{contract.id}/a02.pdf"
        with override_settings(MEDIA_ROOT=str(media_root)):
            default_storage.save(rel, ContentFile(b"%PDF-1.4"))
            Invoice.objects.create(contract=contract, file_path=rel, original_filename="a02.pdf")
            with override_settings(MEDIA_REQUIRE_AUTH=True):
                denied = _get(rel, user=media_user)
                allowed = _get(rel, user=owner)
        assert denied.status_code == 403
        assert allowed.status_code == 200
        assert b"".join(allowed.streaming_content) == b"%PDF-1.4"

    def test_message_hub_manual_cross_user_denied_403(self, media_root: Any, media_user: Any) -> None:
        """用户 B 不能读取用户 A 手动上传的收件箱附件。"""
        from apps.message_hub.models import InboxMessage, MessageSource, SourceType
        from apps.message_hub.services.manual_upload_service import get_or_create_manual_source
        from apps.organization.models import Lawyer

        owner = Lawyer.objects.create_user(
            username=f"media_inbox_owner_{Lawyer.objects.count()}",
            password="testpass123",  # pragma: allowlist secret
            law_firm=media_user.law_firm,
        )
        source = get_or_create_manual_source()
        assert source.source_type == SourceType.MANUAL_UPLOAD
        rel = f"message_hub/manual/{source.pk}/20261201000000/0_a02.pdf"
        with override_settings(MEDIA_ROOT=str(media_root)):
            default_storage.save(rel, ContentFile(b"%PDF-1.4"))
            InboxMessage.objects.create(
                source=source,
                message_id="manual-a02-test",
                subject="a02",
                received_at="2026-12-01T00:00:00+08:00",
                attachments_meta=[{"filename": "a02.pdf", "part_index": 0, "local_path": rel}],
                uploaded_by=owner,
            )
            with override_settings(MEDIA_REQUIRE_AUTH=True):
                denied = _get(rel, user=media_user)
                allowed = _get(rel, user=owner)
        assert denied.status_code == 403
        assert allowed.status_code == 200
        assert b"".join(allowed.streaming_content) == b"%PDF-1.4"


@pytest.mark.django_db
class TestSensitiveMediaAccessAudit:
    """敏感客户媒体放行审计：结构化日志只带 user_id/prefix/reason/request_id，不带文件名。"""

    def test_sensitive_prefix_allow_logs_structured_audit_without_filename(
        self, media_root: Any, media_user: Any, caplog: pytest.LogCaptureFixture
    ) -> None:
        from django.contrib.auth.models import Permission

        from apps.client.models import Client, ClientIdentityDoc

        perm = Permission.objects.get(content_type__app_label="client", codename="view_client")
        media_user.user_permissions.add(perm)
        client = Client.objects.create(name="媒体审计占位客户", client_type=Client.NATURAL)
        filename = "audit_placeholder_scan.pdf"
        rel = f"client_docs/{client.pk}/{filename}"
        ClientIdentityDoc.objects.create(client=client, doc_type=ClientIdentityDoc.ID_CARD, file_path=rel)
        with override_settings(MEDIA_ROOT=str(media_root)):
            default_storage.save(rel, ContentFile(b"%PDF-1.4"))

        with caplog.at_level(logging.INFO, logger="apps.core.media"), override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get(rel, user=media_user)

        assert response.status_code == 200
        audit_records = [r for r in caplog.records if r.getMessage() == "media_sensitive_access"]
        assert len(audit_records) == 1
        record = audit_records[0]
        assert record.levelno == logging.INFO
        assert record.user_id == media_user.id
        assert record.prefix == "client_docs"
        assert record.reason == "client_identity_doc"
        assert hasattr(record, "request_id")
        assert filename not in caplog.text

    def test_non_sensitive_prefix_allow_does_not_log_sensitive_audit(
        self, media_root: Any, media_user: Any, caplog: pytest.LogCaptureFixture
    ) -> None:
        rel = _owned_rel(media_user)
        with override_settings(MEDIA_ROOT=str(media_root)):
            default_storage.save(rel, ContentFile(SAMPLE_CONTENT))

        with caplog.at_level(logging.INFO, logger="apps.core.media"), override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get(rel, user=media_user)

        assert response.status_code == 200
        assert not any(r.getMessage() == "media_sensitive_access" for r in caplog.records)


class TestFrameHeaders:
    """D-2：受保护媒体的同源 iframe 预览策略。

    - 安全内联类型（PDF/图片）：``X-Frame-Options: SAMEORIGIN`` + 响应级
      ``Content-Security-Policy: frame-ancestors 'self'``（只写最小策略，不加
      ``default-src 'none'``/``object-src 'none'``，以免挡住浏览器内置 PDF 查看器）；
    - 危险类型（强制附件）：保持 ``DENY`` + ``frame-ancestors 'none'``，不放宽。
    """

    def _save(self, rel: str, data: bytes = b"%PDF-1.4") -> None:
        default_storage.save(rel, ContentFile(data))

    def test_pdf_inline_sameorigin_frame_ancestors_self(self, media_root: Any, media_user: Any) -> None:
        rel = f"temp/{media_user.id}/doc.pdf"
        self._save(rel)
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get(rel, user=media_user)
        assert response.status_code == 200
        assert response["Content-Type"] == "application/pdf"
        assert response["X-Frame-Options"] == "SAMEORIGIN"
        csp = response["Content-Security-Policy"]
        assert "frame-ancestors 'self'" in csp
        assert "frame-ancestors 'none'" not in csp

    def test_image_inline_sameorigin_frame_ancestors_self(self, media_root: Any, media_user: Any) -> None:
        rel = f"temp/{media_user.id}/doc.png"
        self._save(rel, b"\x89PNG\r\n\x1a\n")
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get(rel, user=media_user)
        assert response.status_code == 200
        assert response["Content-Type"] == "image/png"
        assert response["X-Frame-Options"] == "SAMEORIGIN"
        assert "frame-ancestors 'self'" in response["Content-Security-Policy"]

    def test_html_stays_deny_and_frame_ancestors_none(self, media_root: Any, media_user: Any) -> None:
        rel = f"temp/{media_user.id}/evil.html"
        self._save(rel, b"<html><script>alert(1)</script></html>")
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get(rel, user=media_user)
        assert response.status_code == 200
        assert response["Content-Type"] == "application/octet-stream"
        assert response["Content-Disposition"].startswith("attachment")
        assert response["X-Frame-Options"] == "DENY"
        csp = response["Content-Security-Policy"]
        assert "frame-ancestors 'none'" in csp
        assert "frame-ancestors 'self'" not in csp

    def test_svg_stays_deny_and_frame_ancestors_none(self, media_root: Any, media_user: Any) -> None:
        rel = f"temp/{media_user.id}/evil.svg"
        self._save(rel, b"<svg onload=alert(1)></svg>")
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get(rel, user=media_user)
        assert response["X-Frame-Options"] == "DENY"
        assert "frame-ancestors 'none'" in response["Content-Security-Policy"]

    def test_range_206_keeps_sameorigin(self, media_root: Any, media_user: Any) -> None:
        rel = f"temp/{media_user.id}/doc.pdf"
        self._save(rel)
        request = RequestFactory().get("/media/", HTTP_RANGE="bytes=0-3")
        request.user = media_user
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = serve_protected_media(request, rel)
        assert response.status_code == 206
        assert response["X-Frame-Options"] == "SAMEORIGIN"
        assert "frame-ancestors 'self'" in response["Content-Security-Policy"]

    def test_xaccel_pdf_sameorigin_frame_ancestors_self(self, media_root: Any, media_user: Any) -> None:
        ghost = f"temp/{media_user.id}/ghost.pdf"
        with override_settings(MEDIA_REQUIRE_AUTH=True, MEDIA_X_ACCEL_PREFIX="/protected_media/"):
            response = _get(ghost, user=media_user)
        assert response.status_code == 200
        assert response["X-Frame-Options"] == "SAMEORIGIN"
        assert "frame-ancestors 'self'" in response["Content-Security-Policy"]

    def test_xaccel_html_stays_deny_frame_ancestors_none(self, media_root: Any, media_user: Any) -> None:
        ghost = f"temp/{media_user.id}/evil.html"
        with override_settings(MEDIA_REQUIRE_AUTH=True, MEDIA_X_ACCEL_PREFIX="/protected_media/"):
            response = _get(ghost, user=media_user)
        assert response.status_code == 200
        assert response["X-Frame-Options"] == "DENY"
        assert "frame-ancestors 'none'" in response["Content-Security-Policy"]

    def test_403_not_relaxed(self, media_root: Any) -> None:
        with override_settings(MEDIA_REQUIRE_AUTH=True):
            response = _get(SAMPLE_REL)
        assert response.status_code == 403
        assert "X-Frame-Options" not in response
        assert "Content-Security-Policy" not in response


class TestFrameHeadersThroughMiddleware:
    """D-2 端到端：视图自设的 X-Frame-Options / CSP 经过完整安全头中间件栈不被覆盖。

    中间件顺序取自 settings.MIDDLEWARE：``XFrameOptionsMiddleware`` 在外，
    ``SecurityHeadersMiddleware`` 在内，响应阶段先 SecurityHeaders 再 XFrameOptions。
    """

    @staticmethod
    def _chain(view: Any) -> Any:
        from django.middleware.clickjacking import XFrameOptionsMiddleware

        from apps.core.middleware.security import SecurityHeadersMiddleware

        return XFrameOptionsMiddleware(SecurityHeadersMiddleware(view))

    @staticmethod
    def _prod_csp() -> dict[str, str]:
        from apps.core.config.django_runtime import DEFAULT_CSP_API_POLICY, DEFAULT_CSP_POLICY

        return {
            "X_FRAME_OPTIONS": "DENY",
            "CONTENT_SECURITY_POLICY": DEFAULT_CSP_POLICY,
            "CONTENT_SECURITY_POLICY_REPORT_ONLY": "",
            "CONTENT_SECURITY_POLICY_API": DEFAULT_CSP_API_POLICY,
            "CONTENT_SECURITY_POLICY_API_REPORT_ONLY": "",
            "CONTENT_SECURITY_POLICY_ADMIN": "",
            "CONTENT_SECURITY_POLICY_ADMIN_REPORT_ONLY": "",
        }

    def test_media_pdf_final_headers_allow_same_origin(self, media_root: Any, media_user: Any) -> None:
        rel = f"temp/{media_user.id}/doc.pdf"
        with override_settings(MEDIA_ROOT=str(media_root)):
            default_storage.save(rel, ContentFile(b"%PDF-1.4"))
        request = RequestFactory().get(f"/media/{rel}")
        request.user = media_user
        chain = self._chain(lambda req: serve_protected_media(req, rel))
        with override_settings(MEDIA_REQUIRE_AUTH=True, **self._prod_csp()):
            response = chain(request)
        assert response.status_code == 200
        assert response["X-Frame-Options"] == "SAMEORIGIN"
        csp = response["Content-Security-Policy"]
        assert "frame-ancestors 'self'" in csp
        assert "frame-ancestors 'none'" not in csp

    def test_media_html_final_headers_stay_deny(self, media_root: Any, media_user: Any) -> None:
        rel = f"temp/{media_user.id}/evil.html"
        with override_settings(MEDIA_ROOT=str(media_root)):
            default_storage.save(rel, ContentFile(b"<html></html>"))
        request = RequestFactory().get(f"/media/{rel}")
        request.user = media_user
        chain = self._chain(lambda req: serve_protected_media(req, rel))
        with override_settings(MEDIA_REQUIRE_AUTH=True, **self._prod_csp()):
            response = chain(request)
        assert response.status_code == 200
        assert response["Content-Disposition"].startswith("attachment")
        assert response["X-Frame-Options"] == "DENY"
        assert "frame-ancestors 'none'" in response["Content-Security-Policy"]

    def test_other_api_path_still_frame_ancestors_none(self) -> None:
        from django.http import HttpResponse

        chain = self._chain(lambda req: HttpResponse("ok", content_type="application/json"))
        request = RequestFactory().get("/api/v1/cases")
        with override_settings(**self._prod_csp()):
            response = chain(request)
        assert response["X-Frame-Options"] == "DENY"
        csp = response["Content-Security-Policy"]
        assert "frame-ancestors 'none'" in csp
        assert "frame-ancestors 'self'" not in csp
