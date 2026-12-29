"""手动上传收件箱能力的端到端 API 测试（真实 HTTP 走 ninja 路由与认证）。

覆盖本分支改造的完整用户故事：上传进收件箱 → 列表筛选 → 详情带草稿与上传人 →
草稿存取续接 → 附件下载/预览 → 手动来源去重 → 未认证拦截。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from apps.message_hub.models import InboxMessage, MessageSource, SourceType
from apps.message_hub.services.base import resolve_media_attachment_path
from apps.organization.models import Lawyer

pytestmark = pytest.mark.django_db


def _upload(client, files, subject, **kwargs):
    data = {"files": files, "subject": subject}
    data.update(kwargs)
    return client.post("/api/v1/inbox/messages/upload", data=data)


def _cleanup_manual_files() -> None:
    for msg in InboxMessage.objects.filter(source__source_type=SourceType.MANUAL_UPLOAD):
        for att in msg.attachments_meta or []:
            path = resolve_media_attachment_path(str(att.get("local_path", "")))
            if path is not None and path.exists():
                path.unlink()
        msg.delete()


def _tautological_uploaded_by_name_asserts(py_path: Path) -> list[int]:
    """列出 ``uploaded_by_name`` 断言被顶层 ``or`` 兜住的行号——``assert X == a or b`` 恒真。"""
    tree = ast.parse(py_path.read_text(encoding="utf-8"))
    return [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Assert)
        and isinstance(node.test, ast.BoolOp)
        and isinstance(node.test.op, ast.Or)
        and "uploaded_by_name" in ast.unparse(node)
    ]


def test_uploaded_by_name_assertions_are_discriminative():
    """``uploaded_by_name`` 的期望值必须整体括号：缺括号后 ``or`` 会把断言变成永真。"""
    assert _tautological_uploaded_by_name_asserts(Path(__file__)) == []


@pytest.mark.django_db
def test_full_upload_flow(authenticated_client, law_firm, tmp_path, settings):
    settings.MEDIA_ROOT = str(tmp_path)
    uploader = Lawyer.objects.get(username="testuser")

    poa = SimpleUploadedFile("授权委托书.pdf", b"%PDF-1.4 poa", content_type="application/pdf")
    id_image = SimpleUploadedFile("身份证.png", b"\x89PNG\r\n\x1a\nid", content_type="image/png")

    # 1. 上传两个文件进收件箱
    resp = _upload(authenticated_client, [poa, id_image], "张先生 民间借贷材料")
    assert resp.status_code == 201, resp.content
    body = resp.json()
    message_id = body["id"]
    assert body["source_type"] == SourceType.MANUAL_UPLOAD
    assert body["uploaded_by_id"] == uploader.pk
    assert body["uploaded_by_name"] == (uploader.real_name or uploader.username)
    assert body["draft_state"] == {}
    assert body["attachment_count"] == 2
    assert [a["filename"] for a in body["attachments"]] == ["授权委托书.pdf", "身份证.png"]

    # 2. 列表按 source_type=manual_upload 过滤后能查到
    listed = authenticated_client.get("/api/v1/inbox/messages", {"source_type": SourceType.MANUAL_UPLOAD})
    assert listed.status_code == 200
    ids = [i["id"] for i in listed.json()]
    assert message_id in ids
    row = next(i for i in listed.json() if i["id"] == message_id)
    assert row["uploaded_by_name"] == (uploader.real_name or uploader.username)

    # 3. 详情返回草稿与附件
    detail = authenticated_client.get(f"/api/v1/inbox/messages/{message_id}")
    assert detail.status_code == 200
    assert detail.json()["draft_state"] == {}
    assert len(detail.json()["attachments"]) == 2

    # 4. 保拆分草稿（续接场景）
    draft = {"attachment_part_0": {"pieces": [{"name": "借条", "pages": [1]}]}}
    saved = authenticated_client.put(
        f"/api/v1/inbox/messages/{message_id}/draft",
        data=__import__("json").dumps({"draft": draft}),
        content_type="application/json",
    )
    assert saved.status_code == 200, saved.content
    assert saved.json()["ok"] is True

    # 5. 重开详情能读回草稿，拆分现场不丢
    reloaded = authenticated_client.get(f"/api/v1/inbox/messages/{message_id}")
    assert reloaded.status_code == 200
    assert reloaded.json()["draft_state"] == draft

    # 6. 附件下载可读、真实落盘
    down = authenticated_client.get(f"/api/v1/inbox/messages/{message_id}/attachments/0/download")
    assert down.status_code == 200
    assert b"".join(down.streaming_content) == b"%PDF-1.4 poa"
    assert down["Content-Type"].startswith("application/pdf")
    assert "attachment" in _decode_disposition(down["Content-Disposition"])
    assert "授权委托书.pdf" in _decode_disposition(down["Content-Disposition"])

    # 7. 附件预览 inline
    prev = authenticated_client.get(f"/api/v1/inbox/messages/{message_id}/attachments/1/preview")
    assert prev.status_code == 200
    assert b"".join(prev.streaming_content).startswith(b"\x89PNG")
    assert "inline" in _decode_disposition(prev["Content-Disposition"])

    _cleanup_manual_files()


def _decode_disposition(raw: str) -> str:
    """解码 Content-Disposition：RFC 2047 + RFC 5987 百分号编码（中文文件名）。"""
    from email.header import decode_header
    from urllib.parse import unquote

    parts: list[str] = []
    for part, charset in decode_header(raw):
        if isinstance(part, bytes):
            parts.append(part.decode(charset or "ascii", errors="replace"))
        else:
            parts.append(part)
    return unquote("".join(parts))


@pytest.mark.django_db
def test_multiple_uploads_share_one_manual_source(authenticated_client, law_firm, tmp_path, settings):
    settings.MEDIA_ROOT = str(tmp_path)
    r1 = _upload(
        authenticated_client, [SimpleUploadedFile("a.pdf", b"%PDF-a", content_type="application/pdf")], "第一批"
    )
    r2 = _upload(
        authenticated_client, [SimpleUploadedFile("b.pdf", b"%PDF-b", content_type="application/pdf")], "第二批"
    )
    assert r1.status_code == 201 and r2.status_code == 201

    count = MessageSource.objects.filter(source_type=SourceType.MANUAL_UPLOAD).count()
    assert count == 1

    ids = [r1.json()["id"], r2.json()["id"]]
    assert InboxMessage.objects.filter(pk__in=ids).count() == 2
    _cleanup_manual_files()


@pytest.mark.django_db
def test_upload_requires_authentication(api_client_unauth, tmp_path, settings):
    settings.MEDIA_ROOT = str(tmp_path)
    resp = _upload(
        api_client_unauth,
        [SimpleUploadedFile("a.pdf", b"%PDF-a", content_type="application/pdf")],
        "未认证上传",
    )
    assert resp.status_code == 401  # pragma: no cover
    body = resp.json()
    assert body["code"] == "HTTP_ERROR"  # pragma: no cover
    assert body["message"]  # pragma: no cover


@pytest.mark.django_db
def test_upload_without_files_rejected(authenticated_client, tmp_path, settings):
    settings.MEDIA_ROOT = str(tmp_path)
    resp = authenticated_client.post("/api/v1/inbox/messages/upload", data={"subject": "无文件"})
    # S42-02：无文件分支抛项目自有 ValidationException（code=INBOX_NO_FILES），由全局
    # handler 固定映射 400。若回退成 django ValidationError 会落到兜底 handler 变 500，
    # 所以这里必须精确断言 400 + code，放宽到「4xx/5xx 都算过」就等于没有护栏。
    assert resp.status_code == 400, resp.content
    assert resp.json()["code"] == "INBOX_NO_FILES"
    assert not InboxMessage.objects.filter(subject="无文件").exists()
    _cleanup_manual_files()


@pytest.mark.django_db
def test_append_attachments_without_files_rejected(authenticated_client, tmp_path, settings):
    """追加附件同样走 S42-02 的 ValidationException，无文件时必须 400/INBOX_NO_FILES。"""
    settings.MEDIA_ROOT = str(tmp_path)
    first = _upload(
        authenticated_client,
        [SimpleUploadedFile("a.pdf", b"%PDF-a", content_type="application/pdf")],
        "追加无文件",
    )
    assert first.status_code == 201

    resp = authenticated_client.post(
        f"/api/v1/inbox/messages/{first.json()['id']}/attachments",
        data={"subject": "追加无文件"},
    )
    assert resp.status_code == 400, resp.content
    assert resp.json()["code"] == "INBOX_NO_FILES"
    _cleanup_manual_files()


@pytest.mark.django_db
def test_append_attachments_and_status(authenticated_client, tmp_path, settings):
    """阅读器内追加材料：part_index 接着排，列表/草稿 status 全程联动。"""
    settings.MEDIA_ROOT = str(tmp_path)
    first = _upload(
        authenticated_client,
        [SimpleUploadedFile("a.pdf", b"%PDF-a", content_type="application/pdf")],
        "追加测试",
    )
    assert first.status_code == 201
    message_id = first.json()["id"]

    appended = authenticated_client.post(
        f"/api/v1/inbox/messages/{message_id}/attachments",
        data={
            "files": [
                SimpleUploadedFile("b.pdf", b"%PDF-b", content_type="application/pdf"),
                SimpleUploadedFile("c.png", b"\x89PNG\r\n\x1a\nc", content_type="image/png"),
            ]
        },
    )
    assert appended.status_code == 201, appended.content
    body = appended.json()
    assert body["attachment_count"] == 3
    parts = [a["part_index"] for a in body["attachments"]]
    assert parts == [0, 1, 2]  # 新附件接在原 part_index 之后

    # 未归案/未归档时列表 status 默认 todo
    listed = authenticated_client.get("/api/v1/inbox/messages", {"source_type": SourceType.MANUAL_UPLOAD})
    row = next(i for i in listed.json() if i["id"] == message_id)
    assert row["status"] == "todo"

    # 归案归档：status 写进 draft_state，列表读到 done
    saved = authenticated_client.put(
        f"/api/v1/inbox/messages/{message_id}/draft",
        data=__import__("json").dumps({"draft": {"status": "done", "assign": {"case_no": "xxx"}}}),
        content_type="application/json",
    )
    assert saved.status_code == 200
    listed = authenticated_client.get("/api/v1/inbox/messages", {"source_type": SourceType.MANUAL_UPLOAD})
    row = next(i for i in listed.json() if i["id"] == message_id)
    assert row["status"] == "done"

    _cleanup_manual_files()


def _assert_not_found(resp) -> None:
    """越权与真不存在同一个文案：不泄露消息存在性。"""
    assert resp.status_code == 404
    assert "不存在" in resp.json()["message"]


@pytest.mark.django_db
def test_other_users_message_endpoints_are_404_for_non_admin(authenticated_client, tmp_path, settings):
    """可见性红线（IDOR）：非超管访问他人上传的消息，写端点与附件端点统一 404。

    本文件其余用例全走 authenticated_client，而它的 testuser 是 is_admin/is_superuser，
    can_view_message 对管理员直接放行——归属分支（uploader_id == user.id）只有降级后才可达。
    """
    settings.MEDIA_ROOT = str(tmp_path)
    boss = Lawyer.objects.get(username="testuser")
    other = Lawyer.objects.create_user(
        username="other-lawyer",
        password="otherpass123",  # pragma: allowlist secret
        law_firm=boss.law_firm,
    )
    other_client = Client()
    other_client.force_login(other)
    uploaded = _upload(
        other_client,
        [SimpleUploadedFile("他人的证据.pdf", b"%PDF-1.4 other", content_type="application/pdf")],
        "他人上传的材料",
    )
    assert uploaded.status_code == 201, uploaded.content
    message_id = uploaded.json()["id"]
    # 越权写尝试之前先钉住 subject / draft_state，收尾断言「404 且真没改动」
    before_subject = InboxMessage.objects.get(pk=message_id).subject
    before_draft = InboxMessage.objects.get(pk=message_id).draft_state
    boss.is_superuser = False
    boss.is_admin = False
    boss.save(update_fields=["is_superuser", "is_admin"])
    try:
        _assert_not_found(
            authenticated_client.put(
                f"/api/v1/inbox/messages/{message_id}/draft",
                data=__import__("json").dumps({"draft": {"status": "done"}}),
                content_type="application/json",
            )
        )
        _assert_not_found(
            authenticated_client.put(
                f"/api/v1/inbox/messages/{message_id}",
                data=__import__("json").dumps({"subject": "改名试探"}),
                content_type="application/json",
            )
        )
        _assert_not_found(authenticated_client.get(f"/api/v1/inbox/messages/{message_id}/attachments/0/download"))
        _assert_not_found(authenticated_client.get(f"/api/v1/inbox/messages/{message_id}/attachments/0/preview"))
        # 404 不能是「写一半才报错」：两次越权 PUT 之后消息必须与之前逐字段相同
        after = InboxMessage.objects.get(pk=message_id)
        assert after.subject == before_subject
        assert after.draft_state == before_draft
    finally:
        boss = Lawyer.objects.get(username="testuser")
        boss.is_superuser = True
        boss.is_admin = True
        boss.save(update_fields=["is_superuser", "is_admin"])
        _cleanup_manual_files()


@pytest.mark.django_db
def test_rename_message_with_blank_subject_returns_400_not_500(authenticated_client, tmp_path, settings):
    """V3-新-2：重命名为空必须 400 + INBOX_SUBJECT_REQUIRED，不能落到兜底 handler 变 500。"""
    settings.MEDIA_ROOT = str(tmp_path)
    first = _upload(
        authenticated_client,
        [SimpleUploadedFile("a.pdf", b"%PDF-a", content_type="application/pdf")],
        "重命名空名",
    )
    assert first.status_code == 201
    message_id = first.json()["id"]
    try:
        resp = authenticated_client.put(
            f"/api/v1/inbox/messages/{message_id}",
            data=__import__("json").dumps({"subject": "   "}),
            content_type="application/json",
        )
        assert resp.status_code == 400, resp.content
        assert resp.json()["code"] == "INBOX_SUBJECT_REQUIRED"
        # 标题未被改掉
        assert InboxMessage.objects.get(pk=message_id).subject == "重命名空名"
    finally:
        _cleanup_manual_files()


@pytest.mark.django_db
def test_upload_rejects_content_extension_mismatch(authenticated_client, tmp_path, settings):
    """V3-07-1：PNG 内容改名 .pdf 在落盘前被魔数校验拦住，不生成材料包也不写盘。"""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    faked_pdf = SimpleUploadedFile(
        "伪造.pdf",
        b"\x89PNG\r\n\x1a\n" + b"\x00" * 16,
        content_type="application/pdf",
    )
    resp = _upload(authenticated_client, [faked_pdf], "伪装扩展名")
    assert resp.status_code == 400, resp.content
    assert resp.json()["code"] == "CONTENT_EXTENSION_MISMATCH"
    assert not InboxMessage.objects.filter(subject="伪装扩展名").exists()
    assert list(Path(settings.MEDIA_ROOT).rglob("*.pdf")) == []
