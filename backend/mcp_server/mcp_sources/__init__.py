"""外部 MCP 源的远端工具：快照 + 动态注册（import 期只读本地文件，不联网）。

模块分工（每个模块的 docstring 写各自的「为什么」）：

- :mod:`mcp_server.mcp_sources.snapshot` —— 工具快照的读写（``backend/.cache/mcp_sources``）；
- :mod:`mcp_server.mcp_sources.schema` —— 远端 JSON Schema → ``inspect.Signature``；
- :mod:`mcp_server.mcp_sources.forward` —— 单次转发（参数收敛 + 结果裁剪）；
- :mod:`mcp_server.mcp_sources.register` —— 把启用的源注册进共享 MCP 工具面。

``server.py`` 只依赖本模块导出的 :func:`register_source_tools`。
"""

from __future__ import annotations

from mcp_server.mcp_sources.register import register_source_tools

__all__ = ["register_source_tools"]
