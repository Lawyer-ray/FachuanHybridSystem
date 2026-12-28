"""外部 MCP 服务管理请求/响应契约（Ninja Schema）。"""

from __future__ import annotations

from ninja import Field, Schema


class McpToolPreviewOut(Schema):
    name: str
    description: str = ""
    read_only: bool | None = None


class BuiltinMcpServerOut(Schema):
    id: str
    name: str
    title: str
    description: str = ""
    transport: str = "streamable_http"
    enabled: bool = True
    lazy_load: bool = True
    direct_tool_count: int = 0
    approval_summary: str = ""


class ExternalMcpServerOut(Schema):
    id: str
    scope: str
    name: str
    runtime_key: str
    title: str
    description: str = ""
    transport: str
    url: str
    auth_type: str
    auth_header_name: str = ""
    has_secret: bool = False
    secret_hint: str = ""
    extra_header_names: list[str] = Field(default_factory=list)
    enabled: bool = True
    server_enabled: bool = True
    lazy_load: bool = True
    approval_mode: str = "confirm_writes"
    last_probe_status: str = "unknown"
    last_probe_error: str = ""
    last_probed_at: str | None = None
    tool_count: int = 0
    cached_tools: list[McpToolPreviewOut] = Field(default_factory=list)
    can_edit: bool = False
    can_delete: bool = False


class McpServerListOut(Schema):
    builtin_servers: list[BuiltinMcpServerOut] = Field(default_factory=list)
    external_servers: list[ExternalMcpServerOut] = Field(default_factory=list)
    can_manage_firm: bool = False


class McpServerCreateIn(Schema):
    scope: str = "lawyer"
    name: str | None = None
    title: str
    description: str = ""
    transport: str = "streamable_http"
    url: str
    auth_type: str = "none"
    auth_header_name: str = ""
    secret: str | None = None
    extra_headers: dict[str, str] | None = None
    enabled: bool = True
    lazy_load: bool = True
    approval_mode: str = "confirm_writes"


class McpServerUpdateIn(Schema):
    title: str | None = None
    description: str | None = None
    transport: str | None = None
    url: str | None = None
    auth_type: str | None = None
    auth_header_name: str | None = None
    secret: str | None = None
    clear_secret: bool = False
    extra_headers: dict[str, str] | None = None
    enabled: bool | None = None
    lazy_load: bool | None = None
    approval_mode: str | None = None


class McpServerToggleIn(Schema):
    enabled: bool


class McpServerDeleteOut(Schema):
    deleted: bool = True


class McpServerProbeOut(Schema):
    ok: bool
    tool_count: int = 0
    error: str = ""
    server: ExternalMcpServerOut
