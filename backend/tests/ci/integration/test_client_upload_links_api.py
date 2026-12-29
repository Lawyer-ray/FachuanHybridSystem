"""客户上传链接端到端 API 测试。

覆盖：律师创建/列表/作废/换发（JWT）→ 客户免登录取信息/上传/已传名录
（X-Upload-Token 头）→ 无效/过期/作废/超额 token 的关闭路径 →
上传产生的材料包按创建律师归属汇入材料预处理桌面（source_type 多值过滤）。
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.message_hub.models import ClientUploadLink, InboxMessage, SourceType, UploadLinkStatus
from apps.message_hub.services.base import resolve_media_attachment_path
from apps.organization.models import LawFirm, Lawyer

pytestmark = pytest.mark.django_db

PUBLIC_INFO = "/api/v1/public/material-link"
PUBLIC_FILES = "/api/v1/public/material-link/files"
PUBLIC_RESULT_FILE = "/api/v1/public/material-link/result-file"


@pytest.fixture(autouse=True)
def _clear_rate_limit_cache():
    """限流计数走 Django cache：清缓存隔离用例，避免 429 串扰（仓库测试教训）。"""
    cache.clear()
    yield
    cache.clear()


def _make_lawyer(username: str, *, is_admin: bool = False, firm: LawFirm | None = None) -> Lawyer:
    if firm is None:
        firm = LawFirm.objects.create(name=f"律所-{username}")
    return Lawyer.objects.create_user(
        username=username,
        password="testpass123",  # pragma: allowlist secret
        is_admin=is_admin,
        law_firm=firm,
    )


def _create_link(client, **overrides) -> tuple[dict, str]:
    payload = {
        "title": "张三·买卖合同纠纷·证据材料",
        "note": "请上传合同原件与往来记录",
        "client_name": "张三",
        "expires_days": 30,
    }
    payload.update(overrides)
    resp = client.post(
        "/api/v1/inbox/upload-links",
        data=__import__("json").dumps(payload),
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    body = resp.json()
    token = body.pop("token")
    assert token  # 明文 token 只在创建响应出现
    return body, token


def _upload(token: str, client, files, remark: str = ""):
    return client.post(
        PUBLIC_FILES,
        data={"files": files, "remark": remark},
        headers={"X-Upload-Token": token},
    )


def _cleanup_files() -> None:
    for msg in InboxMessage.objects.filter(source__source_type=SourceType.CLIENT_UPLOAD):
        for att in msg.attachments_meta or []:
            path = resolve_media_attachment_path(str(att.get("local_path", "")))
            if path is not None and path.exists():
                path.unlink()
        msg.delete()


# ── 律师端 ──────────────────────────────────────────────────


def test_create_and_list_links(authenticated_client, law_firm, tmp_path, settings):
    settings.MEDIA_ROOT = str(tmp_path)
    creator = Lawyer.objects.get(username="testuser")
    body, token = _create_link(authenticated_client, contract_id=None)

    assert body["title"] == "张三·买卖合同纠纷·证据材料"
    assert body["state"] == "open"
    assert body["status"] == "active"
    assert body["pack_count"] == 0
    assert body["used_bytes"] == 0
    assert body["contract_id"] is None

    listed = authenticated_client.get("/api/v1/inbox/upload-links").json()
    row = next(r for r in listed if r["id"] == body["id"])
    assert row["state"] == "open"
    assert "token" not in row  # 列表行不含 token 明文

    link = ClientUploadLink.objects.get(pk=body["id"])
    assert link.created_by == creator
    # 库里只有哈希，明文不可反推
    import hashlib

    assert link.token_hash == hashlib.sha256(token.encode()).hexdigest()


def test_create_link_with_contract_binding(authenticated_client, law_firm, tmp_path, settings):
    settings.MEDIA_ROOT = str(tmp_path)
    from apps.contracts.models import Contract

    contract = Contract.objects.create(name="2026 民五 HT-001 委托合同", case_type="civil")
    body, _token = _create_link(authenticated_client, contract_id=contract.pk)
    assert body["contract_id"] == contract.pk
    assert body["contract_name"] == "2026 民五 HT-001 委托合同"


def test_create_link_validates_input(authenticated_client, law_firm):
    resp = authenticated_client.post(
        "/api/v1/inbox/upload-links",
        data=__import__("json").dumps({"title": "  ", "expires_days": 30}),
        content_type="application/json",
    )
    assert resp.status_code == 400
    resp = authenticated_client.post(
        "/api/v1/inbox/upload-links",
        data=__import__("json").dumps({"title": "x", "expires_days": 3}),
        content_type="application/json",
    )
    assert resp.status_code == 400


def test_link_ownership_scoped_to_creator(db, tmp_path, settings):
    settings.MEDIA_ROOT = str(tmp_path)
    from django.test import Client

    firm = LawFirm.objects.create(name="归属律所")
    owner = _make_lawyer("link_owner", firm=firm)
    other = _make_lawyer("link_other", firm=firm)

    owner_client = Client()
    owner_client.force_login(owner)
    other_client = Client()
    other_client.force_login(other)

    body, _token = _create_link(owner_client)

    # 他人列表看不到、也操作不了（不存在与无权同形 404）
    listed = other_client.get("/api/v1/inbox/upload-links").json()
    assert all(r["id"] != body["id"] for r in listed)
    resp = other_client.post(f"/api/v1/inbox/upload-links/{body['id']}/revoke")
    assert resp.status_code == 404


def test_revoke_and_rotate(authenticated_client, law_firm, tmp_path, settings):
    settings.MEDIA_ROOT = str(tmp_path)
    body, token = _create_link(authenticated_client)

    revoked = authenticated_client.post(f"/api/v1/inbox/upload-links/{body['id']}/revoke")
    assert revoked.status_code == 200
    assert revoked.json()["status"] == "revoked"

    # 已作废的链接仍能取到信息（客户页显示「已作废」），但状态不再是 open
    resp = authenticated_client.get(PUBLIC_INFO, headers={"X-Upload-Token": token})
    assert resp.status_code == 200
    assert resp.json()["state"] == "revoked"

    # 已作废链接不能 rotate（须重新创建）
    resp = authenticated_client.post(f"/api/v1/inbox/upload-links/{body['id']}/rotate")
    assert resp.status_code == 400


def test_rotate_invalidates_old_token(authenticated_client, law_firm, tmp_path, settings):
    settings.MEDIA_ROOT = str(tmp_path)
    body, old_token = _create_link(authenticated_client)

    resp = authenticated_client.post(f"/api/v1/inbox/upload-links/{body['id']}/rotate")
    assert resp.status_code == 200
    new_token = resp.json()["token"]
    assert new_token and new_token != old_token

    old = authenticated_client.get(PUBLIC_INFO, headers={"X-Upload-Token": old_token})
    assert old.status_code == 404
    new = authenticated_client.get(PUBLIC_INFO, headers={"X-Upload-Token": new_token})
    assert new.status_code == 200


# ── 公开端点 ────────────────────────────────────────────────


def test_public_info_and_upload_flow(authenticated_client, law_firm, tmp_path, settings):
    settings.MEDIA_ROOT = str(tmp_path)
    try:
        creator = Lawyer.objects.get(username="testuser")
        _body, token = _create_link(authenticated_client, contract_id=None)

        info = authenticated_client.get(PUBLIC_INFO, headers={"X-Upload-Token": token})
        assert info.status_code == 200
        payload = info.json()
        assert payload["state"] == "open"
        assert payload["title"] == "张三·买卖合同纠纷·证据材料"
        assert payload["contract_name"] == ""
        assert payload["remaining_bytes"] > 0

        f1 = SimpleUploadedFile("起诉状.pdf", b"%PDF-1.4 complaint", content_type="application/pdf")
        f2 = SimpleUploadedFile("微信记录.png", b"\x89PNG\r\n\x1a\nchat", content_type="image/png")
        up = _upload(token, authenticated_client, [f1, f2], remark="第一批材料")
        assert up.status_code == 201, up.content
        assert [f["filename"] for f in up.json()["files"]] == ["起诉状.pdf", "微信记录.png"]

        # 材料包归属创建律师、挂链接、来源 client_upload
        msg = InboxMessage.objects.get(source__source_type=SourceType.CLIENT_UPLOAD)
        assert msg.uploaded_by == creator
        assert msg.upload_link_id == _body["id"]
        assert msg.body_text == "第一批材料"
        assert msg.sender == "张三"

        # 已传名录（仅文件名+大小；收件箱模式全是客户自己上传的）
        listing = authenticated_client.get(PUBLIC_FILES, headers={"X-Upload-Token": token})
        assert listing.status_code == 200
        names = [f["filename"] for f in listing.json()]
        assert names == ["起诉状.pdf", "微信记录.png"]
        assert [f["source"] for f in listing.json()] == ["uploaded", "uploaded"]

        # 桌面列表：多值过滤收得到，单值 manual_upload 收不到
        both = authenticated_client.get("/api/v1/inbox/messages", {"source_type": "manual_upload,client_upload"}).json()
        assert msg.pk in [m["id"] for m in both]
        row = next(m for m in both if m["id"] == msg.pk)
        assert row["upload_link_id"] == _body["id"]
        assert row["upload_link_title"] == "张三·买卖合同纠纷·证据材料"

        only_manual = authenticated_client.get("/api/v1/inbox/messages", {"source_type": "manual_upload"}).json()
        assert msg.pk not in [m["id"] for m in only_manual]
    finally:
        _cleanup_files()


def test_invalid_token_uniform_404(authenticated_client, db):
    for bad in ("", "not-a-token", "x" * 64):
        resp = authenticated_client.get(PUBLIC_INFO, headers={"X-Upload-Token": bad})
        assert resp.status_code == 404
    resp = authenticated_client.get(PUBLIC_INFO)
    assert resp.status_code == 404


def test_expired_link_rejects_upload(authenticated_client, law_firm, tmp_path, settings):
    settings.MEDIA_ROOT = str(tmp_path)
    body, token = _create_link(authenticated_client)
    ClientUploadLink.objects.filter(pk=body["id"]).update(expires_at=timezone.now() - timedelta(days=1))

    info = authenticated_client.get(PUBLIC_INFO, headers={"X-Upload-Token": token})
    assert info.status_code == 200
    assert info.json()["state"] == "expired"

    f = SimpleUploadedFile("过期.pdf", b"%PDF-1.4 expired", content_type="application/pdf")
    up = _upload(token, authenticated_client, [f])
    assert up.status_code == 403


def test_quota_exceeded_rejects_upload(authenticated_client, law_firm, tmp_path, settings):
    settings.MEDIA_ROOT = str(tmp_path)
    try:
        body, token = _create_link(authenticated_client)
        # 配额压到 10 字节：上传必然超出
        ClientUploadLink.objects.filter(pk=body["id"]).update(quota_total_bytes=10)

        f = SimpleUploadedFile("大文件.pdf", b"%PDF-1.4 " + b"x" * 100, content_type="application/pdf")
        up = _upload(token, authenticated_client, [f])
        assert up.status_code == 400
        assert not InboxMessage.objects.filter(source__source_type=SourceType.CLIENT_UPLOAD).exists()
    finally:
        _cleanup_files()


def test_upload_rejects_disallowed_type(authenticated_client, law_firm, tmp_path, settings):
    settings.MEDIA_ROOT = str(tmp_path)
    _body, token = _create_link(authenticated_client)
    f = SimpleUploadedFile("可疑脚本.exe", b"MZ...", content_type="application/octet-stream")
    up = _upload(token, authenticated_client, [f])
    assert up.status_code == 400
    # 拒绝必须真的没落盘：可执行文件不能出现在材料目录里
    saved = list(Path(settings.MEDIA_ROOT).rglob("*.exe"))
    assert saved == [], f"被拒的上传却已写入磁盘: {saved}"


# ---------------------------------------------------------------------------
# 删除链接：仅创建人本人或管理员，非 admin 且非本人一律 404
# ---------------------------------------------------------------------------


def test_delete_own_link_removes_row(authenticated_client, law_firm):
    """创建人可删除自己的链接，记录从列表消失。"""
    body, _token = _create_link(authenticated_client)

    resp = authenticated_client.delete(f"/api/v1/inbox/upload-links/{body['id']}")
    assert resp.status_code == 204, resp.content
    assert not ClientUploadLink.objects.filter(pk=body["id"]).exists()

    listed = authenticated_client.get("/api/v1/inbox/upload-links").json()
    assert all(r["id"] != body["id"] for r in listed)


def test_delete_other_users_link_is_404(law_firm):
    """非本人且非管理员：删除返回 404（与「不存在」同形，不泄露 id 存在性）。"""
    from django.test import Client

    owner = _make_lawyer("del_owner", firm=law_firm)
    other = _make_lawyer("del_other", firm=law_firm)
    owner_client = Client()
    owner_client.force_login(owner)
    other_client = Client()
    other_client.force_login(other)

    body, _token = _create_link(owner_client)

    resp = other_client.delete(f"/api/v1/inbox/upload-links/{body['id']}")
    assert resp.status_code == 404
    # 关键：别人的删除尝试必须完全没有副作用
    assert ClientUploadLink.objects.filter(pk=body["id"]).exists()


def test_admin_can_delete_any_link(law_firm):
    """管理员可删除他人创建的链接（与列表全量可见同口径）。"""
    from django.test import Client

    owner = _make_lawyer("del_owner2", firm=law_firm)
    admin = _make_lawyer("del_admin", is_admin=True, firm=law_firm)
    owner_client = Client()
    owner_client.force_login(owner)
    admin_client = Client()
    admin_client.force_login(admin)

    body, _token = _create_link(owner_client)

    resp = admin_client.delete(f"/api/v1/inbox/upload-links/{body['id']}")
    assert resp.status_code == 204, resp.content
    assert not ClientUploadLink.objects.filter(pk=body["id"]).exists()


def test_delete_link_keeps_received_material_packs(authenticated_client, law_firm, tmp_path, settings):
    """删除链接不得连带删掉已收材料包（upload_link 是 SET_NULL，只置空来源指针）。"""
    settings.MEDIA_ROOT = str(tmp_path)
    try:
        body, token = _create_link(authenticated_client)
        f = SimpleUploadedFile("材料.pdf", b"%PDF-1.4 ok", content_type="application/pdf")
        up = _upload(token, authenticated_client, [f])
        assert up.status_code in (200, 201), up.content

        pack = InboxMessage.objects.filter(source__source_type=SourceType.CLIENT_UPLOAD).first()
        assert pack is not None
        assert pack.upload_link_id == body["id"]

        resp = authenticated_client.delete(f"/api/v1/inbox/upload-links/{body['id']}")
        assert resp.status_code == 204

        pack.refresh_from_db()
        # 材料本体还在，只是来源链接指针被置空
        assert pack.pk is not None
        assert pack.upload_link_id is None
    finally:
        _cleanup_files()


def test_delete_missing_link_is_404(authenticated_client, law_firm):
    """不存在的 id 同样是 404，且不误删任何真实数据。

    除状态码外还断言「库里没有任何链接被顺手删掉」——只验状态码无法发现
    「返回 404 但其实删错了行」这类更危险的行为。
    """
    real, _token = _create_link(authenticated_client)
    before = ClientUploadLink.objects.count()

    resp = authenticated_client.delete("/api/v1/inbox/upload-links/999999")

    assert resp.status_code == 404
    assert ClientUploadLink.objects.count() == before, "删除不存在的 id 不应影响任何记录"
    assert ClientUploadLink.objects.filter(pk=real["id"]).exists()


def test_project_folder_link_exposes_lawyer_reply_files(authenticated_client, law_firm, tmp_path, settings):
    """原链接也能看结果：律师回复目录里的文件对客户可见/可下载，客户上传不出现在结果里。"""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    from apps.contracts.models import Contract, ContractAssignment, ContractFolderBinding
    from apps.organization.models import Lawyer

    creator = Lawyer.objects.get(username="testuser")
    contract = Contract.objects.create(name="2026 常法 HT-2026-012 某精密制造", case_type="advisor")
    ContractAssignment.objects.create(contract=contract, lawyer=creator, is_primary=True)
    root = tmp_path / "contract-folder"
    (root / "客户来稿").mkdir(parents=True)
    ContractFolderBinding.objects.create(contract=contract, folder_path=str(root))

    body, token = _create_link(authenticated_client, contract_id=contract.pk, folder_mode=True)
    # 落点固定「客户资料」：调用方给的子目录不再生效（外部客户没有判断该放哪一栏的上下文）
    assert body["target_subpath"] == "客户资料"
    # 建链接时自动创建「律师回复」目录（空目录不展示）
    result_dir = root / "律师回复"
    assert result_dir.is_dir()
    assert authenticated_client.get(PUBLIC_FILES, headers={"X-Upload-Token": token}).json() == []

    revised = "保安服务合同-律师定稿.docx"
    (result_dir / revised).write_bytes(b"REVISED DOCX CONTENT")

    # 客户上传：落 客户资料/<日期>-备注，不混进结果目录
    upload = SimpleUploadedFile(
        "客户原件.docx",
        b"CLIENT UPLOAD",
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    assert _upload(token, authenticated_client, [upload]).status_code == 201

    listing = authenticated_client.get(PUBLIC_FILES, headers={"X-Upload-Token": token})
    assert listing.status_code == 200
    rows = listing.json()
    # 两组：客户经本链接上传的在前，律师回复的在后，source 区分来源
    assert [row["filename"] for row in rows] == ["客户原件.docx", revised]
    assert [row["source"] for row in rows] == ["uploaded", "reply"]
    # 客户上传项只暴露日期目录名（不泄露「客户资料」等内部目录树），回复项留空
    assert rows[0]["subpath"] == f"{timezone.localdate():%Y.%m.%d}-客户上传材料"
    assert rows[0]["size"] == len(b"CLIENT UPLOAD")
    assert rows[1]["size"] == len(b"REVISED DOCX CONTENT")
    assert rows[1]["subpath"] == ""

    download = authenticated_client.get(
        PUBLIC_RESULT_FILE,
        data={"name": revised},
        headers={"X-Upload-Token": token},
    )
    assert download.status_code == 200
    assert b"".join(download.streaming_content) == b"REVISED DOCX CONTENT"
    assert "attachment" in download.headers["Content-Disposition"]

    # 没有 token / 路径穿越都不给文件
    assert authenticated_client.get(PUBLIC_RESULT_FILE, data={"name": revised}).status_code == 404
    traversal = authenticated_client.get(
        PUBLIC_RESULT_FILE,
        data={"name": "../客户来稿/客户原件.docx"},
        headers={"X-Upload-Token": token},
    )
    assert traversal.status_code == 404

    # 作废后结果文件不再暴露（收满只停上传，过期满/作废停看结果）
    ClientUploadLink.objects.filter(pk=body["id"]).update(status=UploadLinkStatus.REVOKED)
    assert authenticated_client.get(PUBLIC_FILES, headers={"X-Upload-Token": token}).json() == []
    assert (
        authenticated_client.get(
            PUBLIC_RESULT_FILE, data={"name": revised}, headers={"X-Upload-Token": token}
        ).status_code
        == 404
    )
    assert not InboxMessage.objects.filter(upload_link_id=body["id"]).exists()


def test_project_folder_link_upload_lands_in_client_materials_with_date_dir(
    authenticated_client, law_firm, tmp_path, settings
):
    """项目页生成的上传链接：一律落 `客户资料/<YYYY.MM.DD>-<备注>`，且不产生收件箱材料包。"""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    from django.utils import timezone

    from apps.contracts.models import Contract, ContractAssignment, ContractFolderBinding
    from apps.organization.models import Lawyer

    creator = Lawyer.objects.get(username="testuser")
    contract = Contract.objects.create(name="2026 常法 HT-2026-011 某精密制造", case_type="advisor")
    ContractAssignment.objects.create(contract=contract, lawyer=creator, is_primary=True)
    root = tmp_path / "contract-folder"
    (root / "1-律师资料").mkdir(parents=True)
    # 模板建出来的目录带序号前缀：认目录要按「去掉前缀的名字」，不能新建一个重复的
    (root / "2-客户资料").mkdir()
    ContractFolderBinding.objects.create(contract=contract, folder_path=str(root))

    body, token = _create_link(
        authenticated_client,
        contract_id=contract.pk,
        folder_mode=True,
        # 老前端仍可能带子目录：后端忽略它，不报错也照旧落客户资料
        target_subpath="1-律师资料",
    )
    assert body["folder_mode"] is True
    # 存的是**磁盘上真实的名字**（带序号前缀），后续批次目录挂在它下面
    assert body["target_subpath"] == "2-客户资料"
    assert not (root / "客户资料").exists(), "已有 2-客户资料 时不该再建一个不带号的重名目录"

    info = authenticated_client.get(PUBLIC_INFO, headers={"X-Upload-Token": token})
    assert info.status_code == 200
    assert info.json()["folder_mode"] is True
    assert info.json()["contract_name"] == contract.name

    upload = SimpleUploadedFile(
        "7712.jpg",
        b"\xff\xd8\xff demo",
        content_type="image/jpeg",
    )
    resp = _upload(token, authenticated_client, [upload], remark="微信截图")
    assert resp.status_code == 201, resp.content

    today = timezone.localdate()
    batch = root / "2-客户资料" / f"{today:%Y.%m.%d}-微信截图"
    assert batch.is_dir(), "客户上传要按日期自动建子目录"
    assert (batch / "7712.jpg").exists()

    # 同一天再传一批（备注相同）→ 复用同一个日期目录，不再错开 _1
    # 每批都用新构造的上传对象：复用同一个 SimpleUploadedFile 时流已被读空，第二批会是 0 字节
    upload_again = SimpleUploadedFile("7712.jpg", b"\xff\xd8\xff demo", content_type="image/jpeg")
    assert _upload(token, authenticated_client, [upload_again], remark="微信截图").status_code == 201
    assert sorted(p.name for p in batch.iterdir()) == ["7712.jpg", "7712_1.jpg"]

    # 项目文件夹模式不进收件箱；但客户要能在原链接页回读「我提交的材料」
    assert not InboxMessage.objects.filter(upload_link_id=body["id"]).exists()
    listing = authenticated_client.get(PUBLIC_FILES, headers={"X-Upload-Token": token})
    assert listing.status_code == 200
    rows = listing.json()
    # 按时间倒序：后传的一批在前
    assert [row["filename"] for row in rows] == ["7712_1.jpg", "7712.jpg"]
    assert all(row["source"] == "uploaded" for row in rows)
    # 公开页只给日期目录名，不暴露「2-客户资料」这类内部目录树
    assert {row["subpath"] for row in rows} == {f"{today:%Y.%m.%d}-微信截图"}
    assert all(row["size"] == len(b"\xff\xd8\xff demo") for row in rows)

    link = ClientUploadLink.objects.get(pk=body["id"])
    assert link.folder_mode is True
    assert link.target_subpath == "2-客户资料"
    assert link.pack_count == 2
    assert link.used_bytes > 0
    assert [entry["filename"] for entry in link.uploaded_files] == ["7712.jpg", "7712_1.jpg"]
    assert all(entry["at"] for entry in link.uploaded_files)

    # 台账只留最近 200 条：超出上限丢最早的（磁盘文件不动）
    ClientUploadLink.objects.filter(pk=body["id"]).update(
        uploaded_files=[
            {
                "filename": f"历史{i}.pdf",
                "size": 1,
                "subpath": "客户资料/2020.01.01-历史",
                "at": "2020-01-01T00:00:00+00:00",
            }
            for i in range(200)
        ]
    )
    upload_third = SimpleUploadedFile("7712.jpg", b"\xff\xd8\xff demo", content_type="image/jpeg")
    assert _upload(token, authenticated_client, [upload_third], remark="微信截图").status_code == 201
    link.refresh_from_db()
    assert len(link.uploaded_files) == 200
    assert link.uploaded_files[-1]["filename"] == "7712_2.jpg"
    assert not any(entry["filename"] == "历史0.pdf" for entry in link.uploaded_files)
    assert link.pack_count == 3


def test_project_folder_link_requires_bound_folder(authenticated_client, law_firm, tmp_path, settings):
    """没绑定文件夹 → 不允许客户上传：建链接这一步就拒，并说清该去做什么。"""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    from apps.contracts.models import Contract, ContractAssignment
    from apps.organization.models import Lawyer

    creator = Lawyer.objects.get(username="testuser")
    contract = Contract.objects.create(name="2026 常法 HT-2026-013 未绑定项目", case_type="advisor")
    ContractAssignment.objects.create(contract=contract, lawyer=creator, is_primary=True)

    resp = authenticated_client.post(
        "/api/v1/inbox/upload-links",
        data=__import__("json").dumps(
            {"title": "未绑定", "contract_id": contract.pk, "folder_mode": True, "expires_days": 30}
        ),
        content_type="application/json",
    )
    assert resp.status_code == 400
    payload = resp.json()
    assert payload.get("code") == "LINK_FOLDER_REQUIRED"
    assert "绑定" in payload.get("message", "")


def test_upload_link_logs_omit_title_and_subpath(authenticated_client, law_firm, tmp_path, settings, caplog):
    """V3-08-1：上传链接的标题与批次目录（含客户备注）只记长度，不写原文。"""
    import logging

    settings.MEDIA_ROOT = str(tmp_path)
    with caplog.at_level(logging.INFO, logger="apps.message_hub"):
        body, _token = _create_link(
            authenticated_client,
            title="张三·买卖合同纠纷·证据材料",
            note="",
        )
    assert body["title"] == "张三·买卖合同纠纷·证据材料"
    assert "张三" not in caplog.text
    assert "title_len=" in caplog.text


# ---------------------------------------------------------------------------
# V3-07 / V3-新 安全加固：空文件 400、魔数校验、folder_mode 整批预检
# ---------------------------------------------------------------------------


def test_public_upload_without_files_returns_400_not_500(authenticated_client, law_firm, tmp_path, settings):
    """V3-07-2：公开上传接口不带 files 必须回 400 + UPLOAD_NO_FILES，而不是 500 兜底。"""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    _body, token = _create_link(authenticated_client)

    resp = authenticated_client.post(
        PUBLIC_FILES,
        data={"remark": "没有带文件"},
        headers={"X-Upload-Token": token},
    )

    assert resp.status_code == 400, resp.content
    assert resp.json()["code"] == "UPLOAD_NO_FILES"
    assert not InboxMessage.objects.filter(source__source_type=SourceType.CLIENT_UPLOAD).exists()


def test_public_upload_rejects_content_extension_mismatch(authenticated_client, law_firm, tmp_path, settings):
    """V3-07-1：PNG 内容改名 .pdf 不能通过扩展名白名单落盘。"""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    _body, token = _create_link(authenticated_client)
    faked_pdf = SimpleUploadedFile(
        "伪造.pdf",
        b"\x89PNG\r\n\x1a\n" + b"\x00" * 16,
        content_type="application/pdf",
    )

    resp = _upload(token, authenticated_client, [faked_pdf])

    assert resp.status_code == 400, resp.content
    assert resp.json()["code"] == "CONTENT_EXTENSION_MISMATCH"
    # 拒绝必须真的没落盘 + 没建材料包（校验先于写盘）
    assert list(Path(settings.MEDIA_ROOT).rglob("*.pdf")) == []
    assert not InboxMessage.objects.filter(source__source_type=SourceType.CLIENT_UPLOAD).exists()


def test_public_upload_archive_inner_file_content_mismatch_rejected(authenticated_client, law_firm, tmp_path, settings):
    """V3-07-1：压缩包内层伪装文件（PNG 改 .pdf）展开后同样被魔数校验拦住。"""
    import io
    import zipfile

    settings.MEDIA_ROOT = str(tmp_path / "media")
    _body, token = _create_link(authenticated_client)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("伪造.pdf", b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
    archive = SimpleUploadedFile("材料.zip", buf.getvalue(), content_type="application/zip")

    resp = _upload(token, authenticated_client, [archive])

    assert resp.status_code == 400, resp.content
    assert resp.json()["code"] == "CONTENT_EXTENSION_MISMATCH"
    assert not InboxMessage.objects.filter(source__source_type=SourceType.CLIENT_UPLOAD).exists()


def test_project_folder_upload_rejects_batch_with_oversized_file_before_writing_anything(
    authenticated_client, law_firm, tmp_path, settings, monkeypatch
):
    """V3-07-4：一批含超限文件 → 400，且目录无新增文件、日期目录不建、配额不变。"""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    from apps.contracts.models import Contract, ContractAssignment, ContractFolderBinding
    from apps.core.filesystem.bound_folder_browse import BoundFolderBrowseService
    from apps.organization.models import Lawyer

    # 把上限压到 1MB，避免真的构造 200MB 字节（上传后服务端拿到的是真实字节长度，
    # 客户端侧改 size 属性过不了 multipart，所以直接做一份 1MB+ 的真文件）
    monkeypatch.setattr(BoundFolderBrowseService, "MAX_UPLOAD_BYTES", 1024 * 1024)

    creator = Lawyer.objects.get(username="testuser")
    contract = Contract.objects.create(name="2026 常法 HT-2026-014 上限预检", case_type="advisor")
    ContractAssignment.objects.create(contract=contract, lawyer=creator, is_primary=True)
    root = tmp_path / "contract-folder"
    (root / "客户资料").mkdir(parents=True)
    ContractFolderBinding.objects.create(contract=contract, folder_path=str(root))

    body, token = _create_link(authenticated_client, contract_id=contract.pk, folder_mode=True)
    before_dirs = sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))

    ok_file = SimpleUploadedFile("小.pdf", b"%PDF-1.4 tiny", content_type="application/pdf")
    over_file = SimpleUploadedFile("过大.pdf", b"%PDF-1.4 " + b"x" * (1024 * 1024 + 1), content_type="application/pdf")

    resp = _upload(token, authenticated_client, [ok_file, over_file], remark="含超限")

    assert resp.status_code == 400, resp.content
    assert "上限" in resp.json()["message"]
    # 关键：一个文件、一个日期目录都没留下，配额也未动
    assert sorted(p.relative_to(root).as_posix() for p in root.rglob("*")) == before_dirs
    link = ClientUploadLink.objects.get(pk=body["id"])
    assert link.used_bytes == 0
    assert link.pack_count == 0
    assert link.uploaded_files == []


def test_project_folder_upload_rejects_disallowed_extension_without_writing(
    authenticated_client, law_firm, tmp_path, settings
):
    """V3-07-5：项目文件夹（folder_mode）上传同样要走白名单，.html/.exe 不能落入卷宗目录。"""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    from apps.contracts.models import Contract, ContractAssignment, ContractFolderBinding
    from apps.organization.models import Lawyer

    creator = Lawyer.objects.get(username="testuser")
    contract = Contract.objects.create(name="2026 常法 HT-2026-015 白名单", case_type="advisor")
    ContractAssignment.objects.create(contract=contract, lawyer=creator, is_primary=True)
    root = tmp_path / "contract-folder"
    (root / "客户资料").mkdir(parents=True)
    ContractFolderBinding.objects.create(contract=contract, folder_path=str(root))

    _body, token = _create_link(authenticated_client, contract_id=contract.pk, folder_mode=True)
    before = sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))
    evil = SimpleUploadedFile("脚本.exe", b"MZfake", content_type="application/octet-stream")

    resp = _upload(token, authenticated_client, [evil], remark="可执行")

    assert resp.status_code == 400, resp.content
    assert resp.json()["code"] == "INVALID_ATTACHMENT_TYPE"
    assert sorted(p.relative_to(root).as_posix() for p in root.rglob("*")) == before


def test_project_folder_upload_rejects_content_extension_mismatch(authenticated_client, law_firm, tmp_path, settings):
    """V3-07-1 / V3-07-5：folder_mode 下魔数不符（PNG 改 .pdf）同样拒绝且不落盘。"""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    from apps.contracts.models import Contract, ContractAssignment, ContractFolderBinding
    from apps.organization.models import Lawyer

    creator = Lawyer.objects.get(username="testuser")
    contract = Contract.objects.create(name="2026 常法 HT-2026-016 魔数", case_type="advisor")
    ContractAssignment.objects.create(contract=contract, lawyer=creator, is_primary=True)
    root = tmp_path / "contract-folder"
    (root / "客户资料").mkdir(parents=True)
    ContractFolderBinding.objects.create(contract=contract, folder_path=str(root))

    _body, token = _create_link(authenticated_client, contract_id=contract.pk, folder_mode=True)
    before = sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))
    faked_pdf = SimpleUploadedFile(
        "伪造.pdf",
        b"\x89PNG\r\n\x1a\n" + b"\x00" * 16,
        content_type="application/pdf",
    )

    resp = _upload(token, authenticated_client, [faked_pdf], remark="伪装")

    assert resp.status_code == 400, resp.content
    assert resp.json()["code"] == "CONTENT_EXTENSION_MISMATCH"
    assert sorted(p.relative_to(root).as_posix() for p in root.rglob("*")) == before
