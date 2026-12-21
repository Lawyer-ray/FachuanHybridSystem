//! `CopilotAPI` trait plus the real reqwest-backed implementation.

use std::sync::Arc;

use futures_util::stream::BoxStream;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use url::Url;

use crate::api::APIClient;
use crate::auth::{AuthManager, BoxFuture};
use crate::error::FachuanError;
use crate::models::{
    AbortReceipt, AgentHistoryMessage, AgentSession, AgentSpec, ApprovalDecideResult,
    AttachmentReceipt, BackendOption, CompactReceipt, PendingApproval, PendingQuestion,
    QuestionAnswerItem, QuestionAnswerReceipt, ScopeKind, ScopeOption, SessionScope, SessionStats,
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
        let url = self
            .client
            .build_url(&format!("agent/sessions/{session_id}/messages"), &[])?;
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
    pub async fn fetch_background(&self, session_id: &str) -> Result<Value, FachuanError> {
        self.client
            .get(&format!("agent/sessions/{session_id}/background"), &[])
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
        assert_eq!(background["session_id"], "s-1");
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
        let old_for_server = old_access.clone();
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

}
