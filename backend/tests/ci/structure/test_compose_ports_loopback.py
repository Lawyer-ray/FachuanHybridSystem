"""Compose 端口与网络服务默认只绑回环（安全审查 V1：D-1 / V1-新-2）。

V1 复核确认：``backend/docker-compose.yml`` 的 ``web`` 曾用裸端口 ``"8002:8002"``
发布到所有宿主网卡（IPv4 0.0.0.0 与 IPv6 [::]）；三个 OnlyOffice 联调 harness 脚本
也曾用 ``("0.0.0.0", port)`` 监听全接口。本文件用静态断言把默认值钉死在 127.0.0.1：

- ``backend/docker-compose.yml`` 里每个含 ``ports:`` 的服务，每条端口发布都以
  ``127.0.0.1:`` 开头（短格式/长格式都查），且不允许 ``network_mode: host``；
- ``deploy/onlyoffice/compose.yaml`` 的 Document Server 端口同样回环；
- MCP 服务与中央 Key Broker 默认 host 为 127.0.0.1（含 shell 启动脚本）；
- 三个 OnlyOffice 联调脚本不再出现 ``("0.0.0.0"`` 监听，默认从
  ``FACHUAN_ONLYOFFICE_HARNESS_HOST`` 取回环地址，需要跨机时显式覆盖。

全部是静态读文件断言，不需要起服务/连库。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

_REPO = Path(__file__).resolve().parents[4]

_HARNESS_SCRIPTS = (
    "scripts/verify_onlyoffice_scenario.py",
    "scripts/verify_onlyoffice_plugin_e2e.py",
    "scripts/e2e_onlyoffice_inplace.py",
)


def _read(rel: str) -> str:
    return (_REPO / rel).read_text(encoding="utf-8")


def _compose_services(rel: str) -> dict[str, Any]:
    data = yaml.safe_load(_read(rel))
    services = data.get("services") if isinstance(data, dict) else None
    assert isinstance(services, dict) and services, f"{rel} 缺少 services"
    return services


def _host_ip(port: Any) -> str:
    """解析一条 compose 端口发布的宿主机绑定地址（短格式与长格式都支持）。"""
    if isinstance(port, dict):
        return str(port.get("host_ip") or "")
    # 短格式：`[HOST_IP:]HOST_PORT:CONTAINER_PORT[/PROTOCOL]`
    return str(port).partition(":")[0]


def test_backend_compose_services_publish_only_to_loopback() -> None:
    services = _compose_services("backend/docker-compose.yml")
    published = 0
    for name, service in services.items():
        assert service.get("network_mode") != "host", f"backend/docker-compose.yml 的 {name} 不能使用 host 网络"
        for port in service.get("ports", []) or []:
            published += 1
            assert _host_ip(port) == "127.0.0.1", (
                f"backend/docker-compose.yml 的 {name} 端口 {port!r} 必须只发布到 127.0.0.1（禁止裸端口 0.0.0.0）"
            )
    assert published >= 3, "backend/docker-compose.yml 应至少发布 postgres / redis / web 三个回环端口"


def test_onlyoffice_compose_publishes_document_server_to_loopback() -> None:
    services = _compose_services("deploy/onlyoffice/compose.yaml")
    onlyoffice = services.get("onlyoffice")
    assert isinstance(onlyoffice, dict), "deploy/onlyoffice/compose.yaml 缺少 onlyoffice 服务"
    assert onlyoffice.get("network_mode") != "host"
    ports = onlyoffice.get("ports", []) or []
    assert ports, "onlyoffice 服务应显式发布 9980 端口（回环）"
    for port in ports:
        assert _host_ip(port) == "127.0.0.1", f"onlyoffice 端口 {port!r} 必须只发布到 127.0.0.1"
        assert "9980" in str(port), f"onlyoffice 端口 {port!r} 应包含宿主端口 9980"


def test_mcp_server_default_host_is_loopback() -> None:
    source = _read("backend/mcp_server/__main__.py")
    assert 'os.environ.get("FACHUAN_MCP_HTTP_HOST", "127.0.0.1")' in source
    assert 'or "127.0.0.1"' in source
    # shell 启动脚本与 Python 入口同口径。
    shared_mcp = _read("scripts/shared_mcp.sh")
    assert 'MCP_HOST="${MCP_HOST:-127.0.0.1}"' in shared_mcp


def test_key_broker_default_host_is_loopback() -> None:
    source = _read("backend/apps/core/llm/broker.py")
    assert 'DEFAULT_BROKER_HOST = "127.0.0.1"' in source
    key_broker = _read("scripts/key_broker.sh")
    assert 'BROKER_HOST="${BROKER_HOST:-127.0.0.1}"' in key_broker


def test_onlyoffice_harness_scripts_default_to_loopback() -> None:
    for rel in _HARNESS_SCRIPTS:
        source = _read(rel)
        assert '("0.0.0.0"' not in source, f"{rel} 不得再把 harness 监听在 0.0.0.0"
        assert 'FACHUAN_ONLYOFFICE_HARNESS_HOST", "127.0.0.1"' in source, (
            f"{rel} 应默认从 FACHUAN_ONLYOFFICE_HARNESS_HOST 取 127.0.0.1（跨机时显式覆盖）"
        )
