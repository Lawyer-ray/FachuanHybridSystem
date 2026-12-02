"""防复发：``verify_onlyoffice_plugin_e2e.py`` 的回调下载分支不得跟随重定向。

## 这条守卫挡的是哪个真回归

``_Handler.do_POST`` 的回调下载分支曾用 ``follow_redirects=True`` 取 DS 给的产物。
回环白名单（``_loopback_download_url``）只校验**首个** URL，所以只要 DS（或任何
能看到回调地址的一方）回一个 302 指向外部主机，httpx 就跟着把请求发出去——
白名单被整体绕过，这正是本段代码历史上唯一的真漏洞。

现在该 httpx 调用点带 ``# codeql[py/full-ssrf]`` 行内抑制，静态扫描对这条线永久
闭嘴，**行为测试是唯一还能报警的地方**。下面三条把边界钉死：

1. 调用点的关键字参数必须是 ``follow_redirects=False`` / ``trust_env=False``；
2. 3xx 必须显性拒绝且**不落盘**（没跟随 → 没有文件，也没有第二次请求）；
3. 非回环 URL 根本不该发起请求（``_loopback_download_url`` 返回 None 的分支）。

「302 不落盘」只有在「回环 URL 确实会落盘」时才不是永真断言，所以第 1 条顺带
验证正常下载会写出文件（空转控制）。

## 驱动方式

不起 socket 服务：``_Handler`` 虽是 ``BaseHTTPRequestHandler`` 子类，但 ``do_POST``
只用到 ``path`` / ``received`` / ``out_path`` / ``_read_body()`` / ``_send()`` 五个
成员，用 ``object.__new__`` 跳过构造再塞替身即可（详见 ``_make_handler``）。
不联网、不开子进程、不碰数据库。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest

pytestmark = pytest.mark.unit

#: 本文件在 ``backend/tests/ci/unit/scripts/`` 下：``parents[4]`` 是 ``backend/``，
#: 再上一级才是仓库根——被测脚本在**仓库根**的 ``scripts/``（不是 ``backend/scripts/``）。
_SCRIPT_PATH = Path(__file__).resolve().parents[5] / "scripts" / "verify_onlyoffice_plugin_e2e.py"

#: DS 回调体里 ``url`` 的合法形态：只可能是本机 DS 的缓存目录。
_LOOPBACK_URL = "http://127.0.0.1:9980/cache/x.docx"


def _load_harness() -> ModuleType:
    """按绝对路径导入 harness 脚本。

    根 ``scripts/`` 不是包（没有 ``__init__.py``），也不在 ``pythonpath`` 上，只能
    按文件加载。脚本顶部只做 ``sys.path``/环境变量的幂等设定，不 import django、
    不起服务，所以收集期导入无副作用。
    """
    spec = importlib.util.spec_from_file_location("_onlyoffice_e2e_harness_under_test", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None, f"无法按路径加载脚本：{_SCRIPT_PATH}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(spec.name, None)
        raise
    return module


@pytest.fixture(scope="module")
def harness() -> ModuleType:
    assert _SCRIPT_PATH.is_file(), f"找不到 harness 脚本：{_SCRIPT_PATH}"
    return _load_harness()


class _CapturedIO:
    """``_Handler.do_POST`` 会碰到的两处 I/O 的替身：读请求体、回响应。"""

    def __init__(self, raw: bytes) -> None:
        self.raw = raw
        self.sent: list[tuple[int, bytes, str]] = []

    def read_body(self) -> bytes:
        return self.raw

    def send(self, code: int, body: bytes, ctype: str) -> None:
        self.sent.append((code, body, ctype))


def _make_handler(harness: ModuleType, *, raw: bytes, out_path: Path) -> tuple[Any, _CapturedIO]:
    """造一个不碰 socket 的 ``_Handler`` 实例。

    ``_Handler`` 是 ``BaseHTTPRequestHandler`` 子类，``__init__`` 要求真实连接
    （``rfile``/``wfile``），但 ``do_POST`` 只读 ``path`` / ``received`` /
    ``out_path`` 并调用 ``_read_body()`` / ``_send()``。所以用 ``object.__new__``
    跳过构造，再把这五个按实例属性塞进去——函数是非数据描述符，实例属性优先，
    ``self._send(...)`` 命中替身而不是真的写 ``wfile``。好处是断言点全部落在
    「发不发请求、写不写文件」上，不需要为了测试起端口、也不用伪造 chunked 报文。
    """
    captured = _CapturedIO(raw)
    handler = object.__new__(harness._Handler)
    handler.path = "/callback"
    handler.received = []
    handler.out_path = out_path
    handler._read_body = captured.read_body
    handler._send = captured.send
    return handler, captured


def _callback_body(url: str) -> bytes:
    """DS 的 forcesave 回调体：``status`` ∈ {2, 6} 才触发下载，``url`` 是产物地址。"""
    return json.dumps({"status": 2, "url": url}).encode("utf-8")


def test_download_kwargs_pin_no_redirect_and_no_env_proxy(
    harness: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """回环回调下载时 ``follow_redirects`` / ``trust_env`` 都必须是 ``False``，且产物真的落盘。

    这两个关键字参数就是整段代码的安全性本身：``follow_redirects=True`` 让一个 302
    绕开回环白名单（历史真漏洞），``trust_env`` 让 ``HTTP(S)_PROXY`` 把回环请求改道。
    落盘断言是空转控制——没有它，下面两条「不落盘/不请求」在分支被改坏时仍会绿。
    """
    out_path = tmp_path / "result.docx"
    calls: list[tuple[str, dict[str, Any]]] = []

    def fake_get(url: str, **kwargs: Any) -> httpx.Response:
        calls.append((url, kwargs))
        return httpx.Response(200, content=b"docx-bytes", request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", fake_get)
    handler, captured = _make_handler(harness, raw=_callback_body(_LOOPBACK_URL), out_path=out_path)
    harness._Handler.do_POST(handler)

    assert len(calls) == 1, calls
    called_url, kwargs = calls[0]
    assert called_url == _LOOPBACK_URL
    assert kwargs["follow_redirects"] is False
    assert kwargs["trust_env"] is False
    assert out_path.read_bytes() == b"docx-bytes"
    assert captured.sent[-1][0] == 200, "回调必须仍然正常回 200，否则 DS 会卡在重试里"


def test_redirect_response_is_rejected_without_writing(
    harness: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """DS 回 302 指向外部主机时：不跟随（只有一次请求）、不落盘、显性拒绝但不抛异常。"""
    out_path = tmp_path / "result.docx"
    calls: list[str] = []

    def fake_get(url: str, **kwargs: Any) -> httpx.Response:
        calls.append(url)
        # httpx 的 is_redirect 要读 location 头，构造时还必须带 request
        return httpx.Response(302, headers={"location": "http://evil.com/x"}, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", fake_get)
    handler, captured = _make_handler(harness, raw=_callback_body(_LOOPBACK_URL), out_path=out_path)
    harness._Handler.do_POST(handler)

    # 跟随重定向会留下第二次请求，目标正是 location 里的外部主机
    assert calls == [_LOOPBACK_URL]
    assert not out_path.exists(), "302 之后写出了文件——说明跟随了重定向"
    assert "拒绝跟随重定向" in capsys.readouterr().out
    assert captured.sent[-1][0] == 200


def test_non_loopback_url_never_reaches_httpx(
    harness: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """回调体里给外部 URL 时，走 ``_loopback_download_url`` 返回 None 的分支：一次请求都不发。"""
    out_path = tmp_path / "result.docx"
    calls: list[str] = []

    def fake_get(url: str, **kwargs: Any) -> httpx.Response:
        calls.append(url)
        raise AssertionError(f"非回环地址不该发起下载请求：{url}")

    monkeypatch.setattr(httpx, "get", fake_get)
    handler, _ = _make_handler(harness, raw=_callback_body("http://evil.com/x"), out_path=out_path)
    harness._Handler.do_POST(handler)

    assert calls == []
    assert not out_path.exists()
