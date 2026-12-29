"""开发栈默认只绑回环（安全审计 C-21）。

开发栈（backend :8002 / Vite :5090）默认无认证。C-21 之前 ``scripts/dev-stack.sh``
与 ``backend/Makefile`` 的 uvicorn ``--host 0.0.0.0``、``frontend/vite.config.ts`` 的
``host: "::"`` 让同一局域网的任何设备都能直接访问开发服务。现在默认 127.0.0.1，
需要真机直连时显式 ``FACHUAN_DEV_LAN=1``（dev-stack / vite）或 ``DEV_HOST=0.0.0.0``
（Makefile）。

本文件是静态断言（不需要起服务），防止回归。
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

_REPO = Path(__file__).resolve().parents[4]


def _read(rel: str) -> str:
    return (_REPO / rel).read_text(encoding="utf-8")


def test_dev_stack_defaults_to_loopback_and_opts_into_lan() -> None:
    source = _read("scripts/dev-stack.sh")
    assert '--host "${BACKEND_HOST}"' in source
    assert "--host 0.0.0.0" not in source
    # 只在显式 FACHUAN_DEV_LAN 时切到 0.0.0.0，并打印警告。
    assert "FACHUAN_DEV_LAN" in source
    assert 'BACKEND_HOST="127.0.0.1"' in source
    assert 'BACKEND_HOST="0.0.0.0"' in source
    assert 'warn "FACHUAN_DEV_LAN=1' in source
    # 前端子进程拿到开关（vite 侧同名变量）。
    assert 'FACHUAN_DEV_LAN="${DEV_LAN_ENABLED}"' in source


def test_backend_makefile_dev_targets_default_to_loopback() -> None:
    source = _read("backend/Makefile")
    assert re.search(r"^DEV_HOST\s*\?=\s*127\.0\.0\.1\s*$", source, re.MULTILINE)
    assert "--host 0.0.0.0" not in source
    assert source.count("--host $(DEV_HOST)") >= 3


def test_compose_only_publishes_to_loopback() -> None:
    for path in ("backend/docker-compose.yml", "deploy/onlyoffice/compose.yaml"):
        services = yaml.safe_load(_read(path))["services"]
        for name, service in services.items():
            assert service.get("network_mode") != "host", (path, name)
            for port in service.get("ports", []):
                # Compose 长格式使用 host_ip，短格式以宿主地址开头。
                host = port.get("host_ip") if isinstance(port, dict) else str(port).partition(":")[0]
                assert host == "127.0.0.1", (path, name, port)


def test_vite_dev_server_defaults_to_loopback() -> None:
    source = _read("frontend/vite.config.ts")
    assert "host: DEV_HOST" in source
    assert 'host: "::"' not in source
    assert "host: '0.0.0.0'" not in source
    assert "FACHUAN_DEV_LAN" in source
    assert "const DEV_HOST = DEV_LAN ? '0.0.0.0' : '127.0.0.1'" in source
