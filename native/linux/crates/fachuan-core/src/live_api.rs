//! `CopilotAPI` trait plus the real reqwest-backed implementation.

use std::sync::Arc;

use futures_util::stream::BoxStream;
use serde::de::DeserializeOwned;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use url::Url;

use crate::api::APIClient;
use crate::auth::{AuthManager, BoxFuture};
use crate::device_tool::{
    DeviceToolCallId, DeviceToolResultReceipt, LocalDeviceToolResult,
};
use crate::error::FachuanError;
use crate::mcp::{
    ExternalMcpServerOut, GlobalApprovalMode, GlobalApprovalModeOut, GlobalApprovalModeRequest,
    McpServerCreateRequest, McpServerListOut, McpServerProbeOut, McpServerToggleRequest,
    McpServerUpdateRequest,
};
use crate::models::{
    AbortReceipt, AgentHistoryMessage, AgentSession, AgentSpec, AgentStreamEvent,
    AgentTaskReceipt, ApprovalDecideResult, AttachmentReceipt, BackendOption, BackgroundOut,
    ClearQueueReceipt, CompactReceipt, FolderEntries, GlobalSearchResult, PendingApproval,
    PendingQuestion, QuestionAnswerItem, QuestionAnswerReceipt, RegenerateMode, ScopeKind,
    ScopeOption, SessionScope, SessionStats, SkillCreateRequest, SkillOut, SkillListOut,
    SkillToggleReceipt, SteerReceipt, TaskCancelReceipt, ToolCancelReceipt, UsageSummary,
    SSEFrame,
};
use crate::sse::{parse_sse_stream, SseRetry};

/// Every `/api/v1/agent/**` endpoint the store consumes. Boxed futures keep the
/// trait object-safe so `CopilotStore` holds `Arc<dyn CopilotAPI>`.
#[allow(unused_variables)]
pub trait CopilotAPI: Send + Sync {
    fn list_sessions<'a>(
        &'a self,
        limit: i32,
        origin: Option<&'a str>,
        case_id: Option<i64>,
        contract_id: Option<i64>,
    ) -> BoxFuture<'a, Result<Vec<AgentSession>, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn create_session<'a>(
        &'a self,
        title: &'a str,
        agent_kind: Option<&'a str>,
        scope: &'a SessionScope,
    ) -> BoxFuture<'a, Result<AgentSession, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn rename_session<'a>(
        &'a self,
        session_id: &'a str,
        title: &'a str,
    ) -> BoxFuture<'a, Result<AgentSession, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn delete_session<'a>(
        &'a self,
        session_id: &'a str,
    ) -> BoxFuture<'a, Result<i64, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn fetch_history<'a>(
        &'a self,
        session_id: &'a str,
        limit: i32,
        before_id: Option<i64>,
    ) -> BoxFuture<'a, Result<Vec<AgentHistoryMessage>, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn fetch_backends(&self) -> BoxFuture<'_, Result<Vec<BackendOption>, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn session_stats<'a>(
        &'a self,
        session_id: &'a str,
    ) -> BoxFuture<'a, Result<SessionStats, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn compact<'a>(
        &'a self,
        session_id: &'a str,
    ) -> BoxFuture<'a, Result<CompactReceipt, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn fetch_scope_options(&self) -> BoxFuture<'_, Result<Vec<ScopeOption>, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn send_message<'a>(
        &'a self,
        session_id: &'a str,
        message: &'a str,
        agents: &'a [AgentSpec],
        idempotency_key: &'a str,
    ) -> BoxFuture<'a, Result<BoxStream<'static, Result<SSEFrame, FachuanError>>, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn abort<'a>(
        &'a self,
        session_id: &'a str,
    ) -> BoxFuture<'a, Result<AbortReceipt, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn decide_approval<'a>(
        &'a self,
        approval_id: &'a str,
        approved: bool,
        reason: &'a str,
    ) -> BoxFuture<'a, Result<ApprovalDecideResult, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn pending_approvals(&self) -> BoxFuture<'_, Result<Vec<PendingApproval>, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn answer_question<'a>(
        &'a self,
        question_id: &'a str,
        answers: &'a [QuestionAnswerItem],
        skipped: bool,
    ) -> BoxFuture<'a, Result<QuestionAnswerReceipt, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn pending_questions(&self) -> BoxFuture<'_, Result<Vec<PendingQuestion>, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn rate_message<'a>(
        &'a self,
        message_id: i64,
        rating: &'a str,
    ) -> BoxFuture<'a, Result<Value, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn upload_attachment<'a>(
        &'a self,
        session_id: &'a str,
        filename: &'a str,
        mime: &'a str,
        data: Vec<u8>,
    ) -> BoxFuture<'a, Result<AttachmentReceipt, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    // MARK: - Live controls while a turn is running

    /// In-turn interjection: applied after the current tool call, before the
    /// next model call.
    fn steer<'a>(
        &'a self,
        session_id: &'a str,
        message: &'a str,
    ) -> BoxFuture<'a, Result<SteerReceipt, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    /// Queue one more turn after the current one drains.
    fn follow_up<'a>(
        &'a self,
        session_id: &'a str,
        message: &'a str,
    ) -> BoxFuture<'a, Result<SteerReceipt, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    /// Withdraw queued steers / follow-ups.
    fn clear_queue<'a>(
        &'a self,
        session_id: &'a str,
    ) -> BoxFuture<'a, Result<ClearQueueReceipt, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    /// Cancel one running tool call without touching the rest of the turn.
    fn cancel_tool<'a>(
        &'a self,
        session_id: &'a str,
        tool_call_id: &'a str,
    ) -> BoxFuture<'a, Result<ToolCancelReceipt, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    /// Replay control frames after `last_event_id` (empty without Redis).
    fn replay_events<'a>(
        &'a self,
        session_id: &'a str,
        last_event_id: i64,
    ) -> BoxFuture<'a, Result<Vec<AgentStreamEvent>, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    /// Regenerate / continue from a persisted answer (same SSE shape as send).
    fn regenerate<'a>(
        &'a self,
        session_id: &'a str,
        from_message_id: i64,
        mode: &'a RegenerateMode,
        agent: Option<&'a str>,
    ) -> BoxFuture<'a, Result<BoxStream<'static, Result<SSEFrame, FachuanError>>, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    // MARK: - Domain supplement

    fn fetch_background<'a>(
        &'a self,
        session_id: &'a str,
    ) -> BoxFuture<'a, Result<BackgroundOut, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn submit_task<'a>(
        &'a self,
        message: &'a str,
        title: &'a str,
        scope: &'a SessionScope,
    ) -> BoxFuture<'a, Result<AgentTaskReceipt, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn cancel_task<'a>(
        &'a self,
        session_id: &'a str,
    ) -> BoxFuture<'a, Result<TaskCancelReceipt, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn task_status<'a>(
        &'a self,
        session_id: &'a str,
    ) -> BoxFuture<'a, Result<AgentTaskReceipt, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn fetch_skills(&self) -> BoxFuture<'_, Result<Vec<SkillOut>, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn toggle_skill<'a>(
        &'a self,
        key: &'a str,
        enabled: bool,
    ) -> BoxFuture<'a, Result<SkillToggleReceipt, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn fetch_usage<'a>(&'a self, days: i32) -> BoxFuture<'a, Result<UsageSummary, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn fetch_folder_entries<'a>(
        &'a self,
        scope: &'a SessionScope,
        subpath: &'a str,
    ) -> BoxFuture<'a, Result<FolderEntries, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn create_folder_ref<'a>(
        &'a self,
        session_id: &'a str,
        kind: &'a str,
        owner_id: i64,
        subpath: &'a str,
    ) -> BoxFuture<'a, Result<AttachmentReceipt, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn global_search<'a>(
        &'a self,
        query: &'a str,
        limit: i32,
    ) -> BoxFuture<'a, Result<GlobalSearchResult, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    #[allow(clippy::too_many_arguments)]
    fn submit_ui_action_result<'a>(
        &'a self,
        call_id: &'a str,
        outcome: &'a str,
        code: &'a str,
        detail: &'a str,
        observed_location: &'a str,
    ) -> BoxFuture<'a, Result<(), FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    #[allow(clippy::too_many_arguments)]
    fn submit_ui_snapshot<'a>(
        &'a self,
        request_id: &'a str,
        state: &'a serde_json::Map<String, Value>,
        route: &'a str,
        note: Option<&'a str>,
        available_actions: &'a [String],
        blocked_actions: &'a [String],
        private_state: &'a serde_json::Map<String, Value>,
    ) -> BoxFuture<'a, Result<(), FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    // MARK: - 外部 MCP 服务管理 / 全局审批模式

    fn fetch_mcp_servers(&self) -> BoxFuture<'_, Result<McpServerListOut, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn create_mcp_server<'a>(
        &'a self,
        payload: &'a McpServerCreateRequest,
    ) -> BoxFuture<'a, Result<ExternalMcpServerOut, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn update_mcp_server<'a>(
        &'a self,
        id: &'a str,
        payload: &'a McpServerUpdateRequest,
    ) -> BoxFuture<'a, Result<ExternalMcpServerOut, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn toggle_mcp_server<'a>(
        &'a self,
        id: &'a str,
        enabled: bool,
    ) -> BoxFuture<'a, Result<ExternalMcpServerOut, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn probe_mcp_server<'a>(
        &'a self,
        id: &'a str,
    ) -> BoxFuture<'a, Result<McpServerProbeOut, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn delete_mcp_server<'a>(&'a self, id: &'a str) -> BoxFuture<'a, Result<(), FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn fetch_global_approval_mode(&self) -> BoxFuture<'_, Result<GlobalApprovalModeOut, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn set_global_approval_mode<'a>(
        &'a self,
        mode: &'a GlobalApprovalMode,
    ) -> BoxFuture<'a, Result<GlobalApprovalModeOut, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    // MARK: - 技能新建 / 删除（列表与开关见上方的 `fetch_skills` / `toggle_skill`）

    fn create_skill<'a>(
        &'a self,
        payload: &'a SkillCreateRequest,
    ) -> BoxFuture<'a, Result<SkillOut, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    fn delete_skill<'a>(&'a self, key: &'a str) -> BoxFuture<'a, Result<(), FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }

    // MARK: - 端侧白名单工具回执

    fn submit_device_tool_result<'a>(
        &'a self,
        result: &'a LocalDeviceToolResult,
    ) -> BoxFuture<'a, Result<DeviceToolResultReceipt, FachuanError>> {
        Box::pin(async { Err(FachuanError::Network("未实现".into())) })
    }
}

#[derive(Clone)]
pub struct LiveCopilotAPI {
    client: APIClient,
}

impl LiveCopilotAPI {
    pub fn new(base_url: &str, auth: Arc<AuthManager>) -> Self {
        Self {
            client: APIClient::new(base_url, auth),
        }
    }

    pub async fn list_sessions(
        &self,
        limit: i32,
        origin: Option<&str>,
        case_id: Option<i64>,
        contract_id: Option<i64>,
    ) -> Result<Vec<AgentSession>, FachuanError> {
        let mut query: Vec<(&str, String)> = vec![("limit", limit.to_string())];
        if let Some(origin) = origin.filter(|value| !value.is_empty()) {
            query.push(("origin", origin.to_string()));
        }
        if let Some(case_id) = case_id {
            query.push(("case_id", case_id.to_string()));
        }
        if let Some(contract_id) = contract_id {
            query.push(("contract_id", contract_id.to_string()));
        }
        self.client.get("agent/sessions", &query).await
    }

    pub async fn create_session(
        &self,
        title: &str,
        agent_kind: Option<&str>,
        scope: &SessionScope,
    ) -> Result<AgentSession, FachuanError> {
        let body = CreateSessionBody {
            title,
            origin: scope.origin(),
            case_id: if scope.kind == ScopeKind::Case {
                scope.ref_id
            } else {
                None
            },
            contract_id: if scope.kind == ScopeKind::Contract {
                scope.ref_id
            } else {
                None
            },
            agent_kind: agent_kind.filter(|value| !value.is_empty()),
        };
        self.client.post("agent/sessions", &body).await
    }

    pub async fn rename_session(
        &self,
        session_id: &str,
        title: &str,
    ) -> Result<AgentSession, FachuanError> {
        self.client
            .patch(
                &format!("agent/sessions/{session_id}"),
                &RenameSessionBody { title },
            )
            .await
    }

    pub async fn delete_session(&self, session_id: &str) -> Result<i64, FachuanError> {
        let receipt: DeleteSessionReceipt = self
            .client
            .delete(&format!("agent/sessions/{session_id}"))
            .await?;
        Ok(receipt.deleted)
    }

    pub async fn fetch_history(
        &self,
        session_id: &str,
        limit: i32,
        before_id: Option<i64>,
    ) -> Result<Vec<AgentHistoryMessage>, FachuanError> {
        let mut query: Vec<(&str, String)> = vec![("limit", limit.to_string())];
        if let Some(before_id) = before_id {
            query.push(("before_id", before_id.to_string()));
        }
        self.client
            .get(&format!("agent/sessions/{session_id}/messages"), &query)
            .await
    }

    pub async fn fetch_backends(&self) -> Result<Vec<BackendOption>, FachuanError> {
        self.client.get("agent/backends", &[]).await
    }

    pub async fn session_stats(&self, session_id: &str) -> Result<SessionStats, FachuanError> {
        self.client
            .get(&format!("agent/sessions/{session_id}/stats"), &[])
            .await
    }

    pub async fn compact(&self, session_id: &str) -> Result<CompactReceipt, FachuanError> {
        self.client
            .post_empty(&format!("agent/sessions/{session_id}/compact"))
            .await
    }

    /// Contracts + cases (project / subproject options). A failure of either
    /// endpoint must not block the other.
    pub async fn fetch_scope_options(&self) -> Result<Vec<ScopeOption>, FachuanError> {
        let contract_query = vec![
            ("page_size", "200".to_string()),
            ("slim", "true".to_string()),
            ("include_facets", "false".to_string()),
        ];
        let case_query = vec![
            ("slim", "true".to_string()),
            ("limit", "200".to_string()),
        ];
        let contracts_fut = self
            .client
            .get::<ContractListPage>("contracts/contracts", &contract_query);
        let cases_fut = self
            .client
            .get::<Vec<CaseSlim>>("cases/cases", &case_query);
        let (contracts_result, cases_result) = futures_util::join!(contracts_fut, cases_fut);

        let mut options = Vec::new();
        if let Ok(page) = contracts_result {
            for item in page.items {
                let Some(id) = item.id else { continue };
                options.push(ScopeOption {
                    id: format!("contract:{id}"),
                    kind: "contract".to_string(),
                    name: item.name,
                    contract_id: Some(id),
                    status: item.status,
                });
            }
        }
        if let Ok(items) = cases_result {
            for item in items {
                let Some(id) = item.id else { continue };
                options.push(ScopeOption {
                    id: format!("case:{id}"),
                    kind: "case".to_string(),
                    name: item.name,
                    contract_id: item.contract_id,
                    status: item.status,
                });
            }
        }
        Ok(options)
    }

    pub async fn send_message(
        &self,
        session_id: &str,
        message: &str,
        agents: &[AgentSpec],
        idempotency_key: &str,
    ) -> Result<BoxStream<'static, Result<SSEFrame, FachuanError>>, FachuanError> {
        let body = SendMessageBody {
            message,
            agents: if agents.is_empty() { None } else { Some(agents) },
            idempotency_key: if idempotency_key.is_empty() {
                None
            } else {
                Some(idempotency_key)
            },
        };
        let body_bytes = serde_json::to_vec(&body)
            .map_err(|_| FachuanError::Decoding("请求体编码失败".into()))?;
        self.open_sse(&format!("agent/sessions/{session_id}/messages"), body_bytes)
            .await
    }

    /// Open one SSE POST with the same one-shot 401 refresh/replay as the JSON
    /// client. Shared by `messages` and `regenerate`.
    async fn open_sse(
        &self,
        path: &str,
        body_bytes: Vec<u8>,
    ) -> Result<BoxStream<'static, Result<SSEFrame, FachuanError>>, FachuanError> {
        let url = self.client.build_url(path, &[])?;
        let access = self.client.token_store().access_token().await;
        let response = send_sse_request(
            self.client.http().clone(),
            url.clone(),
            body_bytes.clone(),
            access.as_deref(),
        )
        .await?;

        let http = self.client.http().clone();
        let token_store = self.client.token_store().clone();
        let retry_url = url;
        let retry_body = body_bytes;
        let retry: SseRetry = Box::new(move || {
            let http = http.clone();
            let url = retry_url.clone();
            let body = retry_body.clone();
            let token_store = token_store.clone();
            Box::pin(async move {
                let refreshed = token_store.refresh_tokens().await?;
                send_sse_request(http, url, body, Some(&refreshed.access)).await
            })
        });
        parse_sse_stream(response, Some(retry)).await
    }

    pub async fn abort(&self, session_id: &str) -> Result<AbortReceipt, FachuanError> {
        self.client
            .post_empty(&format!("agent/sessions/{session_id}/abort"))
            .await
    }

    pub async fn decide_approval(
        &self,
        approval_id: &str,
        approved: bool,
        reason: &str,
    ) -> Result<ApprovalDecideResult, FachuanError> {
        self.client
            .post(
                &format!("agent/approval/{approval_id}/decide"),
                &ApprovalDecideBody { approved, reason },
            )
            .await
    }

    pub async fn pending_approvals(&self) -> Result<Vec<PendingApproval>, FachuanError> {
        let rows: Vec<PendingApprovalDto> = self.client.get("agent/approvals/pending", &[]).await?;
        Ok(rows
            .into_iter()
            .map(|row| PendingApproval {
                approval_id: row.approval_id,
                session_id: row.session_id.filter(|value| !value.is_empty()),
                tool_name: row.tool_name,
                tool_args: row.tool_args.unwrap_or_else(|| serde_json::json!({})),
                message: String::new(),
                risk_level: row.risk_level,
                needs_second_confirmation: false,
                agent: None,
                waiter_dead: row.waiter_dead,
                created_at: row.created_at,
            })
            .collect())
    }

    pub async fn answer_question(
        &self,
        question_id: &str,
        answers: &[QuestionAnswerItem],
        skipped: bool,
    ) -> Result<QuestionAnswerReceipt, FachuanError> {
        self.client
            .post(
                &format!("agent/question/{question_id}/answer"),
                &QuestionAnswerBody { answers, skipped },
            )
            .await
    }

    pub async fn pending_questions(&self) -> Result<Vec<PendingQuestion>, FachuanError> {
        let rows: Vec<PendingQuestionDto> = self.client.get("agent/questions/pending", &[]).await?;
        Ok(rows
            .into_iter()
            .map(|row| PendingQuestion {
                question_id: row.question_id,
                session_id: row.session_id.unwrap_or_default(),
                questions: row.questions,
                timeout_seconds: None,
                agent_kind: None,
                submitted: None,
                created_at: row.created_at,
            })
            .collect())
    }

    pub async fn rate_message(
        &self,
        message_id: i64,
        rating: &str,
    ) -> Result<Value, FachuanError> {
        self.client
            .post(
                &format!("agent/messages/{message_id}/rating"),
                &RatingBody { rating },
            )
            .await
    }

    pub async fn upload_attachment(
        &self,
        session_id: &str,
        filename: &str,
        mime: &str,
        data: Vec<u8>,
    ) -> Result<AttachmentReceipt, FachuanError> {
        self.client
            .upload(
                &format!("agent/sessions/{session_id}/attachments"),
                filename,
                mime,
                data,
            )
            .await
    }

    /// `GET /agent/sessions/{id}/background`.
    pub async fn fetch_background(&self, session_id: &str) -> Result<BackgroundOut, FachuanError> {
        self.client
            .get(&format!("agent/sessions/{session_id}/background"), &[])
            .await
    }

    // MARK: - Live controls

    pub async fn steer(&self, session_id: &str, message: &str) -> Result<SteerReceipt, FachuanError> {
        self.client
            .post(
                &format!("agent/sessions/{session_id}/steer"),
                &SteerBody { message },
            )
            .await
    }

    pub async fn follow_up(&self, session_id: &str, message: &str) -> Result<SteerReceipt, FachuanError> {
        self.client
            .post(
                &format!("agent/sessions/{session_id}/follow-up"),
                &SteerBody { message },
            )
            .await
    }

    pub async fn clear_queue(&self, session_id: &str) -> Result<ClearQueueReceipt, FachuanError> {
        self.client
            .delete(&format!("agent/sessions/{session_id}/queue"))
            .await
    }

    pub async fn cancel_tool(
        &self,
        session_id: &str,
        tool_call_id: &str,
    ) -> Result<ToolCancelReceipt, FachuanError> {
        self.client
            .post_empty(&format!(
                "agent/sessions/{session_id}/tools/{tool_call_id}/cancel"
            ))
            .await
    }

    /// `GET /agent/sessions/{id}/events/replay?last_event_id=N`. Each element is
    /// a raw `AgentStreamEvent` object; unparseable rows are skipped.
    pub async fn replay_events(
        &self,
        session_id: &str,
        last_event_id: i64,
    ) -> Result<Vec<AgentStreamEvent>, FachuanError> {
        let frames: Vec<Value> = self
            .client
            .get(
                &format!("agent/sessions/{session_id}/events/replay"),
                &[("last_event_id", last_event_id.to_string())],
            )
            .await?;
        Ok(frames
            .into_iter()
            .filter_map(|frame| AgentStreamEvent::parse(&frame.to_string()).ok())
            .collect())
    }

    pub async fn regenerate(
        &self,
        session_id: &str,
        from_message_id: i64,
        mode: &RegenerateMode,
        agent: Option<&str>,
    ) -> Result<BoxStream<'static, Result<SSEFrame, FachuanError>>, FachuanError> {
        let body = RegenerateBody {
            from_message_id,
            mode: mode.as_str(),
            agents: agent
                .filter(|agent| !agent.is_empty())
                .map(|agent| vec![agent.to_string()]),
        };
        let body_bytes = serde_json::to_vec(&body)
            .map_err(|_| FachuanError::Decoding("请求体编码失败".into()))?;
        self.open_sse(&format!("agent/sessions/{session_id}/regenerate"), body_bytes)
            .await
    }

    // MARK: - Domain supplement

    pub async fn submit_task(
        &self,
        message: &str,
        title: &str,
        scope: &SessionScope,
    ) -> Result<AgentTaskReceipt, FachuanError> {
        // `TaskIn` only has case_id / contract_id; origin is always `task`.
        let body = SubmitTaskBody {
            message,
            title,
            case_id: if scope.kind == ScopeKind::Case {
                scope.ref_id
            } else {
                None
            },
            contract_id: if scope.kind == ScopeKind::Contract {
                scope.ref_id
            } else {
                None
            },
        };
        self.client.post("agent/tasks", &body).await
    }

    pub async fn cancel_task(&self, session_id: &str) -> Result<TaskCancelReceipt, FachuanError> {
        match self
            .client
            .delete::<TaskCancelReceipt>(&format!("agent/tasks/{session_id}"))
            .await
        {
            Ok(receipt) => Ok(receipt),
            // The backend answers 409 when the task already started: that is a
            // refusal, not a transport failure. The body is never echoed.
            Err(FachuanError::Http { status: 409, .. }) => Ok(TaskCancelReceipt {
                success: false,
                task_state: String::new(),
                message: "任务当前无法取消".to_string(),
            }),
            Err(error) => Err(error),
        }
    }

    pub async fn task_status(&self, session_id: &str) -> Result<AgentTaskReceipt, FachuanError> {
        self.client
            .get(&format!("agent/tasks/{session_id}"), &[])
            .await
    }

    /// `GET /agent/skills` returns `{skills: [...]}`; callers get the list.
    pub async fn fetch_skills(&self) -> Result<Vec<SkillOut>, FachuanError> {
        let list: SkillListOut = self.client.get("agent/skills", &[]).await?;
        Ok(list.skills)
    }

    /// `key` looks like `builtin:web-research` / `skill:<uuid>`. It is passed
    /// through unencoded: `:` is a legal path character and the URL builder
    /// encodes everything else exactly once.
    pub async fn toggle_skill(
        &self,
        key: &str,
        enabled: bool,
    ) -> Result<SkillToggleReceipt, FachuanError> {
        self.client
            .patch(&format!("agent/skills/{key}"), &SkillToggleBody { enabled })
            .await
    }

    pub async fn fetch_usage(&self, days: i32) -> Result<UsageSummary, FachuanError> {
        self.client
            .get("agent/usage", &[("days", days.to_string())])
            .await
    }

    pub async fn fetch_folder_entries(
        &self,
        scope: &SessionScope,
        subpath: &str,
    ) -> Result<FolderEntries, FachuanError> {
        let path = match scope.kind {
            ScopeKind::Contract => match scope.ref_id {
                Some(id) => format!("contracts/{id}/folder-entries"),
                None => {
                    return Ok(FolderEntries {
                        browsable: false,
                        message: Some("未指定合同".to_string()),
                        ..Default::default()
                    })
                }
            },
            ScopeKind::Case => match scope.ref_id {
                Some(id) => format!("cases/{id}/folder-entries"),
                None => {
                    return Ok(FolderEntries {
                        browsable: false,
                        message: Some("未指定案件".to_string()),
                        ..Default::default()
                    })
                }
            },
            // A chat session has no bound folder; that is a state, not an error.
            ScopeKind::Chat => {
                return Ok(FolderEntries {
                    browsable: false,
                    message: Some("该会话没有绑定文件夹".to_string()),
                    ..Default::default()
                })
            }
        };
        let mut query: Vec<(&str, String)> = Vec::new();
        if !subpath.is_empty() {
            query.push(("subpath", subpath.to_string()));
        }
        self.client.get(&path, &query).await
    }

    pub async fn create_folder_ref(
        &self,
        session_id: &str,
        kind: &str,
        owner_id: i64,
        subpath: &str,
    ) -> Result<AttachmentReceipt, FachuanError> {
        self.client
            .post(
                &format!("agent/sessions/{session_id}/folder-refs"),
                &FolderRefBody {
                    kind,
                    owner_id,
                    subpath,
                },
            )
            .await
    }

    pub async fn global_search(
        &self,
        query: &str,
        limit: i32,
    ) -> Result<GlobalSearchResult, FachuanError> {
        self.client
            .get(
                "search",
                &[("q", query.to_string()), ("limit", limit.to_string())],
            )
            .await
    }

    /// The receipt (`accepted` / `success` / `note`) only matters to the waiting
    /// page, so it is parsed and dropped.
    pub async fn submit_ui_action_result(
        &self,
        call_id: &str,
        outcome: &str,
        code: &str,
        detail: &str,
        observed_location: &str,
    ) -> Result<(), FachuanError> {
        let _: Value = self
            .client
            .post(
                "agent/ui-action-results",
                &UiActionResultBody {
                    call_id,
                    outcome,
                    code,
                    detail,
                    observed_location,
                },
            )
            .await?;
        Ok(())
    }

    /// `state` / `private_state` are free-form page state; their keys are sent
    /// verbatim (the page owns them, they are not snake_cased).
    pub async fn submit_ui_snapshot(
        &self,
        request_id: &str,
        state: &serde_json::Map<String, Value>,
        route: &str,
        note: Option<&str>,
        available_actions: &[String],
        blocked_actions: &[String],
        private_state: &serde_json::Map<String, Value>,
    ) -> Result<(), FachuanError> {
        let _: Value = self
            .client
            .post(
                &format!("agent/ui-snapshots/{request_id}"),
                &UiSnapshotBody {
                    state,
                    route,
                    note,
                    available_actions,
                    blocked_actions,
                    private_state,
                },
            )
            .await?;
        Ok(())
    }

    // MARK: - 外部 MCP 服务管理 / 全局审批模式

    /// `GET /api/v1/agent/mcp-servers`：内置 + 外部 MCP 服务概览。
    pub async fn fetch_mcp_servers(&self) -> Result<McpServerListOut, FachuanError> {
        self.client.get("agent/mcp-servers", &[]).await
    }

    /// `POST /api/v1/agent/mcp-servers`。
    pub async fn create_mcp_server(
        &self,
        payload: &McpServerCreateRequest,
    ) -> Result<ExternalMcpServerOut, FachuanError> {
        self.client.post("agent/mcp-servers", payload).await
    }

    /// 外部 MCP 服务 id 的路径段校验：后端 id 是 UUID 形状（字母数字 / `-` / `_`），
    /// 任何含 `/`、`?`、`#`、`..` 或空白的输入都拒绝，避免拼路径注入。
    fn mcp_server_path_id(id: &str) -> Result<&str, FachuanError> {
        let trimmed = id.trim();
        let valid = !trimmed.is_empty()
            && trimmed.len() <= 64
            && !trimmed.contains("..")
            && trimmed
                .chars()
                .all(|ch| ch.is_ascii_alphanumeric() || ch == '-' || ch == '_');
        if valid {
            Ok(trimmed)
        } else {
            Err(FachuanError::Network("外部 MCP 服务 id 不合法".into()))
        }
    }

    /// `PATCH /api/v1/agent/mcp-servers/{id}`（只发已设置的字段）。
    pub async fn update_mcp_server(
        &self,
        id: &str,
        payload: &McpServerUpdateRequest,
    ) -> Result<ExternalMcpServerOut, FachuanError> {
        let id = Self::mcp_server_path_id(id)?;
        self.client
            .patch(&format!("agent/mcp-servers/{id}"), payload)
            .await
    }

    /// `POST /api/v1/agent/mcp-servers/{id}/toggle`（开关是 POST，不是 PATCH）。
    pub async fn toggle_mcp_server(
        &self,
        id: &str,
        enabled: bool,
    ) -> Result<ExternalMcpServerOut, FachuanError> {
        let id = Self::mcp_server_path_id(id)?;
        self.client
            .post(
                &format!("agent/mcp-servers/{id}/toggle"),
                &McpServerToggleRequest { enabled },
            )
            .await
    }

    /// `POST /api/v1/agent/mcp-servers/{id}/probe`：无请求体。
    pub async fn probe_mcp_server(&self, id: &str) -> Result<McpServerProbeOut, FachuanError> {
        let id = Self::mcp_server_path_id(id)?;
        self.client
            .post_empty(&format!("agent/mcp-servers/{id}/probe"))
            .await
    }

    /// `DELETE /api/v1/agent/mcp-servers/{id}`：回执只有 `{"deleted": true}`，这里只看成功与否。
    pub async fn delete_mcp_server(&self, id: &str) -> Result<(), FachuanError> {
        let id = Self::mcp_server_path_id(id)?;
        let _: Value = self
            .client
            .delete(&format!("agent/mcp-servers/{id}"))
            .await?;
        Ok(())
    }

    /// `GET /api/v1/agent/approval/mode`。
    pub async fn fetch_global_approval_mode(&self) -> Result<GlobalApprovalModeOut, FachuanError> {
        self.client.get("agent/approval/mode", &[]).await
    }

    /// `PUT /api/v1/agent/approval/mode`：后端只有 PUT，没有 PATCH。
    pub async fn set_global_approval_mode(
        &self,
        mode: &GlobalApprovalMode,
    ) -> Result<GlobalApprovalModeOut, FachuanError> {
        self.put_json(
            "agent/approval/mode",
            &GlobalApprovalModeRequest::new(*mode),
        )
        .await
    }

    /// `PUT` 在 `APIClient` 上没有对应方法（只有 GET/POST/PATCH/DELETE），
    /// 而全局审批模式端点只收 PUT：这里复用同一个 client / 令牌刷新链路自己发一次。
    async fn put_json<T: DeserializeOwned, B: Serialize>(
        &self,
        path: &str,
        body: &B,
    ) -> Result<T, FachuanError> {
        let url = self.client.build_url(path, &[])?;
        let payload = serde_json::to_vec(body)
            .map_err(|_| FachuanError::Decoding("请求体编码失败".into()))?;
        let store = self.client.token_store();
        let mut access = store.access_token().await;
        for attempt in 0..2 {
            let mut request = self
                .client
                .http()
                .request(reqwest::Method::PUT, url.clone())
                .header(reqwest::header::ACCEPT, "application/json")
                .header(reqwest::header::CONTENT_TYPE, "application/json")
                .body(payload.clone());
            if let Some(token) = access.as_deref().filter(|token| !token.is_empty()) {
                request = request.bearer_auth(token);
            }
            let response = request
                .send()
                .await
                .map_err(|e| FachuanError::Network(e.to_string()))?;
            let status = response.status();
            if status.as_u16() == 401 {
                if attempt == 0 {
                    let refreshed = store.refresh_tokens().await?;
                    access = Some(refreshed.access.clone());
                    continue;
                }
                return Err(FachuanError::Unauthorized);
            }
            let bytes = response
                .bytes()
                .await
                .map_err(|e| FachuanError::Network(e.to_string()))?;
            if !status.is_success() {
                return Err(FachuanError::Http {
                    status: status.as_u16(),
                    body: crate::error::truncate_utf8_bytes(&bytes, 2000),
                });
            }
            return serde_json::from_slice::<T>(&bytes)
                .map_err(|_| FachuanError::Decoding("响应解析失败".into()));
        }
        Err(FachuanError::Unauthorized)
    }

    // MARK: - 技能新建 / 删除

    /// `POST /api/v1/agent/skills`：回执是完整的 `SkillOut`。
    pub async fn create_skill(
        &self,
        payload: &SkillCreateRequest,
    ) -> Result<SkillOut, FachuanError> {
        self.client.post("agent/skills", payload).await
    }

    /// `DELETE /api/v1/agent/skills/{key}`；`key` 形如 `builtin:web-research` / `skill:<uuid>`。
    pub async fn delete_skill(&self, key: &str) -> Result<(), FachuanError> {
        let _: Value = self
            .client
            .delete(&format!("agent/skills/{key}"))
            .await?;
        Ok(())
    }

    // MARK: - 端侧白名单工具回执

    /// `POST /api/v1/agent/device-tool-results/{call_id}`。
    /// `call_id` 先按后端 `_CALL_ID_RE` 复检，不合法的 id 根本不上路（防路径注入）。
    pub async fn submit_device_tool_result(
        &self,
        result: &LocalDeviceToolResult,
    ) -> Result<DeviceToolResultReceipt, FachuanError> {
        if !DeviceToolCallId::is_valid(&result.call_id) {
            return Err(FachuanError::Network("本地工具 call_id 不合法".into()));
        }
        self.client
            .post(
                &format!("agent/device-tool-results/{}", result.call_id),
                result,
            )
            .await
    }
}

impl CopilotAPI for LiveCopilotAPI {
    fn list_sessions<'a>(
        &'a self,
        limit: i32,
        origin: Option<&'a str>,
        case_id: Option<i64>,
        contract_id: Option<i64>,
    ) -> BoxFuture<'a, Result<Vec<AgentSession>, FachuanError>> {
        Box::pin(async move {
            LiveCopilotAPI::list_sessions(self, limit, origin, case_id, contract_id).await
        })
    }

    fn create_session<'a>(
        &'a self,
        title: &'a str,
        agent_kind: Option<&'a str>,
        scope: &'a SessionScope,
    ) -> BoxFuture<'a, Result<AgentSession, FachuanError>> {
        Box::pin(async move {
            LiveCopilotAPI::create_session(self, title, agent_kind, scope).await
        })
    }

    fn rename_session<'a>(
        &'a self,
        session_id: &'a str,
        title: &'a str,
    ) -> BoxFuture<'a, Result<AgentSession, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::rename_session(self, session_id, title).await })
    }

    fn delete_session<'a>(
        &'a self,
        session_id: &'a str,
    ) -> BoxFuture<'a, Result<i64, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::delete_session(self, session_id).await })
    }

    fn fetch_history<'a>(
        &'a self,
        session_id: &'a str,
        limit: i32,
        before_id: Option<i64>,
    ) -> BoxFuture<'a, Result<Vec<AgentHistoryMessage>, FachuanError>> {
        Box::pin(async move {
            LiveCopilotAPI::fetch_history(self, session_id, limit, before_id).await
        })
    }

    fn fetch_backends(&self) -> BoxFuture<'_, Result<Vec<BackendOption>, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::fetch_backends(self).await })
    }

    fn session_stats<'a>(
        &'a self,
        session_id: &'a str,
    ) -> BoxFuture<'a, Result<SessionStats, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::session_stats(self, session_id).await })
    }

    fn compact<'a>(
        &'a self,
        session_id: &'a str,
    ) -> BoxFuture<'a, Result<CompactReceipt, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::compact(self, session_id).await })
    }

    fn fetch_scope_options(&self) -> BoxFuture<'_, Result<Vec<ScopeOption>, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::fetch_scope_options(self).await })
    }

    fn send_message<'a>(
        &'a self,
        session_id: &'a str,
        message: &'a str,
        agents: &'a [AgentSpec],
        idempotency_key: &'a str,
    ) -> BoxFuture<'a, Result<BoxStream<'static, Result<SSEFrame, FachuanError>>, FachuanError>>
    {
        Box::pin(async move {
            LiveCopilotAPI::send_message(self, session_id, message, agents, idempotency_key).await
        })
    }

    fn abort<'a>(
        &'a self,
        session_id: &'a str,
    ) -> BoxFuture<'a, Result<AbortReceipt, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::abort(self, session_id).await })
    }

    fn decide_approval<'a>(
        &'a self,
        approval_id: &'a str,
        approved: bool,
        reason: &'a str,
    ) -> BoxFuture<'a, Result<ApprovalDecideResult, FachuanError>> {
        Box::pin(async move {
            LiveCopilotAPI::decide_approval(self, approval_id, approved, reason).await
        })
    }

    fn pending_approvals(&self) -> BoxFuture<'_, Result<Vec<PendingApproval>, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::pending_approvals(self).await })
    }

    fn answer_question<'a>(
        &'a self,
        question_id: &'a str,
        answers: &'a [QuestionAnswerItem],
        skipped: bool,
    ) -> BoxFuture<'a, Result<QuestionAnswerReceipt, FachuanError>> {
        Box::pin(async move {
            LiveCopilotAPI::answer_question(self, question_id, answers, skipped).await
        })
    }

    fn pending_questions(&self) -> BoxFuture<'_, Result<Vec<PendingQuestion>, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::pending_questions(self).await })
    }

    fn rate_message<'a>(
        &'a self,
        message_id: i64,
        rating: &'a str,
    ) -> BoxFuture<'a, Result<Value, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::rate_message(self, message_id, rating).await })
    }

    fn upload_attachment<'a>(
        &'a self,
        session_id: &'a str,
        filename: &'a str,
        mime: &'a str,
        data: Vec<u8>,
    ) -> BoxFuture<'a, Result<AttachmentReceipt, FachuanError>> {
        Box::pin(async move {
            LiveCopilotAPI::upload_attachment(self, session_id, filename, mime, data).await
        })
    }

    fn steer<'a>(
        &'a self,
        session_id: &'a str,
        message: &'a str,
    ) -> BoxFuture<'a, Result<SteerReceipt, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::steer(self, session_id, message).await })
    }

    fn follow_up<'a>(
        &'a self,
        session_id: &'a str,
        message: &'a str,
    ) -> BoxFuture<'a, Result<SteerReceipt, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::follow_up(self, session_id, message).await })
    }

    fn clear_queue<'a>(
        &'a self,
        session_id: &'a str,
    ) -> BoxFuture<'a, Result<ClearQueueReceipt, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::clear_queue(self, session_id).await })
    }

    fn cancel_tool<'a>(
        &'a self,
        session_id: &'a str,
        tool_call_id: &'a str,
    ) -> BoxFuture<'a, Result<ToolCancelReceipt, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::cancel_tool(self, session_id, tool_call_id).await })
    }

    fn replay_events<'a>(
        &'a self,
        session_id: &'a str,
        last_event_id: i64,
    ) -> BoxFuture<'a, Result<Vec<AgentStreamEvent>, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::replay_events(self, session_id, last_event_id).await })
    }

    fn regenerate<'a>(
        &'a self,
        session_id: &'a str,
        from_message_id: i64,
        mode: &'a RegenerateMode,
        agent: Option<&'a str>,
    ) -> BoxFuture<'a, Result<BoxStream<'static, Result<SSEFrame, FachuanError>>, FachuanError>>
    {
        Box::pin(async move {
            LiveCopilotAPI::regenerate(self, session_id, from_message_id, mode, agent).await
        })
    }

    fn fetch_background<'a>(
        &'a self,
        session_id: &'a str,
    ) -> BoxFuture<'a, Result<BackgroundOut, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::fetch_background(self, session_id).await })
    }

    fn submit_task<'a>(
        &'a self,
        message: &'a str,
        title: &'a str,
        scope: &'a SessionScope,
    ) -> BoxFuture<'a, Result<AgentTaskReceipt, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::submit_task(self, message, title, scope).await })
    }

    fn cancel_task<'a>(
        &'a self,
        session_id: &'a str,
    ) -> BoxFuture<'a, Result<TaskCancelReceipt, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::cancel_task(self, session_id).await })
    }

    fn task_status<'a>(
        &'a self,
        session_id: &'a str,
    ) -> BoxFuture<'a, Result<AgentTaskReceipt, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::task_status(self, session_id).await })
    }

    fn fetch_skills(&self) -> BoxFuture<'_, Result<Vec<SkillOut>, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::fetch_skills(self).await })
    }

    fn toggle_skill<'a>(
        &'a self,
        key: &'a str,
        enabled: bool,
    ) -> BoxFuture<'a, Result<SkillToggleReceipt, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::toggle_skill(self, key, enabled).await })
    }

    fn fetch_usage<'a>(&'a self, days: i32) -> BoxFuture<'a, Result<UsageSummary, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::fetch_usage(self, days).await })
    }

    fn fetch_folder_entries<'a>(
        &'a self,
        scope: &'a SessionScope,
        subpath: &'a str,
    ) -> BoxFuture<'a, Result<FolderEntries, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::fetch_folder_entries(self, scope, subpath).await })
    }

    fn create_folder_ref<'a>(
        &'a self,
        session_id: &'a str,
        kind: &'a str,
        owner_id: i64,
        subpath: &'a str,
    ) -> BoxFuture<'a, Result<AttachmentReceipt, FachuanError>> {
        Box::pin(async move {
            LiveCopilotAPI::create_folder_ref(self, session_id, kind, owner_id, subpath).await
        })
    }

    fn global_search<'a>(
        &'a self,
        query: &'a str,
        limit: i32,
    ) -> BoxFuture<'a, Result<GlobalSearchResult, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::global_search(self, query, limit).await })
    }

    fn submit_ui_action_result<'a>(
        &'a self,
        call_id: &'a str,
        outcome: &'a str,
        code: &'a str,
        detail: &'a str,
        observed_location: &'a str,
    ) -> BoxFuture<'a, Result<(), FachuanError>> {
        Box::pin(async move {
            LiveCopilotAPI::submit_ui_action_result(
                self,
                call_id,
                outcome,
                code,
                detail,
                observed_location,
            )
            .await
        })
    }

    fn submit_ui_snapshot<'a>(
        &'a self,
        request_id: &'a str,
        state: &'a serde_json::Map<String, Value>,
        route: &'a str,
        note: Option<&'a str>,
        available_actions: &'a [String],
        blocked_actions: &'a [String],
        private_state: &'a serde_json::Map<String, Value>,
    ) -> BoxFuture<'a, Result<(), FachuanError>> {
        Box::pin(async move {
            LiveCopilotAPI::submit_ui_snapshot(
                self,
                request_id,
                state,
                route,
                note,
                available_actions,
                blocked_actions,
                private_state,
            )
            .await
        })
    }

    fn fetch_mcp_servers(&self) -> BoxFuture<'_, Result<McpServerListOut, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::fetch_mcp_servers(self).await })
    }

    fn create_mcp_server<'a>(
        &'a self,
        payload: &'a McpServerCreateRequest,
    ) -> BoxFuture<'a, Result<ExternalMcpServerOut, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::create_mcp_server(self, payload).await })
    }

    fn update_mcp_server<'a>(
        &'a self,
        id: &'a str,
        payload: &'a McpServerUpdateRequest,
    ) -> BoxFuture<'a, Result<ExternalMcpServerOut, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::update_mcp_server(self, id, payload).await })
    }

    fn toggle_mcp_server<'a>(
        &'a self,
        id: &'a str,
        enabled: bool,
    ) -> BoxFuture<'a, Result<ExternalMcpServerOut, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::toggle_mcp_server(self, id, enabled).await })
    }

    fn probe_mcp_server<'a>(
        &'a self,
        id: &'a str,
    ) -> BoxFuture<'a, Result<McpServerProbeOut, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::probe_mcp_server(self, id).await })
    }

    fn delete_mcp_server<'a>(&'a self, id: &'a str) -> BoxFuture<'a, Result<(), FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::delete_mcp_server(self, id).await })
    }

    fn fetch_global_approval_mode(
        &self,
    ) -> BoxFuture<'_, Result<GlobalApprovalModeOut, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::fetch_global_approval_mode(self).await })
    }

    fn set_global_approval_mode<'a>(
        &'a self,
        mode: &'a GlobalApprovalMode,
    ) -> BoxFuture<'a, Result<GlobalApprovalModeOut, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::set_global_approval_mode(self, mode).await })
    }

    fn create_skill<'a>(
        &'a self,
        payload: &'a SkillCreateRequest,
    ) -> BoxFuture<'a, Result<SkillOut, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::create_skill(self, payload).await })
    }

    fn delete_skill<'a>(&'a self, key: &'a str) -> BoxFuture<'a, Result<(), FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::delete_skill(self, key).await })
    }

    fn submit_device_tool_result<'a>(
        &'a self,
        result: &'a LocalDeviceToolResult,
    ) -> BoxFuture<'a, Result<DeviceToolResultReceipt, FachuanError>> {
        Box::pin(async move { LiveCopilotAPI::submit_device_tool_result(self, result).await })
    }
}

// MARK: - Request / response DTOs

#[derive(Serialize)]
struct CreateSessionBody<'a> {
    title: &'a str,
    origin: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    case_id: Option<i64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    contract_id: Option<i64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    agent_kind: Option<&'a str>,
}

#[derive(Serialize)]
struct RenameSessionBody<'a> {
    title: &'a str,
}

#[derive(Serialize)]
struct SendMessageBody<'a> {
    message: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    agents: Option<&'a [AgentSpec]>,
    #[serde(skip_serializing_if = "Option::is_none")]
    idempotency_key: Option<&'a str>,
}

#[derive(Serialize)]
struct ApprovalDecideBody<'a> {
    approved: bool,
    reason: &'a str,
}

#[derive(Serialize)]
struct QuestionAnswerBody<'a> {
    answers: &'a [QuestionAnswerItem],
    skipped: bool,
}

#[derive(Serialize)]
struct RatingBody<'a> {
    rating: &'a str,
}

#[derive(Serialize)]
struct SteerBody<'a> {
    message: &'a str,
}

#[derive(Serialize)]
struct RegenerateBody<'a> {
    from_message_id: i64,
    mode: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    agents: Option<Vec<String>>,
}

#[derive(Serialize)]
struct SubmitTaskBody<'a> {
    message: &'a str,
    title: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    case_id: Option<i64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    contract_id: Option<i64>,
}

#[derive(Serialize)]
struct SkillToggleBody {
    enabled: bool,
}

#[derive(Serialize)]
struct FolderRefBody<'a> {
    kind: &'a str,
    owner_id: i64,
    subpath: &'a str,
}

#[derive(Serialize)]
struct UiActionResultBody<'a> {
    call_id: &'a str,
    outcome: &'a str,
    code: &'a str,
    detail: &'a str,
    observed_location: &'a str,
}

#[derive(Serialize)]
struct UiSnapshotBody<'a> {
    state: &'a serde_json::Map<String, Value>,
    route: &'a str,
    note: Option<&'a str>,
    available_actions: &'a [String],
    blocked_actions: &'a [String],
    private_state: &'a serde_json::Map<String, Value>,
}

#[derive(Deserialize, Default)]
struct DeleteSessionReceipt {
    #[serde(default, deserialize_with = "crate::models::de_i64_or_zero")]
    deleted: i64,
}

#[derive(Deserialize, Default)]
struct PendingApprovalDto {
    #[serde(default, deserialize_with = "crate::models::de_string_or_empty")]
    approval_id: String,
    #[serde(default)]
    session_id: Option<String>,
    #[serde(default, deserialize_with = "crate::models::de_string_or_empty")]
    tool_name: String,
    #[serde(default)]
    tool_args: Option<Value>,
    #[serde(default)]
    risk_level: Option<String>,
    #[serde(default)]
    created_at: Option<String>,
    #[serde(default, deserialize_with = "crate::models::de_bool_or_false")]
    waiter_dead: bool,
}

#[derive(Deserialize, Default)]
struct PendingQuestionDto {
    #[serde(default, deserialize_with = "crate::models::de_string_or_empty")]
    question_id: String,
    #[serde(default)]
    session_id: Option<String>,
    #[serde(default, deserialize_with = "crate::models::de_vec_or_empty")]
    questions: Vec<crate::models::QuestionSpec>,
    #[serde(default)]
    created_at: Option<String>,
}

#[derive(Deserialize, Default)]
struct ContractListPage {
    #[serde(default, deserialize_with = "crate::models::de_vec_or_empty")]
    items: Vec<ContractItem>,
}

#[derive(Deserialize, Default)]
struct ContractItem {
    #[serde(default)]
    id: Option<i64>,
    #[serde(default, deserialize_with = "crate::models::de_string_or_empty")]
    name: String,
    #[serde(default)]
    status: Option<String>,
}

#[derive(Deserialize, Default)]
struct CaseSlim {
    #[serde(default)]
    id: Option<i64>,
    #[serde(default, deserialize_with = "crate::models::de_string_or_empty")]
    name: String,
    #[serde(default)]
    status: Option<String>,
    #[serde(default)]
    contract_id: Option<i64>,
}

async fn send_sse_request(
    http: reqwest::Client,
    url: Url,
    body: Vec<u8>,
    access: Option<&str>,
) -> Result<reqwest::Response, FachuanError> {
    let mut request = http
        .post(url)
        .header(reqwest::header::ACCEPT, "text/event-stream")
        .header(reqwest::header::CONTENT_TYPE, "application/json")
        .body(body);
    if let Some(token) = access.filter(|token| !token.is_empty()) {
        request = request.bearer_auth(token);
    }
    request
        .send()
        .await
        .map_err(|e| FachuanError::Network(e.to_string()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::auth::KeyringStore;
    use crate::models::TokenPair;
    use crate::models::QuestionOption;
    use crate::test_util::{fake_jwt, MockResponse, MockServer};
    use futures_util::StreamExt;
    use serde_json::json;
    use std::sync::atomic::{AtomicUsize, Ordering};

    fn future_jwt() -> String {
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_secs() as i64)
            .unwrap_or(0);
        fake_jwt(now + 3600)
    }

    async fn api_with_token(server: &MockServer, access: &str) -> (LiveCopilotAPI, Arc<AuthManager>) {
        let auth = AuthManager::with_store(
            &server.base_url,
            Arc::new(KeyringStore::memory_only(&server.base_url)),
        );
        auth.save_tokens(TokenPair {
            access: access.to_string(),
            refresh: "refresh-1".to_string(),
        })
        .await;
        (LiveCopilotAPI::new(&server.base_url, auth.clone()), auth)
    }

    #[tokio::test]
    async fn sessions_crud_requests_and_query_params() {
        let server = MockServer::start(|req| match (req.method.as_str(), req.path.as_str()) {
            ("GET", path) if path.contains("/agent/sessions?") => {
                assert!(path.contains("limit=200"));
                assert!(path.contains("origin=case"));
                assert!(path.contains("case_id=101"));
                MockResponse::json(
                    200,
                    json!([{"session_id":"s-1","title":"虚构会话","origin":"case","case_id":101}]).to_string(),
                )
            }
            ("POST", path) if path.ends_with("/agent/sessions") => {
                let body: Value = serde_json::from_slice(&req.body).unwrap();
                assert_eq!(body["title"], "虚构新会话");
                assert_eq!(body["origin"], "case");
                assert_eq!(body["case_id"], 101);
                assert!(body.get("contract_id").is_none());
                assert!(body.get("agent_kind").is_none());
                MockResponse::json(
                    200,
                    json!({"session_id":"s-new","title":"虚构新会话","origin":"case","case_id":101}).to_string(),
                )
            }
            ("PATCH", path) if path.ends_with("/agent/sessions/s-new") => {
                let body: Value = serde_json::from_slice(&req.body).unwrap();
                assert_eq!(body["title"], "改名");
                MockResponse::json(200, json!({"session_id":"s-new","title":"改名"}).to_string())
            }
            ("DELETE", path) if path.ends_with("/agent/sessions/s-new") => {
                MockResponse::json(200, r#"{"deleted":1}"#)
            }
            _ => MockResponse::json(404, "{}"),
        });
        let access = future_jwt();
        let (api, _auth) = api_with_token(&server, &access).await;

        let sessions = api
            .list_sessions(200, Some("case"), Some(101), None)
            .await
            .expect("list");
        assert_eq!(sessions.len(), 1);
        assert_eq!(sessions[0].session_id, "s-1");
        assert_eq!(sessions[0].case_id, Some(101));

        let scope = SessionScope {
            kind: ScopeKind::Case,
            ref_id: Some(101),
            title: String::new(),
        };
        let created = api
            .create_session("虚构新会话", None, &scope)
            .await
            .expect("create");
        assert_eq!(created.session_id, "s-new");

        let renamed = api.rename_session("s-new", "改名").await.expect("rename");
        assert_eq!(renamed.title, "改名");

        let deleted = api.delete_session("s-new").await.expect("delete");
        assert_eq!(deleted, 1);

        // Every request carried the Bearer token.
        let requests = server.requests.lock().unwrap();
        assert!(requests
            .iter()
            .all(|request| request.header("authorization") == Some(format!("Bearer {access}").as_str())));
    }

    #[tokio::test]
    async fn chat_session_body_omits_scope_ids() {
        let server = MockServer::start(|req| {
            if req.method == "POST" && req.path.ends_with("/agent/sessions") {
                let body: Value = serde_json::from_slice(&req.body).unwrap();
                assert_eq!(body["origin"], "chat");
                assert!(body.get("case_id").is_none());
                assert!(body.get("contract_id").is_none());
                assert_eq!(body["agent_kind"], "pi");
                MockResponse::json(200, r#"{"session_id":"s-chat"}"#)
            } else {
                MockResponse::json(404, "{}")
            }
        });
        let (api, _auth) = api_with_token(&server, &future_jwt()).await;
        let session = api
            .create_session("", Some("pi"), &SessionScope::chat())
            .await
            .expect("create");
        assert_eq!(session.session_id, "s-chat");
    }

    #[tokio::test]
    async fn fetch_history_and_backends_and_stats_and_compact() {
        let server = MockServer::start(|req| match (req.method.as_str(), req.path.as_str()) {
            ("GET", path) if path.contains("/agent/sessions/s-1/messages?") => {
                assert!(path.contains("limit=200"));
                assert!(path.contains("before_id=50"));
                MockResponse::json(
                    200,
                    json!([{"message_id":1,"role":"user","content":"虚构提问"}]).to_string(),
                )
            }
            ("GET", path) if path.ends_with("/agent/backends") => MockResponse::json(
                200,
                json!([{"kind":"pi","label":"Pi","description":"","available":true,"reason":"","models":["demo"],"thinking_levels":["off","high"]}]).to_string(),
            ),
            ("GET", path) if path.ends_with("/agent/sessions/s-1/stats") => MockResponse::json(
                200,
                json!({"output_tokens":10,"input_tokens":20,"cache_read_tokens":3,"cache_write_tokens":4,"context_used_tokens":100,"context_total_tokens":1000}).to_string(),
            ),
            ("POST", path) if path.ends_with("/agent/sessions/s-1/compact") => {
                assert!(req.body.is_empty());
                MockResponse::json(200, r#"{"compacted":true,"context_used_tokens":40,"context_total_tokens":1000}"#)
            }
            _ => MockResponse::json(404, "{}"),
        });
        let (api, _auth) = api_with_token(&server, &future_jwt()).await;

        let history = api.fetch_history("s-1", 200, Some(50)).await.expect("history");
        assert_eq!(history.len(), 1);
        assert_eq!(history[0].content, "虚构提问");

        let backends = api.fetch_backends().await.expect("backends");
        assert_eq!(backends[0].kind, "pi");
        assert!(backends[0].available);
        assert_eq!(backends[0].models, vec!["demo"]);
        assert_eq!(backends[0].thinking_levels, vec!["off", "high"]);

        let stats = api.session_stats("s-1").await.expect("stats");
        assert_eq!(stats.output_tokens, 10);
        assert_eq!(stats.context_used_tokens, Some(100));

        let compact = api.compact("s-1").await.expect("compact");
        assert!(compact.compacted);
        assert_eq!(compact.context_used_tokens, Some(40));
    }

    #[tokio::test]
    async fn scope_options_survive_one_failing_endpoint() {
        let server = MockServer::start(|req| match req.path.as_str() {
            path if path.contains("/contracts/contracts?") => {
                assert!(path.contains("page_size=200"));
                assert!(path.contains("slim=true"));
                assert!(path.contains("include_facets=false"));
                MockResponse::json(500, "upstream failure")
            }
            path if path.contains("/cases/cases?") => {
                assert!(path.contains("slim=true"));
                assert!(path.contains("limit=200"));
                MockResponse::json(
                    200,
                    json!([{"id":101,"name":"虚构项目甲","status":"open","contract_id":7}]).to_string(),
                )
            }
            _ => MockResponse::json(404, "{}"),
        });
        let (api, _auth) = api_with_token(&server, &future_jwt()).await;
        let options = api.fetch_scope_options().await.expect("options");
        assert_eq!(options.len(), 1);
        assert_eq!(options[0].id, "case:101");
        assert_eq!(options[0].kind, "case");
        assert_eq!(options[0].name, "虚构项目甲");
        assert_eq!(options[0].contract_id, Some(7));
        assert_eq!(options[0].status.as_deref(), Some("open"));
    }

    #[tokio::test]
    async fn scope_options_include_contracts_when_cases_fail() {
        let server = MockServer::start(|req| match req.path.as_str() {
            path if path.contains("/contracts/contracts?") => MockResponse::json(
                200,
                json!({"items":[{"id":7,"name":"虚构合同乙","status":"active"}]}).to_string(),
            ),
            path if path.contains("/cases/cases?") => MockResponse::json(500, "boom"),
            _ => MockResponse::json(404, "{}"),
        });
        let (api, _auth) = api_with_token(&server, &future_jwt()).await;
        let options = api.fetch_scope_options().await.expect("options");
        assert_eq!(options.len(), 1);
        assert_eq!(options[0].id, "contract:7");
        assert_eq!(options[0].kind, "contract");
        assert_eq!(options[0].contract_id, Some(7));
    }

    #[tokio::test]
    async fn pending_approvals_and_questions_map_tolerant_dtos() {
        let server = MockServer::start(|req| match req.path.as_str() {
            path if path.ends_with("/agent/approvals/pending") => MockResponse::json(
                200,
                json!([{
                    "approval_id": "ap-1",
                    "session_id": "s-1",
                    "tool_name": "bash",
                    "tool_args": {"cmd": "ls"},
                    "risk_level": "medium",
                    "created_at": "2026-01-01T00:00:00Z",
                    "waiter_dead": true
                }]).to_string(),
            ),
            path if path.ends_with("/agent/questions/pending") => MockResponse::json(
                200,
                json!([{
                    "question_id": "q-1",
                    "session_id": "s-1",
                    "questions": [{
                        "id": "q-1-a",
                        "question": "选择虚构方案？",
                        "options": [{"label": "甲"}]
                    }],
                    "created_at": "2026-01-01T00:00:00Z"
                }]).to_string(),
            ),
            _ => MockResponse::json(404, "{}"),
        });
        let (api, _auth) = api_with_token(&server, &future_jwt()).await;

        let approvals = api.pending_approvals().await.expect("approvals");
        assert_eq!(approvals.len(), 1);
        assert_eq!(approvals[0].approval_id, "ap-1");
        assert_eq!(approvals[0].session_id.as_deref(), Some("s-1"));
        assert_eq!(approvals[0].tool_name, "bash");
        assert_eq!(approvals[0].tool_args, json!({"cmd": "ls"}));
        assert_eq!(approvals[0].risk_level.as_deref(), Some("medium"));
        assert!(approvals[0].waiter_dead);
        assert_eq!(approvals[0].message, "");
        assert!(!approvals[0].needs_second_confirmation);

        let questions = api.pending_questions().await.expect("questions");
        assert_eq!(questions.len(), 1);
        assert_eq!(questions[0].question_id, "q-1");
        assert_eq!(questions[0].session_id, "s-1");
        assert_eq!(questions[0].questions.len(), 1);
        assert_eq!(
            questions[0].questions[0].options,
            vec![QuestionOption {
                label: "甲".to_string(),
                description: None
            }]
        );
        assert!(!questions[0].questions[0].allow_freeform);
    }

    #[tokio::test]
    async fn control_endpoints_post_expected_bodies() {
        let server = MockServer::start(|req| match (req.method.as_str(), req.path.as_str()) {
            ("POST", path) if path.ends_with("/agent/sessions/s-1/abort") => {
                MockResponse::json(200, r#"{"success":true,"disposition":"aborted"}"#)
            }
            ("POST", path) if path.ends_with("/agent/approval/ap-1/decide") => {
                let body: Value = serde_json::from_slice(&req.body).unwrap();
                assert_eq!(body["approved"], true);
                assert_eq!(body["reason"], "同意虚构操作");
                MockResponse::json(200, r#"{"success":true,"approved":true}"#)
            }
            ("POST", path) if path.ends_with("/agent/question/q-1/answer") => {
                let body: Value = serde_json::from_slice(&req.body).unwrap();
                assert_eq!(body["skipped"], false);
                assert_eq!(body["answers"][0]["id"], "q-1-a");
                assert_eq!(body["answers"][0]["selections"], json!(["甲"]));
                MockResponse::json(200, r#"{"success":true,"accepted":true}"#)
            }
            ("POST", path) if path.ends_with("/agent/messages/55/rating") => {
                let body: Value = serde_json::from_slice(&req.body).unwrap();
                assert_eq!(body["rating"], "up");
                MockResponse::json(200, r#"{"message_id":55,"rating":"up"}"#)
            }
            _ => MockResponse::json(404, "{}"),
        });
        let (api, _auth) = api_with_token(&server, &future_jwt()).await;

        let abort = api.abort("s-1").await.expect("abort");
        assert!(abort.success);
        assert_eq!(abort.disposition, "aborted");

        let decided = api
            .decide_approval("ap-1", true, "同意虚构操作")
            .await
            .expect("decide");
        assert!(decided.success);
        assert!(decided.approved);

        let mut answer = QuestionAnswerItem::new("q-1-a");
        answer.selections.push("甲".to_string());
        let receipt = api
            .answer_question("q-1", &[answer], false)
            .await
            .expect("answer");
        assert!(receipt.success);
        assert_eq!(receipt.accepted, Some(true));

        let rating = api.rate_message(55, "up").await.expect("rating");
        assert_eq!(rating["rating"], "up");
    }

    #[tokio::test]
    async fn upload_attachment_and_fetch_background() {
        let server = MockServer::start(|req| match (req.method.as_str(), req.path.as_str()) {
            ("POST", path) if path.ends_with("/agent/sessions/s-1/attachments") => {
                let body = String::from_utf8_lossy(&req.body);
                assert!(body.contains("filename=\"虚构.txt\""));
                assert!(body.contains("虚构内容"));
                MockResponse::json(
                    200,
                    r#"{"attachment_id":"att-1","filename":"虚构.txt","size":12,"mime":"text/plain"}"#,
                )
            }
            ("GET", path) if path.ends_with("/agent/sessions/s-1/background") => {
                MockResponse::json(200, r#"{"session_id":"s-1","items":[],"running":0}"#)
            }
            _ => MockResponse::json(404, "{}"),
        });
        let (api, _auth) = api_with_token(&server, &future_jwt()).await;
        let receipt = api
            .upload_attachment(
                "s-1",
                "虚构.txt",
                "text/plain",
                "虚构内容".as_bytes().to_vec(),
            )
            .await
            .expect("upload");
        assert_eq!(receipt.attachment_id, "att-1");
        let background = api.fetch_background("s-1").await.expect("background");
        assert_eq!(background.session_id, "s-1");
        assert_eq!(background.running, 0);
        assert!(background.items.is_empty());
    }

    #[tokio::test]
    async fn send_message_streams_frames_and_replays_once_after_401() {
        let old_access = future_jwt();
        let new_access = future_jwt();
        let message_attempts = Arc::new(AtomicUsize::new(0));
        let attempts_for_server = message_attempts.clone();
        let old_for_server = old_access.clone();
        let new_for_server = new_access.clone();
        let server = MockServer::start(move |req| match (req.method.as_str(), req.path.as_str()) {
            ("POST", path) if path.ends_with("/agent/sessions/s-1/messages") => {
                attempts_for_server.fetch_add(1, Ordering::SeqCst);
                if req.header("authorization") == Some(format!("Bearer {}", old_for_server).as_str()) {
                    return MockResponse::json(401, r#"{"detail":"expired"}"#);
                }
                assert_eq!(
                    req.header("authorization"),
                    Some(format!("Bearer {}", new_for_server).as_str())
                );
                let body: Value = serde_json::from_slice(&req.body).unwrap();
                assert_eq!(body["message"], "虚构提问");
                assert_eq!(body["idempotency_key"], "key-1");
                assert_eq!(body["agents"][0]["kind"], "pi");
                assert_eq!(body["agents"][0]["thinking_level"], "high");
                assert_eq!(req.header("accept"), Some("text/event-stream"));
                MockResponse::sse(
                    "id: 1\ndata: {\"type\":\"delta\",\"content\":\"你\"}\n\nid: 2\ndata: {\"type\":\"done\",\"message_id\":5,\"finish_reason\":\"ok\"}\n\n",
                )
            }
            ("POST", path) if path.ends_with("/token/refresh") => {
                let body: Value = serde_json::from_slice(&req.body).unwrap();
                assert_eq!(body["refresh"], "refresh-1");
                MockResponse::json(
                    200,
                    json!({"access": new_for_server, "refresh": "refresh-2"}).to_string(),
                )
            }
            _ => MockResponse::json(404, "{}"),
        });
        let (api, auth) = api_with_token(&server, &old_access).await;
        let agents = vec![AgentSpec {
            kind: "pi".to_string(),
            model: None,
            thinking_level: Some("high".to_string()),
        }];
        let mut stream = api
            .send_message("s-1", "虚构提问", &agents, "key-1")
            .await
            .expect("stream starts");
        let mut frames = Vec::new();
        while let Some(item) = stream.next().await {
            frames.push(item.expect("frame ok"));
        }
        assert_eq!(frames.len(), 2);
        assert_eq!(frames[0].id, Some(1));
        assert_eq!(frames[0].event.event_type, "delta");
        assert_eq!(frames[0].event.content.as_deref(), Some("你"));
        assert_eq!(frames[1].id, Some(2));
        assert_eq!(frames[1].event.event_type, "done");
        assert_eq!(frames[1].event.message_id, Some(5));
        assert_eq!(message_attempts.load(Ordering::SeqCst), 2);
        assert_eq!(auth.current_tokens().await.unwrap().refresh, "refresh-2");
    }

    #[tokio::test]
    async fn sse_non_2xx_without_retry_opportunity_is_http_error() {
        // A 403 must be surfaced as Http without attempting a refresh.
        let server = MockServer::start(|req| match req.path.as_str() {
            path if path.ends_with("/agent/sessions/s-1/messages") => {
                MockResponse::json(403, format!("forbidden-{}", "x".repeat(3000)))
            }
            _ => MockResponse::json(404, "{}"),
        });
        let (api, _auth) = api_with_token(&server, &future_jwt()).await;
        let err = match api.send_message("s-1", "hi", &[], "key-2").await {
            Ok(_) => panic!("expected Http error"),
            Err(error) => error,
        };
        match err {
            FachuanError::Http { status, body } => {
                assert_eq!(status, 403);
                assert!(body.len() <= 2000);
            }
            other => panic!("expected Http error, got {other:?}"),
        }
        assert_eq!(server.request_count(), 1);
    }
    #[tokio::test]
    async fn concurrent_401s_share_one_refresh_and_all_replay() {
        let old_access = future_jwt();
        let new_access = future_jwt();
        let refresh_calls = Arc::new(AtomicUsize::new(0));
        let refresh_for_server = refresh_calls.clone();
        let new_for_server = new_access.clone();
        let server = MockServer::start(move |req| match (req.method.as_str(), req.path.as_str()) {
            ("GET", path) if path.starts_with("/api/v1/agent/sessions") => {
                if req.header("authorization") == Some(format!("Bearer {}", new_for_server).as_str()) {
                    MockResponse::json(200, "[]")
                } else {
                    MockResponse::json(401, r#"{"detail":"expired"}"#)
                }
            }
            ("POST", path) if path.ends_with("/token/refresh") => {
                refresh_for_server.fetch_add(1, Ordering::SeqCst);
                std::thread::sleep(std::time::Duration::from_millis(80));
                let body: Value = serde_json::from_slice(&req.body).unwrap();
                assert_eq!(body["refresh"], "refresh-1");
                MockResponse::json(
                    200,
                    json!({"access": new_for_server, "refresh": "refresh-2"}).to_string(),
                )
            }
            _ => MockResponse::json(404, "{}"),
        });
        let (api, auth) = api_with_token(&server, &old_access).await;
        let mut handles = Vec::new();
        for _ in 0..5 {
            let api = api.clone();
            handles.push(tokio::spawn(async move {
                api.list_sessions(200, None, None, None).await
            }));
        }
        for handle in handles {
            let rows = handle.await.unwrap().expect("replayed after refresh");
            assert!(rows.is_empty());
        }
        assert_eq!(refresh_calls.load(Ordering::SeqCst), 1);
        assert_eq!(auth.current_tokens().await.unwrap().refresh, "refresh-2");
    }

    #[tokio::test]
    async fn sse_second_401_is_unauthorized() {
        let old_access = future_jwt();
        let new_access = future_jwt();
        let new_for_server = new_access.clone();
        let server = MockServer::start(move |req| match (req.method.as_str(), req.path.as_str()) {
            ("POST", path) if path.ends_with("/agent/sessions/s-1/messages") => {
                MockResponse::json(401, r#"{"detail":"expired"}"#)
            }
            ("POST", path) if path.ends_with("/token/refresh") => MockResponse::json(
                200,
                json!({"access": new_for_server, "refresh": "refresh-2"}).to_string(),
            ),
            _ => MockResponse::json(404, "{}"),
        });
        let (api, _auth) = api_with_token(&server, &old_access).await;
        let result = api.send_message("s-1", "虚构提问", &[], "key-x").await;
        match result {
            Ok(_) => panic!("expected Unauthorized"),
            Err(error) => assert_eq!(error, FachuanError::Unauthorized),
        }
    }

    /// MCP 服务管理：列表 / 新建 / 更新 / 开关 / 拨测 / 删除的路径、方法与载荷逐个对后端。
    #[tokio::test]
    async fn mcp_server_management_hits_documented_paths_and_bodies() {
        let server = MockServer::start(|req| match (req.method.as_str(), req.path.as_str()) {
            ("GET", "/api/v1/agent/mcp-servers") => MockResponse::json(
                200,
                json!({
                    "builtin_servers": [{"id": "b1", "name": "builtin_docs", "title": "内置文档", "direct_tool_count": 3}],
                    "external_servers": [{"id": "s1", "name": "fictional", "title": "虚构服务", "url": "https://example.invalid/mcp", "approval_mode": "confirm_all", "tool_count": 2}],
                    "can_manage_firm": true
                })
                .to_string(),
            ),
            ("POST", "/api/v1/agent/mcp-servers") => {
                let body: Value = serde_json::from_slice(&req.body).expect("create body");
                assert_eq!(body["scope"], "lawyer");
                assert_eq!(body["title"], "虚构新服务");
                assert_eq!(body["url"], "https://example.invalid/mcp");
                assert_eq!(body["transport"], "streamable_http");
                MockResponse::json(
                    200,
                    json!({"id": "s2", "name": "fictional2", "title": "虚构新服务", "url": "https://example.invalid/mcp"}).to_string(),
                )
            }
            ("PATCH", "/api/v1/agent/mcp-servers/s1") => {
                let body: Value = serde_json::from_slice(&req.body).expect("patch body");
                assert_eq!(body, json!({"title": "改过的标题", "clear_secret": true}));
                MockResponse::json(200, json!({"id": "s1", "title": "改过的标题"}).to_string())
            }
            ("POST", "/api/v1/agent/mcp-servers/s1/toggle") => {
                let body: Value = serde_json::from_slice(&req.body).expect("toggle body");
                assert_eq!(body, json!({"enabled": false}));
                MockResponse::json(200, json!({"id": "s1", "enabled": false, "server_enabled": true}).to_string())
            }
            ("POST", "/api/v1/agent/mcp-servers/s1/probe") => {
                assert!(req.body.is_empty());
                MockResponse::json(
                    200,
                    json!({"ok": true, "tool_count": 5, "error": "", "server": {"id": "s1", "tool_count": 5}}).to_string(),
                )
            }
            ("DELETE", "/api/v1/agent/mcp-servers/s1") => MockResponse::json(200, r#"{"deleted": true}"#),
            _ => MockResponse::json(404, "{}"),
        });
        let (api, _auth) = api_with_token(&server, &future_jwt()).await;

        let list = api.fetch_mcp_servers().await.expect("list");
        assert_eq!(list.builtin_servers.len(), 1);
        assert_eq!(list.builtin_servers[0].direct_tool_count, 3);
        assert_eq!(list.external_servers.len(), 1);
        assert_eq!(
            list.external_servers[0].resolved_approval_mode(),
            crate::mcp::McpApprovalMode::ConfirmAll
        );
        assert!(list.can_manage_firm);

        let created = api
            .create_mcp_server(&McpServerCreateRequest::new(
                "虚构新服务",
                "https://example.invalid/mcp",
            ))
            .await
            .expect("create");
        assert_eq!(created.id, "s2");

        let updated = api
            .update_mcp_server(
                "s1",
                &McpServerUpdateRequest {
                    title: Some("改过的标题".into()),
                    clear_secret: Some(true),
                    ..Default::default()
                },
            )
            .await
            .expect("update");
        assert_eq!(updated.title, "改过的标题");

        let toggled = api.toggle_mcp_server("s1", false).await.expect("toggle");
        assert!(!toggled.enabled);

        let probe = api.probe_mcp_server("s1").await.expect("probe");
        assert!(probe.ok);
        assert_eq!(probe.tool_count, 5);
        assert_eq!(probe.server.id, "s1");

        api.delete_mcp_server("s1").await.expect("delete");
    }

    /// 全局审批模式读 GET、写 PUT（后端只有 PUT，发 PATCH 会 405）。
    #[tokio::test]
    async fn global_approval_mode_reads_get_and_writes_put() {
        let server = MockServer::start(|req| match (req.method.as_str(), req.path.as_str()) {
            ("GET", "/api/v1/agent/approval/mode") => MockResponse::json(
                200,
                r#"{"mode":"ask","critical_protected":true}"#,
            ),
            ("PUT", "/api/v1/agent/approval/mode") => {
                let body: Value = serde_json::from_slice(&req.body).expect("put body");
                assert_eq!(body, json!({"mode": "allow_all"}));
                MockResponse::json(
                    200,
                    r#"{"mode":"allow_all","critical_protected":true}"#,
                )
            }
            _ => MockResponse::json(404, "{}"),
        });
        let (api, _auth) = api_with_token(&server, &future_jwt()).await;

        let current = api.fetch_global_approval_mode().await.expect("mode");
        assert_eq!(current.resolved_mode(), GlobalApprovalMode::Ask);
        assert!(current.critical_protected);

        let saved = api
            .set_global_approval_mode(&GlobalApprovalMode::AllowAll)
            .await
            .expect("set mode");
        assert_eq!(saved.mode, "allow_all");
        assert_eq!(saved.resolved_mode(), GlobalApprovalMode::AllowAll);
    }

    /// 技能新建 / 删除与本地工具回执：路径、方法与体都要对上；非法 call_id 不上路。
    #[tokio::test]
    async fn skill_create_delete_and_device_tool_result_paths() {
        let server = MockServer::start(|req| match (req.method.as_str(), req.path.as_str()) {
            ("POST", "/api/v1/agent/skills") => {
                let body: Value = serde_json::from_slice(&req.body).expect("skill body");
                assert_eq!(body["title"], "虚构技能");
                assert_eq!(body["scope"], "lawyer");
                MockResponse::json(
                    200,
                    json!({"key": "skill:new-1", "name": "fictional", "title": "虚构技能", "scope": "lawyer", "editable": true}).to_string(),
                )
            }
            ("DELETE", "/api/v1/agent/skills/skill:new-1") => {
                MockResponse::json(200, r#"{"deleted": true}"#)
            }
            ("POST", "/api/v1/agent/device-tool-results/call-1") => {
                let body: Value = serde_json::from_slice(&req.body).expect("tool body");
                assert_eq!(body["tool_name"], "local_folder_list_and_grep");
                assert_eq!(body["status"], "ok");
                assert_eq!(body["call_id"], "call-1");
                assert_eq!(body["duration_ms"], 12);
                MockResponse::json(
                    200,
                    r#"{"accepted": true, "success": true, "note": ""}"#,
                )
            }
            _ => MockResponse::json(404, "{}"),
        });
        let (api, _auth) = api_with_token(&server, &future_jwt()).await;

        let created = api
            .create_skill(&SkillCreateRequest::new("虚构技能", "说明", "正文"))
            .await
            .expect("create skill");
        assert_eq!(created.key, "skill:new-1");
        api.delete_skill("skill:new-1").await.expect("delete skill");

        let result = LocalDeviceToolResult::new(
            "call-1",
            "local_folder_list_and_grep",
            crate::device_tool::LocalDeviceToolResultStatus::Ok,
            "参考/notes.md\t10 字节",
            12,
        );
        let receipt = api
            .submit_device_tool_result(&result)
            .await
            .expect("device tool receipt");
        assert!(receipt.accepted);
        assert!(receipt.success);

        let bad = LocalDeviceToolResult::new(
            "call/1",
            "local_folder_list_and_grep",
            crate::device_tool::LocalDeviceToolResultStatus::Ok,
            "",
            0,
        );
        assert!(api.submit_device_tool_result(&bad).await.is_err());
    }
    #[test]
    fn mcp_server_path_id_rejects_traversal_and_accepts_uuid_shapes() {
        assert_eq!(
            LiveCopilotAPI::mcp_server_path_id("3f2b8c1e-9a4d-4c7e-8b2a-1c2d3e4f5a6b").unwrap(),
            "3f2b8c1e-9a4d-4c7e-8b2a-1c2d3e4f5a6b"
        );
        assert_eq!(LiveCopilotAPI::mcp_server_path_id(" ext_demo_1 ").unwrap(), "ext_demo_1");
        for bad in ["", "   ", "../x", "a/b", "a?b=1", "a#b", "..", &"x".repeat(65)] {
            assert!(
                LiveCopilotAPI::mcp_server_path_id(bad).is_err(),
                "非法 id 应被拒绝：{bad}"
            );
        }
    }

}
