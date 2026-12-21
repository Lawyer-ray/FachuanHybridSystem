"""转材料包「跳过附件」的留痕测试。

存在理由：`convert_to_material_pack` 遇到取不回的附件只 `logger.warning` 后跳过，
律师看到的是一个**安静地少了几份文件**的材料包，事后翻日志也对不上是哪条消息的
哪份附件。本模块钉住三件事：

1. 跳过的附件把原因写回**源消息**的 `attachments_meta[].convert_skipped`；
2. 全部取不回时（整次转换报错）留痕也不能丢——自动链路每轮都会重试，
   那是事后唯一能看出「为什么一直转不出来」的线索；
3. 重试成功后标记必须被撤掉（自愈），否则包是完整的也一直显示缺件。

全部测试数据（案号 / 文件名 / 正文）都是虚构的。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from django.utils import timezone

from apps.core.exceptions import ValidationException
from apps.message_hub.models import InboxMessage, MessageSource, SourceType
from apps.message_hub.services.inbox_convert_service import convert_to_material_pack


class _StubFetcher:
    """冒充外部来源 fetcher：按 part_index 返回固定字节（不碰真实 IMAP / 一张网）。"""

    def __init__(self, payloads: dict[int, bytes]) -> None:
        self.payloads = payloads

    def fetch_new_messages(self, source: MessageSource, *, window_days: int | None = None) -> int:
        return 0

    def download_attachment(self, source: MessageSource, message_id: str, part_index: int) -> tuple[bytes, str, str]:
        if part_index not in self.payloads:
            raise ValueError(f"附件不存在: part={part_index}")
        return self.payloads[part_index], f"送达_{part_index}.pdf", "application/pdf"


@pytest.fixture(autouse=True)
def _isolated_media_root(tmp_path: Path, settings: Any) -> None:
    """MEDIA_ROOT 钉到临时目录：转材料包会真的把附件落盘，不碰开发环境真实 media。"""
    settings.MEDIA_ROOT = tmp_path / "media"


def _make_message() -> InboxMessage:
    source = MessageSource.objects.create(
        source_type=SourceType.COURT,
        display_name="一张网收件箱（跳过留痕测试）",
        credential=None,
        is_enabled=True,
        sync_since=timezone.now(),
    )
    return InboxMessage.objects.create(
        source=source,
        message_id="court-skip-marker-1",
        subject="（20XX）粤0606民初XXXX号 - 送达材料",
        sender="某某人民法院",
        received_at=timezone.now(),
        has_attachments=True,
        attachments_meta=[
            {
                "filename": "起诉状.pdf",
                "original_filename": "起诉状.pdf",
                "content_type": "application/pdf",
                "size": 13,
                "part_index": 0,
            },
            {
                "filename": "证据清单.pdf",
                "original_filename": "证据清单.pdf",
                "content_type": "application/pdf",
                "size": 12,
                "part_index": 1,
            },
        ],
    )


def _patch_fetcher(monkeypatch: pytest.MonkeyPatch, payloads: dict[int, bytes]) -> None:
    monkeypatch.setattr("apps.message_hub.services.get_fetcher", lambda _t, _s=None: _StubFetcher(payloads))


@pytest.mark.django_db
def test_跳过的附件把原因写回源消息(monkeypatch: pytest.MonkeyPatch) -> None:
    msg = _make_message()
    # part_index=1 故意缺失：模拟一张网历史附件已过期
    _patch_fetcher(monkeypatch, {0: b"%PDF-1.4 first"})

    pack = convert_to_material_pack(msg)

    source = InboxMessage.objects.get(pk=msg.pk)
    moved, skipped = source.attachments_meta
    assert "convert_skipped" not in moved, "搬成功的附件不该被标成跳过"
    mark = skipped["convert_skipped"]
    assert mark["reason"].startswith("ValueError:"), mark
    assert "附件不存在: part=1" in mark["reason"], mark
    # ISO 时间戳要能被前端 / 排查脚本直接 parse
    datetime.fromisoformat(mark["at"])
    # 留痕只加一个键，其余元信息原样保留
    assert skipped["original_filename"] == "证据清单.pdf"
    assert skipped["size"] == 12
    assert len(pack.attachments_meta) == 1


@pytest.mark.django_db
def test_全部取不回时留痕也要活下来(monkeypatch: pytest.MonkeyPatch) -> None:
    """整次转换报错也要留痕：自动链路每轮重试，没有它就看不出失败原因。"""
    msg = _make_message()
    _patch_fetcher(monkeypatch, {})

    with pytest.raises(ValidationException) as exc:
        convert_to_material_pack(msg)
    assert exc.value.code == "ATTACHMENTS_UNAVAILABLE"

    failed = InboxMessage.objects.get(pk=msg.pk)
    assert failed.converted_message_id is None, "全失败不能留下半成品材料包"
    assert all("convert_skipped" in att for att in failed.attachments_meta)
    assert InboxMessage.objects.filter(source__source_type=SourceType.MANUAL_UPLOAD).count() == 0


@pytest.mark.django_db
def test_重试成功后清掉旧留痕(monkeypatch: pytest.MonkeyPatch) -> None:
    """上一次失败留下的标记在重试成功后就是假消息，必须自愈。"""
    msg = _make_message()
    _patch_fetcher(monkeypatch, {})
    with pytest.raises(ValidationException):
        convert_to_material_pack(msg)
    assert all("convert_skipped" in att for att in InboxMessage.objects.get(pk=msg.pk).attachments_meta)

    _patch_fetcher(monkeypatch, {0: b"%PDF-1.4 first", 1: b"%PDF-1.4 second"})
    pack = convert_to_material_pack(InboxMessage.objects.get(pk=msg.pk))

    healed = InboxMessage.objects.get(pk=msg.pk)
    assert all("convert_skipped" not in att for att in healed.attachments_meta), healed.attachments_meta
    assert healed.converted_message_id == pack.pk
    assert len(pack.attachments_meta) == 2


@pytest.mark.django_db
def test_重试只清掉这次搬成功的留痕(monkeypatch: pytest.MonkeyPatch) -> None:
    """自愈要按附件逐条生效：这次仍取不回的那份，标记得留着。"""
    msg = _make_message()
    _patch_fetcher(monkeypatch, {})
    with pytest.raises(ValidationException):
        convert_to_material_pack(msg)

    _patch_fetcher(monkeypatch, {0: b"%PDF-1.4 first"})
    pack = convert_to_material_pack(InboxMessage.objects.get(pk=msg.pk))

    healed = InboxMessage.objects.get(pk=msg.pk)
    assert "convert_skipped" not in healed.attachments_meta[0]
    assert healed.attachments_meta[1]["convert_skipped"]["reason"].startswith("ValueError:")
    assert len(pack.attachments_meta) == 1
