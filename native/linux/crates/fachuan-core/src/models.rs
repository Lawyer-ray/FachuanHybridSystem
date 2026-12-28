//! Data models shared across the crate. JSON wire format is snake_case; Rust
//! fields are already snake_case so no rename attributes are needed beyond a
//! few enum variants.

use std::time::SystemTime;

use serde::de::DeserializeOwned;
use serde::{Deserialize, Deserializer, Serialize};
use serde_json::Value;
use zeroize::Zeroize;

use crate::error::FachuanError;

// MARK: - Tolerant deserialization helpers

pub(crate) fn de_string_or_empty<'de, D>(deserializer: D) -> Result<String, D::Error>
where
    D: Deserializer<'de>,
{
    Ok(Option::<String>::deserialize(deserializer)?.unwrap_or_default())
}

pub(crate) fn de_i64_or_zero<'de, D>(deserializer: D) -> Result<i64, D::Error>
where
    D: Deserializer<'de>,
{
    Ok(Option::<i64>::deserialize(deserializer)?.unwrap_or_default())
}

pub(crate) fn de_i32_or_zero<'de, D>(deserializer: D) -> Result<i32, D::Error>
where
    D: Deserializer<'de>,
{
    Ok(Option::<i32>::deserialize(deserializer)?.unwrap_or_default())
}

pub(crate) fn de_bool_or_false<'de, D>(deserializer: D) -> Result<bool, D::Error>
where
    D: Deserializer<'de>,
{
    Ok(Option::<bool>::deserialize(deserializer)?.unwrap_or_default())
}

pub(crate) fn de_vec_or_empty<'de, D, T>(deserializer: D) -> Result<Vec<T>, D::Error>
where
    D: Deserializer<'de>,
    T: Deserialize<'de>,
{
    Ok(Option::<Vec<T>>::deserialize(deserializer)?.unwrap_or_default())
}

pub(crate) fn de_object_or_empty<'de, D>(deserializer: D) -> Result<Value, D::Error>
where
    D: Deserializer<'de>,
{
    Ok(Option::<Value>::deserialize(deserializer)?
        .filter(|value| !value.is_null())
        .unwrap_or_else(default_json_object))
}

pub(crate) fn default_json_object() -> Value {
    Value::Object(serde_json::Map::new())
}

// MARK: - Auth

/// 登录令牌对。`Debug` 手写脱敏，绝不把凭据打出去；`Drop` 清零两段令牌缓冲。
#[derive(Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct TokenPair {
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub access: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub refresh: String,
}

/// 手写 `Debug`：一律输出 `<redacted>`，连长度/前缀也不泄（避免侧信道），
/// 让 `{:?}` / `tracing` 记录令牌对象时不会把凭据带进日志。
impl std::fmt::Debug for TokenPair {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("TokenPair")
            .field("access", &"<redacted>")
            .field("refresh", &"<redacted>")
            .finish()
    }
}

/// 离开作用域时清零两段令牌缓冲，缩短凭据在进程内存里的寿命。
impl Drop for TokenPair {
    fn drop(&mut self) {
        self.access.zeroize();
        self.refresh.zeroize();
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct LawyerUser {
    #[serde(default)]
    pub id: Option<i64>,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub username: String,
    #[serde(default)]
    pub real_name: Option<String>,
    #[serde(default)]
    pub phone: Option<String>,
    #[serde(default)]
    pub is_admin: Option<bool>,
    #[serde(default)]
    pub is_active: Option<bool>,
    #[serde(default)]
    pub avatar_url: Option<String>,
}

// MARK: - Agent sessions / messages

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct AgentSession {
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub session_id: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub title: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub status: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub llm_model: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub agent_kind: String,
    #[serde(default)]
    pub bot_id: Option<String>,
    #[serde(default)]
    pub origin: Option<String>,
    #[serde(default)]
    pub case_id: Option<i64>,
    #[serde(default)]
    pub contract_id: Option<i64>,
    #[serde(default)]
    pub scope_name: Option<String>,
    #[serde(default)]
    pub task_state: Option<String>,
    #[serde(default)]
    pub task_id: Option<String>,
    #[serde(default)]
    pub task_finished_at: Option<String>,
    #[serde(default)]
    pub task_error: Option<String>,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub created_at: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub updated_at: String,
}

impl AgentSession {
    /// The business scope this session belongs to, mirroring Apple's
    /// `AgentSession.businessScope`: a missing or conflicting anchor never
    /// degrades into a generic chat scope.
    pub fn business_scope(&self) -> Option<SessionScope> {
        if self.session_id.is_empty() {
            return None;
        }
        let origin = self.origin.as_deref().unwrap_or("");
        if let Some(case_id) = self.case_id {
            if case_id <= 0 || (origin != "case" && origin != "task") {
                return None;
            }
            return Some(SessionScope {
                kind: ScopeKind::Case,
                ref_id: Some(case_id),
                title: self.scope_name.clone().unwrap_or_default(),
            });
        }
        if let Some(contract_id) = self.contract_id {
            if contract_id <= 0 || (origin != "contract" && origin != "task") {
                return None;
            }
            return Some(SessionScope {
                kind: ScopeKind::Contract,
                ref_id: Some(contract_id),
                title: self.scope_name.clone().unwrap_or_default(),
            });
        }
        if origin == "chat" || origin == "task" {
            return Some(SessionScope::chat());
        }
        None
    }
}

#[derive(Debug, Clone, PartialEq, Default, Serialize, Deserialize)]
pub struct AgentHistoryMessage {
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub message_id: i64,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub role: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub content: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub tool_name: String,
    #[serde(default)]
    pub agent_kind: Option<String>,
    #[serde(default)]
    pub rating: Option<String>,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub created_at: String,
    #[serde(default)]
    pub metadata: Option<Value>,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct AgentSpec {
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub kind: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub model: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub thinking_level: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct BackendOption {
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub kind: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub label: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub description: String,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub available: bool,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub reason: String,
    #[serde(default, deserialize_with = "de_vec_or_empty")]
    pub models: Vec<String>,
    #[serde(default)]
    pub default_model: Option<String>,
    #[serde(default, deserialize_with = "de_vec_or_empty")]
    pub thinking_levels: Vec<String>,
    #[serde(default)]
    pub action: Option<String>,
    #[serde(default)]
    pub action_label: Option<String>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord, Default, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum ScopeKind {
    #[default]
    Chat,
    Contract,
    Case,
}

impl ScopeKind {
    pub fn origin(&self) -> &'static str {
        match self {
            ScopeKind::Chat => "chat",
            ScopeKind::Contract => "contract",
            ScopeKind::Case => "case",
        }
    }

    /// Parse a server `origin` string into the scope kind that owns it.
    pub fn from_origin(origin: &str) -> Option<ScopeKind> {
        match origin {
            "chat" => Some(ScopeKind::Chat),
            "contract" => Some(ScopeKind::Contract),
            "case" => Some(ScopeKind::Case),
            _ => None,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct SessionScope {
    #[serde(default)]
    pub kind: ScopeKind,
    #[serde(default)]
    pub ref_id: Option<i64>,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub title: String,
}

impl SessionScope {
    pub fn origin(&self) -> &'static str {
        self.kind.origin()
    }

    pub fn chat() -> Self {
        Self {
            kind: ScopeKind::Chat,
            ref_id: None,
            title: String::new(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct ScopeOption {
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub id: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub kind: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub name: String,
    #[serde(default)]
    pub contract_id: Option<i64>,
    #[serde(default)]
    pub status: Option<String>,
}

// MARK: - Pending approvals / questions

#[derive(Debug, Clone, PartialEq, Default, Serialize, Deserialize)]
pub struct PendingApproval {
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub approval_id: String,
    #[serde(default)]
    pub session_id: Option<String>,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub tool_name: String,
    #[serde(default = "default_json_object", deserialize_with = "de_object_or_empty")]
    pub tool_args: Value,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub message: String,
    #[serde(default)]
    pub risk_level: Option<String>,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub needs_second_confirmation: bool,
    #[serde(default)]
    pub agent: Option<String>,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub waiter_dead: bool,
    #[serde(default)]
    pub created_at: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Default, Serialize, Deserialize)]
pub struct PendingQuestion {
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub question_id: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub session_id: String,
    #[serde(default, deserialize_with = "de_vec_or_empty")]
    pub questions: Vec<QuestionSpec>,
    #[serde(default)]
    pub timeout_seconds: Option<f64>,
    #[serde(default)]
    pub agent_kind: Option<String>,
    #[serde(default)]
    pub submitted: Option<String>,
    #[serde(default)]
    pub created_at: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct QuestionOption {
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub label: String,
    #[serde(default)]
    pub description: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct QuestionSpec {
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub id: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub question: String,
    #[serde(default)]
    pub context: Option<String>,
    #[serde(default, deserialize_with = "de_vec_or_empty")]
    pub options: Vec<QuestionOption>,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub allow_freeform: bool,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub allow_multiple: bool,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub allow_comment: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct QuestionAnswerItem {
    pub id: String,
    #[serde(default, deserialize_with = "de_vec_or_empty")]
    pub selections: Vec<String>,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub text: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub comment: String,
}

impl QuestionAnswerItem {
    pub fn new(id: &str) -> Self {
        Self {
            id: id.to_string(),
            selections: Vec::new(),
            text: String::new(),
            comment: String::new(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct QuestionAnswerReceipt {
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub success: bool,
    #[serde(default)]
    pub accepted: Option<bool>,
    #[serde(default)]
    pub note: Option<String>,
    #[serde(default)]
    pub error: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct ApprovalDecideResult {
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub success: bool,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub approved: bool,
    #[serde(default)]
    pub error: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct AbortReceipt {
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub success: bool,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub disposition: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct SteerReceipt {
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub success: bool,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub disposition: String,
}

#[derive(Debug, Clone, PartialEq, Default, Serialize, Deserialize)]
pub struct SessionStats {
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub output_tokens: i64,
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub input_tokens: i64,
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub cache_read_tokens: i64,
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub cache_write_tokens: i64,
    #[serde(default)]
    pub context_used_tokens: Option<i64>,
    #[serde(default)]
    pub context_total_tokens: Option<i64>,
    #[serde(default)]
    pub context_percent: Option<f64>,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct CompactReceipt {
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub compacted: bool,
    #[serde(default)]
    pub context_used_tokens: Option<i64>,
    #[serde(default)]
    pub context_total_tokens: Option<i64>,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct AttachmentReceipt {
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub attachment_id: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub filename: String,
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub size: i64,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub mime: String,
    // Reference-type attachments (a file dragged out of a bound folder) carry
    // their owner + relative path; plain uploads leave all three as `None`.
    #[serde(default)]
    pub ref_owner_kind: Option<String>,
    #[serde(default)]
    pub ref_contract_id: Option<i64>,
    #[serde(default)]
    pub ref_subpath: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct ClearQueueReceipt {
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub success: bool,
    #[serde(default, deserialize_with = "de_vec_or_empty")]
    pub messages: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct ToolCancelReceipt {
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub ok: bool,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub reason: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub tool_call_id: String,
}

/// `POST /agent/sessions/{id}/regenerate` `mode` values.
#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum RegenerateMode {
    #[default]
    Regenerate,
    Continue,
}

impl RegenerateMode {
    pub fn as_str(&self) -> &'static str {
        match self {
            RegenerateMode::Regenerate => "regenerate",
            RegenerateMode::Continue => "continue",
        }
    }

    pub fn parse(raw: &str) -> Option<RegenerateMode> {
        match raw.trim() {
            "regenerate" => Some(RegenerateMode::Regenerate),
            "continue" => Some(RegenerateMode::Continue),
            _ => None,
        }
    }
}

// MARK: - Citations / transcript helpers

#[derive(Debug, Clone, PartialEq, Default, Serialize, Deserialize)]
pub struct Citation {
    #[serde(default, deserialize_with = "de_i32_or_zero")]
    pub cite_no: i32,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub kind: String,
    #[serde(default)]
    pub ref_id: Option<i64>,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub name: String,
    #[serde(default)]
    pub page: Option<i32>,
    #[serde(default)]
    pub clause: Option<String>,
    #[serde(default)]
    pub chunk_id: Option<i64>,
    #[serde(default)]
    pub text: Option<String>,
    #[serde(default)]
    pub keywords: Option<Vec<String>>,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct SentRefMeta {
    pub kind: String,
    pub owner_id: i64,
    pub subpath: String,
    pub name: String,
    pub is_folder: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct SelectionQuote {
    pub kind: String,
    pub owner_id: i64,
    pub subpath: String,
    pub name: String,
    pub text: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct BizHint {
    pub kind: String,
    pub title: String,
    pub ref_id: i64,
}

// MARK: - Transcript message

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum MessageRole {
    #[default]
    User,
    Assistant,
    Tool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum ToolState {
    Preparing,
    Running,
    Paused,
    Ok,
    Error,
    Stopped,
}

#[derive(Debug, Clone, PartialEq, Default)]
pub struct CopilotMessage {
    pub id: String,
    pub server_id: Option<i64>,
    pub role: MessageRole,
    pub content: String,
    pub streaming: bool,
    pub failed: bool,
    pub truncated: bool,
    pub thinking: String,
    pub thinking_done: bool,
    pub agent_kind: Option<String>,
    pub model: Option<String>,
    pub tool_name: Option<String>,
    pub tool_call_id: Option<String>,
    pub tool_state: Option<ToolState>,
    pub tool_args: Option<Value>,
    pub citations: Vec<Citation>,
    pub finish_reason: Option<String>,
    pub context_used_tokens: Option<i64>,
    pub context_total_tokens: Option<i64>,
    pub rating: Option<String>,
    // Transcript metadata retained for bubble rendering (Swift CopilotMessage parity).
    pub refs: Vec<SentRefMeta>,
    pub quote: Option<SelectionQuote>,
    pub page_hint: Option<String>,
    pub biz_hint: Option<BizHint>,
    pub attachment_names: Vec<String>,
    pub tool_started_at: Option<SystemTime>,
    pub tool_ended_at: Option<SystemTime>,
    /// Local turn id (`SessionRun::id`) that produced this bubble; reconciles a
    /// streaming placeholder with its persisted row without relying on ids.
    pub local_turn: Option<String>,
    /// Set when a local optimistic user bubble is superseded by the server row
    /// for the same turn; it stays visible but is no longer the anchor.
    pub is_local_copy: bool,
}

// MARK: - SSE events

#[derive(Debug, Clone, PartialEq, Default)]
pub struct SSEFrame {
    pub id: Option<i64>,
    pub event: AgentStreamEvent,
}

/// One SSE `data:` JSON payload. Modeled as a single struct with optional
/// fields so new server fields are ignored and event dispatch only needs
/// `event_type`. `parse` maps JSON `type` → `event_type` (missing → "unknown").
#[derive(Debug, Clone, PartialEq)]
pub struct AgentStreamEvent {
    pub event_type: String,
    pub run_id: Option<String>,
    pub agent: Option<String>,
    pub parent_run_id: Option<String>,
    pub session_id: Option<String>,
    /// Lane list carried by `done`; the multi-lane skip rule requires it to
    /// equal exactly `[primary_lane]`.
    pub agents: Vec<String>,
    pub content: Option<String>,
    pub status: Option<String>,
    pub tool_call_id: Option<String>,
    pub name: Option<String>,
    pub arguments: Option<Value>,
    pub result: Option<String>,
    pub is_error: Option<bool>,
    pub approval_id: Option<String>,
    pub tool_name: Option<String>,
    pub tool_args: Option<Value>,
    pub message: Option<String>,
    pub risk_level: Option<String>,
    pub needs_second_confirmation: Option<bool>,
    pub question_id: Option<String>,
    pub questions: Vec<QuestionSpec>,
    pub timeout_seconds: Option<f64>,
    /// `device_tool_call` 帧的确认条提示标记（MAC-15：本机白名单工具必须弹确认条）。
    /// 客户端始终按 `true` 处理，不因该字段缺省/为假而跳过确认。
    pub requires_approval: Option<bool>,
    pub call_id: Option<String>,
    pub request_id: Option<String>,
    pub action: Option<String>,
    pub phase: Option<String>,
    pub citations: Vec<Citation>,
    pub code: Option<String>,
    pub scope: Option<String>,
    pub message_id: Option<i64>,
    pub finish_reason: Option<String>,
    pub context_used_tokens: Option<i64>,
    pub context_total_tokens: Option<i64>,
    pub output_tokens: Option<i64>,
    pub input_tokens: Option<i64>,
    pub cache_read_tokens: Option<i64>,
    pub cache_write_tokens: Option<i64>,
    /// `error.detail` payload (server hints such as `retry_after_seconds`).
    pub detail: Option<Value>,
}

impl Default for AgentStreamEvent {
    fn default() -> Self {
        Self::new("unknown")
    }
}

impl AgentStreamEvent {
    pub fn new(event_type: &str) -> Self {
        Self {
            event_type: event_type.to_string(),
            run_id: None,
            agent: None,
            parent_run_id: None,
            session_id: None,
            agents: Vec::new(),
            content: None,
            status: None,
            tool_call_id: None,
            name: None,
            arguments: None,
            result: None,
            is_error: None,
            approval_id: None,
            tool_name: None,
            tool_args: None,
            message: None,
            risk_level: None,
            needs_second_confirmation: None,
            question_id: None,
            questions: Vec::new(),
            timeout_seconds: None,
            requires_approval: None,
            call_id: None,
            request_id: None,
            action: None,
            phase: None,
            citations: Vec::new(),
            code: None,
            scope: None,
            message_id: None,
            finish_reason: None,
            context_used_tokens: None,
            context_total_tokens: None,
            output_tokens: None,
            input_tokens: None,
            cache_read_tokens: None,
            cache_write_tokens: None,
            detail: None,
        }
    }

    /// Parse one SSE `data:` payload. Unknown fields are ignored; a missing
    /// `type` becomes `"unknown"`.
    pub fn parse(data: &str) -> Result<AgentStreamEvent, FachuanError> {
        let value: Value =
            serde_json::from_str(data).map_err(|_| FachuanError::Decoding("SSE 帧不是合法 JSON".into()))?;
        let Value::Object(obj) = value else {
            return Err(FachuanError::Decoding("SSE 帧不是 JSON 对象".into()));
        };

        let str_field = |key: &str| -> Option<String> {
            obj.get(key)
                .and_then(|v| v.as_str())
                .map(|s| s.to_string())
        };
        let i64_field = |key: &str| -> Option<i64> { obj.get(key).and_then(|v| v.as_i64()) };
        let f64_field = |key: &str| -> Option<f64> { obj.get(key).and_then(|v| v.as_f64()) };
        let bool_field = |key: &str| -> Option<bool> { obj.get(key).and_then(|v| v.as_bool()) };
        let value_field = |key: &str| -> Option<Value> {
            obj.get(key).filter(|v| !v.is_null()).cloned()
        };

        let mut event = AgentStreamEvent::new(&str_field("type").unwrap_or_else(|| "unknown".to_string()));
        event.run_id = str_field("run_id");
        event.agent = str_field("agent");
        event.parent_run_id = str_field("parent_run_id");
        event.session_id = str_field("session_id");
        event.agents = parse_array(obj.get("agents"));
        event.content = str_field("content");
        event.status = str_field("status");
        event.tool_call_id = str_field("tool_call_id");
        event.name = str_field("name");
        event.arguments = value_field("arguments");
        event.result = str_field("result");
        event.is_error = bool_field("is_error");
        event.approval_id = str_field("approval_id");
        event.tool_name = str_field("tool_name");
        event.tool_args = value_field("tool_args");
        event.message = str_field("message");
        event.risk_level = str_field("risk_level");
        event.needs_second_confirmation = bool_field("needs_second_confirmation");
        event.question_id = str_field("question_id");
        event.questions = parse_array(obj.get("questions"));
        event.timeout_seconds = f64_field("timeout_seconds");
        event.requires_approval = bool_field("requires_approval");
        event.call_id = str_field("call_id");
        event.request_id = str_field("request_id");
        event.action = str_field("action");
        event.phase = str_field("phase");
        event.citations = parse_array(obj.get("citations"));
        event.code = str_field("code");
        event.scope = str_field("scope");
        event.message_id = i64_field("message_id");
        event.finish_reason = str_field("finish_reason");
        event.context_used_tokens = i64_field("context_used_tokens");
        event.context_total_tokens = i64_field("context_total_tokens");
        event.output_tokens = i64_field("output_tokens");
        event.input_tokens = i64_field("input_tokens");
        event.cache_read_tokens = i64_field("cache_read_tokens");
        event.cache_write_tokens = i64_field("cache_write_tokens");
        event.detail = value_field("detail");
        Ok(event)
    }
}

/// Decode an array field item-by-item, skipping malformed entries.
fn parse_array<T: DeserializeOwned>(value: Option<&Value>) -> Vec<T> {
    let Some(Value::Array(items)) = value else {
        return Vec::new();
    };
    items
        .iter()
        .filter_map(|item| serde_json::from_value::<T>(item.clone()).ok())
        .collect()
}

// MARK: - Domain supplement contracts (background / skills / usage / folders / search)

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct BackgroundItem {
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub kind: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub id: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub label: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub status: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub agent: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub started_at: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct BackgroundOut {
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub session_id: String,
    #[serde(default, deserialize_with = "de_vec_or_empty")]
    pub items: Vec<BackgroundItem>,
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub running: i64,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct SkillOut {
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub key: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub name: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub title: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub description: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub scope: String,
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub scope_weight: i64,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub source: String,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub enabled: bool,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub editable: bool,
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub version: i64,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub status: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub review_status: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub review_note: String,
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub published_version: i64,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub has_unpublished_changes: bool,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub effective: bool,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub can_edit: bool,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub can_submit: bool,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub can_review: bool,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub can_archive: bool,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub can_restore: bool,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub can_promote: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct SkillListOut {
    #[serde(default, deserialize_with = "de_vec_or_empty")]
    pub skills: Vec<SkillOut>,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct SkillToggleReceipt {
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub key: String,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub enabled: bool,
}

/// `POST /agent/skills` 的请求体（新建个人技能；`scope=law_firm` / `team` 需对应管理权限）。
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SkillCreateRequest {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub name: Option<String>,
    pub title: String,
    #[serde(default)]
    pub description: String,
    pub body: String,
    #[serde(default = "default_skill_scope")]
    pub scope: String,
}

fn default_skill_scope() -> String {
    "lawyer".to_string()
}

impl SkillCreateRequest {
    pub fn new(title: &str, description: &str, body: &str) -> Self {
        Self {
            name: None,
            title: title.to_string(),
            description: description.to_string(),
            body: body.to_string(),
            scope: default_skill_scope(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Default, Serialize, Deserialize)]
pub struct UsageSummary {
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub runs: i64,
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub ok_runs: i64,
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub error_runs: i64,
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub cancelled_runs: i64,
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub input_tokens: i64,
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub output_tokens: i64,
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub total_tokens: i64,
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub cache_read_tokens: i64,
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub cache_write_tokens: i64,
    #[serde(default)]
    pub cache_hit_rate: f64,
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub tool_calls: i64,
    #[serde(default)]
    pub avg_duration_ms: f64,
    #[serde(default)]
    pub error_rate: f64,
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub month_tokens: i64,
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub budget_tokens: i64,
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub budget_warn: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct AgentTaskReceipt {
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub session_id: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub task_id: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub task_state: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub title: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct TaskCancelReceipt {
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub success: bool,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub task_state: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub message: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct FolderEntry {
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub name: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub subpath: String,
    #[serde(default)]
    pub file_count: Option<i64>,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct FolderFileEntry {
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub name: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub subpath: String,
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub size: i64,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub modified_at: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct FolderEntries {
    #[serde(default, deserialize_with = "de_bool_or_false")]
    pub browsable: bool,
    #[serde(default)]
    pub message: Option<String>,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub path_display: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub subpath: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub parent_subpath: String,
    #[serde(default, deserialize_with = "de_vec_or_empty")]
    pub folders: Vec<FolderEntry>,
    #[serde(default, deserialize_with = "de_vec_or_empty")]
    pub files: Vec<FolderFileEntry>,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct SearchResultItem {
    #[serde(default, deserialize_with = "de_i64_or_zero")]
    pub id: i64,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub title: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub subtitle: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub side: String,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub case_type: String,
    #[serde(default)]
    pub contract_id: Option<i64>,
    #[serde(default, deserialize_with = "de_string_or_empty")]
    pub contract_name: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct GlobalSearchResult {
    #[serde(default, deserialize_with = "de_vec_or_empty")]
    pub clients: Vec<SearchResultItem>,
    #[serde(default, deserialize_with = "de_vec_or_empty")]
    pub cases: Vec<SearchResultItem>,
    #[serde(default, deserialize_with = "de_vec_or_empty")]
    pub contracts: Vec<SearchResultItem>,
    #[serde(default, deserialize_with = "de_vec_or_empty")]
    pub inbox: Vec<SearchResultItem>,
    #[serde(default, deserialize_with = "de_vec_or_empty")]
    pub court_sms: Vec<SearchResultItem>,
    #[serde(default, deserialize_with = "de_vec_or_empty")]
    pub contacts: Vec<SearchResultItem>,
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 令牌对的 `Debug` 不得泄露凭据（包括长度/前缀），只能出 `<redacted>`。
    #[test]
    fn token_pair_debug_redacts_secrets() {
        let pair = TokenPair {
            access: "secret-access-token".to_string(),
            refresh: "secret-refresh-token".to_string(),
        };
        let rendered = format!("{pair:?}");
        assert!(!rendered.contains("secret-access-token"), "{rendered}");
        assert!(!rendered.contains("secret-refresh-token"), "{rendered}");
        // 不暴露长度：脱敏后的文本里不应该出现任何数字。
        assert!(
            !rendered.chars().any(|ch| ch.is_ascii_digit()),
            "不应暴露长度：{rendered}"
        );
        assert!(rendered.contains("<redacted>"), "{rendered}");
        assert_eq!(rendered.matches("<redacted>").count(), 2, "{rendered}");
    }

    #[test]
    fn agent_stream_event_parse_maps_type_and_ignores_unknown_fields() {
        let data = r#"{
            "type": "delta",
            "content": "你好",
            "agent": "pi",
            "run_id": "run-1",
            "parent_run_id": "run-0",
            "unknown_future_field": {"x": 1}
        }"#;
        let event = AgentStreamEvent::parse(data).expect("parse");
        assert_eq!(event.event_type, "delta");
        assert_eq!(event.content.as_deref(), Some("你好"));
        assert_eq!(event.agent.as_deref(), Some("pi"));
        assert_eq!(event.run_id.as_deref(), Some("run-1"));
        assert_eq!(event.parent_run_id.as_deref(), Some("run-0"));
        assert!(event.questions.is_empty());
        assert!(event.citations.is_empty());
    }

    #[test]
    fn agent_stream_event_missing_type_is_unknown() {
        let event = AgentStreamEvent::parse(r#"{"content":"x"}"#).expect("parse");
        assert_eq!(event.event_type, "unknown");
    }

    #[test]
    fn agent_stream_event_rejects_non_object_and_invalid_json() {
        assert!(matches!(
            AgentStreamEvent::parse("[1,2,3]"),
            Err(FachuanError::Decoding(_))
        ));
        assert!(matches!(
            AgentStreamEvent::parse("not-json"),
            Err(FachuanError::Decoding(_))
        ));
    }

    #[test]
    fn agent_stream_event_parses_nested_questions_and_citations() {
        let data = r#"{
            "type": "question_request",
            "question_id": "q-1",
            "questions": [{
                "id": "q-1-a",
                "question": "选择虚构方案？",
                "options": [{"label": "方案A", "description": "说明"}],
                "allow_freeform": true
            }],
            "citations": [{
                "cite_no": 2,
                "kind": "file",
                "ref_id": 10,
                "name": "虚构材料.txt",
                "page": 3
            }],
            "timeout_seconds": 30.5,
            "tool_args": {"path": "a.txt"}
        }"#;
        let event = AgentStreamEvent::parse(data).expect("parse");
        assert_eq!(event.event_type, "question_request");
        assert_eq!(event.question_id.as_deref(), Some("q-1"));
        assert_eq!(event.questions.len(), 1);
        assert_eq!(event.questions[0].id, "q-1-a");
        assert!(event.questions[0].allow_freeform);
        assert!(!event.questions[0].allow_multiple);
        assert_eq!(event.questions[0].options[0].label, "方案A");
        assert_eq!(event.citations.len(), 1);
        assert_eq!(event.citations[0].cite_no, 2);
        assert_eq!(event.timeout_seconds, Some(30.5));
        assert_eq!(
            event.tool_args,
            Some(serde_json::json!({"path": "a.txt"}))
        );
    }

    /// `device_tool_call` 帧的形状：`requires_approval` / `call_id` / `tool_name` / `tool_args`
    /// 都要落到事件上；旧后端缺 `requires_approval` 时保持 `None`，不报错。
    #[test]
    fn agent_stream_event_parses_device_tool_call_fields() {
        let data = r#"{
            "type": "device_tool_call",
            "call_id": "call-1",
            "tool_name": "local_folder_list_and_grep",
            "tool_args": {"subpath": "参考", "keyword": "条款"},
            "requires_approval": true
        }"#;
        let event = AgentStreamEvent::parse(data).expect("parse");
        assert_eq!(event.event_type, "device_tool_call");
        assert_eq!(event.call_id.as_deref(), Some("call-1"));
        assert_eq!(event.tool_name.as_deref(), Some("local_folder_list_and_grep"));
        assert_eq!(event.requires_approval, Some(true));
        assert_eq!(
            event.tool_args,
            Some(serde_json::json!({"subpath": "参考", "keyword": "条款"}))
        );

        let legacy = AgentStreamEvent::parse(
            r#"{"type":"device_tool_call","call_id":"call-2","tool_name":"local_folder_list_and_grep"}"#,
        )
        .expect("parse");
        assert_eq!(legacy.requires_approval, None);
        assert_eq!(legacy.tool_args, None);
    }

    /// 新建技能请求：`name` 可选（缺省不序列化），`scope` 缺省为 `lawyer`。
    #[test]
    fn skill_create_request_defaults_and_omits_absent_name() {
        let encoded = serde_json::to_value(SkillCreateRequest::new("虚构技能", "说明", "正文")).unwrap();
        assert_eq!(encoded["scope"], "lawyer");
        assert!(encoded.get("name").is_none());
        let named = serde_json::to_value(SkillCreateRequest {
            name: Some("fictional-skill".into()),
            ..SkillCreateRequest::new("虚构技能", "说明", "正文")
        })
        .unwrap();
        assert_eq!(named["name"], "fictional-skill");
        let decoded: SkillCreateRequest =
            serde_json::from_str(r#"{"title":"t","body":"b"}"#).expect("decode");
        assert_eq!(decoded.scope, "lawyer");
        assert_eq!(decoded.description, "");
        assert_eq!(decoded.name, None);
    }

    #[test]
    fn agent_session_deserialization_is_tolerant() {
        let session: AgentSession = serde_json::from_str(r#"{"session_id":"s-1"}"#).expect("session");
        assert_eq!(session.session_id, "s-1");
        assert_eq!(session.title, "");
        assert_eq!(session.agent_kind, "");
        assert_eq!(session.case_id, None);

        let nulls: AgentSession =
            serde_json::from_str(r#"{"session_id":"s-2","title":null,"status":null}"#).expect("nulls");
        assert_eq!(nulls.session_id, "s-2");
        assert_eq!(nulls.title, "");
    }

    #[test]
    fn agent_spec_skips_none_fields() {
        let json = serde_json::to_value(AgentSpec {
            kind: "pi".to_string(),
            model: None,
            thinking_level: Some("high".to_string()),
        })
        .unwrap();
        assert_eq!(json, serde_json::json!({"kind": "pi", "thinking_level": "high"}));
    }

    #[test]
    fn session_scope_origin_and_chat() {
        assert_eq!(SessionScope::chat().origin(), "chat");
        assert_eq!(ScopeKind::Contract.origin(), "contract");
        assert_eq!(ScopeKind::Case.origin(), "case");
        let scope = SessionScope {
            kind: ScopeKind::Case,
            ref_id: Some(12),
            title: "虚构案件".into(),
        };
        assert_eq!(scope.origin(), "case");
    }

    #[test]
    fn question_answer_item_new_defaults() {
        let item = QuestionAnswerItem::new("q-1");
        assert_eq!(item.id, "q-1");
        assert!(item.selections.is_empty());
        assert!(item.text.is_empty());
        assert!(item.comment.is_empty());
    }

    #[test]
    fn pending_approval_tool_args_defaults_to_object() {
        let approval: PendingApproval =
            serde_json::from_str(r#"{"approval_id":"ap-1","tool_name":"bash"}"#).expect("approval");
        assert_eq!(approval.tool_args, serde_json::json!({}));
        assert!(!approval.needs_second_confirmation);
        assert!(!approval.waiter_dead);
    }
}
