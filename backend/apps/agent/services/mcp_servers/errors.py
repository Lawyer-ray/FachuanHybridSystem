"""外部 MCP 服务领域异常（API 层统一翻译为对应 HTTP 状态码）。"""

from __future__ import annotations


class McpServerError(Exception):
    """外部 MCP 领域异常基类。"""


class McpServerNotFound(McpServerError):
    """不存在或无权查看（不区分以防越权探测）。"""


class McpServerForbidden(McpServerError):
    """无权创建/编辑/删除目标作用域下的 MCP 服务。"""


class McpServerConflict(McpServerError):
    """同作用域下服务标识重复。"""


class McpServerInvalid(McpServerError):
    """参数、URL（含 SSRF 校验）、请求头或鉴权配置不合法。"""


class McpServerQuotaExceeded(McpServerError):
    """超出个人或律所外部 MCP 服务配额上限。"""
