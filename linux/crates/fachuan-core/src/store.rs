//! `CopilotStore`: shared reactive state for the Bot tab.
//!
//! All readers are synchronous snapshots over an internal `std::sync::RwLock`;
//! async work never holds the lock across an `.await`. UI subscribers receive
//! coarse-grained `StoreEvent` notifications and poll the getters.

use std::sync::{Arc, RwLock};
use std::time::SystemTime;

use async_channel::Sender;
use futures_util::StreamExt;
use uuid::Uuid;

use crate::live_api::CopilotAPI;
use crate::models::{
    AgentSession, AgentSpec, BackendOption, CopilotMessage, MessageRole, PendingApproval,
    PendingQuestion, QuestionAnswerItem, SessionScope, ToolState,
};
use crate::stream_accumulator::StreamAccumulator;
use crate::transcript::Transcript;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum StoreEvent {
    Sessions,
    Messages,
    Approvals,
    Questions,
    StreamStarted,
    StreamFinished,
    Error(String),
}

#[derive(Default)]
struct StoreState {
    sessions: Vec<AgentSession>,
    messages: Vec<CopilotMessage>,
    approvals: Vec<PendingApproval>,
    questions: Vec<PendingQuestion>,
    backends: Vec<BackendOption>,
    active_session_id: Option<String>,
    is_streaming: bool,
    last_error: Option<String>,
    context_used: Option<i64>,
    context_total: Option<i64>,
    selection_epoch: u64,
    stream_generation: u64,
    stream_abort: Option<tokio::task::AbortHandle>,
}

#[derive(Clone)]
pub struct CopilotStore {
    api: Arc<dyn CopilotAPI>,
    events: Sender<StoreEvent>,
    state: Arc<RwLock<StoreState>>,
}

impl CopilotStore {
    pub fn new<A: CopilotAPI + 'static>(api: A, events: Sender<StoreEvent>) -> Arc<CopilotStore> {
        Arc::new(Self {
            api: Arc::new(api),
            events,
            state: Arc::new(RwLock::new(StoreState::default())),
        })
    }

    pub fn with_arc(
        api: Arc<dyn CopilotAPI>,
        events: Sender<StoreEvent>,
    ) -> Arc<CopilotStore> {
        Arc::new(Self {
            api,
            events,
            state: Arc::new(RwLock::new(StoreState::default())),
        })
    }

    // MARK: - Sync snapshot getters

    pub fn sessions(&self) -> Vec<AgentSession> {
        self.read_state().sessions.clone()
    }

    pub fn messages(&self) -> Vec<CopilotMessage> {
        self.read_state().messages.clone()
    }

    pub fn approvals(&self) -> Vec<PendingApproval> {
        self.read_state().approvals.clone()
    }

    pub fn questions(&self) -> Vec<PendingQuestion> {
        self.read_state().questions.clone()
    }

    pub fn backends(&self) -> Vec<BackendOption> {
        self.read_state().backends.clone()
    }

    pub fn active_session_id(&self) -> Option<String> {
        self.read_state().active_session_id.clone()
    }

    pub fn is_streaming(&self) -> bool {
        self.read_state().is_streaming
    }

    pub fn last_error(&self) -> Option<String> {
        self.read_state().last_error.clone()
    }

    pub fn context(&self) -> (Option<i64>, Option<i64>) {
        let state = self.read_state();
        (state.context_used, state.context_total)
    }

    // MARK: - Sessions

    pub async fn load_sessions(&self) {
        match self.api.list_sessions(200, None, None, None).await {
            Ok(rows) => {
                self.write_state().sessions = rows;
                self.emit(StoreEvent::Sessions);
            }
            Err(error) => self.record_error(error),
        }
    }

    pub async fn select_session(&self, session_id: &str) {
        let epoch = {
            let mut state = self.write_state();
            state.selection_epoch = state.selection_epoch.wrapping_add(1);
            state.active_session_id = Some(session_id.to_string());
            state.messages.clear();
            state.approvals.clear();
            state.questions.clear();
            state.context_used = None;
            state.context_total = None;
            state.last_error = None;
            state.selection_epoch
        };
        self.emit(StoreEvent::Messages);

        match self.api.fetch_history(session_id, 200, None).await {
            Ok(rows) => {
                let messages = Transcript::history_to_messages(&rows);
                let (context_used, context_total) = messages
                    .iter()
                    .rev()
                    .find_map(|message| {
                        message
                            .context_used_tokens
                            .map(|used| (Some(used), message.context_total_tokens))
                    })
                    .unwrap_or((None, None));
                let applied = {
                    let mut state = self.write_state();
                    if state.selection_epoch != epoch {
                        false
                    } else {
                        state.messages = messages;
                        state.context_used = context_used;
                        state.context_total = context_total;
                        state.last_error = None;
                        true
                    }
                };
                if applied {
                    self.emit(StoreEvent::Messages);
                }
            }
            Err(error) => {
                let message = error.to_string();
                let current = {
                    let mut state = self.write_state();
                    if state.selection_epoch == epoch {
                        state.last_error = Some(message.clone());
                        true
                    } else {
                        false
                    }
                };
                if current {
                    self.emit(StoreEvent::Error(message));
                }
            }
        }

        let still_current = { self.read_state().selection_epoch == epoch };
        if still_current {
            self.load_pending().await;
        }
    }

    pub async fn create_session(
        &self,
        title: &str,
        agent_kind: Option<&str>,
        scope: SessionScope,
    ) -> Option<AgentSession> {
        match self.api.create_session(title, agent_kind, &scope).await {
            Ok(session) => {
                {
                    let mut state = self.write_state();
                    state
                        .sessions
                        .retain(|existing| existing.session_id != session.session_id);
                    state.sessions.insert(0, session.clone());
                }
                self.emit(StoreEvent::Sessions);
                Some(session)
            }
            Err(error) => {
                self.record_error(error);
                None
            }
        }
    }

    pub async fn rename_session(&self, session_id: &str, title: &str) {
        match self.api.rename_session(session_id, title).await {
            Ok(mut updated) => {
                if updated.session_id.is_empty() {
                    updated.session_id = session_id.to_string();
                }
                {
                    let mut state = self.write_state();
                    if let Some(existing) = state
                        .sessions
                        .iter_mut()
                        .find(|existing| existing.session_id == updated.session_id)
                    {
                        *existing = updated;
                    } else {
                        state.sessions.push(updated);
                    }
                }
                self.emit(StoreEvent::Sessions);
            }
            Err(error) => self.record_error(error),
        }
    }

    pub async fn delete_session(&self, session_id: &str) {
        match self.api.delete_session(session_id).await {
            Ok(_) => {
                let was_active = {
                    let mut state = self.write_state();
                    state
                        .sessions
                        .retain(|existing| existing.session_id != session_id);
                    let active = state.active_session_id.as_deref() == Some(session_id);
                    if active {
                        state.active_session_id = None;
                        state.messages.clear();
                        state.approvals.clear();
                        state.questions.clear();
                        state.context_used = None;
                        state.context_total = None;
                        state.is_streaming = false;
                        state.stream_generation = state.stream_generation.wrapping_add(1);
                        if let Some(handle) = state.stream_abort.take() {
                            handle.abort();
                        }
                    }
                    active
                };
                self.emit(StoreEvent::Sessions);
                if was_active {
                    self.emit(StoreEvent::Messages);
                }
            }
            Err(error) => self.record_error(error),
        }
    }

    // MARK: - Streaming

    pub async fn send(&self, text: String, agents: Vec<AgentSpec>) -> bool {
        self.send_with_idempotency_key(text, agents, None).await
    }

    /// Same as `send`, with an optional caller-provided idempotency key.
    pub async fn send_with_idempotency_key(
        &self,
        text: String,
        agents: Vec<AgentSpec>,
        idempotency_key: Option<String>,
    ) -> bool {
        let message = text.trim().to_string();
        if message.is_empty() {
            return false;
        }
        let (session_id, assistant_id, generation) = {
            let mut state = self.write_state();
            let Some(session_id) = state.active_session_id.clone() else {
                return false;
            };
            if state.is_streaming {
                return false;
            }
            let user_id = Uuid::new_v4().to_string();
            let assistant_id = Uuid::new_v4().to_string();
            let agent_kind = agents.first().map(|spec| spec.kind.clone());
            state.messages.push(CopilotMessage {
                id: user_id,
                role: MessageRole::User,
                content: message.clone(),
                ..Default::default()
            });
            state.messages.push(CopilotMessage {
                id: assistant_id.clone(),
                role: MessageRole::Assistant,
                streaming: true,
                agent_kind,
                ..Default::default()
            });
            state.is_streaming = true;
            state.last_error = None;
            state.stream_generation = state.stream_generation.wrapping_add(1);
            (session_id, assistant_id, state.stream_generation)
        };

        self.emit(StoreEvent::Messages);
        self.emit(StoreEvent::StreamStarted);

        let key = idempotency_key
            .filter(|key| !key.is_empty())
            .unwrap_or_else(|| Uuid::new_v4().to_string());
        let store = self.clone();
        let task_session_id = session_id.clone();
        let task_message = message;
        let handle = tokio::spawn(async move {
            store
                .run_stream(
                    task_session_id,
                    assistant_id,
                    task_message,
                    agents,
                    key,
                    generation,
                )
                .await;
        });
        {
            let mut state = self.write_state();
            if state.stream_generation == generation && state.is_streaming {
                state.stream_abort = Some(handle.abort_handle());
            }
        }
        true
    }

    #[allow(clippy::too_many_arguments)]
    async fn run_stream(
        &self,
        session_id: String,
        assistant_id: String,
        message: String,
        agents: Vec<AgentSpec>,
        idempotency_key: String,
        generation: u64,
    ) {
        let stream_result = self
            .api
            .send_message(&session_id, &message, &agents, &idempotency_key)
            .await;
        match stream_result {
            Ok(mut stream) => {
                while let Some(item) = stream.next().await {
                    match item {
                        Ok(frame) => {
                            let event = frame.event;
                            let mut emit_messages = false;
                            let mut emit_approvals = false;
                            let mut emit_questions = false;
                            let mut error_message: Option<String> = None;
                            let mut stale = false;
                            {
                                let mut state = self.write_state();
                                if state.stream_generation != generation
                                    || state.active_session_id.as_deref()
                                        != Some(session_id.as_str())
                                {
                                    stale = true;
                                } else {
                                    let state_ref: &mut StoreState = &mut state;
                                    StreamAccumulator::apply(
                                        &event,
                                        &mut state_ref.messages,
                                        &mut state_ref.approvals,
                                        &mut state_ref.questions,
                                    );
                                    match event.event_type.as_str() {
                                        "delta"
                                        | "thinking"
                                        | "tool_call"
                                        | "tool_result"
                                        | "tool_cancelled"
                                        | "citations"
                                        | "done" => emit_messages = true,
                                        "approval_request" => emit_approvals = true,
                                        "question_request" => emit_questions = true,
                                        "error" => {
                                            emit_messages = true;
                                            let text = event
                                                .message
                                                .clone()
                                                .filter(|value| !value.is_empty())
                                                .unwrap_or_else(|| "请求失败".to_string());
                                            state.last_error = Some(text.clone());
                                            error_message = Some(text);
                                        }
                                        _ => {}
                                    }
                                    if event.event_type == "done" {
                                        if let Some(used) = event.context_used_tokens {
                                            state.context_used = Some(used);
                                        }
                                        if let Some(total) = event.context_total_tokens {
                                            state.context_total = Some(total);
                                        }
                                    }
                                }
                            }
                            if stale {
                                continue;
                            }
                            if emit_messages {
                                self.emit(StoreEvent::Messages);
                            }
                            if emit_approvals {
                                self.emit(StoreEvent::Approvals);
                            }
                            if emit_questions {
                                self.emit(StoreEvent::Questions);
                            }
                            if let Some(message) = error_message {
                                self.emit(StoreEvent::Error(message));
                            }
                        }
                        Err(error) => {
                            let message = error.to_string();
                            {
                                let mut state = self.write_state();
                                if state.stream_generation == generation {
                                    state.last_error = Some(message.clone());
                                    state.is_streaming = false;
                                    if let Some(placeholder) =
                                        state.messages.iter_mut().find(|m| m.id == assistant_id)
                                    {
                                        placeholder.failed = true;
                                        placeholder.streaming = false;
                                    }
                                }
                            }
                            self.emit(StoreEvent::Error(message));
                            self.emit(StoreEvent::Messages);
                            break;
                        }
                    }
                }
            }
            Err(error) => {
                let message = error.to_string();
                {
                    let mut state = self.write_state();
                    if state.stream_generation == generation {
                        state.last_error = Some(message.clone());
                        state.is_streaming = false;
                        if let Some(placeholder) =
                            state.messages.iter_mut().find(|m| m.id == assistant_id)
                        {
                            placeholder.failed = true;
                            placeholder.streaming = false;
                        }
                    }
                }
                self.emit(StoreEvent::Error(message));
                self.emit(StoreEvent::Messages);
            }
        }

        let finished = {
            let mut state = self.write_state();
            if state.stream_generation == generation {
                state.is_streaming = false;
                state.stream_abort = None;
                if state.active_session_id.as_deref() == Some(session_id.as_str()) {
                    if let Some(placeholder) =
                        state.messages.iter_mut().find(|m| m.id == assistant_id)
                    {
                        placeholder.streaming = false;
                    }
                }
                true
            } else {
                false
            }
        };
        if finished {
            self.emit(StoreEvent::Messages);
            self.emit(StoreEvent::StreamFinished);
        }
    }

    pub async fn stop(&self) {
        let (session_id, changed) = {
            let mut state = self.write_state();
            state.stream_generation = state.stream_generation.wrapping_add(1);
            if let Some(handle) = state.stream_abort.take() {
                handle.abort();
            }
            let was_streaming = state.is_streaming;
            state.is_streaming = false;
            let mut changed = was_streaming;
            for message in state.messages.iter_mut() {
                let running_tool = message.role == MessageRole::Tool
                    && matches!(
                        message.tool_state,
                        Some(ToolState::Running) | Some(ToolState::Paused)
                    );
                if !message.streaming && !running_tool {
                    continue;
                }
                if message.streaming {
                    message.streaming = false;
                    changed = true;
                }
                match message.role {
                    MessageRole::Assistant => {
                        if message.finish_reason.is_none() {
                            message.finish_reason = Some("cancelled".to_string());
                        }
                    }
                    MessageRole::Tool => {
                        if matches!(
                            message.tool_state,
                            None | Some(ToolState::Running) | Some(ToolState::Paused)
                        ) {
                            message.tool_state = Some(ToolState::Stopped);
                            changed = true;
                        }
                        if message.tool_ended_at.is_none() {
                            message.tool_ended_at = Some(SystemTime::now());
                        }
                    }
                    MessageRole::User => {}
                }
            }
            (state.active_session_id.clone(), changed)
        };
        if changed {
            self.emit(StoreEvent::Messages);
            self.emit(StoreEvent::StreamFinished);
        }
        if changed {
            if let Some(session_id) = session_id {
                let _ = self.api.abort(&session_id).await;
            }
        }
    }

    // MARK: - Pending cards

    pub async fn approve(&self, approval_id: &str, approved: bool, reason: &str) {
        match self.api.decide_approval(approval_id, approved, reason).await {
            Ok(result) => {
                if result.success {
                    {
                        let mut state = self.write_state();
                        state
                            .approvals
                            .retain(|approval| approval.approval_id != approval_id);
                    }
                    self.emit(StoreEvent::Approvals);
                }
                if let Some(error) = result.error.filter(|value| !value.is_empty()) {
                    self.write_state().last_error = Some(error.clone());
                    self.emit(StoreEvent::Error(error));
                }
            }
            Err(error) => self.record_error(error),
        }
    }

    pub async fn answer(
        &self,
        question_id: &str,
        answers: Vec<QuestionAnswerItem>,
        skipped: bool,
    ) {
        match self
            .api
            .answer_question(question_id, &answers, skipped)
            .await
        {
            Ok(receipt) => {
                let accepted = receipt.success || receipt.accepted.unwrap_or(false);
                if accepted {
                    {
                        let mut state = self.write_state();
                        state
                            .questions
                            .retain(|question| question.question_id != question_id);
                    }
                    self.emit(StoreEvent::Questions);
                }
                if let Some(error) = receipt.error.filter(|value| !value.is_empty()) {
                    self.write_state().last_error = Some(error.clone());
                    self.emit(StoreEvent::Error(error));
                } else if !accepted {
                    self.write_state().last_error = Some("答案未被接受".to_string());
                    self.emit(StoreEvent::Error("答案未被接受".to_string()));
                }
            }
            Err(error) => self.record_error(error),
        }
    }

    pub async fn load_pending(&self) {
        let (approvals_result, questions_result) = futures_util::join!(
            self.api.pending_approvals(),
            self.api.pending_questions()
        );
        if let Ok(rows) = approvals_result {
            self.write_state().approvals = rows;
            self.emit(StoreEvent::Approvals);
        }
        if let Ok(rows) = questions_result {
            self.write_state().questions = rows;
            self.emit(StoreEvent::Questions);
        }
    }

    // MARK: - Backends / stats / rating

    pub async fn load_backends(&self) {
        match self.api.fetch_backends().await {
            Ok(rows) => {
                // `StoreEvent` has no Backends variant; callers read `backends()` after await.
                self.write_state().backends = rows;
            }
            Err(error) => self.record_error(error),
        }
    }

    pub async fn refresh_stats(&self) {
        let Some(session_id) = self.active_session_id() else {
            return;
        };
        match self.api.session_stats(&session_id).await {
            Ok(stats) => {
                let applied = {
                    let mut state = self.write_state();
                    if state.active_session_id.as_deref() == Some(session_id.as_str()) {
                        state.context_used = stats.context_used_tokens;
                        state.context_total = stats.context_total_tokens;
                        true
                    } else {
                        false
                    }
                };
                if applied {
                    self.emit(StoreEvent::Messages);
                }
            }
            Err(error) => self.record_error(error),
        }
    }

    pub async fn compact(&self) {
        let Some(session_id) = self.active_session_id() else {
            return;
        };
        match self.api.compact(&session_id).await {
            Ok(receipt) => {
                if receipt.compacted {
                    let applied = {
                        let mut state = self.write_state();
                        if state.active_session_id.as_deref() == Some(session_id.as_str()) {
                            if let Some(used) = receipt.context_used_tokens {
                                state.context_used = Some(used);
                            }
                            if let Some(total) = receipt.context_total_tokens {
                                state.context_total = Some(total);
                            }
                            true
                        } else {
                            false
                        }
                    };
                    if applied {
                        self.emit(StoreEvent::Messages);
                    }
                } else {
                    let message = "会话还没有对话历史，无需压缩".to_string();
                    self.write_state().last_error = Some(message.clone());
                    self.emit(StoreEvent::Error(message));
                }
            }
            Err(error) => self.record_error(error),
        }
    }

    pub async fn rate(&self, message_id: i64, rating: &str) {
        match self.api.rate_message(message_id, rating).await {
            Ok(_) => {
                {
                    let mut state = self.write_state();
                    if let Some(message) = state
                        .messages
                        .iter_mut()
                        .find(|message| message.server_id == Some(message_id))
                    {
                        message.rating = if rating == "none" {
                            None
                        } else {
                            Some(rating.to_string())
                        };
                    }
                }
                self.emit(StoreEvent::Messages);
            }
            Err(error) => self.record_error(error),
        }
    }

    // MARK: - Helpers

    fn read_state(&self) -> std::sync::RwLockReadGuard<'_, StoreState> {
        self.state.read().unwrap_or_else(|e| e.into_inner())
    }

    fn write_state(&self) -> std::sync::RwLockWriteGuard<'_, StoreState> {
        self.state.write().unwrap_or_else(|e| e.into_inner())
    }

    fn emit(&self, event: StoreEvent) {
        // UI polls snapshots; a full channel only drops a wake-up notification.
        let _ = self.events.try_send(event);
    }

    fn record_error(&self, error: crate::error::FachuanError) {
        let message = error.to_string();
        self.write_state().last_error = Some(message.clone());
        self.emit(StoreEvent::Error(message));
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::auth::BoxFuture;
    use crate::error::FachuanError;
    use crate::live_api::CopilotAPI;
    use crate::models::{
        AgentHistoryMessage, AgentSession, AbortReceipt, AgentSpec, ApprovalDecideResult,
        AttachmentReceipt, BackendOption, CompactReceipt, PendingApproval, PendingQuestion,
        QuestionAnswerReceipt, ScopeOption, SessionStats, SSEFrame,
    };
    use crate::models::AgentStreamEvent;
    use crate::test_util::MockServer;
    use futures_util::stream::BoxStream;
    use serde_json::Value;
    use std::collections::HashMap;
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::sync::Mutex;
    use std::time::Duration;

    #[derive(Debug, Clone)]
    struct SentCall {
        session_id: String,
        message: String,
        idempotency_key: String,
        agents: Vec<AgentSpec>,
    }

    struct MockInner {
        sessions: Mutex<Vec<AgentSession>>,
        history: Mutex<HashMap<String, Vec<AgentHistoryMessage>>>,
        approvals: Mutex<Vec<PendingApproval>>,
        questions: Mutex<Vec<PendingQuestion>>,
        backends: Mutex<Vec<BackendOption>>,
        sent: Mutex<Vec<SentCall>>,
        abort_calls: AtomicUsize,
        decide_calls: Mutex<Vec<(String, bool, String)>>,
        answer_calls: Mutex<Vec<(String, Vec<QuestionAnswerItem>, bool)>>,
        deleted: Mutex<Vec<String>>,
        renamed: Mutex<Vec<(String, String)>>,
        next_stream: Mutex<Option<BoxStream<'static, Result<SSEFrame, FachuanError>>>>,
        send_error: Mutex<Option<FachuanError>>,
        list_error: Mutex<Option<FachuanError>>,
        stats: Mutex<Option<SessionStats>>,
        compact_receipt: Mutex<Option<CompactReceipt>>,
        rate_calls: Mutex<Vec<(i64, String)>>,
    }

    impl Default for MockInner {
        fn default() -> Self {
            Self {
                sessions: Mutex::new(Vec::new()),
                history: Mutex::new(HashMap::new()),
                approvals: Mutex::new(Vec::new()),
                questions: Mutex::new(Vec::new()),
                backends: Mutex::new(Vec::new()),
                sent: Mutex::new(Vec::new()),
                abort_calls: AtomicUsize::new(0),
                decide_calls: Mutex::new(Vec::new()),
                answer_calls: Mutex::new(Vec::new()),
                deleted: Mutex::new(Vec::new()),
                renamed: Mutex::new(Vec::new()),
                next_stream: Mutex::new(None),
                send_error: Mutex::new(None),
                list_error: Mutex::new(None),
                stats: Mutex::new(None),
                compact_receipt: Mutex::new(None),
                rate_calls: Mutex::new(Vec::new()),
            }
        }
    }

    #[derive(Clone)]
    struct MockApi {
        inner: Arc<MockInner>,
    }

    impl MockApi {
        fn new() -> Self {
            Self {
                inner: Arc::new(MockInner::default()),
            }
        }
        fn set_history(&self, session_id: &str, rows: Vec<AgentHistoryMessage>) {
            self.inner
                .history
                .lock()
                .unwrap()
                .insert(session_id.to_string(), rows);
        }
        fn set_pending(&self, approvals: Vec<PendingApproval>, questions: Vec<PendingQuestion>) {
            *self.inner.approvals.lock().unwrap() = approvals;
            *self.inner.questions.lock().unwrap() = questions;
        }
        fn set_stream(&self, stream: BoxStream<'static, Result<SSEFrame, FachuanError>>) {
            *self.inner.next_stream.lock().unwrap() = Some(stream);
        }
    }

    impl CopilotAPI for MockApi {
        fn list_sessions<'a>(
            &'a self,
            _limit: i32,
            _origin: Option<&'a str>,
            _case_id: Option<i64>,
            _contract_id: Option<i64>,
        ) -> BoxFuture<'a, Result<Vec<AgentSession>, FachuanError>> {
            Box::pin(async move {
                if let Some(error) = self.inner.list_error.lock().unwrap().clone() {
                    return Err(error);
                }
                Ok(self.inner.sessions.lock().unwrap().clone())
            })
        }

        fn create_session<'a>(
            &'a self,
            title: &'a str,
            _agent_kind: Option<&'a str>,
            scope: &'a SessionScope,
        ) -> BoxFuture<'a, Result<AgentSession, FachuanError>> {
            Box::pin(async move {
                let session = AgentSession {
                    session_id: "s-new".to_string(),
                    title: title.to_string(),
                    origin: Some(scope.origin().to_string()),
                    case_id: if scope.kind == crate::models::ScopeKind::Case {
                        scope.ref_id
                    } else {
                        None
                    },
                    contract_id: if scope.kind == crate::models::ScopeKind::Contract {
                        scope.ref_id
                    } else {
                        None
                    },
                    ..Default::default()
                };
                self.inner.sessions.lock().unwrap().insert(0, session.clone());
                Ok(session)
            })
        }

        fn rename_session<'a>(
            &'a self,
            session_id: &'a str,
            title: &'a str,
        ) -> BoxFuture<'a, Result<AgentSession, FachuanError>> {
            Box::pin(async move {
                self.inner
                    .renamed
                    .lock()
                    .unwrap()
                    .push((session_id.to_string(), title.to_string()));
                Ok(AgentSession {
                    session_id: session_id.to_string(),
                    title: title.to_string(),
                    ..Default::default()
                })
            })
        }

        fn delete_session<'a>(
            &'a self,
            session_id: &'a str,
        ) -> BoxFuture<'a, Result<i64, FachuanError>> {
            Box::pin(async move {
                self.inner.deleted.lock().unwrap().push(session_id.to_string());
                Ok(1)
            })
        }

        fn fetch_history<'a>(
            &'a self,
            session_id: &'a str,
            _limit: i32,
            _before_id: Option<i64>,
        ) -> BoxFuture<'a, Result<Vec<AgentHistoryMessage>, FachuanError>> {
            Box::pin(async move {
                Ok(self
                    .inner
                    .history
                    .lock()
                    .unwrap()
                    .get(session_id)
                    .cloned()
                    .unwrap_or_default())
            })
        }

        fn fetch_backends(&self) -> BoxFuture<'_, Result<Vec<BackendOption>, FachuanError>> {
            Box::pin(async move { Ok(self.inner.backends.lock().unwrap().clone()) })
        }

        fn session_stats<'a>(
            &'a self,
            _session_id: &'a str,
        ) -> BoxFuture<'a, Result<SessionStats, FachuanError>> {
            Box::pin(async move {
                Ok(self
                    .inner
                    .stats
                    .lock()
                    .unwrap()
                    .clone()
                    .unwrap_or_default())
            })
        }

        fn compact<'a>(
            &'a self,
            _session_id: &'a str,
        ) -> BoxFuture<'a, Result<CompactReceipt, FachuanError>> {
            Box::pin(async move {
                Ok(self
                    .inner
                    .compact_receipt
                    .lock()
                    .unwrap()
                    .clone()
                    .unwrap_or_default())
            })
        }

        fn fetch_scope_options(&self) -> BoxFuture<'_, Result<Vec<ScopeOption>, FachuanError>> {
            Box::pin(async { Ok(Vec::new()) })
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
                self.inner.sent.lock().unwrap().push(SentCall {
                    session_id: session_id.to_string(),
                    message: message.to_string(),
                    idempotency_key: idempotency_key.to_string(),
                    agents: agents.to_vec(),
                });
                if let Some(error) = self.inner.send_error.lock().unwrap().clone() {
                    return Err(error);
                }
                let stream = self
                    .inner
                    .next_stream
                    .lock()
                    .unwrap()
                    .take()
                    .unwrap_or_else(|| futures_util::stream::empty().boxed());
                Ok(stream)
            })
        }

        fn abort<'a>(
            &'a self,
            _session_id: &'a str,
        ) -> BoxFuture<'a, Result<AbortReceipt, FachuanError>> {
            Box::pin(async move {
                self.inner.abort_calls.fetch_add(1, Ordering::SeqCst);
                Ok(AbortReceipt {
                    success: true,
                    disposition: "aborted".to_string(),
                })
            })
        }

        fn decide_approval<'a>(
            &'a self,
            approval_id: &'a str,
            approved: bool,
            reason: &'a str,
        ) -> BoxFuture<'a, Result<ApprovalDecideResult, FachuanError>> {
            Box::pin(async move {
                self.inner.decide_calls.lock().unwrap().push((
                    approval_id.to_string(),
                    approved,
                    reason.to_string(),
                ));
                Ok(ApprovalDecideResult {
                    success: true,
                    approved,
                    error: None,
                })
            })
        }

        fn pending_approvals(&self) -> BoxFuture<'_, Result<Vec<PendingApproval>, FachuanError>> {
            Box::pin(async move { Ok(self.inner.approvals.lock().unwrap().clone()) })
        }

        fn answer_question<'a>(
            &'a self,
            question_id: &'a str,
            answers: &'a [QuestionAnswerItem],
            skipped: bool,
        ) -> BoxFuture<'a, Result<QuestionAnswerReceipt, FachuanError>> {
            Box::pin(async move {
                self.inner.answer_calls.lock().unwrap().push((
                    question_id.to_string(),
                    answers.to_vec(),
                    skipped,
                ));
                Ok(QuestionAnswerReceipt {
                    success: true,
                    accepted: Some(true),
                    note: None,
                    error: None,
                })
            })
        }

        fn pending_questions(&self) -> BoxFuture<'_, Result<Vec<PendingQuestion>, FachuanError>> {
            Box::pin(async move { Ok(self.inner.questions.lock().unwrap().clone()) })
        }

        fn rate_message<'a>(
            &'a self,
            message_id: i64,
            rating: &'a str,
        ) -> BoxFuture<'a, Result<Value, FachuanError>> {
            Box::pin(async move {
                self.inner
                    .rate_calls
                    .lock()
                    .unwrap()
                    .push((message_id, rating.to_string()));
                Ok(serde_json::json!({"message_id": message_id, "rating": rating}))
            })
        }

        fn upload_attachment<'a>(
            &'a self,
            _session_id: &'a str,
            _filename: &'a str,
            _mime: &'a str,
            _data: Vec<u8>,
        ) -> BoxFuture<'a, Result<AttachmentReceipt, FachuanError>> {
            Box::pin(async { Err(FachuanError::Network("未实现".into())) })
        }
    }

    fn frame(event: AgentStreamEvent) -> Result<SSEFrame, FachuanError> {
        Ok(SSEFrame { id: None, event })
    }

    fn delta(content: &str) -> AgentStreamEvent {
        let mut event = AgentStreamEvent::new("delta");
        event.content = Some(content.to_string());
        event
    }

    async fn wait_for_event(
        rx: &async_channel::Receiver<StoreEvent>,
        wanted: StoreEvent,
    ) -> Vec<StoreEvent> {
        let mut seen = Vec::new();
        let deadline = tokio::time::Instant::now() + Duration::from_secs(3);
        loop {
            let remaining = deadline.saturating_duration_since(tokio::time::Instant::now());
            assert!(!remaining.is_zero(), "timed out waiting for {wanted:?}; saw {seen:?}");
            let event = tokio::time::timeout(remaining, rx.recv())
                .await
                .expect("recv timeout")
                .expect("channel closed");
            seen.push(event.clone());
            if event == wanted {
                return seen;
            }
        }
    }

    fn drain(rx: &async_channel::Receiver<StoreEvent>) -> Vec<StoreEvent> {
        let mut events = Vec::new();
        while let Ok(event) = rx.try_recv() {
            events.push(event);
        }
        events
    }

    #[tokio::test]
    async fn select_session_loads_history_pending_and_emits_events() {
        let mock = MockApi::new();
        mock.set_history(
            "s-1",
            vec![
                AgentHistoryMessage {
                    message_id: 1,
                    role: "user".into(),
                    content: "请总结\n[已上传附件：虚构附件.docx (attachment_id=att-1)]".into(),
                    ..Default::default()
                },
                AgentHistoryMessage {
                    message_id: 2,
                    role: "assistant".into(),
                    content: "这是历史回答".into(),
                    metadata: Some(serde_json::json!({"model": "demo"})),
                    ..Default::default()
                },
            ],
        );
        mock.set_pending(
            vec![PendingApproval {
                approval_id: "ap-1".into(),
                tool_name: "bash".into(),
                ..Default::default()
            }],
            vec![PendingQuestion {
                question_id: "q-1".into(),
                session_id: "s-1".into(),
                ..Default::default()
            }],
        );
        let (tx, rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::new(mock, tx);

        store.select_session("s-1").await;

        assert_eq!(store.active_session_id().as_deref(), Some("s-1"));
        let messages = store.messages();
        assert_eq!(messages.len(), 2);
        assert_eq!(messages[0].content, "请总结");
        assert_eq!(messages[0].attachment_names, vec!["虚构附件.docx".to_string()]);
        assert_eq!(messages[1].content, "这是历史回答");
        assert_eq!(messages[1].model.as_deref(), Some("demo"));
        assert_eq!(store.approvals().len(), 1);
        assert_eq!(store.questions().len(), 1);

        let events = drain(&rx);
        assert!(events.contains(&StoreEvent::Messages));
        assert!(events.contains(&StoreEvent::Approvals));
        assert!(events.contains(&StoreEvent::Questions));
    }

    #[tokio::test]
    async fn send_streams_events_into_transcript_and_pending() {
        let mock = MockApi::new();
        mock.set_history("s-1", Vec::new());
        let mut tool_call = AgentStreamEvent::new("tool_call");
        tool_call.tool_call_id = Some("call-1".into());
        tool_call.name = Some("search".into());
        tool_call.arguments = Some(serde_json::json!({"query": "虚构"}));
        let mut tool_result = AgentStreamEvent::new("tool_result");
        tool_result.tool_call_id = Some("call-1".into());
        tool_result.result = Some("命中 2 条".into());
        let mut approval = AgentStreamEvent::new("approval_request");
        approval.approval_id = Some("ap-1".into());
        approval.session_id = Some("s-1".into());
        approval.tool_name = Some("bash".into());
        let mut done = AgentStreamEvent::new("done");
        done.message_id = Some(88);
        done.finish_reason = Some("ok".into());
        done.context_used_tokens = Some(120);
        done.context_total_tokens = Some(1000);
        mock.set_stream(
            futures_util::stream::iter(vec![
                frame(delta("你好")),
                frame(tool_call),
                frame(tool_result),
                frame(approval),
                frame(done),
            ])
            .boxed(),
        );
        let (tx, rx) = async_channel::unbounded::<StoreEvent>();
        let mock_handle = mock.clone();
        let store = CopilotStore::new(mock, tx);
        store.select_session("s-1").await;
        drain(&rx);

        let accepted = store
            .send("虚构提问".to_string(), vec![AgentSpec {
                kind: "pi".into(),
                model: None,
                thinking_level: None,
            }])
            .await;
        assert!(accepted);
        assert!(store.is_streaming());
        let events = wait_for_event(&rx, StoreEvent::StreamFinished).await;
        assert!(events.contains(&StoreEvent::StreamStarted));
        assert!(events.contains(&StoreEvent::Messages));
        assert!(events.contains(&StoreEvent::Approvals));
        assert!(!events.iter().any(|event| matches!(event, StoreEvent::Error(_))));

        assert!(!store.is_streaming());
        let messages = store.messages();
        assert_eq!(messages.len(), 3);
        assert_eq!(messages[0].role, MessageRole::User);
        assert_eq!(messages[0].content, "虚构提问");
        assert_eq!(messages[1].role, MessageRole::Assistant);
        assert_eq!(messages[1].content, "你好");
        assert_eq!(messages[1].server_id, Some(88));
        assert_eq!(messages[1].finish_reason.as_deref(), Some("ok"));
        assert!(!messages[1].streaming);
        assert_eq!(messages[2].role, MessageRole::Tool);
        assert_eq!(messages[2].tool_name.as_deref(), Some("search"));
        assert_eq!(messages[2].content, "命中 2 条");
        assert_eq!(messages[2].tool_state, Some(ToolState::Ok));
        assert_eq!(store.approvals().len(), 1);
        assert_eq!(store.approvals()[0].approval_id, "ap-1");
        assert_eq!(store.context(), (Some(120), Some(1000)));

        let sent = mock_handle.inner.sent.lock().unwrap();
        assert_eq!(sent.len(), 1);
        assert_eq!(sent[0].session_id, "s-1");
        assert_eq!(sent[0].message, "虚构提问");
        assert_eq!(sent[0].agents.len(), 1);
        assert!(!sent[0].idempotency_key.is_empty());
        assert_ne!(sent[0].idempotency_key, "key-none");
    }

    #[tokio::test]
    async fn send_rejects_empty_missing_session_and_concurrent_stream_until_stopped() {
        let mock = MockApi::new();
        mock.set_history("s-1", Vec::new());
        let mut partial = delta("部分");
        partial.agent = None;
        let pending_stream = futures_util::stream::iter(vec![frame(partial)])
            .chain(futures_util::stream::pending::<Result<SSEFrame, FachuanError>>())
            .boxed();
        mock.set_stream(pending_stream);
        let (tx, rx) = async_channel::unbounded::<StoreEvent>();
        let mock_handle = mock.clone();
        let store = CopilotStore::new(mock, tx);

        // No active session yet.
        assert!(!store.send("你好".into(), Vec::new()).await);
        store.select_session("s-1").await;
        drain(&rx);
        // Empty text.
        assert!(!store.send("   ".into(), Vec::new()).await);

        assert!(store.send("开始".into(), Vec::new()).await);
        // Wait until the delta landed.
        for _ in 0..200 {
            if store.messages().iter().any(|m| m.content == "部分") {
                break;
            }
            tokio::time::sleep(Duration::from_millis(5)).await;
        }
        assert!(store.messages().iter().any(|m| m.content == "部分"));
        assert!(store.is_streaming());
        // A second send while streaming is rejected.
        assert!(!store.send("再来".into(), Vec::new()).await);

        store.stop().await;
        assert!(!store.is_streaming());
        assert_eq!(mock_handle.inner.abort_calls.load(Ordering::SeqCst), 1);
        let events = drain(&rx);
        assert!(events.contains(&StoreEvent::StreamFinished));
        let messages = store.messages();
        let assistant = messages
            .iter()
            .find(|m| m.role == MessageRole::Assistant)
            .expect("assistant placeholder");
        assert!(!assistant.streaming);
        assert_eq!(assistant.finish_reason.as_deref(), Some("cancelled"));
        assert_eq!(assistant.content, "部分");
    }

    #[tokio::test]
    async fn create_rename_delete_session_updates_list() {
        let mock = MockApi::new();
        mock.set_history("s-new", Vec::new());
        let (tx, rx) = async_channel::unbounded::<StoreEvent>();
        let mock_handle = mock.clone();
        let store = CopilotStore::new(mock, tx);

        let created = store
            .create_session("虚构会话", None, SessionScope::chat())
            .await
            .expect("created");
        assert_eq!(created.session_id, "s-new");
        assert_eq!(store.sessions().len(), 1);
        assert!(drain(&rx).contains(&StoreEvent::Sessions));

        store.rename_session("s-new", "改名").await;
        assert_eq!(store.sessions()[0].title, "改名");
        assert_eq!(
            mock_handle.inner.renamed.lock().unwrap().as_slice(),
            &[("s-new".to_string(), "改名".to_string())]
        );

        store.select_session("s-new").await;
        assert_eq!(store.active_session_id().as_deref(), Some("s-new"));
        store.delete_session("s-new").await;
        assert!(store.sessions().is_empty());
        assert_eq!(store.active_session_id(), None);
        assert!(store.messages().is_empty());
        assert_eq!(
            mock_handle.inner.deleted.lock().unwrap().as_slice(),
            &["s-new".to_string()]
        );
    }

    #[tokio::test]
    async fn approve_and_answer_call_api_and_clear_pending_cards() {
        let mock = MockApi::new();
        mock.set_history("s-1", Vec::new());
        mock.set_pending(
            vec![PendingApproval {
                approval_id: "ap-1".into(),
                tool_name: "bash".into(),
                ..Default::default()
            }],
            vec![PendingQuestion {
                question_id: "q-1".into(),
                session_id: "s-1".into(),
                ..Default::default()
            }],
        );
        let (tx, rx) = async_channel::unbounded::<StoreEvent>();
        let mock_handle = mock.clone();
        let store = CopilotStore::new(mock, tx);
        store.select_session("s-1").await;
        drain(&rx);
        assert_eq!(store.approvals().len(), 1);
        assert_eq!(store.questions().len(), 1);

        store.approve("ap-1", true, "同意虚构操作").await;
        assert!(store.approvals().is_empty());
        assert!(drain(&rx).contains(&StoreEvent::Approvals));
        assert_eq!(
            mock_handle.inner.decide_calls.lock().unwrap().as_slice(),
            &[("ap-1".to_string(), true, "同意虚构操作".to_string())]
        );

        let mut answer = QuestionAnswerItem::new("q-1-a");
        answer.selections.push("甲".into());
        store.answer("q-1", vec![answer.clone()], false).await;
        assert!(store.questions().is_empty());
        assert!(drain(&rx).contains(&StoreEvent::Questions));
        let calls = mock_handle.inner.answer_calls.lock().unwrap();
        assert_eq!(calls.len(), 1);
        assert_eq!(calls[0].0, "q-1");
        assert_eq!(calls[0].1, vec![answer]);
        assert!(!calls[0].2);
    }

    #[tokio::test]
    async fn backends_stats_compact_and_rating_update_state() {
        let mock = MockApi::new();
        mock.set_history(
            "s-1",
            vec![AgentHistoryMessage {
                message_id: 11,
                role: "assistant".into(),
                content: "回答".into(),
                ..Default::default()
            }],
        );
        *mock.inner.backends.lock().unwrap() = vec![BackendOption {
            kind: "pi".into(),
            label: "Pi".into(),
            available: true,
            ..Default::default()
        }];
        *mock.inner.stats.lock().unwrap() = Some(SessionStats {
            output_tokens: 10,
            input_tokens: 20,
            cache_read_tokens: 0,
            cache_write_tokens: 0,
            context_used_tokens: Some(300),
            context_total_tokens: Some(1000),
            context_percent: Some(30.0),
        });
        *mock.inner.compact_receipt.lock().unwrap() = Some(CompactReceipt {
            compacted: true,
            context_used_tokens: Some(100),
            context_total_tokens: Some(1000),
        });
        let (tx, _rx) = async_channel::unbounded::<StoreEvent>();
        let mock_handle = mock.clone();
        let store = CopilotStore::new(mock, tx);
        store.select_session("s-1").await;

        store.load_backends().await;
        assert_eq!(store.backends().len(), 1);
        assert_eq!(store.backends()[0].kind, "pi");

        store.refresh_stats().await;
        assert_eq!(store.context(), (Some(300), Some(1000)));

        store.compact().await;
        assert_eq!(store.context(), (Some(100), Some(1000)));

        store.rate(11, "down").await;
        assert_eq!(
            store
                .messages()
                .iter()
                .find(|m| m.server_id == Some(11))
                .unwrap()
                .rating
                .as_deref(),
            Some("down")
        );
        store.rate(11, "none").await;
        assert_eq!(
            store
                .messages()
                .iter()
                .find(|m| m.server_id == Some(11))
                .unwrap()
                .rating,
            None
        );
        assert_eq!(
            mock_handle.inner.rate_calls.lock().unwrap().as_slice(),
            &[(11, "down".to_string()), (11, "none".to_string())]
        );
    }

    #[tokio::test]
    async fn errors_set_last_error_without_server_body() {
        let mock = MockApi::new();
        *mock.inner.list_error.lock().unwrap() = Some(FachuanError::Http {
            status: 500,
            body: "secret-server-body".into(),
        });
        let (tx, rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::new(mock, tx);
        store.load_sessions().await;
        let last_error = store.last_error().expect("last error");
        assert_eq!(last_error, "请求失败（HTTP 500）");
        assert!(!last_error.contains("secret-server-body"));
        assert!(drain(&rx)
            .iter()
            .any(|event| matches!(event, StoreEvent::Error(message) if message == "请求失败（HTTP 500）")));
    }

    #[tokio::test]
    async fn stream_initial_error_marks_placeholder_failed() {
        let mock = MockApi::new();
        mock.set_history("s-1", Vec::new());
        *mock.inner.send_error.lock().unwrap() = Some(FachuanError::Network("连接失败".into()));
        let (tx, rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::new(mock, tx);
        store.select_session("s-1").await;
        drain(&rx);
        assert!(store.send("会失败".into(), Vec::new()).await);
        let events = wait_for_event(&rx, StoreEvent::StreamFinished).await;
        assert!(events.iter().any(|event| matches!(event, StoreEvent::Error(_))));
        assert_eq!(store.last_error().as_deref(), Some("网络错误：连接失败"));
        let assistant = store
            .messages()
            .into_iter()
            .find(|m| m.role == MessageRole::Assistant)
            .expect("placeholder");
        assert!(assistant.failed);
        assert!(!assistant.streaming);
        assert!(!store.is_streaming());
    }

    // Keep MockServer import used on all targets (the helper is shared).
    #[allow(dead_code)]
    fn _mock_server_type_marker(_server: &MockServer) {}
}
