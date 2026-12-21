"""收件箱「转材料包」链路测试。

覆盖转换的三个关键约束：
1. 外部来源消息的附件字节真的搬进 manual_upload 暂存目录（不是原地改 source）；
2. 幂等——重复点「转材料包」不再复制第二份字节；
3. 无附件 / 取回失败时不沉淀空材料包，而是明确报错。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.utils import timezone

from apps.core.exceptions import ValidationException
from apps.message_hub.models import InboxMessage, MessageSource, SourceType
from apps.message_hub.services import get_fetcher
from apps.message_hub.services.base import resolve_media_attachment_path
from apps.message_hub.services.inbox_access import can_view_message, visible_messages_qs
from apps.message_hub.services.inbox_convert_service import (
    auto_convert_for_source,
    auto_convert_ready,
    convert_to_material_pack,
)
from apps.message_hub.services.manual_upload_service import create_manual_message
from apps.organization.models import AccountCredential, LawFirm, Lawyer


class _StubFetcher:
    """冒充外部来源 fetcher：按 part_index 返回固定字节（不碰真实 IMAP / 一张网）。"""

    def __init__(self, payloads: dict[int, bytes]) -> None:
        self.payloads = payloads

    def fetch_new_messages(self, source: MessageSource) -> int:
        return 0

    def download_attachment(self, source: MessageSource, message_id: str, part_index: int) -> tuple[bytes, str, str]:
        if part_index not in self.payloads:
            raise ValueError(f"附件不存在: part={part_index}")
        return self.payloads[part_index], f"court_{part_index}.pdf", "application/pdf"


def _make_source() -> MessageSource:
    return MessageSource.objects.create(
        source_type=SourceType.COURT,
        display_name="一张网收件箱（测试）",
        credential=None,
        is_enabled=True,
        sync_since=timezone.now(),
    )


def _make_court_message(*, subject: str = "（20XX）粤0606执保XXXX号 - 告知书") -> InboxMessage:
    source = _make_source()
    return InboxMessage.objects.create(
        source=source,
        message_id="court-msg-1",
        subject=subject,
        sender="某某人民法院",
        received_at="2026-10-27T15:14:00+08:00",
        has_attachments=True,
        attachments_meta=[
            {
                "filename": "裁定书.pdf",
                "original_filename": "裁定书.pdf",
                "content_type": "application/pdf",
                "size": 13,
                "part_index": 0,
            },
            {
                "filename": "告知书.pdf",
                "original_filename": "告知书.pdf",
                "content_type": "application/pdf",
                "size": 12,
                "part_index": 1,
            },
        ],
    )


def _cleanup(*messages: InboxMessage) -> None:
    for msg in messages:
        for att in msg.attachments_meta or []:
            path = resolve_media_attachment_path(str(att.get("local_path", "")))
            if path is not None and path.exists():
                path.unlink()
        msg.delete()


@pytest.mark.django_db
def test_convert_copies_bytes_into_manual_pack(monkeypatch: pytest.MonkeyPatch) -> None:
    msg = _make_court_message()
    monkeypatch.setattr(
        "apps.message_hub.services.get_fetcher",
        lambda _t, _s=None: _StubFetcher({0: b"%PDF-1.4 first", 1: b"%PDF-1.4 second"}),
    )

    pack = convert_to_material_pack(msg)

    try:
        assert pack.pk != msg.pk
        assert pack.source.source_type == SourceType.MANUAL_UPLOAD
        assert pack.attachments_meta and len(pack.attachments_meta) == 2
        # 标题沿用原消息主题，拆分线索（案号 + 文书名）不丢
        assert pack.subject == msg.subject
        assert pack.draft_state == {}
        for att in pack.attachments_meta:
            path = resolve_media_attachment_path(str(att.get("local_path", "")))
            assert path is not None and path.exists(), att.get("local_path")
            assert att["local_path"].startswith("message_hub/manual/")
        # 字节内容与来源一致（搬的是文件，不是改名引用）
        content, _, _ = get_fetcher(SourceType.MANUAL_UPLOAD).download_attachment(pack.source, pack.message_id, 0)
        assert content == b"%PDF-1.4 first"

        msg.refresh_from_db()
        assert msg.converted_message_id == pack.pk
        # 原消息本身没被改动归属
        assert msg.source.source_type == SourceType.COURT
    finally:
        _cleanup(pack, msg)


@pytest.mark.django_db
def test_convert_is_idempotent(monkeypatch: pytest.MonkeyPatch) -> None:
    msg = _make_court_message()
    stub = _StubFetcher({0: b"%PDF-1.4 first", 1: b"%PDF-1.4 second"})
    downloads = {"n": 0}
    original_download = stub.download_attachment

    def _counting_download(source: MessageSource, message_id: str, part_index: int) -> tuple[bytes, str, str]:
        downloads["n"] += 1
        return original_download(source, message_id, part_index)

    stub.download_attachment = _counting_download  # type: ignore[method-assign]
    monkeypatch.setattr("apps.message_hub.services.get_fetcher", lambda _t, _s=None: stub)

    first = convert_to_material_pack(msg)
    after_first = downloads["n"]
    second = convert_to_material_pack(InboxMessage.objects.get(pk=msg.pk))

    try:
        assert first.pk == second.pk
        assert after_first == 2  # 首次搬运两个附件各一次
        assert downloads["n"] == after_first  # 第二次一步下载都没发生
        assert InboxMessage.objects.filter(source__source_type=SourceType.MANUAL_UPLOAD).count() == 1
    finally:
        _cleanup(first, msg)


@pytest.mark.django_db
def test_convert_rejects_message_without_attachments() -> None:
    msg = _make_court_message()
    msg.has_attachments = False
    msg.attachments_meta = []
    msg.save(update_fields=["has_attachments", "attachments_meta"])

    try:
        with pytest.raises(ValidationException) as exc:
            convert_to_material_pack(msg)
        assert exc.value.code == "NO_ATTACHMENTS"
    finally:
        _cleanup(msg)


@pytest.mark.django_db
def test_convert_rejects_already_material_pack() -> None:
    from django.core.files.uploadedfile import SimpleUploadedFile

    pack = create_manual_message(
        [SimpleUploadedFile("POA.pdf", b"%PDF-1.4 x", content_type="application/pdf")],
        subject="已是材料包",
    )
    try:
        with pytest.raises(ValidationException) as exc:
            convert_to_material_pack(pack)
        assert exc.value.code == "ALREADY_MATERIAL_PACK"
    finally:
        _cleanup(pack)


@pytest.mark.django_db
def test_convert_skips_failed_attachment_but_keeps_others(monkeypatch: pytest.MonkeyPatch) -> None:
    """一张网历史附件过期是现场常态：一份取不到不该让整次转换失败。"""
    msg = _make_court_message()
    monkeypatch.setattr(
        "apps.message_hub.services.get_fetcher",
        lambda _t, _s=None: _StubFetcher({0: b"%PDF-1.4 first"}),  # part_index=1 故意缺失
    )

    pack = convert_to_material_pack(msg)

    try:
        assert len(pack.attachments_meta) == 1
        assert pack.attachments_meta[0]["original_filename"] == "court_0.pdf"
    finally:
        _cleanup(pack, msg)


@pytest.mark.django_db
def test_convert_fails_when_every_attachment_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    msg = _make_court_message()
    monkeypatch.setattr(
        "apps.message_hub.services.get_fetcher",
        lambda _t, _s=None: _StubFetcher({}),
    )

    try:
        with pytest.raises(ValidationException) as exc:
            convert_to_material_pack(msg)
        assert exc.value.code == "ATTACHMENTS_UNAVAILABLE"
        # 失败不能留下半成品材料包
        assert InboxMessage.objects.filter(source__source_type=SourceType.MANUAL_UPLOAD).count() == 0
    finally:
        _cleanup(msg)


def _make_imap_source(
    *, auto_convert_since: datetime | None, credential: AccountCredential | None = None
) -> MessageSource:
    return MessageSource.objects.create(
        source_type=SourceType.IMAP,
        display_name="案件邮箱（测试）",
        credential=credential,
        is_enabled=True,
        sync_since=timezone.now(),
        auto_convert_since=auto_convert_since,
    )


def _make_credential_owner() -> tuple[AccountCredential, Lawyer]:
    """建一个律师 + 他的 IMAP 凭证：自动转出的材料包应当归到这个律师名下。"""
    firm = LawFirm.objects.create(name=f"转材料包测试律所-{uuid4().hex[:8]}")
    lawyer = Lawyer.objects.create_user(
        username=f"conv_owner_{uuid4().hex[:8]}",
        real_name="转包律师",
        law_firm=firm,
    )
    credential = AccountCredential.objects.create(
        lawyer=lawyer,
        site_name="conv_owner_site",
        account=f"conv_{uuid4().hex[:8]}",
        password="test_pass",  # pragma: allowlist secret
    )
    return credential, lawyer


def _make_imap_message(
    source: MessageSource,
    *,
    received_at: datetime,
    attachment_on_disk: bool = True,
) -> InboxMessage:
    meta: dict[str, object] = {
        "filename": "回传件.pdf",
        "original_filename": "回传件.pdf",
        "content_type": "application/pdf",
        "size": 12,
        "part_index": 0,
    }
    if attachment_on_disk:
        rel_path = default_storage.save(
            f"message_hub/imap/{source.pk}/{uuid4().hex}/0_回传件.pdf",
            ContentFile(b"%PDF-1.4 local"),
        )
        meta["local_path"] = rel_path
    return InboxMessage.objects.create(
        source=source,
        message_id=f"imap-msg-{uuid4().hex}",
        subject="回传件",
        sender="客户",
        received_at=received_at,
        has_attachments=True,
        attachments_meta=[meta],
    )


def _source_stub(since: datetime | None, source_type: str = "imap") -> SimpleNamespace:
    """够 ``auto_convert_ready`` / ``auto_convert_for_source`` 用的最小来源替身（不落库）。"""
    return SimpleNamespace(auto_convert_since=since, source_type=source_type, display_name="测试邮箱")


class TestAutoConvertGate:
    def test_disabled_without_since(self) -> None:
        assert auto_convert_ready(_source_stub(None)) is False

    def test_enabled_for_imap_with_since(self) -> None:
        assert auto_convert_ready(_source_stub(timezone.now())) is True

    def test_non_imap_source_never_auto_converts(self) -> None:
        """一张网送达 / 材料包本身已经是终点：自动再生成一条材料包只是重复。"""
        assert auto_convert_ready(_source_stub(timezone.now(), source_type="court")) is False

    @pytest.mark.parametrize(("since", "source_type"), [(None, "imap"), (timezone.now(), "court")])
    def test_disabled_source_is_zero_query(self, since: datetime | None, source_type: str) -> None:
        """没开自动转材料包 → 直接全 0。

        本条**没有** ``pytest.mark.django_db``：实现若偷偷先查一次库，pytest-django 会直接报
        "Database access not allowed"——这条断言本身就是零查询契约。
        """
        assert auto_convert_for_source(_source_stub(since, source_type)) == {
            "examined": 0,
            "converted": 0,
            "skipped": 0,
        }


@pytest.mark.django_db
def test_auto_convert_turns_local_imap_attachment_into_pack(monkeypatch: pytest.MonkeyPatch) -> None:
    source = _make_imap_source(auto_convert_since=timezone.now() - timedelta(hours=2))
    msg = _make_imap_message(source, received_at=timezone.now())
    monkeypatch.setattr(
        "apps.message_hub.services.get_fetcher",
        lambda _t, _s=None: _StubFetcher({0: b"%PDF-1.4 local"}),
    )

    stats = auto_convert_for_source(source)
    msg.refresh_from_db()
    pack = InboxMessage.objects.filter(pk=msg.converted_message_id).first()
    try:
        assert stats == {"examined": 1, "converted": 1, "skipped": 0}
        assert pack is not None and pack.source.source_type == SourceType.MANUAL_UPLOAD
        # 幂等：第二轮不再捞这条已转过的消息，也不会凭空多一个包
        assert auto_convert_for_source(source) == {"examined": 0, "converted": 0, "skipped": 0}
        assert InboxMessage.objects.filter(source__source_type=SourceType.MANUAL_UPLOAD).count() == 1
    finally:
        _cleanup(*(m for m in (pack, msg) if m is not None))


@pytest.mark.django_db
def test_auto_convert_skips_attachment_not_on_disk(monkeypatch: pytest.MonkeyPatch) -> None:
    """本地文件缺失时不能联网取：IMAP fetcher 会重连服务器拉整封邮件（尾部没有这个预算）。"""
    source = _make_imap_source(auto_convert_since=timezone.now() - timedelta(hours=2))
    msg = _make_imap_message(source, received_at=timezone.now(), attachment_on_disk=False)
    monkeypatch.setattr(
        "apps.message_hub.services.get_fetcher",
        lambda _t, _s=None: _StubFetcher({0: b"%PDF-1.4 local"}),
    )

    try:
        assert auto_convert_for_source(source) == {"examined": 1, "converted": 0, "skipped": 1}
        msg.refresh_from_db()
        assert msg.converted_message_id is None
        assert InboxMessage.objects.filter(source__source_type=SourceType.MANUAL_UPLOAD).count() == 0
    finally:
        _cleanup(msg)


@pytest.mark.django_db
def test_auto_convert_pack_visible_to_credential_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    """自动转出的材料包必须对凭证属主可见。

    包的来源是 manual_upload（没有凭证），可见性只能靠 ``uploaded_by`` 命中
    ``inbox_access`` 的第一条判据；两条判据都不命中时只有管理员看得见，而原邮件已
    被标成「已转」——律师从收件箱点进去直达 404 死链。
    """
    credential, lawyer = _make_credential_owner()
    source = _make_imap_source(auto_convert_since=timezone.now() - timedelta(hours=2), credential=credential)
    msg = _make_imap_message(source, received_at=timezone.now())
    monkeypatch.setattr(
        "apps.message_hub.services.get_fetcher",
        lambda _t, _s=None: _StubFetcher({0: b"%PDF-1.4 local"}),
    )

    auto_convert_for_source(source)
    msg.refresh_from_db()
    pack = InboxMessage.objects.filter(pk=msg.converted_message_id).first()
    try:
        assert pack is not None
        assert pack.uploaded_by_id == lawyer.pk
        assert can_view_message(lawyer, pack) is True
        assert visible_messages_qs(lawyer).filter(pk=pack.pk).exists()
    finally:
        _cleanup(*(m for m in (pack, msg) if m is not None))


@pytest.mark.django_db
def test_convert_backfills_owner_of_existing_pack(monkeypatch: pytest.MonkeyPatch) -> None:
    """复用已有包时补写缺失归属：早期自动链路漏传上传人留下的包能自愈。"""
    credential, lawyer = _make_credential_owner()
    source = _make_imap_source(auto_convert_since=timezone.now() - timedelta(hours=2), credential=credential)
    msg = _make_imap_message(source, received_at=timezone.now())
    monkeypatch.setattr(
        "apps.message_hub.services.get_fetcher",
        lambda _t, _s=None: _StubFetcher({0: b"%PDF-1.4 local"}),
    )

    # 先按早期的样子转一次（不带上传人）——此时律师看不见这个包
    orphan_pack = convert_to_material_pack(msg)
    assert orphan_pack.uploaded_by_id is None
    assert can_view_message(lawyer, orphan_pack) is False

    # 再转一次（律师手动点 / 下一轮自动）：复用同一个包，并补写归属
    healed_pack = convert_to_material_pack(InboxMessage.objects.get(pk=msg.pk), uploaded_by=lawyer)
    try:
        assert healed_pack.pk == orphan_pack.pk
        healed_pack.refresh_from_db()
        assert healed_pack.uploaded_by_id == lawyer.pk
        assert can_view_message(lawyer, healed_pack) is True
    finally:
        _cleanup(healed_pack, msg)


@pytest.mark.django_db
def test_auto_convert_respects_since() -> None:
    since = timezone.now()
    source = _make_imap_source(auto_convert_since=since)
    msg = _make_imap_message(source, received_at=since - timedelta(hours=1))

    try:
        assert auto_convert_for_source(source) == {"examined": 0, "converted": 0, "skipped": 0}
        msg.refresh_from_db()
        assert msg.converted_message_id is None
    finally:
        _cleanup(msg)
