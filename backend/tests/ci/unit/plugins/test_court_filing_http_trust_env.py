"""一张网立案插件（court_filing_http）的出网客户端必须直连（无网络、无数据库）。

## 为什么这条测试值得存在

`httpx.AsyncClient()` 默认 `trust_env=True`，会读进程里的 `HTTP_PROXY` /
`HTTPS_PROXY`。``backend/.env`` 把这两个变量指向本机代理，而 `NO_PROXY` 只列了
法院 **API** 域名（`zxfw.court.gov.cn`）——**材料字节所在的阿里云政务 OSS 不在名单里**。

后果是「看起来全好，只有上传坏」：立案接口、法院查询、材料回调都正常，唯独
上传材料 / 上传送达地址确认书 / 下载签名图 `ConnectError: [Errno 61] Connection
refused`（代理没开时）。同一坑在收件箱附件下载已踩过两次，这是第三次。

所以这里不测业务逻辑，只钉住三件事：

1. 工厂 `court_aclient()` 恒为 `trust_env=False`，且调用方误传也盖不过去；
2. 服务入口 `CourtZxfwFilingApiService` 的常驻客户端是直连的（其余请求头不受影响）；
3. **插件里除 `_http.py` 之外不允许再出现裸 `httpx.(Async)Client(`** —— 这条是给
   下一个人加的闸：新增下载/上传分支时若顺手写了裸客户端，测试直接红。

CI 不拉 `backend/plugins` 子模块（见 `.github/workflows/backend-ci.yml`），
所以子模块缺失时整份文件 `skip`，而不是 `error`。
"""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_HAS_PLUGIN = importlib.util.find_spec("plugins.court_filing_http") is not None
if not _HAS_PLUGIN:  # pragma: no cover - CI 无子模块时走这里
    pytest.skip("backend/plugins 子模块未检出，跳过 court_filing_http 测试", allow_module_level=True)

import plugins.court_filing_http as court_filing_http_pkg
from plugins.court_filing_http._http import court_aclient
from plugins.court_filing_http.api_service import CourtZxfwFilingApiService


class TestCourtAclient:
    def test_trust_env_is_always_false(self) -> None:
        client = court_aclient()
        try:
            assert client.trust_env is False
        finally:
            asyncio.run(client.aclose())

    def test_caller_cannot_override_trust_env(self) -> None:
        """误传 `trust_env=True` 也被覆盖——刻意如此，避免再出现「某处漏配代理」。"""
        client = court_aclient(trust_env=True)
        try:
            assert client.trust_env is False
        finally:
            asyncio.run(client.aclose())

    def test_other_kwargs_pass_through(self) -> None:
        """只固定 trust_env，其余参数原样透传（否则 timeout/headers 会被悄悄改掉）。"""
        client = court_aclient(timeout=7.5, headers={"X-Probe": "1"})
        try:
            assert client.timeout.connect == pytest.approx(7.5)
            assert client.headers.get("X-Probe") == "1"
            assert client.trust_env is False
        finally:
            asyncio.run(client.aclose())


class TestServiceClient:
    def test_service_client_is_direct_and_keeps_headers(self) -> None:
        svc = CourtZxfwFilingApiService("dummy-token")
        try:
            assert svc._client.trust_env is False
            # 直连不影响鉴权头：token 仍按原样挂在 Authorization 上
            assert svc._client.headers.get("Authorization") == "dummy-token"
            assert svc._client.headers.get("Origin") == "https://zxfw.court.gov.cn"
        finally:
            asyncio.run(svc.close())


class TestNoRawClientsInPlugin:
    """源码级闸门：插件里不许再出现裸 `httpx.Client(` / `httpx.AsyncClient(`。"""

    def test_only_the_factory_module_builds_clients(self) -> None:
        plugin_dir = Path(court_filing_http_pkg.__file__).parent
        offenders: list[str] = []
        for path in sorted(plugin_dir.glob("*.py")):
            if path.name == "_http.py":  # 工厂本体，唯一允许构造客户端的地方
                continue
            text = path.read_text(encoding="utf-8")
            for lineno, line in enumerate(text.splitlines(), start=1):
                if "httpx.AsyncClient(" in line or "httpx.Client(" in line:
                    offenders.append(f"{path.name}:{lineno}: {line.strip()}")
        assert offenders == [], (
            "court_filing_http 里出现了裸 httpx 客户端（会被 HTTP_PROXY/HTTPS_PROXY 代理走，"
            "代理没开时法院 OSS 上传必挂）。请改用 _http.court_aclient()：\n" + "\n".join(offenders)
        )
