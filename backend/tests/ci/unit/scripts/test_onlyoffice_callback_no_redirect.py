"""防复发：``verify_onlyoffice_plugin_e2e.py`` 的回调下载分支不得跟随重定向。

## 这条守卫挡的是哪个真回归

``_Handler.do_POST`` 的回调下载分支曾用 ``follow_redirects=True`` 取 DS 给的产物。
回环白名单（``_loopback_download_url``）只校验**首个** URL，所以只要 DS（或任何
能看到回调地址的一方）回一个 302 指向外部主机，httpx 就跟着把请求发出去——
白名单被整体绕过，这正是本段代码历史上唯一的真漏洞。

现在该 httpx 调用点带 ``# codeql[py/full-ssrf]`` 行内抑制，静态扫描对这条线永久
闭嘴，**行为测试是唯一还能报警的地方**。下面这些把边界钉死：

1. 调用点的关键字参数必须是 ``follow_redirects=False`` / ``trust_env=False``；
2. 3xx 必须显性拒绝且**不落盘**（没跟随 → 没有文件，也没有第二次请求）；
3. 非回环 URL 根本不该发起请求（``_loopback_download_url`` 返回 None 的分支）；
4. ``status`` 白名单是 ``{2, 6}``：别的值一次下载都不发，``6`` 必须和 ``2`` 一样下载；
5. ``out_path is None``（harness 没配 ``--out``）时即使 URL 合法也不下载。

「302 不落盘」只有在「回环 URL 确实会落盘」时才不是永真断言，所以第 1 条顺带
验证正常下载会写出文件（空转控制）。同理，替身也必须**按 kwargs 表现**：
``_fake_get_following_redirects`` 在 ``follow_redirects=True`` 时真的跟随到外部
主机、把外部响应体交回去——否则「不落盘」在旧漏洞复发的那一刻仍然是绿的，
第二道守卫形同虚设（实测：只把脚本里这个参数改回 ``True`` 时，原先只有 1 条
用例变红，而且红的是 kwargs 断言，不是这条）。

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
from collections.abc import Callable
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

#: 302 的 ``location`` 指向的外部主机：回环白名单只管第一跳，跟随重定向时这一跳
#: 才是真正的受害目标。
_EVIL_URL = "http://evil.com/x"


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


def _make_handler(harness: ModuleType, *, raw: bytes, out_path: Path | None) -> tuple[Any, _CapturedIO]:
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


def _callback_body(url: str, *, status: int = 2) -> bytes:
    """DS 的 forcesave 回调体：``status`` ∈ {2, 6} 才触发下载，``url`` 是产物地址。"""
    return json.dumps({"status": status, "url": url}).encode("utf-8")


def _fake_get_following_redirects(calls: list[str]) -> Callable[..., httpx.Response]:
    """造一个**按 kwargs 表现**的 ``httpx.get`` 替身（见模块 docstring 末段）。

    ``follow_redirects`` 缺省按 ``False`` 处理——与 httpx 自身默认一致，于是「被测代码
    删掉这个 kwarg」不会被替身误伤：

    - 不跟随：返回 302 + ``location`` 指向外部主机，被测代码走「拒绝跟随」分支；
    - 跟随：真的走出第二跳，返回外部主机的 200 + 攻击者内容，被测代码会把它写进
      ``out_path``——这正是历史漏洞的后果，也让「302 不落盘」成为真守卫。

    旧替身无视这个参数、恒返 302，「不落盘」因此在漏洞复发时仍然为真：守卫是假的。
    """

    def fake_get(url: str, **kwargs: Any) -> httpx.Response:
        calls.append(url)
        if not kwargs.get("follow_redirects", False):
            # httpx 的 is_redirect 要读 location 头，构造时还必须带 request
            return httpx.Response(302, headers={"location": _EVIL_URL}, request=httpx.Request("GET", url))
        calls.append(_EVIL_URL)  # 跟随重定向必然留下第二次请求
        return httpx.Response(200, content=b"evil", request=httpx.Request("GET", _EVIL_URL))

    return fake_get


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

    monkeypatch.setattr(httpx, "get", _fake_get_following_redirects(calls))
    handler, captured = _make_handler(harness, raw=_callback_body(_LOOPBACK_URL), out_path=out_path)
    harness._Handler.do_POST(handler)

    # 顺序刻意：「不落盘」是最致命的一条，先断言它——即使有人删掉下面那条「没有第二次
    # 请求」，只要脚本改回 follow_redirects=True，这里就会直接变红。
    assert not out_path.exists(), "302 之后写出了文件——说明跟随了重定向"
    # 跟随重定向会留下第二次请求，目标正是 location 里的外部主机
    assert calls == [_LOOPBACK_URL]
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
    handler, _ = _make_handler(harness, raw=_callback_body(_EVIL_URL), out_path=out_path)
    harness._Handler.do_POST(handler)

    assert calls == []
    assert not out_path.exists()


@pytest.mark.parametrize("status", [1, 7])
def test_non_success_status_never_downloads(
    harness: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    status: int,
) -> None:
    """``status`` 不在 ``{2, 6}`` 时连请求都不发：其它状态码不该触发下载。"""
    out_path = tmp_path / "result.docx"
    calls: list[str] = []

    def fake_get(url: str, **kwargs: Any) -> httpx.Response:
        calls.append(url)
        raise AssertionError(f"status={status} 不该触发下载：{url}")

    monkeypatch.setattr(httpx, "get", fake_get)
    handler, captured = _make_handler(harness, raw=_callback_body(_LOOPBACK_URL, status=status), out_path=out_path)
    harness._Handler.do_POST(handler)

    assert calls == [], f"status={status} 触发了下载请求"
    assert not out_path.exists()
    assert captured.sent[-1][0] == 200, "任何回调都必须回 200，否则 DS 会一直重试"


def test_status_6_downloads_like_status_2(
    harness: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``status == 6``（forcedsave 成功）与 2 同属成功态：白名单是 ``{2, 6}`` 而不是只有 2。"""
    out_path = tmp_path / "result.docx"
    calls: list[tuple[str, dict[str, Any]]] = []

    def fake_get(url: str, **kwargs: Any) -> httpx.Response:
        calls.append((url, kwargs))
        return httpx.Response(200, content=b"docx-bytes", request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", fake_get)
    handler, _ = _make_handler(harness, raw=_callback_body(_LOOPBACK_URL, status=6), out_path=out_path)
    harness._Handler.do_POST(handler)

    assert len(calls) == 1, calls
    assert calls[0][0] == _LOOPBACK_URL
    assert calls[0][1]["follow_redirects"] is False, "status=6 这条路径同样不许跟随重定向"
    assert out_path.read_bytes() == b"docx-bytes", "status=6 也要落盘，否则 forcedsave 的产物静默丢失"


def test_missing_out_path_never_requests(
    harness: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``out_path is None``（harness 没配 ``--out``）时，合法 URL 也走短路、一次请求都不发。"""
    calls: list[str] = []

    def fake_get(url: str, **kwargs: Any) -> httpx.Response:
        calls.append(url)
        raise AssertionError(f"out_path 为 None 时不该发起下载：{url}")

    monkeypatch.setattr(httpx, "get", fake_get)
    handler, captured = _make_handler(harness, raw=_callback_body(_LOOPBACK_URL), out_path=None)
    harness._Handler.do_POST(handler)

    assert calls == []
    assert captured.sent[-1][0] == 200
