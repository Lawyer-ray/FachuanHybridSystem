//! 外部 MCP 服务与内置 MCP 概览契约（与后端 `/api/v1/agent/mcp-servers` 同构）。
//!
//! 端口自 Apple `FachuanKit/McpServerModels.swift`。字段一律用 `String` 承载服务端枚举
//! （`transport` / `auth_type` / `approval_mode` / `last_probe_status`），由 `resolved_*`
//! 兜底到默认值：后端新增枚举值时旧客户端仍能解码，不会整天丢列表。

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};

use crate::models::{
    de_bool_or_false, de_i32_or_zero, de_string_or_empty, de_vec_or_empty,
};

// MARK: - 枚举（展示用；解码靠 `resolved_*` 兜底）

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Default, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum McpTransport {
    #[default]
    StreamableHttp,
    Sse,
}

impl McpTransport {
    pub fn from_raw(raw: &str) -> Self {
        match raw {
            "sse" => McpTransport::Sse,
            _ => McpTransport::StreamableHttp,
        }
    }

    pub fn as_str(&self) -> &'static str {
        match self {
            McpTransport::StreamableHttp => "streamable_http",
            McpTransport::Sse => "sse",
        }
    }

    pub fn display_label(&self) -> &'static str {
        match self {
            McpTransport::StreamableHttp => "Streamable HTTP",
            McpTransport::Sse => "SSE",
        }
    }

    pub fn short_badge(&self) -> &'static str {
        match self {
            McpTransport::StreamableHttp => "HTTP",
            McpTransport::Sse => "SSE",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Default, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum McpAuthType {
    #[default]
    None,
    Bearer,
    Header,
}

impl McpAuthType {
    pub fn from_raw(raw: &str) -> Self {
        match raw {
            "bearer" => McpAuthType::Bearer,
            "header" => McpAuthType::Header,
            _ => McpAuthType::None,
        }
    }

    pub fn as_str(&self) -> &'static str {
        match self {
            McpAuthType::None => "none",
            McpAuthType::Bearer => "bearer",
            McpAuthType::Header => "header",
        }
    }

    pub fn display_label(&self) -> &'static str {
        match self {
            McpAuthType::None => "无鉴权",
            McpAuthType::Bearer => "Bearer Token",
            McpAuthType::Header => "自定义请求头",
        }
    }
}

/// 单个外部 MCP 服务的工具审批口径（后端 `approval_mode`）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Default, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum McpApprovalMode {
    #[default]
    ConfirmWrites,
    ConfirmAll,
    AllowAll,
}

impl McpApprovalMode {
    pub fn from_raw(raw: &str) -> Self {
        match raw {
            "confirm_all" => McpApprovalMode::ConfirmAll,
            "allow_all" => McpApprovalMode::AllowAll,
            _ => McpApprovalMode::ConfirmWrites,
        }
    }

    pub fn as_str(&self) -> &'static str {
        match self {
            McpApprovalMode::ConfirmWrites => "confirm_writes",
            McpApprovalMode::ConfirmAll => "confirm_all",
            McpApprovalMode::AllowAll => "allow_all",
        }
    }

    pub fn display_label(&self) -> &'static str {
        match self {
            McpApprovalMode::ConfirmWrites => "写操作需审批",
            McpApprovalMode::ConfirmAll => "每次都审批",
            McpApprovalMode::AllowAll => "放开全部权限（免审批）",
        }
    }

    pub fn detail_text(&self) -> &'static str {
        match self {
            McpApprovalMode::ConfirmWrites => {
                "默认推荐：显式只读工具直接执行，写操作、高风险与未标注工具需人工确认。"
            }
            McpApprovalMode::ConfirmAll => "严格管控：每次调用该外部 MCP 的任意工具前均弹出确认。",
            McpApprovalMode::AllowAll => {
                "已放开该外部 MCP 的全部工具权限，模型可直接调用，不再弹窗审批。"
            }
        }
    }
}

/// 全局工具审批模式（复用后端 `AgentApprovalPolicy` 的 `*` 通配策略）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Default, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum GlobalApprovalMode {
    #[default]
    Ask,
    AllowAll,
}

impl GlobalApprovalMode {
    pub fn from_raw(raw: &str) -> Self {
        match raw {
            "allow_all" => GlobalApprovalMode::AllowAll,
            _ => GlobalApprovalMode::Ask,
        }
    }

    pub fn as_str(&self) -> &'static str {
        match self {
            GlobalApprovalMode::Ask => "ask",
            GlobalApprovalMode::AllowAll => "allow_all",
        }
    }

    pub fn display_label(&self) -> &'static str {
        match self {
            GlobalApprovalMode::Ask => "默认需审批",
            GlobalApprovalMode::AllowAll => "放开全部权限（免审批）",
        }
    }

    pub fn short_label(&self) -> &'static str {
        match self {
            GlobalApprovalMode::Ask => "需审批",
            GlobalApprovalMode::AllowAll => "免审批",
        }
    }

    pub fn detail_text(&self) -> &'static str {
        match self {
            GlobalApprovalMode::Ask => {
                "推荐默认：高风险操作、写文件与未标注外部工具执行前弹出人工确认。"
            }
            GlobalApprovalMode::AllowAll => {
                "已放开全部常规审批：高风险与外部 MCP 工具直接自动放行；批量清空/全删等紧急操作仍保留二次确认底线。"
            }
        }
    }
}

// MARK: - 响应契约

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct McpToolPreviewOut {
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub name: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub description: String,
    #[serde(default)]
    pub read_only: Option<bool>,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct BuiltinMcpServerOut {
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub id: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub name: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub title: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub description: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub transport: String,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub enabled: bool,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub lazy_load: bool,
    #[serde(default, deserialize_with = "de_i32_or_zero")]
    pub direct_tool_count: i32,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub approval_summary: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct ExternalMcpServerOut {
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub id: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub scope: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub name: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub runtime_key: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub title: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub description: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub transport: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub url: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub auth_type: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub auth_header_name: String,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub has_secret: bool,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub secret_hint: String,
    #[serde(default, deserialize_with = "de_vec_or_empty")]
    pub extra_header_names: Vec<String>,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub enabled: bool,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub server_enabled: bool,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub lazy_load: bool,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub approval_mode: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub last_probe_status: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub last_probe_error: String,
    #[serde(default)]
    pub last_probed_at: Option<String>,
    #[serde(default, deserialize_with = "de_i32_or_zero")]
    pub tool_count: i32,
    #[serde(default, deserialize_with = "de_vec_or_empty")]
    pub cached_tools: Vec<McpToolPreviewOut>,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub can_edit: bool,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub can_delete: bool,
}

impl ExternalMcpServerOut {
    /// 空 `approval_mode`（旧后端 / 缺字段）按后端默认 `confirm_writes` 处理。
    pub fn resolved_approval_mode(&self) -> McpApprovalMode {
        McpApprovalMode::from_raw(self.approval_mode.as_str())
    }

    pub fn resolved_transport(&self) -> McpTransport {
        McpTransport::from_raw(self.transport.as_str())
    }

    pub fn resolved_auth_type(&self) -> McpAuthType {
        McpAuthType::from_raw(self.auth_type.as_str())
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct McpServerListOut {
    #[serde(default, deserialize_with = "de_vec_or_empty")]
    pub builtin_servers: Vec<BuiltinMcpServerOut>,
    #[serde(default, deserialize_with = "de_vec_or_empty")]
    pub external_servers: Vec<ExternalMcpServerOut>,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub can_manage_firm: bool,
}

impl McpServerListOut {
    pub fn server(&self, id: &str) -> Option<&ExternalMcpServerOut> {
        self.external_servers.iter().find(|server| server.id == id)
    }

    /// 就地替换（或追加）一台外部服务；创建 / 更新 / 拨测 / 开关共用。
    pub fn upsert(&mut self, server: ExternalMcpServerOut) {
        match self
            .external_servers
            .iter_mut()
            .find(|existing| existing.id == server.id)
        {
            Some(existing) => *existing = server,
            None => self.external_servers.push(server),
        }
    }

    pub fn remove(&mut self, id: &str) {
        self.external_servers.retain(|server| server.id != id);
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct McpServerProbeOut {
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub ok: bool,
    #[serde(default, deserialize_with = "de_i32_or_zero")]
    pub tool_count: i32,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub error: String,
    #[serde(default)]
    pub server: ExternalMcpServerOut,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct GlobalApprovalModeOut {
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub mode: String,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub critical_protected: bool,
}

impl GlobalApprovalModeOut {
    pub fn resolved_mode(&self) -> GlobalApprovalMode {
        GlobalApprovalMode::from_raw(self.mode.as_str())
    }
}

// MARK: - 请求契约

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct McpServerCreateRequest {
    #[serde(default = "default_lawyer_scope")]
    pub scope: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub name: Option<String>,
    pub title: String,
    #[serde(default)]
    pub description: String,
    #[serde(default = "default_transport")]
    pub transport: String,
    pub url: String,
    #[serde(default = "default_auth_type")]
    pub auth_type: String,
    #[serde(default)]
    pub auth_header_name: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub secret: Option<String>,
    /// 附加请求头（后端 `extra_headers: dict[str, str]`，加密落库；列表回执只给名字）。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub extra_headers: Option<BTreeMap<String, String>>,
    #[serde(default)]
    pub enabled: bool,
    #[serde(default)]
    pub lazy_load: bool,
    #[serde(default = "default_approval_mode")]
    pub approval_mode: String,
}

fn default_lawyer_scope() -> String {
    "lawyer".to_string()
}

fn default_transport() -> String {
    McpTransport::StreamableHttp.as_str().to_string()
}

fn default_auth_type() -> String {
    McpAuthType::None.as_str().to_string()
}

fn default_approval_mode() -> String {
    McpApprovalMode::ConfirmWrites.as_str().to_string()
}

impl McpServerCreateRequest {
    pub fn new(title: &str, url: &str) -> Self {
        Self {
            scope: default_lawyer_scope(),
            name: None,
            title: title.to_string(),
            description: String::new(),
            transport: default_transport(),
            url: url.to_string(),
            auth_type: default_auth_type(),
            auth_header_name: String::new(),
            secret: None,
            extra_headers: None,
            enabled: true,
            lazy_load: true,
            approval_mode: default_approval_mode(),
        }
    }
}

/// `PATCH /agent/mcp-servers/{id}`：只发已设置的字段（后端 `exclude_unset` 同口径）。
#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct McpServerUpdateRequest {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub title: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub description: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub transport: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub url: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub auth_type: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub auth_header_name: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub secret: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub clear_secret: Option<bool>,
    /// 附加请求头：`Some(空 map)` = 清空，`None` = 保持原值（后端 `extra_headers is not None` 才算改）。
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub extra_headers: Option<BTreeMap<String, String>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub enabled: Option<bool>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub lazy_load: Option<bool>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub approval_mode: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct McpServerToggleRequest {
    pub enabled: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct GlobalApprovalModeRequest {
    pub mode: String,
}

impl GlobalApprovalModeRequest {
    pub fn new(mode: GlobalApprovalMode) -> Self {
        Self {
            mode: mode.as_str().to_string(),
        }
    }
}

// MARK: - Slug 规范化

/// 外部 MCP slug 规范化（对齐后端 `services/mcp_servers/validation.normalize_slug`）。
pub struct McpServerSlug;

impl McpServerSlug {
    /// 小写化 → 只留 `[a-z0-9_]`，其余折叠成单个 `-` → 去首尾多余 `-` → 截到 48 字符。
    pub fn sanitize(raw: &str) -> String {
        let lower = raw.trim().to_lowercase();
        let mut out = String::new();
        let mut last_was_dash = false;
        for ch in lower.chars() {
            let allowed = ch.is_ascii_lowercase() || ch.is_ascii_digit() || ch == '_';
            if allowed {
                out.push(ch);
                last_was_dash = false;
            } else if !out.is_empty() && !last_was_dash {
                out.push('-');
                last_was_dash = true;
            }
        }
        while out.ends_with('-') {
            out.pop();
        }
        if out.chars().count() > 48 {
            out = out.chars().take(48).collect();
        }
        while out.ends_with('-') {
            out.pop();
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    /// 缺字段 / 缺整个列表的旧后端回执必须照样解码成空壳，不能整天丢列表。
    #[test]
    fn list_response_tolerates_missing_fields() {
        let list: McpServerListOut = serde_json::from_value(json!({
            "external_servers": [{ "id": "s1", "name": "虚构服务", "title": "虚构标题", "url": "https://example.invalid/mcp" }]
        }))
        .unwrap();
        assert!(list.builtin_servers.is_empty());
        assert!(!list.can_manage_firm);
        assert_eq!(list.external_servers.len(), 1);
        let server = &list.external_servers[0];
        assert_eq!(server.title, "虚构标题");
        assert_eq!(server.transport, String::new());
        assert_eq!(server.approval_mode, String::new());
        assert!(!server.enabled);
        assert!(server.extra_header_names.is_empty());
        assert_eq!(server.tool_count, 0);

        let empty: McpServerListOut = serde_json::from_value(json!({})).unwrap();
        assert!(empty.external_servers.is_empty());
        assert!(empty.builtin_servers.is_empty());
    }

    /// 未知枚举值一律兜底默认，不 panic 也不丢整台服务。
    #[test]
    fn resolved_enums_fall_back_to_defaults() {
        let server = ExternalMcpServerOut {
            transport: "grpc".into(),
            auth_type: "mtls".into(),
            approval_mode: "future_mode".into(),
            ..Default::default()
        };
        assert_eq!(server.resolved_transport(), McpTransport::StreamableHttp);
        assert_eq!(server.resolved_auth_type(), McpAuthType::None);
        assert_eq!(server.resolved_approval_mode(), McpApprovalMode::ConfirmWrites);
        assert_eq!(McpTransport::from_raw("sse").short_badge(), "SSE");
        assert_eq!(McpAuthType::from_raw("header").display_label(), "自定义请求头");
        assert_eq!(
            McpApprovalMode::from_raw("allow_all").display_label(),
            "放开全部权限（免审批）"
        );

        let mode = GlobalApprovalModeOut {
            mode: "allow_all".into(),
            critical_protected: true,
        };
        assert_eq!(mode.resolved_mode(), GlobalApprovalMode::AllowAll);
        assert_eq!(
            GlobalApprovalModeOut::default().resolved_mode(),
            GlobalApprovalMode::Ask
        );
        assert_eq!(GlobalApprovalModeRequest::new(GlobalApprovalMode::AllowAll).mode, "allow_all");
    }

    /// 更新请求只序列化已设置字段，别把 nil 当成「清空」发给后端。
    #[test]
    fn update_request_serializes_only_set_fields() {
        let patch = McpServerUpdateRequest {
            title: Some("虚构新标题".into()),
            ..Default::default()
        };
        let encoded = serde_json::to_value(&patch).unwrap();
        assert_eq!(encoded, json!({ "title": "虚构新标题" }));
        let create = serde_json::to_value(McpServerCreateRequest::new("虚构服务", "https://example.invalid/mcp"))
            .unwrap();
        assert_eq!(create["scope"], "lawyer");
        assert_eq!(create["transport"], "streamable_http");
        assert_eq!(create["auth_type"], "none");
        assert_eq!(create["approval_mode"], "confirm_writes");
        assert!(create.get("secret").is_none());
    }

    /// 附加请求头（后端 `extra_headers: dict[str, str]`）：只在 Some 时上线，
    /// 空 map = 清空，None = 保持原值；snake_case 往返同形。
    #[test]
    fn extra_headers_round_trip_only_when_set() {
        let mut headers = BTreeMap::new();
        headers.insert("X-Tenant".to_string(), "acme".to_string());

        let create = McpServerCreateRequest {
            extra_headers: Some(headers.clone()),
            ..McpServerCreateRequest::new("虚构服务", "https://example.invalid/mcp")
        };
        let encoded = serde_json::to_value(&create).unwrap();
        assert_eq!(encoded["extra_headers"], json!({ "X-Tenant": "acme" }));
        let decoded: McpServerCreateRequest = serde_json::from_value(encoded).unwrap();
        assert_eq!(decoded.extra_headers, Some(headers.clone()));

        let bare = serde_json::to_value(McpServerCreateRequest::new(
            "虚构服务",
            "https://example.invalid/mcp",
        ))
        .unwrap();
        assert!(bare.get("extra_headers").is_none());

        let patch = McpServerUpdateRequest {
            extra_headers: Some(BTreeMap::new()),
            ..Default::default()
        };
        assert_eq!(
            serde_json::to_value(&patch).unwrap(),
            json!({ "extra_headers": {} })
        );
        let untouched = serde_json::to_value(McpServerUpdateRequest::default()).unwrap();
        assert!(untouched.get("extra_headers").is_none());
    }

    /// slug 规范化与后端 `normalize_slug` 同口径（折叠、去尾、截 48）。
    #[test]
    fn slug_sanitize_matches_backend_rules() {
        assert_eq!(McpServerSlug::sanitize("  法穿 MCP/服务 v2!! "), "mcp-v2");
        assert_eq!(McpServerSlug::sanitize("Alpha Beta_2"), "alpha-beta_2");
        assert_eq!(McpServerSlug::sanitize("--Lead--"), "lead");
        let long = "a".repeat(60);
        assert_eq!(McpServerSlug::sanitize(&long).chars().count(), 48);
        assert_eq!(McpServerSlug::sanitize(&format!("{}-tail", "b".repeat(47))).chars().count(), 47);
    }

    /// 列表就地更新：拨测 / 开关 / 创建共用 `upsert`，删除后不再命中。
    #[test]
    fn list_upsert_and_remove_keep_single_entry_per_id() {
        let mut list = McpServerListOut::default();
        list.upsert(ExternalMcpServerOut {
            id: "s1".into(),
            title: "旧标题".into(),
            tool_count: 0,
            ..Default::default()
        });
        list.upsert(ExternalMcpServerOut {
            id: "s1".into(),
            title: "新标题".into(),
            tool_count: 7,
            ..Default::default()
        });
        assert_eq!(list.external_servers.len(), 1);
        assert_eq!(list.server("s1").unwrap().title, "新标题");
        assert_eq!(list.server("s1").unwrap().tool_count, 7);
        list.remove("s1");
        assert!(list.server("s1").is_none());
    }
}
