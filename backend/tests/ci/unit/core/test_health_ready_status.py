"""`/api/v1/health/ready` 状态码契约 + 健康检查路径从 settings 推导。

就绪探针必须让编排器看得懂结果：``not_ready`` 回 503（K8s / 负载均衡据此摘流量），
``ready`` 回 200，两者的 JSON body 形状一致。依赖检查里的目录一律从 settings 推导，
不再硬编码容器 ``/app/*`` 路径，否则 Ubuntu 原生部署会被误判 DEGRADED。
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.test import RequestFactory

from apps.core.infrastructure import HealthChecker
from apps.core.infrastructure.health._checkers import check_dependencies
from apiSystem.api import readiness_probe

_CONTAINER_PATHS = ("/app/data", "/app/logs", "/app/media", "/app/staticfiles")


def test_readiness_probe_returns_503_when_not_ready() -> None:
    """数据库不可用时 readiness_check 判 not_ready → HTTP 503。"""
    not_ready = {
        "status": "not_ready",
        "reason": "数据库不可用",
        "component": "database",
        "timestamp": 1700000000.0,
    }
    with patch.object(HealthChecker, "readiness_check", return_value=not_ready):
        response = readiness_probe(RequestFactory().get("/api/v1/health/ready"))

    assert response.status_code == 503
    assert response["Content-Type"].startswith("application/json")
    body = json.loads(response.content)
    assert body == not_ready
    assert body["status"] == "not_ready"


def test_readiness_probe_returns_200_when_ready() -> None:
    """依赖齐全时返回 200，body 与 503 分支同形。"""
    ready = {
        "status": "ready",
        "timestamp": 1700000000.0,
        "components": {"database": "healthy", "cache": "healthy", "llm_config": "healthy"},
    }
    with patch.object(HealthChecker, "readiness_check", return_value=ready):
        response = readiness_probe(RequestFactory().get("/api/v1/health/ready"))

    assert response.status_code == 200
    assert json.loads(response.content) == ready


def test_check_dependencies_paths_derived_from_settings() -> None:
    """important_paths 不再出现硬编码 /app/*，logs 目录与实际日志落盘位置同源。"""
    result = check_dependencies()
    important_paths = result.diagnostic_info["important_paths"]

    assert important_paths, "至少应检查 logs 目录"
    assert [path for path in important_paths if path in _CONTAINER_PATHS] == []

    backend_root = Path(str(settings.BASE_DIR)).parent
    assert str(backend_root / "logs") in important_paths
    # 列出的目录都必须真实存在：不存在的媒体/静态/数据目录不再参与检查
    assert all(Path(path).exists() for path in important_paths)
