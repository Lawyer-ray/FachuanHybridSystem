"""文档处理器 MCP tools"""

from __future__ import annotations

from typing import Any

from mcp_server.client import client
from mcp_server.path_guard import require_safe_path


def process_document(
    file_path: str, kind: str, limit: int | None = None, preview_page: int | None = None
) -> dict[str, Any]:
    """解析文档（PDF/图片等）,返回可浏览的图片 URL 与文本摘要——大文档预览入口。

    后端 ``DocumentProcessIn`` 从 JSON body 绑定且必填 ``file_path`` **和** ``kind``；
    早前把参数全塞 query + 空 body，调用必然 422。

    Args:
        file_path: 服务器上的文档路径(如归档材料/附件的 media 路径)。
        kind: 处理种类(如 pdf / docx / image)。**必填**。
        limit: 最多处理多少页。
        preview_page: 只预览指定页(1 起)。
    """
    # B-INJ-14：MCP 侧先拒路径穿越 / 网络路径 / 控制字符再发请求。
    payload: dict[str, Any] = {"file_path": require_safe_path(file_path, "file_path"), "kind": kind}
    if limit is not None:
        payload["limit"] = limit
    if preview_page is not None:
        payload["preview_page"] = preview_page
    return client.post("/automation/document-processor/process", json=payload)  # type: ignore[no-any-return]


def process_document_by_path(
    file_path: str,
    kind: str,
    limit: int | None = None,
    preview_page: int | None = None,
) -> dict[str, Any]:
    """按服务器上的文件路径处理文档。

    后端 ``DocumentProcessIn`` 必填 ``file_path`` **和** ``kind``（处理种类）。
    早前 docstring 写「无需指定 kind」且确实没传，调用必然 422。

    Args:
        file_path: 服务器上的文件路径。
        kind: 处理种类（如 pdf / docx / image）。
        limit: 可选，最多处理多少页。
        preview_page: 可选，预览页序号。
    """
    payload: dict[str, Any] = {"file_path": require_safe_path(file_path, "file_path"), "kind": kind}
    if limit is not None:
        payload["limit"] = limit
    if preview_page is not None:
        payload["preview_page"] = preview_page
    return client.post("/automation/document-processor/process-by-path", json=payload)  # type: ignore[no-any-return]
