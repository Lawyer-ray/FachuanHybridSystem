"""文档转换 MCP tools"""

from __future__ import annotations

import re
from typing import Any

from mcp_server.client import client
from mcp_server.path_guard import require_safe_path

#: 转换任务 ID 为 UUID（后端各端点声明 ``job_id: UUID``）。job_id 直接拼进
#: URL 路径，若放行 ``../../contracts/123`` 之类的值，httpx 会把路径归一化为
#: 其它路由（如 DELETE /contracts/123），绕过 MCP 工具边界。
_JOB_ID_RE = re.compile(r"^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")


def _require_job_id(job_id: str) -> None:
    if not _JOB_ID_RE.match(job_id or ""):
        raise ValueError(f"job_id 应为 UUID（转换任务返回的 id），收到：{job_id!r}")


def get_conversion_progress(job_id: str) -> dict[str, Any]:
    """查询文档转换任务进度（提交转换后轮询用）。"""
    _require_job_id(job_id)
    return client.get(f"/doc-converter/jobs/{job_id}")  # type: ignore[no-any-return]


def cancel_conversion_job(job_id: str) -> dict[str, Any]:
    """取消进行中的文档转换任务。"""
    _require_job_id(job_id)
    return client.post(f"/doc-converter/jobs/{job_id}/cancel", json={})  # type: ignore[no-any-return]


def download_converted_files(job_id: str) -> dict[str, Any]:
    """下载转换后的文件（ZIP）。返回 {filename, content_type, data_base64}。

    体积预期：整包 ZIP 通常超过 15KB 的 b64 返回上限（超限会被拒绝并说明
    替代路径）；批量文件请引导用户在前端下载。"""
    import base64

    _require_job_id(job_id)
    content, filename, content_type = client.download(f"/doc-converter/jobs/{job_id}/download")
    return {"filename": filename, "content_type": content_type, "data_base64": base64.b64encode(content).decode()}


def delete_conversion_job(job_id: str) -> None:
    """删除转换任务及其关联文件——不可恢复。"""
    _require_job_id(job_id)
    client.delete(f"/doc-converter/jobs/{job_id}")


def doc_converter_health_check() -> dict[str, Any]:
    """检查 LibreOffice 转换服务是否可用——转换失败时先查这里。"""
    return client.get("/doc-converter/health")  # type: ignore[no-any-return]


def save_to_directory(job_id: str, target_dir: str) -> dict[str, Any]:
    """将转换后的文件保存到服务器上的指定目录。

    Args:
        job_id: 转换任务 ID。
        target_dir: 目标目录绝对路径（后端 ``SaveToDirIn.target_dir`` 必填）。
    """
    _require_job_id(job_id)
    # B-INJ-14：MCP 侧先拒路径穿越 / 网络路径 / 控制字符再发请求。
    safe_target_dir = require_safe_path(target_dir, "target_dir", require_absolute=True)
    return client.post(f"/doc-converter/jobs/{job_id}/save-to-dir", json={"target_dir": safe_target_dir})  # type: ignore[no-any-return]
