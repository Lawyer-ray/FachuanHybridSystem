"""pydantic-ai 上下文硬化：多模态闸门 + 进程内历史水位 + 摘要/缓存漏斗随预算伸缩。

本文件钉四件事，每件都对应一个「静默」的现场故障：

A. **跳过必提示**：附件引用 id 查不到、``storage_path`` 为空时，``build_user_prompt`` 必须把
   这条写进提示词。原来的两个 ``continue`` 是静默的——模型以为自己看过图，回答「图上没有
   该条款」，律师会当成系统读错了合同。
B. **像素闸门**：图片只读文件头量宽高，长边超 ``attachment_render.types.MAX_EDGE_PX``
   （同源常量）就跳过并提示，而不是把 4000 万像素塞给上游再被缩回 1568px。
C. **进程内历史水位**：``_HISTORY_STORE`` 只存剥离二进制的版本，且总字节超水位时驱逐
   最旧会话并留 WARNING——条数上限（128）管不住「每条多大」，长驻 worker 会被历史撑爆。
D. **漏斗随预算伸缩**：跨进程缓存载荷上限（原 512 KiB 硬编码）与摘要输入字符漏斗
   （原 36_000 硬编码）都按上下文预算派生，同时保留天花板防止把摘要模型自己顶爆。

不连库：``AgentAttachment.objects`` 在用例里换成内存表；不联网：缓存用 Django locmem。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from apps.agent.backends import pydantic_ai_history as hist_mod
from apps.agent.backends import pydantic_ai_multimodal as mm_mod

pytestmark = [pytest.mark.unit]

#: 用例里的附件 id：一个「查不到」、一个「查得到但 storage_path 为空」、两个尺寸/体积不同的图。
_AID_MISSING = "00000000-0000-4000-8000-000000000000"
_AID_EMPTY_PATH = "11111111-1111-4111-8111-111111111111"
_AID_BIG = "22222222-2222-4222-8222-222222222222"
_AID_SMALL = "33333333-3333-4333-8333-333333333333"

_HISTORY_LOGGER = "apps.agent.backends.pydantic_ai_history"


# ── 图片头构造器（只造头，不造像素：闸门本来就只读头）─────────────────


def _png(width: int, height: int) -> bytes:
    """最小 PNG 头：8 字节签名 + IHDR（宽高 + 位深/色型/压缩/过滤/隔行）。"""
    ihdr = width.to_bytes(4, "big") + height.to_bytes(4, "big") + b"\x08\x02\x00\x00\x00"
    return b"\x89PNG\r\n\x1a\n" + (13).to_bytes(4, "big") + b"IHDR" + ihdr


def _jpeg(width: int, height: int) -> bytes:
    """SOI + APP0(JFIF) + SOF0 + EOI：宽高在 SOF0 段内 ``+7..+9`` / ``+5..+7``。"""
    app0 = b"\xff\xe0" + (16).to_bytes(2, "big") + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof0 = (
        b"\xff\xc0"
        + (17).to_bytes(2, "big")
        + b"\x08"
        + height.to_bytes(2, "big")
        + width.to_bytes(2, "big")
        + b"\x03\x01\x22\x00\x02\x11\x01\x03\x11\x01"
    )
    return b"\xff\xd8" + app0 + sof0 + b"\xff\xd9"


def _gif(width: int, height: int) -> bytes:
    """GIF89a 逻辑屏（宽高小端在 6..10）。"""
    return b"GIF89a" + width.to_bytes(2, "little") + height.to_bytes(2, "little") + b"\x00" * 9


def _webp_lossless(width: int, height: int) -> bytes:
    """VP8L：1 字节签名 + 14 位宽减一 + 14 位高减一。"""
    bits = (width - 1) | ((height - 1) << 14)
    payload = b"\x2f" + bits.to_bytes(4, "little")
    header = b"RIFF" + (4 + 8 + len(payload)).to_bytes(4, "little") + b"WEBP" + b"VP8L"
    return header + len(payload).to_bytes(4, "little") + payload


def _webp_extended(width: int, height: int) -> bytes:
    """VP8X：4 字节标志/保留位 + 24 位画布宽减一 + 24 位画布高减一。"""
    payload = b"\x00\x00\x00\x00" + (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
    header = b"RIFF" + (4 + 8 + len(payload)).to_bytes(4, "little") + b"WEBP" + b"VP8X"
    return header + len(payload).to_bytes(4, "little") + payload


# ── 附件表 / MEDIA_ROOT 替身（不连库、不碰真实上传目录）──────────────


@dataclass
class _AttachmentRow:
    attachment_id: str
    storage_path: str = ""
    filename: str = ""
    mime: str = "image/png"
    size: int = 0


def _patch_media_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    from django.conf import settings as dj_settings

    monkeypatch.setattr(dj_settings, "MEDIA_ROOT", str(tmp_path))
    return tmp_path


def _patch_attachments(monkeypatch: pytest.MonkeyPatch, rows: list[_AttachmentRow]) -> None:
    """把 ``AgentAttachment.objects`` 换成内存表：本文件只验闸门逻辑，不需要库。"""
    from apps.agent import models as agent_models

    class _FakeManager:
        def filter(self, **_kwargs: Any) -> list[_AttachmentRow]:
            return list(rows)

    class _FakeAttachment:
        objects = _FakeManager()

    monkeypatch.setattr(agent_models, "AgentAttachment", _FakeAttachment)


def _session() -> Any:
    return SimpleNamespace(session_id="sess-ctx-hardening", pk=7)


# ── A. 引用缺失 / storage_path 为空 → skip_notice ───────────────────────


@pytest.mark.asyncio
async def test_missing_reference_and_empty_storage_path_emit_skip_notices(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_media_root(tmp_path, monkeypatch)
    _patch_attachments(
        monkeypatch,
        [_AttachmentRow(attachment_id=_AID_EMPTY_PATH, storage_path="", filename="空路径.png")],
    )
    prompt = (
        "请审阅这两张截图 "
        f"[已上传附件：空路径.png (attachment_id={_AID_EMPTY_PATH})] "
        f"[已上传附件：丢失.png (attachment_id={_AID_MISSING})]"
    )

    parts = await mm_mod.build_user_prompt(prompt, session=_session(), user_id=42, isolated=False)

    assert isinstance(parts, str)  # 一张图都没直入，仍是纯文本
    assert "引用未找到" in parts and _AID_MISSING in parts
    assert "空路径.png" in parts and "附件文件路径为空" in parts
    # 提示语要明确禁止「假装看过」，否则模型会把缺图当成「图上没有这一条」
    assert "请勿假定已看到其画面" in parts


def test_load_image_parts_reports_every_skip_instead_of_silent_continue(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_media_root(tmp_path, monkeypatch)
    _patch_attachments(
        monkeypatch,
        [_AttachmentRow(attachment_id=_AID_EMPTY_PATH, storage_path="", filename="空路径.png")],
    )

    loaded, notices = mm_mod._load_image_parts_sync(
        attachment_ids=[_AID_MISSING, _AID_EMPTY_PATH],
        session=_session(),
        user_id=42,
    )

    assert loaded == []
    assert len(notices) == 2, notices
    assert "引用未找到" in notices[0]
    assert "附件文件路径为空" in notices[1]


# ── B. 像素闸门 ──────────────────────────────────────────────────────


def test_probe_image_edge_reads_headers_only_for_all_direct_formats() -> None:
    blobs = {
        "png": (_png(1568, 900), (1568, 900)),
        "jpeg": (_jpeg(4032, 3024), (4032, 3024)),
        "gif": (_gif(800, 600), (800, 600)),
        "webp-lossless": (_webp_lossless(1200, 630), (1200, 630)),
        "webp-extended": (_webp_extended(2400, 1600), (2400, 1600)),
    }
    for name, (blob, expected) in blobs.items():
        # 先钉住「这些字节确实会被当作合法图片」——否则尺寸断言只是在验测试自己
        assert mm_mod.sniff_image_mime(blob) is not None, name
        assert mm_mod.probe_image_edge(blob) == expected, name

    # 解不出尺寸不构成跳过理由：非图片与截断头都返回 None，由魔数校验那道闸负责拒绝
    assert mm_mod.probe_image_edge(b"<svg onload=alert(1)>" + b"A" * 32) is None
    assert mm_mod.probe_image_edge(_png(10, 10)[:20]) is None
    assert mm_mod.probe_image_edge(b"\x89PNG") is None


def test_pixel_gate_reuses_render_max_edge_and_skips_oversized_image(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from apps.agent.services.attachment_render.types import MAX_EDGE_PX

    # 单一真值源：直入闸门与页图渲染共用同一个长边口径
    assert mm_mod._max_edge_px() == MAX_EDGE_PX
    assert MAX_EDGE_PX >= 1024

    _patch_media_root(tmp_path, monkeypatch)
    oversized = _png(MAX_EDGE_PX + 1, 900)
    inside = _png(MAX_EDGE_PX, 900)
    (tmp_path / "big.png").write_bytes(oversized)
    (tmp_path / "small.png").write_bytes(inside)
    _patch_attachments(
        monkeypatch,
        [
            _AttachmentRow(attachment_id=_AID_BIG, storage_path="big.png", filename="巨幅.png", size=len(oversized)),
            _AttachmentRow(attachment_id=_AID_SMALL, storage_path="small.png", filename="合同.png", size=len(inside)),
        ],
    )

    loaded, notices = mm_mod._load_image_parts_sync(
        attachment_ids=[_AID_BIG, _AID_SMALL],
        session=_session(),
        user_id=42,
    )

    assert [mime for _data, mime in loaded] == ["image/png"]
    assert loaded[0][0] == inside  # 恰好等于上限的图仍然直入（闸门是「超过」才拦）
    assert len(notices) == 1, notices
    assert "巨幅.png" in notices[0]
    assert f"长边超过 {MAX_EDGE_PX}px" in notices[0]


# ── C. 进程内历史：剥离二进制 + 总字节水位 ────────────────────────────


def test_save_session_history_puts_stripped_binary_copy_into_hot_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pydantic_ai.messages import BinaryContent, ModelRequest, UserPromptPart

    monkeypatch.delenv(hist_mod.HISTORY_STORE_MAX_BYTES_ENV, raising=False)
    store = hist_mod.get_history_store()
    store.clear()
    session: Any = SimpleNamespace(session_id="sess-strip-hot")
    messages: list[Any] = [
        ModelRequest(
            parts=[
                UserPromptPart(
                    content=[
                        "请审阅合同截图",
                        BinaryContent(data=b"\x89PNG\r\n\x1a\n" + b"Z" * 4096, media_type="image/png"),
                    ]
                )
            ]
        )
    ]

    try:
        hist_mod.save_session_history(session=session, messages=messages, isolated=False)
        hot = store.get("sess-strip-hot")

        assert hot is not None
        assert hot[0].parts[0].content == ["请审阅合同截图", "[历史多模态附件:image/png]"]
        # 水位账本记的是剥离后的体积：几 KiB 二进制不能继续钉在进程里
        assert store.total_bytes < 1024
    finally:
        store.clear()


def test_store_strips_binary_parts_on_tool_returns_too() -> None:
    from pydantic_ai.messages import BinaryContent, ModelRequest, ToolReturnPart, UserPromptPart

    store = hist_mod._SessionHistoryStore(max_sessions=4, max_bytes=8 * 1024 * 1024)
    store.save(
        "sess-strip-tool",
        [
            ModelRequest(parts=[UserPromptPart(content="读第 1 页")]),
            ModelRequest(
                parts=[
                    ToolReturnPart(
                        tool_name="read_agent_attachment",
                        content=[
                            "第 1 页正文",
                            BinaryContent(data=b"\xff\xd8\xff" + b"Q" * 2048, media_type="image/jpeg"),
                        ],
                        tool_call_id="call-1",
                    )
                ]
            ),
        ],
    )

    hot = store.get("sess-strip-tool")
    assert hot is not None
    assert hot[1].parts[0].content == ["第 1 页正文", "[历史多模态附件:image/jpeg]"]
    assert store.total_bytes < 1024


def test_store_byte_watermark_evicts_oldest_session_and_warns(caplog: pytest.LogCaptureFixture) -> None:
    from pydantic_ai.messages import ModelRequest, UserPromptPart

    caplog.set_level(logging.WARNING, logger=_HISTORY_LOGGER)
    store = hist_mod._SessionHistoryStore(max_sessions=8, max_bytes=1_000)
    for sid, text in (("sess-old", "甲" * 300), ("sess-mid", "乙" * 300), ("sess-new", "丙" * 300)):
        store.save(sid, [ModelRequest(parts=[UserPromptPart(content=text)])])

    assert store.get("sess-old") is None  # 驱逐的是最旧的那份
    assert store.get("sess-mid") is not None
    assert store.get("sess-new") is not None
    assert store.total_bytes <= 1_000
    assert "驱逐最旧会话" in caplog.text
    assert "reason=总字节超水位" in caplog.text


def test_store_drops_oversized_single_session_with_warning(caplog: pytest.LogCaptureFixture) -> None:
    from pydantic_ai.messages import ModelRequest, UserPromptPart

    caplog.set_level(logging.WARNING, logger=_HISTORY_LOGGER)
    store = hist_mod._SessionHistoryStore(max_sessions=4, max_bytes=1_000)
    store.save("sess-huge", [ModelRequest(parts=[UserPromptPart(content="丁" * 5_000)])])

    assert store.get("sess-huge") is None
    assert store.total_bytes == 0
    assert "单会话已超总字节水位" in caplog.text
    assert "本次不缓存" in caplog.text


def test_store_watermark_is_env_configurable_and_bad_value_warns(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger=_HISTORY_LOGGER)
    monkeypatch.delenv(hist_mod.HISTORY_STORE_MAX_BYTES_ENV, raising=False)

    assert hist_mod.DEFAULT_HISTORY_STORE_MAX_BYTES == 64 * 1024 * 1024
    assert hist_mod.history_store_max_bytes() == 64 * 1024 * 1024

    monkeypatch.setenv(hist_mod.HISTORY_STORE_MAX_BYTES_ENV, str(128 * 1024 * 1024))
    assert hist_mod.history_store_max_bytes() == 128 * 1024 * 1024

    # 配成 0 会让每次保存都自我驱逐（历史永远为空），钳到 1 MiB 下限
    monkeypatch.setenv(hist_mod.HISTORY_STORE_MAX_BYTES_ENV, "0")
    assert hist_mod.history_store_max_bytes() == 1024 * 1024

    monkeypatch.setenv(hist_mod.HISTORY_STORE_MAX_BYTES_ENV, "not-a-number")
    assert hist_mod.history_store_max_bytes() == hist_mod.DEFAULT_HISTORY_STORE_MAX_BYTES
    assert hist_mod.HISTORY_STORE_MAX_BYTES_ENV in caplog.text  # 配错不静默


def test_global_store_honors_env_watermark(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    from pydantic_ai.messages import ModelRequest, UserPromptPart

    caplog.set_level(logging.WARNING, logger=_HISTORY_LOGGER)
    store = hist_mod.get_history_store()
    store.clear()
    monkeypatch.setenv(hist_mod.HISTORY_STORE_MAX_BYTES_ENV, str(1024 * 1024))
    try:
        store.save("sess-water-a", [ModelRequest(parts=[UserPromptPart(content="戊" * 600_000)])])
        store.save("sess-water-b", [ModelRequest(parts=[UserPromptPart(content="己" * 600_000)])])

        assert store.get("sess-water-a") is None
        assert store.get("sess-water-b") is not None
        assert store.total_bytes <= 1024 * 1024
        assert "reason=总字节超水位" in caplog.text
    finally:
        store.clear()
        monkeypatch.delenv(hist_mod.HISTORY_STORE_MAX_BYTES_ENV, raising=False)


# ── D. 跨进程缓存上限与摘要漏斗随预算伸缩 ────────────────────────────


def test_shared_cache_cap_scales_with_context_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(hist_mod.CONTEXT_WINDOW_ENV, raising=False)
    monkeypatch.delenv(hist_mod.SHARED_CONTEXT_WINDOW_ENV, raising=False)

    # 默认 1M 预算 → 4,000,000 字节，不再是 512 KiB 硬编码
    assert hist_mod.history_cache_max_bytes() == 4_000_000
    assert hist_mod.history_cache_max_bytes() > 512 * 1024

    monkeypatch.setenv(hist_mod.CONTEXT_WINDOW_ENV, "128000")
    assert hist_mod.history_cache_max_bytes() == hist_mod.HISTORY_CACHE_MIN_BYTES

    monkeypatch.setenv(hist_mod.CONTEXT_WINDOW_ENV, "200000")
    assert hist_mod.history_cache_max_bytes() == 800_000

    # 预算配成天文数字时仍有天花板：Redis 是共享资源
    monkeypatch.setenv(hist_mod.CONTEXT_WINDOW_ENV, "4000000")
    assert hist_mod.history_cache_max_bytes() == hist_mod.HISTORY_CACHE_MAX_BYTES == 4 * 1024 * 1024


def test_shared_cache_overflow_warns_instead_of_silent_debug(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from django.core.cache import cache
    from pydantic_ai.messages import ModelRequest, UserPromptPart

    caplog.set_level(logging.WARNING, logger=_HISTORY_LOGGER)
    session_id = "sess-cache-cap"
    cache.delete(hist_mod._history_cache_key(session_id))
    messages: list[Any] = [ModelRequest(parts=[UserPromptPart(content="举证期限为下月十日。")])]

    # 正向对照：正常预算下确实写进了跨进程缓存
    hist_mod._save_to_shared_cache_sync(session_id, messages, model_name=None)
    assert cache.get(hist_mod._history_cache_key(session_id))
    cache.delete(hist_mod._history_cache_key(session_id))

    monkeypatch.setattr(hist_mod, "history_cache_max_bytes", lambda _model=None: 16)
    hist_mod._save_to_shared_cache_sync(session_id, messages, model_name=None)

    assert cache.get(hist_mod._history_cache_key(session_id)) is None
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert any("超跨进程缓存上限" in r.getMessage() for r in warnings), caplog.text


def test_summary_input_funnel_scales_with_budget_and_keeps_head_tail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pydantic_ai.messages import ModelRequest, UserPromptPart

    monkeypatch.delenv(hist_mod.CONTEXT_WINDOW_ENV, raising=False)
    monkeypatch.delenv(hist_mod.SHARED_CONTEXT_WINDOW_ENV, raising=False)

    # 1M 预算派生 80k 字符，正好撞到防爆上限
    assert hist_mod.summary_input_max_chars() == hist_mod.SUMMARY_INPUT_MAX_CHARS == 80_000

    monkeypatch.setenv(hist_mod.CONTEXT_WINDOW_ENV, "262144")
    assert hist_mod.summary_input_max_chars() == 20_971

    monkeypatch.setenv(hist_mod.CONTEXT_WINDOW_ENV, "64000")
    assert hist_mod.summary_input_max_chars() == hist_mod.SUMMARY_INPUT_MIN_CHARS == 12_000

    older = [ModelRequest(parts=[UserPromptPart(content="HEAD-锚点" + "X" * 3000)]) for _ in range(8)]
    older.append(ModelRequest(parts=[UserPromptPart(content="TAIL-锚点" + "Y" * 3000)]))

    rendered = hist_mod._render_messages_for_summary(older)
    # 64k 预算下漏斗收缩到 12k：旧的 36_000 硬编码比整个预算的 8% 还宽
    assert len(rendered) == 12_000
    assert "HEAD-锚点" in rendered
    assert "TAIL-锚点" in rendered

    # 显式口径（硬锚点台账 / 确定性兜底）仍按自己的小预算走
    assert len(hist_mod._render_messages_for_summary(older, max_chars=4_000)) == 4_000
