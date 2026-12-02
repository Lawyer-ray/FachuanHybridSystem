"""回传件取字的**引擎切换**契约：PaddleOCR-VL 优先 + 本地兜底。

为什么单独一层用例：``test_ocr_fill.py`` 把 ``_ocr_page`` 整个替换掉了，验的是选页 / 预算 /
失败分级；而「云端认不出时会不会真的回落本地」恰恰发生在 ``_ocr_page`` 里面，那边看不见。

**一律不跑真引擎**：三个调用点全部 monkeypatch（``_render_page_png`` / ``_recognize_png_cloud`` /
``_ocr_service``）。真跑一次 PaddleOCR-VL 是提交作业 + 轮询，几十秒起，还会花额度。

口径（与 `ocr_fill` 模块文档一致，改代码前先读这里）：

- 默认 ``local``：云端一次都不调（没配 Key 的环境不该因为一个默认值去排云端队）；
- ``paddleocr_vl`` / ``auto``：先云端，**云端抛异常或返回空串都回落本地**；
- 环境变量写错值：按 ``local`` 跑 + 一条告警（配错字符串不能让核对停掉）。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest

from apps.doc_verify.services.anchor import ocr_fill
from apps.doc_verify.services.anchor.extract import PAGE_TEXT_SEPARATOR
from apps.doc_verify.services.anchor.ocr_fill import (
    ENGINE_LOCAL,
    ENGINE_PADDLEOCR_VL,
    OCR_ENGINE_ENV,
    fill_text_with_ocr,
)

_LOGGER_NAME = "apps.doc_verify.services.anchor.ocr_fill"


class _LocalStub:
    """本地引擎替身：记录被调了几次，返回固定文本。"""

    def __init__(self, text: str = "本地认出来的字") -> None:
        self.text = text
        self.calls = 0

    def recognize_bytes(self, image_bytes: bytes) -> str:
        self.calls += 1
        return self.text


def _install(
    monkeypatch: pytest.MonkeyPatch,
    *,
    cloud: Callable[..., str] | None = None,
    local: _LocalStub | None = None,
) -> tuple[list[int], _LocalStub]:
    """装好三个替身：渲染返回固定 PNG、云端按给定行为、本地计数。"""
    cloud_calls: list[int] = []
    local_stub = local or _LocalStub()

    monkeypatch.setattr(ocr_fill, "_render_page_png", lambda data, page_index: b"png")
    monkeypatch.setattr(ocr_fill, "_ocr_service", lambda: local_stub)

    def _cloud(image_png: bytes, *, page_index: int) -> str:
        cloud_calls.append(page_index)
        assert cloud is not None
        return cloud(image_png, page_index=page_index)

    if cloud is not None:
        monkeypatch.setattr(ocr_fill, "_recognize_png_cloud", _cloud)
    return cloud_calls, local_stub


def _blank_pages(count: int) -> str:
    """``count`` 页、每页都没有正文（触发 OCR 的那种）。"""
    return PAGE_TEXT_SEPARATOR.join([""] * count)


class TestDefaultStaysLocal:
    def test_no_env_means_local_and_cloud_is_never_called(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(OCR_ENGINE_ENV, raising=False)

        def _boom(*_: Any, **__: Any) -> str:
            raise AssertionError("默认配置下不该碰云端引擎")

        cloud_calls, local = _install(monkeypatch, cloud=_boom)

        result = fill_text_with_ocr(b"pdf", page_count=1, existing_text=_blank_pages(1))

        assert cloud_calls == []
        assert local.calls == 1
        assert result.engine == ENGINE_LOCAL
        assert result.text.strip() == "本地认出来的字"

    def test_explicit_local_is_the_same(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(OCR_ENGINE_ENV, "local")
        cloud_calls, local = _install(
            monkeypatch,
            cloud=lambda *a, **k: pytest.fail("local 模式不该调云端"),
        )

        result = fill_text_with_ocr(b"pdf", page_count=1, existing_text=_blank_pages(1))

        assert cloud_calls == []
        assert local.calls == 1
        assert result.engine == ENGINE_LOCAL


class TestPaddleVlPreferred:
    def test_cloud_text_wins_and_local_is_untouched(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(OCR_ENGINE_ENV, ENGINE_PADDLEOCR_VL)
        cloud_calls, local = _install(monkeypatch, cloud=lambda *a, **k: "PaddleOCR-VL 认出来的字")

        result = fill_text_with_ocr(b"pdf", page_count=1, existing_text=_blank_pages(1))

        assert cloud_calls == [1]
        assert local.calls == 0, "云端认出来了就不该再花本地的钱"
        assert result.engine == ENGINE_PADDLEOCR_VL
        assert result.text.strip() == "PaddleOCR-VL 认出来的字"

    def test_auto_alias_behaves_like_paddle_vl(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(OCR_ENGINE_ENV, "auto")
        cloud_calls, _ = _install(monkeypatch, cloud=lambda *a, **k: "云端")

        result = fill_text_with_ocr(b"pdf", page_count=1, existing_text=_blank_pages(1))

        assert cloud_calls == [1]
        assert result.engine == ENGINE_PADDLEOCR_VL


class TestFallbackToLocal:
    def test_empty_cloud_text_falls_back_to_local(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """云端「成功但一个字都没认出」也必须回落——否则这一页就白核了。"""
        monkeypatch.setenv(OCR_ENGINE_ENV, ENGINE_PADDLEOCR_VL)
        _, local = _install(monkeypatch, cloud=lambda *a, **k: "   ")

        result = fill_text_with_ocr(b"pdf", page_count=1, existing_text=_blank_pages(1))

        assert local.calls == 1
        assert result.text.strip() == "本地认出来的字"
        assert result.pages_filled == (1,)

    def test_cloud_transport_error_falls_back_to_local(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """云端抖动不该让整次核对变灰色：httpx 错误必须被吞成「回落本地」。

        这里故意**不**替换 ``_recognize_png_cloud``：要让真的 helper 去接住 httpx 异常，
        否则验的是替身的 try/except，而不是生产代码的那一段。
        """
        monkeypatch.setenv(OCR_ENGINE_ENV, ENGINE_PADDLEOCR_VL)
        _, local = _install(monkeypatch)

        class _FlakyEngine:
            def __init__(self) -> None:
                pass

            def recognize_bytes(self, image_bytes: bytes) -> Any:
                raise httpx.ConnectError("连不上 paddleocr")

        monkeypatch.setattr(
            "apps.automation.services.ocr.paddleocr_api_service.PaddleOCRApiEngine",
            _FlakyEngine,
        )

        result = fill_text_with_ocr(b"pdf", page_count=1, existing_text=_blank_pages(1))

        assert local.calls == 1
        assert result.engine == ENGINE_PADDLEOCR_VL, "策略仍是云端优先，回落细节在日志里"
        assert result.text.strip() == "本地认出来的字"

    def test_real_cloud_helper_swallows_engine_errors(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """``_recognize_png_cloud`` 自己也要吞异常（不被上层的替身掩盖）。"""

        class _BrokenEngine:
            def __init__(self) -> None:
                raise RuntimeError("PADDLEOCR_JOB_API_URL 未配置")

        monkeypatch.setattr(
            "apps.automation.services.ocr.paddleocr_api_service.PaddleOCRApiEngine",
            _BrokenEngine,
        )

        assert ocr_fill._recognize_png_cloud(b"png", page_index=3) == ""


class TestBadConfig:
    def test_unknown_value_warns_and_runs_local(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv(OCR_ENGINE_ENV, "PaddleVL")
        _, local = _install(monkeypatch, cloud=lambda *a, **k: pytest.fail("写错值不该走云端"))

        with caplog.at_level("WARNING", logger=_LOGGER_NAME):
            result = fill_text_with_ocr(b"pdf", page_count=1, existing_text=_blank_pages(1))

        assert local.calls == 1
        assert result.engine == ENGINE_LOCAL
        assert any("不是已知取值" in record.getMessage() for record in caplog.records)
