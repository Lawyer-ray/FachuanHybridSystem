"""document_parsing 单测公共夹具。

结果下载（MinerU / Textin）在 B-INJ-08 后走共享出站守卫
``apps.core.utils.outbound_guard``：解析目标域名并校验全部解析地址为公网 IP。
单测不应触网，这里统一把 DNS 解析桩在 ``outbound_guard.resolve_host_ips`` 这一层
（而不是 patch ``socket.getaddrinfo``——那会连带改掉 httpcore 自己的解析路径，
干扰依赖真实 socket 语义的旧用例）；个别用例要测内网地址时在用例体内覆盖本层。
"""

from __future__ import annotations

from collections.abc import Iterator
from unittest import mock

import pytest

from apps.core.utils.outbound_guard import parse_ip


def _public_addresses(host: str) -> list:
    addr = parse_ip("93.184.216.34")
    assert addr is not None
    return [addr]


@pytest.fixture(autouse=True)
def _public_dns_for_outbound_guard() -> Iterator[None]:
    with mock.patch("apps.core.utils.outbound_guard.resolve_host_ips", side_effect=_public_addresses):
        yield
