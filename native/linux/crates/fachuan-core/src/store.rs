//! `CopilotStore`: shared reactive state for the Bot tab.
//!
//! Port of Apple's `CopilotStore.swift` + `CopilotStore+Events/Runs/Recovery/
//! Drafts.swift`. All readers are synchronous snapshots over an internal
//! `std::sync::RwLock`; async work never holds the lock across an `.await`. UI
//! subscribers receive coarse-grained `StoreEvent` notifications and poll the
//! getters.
//!
//! Three pieces of state cooperate here:
//!
//! * [`DraftBook`] — the per-account composer drafts and unconfirmed send
//!   snapshots (the source of truth for *what* the user wants to send);
//! * [`RunRegistry`] — one [`SessionRuntime`] projection per draft destination
//!   plus the single live-run slot (messages, pending cards, per-turn state);
//! * this struct — sessions, backends, skills, usage, and the network plumbing.
//!
//! The wire pipeline for one turn: draft → [`SendSnapshot`] (frozen preview) →
//! `stage` → create session if needed → upload attachments → build the wire
//! text with `OutgoingBuilder` → POST → consume SSE frames through
//! [`SessionRun::accept`] → settle → reconcile (replay + history + pending).
//!
//! **Error text never contains a server response body.** `last_error` /
//! `error_message` only ever hold `FachuanError`'s `Display`, which omits the
//! HTTP body on purpose.
//!
//! Simplifications vs Apple, all deliberate:
//!
//! * Apple keeps a phase-accurate `retrySend` / `acknowledgeCreation` flow and
//!   polls history up to three times while waiting for a missing answer body.
//!   Here `reconcile` performs **one** replay + history + pending + stats pass.
//! * Apple debounces `DraftBook` writes with a 250 ms task; core's `DraftBook`
//!   mutations only mark the archive dirty, and the store delivers a dirty
//!   snapshot after releasing its write lock (`flush_drafts_after_mutation()`,
//!   UX-109c) — plus whenever the shell calls [`CopilotStore::flush_drafts`].
//! * `send(text, agents)` keeps its legacy contract (it still requires a
//!   selected session) but now goes through the same draft/outgoing pipeline.

use std::collections::HashMap;
use std::sync::{Arc, Mutex, RwLock};
use std::time::{SystemTime, UNIX_EPOCH};

use async_channel::Sender;
use futures_util::stream::BoxStream;
use futures_util::StreamExt;
use serde_json::Value;

use crate::device_tool::{
    LocalDeviceToolExecutor, LocalDeviceToolScope, PendingDeviceToolCall,
};
use crate::draft::{
    ComposerDraft, DraftDestination, DraftKey, DraftOwner, SendIntent, SendMode, SendSnapshot,
};
use crate::draft_book::DraftBook;
use crate::draft_storage::AccountNamespace;
use crate::live_api::CopilotAPI;
use crate::mcp::{
    ExternalMcpServerOut, GlobalApprovalMode, GlobalApprovalModeOut, McpServerCreateRequest,
    McpServerListOut, McpServerProbeOut, McpServerUpdateRequest,
};
use crate::mention::MentionCandidate;
use crate::models::{
    AgentSession, AgentSpec, AgentTaskReceipt, BackendOption, BackgroundOut, CopilotMessage,
    FolderEntries, FolderFileEntry, GlobalSearchResult, MessageRole, PendingApproval,
    PendingQuestion, QuestionAnswerItem, RegenerateMode, ScopeKind, ScopeOption,
    SearchResultItem, SelectionQuote, SessionScope, SkillCreateRequest, SkillOut,
    TaskCancelReceipt, ToolState, UsageSummary, SSEFrame,
};

use crate::outgoing_builder::OutgoingBuilder;
use crate::run_registry::{resolve_scope_title, RunRegistry, RunPhase, SessionRun, SessionRuntime};
use crate::stream_accumulator::StreamAccumulator;
use crate::task_monitor::PendingKind;
use crate::transcript::Transcript;
use crate::transcript_reconciler::{self, ReconcilerPage};

/// Maximum lanes answering side by side in one turn.
pub const MAX_ANSWER_AGENTS: usize = 5;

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

struct StoreState {
    sessions: Vec<AgentSession>,
    backends: Vec<BackendOption>,
    scope_options: Vec<ScopeOption>,
    skills: Vec<SkillOut>,
    usage: Option<UsageSummary>,
    background: Option<BackgroundOut>,
    /// 内置 + 外部 MCP 服务概览（`GET /agent/mcp-servers`）。
    mcp_servers: McpServerListOut,
    /// 当前用户的全局审批模式（`GET/PUT /agent/approval/mode`）。
    global_approval_mode: GlobalApprovalModeOut,
    /// 壳层注入的已授权本机参考目录；`None` = 未授权，本地工具一律回执 `denied`。
    device_tool_scope: Option<LocalDeviceToolScope>,
    /// 待律师确认的本机白名单工具请求（确认条一次展示一条）。
    device_tool_pending: Vec<PendingDeviceToolCall>,
    /// 已入队或已决定的 `call_id`：晚到的重放帧不能把它们再变回待确认。
    device_tool_seen: std::collections::HashSet<String>,
    drafts: DraftBook,
    runs: RunRegistry,
    is_loading_history: bool,
    is_loading_older: bool,
    is_compacting: bool,
    is_steering: bool,
    selected_backend: Option<String>,
    selected_model: Option<String>,
    selected_thinking_level: String,
    selected_agents: Vec<AgentSpec>,
    current_scope: Option<SessionScope>,
    /// Bumped per turn; a task whose generation no longer matches is stale.
    stream_generation: u64,
    stream_abort: Option<tokio::task::AbortHandle>,
    /// Monotonic request ids so a late response can be recognised and dropped.
    request_seq: u64,
    sessions_request: u64,
    search_request: u64,
    folder_cache: HashMap<String, Vec<FolderFileEntry>>,
    folder_requests: HashMap<String, u64>,
}

impl StoreState {
    fn new(account: AccountNamespace, storage: Option<Arc<dyn crate::draft_storage::DraftStorage>>) -> Self {
        Self {
            sessions: Vec::new(),
            backends: Vec::new(),
            scope_options: Vec::new(),
            skills: Vec::new(),
            usage: None,
            background: None,
            mcp_servers: McpServerListOut::default(),
            global_approval_mode: GlobalApprovalModeOut {
                mode: GlobalApprovalMode::Ask.as_str().to_string(),
                critical_protected: true,
            },
            device_tool_scope: None,
            device_tool_pending: Vec::new(),
            device_tool_seen: std::collections::HashSet::new(),
            drafts: DraftBook::new(account, storage),
            runs: RunRegistry::new(),
            is_loading_history: false,
            is_loading_older: false,
            is_compacting: false,
            is_steering: false,
            selected_backend: None,
            selected_model: None,
            selected_thinking_level: String::new(),
            selected_agents: Vec::new(),
            current_scope: None,
            stream_generation: 0,
            stream_abort: None,
            request_seq: 0,
            sessions_request: 0,
            search_request: 0,
            folder_cache: HashMap::new(),
            folder_requests: HashMap::new(),
        }
    }

    fn next_request(&mut self) -> u64 {
        self.request_seq = self.request_seq.wrapping_add(1);
        self.request_seq
    }

    fn selection_key(&self) -> DraftKey {
        self.drafts.selection().key.clone()
    }

    fn current(&self) -> Option<&SessionRuntime> {
        self.runs.get(&self.selection_key())
    }

    fn current_mut(&mut self) -> &mut SessionRuntime {
        let key = self.selection_key();
        self.runs.project(&key)
    }

    fn selected_session(&self) -> Option<&AgentSession> {
        let id = self.selection_key();
        let session_id = id.session_id()?;
        self.sessions
            .iter()
            .find(|session| session.session_id == session_id)
    }

    fn active_session_id(&self) -> Option<String> {
        self.selection_key().session_id().map(str::to_string)
    }

    fn active_run(&self) -> Option<&SessionRun> {
        self.current().and_then(|runtime| runtime.turn.as_ref())
    }

    fn active_run_token(&self) -> Option<String> {
        self.active_run()
            .filter(|run| run.is_streaming())
            .map(|run| run.id.clone())
    }

    /// The scope a send would use: the confirmed selection scope, with a
    /// human-readable title filled in for contract/case scopes.
    fn send_scope(&self) -> SessionScope {
        let scope = match &self.current_scope {
            Some(scope) => scope.clone(),
            None => self
                .selected_session()
                .and_then(|session| session.business_scope())
                .unwrap_or_else(SessionScope::chat),
        };
        resolve_scope_title(&scope, &self.scope_options)
    }

    /// Apple's `isScopeConfirmed`: the selection must carry a scope and, once a
    /// session is selected, that scope must still match the session list.
    fn is_scope_confirmed(&self) -> bool {
        if !self.drafts.is_active() {
            return false;
        }
        let key = self.selection_key();
        if key.kind.is_none() {
            return false;
        }
        if key.session_id().is_none() {
            let scope = match &self.current_scope {
                Some(scope) => scope.clone(),
                None => SessionScope::chat(),
            };
            return key.matches(&scope);
        }
        match self.selected_session().and_then(|session| session.business_scope()) {
            Some(scope) => key.matches(&scope),
            None => false,
        }
    }

    fn agent_specs(&self) -> Vec<AgentSpec> {
        if !self.selected_agents.is_empty() {
            return self.selected_agents.clone();
        }
        let Some(backend) = &self.selected_backend else {
            return Vec::new();
        };
        let thinking = if self.selected_thinking_level.is_empty() {
            None
        } else {
            Some(self.selected_thinking_level.clone())
        };
        vec![AgentSpec {
            kind: backend.clone(),
            model: self.selected_model.clone(),
            thinking_level: thinking,
        }]
    }

    fn supports_steering(&self, specs: &[AgentSpec]) -> bool {
        let [spec] = specs else { return false };
        self.backends
            .iter()
            .any(|backend| backend.kind == spec.kind && backend.available)
    }

    fn is_streaming(&self) -> bool {
        self.active_run().map(|run| run.is_streaming()).unwrap_or(false)
    }

    fn is_submitting(&self) -> bool {
        self.drafts.has_submission_for_key(&self.selection_key())
    }

    fn set_error(&mut self, message: impl Into<String>) -> String {
        let message = message.into();
        self.current_mut().error_message = Some(message.clone());
        message
    }

    fn clear_error(&mut self) {
        if let Some(runtime) = self.runs.get_mut(&self.selection_key()) {
            runtime.clear_error();
        }
    }
}

/// 一次草稿落盘任务：锁内快照，`run()` 在锁外写盘（可放到 `spawn_blocking`，UX-109）。
pub struct DraftFlushJob {
    state: Arc<RwLock<StoreState>>,
    gate: Arc<Mutex<()>>,
    epoch: u64,
    storage: Arc<dyn crate::draft_storage::DraftStorage>,
    account: AccountNamespace,
    bytes: Vec<u8>,
}

impl DraftFlushJob {
    /// 执行写盘（阻塞当前线程：交互路径请用 `spawn_blocking`，关窗/重启必须同步）。
    /// 返回 true = 成功或跳过（epoch 过期、草稿本已封存、或同代已落盘不脏），
    /// false = 写盘失败（UX-109）。
    pub fn run(self) -> bool {
        // 锁序不变量：持 `state` 写锁的线程不得再取 `flush_gate`，也不得做磁盘/keyring I/O
        // （job 是 gate → state；`DraftBook::flush` 只允许在锁外调用：换账号 configure_account /
        // 登出封存前 invalidate / 单测；关窗与显式 flush_drafts 走本 job。UX-109c 起锁内无同步写盘）。
        let _gate = self.gate.lock().unwrap_or_else(|error| error.into_inner());
        let state = self.state.read().unwrap_or_else(|error| error.into_inner());
        // 快照已过期（期间又有新编辑 / 草稿本已被换账号替换）：跳过写入，避免旧内容覆盖新内容。
        // 同 epoch 但已不脏（另一份同代快照先写成功，如 core 补投递 + shell 单飞各投一份）：
        // 同样跳过，省一次 AES-GCM + fsync（UX-109c review 低-3）。
        if state.drafts.flush_epoch() != self.epoch
            || !state.drafts.is_active()
            || !state.drafts.is_dirty()
        {
            return true;
        }
        // 读锁罩住整个写盘：与所有持 `state` 写锁的同步写者互斥，epoch 校验与写盘原子。
        let ok = self.storage.write(&self.bytes, &self.account).is_ok();
        drop(state);
        {
            let mut state = self.state.write().unwrap_or_else(|error| error.into_inner());
            state.drafts.finish_flush(self.epoch, ok);
        }
        ok
    }
}

#[derive(Clone)]
pub struct CopilotStore {
    api: Arc<dyn CopilotAPI>,
    events: Sender<StoreEvent>,
    state: Arc<RwLock<StoreState>>,
    /// 串行化草稿写盘：锁内只取快照，写盘在这道门内干（UX-109）。
    flush_gate: Arc<Mutex<()>>,
    /// Tokio runtime handle used for background turn tasks. The GTK main thread
    /// is not inside a runtime context, so `tokio::spawn` panics there unless we
    /// enter this handle. Tests inside `#[tokio::test]` fall back to
    /// `Handle::try_current()`.
    runtime: Arc<std::sync::OnceLock<tokio::runtime::Handle>>,
}

impl CopilotStore {
    pub fn new<A: CopilotAPI + 'static>(api: A, events: Sender<StoreEvent>) -> Arc<CopilotStore> {
        Self::with_arc(Arc::new(api), events)
    }

    pub fn with_arc(api: Arc<dyn CopilotAPI>, events: Sender<StoreEvent>) -> Arc<CopilotStore> {
        Arc::new(Self {
            api,
            events,
            state: Arc::new(RwLock::new(StoreState::new(
                AccountNamespace::temporary(),
                None,
            ))),
            flush_gate: Arc::new(Mutex::new(())),
            runtime: Arc::new(std::sync::OnceLock::new()),
        })
    }

    /// Same as [`CopilotStore::new`], with a persistent per-account draft shelf.
    pub fn with_account<A: CopilotAPI + 'static>(
        api: A,
        events: Sender<StoreEvent>,
        account: AccountNamespace,
        storage: Option<Arc<dyn crate::draft_storage::DraftStorage>>,
    ) -> Arc<CopilotStore> {
        Arc::new(Self {
            api: Arc::new(api),
            events,
            state: Arc::new(RwLock::new(StoreState::new(account, storage))),
            flush_gate: Arc::new(Mutex::new(())),
            runtime: Arc::new(std::sync::OnceLock::new()),
        })
    }

    /// Bind the multi-threaded runtime handle used to spawn turn tasks from the
    /// GTK main thread. Call once at startup.
    pub fn set_runtime_handle(&self, handle: tokio::runtime::Handle) {
        let _ = self.runtime.set(handle);
    }

    /// Switch the draft book to a new account namespace and persistence storage
    /// (called after authentication succeeds and again on logout with a
    /// temporary namespace). Flushes the previous account's drafts first.
    pub fn configure_account(
        &self,
        account: AccountNamespace,
        storage: Option<Arc<dyn crate::draft_storage::DraftStorage>>,
    ) {
        // 先把旧书换出（用临时占位书），刷盘完成后再构造新书：新书的 storage.read
        // 必须发生在旧书最后一次落盘之后，重复认证（同账号）才不会读到落后存档（UX-109b 修复）。
        let mut previous = {
            let mut state = self.write_state();
            if let Some(handle) = state.stream_abort.take() {
                handle.abort();
            }
            state.current_scope = None;
            state.runs = RunRegistry::new();
            std::mem::replace(
                &mut state.drafts,
                DraftBook::new(AccountNamespace::temporary(), None),
            )
        };
        // 旧账号最后一次落盘放锁外：写盘 + keyring 不再持 Store 写锁（UX-109）。
        // 用 flush_gate 串行化，避免与在途异步写盘乱序。
        {
            let _gate = self.flush_gate.lock().unwrap_or_else(|error| error.into_inner());
            previous.flush();
        }
        let fresh = DraftBook::new(account, storage);
        self.write_state().drafts = fresh;
    }

    /// Spawn a task on the bound runtime (or the current test runtime).
    fn spawn_task<F>(&self, future: F)
    where
        F: std::future::Future<Output = ()> + Send + 'static,
    {
        if let Some(handle) = self.runtime.get() {
            handle.spawn(future);
        } else if let Ok(handle) = tokio::runtime::Handle::try_current() {
            handle.spawn(future);
        } else {
            // No runtime available (should not happen in production): run the
            // future lazily on a new current-thread runtime in a thread so the
            // caller (UI thread) never blocks or panics.
            std::thread::spawn(move || {
                if let Ok(rt) = tokio::runtime::Builder::new_current_thread()
                    .enable_all()
                    .build()
                {
                    rt.block_on(future);
                }
            });
        }
    }

    // MARK: - Sync snapshot getters

    pub fn sessions(&self) -> Vec<AgentSession> {
        self.read_state().sessions.clone()
    }

    pub fn messages(&self) -> Vec<CopilotMessage> {
        let state = self.read_state();
        state
            .current()
            .map(|runtime| runtime.messages.clone())
            .unwrap_or_default()
    }

    pub fn approvals(&self) -> Vec<PendingApproval> {
        let state = self.read_state();
        state
            .current()
            .map(|runtime| runtime.approvals.clone())
            .unwrap_or_default()
    }

    pub fn questions(&self) -> Vec<PendingQuestion> {
        let state = self.read_state();
        state
            .current()
            .map(|runtime| runtime.questions.clone())
            .unwrap_or_default()
    }

    pub fn backends(&self) -> Vec<BackendOption> {
        self.read_state().backends.clone()
    }

    pub fn scope_options(&self) -> Vec<ScopeOption> {
        self.read_state().scope_options.clone()
    }

    pub fn skills(&self) -> Vec<SkillOut> {
        self.read_state().skills.clone()
    }

    pub fn usage(&self) -> Option<UsageSummary> {
        self.read_state().usage.clone()
    }

    pub fn background(&self) -> Option<BackgroundOut> {
        self.read_state().background.clone()
    }

    pub fn active_session_id(&self) -> Option<String> {
        let state = self.read_state();
        state.selection_key().session_id().map(str::to_string)
    }

    pub fn is_streaming(&self) -> bool {
        self.read_state().is_streaming()
    }

    /// Kept for existing shell callers; identical to [`CopilotStore::error_message`].
    pub fn last_error(&self) -> Option<String> {
        self.error_message()
    }

    pub fn error_message(&self) -> Option<String> {
        let state = self.read_state();
        state
            .current()
            .and_then(|runtime| runtime.error_message.clone())
    }

    /// Set (or clear) the visible error text.
    pub fn set_error_message(&self, message: Option<&str>) {
        let mut state = self.write_state();
        state.current_mut().error_message = message.map(str::to_string);
    }

    pub fn context(&self) -> (Option<i64>, Option<i64>) {
        self.context_usage()
    }

    /// Context water line from the last `done` frame or `stats` read.
    pub fn context_usage(&self) -> (Option<i64>, Option<i64>) {
        let state = self.read_state();
        state
            .current()
            .map(|runtime| runtime.context_usage)
            .unwrap_or((None, None))
    }

    pub fn last_error_code(&self) -> Option<String> {
        let state = self.read_state();
        state
            .current()
            .and_then(|runtime| runtime.last_error_code.clone())
    }

    pub fn last_error_scope(&self) -> Option<String> {
        let state = self.read_state();
        state
            .current()
            .and_then(|runtime| runtime.last_error_scope.clone())
    }

    pub fn last_error_detail(&self) -> Option<Value> {
        let state = self.read_state();
        state
            .current()
            .and_then(|runtime| runtime.last_error_detail.clone())
    }

    /// Clear the visible error and the structured `error` frame fields.
    pub fn dismiss_error(&self) {
        let mut state = self.write_state();
        state.clear_error();
    }

    pub fn current_scope(&self) -> Option<SessionScope> {
        self.read_state().current_scope.clone()
    }

    /// The scope the sidebar shows: the confirmed current scope, else `chat`.
    pub fn selected_scope(&self) -> SessionScope {
        self.read_state().send_scope()
    }

    pub fn is_loading_history(&self) -> bool {
        self.read_state().is_loading_history
    }

    pub fn is_loading_older(&self) -> bool {
        self.read_state().is_loading_older
    }

    pub fn is_compacting(&self) -> bool {
        self.read_state().is_compacting
    }

    pub fn is_steering(&self) -> bool {
        self.read_state().is_steering
    }

    pub fn is_submitting(&self) -> bool {
        self.read_state().is_submitting()
    }

    pub fn is_scope_confirmed(&self) -> bool {
        self.read_state().is_scope_confirmed()
    }

    pub fn no_more_history(&self) -> bool {
        let state = self.read_state();
        state
            .current()
            .map(|runtime| runtime.no_more_history)
            .unwrap_or(false)
    }

    pub fn queued_steers(&self) -> Vec<String> {
        let state = self.read_state();
        state
            .current()
            .map(|runtime| runtime.queued_steers.clone())
            .unwrap_or_default()
    }

    /// Steering needs a submitted, streaming, single-lane turn on a backend that
    /// advertises the capability.
    pub fn can_steer(&self) -> bool {
        let state = self.read_state();
        state
            .active_run()
            .map(|run| run.is_streaming() && run.submitted && run.supports_steering)
            .unwrap_or(false)
    }

    pub fn ui_action_banner(&self) -> Option<(String, String)> {
        let state = self.read_state();
        state
            .current()
            .and_then(|runtime| runtime.ui_action_banner.clone())
    }

    /// Backend chosen for the next send (sidebar selection).
    pub fn selected_backend(&self) -> Option<String> {
        self.read_state().selected_backend.clone()
    }

    pub fn set_selected_backend(&self, backend: Option<&str>) {
        self.write_state().selected_backend = backend
            .filter(|value| !value.is_empty())
            .map(str::to_string);
    }

    pub fn selected_model(&self) -> Option<String> {
        self.read_state().selected_model.clone()
    }

    pub fn set_selected_model(&self, model: Option<&str>) {
        self.write_state().selected_model = model
            .filter(|value| !value.is_empty())
            .map(str::to_string);
    }

    pub fn selected_thinking_level(&self) -> String {
        self.read_state().selected_thinking_level.clone()
    }

    pub fn set_selected_thinking_level(&self, level: &str) {
        self.write_state().selected_thinking_level = level.to_string();
    }

    pub fn selected_agents(&self) -> Vec<AgentSpec> {
        self.read_state().selected_agents.clone()
    }

    pub fn set_selected_agents(&self, agents: Vec<AgentSpec>) {
        self.write_state().selected_agents = agents;
    }

    // MARK: - Draft accessors

    pub fn draft(&self) -> ComposerDraft {
        self.read_state().drafts.current()
    }

    /// Opaque identity of the live editor: every edit call must present it.
    pub fn draft_owner(&self) -> DraftOwner {
        self.read_state().drafts.owner()
    }

    pub fn last_draft_key(&self) -> Option<DraftKey> {
        self.read_state().drafts.last_key()
    }

    /// Other non-empty local drafts of this account (not the selected one).
    pub fn local_drafts(&self) -> Vec<ComposerDraft> {
        self.read_state().drafts.local_drafts()
    }

    /// Unconfirmed sends of the selected draft that are no longer in flight.
    pub fn recoverable_sends(&self) -> Vec<SendSnapshot> {
        self.read_state().drafts.recoverable()
    }

    pub fn pending_quote(&self) -> Option<SelectionQuote> {
        self.read_state().drafts.current().quote
    }

    pub fn pending_mentions(&self) -> Vec<MentionCandidate> {
        self.read_state().drafts.current().mentions
    }

    pub fn set_draft_text(&self, text: &str, owner: &DraftOwner) {
        let mut state = self.write_state();
        state.drafts.edit(owner, |draft| draft.text = text.to_string());
    }

    /// Add one attachment (bytes stay in memory). Duplicate ids are ignored.
    pub fn add_attachment(&self, attachment: crate::draft::DraftAttachment, owner: &DraftOwner) {
        let mut state = self.write_state();
        state.drafts.edit(owner, |draft| {
            if !draft.attachments.iter().any(|existing| existing.id == attachment.id) {
                draft.attachments.push(attachment);
            }
        });
    }

    pub fn remove_attachment(&self, id: &str, owner: &DraftOwner) {
        let mut state = self.write_state();
        state
            .drafts
            .edit(owner, |draft| draft.attachments.retain(|file| file.id != id));
    }

    /// Pick one mention. Refuses (with an error message) when the candidate
    /// does not belong to the confirmed scope.
    ///
    /// 拒绝一律留下可读的 error_message：空返回会让 shell 的 add_mention 无提示，
    /// 甚至弹出上一次遗留的旧错误（UX-243，review/UX-242 低-1/低-2）。
    pub fn pick_mention(&self, candidate: MentionCandidate, owner: &DraftOwner) -> bool {
        let mut state = self.write_state();
        if !state.drafts.matches_owner(owner) {
            state.set_error("草稿已变化，请重新选择要引用的材料。");
            return false;
        }
        if !state.is_scope_confirmed() {
            // 归属解析不出来时「稍后再试」是错的引导：与同文件会话归属失配口径一致（review/UX-243 低-1）。
            state.set_error("尚未确认当前归属，暂时不能引用材料，请重新选择会话或刷新列表后重试。");
            return false;
        }
        let scope = state.send_scope();
        if let Err(reason) = OutgoingBuilder::validate_mention(&candidate, &scope) {
            state.set_error(reason);
            return false;
        }
        let draft_owner = state.drafts.owner();
        state.drafts.edit(&draft_owner, |draft| {
            let duplicate = draft.mentions.iter().any(|existing| {
                existing.kind == candidate.kind
                    && existing.ref_id == candidate.ref_id
                    && existing.label == candidate.label
                    && existing.subpath == candidate.subpath
                    && existing.owner_kind == candidate.owner_kind
                    && existing.owner_id == candidate.owner_id
            });
            if !duplicate {
                draft.mentions.push(candidate);
            }
        });
        true
    }

    pub fn remove_mention(&self, index: usize, owner: &DraftOwner) {
        let mut state = self.write_state();
        state.drafts.edit(owner, |draft| {
            if index < draft.mentions.len() {
                draft.mentions.remove(index);
            }
        });
    }

    pub fn set_pending_quote(&self, quote: Option<SelectionQuote>, owner: &DraftOwner) {
        let mut state = self.write_state();
        state.drafts.edit(owner, |draft| draft.quote = quote);
    }

    /// 锁内取草稿落盘快照，返回可在锁外执行的任务（UX-109）。
    /// 只读状态：不触发写锁，避免与在途写盘任务抢锁。
    pub fn begin_flush_drafts(&self) -> Option<DraftFlushJob> {
        let state = self.read_state();
        let plan = state.drafts.begin_flush()?;
        Some(DraftFlushJob {
            state: self.state.clone(),
            gate: self.flush_gate.clone(),
            epoch: plan.epoch,
            storage: plan.storage,
            account: plan.account,
            bytes: plan.bytes,
        })
    }

    /// Write the draft archive now without holding the Store lock across disk/keyring I/O (UX-109).
    pub fn flush_drafts(&self) {
        if let Some(job) = self.begin_flush_drafts() {
            let _ = job.run();
        }
    }

    /// 锁外补投递脏快照落盘（UX-109c）：DraftBook 变更方法只 mark_dirty，
    /// 调用方释放写锁后调本方法。已绑定 runtime（生产）走 spawn_blocking，不阻塞调用线程；
    /// 无 runtime（单测）同步执行保证确定性（刻意不回退 `Handle::try_current()`，
    /// 生产正确性依赖启动时 `set_runtime_handle`，见 main.rs；review/UX-109c 低-4）。
    /// `flush_gate` + epoch latest-wins + `is_dirty` 保证与 shell 单飞路径并存时只落一份。
    fn flush_drafts_after_mutation(&self) {
        let Some(job) = self.begin_flush_drafts() else {
            return;
        };
        if let Some(handle) = self.runtime.get() {
            let handle = handle.clone();
            handle.spawn_blocking(move || {
                let _ = job.run();
            });
        } else {
            let _ = job.run();
        }
    }

    // MARK: - Selection

    /// Start a brand-new local draft in `scope`; no empty session is created.
    pub fn start_draft(&self, scope: SessionScope) {
        {
            let mut state = self.write_state();
            if !state.drafts.is_active() {
                return;
            }
            let destination = DraftDestination::Local(uuid::Uuid::new_v4().to_string());
            state.cancel_before_submission();
            state.drafts.select(destination, Some(&scope));
            state.current_scope = (scope.kind != ScopeKind::Chat).then_some(scope);
            state.reset_projection();
        }
        // 锁外补投递落盘（UX-109c）
        self.flush_drafts_after_mutation();
    }

    /// Switch to another local draft of this account.
    pub fn select_local_draft(&self, key: &DraftKey) {
        {
            let mut state = self.write_state();
            if !state.drafts.is_active()
                || !state.drafts.local_drafts().iter().any(|draft| &draft.key == key)
            {
                return;
            }
            let Some(scope) = local_scope_for(key, &state.scope_options) else {
                return;
            };
            state.cancel_before_submission();
            state
                .drafts
                .select(key.destination.clone(), Some(&scope));
            state.current_scope = (scope.kind != ScopeKind::Chat).then_some(scope);
            state.reset_projection();
        }
        // 锁外补投递落盘（UX-109c）
        self.flush_drafts_after_mutation();
    }

    // MARK: - Helpers

    fn read_state(&self) -> std::sync::RwLockReadGuard<'_, StoreState> {
        self.state.read().unwrap_or_else(|error| error.into_inner())
    }

    fn write_state(&self) -> std::sync::RwLockWriteGuard<'_, StoreState> {
        self.state.write().unwrap_or_else(|error| error.into_inner())
    }

    fn emit(&self, event: StoreEvent) {
        // UI polls snapshots; a full channel only drops a wake-up notification.
        let _ = self.events.try_send(event);
    }

    fn record_error(&self, error: crate::error::FachuanError) {
        let message = error.to_string();
        self.write_state().set_error(message.clone());
        self.emit(StoreEvent::Error(message));
    }
}

impl StoreState {
    /// Leaving a destination before its POST was sent withdraws the local turn.
    fn cancel_before_submission(&mut self) {
        let key = self.selection_key();
        let Some(runtime) = self.runs.get_mut(&key) else {
            return;
        };
        let Some(run) = runtime.turn.as_mut() else {
            return;
        };
        if !run.is_streaming() || run.submitted || run.phase == RunPhase::Creating {
            return;
        }
        let bubbles = run.bubble_ids();
        runtime.messages.retain(|message| !bubbles.contains(&message.id));
        if let Some(send_id) = run.send_id.clone() {
            self.drafts.hold(&send_id);
        }
        if let Some(run) = runtime.turn.as_mut() {
            run.stop_requested = true;
            run.phase = RunPhase::Cancelled;
        }
        self.stream_generation = self.stream_generation.wrapping_add(1);
        if let Some(handle) = self.stream_abort.take() {
            handle.abort();
        }
    }

    /// Drop per-selection UI state and re-project the runtime for the key.
    fn reset_projection(&mut self) {
        self.is_loading_history = false;
        self.is_loading_older = false;
        self.is_compacting = false;
        self.is_steering = false;
        self.background = None;
        self.folder_cache.clear();
        self.folder_requests.clear();
        let key = self.selection_key();
        self.runs.prune_local_drafts(&key);
        self.runs.project(&key);
    }
}

fn local_scope_for(key: &DraftKey, scope_options: &[ScopeOption]) -> Option<SessionScope> {
    if key.session_id().is_some() {
        return None;
    }
    let kind = key.kind?;
    if kind == ScopeKind::Chat {
        return Some(SessionScope::chat());
    }
    let ref_id = key.ref_id?;
    let option_id = format!("{}:{ref_id}", kind.origin());
    scope_options
        .iter()
        .find(|option| option.kind == kind.origin() && option.id == option_id)
        .map(|option| SessionScope {
            kind,
            ref_id: Some(ref_id),
            title: option.name.clone(),
        })
}

// MARK: - Sessions

impl CopilotStore {
    pub async fn load_sessions(&self) {
        self.refresh_sessions(true).await;
    }

    async fn refresh_sessions(&self, report_error: bool) {
        let (request, _epoch) = {
            let mut state = self.write_state();
            let request = state.next_request();
            state.sessions_request = request;
            (request, state.selection_key())
        };
        let rows = match self.api.list_sessions(200, None, None, None).await {
            Ok(rows) => rows,
            Err(error) => {
                let mut state = self.write_state();
                if state.sessions_request == request && report_error {
                    let message = state.set_error(error.to_string());
                    drop(state);
                    self.emit(StoreEvent::Error(message));
                }
                return;
            }
        };
        let mut state = self.write_state();
        if state.sessions_request != request {
            return;
        }
        state.sessions = rows.clone();
        // Runtimes whose session vanished or changed business scope lose their
        // subscription; nothing is aborted on the server for them.
        let by_id: HashMap<&str, &AgentSession> = rows
            .iter()
            .map(|session| (session.session_id.as_str(), session))
            .collect();
        state.runs.remove_where(|key| match key.session_id() {
            None => false,
            Some(id) => match by_id.get(id).and_then(|session| session.business_scope()) {
                Some(scope) => !key.matches(&scope),
                None => true,
            },
        });
        let selection = state.selection_key();
        // 归属失配时会换选草稿：记一笔，锁外补投递落盘（UX-109c）。
        let mut activated = false;
        if let Some(id) = selection.session_id().map(str::to_string) {
            if selection.kind.is_some() {
                let scope = state.selected_session().and_then(|session| session.business_scope());
                let matches = scope.as_ref().map(|scope| selection.matches(scope)) == Some(true);
                if !matches {
                    state.activate(DraftDestination::Session(id), None);
                    activated = true;
                    state.set_error("会话归属已变化或暂时无法确认，原稿已保留，请重新选择会话。");
                } else if let Some(scope) = scope {
                    state.current_scope = (scope.kind != ScopeKind::Chat).then_some(scope);
                }
            }
        }
        drop(state);
        self.emit(StoreEvent::Sessions);
        if activated {
            self.flush_drafts_after_mutation();
        }
    }

    /// Synchronous half of [`CopilotStore::select_session`]: switch the
    /// selection (and therefore [`CopilotStore::draft`]) right now so the UI
    /// can show the new draft immediately; the history load runs separately.
    pub fn begin_selection(&self, session_id: &str) -> bool {
        if session_id.is_empty() {
            return false;
        }
        {
            let mut state = self.write_state();
            if !state.drafts.is_active() {
                return false;
            }
            if state.selection_key().session_id() == Some(session_id) && state.is_streaming() {
                return false;
            }
            state.activate(DraftDestination::Session(session_id.to_string()), None);
            state.is_loading_history = true;
        }
        // 锁外补投递落盘（UX-109c）
        self.flush_drafts_after_mutation();
        self.emit(StoreEvent::Messages);
        true
    }

    pub async fn select_session(&self, session_id: &str) {
        if !self.begin_selection(session_id) {
            return;
        }
        self.finish_selection(session_id).await;
    }

    /// Async half of [`CopilotStore::select_session`]: resolve the session
    /// scope, load history, pending cards and stats for the current selection.
    pub async fn finish_selection(&self, session_id: &str) {
        if !self.sessions().iter().any(|session| session.session_id == session_id) {
            self.refresh_sessions(true).await;
        }
        let (expected, still_selected, entry_key) = {
            let state = self.read_state();
            let key = state.selection_key();
            let still = key.session_id() == Some(session_id);
            (
                state
                    .selected_session()
                    .and_then(|session| session.business_scope()),
                still,
                key,
            )
        };
        // 陈旧请求（期间用户又切了别的会话）：整条丢弃——不改选中、不清 is_loading_history
        // （review/UX-253 中-1，UX-253b）。
        if !still_selected {
            return;
        }
        let Some(expected) = expected else {
            // 无论有没有旧错都要发一次事件：清掉 is_loading_history 后 UI 必须重跑
            // refresh，否则「正在加载历史…」占位会一直停着（review/UX-252 低-1，UX-252b）。
            let mut state = self.write_state();
            // 读锁到写锁之间可能又被切走：比整 key（同 session 的归属也可能刚被确认 →
            // 换 key），只清自己的（review/UX-253b 低-1 / UX-253c 低-1）。
            if state.selection_key() != entry_key {
                return;
            }
            state.is_loading_history = false;
            if state.error_message().is_none() {
                let message = state.set_error("未能确认会话归属，请刷新列表后重新选择。");
                drop(state);
                self.emit(StoreEvent::Error(message));
            } else {
                drop(state);
                self.emit(StoreEvent::Messages);
            }
            return;
        };
        let (request, key) = {
            let mut state = self.write_state();
            let destination = DraftDestination::Session(session_id.to_string());
            state.drafts.select(destination, Some(&expected));
            state.current_scope = (expected.kind != ScopeKind::Chat).then_some(expected.clone());
            let key = state.selection_key();
            let request = state.next_request();
            state.runs.project(&key).history_request = request;
            (request, key)
        };
        // 锁外补投递落盘（UX-109c）
        self.flush_drafts_after_mutation();
        let rows = match self.api.fetch_history(session_id, 200, None).await {
            Ok(rows) => rows,
            Err(error) => {
                let mut state = self.write_state();
                // 陈旧响应（期间又切了会话）：丢弃，别清当前选择的 loading（UX-253b）。
                if state.selection_key() != key {
                    return;
                }
                // 同一会话被重选（两颗请求在途）：旧响应失败也别清 loading / 别报错，
                // 等最新那次收尾（UX-253d，review/UX-253c 中-1）。
                if state
                    .runs
                    .get(&key)
                    .is_some_and(|runtime| runtime.history_request != request)
                {
                    return;
                }
                state.is_loading_history = false;
                let message = state.set_error(error.to_string());
                drop(state);
                self.emit(StoreEvent::Error(message));
                return;
            }
        };
        let applied = {
            let mut state = self.write_state();
            // 陈旧响应：期间又切了会话（selection_key 已变）→ 整条丢弃，别清当前选择的
            // is_loading_history，也别把消息写进别的会话（UX-253b，review/UX-253 中-1）。
            if state.selection_key() != key {
                return;
            }
            // 同一会话被重选/双击（两颗请求在途，history_request 已前进）：等最新那次收尾再清
            // loading，别被先到的旧响应清掉——否则占位还在、按钮却已恢复可发（UX-253c）。
            if state
                .runs
                .get(&key)
                .is_some_and(|runtime| runtime.history_request != request)
            {
                return;
            }
            state.is_loading_history = false;
            // The scope may have changed while the history was in flight; a
            // same-named contract is not the original case.
            let current_scope = state.selected_session().and_then(|session| session.business_scope());
            let same_scope = current_scope
                .as_ref()
                .map(|scope| scope.kind == expected.kind && scope.ref_id == expected.ref_id)
                == Some(true);
            if !same_scope {
                let message = state.set_error("会话归属已变化，请重新选择会话。");
                drop(state);
                self.emit(StoreEvent::Error(message));
                return;
            }
            let session = state.selected_session().cloned();
            let runtime = state.runs.project(&key);
            if runtime.history_request != request {
                return;
            }
            let is_streaming = runtime.turn.as_ref().map(|run| run.is_streaming()) == Some(true);
            if !is_streaming {
                runtime.messages = transcript_reconciler::merge(
                    &runtime.messages,
                    &rows,
                    ReconcilerPage::Latest,
                    &runtime.superseded,
                );
                if rows.len() < 200 {
                    runtime.no_more_history = true;
                }
            }
            if state.selected_model.as_deref().unwrap_or("").is_empty() {
                if let Some(session) = &session {
                    if !session.llm_model.is_empty() {
                        state.selected_model = Some(session.llm_model.clone());
                    }
                }
            }
            if state.selected_backend.as_deref().unwrap_or("").is_empty() {
                if let Some(session) = &session {
                    if !session.agent_kind.is_empty() {
                        state.selected_backend = Some(session.agent_kind.clone());
                    }
                }
            }
            true
        };
        if applied {
            self.emit(StoreEvent::Messages);
        }
        self.load_pending().await;
        self.refresh_stats().await;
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
            Ok(updated) => {
                let updated_id = if updated.session_id.is_empty() {
                    session_id.to_string()
                } else {
                    updated.session_id.clone()
                };
                {
                    let mut state = self.write_state();
                    // Renaming only confirms the title; it must not overwrite a
                    // concurrently refreshed scope or task state.
                    if let Some(existing) = state
                        .sessions
                        .iter_mut()
                        .find(|existing| existing.session_id == updated_id)
                    {
                        existing.title = updated.title;
                    }
                }
                self.emit(StoreEvent::Sessions);
            }
            Err(error) => self.record_error(error),
        }
    }

    pub async fn delete_session(&self, session_id: &str) {
        {
            let state = self.read_state();
            if !state.drafts.is_active() {
                return;
            }
            let task_state = state
                .sessions
                .iter()
                .find(|session| session.session_id == session_id)
                .and_then(|session| session.task_state.clone());
            let running = state
                .runs
                .active_key()
                .and_then(|key| key.session_id())
                == Some(session_id);
            let submitting = state.drafts.has_submission_for_session(session_id);
            if running || matches!(task_state.as_deref(), Some("queued") | Some("running")) || submitting {
                let message = "该会话正在运行，请先明确停止或等待完成后再删除。".to_string();
                let mut state = self.write_state();
                state.set_error(message.clone());
                drop(state);
                self.emit(StoreEvent::Error(message));
                return;
            }
        }
        match self.api.delete_session(session_id).await {
            Ok(count) => {
                if count <= 0 {
                    let mut state = self.write_state();
                    let message = state.set_error("未确认删除，草稿已保留。");
                    drop(state);
                    self.emit(StoreEvent::Error(message));
                    return;
                }
                let was_active = {
                    let mut state = self.write_state();
                    state
                        .sessions
                        .retain(|existing| existing.session_id != session_id);
                    let active = state.selection_key().session_id() == Some(session_id);
                    if active {
                        state.activate(
                            DraftDestination::Local(uuid::Uuid::new_v4().to_string()),
                            Some(&SessionScope::chat()),
                        );
                    }
                    state
                        .runs
                        .remove_where(|key| key.session_id() == Some(session_id));
                    state.drafts.discard_session(session_id);
                    active
                };
                // 锁外补投递落盘（UX-109c）
                self.flush_drafts_after_mutation();
                self.emit(StoreEvent::Sessions);
                if was_active {
                    self.emit(StoreEvent::Messages);
                }
            }
            Err(error) => self.record_error(error),
        }
    }

    // MARK: - Domain supplement loads

    /// "What else is running in this session" — enrichment only: failures stay
    /// silent and a late answer for a previous selection is dropped.
    pub async fn refresh_background(&self) {
        let Some(session_id) = self.active_session_id() else {
            return;
        };
        if !self.is_scope_confirmed() {
            return;
        }
        let request = self.write_state().next_request();
        if let Ok(result) = self.api.fetch_background(&session_id).await {
            let mut state = self.write_state();
                if result.session_id == session_id
                && state.selection_key().session_id() == Some(session_id.as_str())
                && state.selection_key().kind.is_some()
            {
                state.background = Some(result);
            }
            let _ = request;
        }
    }

    pub async fn load_scope_options(&self) {
        if let Ok(rows) = self.api.fetch_scope_options().await {
            let mut state = self.write_state();
            if state.drafts.is_active() {
                state.scope_options = rows;
            }
        }
    }

    pub async fn load_skills(&self) {
        if let Ok(rows) = self.api.fetch_skills().await {
            let mut state = self.write_state();
            if state.drafts.is_active() {
                state.skills = rows;
            }
        }
    }

    pub async fn toggle_skill(&self, key: &str, enabled: bool) {
        match self.api.toggle_skill(key, enabled).await {
            Ok(receipt) => {
                let mut state = self.write_state();
                if let Some(skill) = state.skills.iter_mut().find(|skill| skill.key == key) {
                    skill.enabled = receipt.enabled;
                }
            }
            Err(error) => self.record_error(error),
        }
    }

    /// 新建技能：成功后直接入列表（不重拉全量），回执交给调用方。
    pub async fn create_skill(&self, payload: SkillCreateRequest) -> Option<SkillOut> {
        match self.api.create_skill(&payload).await {
            Ok(skill) => {
                {
                    let mut state = self.write_state();
                    if let Some(existing) = state
                        .skills
                        .iter_mut()
                        .find(|item| item.key == skill.key)
                    {
                        *existing = skill.clone();
                    } else {
                        state.skills.push(skill.clone());
                    }
                }
                Some(skill)
            }
            Err(error) => {
                self.record_error(error);
                None
            }
        }
    }

    /// 删除技能：后端确认后才从列表摸掉。
    pub async fn delete_skill(&self, key: &str) {
        match self.api.delete_skill(key).await {
            Ok(()) => {
                self.write_state().skills.retain(|skill| skill.key != key);
            }
            Err(error) => self.record_error(error),
        }
    }

    // MARK: - External MCP servers / global approval mode

    pub fn mcp_servers(&self) -> McpServerListOut {
        self.read_state().mcp_servers.clone()
    }

    pub async fn load_mcp_servers(&self) {
        match self.api.fetch_mcp_servers().await {
            Ok(list) => self.write_state().mcp_servers = list,
            Err(error) => self.record_error(error),
        }
    }

    pub async fn create_mcp_server(
        &self,
        payload: McpServerCreateRequest,
    ) -> Option<ExternalMcpServerOut> {
        match self.api.create_mcp_server(&payload).await {
            Ok(server) => {
                self.write_state().mcp_servers.upsert(server.clone());
                Some(server)
            }
            Err(error) => {
                self.record_error(error);
                None
            }
        }
    }

    pub async fn update_mcp_server(
        &self,
        id: &str,
        payload: McpServerUpdateRequest,
    ) -> Option<ExternalMcpServerOut> {
        match self.api.update_mcp_server(id, &payload).await {
            Ok(server) => {
                self.write_state().mcp_servers.upsert(server.clone());
                Some(server)
            }
            Err(error) => {
                self.record_error(error);
                None
            }
        }
    }

    pub async fn toggle_mcp_server(&self, id: &str, enabled: bool) {
        match self.api.toggle_mcp_server(id, enabled).await {
            Ok(server) => self.write_state().mcp_servers.upsert(server),
            Err(error) => self.record_error(error),
        }
    }

    /// 拨测成功后把刷新的工具数 / 探活状态写回列表，回执交给调用方提示。
    pub async fn probe_mcp_server(&self, id: &str) -> Option<McpServerProbeOut> {
        match self.api.probe_mcp_server(id).await {
            Ok(probe) => {
                if !probe.server.id.is_empty() {
                    self.write_state().mcp_servers.upsert(probe.server.clone());
                }
                Some(probe)
            }
            Err(error) => {
                self.record_error(error);
                None
            }
        }
    }

    pub async fn delete_mcp_server(&self, id: &str) {
        match self.api.delete_mcp_server(id).await {
            Ok(()) => self.write_state().mcp_servers.remove(id),
            Err(error) => self.record_error(error),
        }
    }

    pub fn global_approval_mode(&self) -> GlobalApprovalModeOut {
        self.read_state().global_approval_mode.clone()
    }

    pub async fn load_global_approval_mode(&self) {
        match self.api.fetch_global_approval_mode().await {
            Ok(mode) => self.write_state().global_approval_mode = mode,
            Err(error) => self.record_error(error),
        }
    }

    /// 切换全局审批模式：以后端回执为准写回（不乐观改本地）。
    pub async fn set_global_approval_mode(&self, mode: GlobalApprovalMode) {
        match self.api.set_global_approval_mode(&mode).await {
            Ok(saved) => self.write_state().global_approval_mode = saved,
            Err(error) => self.record_error(error),
        }
    }

    // MARK: - Local device tools (MAC-15)

    /// 壳层注入用户显式授权的本机参考目录；传 `None` = 收回授权，之后的请求一律 `denied`。
    pub fn set_device_tool_scope(&self, scope: Option<LocalDeviceToolScope>) {
        self.write_state().device_tool_scope = scope;
    }

    pub fn device_tool_scope_name(&self) -> Option<String> {
        self.read_state()
            .device_tool_scope
            .as_ref()
            .map(|scope| scope.display_name.clone())
    }

    /// 待确认的本机工具请求（按到达顺序；确认条一次展示一条）。
    pub fn device_tool_pending(&self) -> Vec<PendingDeviceToolCall> {
        self.read_state().device_tool_pending.clone()
    }

    /// 律师对一次本地工具请求的显式决定：拒绝 → 回执 `denied`；允许 → 在已授权目录内
    /// 执行白名单工具，然后把结果 POST 回后端唤醒当前轮次。未授权目录同样 `denied`
    /// （fail-closed，不猜路径）。
    pub async fn resolve_device_tool_call(&self, call_id: &str, allow: bool) {
        let (pending, scope) = {
            let mut state = self.write_state();
            let scope = state.device_tool_scope.clone();
            let Some(index) = state
                .device_tool_pending
                .iter()
                .position(|item| item.call_id == call_id)
            else {
                return;
            };
            let pending = state.device_tool_pending.remove(index);
            (pending, scope)
        };
        // 白名单工具会做同步文件 I/O（列目录 / grep，受总字节预算约束）：放到
        // spawn_blocking 里跑，避免在 tokio worker 线程上阻塞整个运行时。
        let result = if !allow {
            LocalDeviceToolExecutor::denied_result(&pending.request, "律师已拒绝本次本地工具执行")
        } else if let Some(scope) = scope {
            let request = pending.request.clone();
            match tokio::task::spawn_blocking(move || {
                LocalDeviceToolExecutor::execute(&request, &scope)
            })
            .await
            {
                Ok(result) => result,
                Err(_) => LocalDeviceToolExecutor::denied_result(
                    &pending.request,
                    "本地工具执行线程异常退出",
                ),
            }
        } else {
            LocalDeviceToolExecutor::denied_result(
                &pending.request,
                "尚未授权本机参考目录，已拒绝本地工具执行",
            )
        };
        // 待确认队列变了：复用 Approvals 事件，不新增 StoreEvent 变体（壳层穷举匹配）。
        self.emit(StoreEvent::Approvals);
        self.submit_device_tool_result(result, &pending.session_id).await;
    }

    /// 回执送达后端的收尾：拒绝/送达失败只在当前会话上提示，不打断其他会话。
    async fn submit_device_tool_result(
        &self,
        result: crate::device_tool::LocalDeviceToolResult,
        session_id: &str,
    ) {
        match self.api.submit_device_tool_result(&result).await {
            Ok(receipt) => {
                if receipt.accepted {
                    return;
                }
                let message = receipt.error.unwrap_or_default().trim().to_string();
                let message = if message.is_empty() {
                    "本地工具结果未被服务端接受".to_string()
                } else {
                    message
                };
                self.set_device_tool_error(session_id, message);
            }
            Err(error) => self.set_device_tool_error(session_id, error.to_string()),
        }
    }

    fn set_device_tool_error(&self, session_id: &str, message: String) {
        let mut state = self.write_state();
        if state.active_session_id().as_deref() != Some(session_id) {
            return;
        }
        state.set_error(message.clone());
        drop(state);
        self.emit(StoreEvent::Error(message));
    }

    pub async fn load_usage(&self, days: i32) {
        if let Ok(summary) = self.api.fetch_usage(days).await {
            let mut state = self.write_state();
            if state.drafts.is_active() {
                state.usage = Some(summary);
            }
        }
    }

    /// Browse one level of the bound folder. `None` when the selection moved on
    /// or the scope is not a contract/case.
    pub async fn load_folder_entries(
        &self,
        scope: &SessionScope,
        subpath: &str,
    ) -> Option<FolderEntries> {
        let request = {
            let mut state = self.write_state();
            if !state.is_scope_confirmed() || !state.selection_key().matches(scope) {
                return None;
            }
            if scope.kind == ScopeKind::Chat {
                return None;
            }
            let request = state.next_request();
            let key = folder_cache_key(scope, subpath);
            state.folder_requests.insert(key, request);
            request
        };
        let result = self.api.fetch_folder_entries(scope, subpath).await.ok();
        let state = self.read_state();
        let key = folder_cache_key(scope, subpath);
        if state.folder_requests.get(&key) != Some(&request)
            || !state.drafts.is_active()
            || !state.selection_key().matches(scope)
        {
            return None;
        }
        result
    }

    /// Aggregated file rows of the bound folder (root plus its first six
    /// subfolders), cached for the lifetime of this selection.
    pub async fn load_scope_folder_rows(&self, scope: &SessionScope) -> Vec<FolderFileEntry> {
        let (request, cache_key) = {
            let mut state = self.write_state();
            if !state.is_scope_confirmed()
                || !state.selection_key().matches(scope)
                || scope.kind == ScopeKind::Chat
            {
                return Vec::new();
            }
            let cache_key = format!("row:{}:{}", scope.origin(), scope.ref_id.unwrap_or(0));
            if let Some(cached) = state.folder_cache.get(&cache_key) {
                return cached.clone();
            }
            let request = state.next_request();
            state.folder_requests.insert(cache_key.clone(), request);
            (request, cache_key)
        };
        let Ok(root) = self.api.fetch_folder_entries(scope, "").await else {
            return Vec::new();
        };
        if !root.browsable {
            return Vec::new();
        }
        let mut rows = root.files.clone();
        for folder in root.folders.iter().take(6) {
            let child = self.api.fetch_folder_entries(scope, &folder.subpath).await;
            let state = self.read_state();
            if state.folder_requests.get(&cache_key) != Some(&request)
                || !state.drafts.is_active()
                || !state.selection_key().matches(scope)
            {
                return Vec::new();
            }
            drop(state);
            if let Ok(child) = child {
                if child.browsable {
                    rows.extend(child.files);
                }
            }
        }
        let mut state = self.write_state();
        if state.folder_requests.get(&cache_key) == Some(&request) {
            state.folder_cache.insert(cache_key, rows.clone());
        }
        rows
    }

    async fn search(&self, query: &str) -> Option<GlobalSearchResult> {
        let trimmed = query.trim();
        if trimmed.is_empty() || !self.read_state().drafts.is_active() {
            return None;
        }
        let request = {
            let mut state = self.write_state();
            let request = state.next_request();
            state.search_request = request;
            request
        };
        let result = self.api.global_search(trimmed, 5).await.ok()?;
        let state = self.read_state();
        if state.search_request != request || !state.drafts.is_active() {
            return None;
        }
        Some(result)
    }

    pub async fn global_search(&self, query: &str) -> Vec<SearchResultItem> {
        let Some(result) = self.search(query).await else {
            return Vec::new();
        };
        let mut rows = result.cases;
        rows.extend(result.contracts);
        rows
    }

    pub async fn global_search_candidates(&self, query: &str) -> Vec<MentionCandidate> {
        let Some(result) = self.search(query).await else {
            return Vec::new();
        };
        let mut out = Vec::new();
        for item in result.cases {
            out.push(MentionCandidate {
                kind: "case".to_string(),
                ref_id: Some(item.id),
                label: item.title,
                sublabel: Some(item.subtitle),
                subpath: Some(".".to_string()),
                owner_kind: "case".to_string(),
                owner_id: item.id,
            });
        }
        for item in result.contracts {
            out.push(MentionCandidate {
                kind: "contract".to_string(),
                ref_id: Some(item.id),
                label: item.title,
                sublabel: Some(item.subtitle),
                subpath: Some(".".to_string()),
                owner_kind: "contract".to_string(),
                owner_id: item.id,
            });
        }
        out
    }

    // MARK: - Backends / stats / rating

    pub async fn load_backends(&self) {
        match self.api.fetch_backends().await {
            Ok(rows) => {
                // `StoreEvent` has no Backends variant; callers read `backends()`
                // after the await.
                let mut state = self.write_state();
                state.backends = rows;
                if state.selected_backend.is_none() {
                    let first = state
                        .backends
                        .iter()
                        .find(|backend| backend.available)
                        .or_else(|| state.backends.first())
                        .map(|backend| (backend.kind.clone(), backend.default_model.clone()));
                    if let Some((kind, default_model)) = first {
                        state.selected_backend = Some(kind);
                        state.selected_model = default_model;
                    }
                }
            }
            Err(error) => self.record_error(error),
        }
    }

    pub async fn refresh_stats(&self) {
        let Some(session_id) = self.active_session_id() else {
            return;
        };
        if self.is_streaming() {
            return;
        }
        match self.api.session_stats(&session_id).await {
            Ok(stats) => {
                let applied = {
                    let mut state = self.write_state();
                    if state.selection_key().session_id() == Some(session_id.as_str())
                        && !state.is_streaming()
                    {
                        state.current_mut().context_usage =
                            (stats.context_used_tokens, stats.context_total_tokens);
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
        let session_id = {
            let state = self.read_state();
            if state.is_compacting || state.is_streaming() {
                return;
            }
            match state.selection_key().session_id() {
                Some(id) => id.to_string(),
                None => return,
            }
        };
        self.write_state().is_compacting = true;
        // 通知 UI 进入「正在压缩上下文…」（对齐 Apple isCompacting，UX-254）：锁外发一次
        // Messages 让 composer 重跑 refresh_context。
        self.emit(StoreEvent::Messages);
        let result = self.api.compact(&session_id).await;
        let mut state = self.write_state();
        // 只清自己的标志：用户可能已切到别的会话并开始了新的压缩，无条件清零会把
        // 那个会话的「正在压缩上下文…」提前抹掉（review/UX-254 低-3）。
        if state.selection_key().session_id() == Some(session_id.as_str()) {
            state.is_compacting = false;
        }
        match result {
            Ok(receipt) => {
                if receipt.compacted {
                    if state.selection_key().session_id() == Some(session_id.as_str()) {
                        let runtime = state.current_mut();
                        if receipt.context_used_tokens.is_some() {
                            runtime.context_usage.0 = receipt.context_used_tokens;
                        }
                        if receipt.context_total_tokens.is_some() {
                            runtime.context_usage.1 = receipt.context_total_tokens;
                        }
                        drop(state);
                        self.emit(StoreEvent::Messages);
                    } else {
                        // 压缩完成但用户已切走：本分支不动 is_compacting（它属于另一个会话，
                        // 切走时 reset_projection 已清；当前会话若有压缩在途更不能被清），
                        // 只补一次幂等 Messages 刷新（UX-254/UX-254c）。
                        drop(state);
                        self.emit(StoreEvent::Messages);
                    }
                } else {
                    let message = state.set_error("会话还没有对话历史，无需压缩");
                    drop(state);
                    self.emit(StoreEvent::Error(message));
                }
            }
            Err(error) => {
                let message = error.to_string();
                state.set_error(message.clone());
                drop(state);
                self.emit(StoreEvent::Error(message));
            }
        }
    }

    pub async fn rate(&self, message_id: i64, rating: &str) {
        match self.api.rate_message(message_id, rating).await {
            Ok(_) => {
                {
                    let mut state = self.write_state();
                    let runtime = state.current_mut();
                    if let Some(message) = runtime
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

    // MARK: - Pending cards

    pub async fn load_pending(&self) {
        let Some(session_id) = self.active_session_id() else {
            return;
        };
        self.refresh_pending(&session_id).await;
    }

    /// Merge the pending snapshot into the runtime, dropping cards already
    /// decided/answered locally so a late snapshot cannot resurrect them.
    async fn refresh_pending(&self, session_id: &str) {
        let (approvals, questions) = futures_util::join!(
            self.api.pending_approvals(),
            self.api.pending_questions()
        );
        let mut state = self.write_state();
        if state.selection_key().session_id() != Some(session_id) {
            return;
        }
        let runtime = state.current_mut();
        if let Ok(rows) = approvals {
            for item in rows {
                if item.session_id.as_deref() != Some(session_id) {
                    continue;
                }
                if runtime.decided.contains(&item.approval_id) {
                    continue;
                }
                if !runtime
                    .approvals
                    .iter()
                    .any(|existing| existing.approval_id == item.approval_id)
                {
                    runtime.approvals.push(item);
                }
            }
        }
        if let Ok(rows) = questions {
            for item in rows {
                if item.session_id != session_id {
                    continue;
                }
                if runtime.answered.contains(&item.question_id) {
                    continue;
                }
                if !runtime
                    .questions
                    .iter()
                    .any(|existing| existing.question_id == item.question_id)
                {
                    runtime.questions.push(item);
                }
            }
        }
        drop(state);
        self.emit(StoreEvent::Approvals);
        self.emit(StoreEvent::Questions);
    }

    pub async fn approve(&self, approval_id: &str, approved: bool, reason: &str) {
        match self.api.decide_approval(approval_id, approved, reason).await {
            Ok(result) => {
                if result.success {
                    {
                        let mut state = self.write_state();
                        let runtime = state.current_mut();
                        runtime.decided.insert(approval_id.to_string());
                        runtime
                            .approvals
                            .retain(|approval| approval.approval_id != approval_id);
                    }
                    self.emit(StoreEvent::Approvals);
                }
                if let Some(error) = result.error.filter(|value| !value.is_empty()) {
                    self.emit(StoreEvent::Error(error.clone()));
                    self.write_state().set_error(error);
                }
            }
            Err(error) => self.record_error(error),
        }
    }

    pub async fn answer(&self, question_id: &str, answers: Vec<QuestionAnswerItem>, skipped: bool) {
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
                        let runtime = state.current_mut();
                        runtime.answered.insert(question_id.to_string());
                        runtime
                            .questions
                            .retain(|question| question.question_id != question_id);
                    }
                    self.emit(StoreEvent::Questions);
                    if let Some(note) = receipt.note.filter(|value| !value.is_empty()) {
                        self.emit(StoreEvent::Error(note.clone()));
                        self.write_state().set_error(note);
                    }
                } else if let Some(error) = receipt.error.filter(|value| !value.is_empty()) {
                    self.emit(StoreEvent::Error(error.clone()));
                    self.write_state().set_error(error);
                } else if !accepted {
                    let message = "答案未被接受".to_string();
                    self.write_state().set_error(message.clone());
                    self.emit(StoreEvent::Error(message));
                }
            }
            Err(error) => self.record_error(error),
        }
    }

    /// The app-level monitor already decided/answered a card: drop it here too.
    pub fn mark_pending_handled(&self, kind: PendingKind, item_id: &str, session_id: Option<&str>) {
        let mut state = self.write_state();
        if let Some(session_id) = session_id {
            if state.selection_key().session_id() != Some(session_id) {
                return;
            }
        }
        let runtime = state.current_mut();
        match kind {
            PendingKind::Approval => {
                runtime.decided.insert(item_id.to_string());
                runtime
                    .approvals
                    .retain(|approval| approval.approval_id != item_id);
            }
            PendingKind::Question => {
                runtime.answered.insert(item_id.to_string());
                runtime
                    .questions
                    .retain(|question| question.question_id != item_id);
            }
        }
    }
}

// MARK: - The send pipeline

impl StoreState {
    fn error_message(&self) -> Option<String> {
        self.current()
            .and_then(|runtime| runtime.error_message.clone())
    }

    /// Switch the selection: withdraw a not-yet-submitted turn, move the draft
    /// book, and reset the per-selection projection.
    fn activate(&mut self, destination: DraftDestination, scope: Option<&SessionScope>) {
        self.cancel_before_submission();
        self.drafts.select(destination, scope);
        self.current_scope = scope
            .filter(|scope| scope.kind != ScopeKind::Chat)
            .cloned();
        self.reset_projection();
    }
}

impl CopilotStore {
    /// Freeze what the user is asking to send right now.
    pub fn intent(&self, mode: Option<SendMode>) -> SendIntent {
        let state = self.read_state();
        let draft = state.drafts.current();
        let owner = state.drafts.owner();
        SendIntent {
            owner,
            revision: draft.revision,
            mode: mode.unwrap_or(draft.send_mode),
            target_run: state.active_run_token(),
        }
    }

    /// Put `text` into the draft unless another, different draft is there.
    fn prepare_input(&self, text: &str, attachments: &[crate::draft::DraftAttachment]) -> bool {
        let mut state = self.write_state();
        if !state.drafts.is_active() {
            return false;
        }
        let draft = state.drafts.current();
        let text_conflict = !draft.text.is_empty() && draft.text != text;
        let attachments_conflict = !attachments.is_empty()
            && !draft.attachments.is_empty()
            && draft.attachments != attachments;
        if text_conflict || attachments_conflict {
            let message = state.set_error("当前已有另一份草稿，请先确认要发送的内容。");
            drop(state);
            self.emit(StoreEvent::Error(message));
            return false;
        }
        let owner = state.drafts.owner();
        state.drafts.edit(&owner, |draft| draft.text = text.to_string());
        for attachment in attachments {
            state.drafts.edit(&owner, |draft| {
                if !draft.attachments.iter().any(|file| file.id == attachment.id) {
                    draft.attachments.push(attachment.clone());
                }
            });
        }
        true
    }

    fn check_destination(&self, state: &StoreState) -> Result<(), String> {
        if state.is_loading_history || !state.is_scope_confirmed() {
            return Err("正在确认归属，草稿已保留。".to_string());
        }
        if let Some(session) = state.selected_session() {
            if session.status == "archived" {
                return Err("会话已归档，不能发送。草稿已保留。".to_string());
            }
        }
        Ok(())
    }

    fn check_run_slot(&self, state: &StoreState) -> Result<(), String> {
        if let Some(active_key) = state.runs.active_key() {
            let phase = state.runs.active_phase();
            if phase == Some(RunPhase::Stopping) {
                return Err("正在停止上一轮，请稍候。".to_string());
            }
            if *active_key == state.selection_key() {
                return Err("请等待当前回答完成。".to_string());
            }
            return Err("另一个会话正在回答，请先等它完成或返回该会话停止。".to_string());
        }
        match state.active_run().map(|run| run.phase) {
            Some(RunPhase::CreationUnknown) => {
                return Err("请先核对会话列表，避免重复创建。".to_string())
            }
            Some(RunPhase::StopUnknown) => {
                return Err("停止结果尚未确认，请先核对状态。".to_string())
            }
            Some(RunPhase::Reconciling) => return Err("正在核对上一轮，请稍候。".to_string()),
            _ => {}
        }
        Ok(())
    }

    /// Full validation of one send intent. Reports the reason on the runtime.
    fn validate_intent(&self, intent: &SendIntent) -> bool {
        let mut state = self.write_state();
        let result = (|| -> Result<(), String> {
            // owner 失配也写可读原因：保证「校验失败必有本次的 error_message」，
            // shell 不必靠文本比对猜哪条错是本次写的（UX-249e，review/UX-249d 中-1）。
            if !state.drafts.matches_owner(&intent.owner) {
                return Err("草稿已变化，请重新预览。".to_string());
            }
            let draft = state.drafts.current();
            if intent.revision != draft.revision {
                return Err("草稿已更改，请重新确认。".to_string());
            }
            self.check_destination(&state)?;
            if state.is_submitting() {
                return Err("正在处理上一次操作，请稍候。".to_string());
            }
            let scope = state.send_scope();
            OutgoingBuilder::validate(&draft, intent.mode, &scope)?;
            match intent.mode {
                SendMode::Message => {
                    self.check_run_slot(&state)?;
                    let specs = state.agent_specs();
                    if specs.len() > MAX_ANSWER_AGENTS {
                        return Err(format!(
                            "最多同时选择 {MAX_ANSWER_AGENTS} 栏回答（当前 {} 栏），请先减少参与者。",
                            specs.len()
                        ));
                    }
                    let mut kinds: Vec<&str> = specs.iter().map(|spec| spec.kind.as_str()).collect();
                    kinds.sort_unstable();
                    let unique = {
                        let mut deduped = kinds.clone();
                        deduped.dedup();
                        deduped.len() == kinds.len()
                    };
                    if !unique || kinds.iter().any(|kind| kind.is_empty()) {
                        return Err("请选择不同的可用后端，避免多栏回答无法区分。".to_string());
                    }
                    Ok(())
                }
                SendMode::Background => {
                    if state.is_streaming()
                        || !state.selected_agents.is_empty()
                        || !state.selected_thinking_level.is_empty()
                    {
                        return Err("后台任务不支持当前运行或指定模型配置，请改为普通发送。".to_string());
                    }
                    Ok(())
                }
                SendMode::Steer | SendMode::FollowUp => {
                    let target = intent.target_run.as_deref();
                    let active = state.active_run_token();
                    if target.is_none() || target != active.as_deref() || !self_can_steer(&state)
                        || state.is_steering
                    {
                        return Err("本轮已结束或不支持排队，草稿已保留。".to_string());
                    }
                    Ok(())
                }
            }
        })();
        match result {
            Ok(()) => true,
            Err(reason) => {
                state.set_error(reason);
                false
            }
        }
    }

    fn preview_with_key(
        &self,
        intent: SendIntent,
        idempotency_key: Option<String>,
    ) -> Option<SendSnapshot> {
        if !self.validate_intent(&intent) {
            return None;
        }
        let state = self.read_state();
        let draft = state.drafts.current();
        let scope = state.send_scope();
        let agents = state.agent_specs();
        // An upload that failed before submission may resume the same send: the
        // snapshot id, idempotency key and already-uploaded receipts are reused.
        let resume = state.active_run().filter(|run| {
            run.phase == RunPhase::Retryable
                && !run.submitted
                && intent.mode == SendMode::Message
                && run.agents == agents
                && run.scope == scope
        });
        let id = resume.and_then(|run| run.send_id.clone());
        let key = resume
            .and_then(|run| run.idempotency_key.clone())
            .or(idempotency_key);
        Some(SendSnapshot::new(
            intent,
            draft,
            scope,
            agents,
            id,
            key,
        ))
    }

    /// Freeze a preview of `intent`; `None` (with an error message) when the
    /// intent is not valid right now.
    pub fn preview_send(&self, intent: SendIntent) -> Option<SendSnapshot> {
        self.preview_with_key(intent, None)
    }

    /// Preview and immediately submit.
    pub fn submit_send(&self, intent: SendIntent) -> bool {
        let Some(snapshot) = self.preview_with_key(intent, None) else {
            return false;
        };
        self.start_send(snapshot);
        true
    }

    /// Submit a previously previewed snapshot. Refuses when anything the user
    /// saw has changed since the preview.
    pub fn confirm_send(&self, snapshot: &SendSnapshot) -> bool {
        if !self.validate_intent(&snapshot.intent) {
            return false;
        }
        {
            let mut state = self.write_state();
            let draft = state.drafts.current();
            let agents = state.agent_specs();
            let scope = state.send_scope();
            if snapshot.draft != draft || snapshot.agents != agents || snapshot.scope != scope {
                let message = state.set_error("内容、归属或模型已更改，请重新预览。");
                drop(state);
                self.emit(StoreEvent::Error(message));
                return false;
            }
        }
        self.start_send(snapshot.clone());
        true
    }

    /// Put an unconfirmed send back into an empty editor.
    pub fn restore_send(&self, id: &str, owner: &DraftOwner) {
        {
            let mut state = self.write_state();
            if !state.drafts.matches_owner(owner) {
                return;
            }
            if !state.drafts.current().is_empty() {
                let message = state.set_error("输入框已有新稿，请先处理新稿，再恢复上一稿。");
                drop(state);
                self.emit(StoreEvent::Error(message));
                return;
            }
            state.drafts.recover(id);
        }
        // 锁外补投递落盘（UX-109c）
        self.flush_drafts_after_mutation();
    }

    /// Legacy entry point: send `text` on the selected session.
    pub async fn send(&self, text: String, agents: Vec<AgentSpec>) -> bool {
        self.send_with_idempotency_key(text, agents, None).await
    }

    /// Same as `send`, with an optional caller-provided idempotency key.
    ///
    /// Still requires a selected session (legacy contract); the full draft flow
    /// ([`CopilotStore::submit_send`]) is the one that creates sessions.
    pub async fn send_with_idempotency_key(
        &self,
        text: String,
        agents: Vec<AgentSpec>,
        idempotency_key: Option<String>,
    ) -> bool {
        if self.active_session_id().is_none() || self.is_streaming() {
            return false;
        }
        if text.trim().is_empty() {
            return false;
        }
        if !agents.is_empty() {
            self.write_state().selected_agents = agents;
        }
        if !self.prepare_input(&text, &[]) {
            return false;
        }
        let intent = self.intent(Some(SendMode::Message));
        let Some(snapshot) = self.preview_with_key(intent, idempotency_key) else {
            return false;
        };
        self.start_send(snapshot);
        true
    }

    /// Stage the snapshot, append the bubbles and launch the network task.
    fn start_send(&self, snapshot: SendSnapshot) {
        self.dismiss_error();
        let (generation, key, run_id, spawned) = {
            let mut state = self.write_state();
            let key = state.selection_key();
            state.stream_generation = state.stream_generation.wrapping_add(1);
            let generation = state.stream_generation;
            if let Some(handle) = state.stream_abort.take() {
                handle.abort();
            }
            state.drafts.stage(&snapshot);
            let supports_steering = state.supports_steering(&snapshot.agents);
            let StoreState { drafts: _, runs, .. } = &mut *state;
            let previous = runs
                .project(&key)
                .turn
                .clone()
                .filter(|prior| prior.send_id == Some(snapshot.id.clone()));
            let run = SessionRun::new(&snapshot, previous.as_ref(), supports_steering);
            let run_id = run.id.clone();
            let bubbles = run.bubble_ids();
            // A retryable placeholder holds no content: re-submitting must not
            // add a second copy of the question.
            if previous.is_some() {
                let runtime = runs.project(&key);
                runtime
                    .messages
                    .retain(|message| !bubbles.contains(&message.id) || message.server_id.is_some());
            }
            runs.begin(&key, run);
            let runtime = runs.project(&key);
            let run = runtime.turn.as_ref().expect("just begun");
            if let (Some(user_id), Some(local_turn)) = (run.user_id.clone(), Some(run.id.clone())) {
                let mut message =
                    Transcript::user_bubble(&user_id, &OutgoingBuilder::base(&snapshot));
                message.local_turn = Some(local_turn);
                runtime.messages.push(message);
            }
            let lanes: Vec<(String, Option<AgentSpec>)> = if run.multi() {
                run.agents
                    .iter()
                    .map(|spec| (spec.kind.clone(), Some(spec.clone())))
                    .collect()
            } else {
                vec![(String::new(), run.agents.first().cloned())]
            };
            for (lane, agent) in lanes {
                let Some(bubble_id) = run.bubbles.get(&lane).cloned() else {
                    continue;
                };
                let mut bubble = CopilotMessage {
                    id: bubble_id,
                    role: MessageRole::Assistant,
                    streaming: true,
                    agent_kind: agent.as_ref().map(|spec| spec.kind.clone()),
                    model: agent.and_then(|spec| spec.model.clone()),
                    local_turn: Some(run.id.clone()),
                    ..Default::default()
                };
                bubble.local_turn = Some(run.id.clone());
                runtime.messages.push(bubble);
            }
            (generation, key, run_id, true)
        };
        // 锁外补投递落盘（UX-109c）
        self.flush_drafts_after_mutation();
        if !spawned {
            return;
        }
        self.emit(StoreEvent::Messages);
        self.emit(StoreEvent::StreamStarted);
        let store = self.clone();
        let store_for_task = self.clone();
        if let Some(handle) = self.runtime.get() {
            let join = handle.spawn(async move {
                store.drive_run(generation, key, run_id).await;
            });
            let mut state = self.write_state();
            if state.stream_generation == generation && state.is_streaming() {
                state.stream_abort = Some(join.abort_handle());
            }
        } else if let Ok(handle) = tokio::runtime::Handle::try_current() {
            let join = handle.spawn(async move {
                store.drive_run(generation, key, run_id).await;
            });
            let mut state = self.write_state();
            if state.stream_generation == generation && state.is_streaming() {
                state.stream_abort = Some(join.abort_handle());
            }
        } else {
            let task_store = store_for_task.clone();
            store_for_task.spawn_task(async move {
                task_store.drive_run(generation, key, run_id).await;
            });
        }
    }

    /// Open one regenerate / continue turn for a persisted answer.
    pub fn regenerate(&self, from_message_id: i64, mode: RegenerateMode) {
        if from_message_id <= 0 {
            let mut state = self.write_state();
            let message = state.set_error("这条回答还没落库，暂时不能重生成");
            drop(state);
            self.emit(StoreEvent::Error(message));
            return;
        }
        let target = self
            .messages()
            .into_iter()
            .find(|message| {
                message.server_id == Some(from_message_id)
                    && message.role == MessageRole::Assistant
                    && !message.streaming
            });
        let Some(target) = target else {
            let mut state = self.write_state();
            let message = state.set_error("这条回答还没落库，暂时不能重生成");
            drop(state);
            self.emit(StoreEvent::Error(message));
            return;
        };
        let agents: Vec<AgentSpec> = target
            .agent_kind
            .clone()
            .map(|kind| {
                vec![AgentSpec {
                    kind,
                    model: target.model.clone(),
                    thinking_level: None,
                }]
            })
            .unwrap_or_default();
        let (generation, key, run_id) = {
            let mut state = self.write_state();
            if state.active_session_id().is_none()
                || state.is_streaming()
                || state.is_submitting()
            {
                return;
            }
            if let Err(reason) = self
                .check_destination(&state)
                .and_then(|_| self.check_run_slot(&state))
            {
                let message = state.set_error(reason);
                drop(state);
                self.emit(StoreEvent::Error(message));
                return;
            }
            let scope = state.send_scope();
            let supports_steering = state.supports_steering(&agents);
            let key = state.selection_key();
            state.stream_generation = state.stream_generation.wrapping_add(1);
            let generation = state.stream_generation;
            let run = SessionRun::for_regenerate(
                from_message_id,
                mode,
                scope,
                agents.clone(),
                supports_steering,
            );
            let run_id = run.id.clone();
            let bubble_id = run.bubbles.get("").cloned();
            state.runs.begin(&key, run);
            let runtime = state.runs.project(&key);
            if let Some(bubble_id) = bubble_id {
                let mut bubble = CopilotMessage {
                    id: bubble_id,
                    role: MessageRole::Assistant,
                    streaming: true,
                    agent_kind: agents.first().map(|spec| spec.kind.clone()),
                    model: agents.first().and_then(|spec| spec.model.clone()),
                    local_turn: Some(run_id.clone()),
                    ..Default::default()
                };
                bubble.local_turn = Some(run_id.clone());
                runtime.messages.push(bubble);
            }
            (generation, key, run_id)
        };
        self.dismiss_error();
        self.emit(StoreEvent::Messages);
        self.emit(StoreEvent::StreamStarted);
        let store = self.clone();
        let store_for_task = self.clone();
        if let Some(handle) = self.runtime.get() {
            let join = handle.spawn(async move {
                store.drive_run(generation, key, run_id).await;
            });
            let mut state = self.write_state();
            if state.stream_generation == generation && state.is_streaming() {
                state.stream_abort = Some(join.abort_handle());
            }
        } else if let Ok(handle) = tokio::runtime::Handle::try_current() {
            let join = handle.spawn(async move {
                store.drive_run(generation, key, run_id).await;
            });
            let mut state = self.write_state();
            if state.stream_generation == generation && state.is_streaming() {
                state.stream_abort = Some(join.abort_handle());
            }
        } else {
            let task_store = store_for_task.clone();
            store_for_task.spawn_task(async move {
                task_store.drive_run(generation, key, run_id).await;
            });
        }
    }

    // MARK: - Live controls

    /// In-turn interjection: applied after the current tool call.
    pub async fn steer(&self, text: &str) -> bool {
        self.enqueue_steer(text, SendMode::Steer).await
    }

    /// Queue one more turn after the current one drains.
    pub async fn follow_up(&self, text: &str) -> bool {
        self.enqueue_steer(text, SendMode::FollowUp).await
    }

    async fn enqueue_steer(&self, text: &str, mode: SendMode) -> bool {
        if !self.prepare_input(text, &[]) {
            return false;
        }
        let label = if mode == SendMode::FollowUp { "追问" } else { "插话" };
        let intent = self.intent(Some(mode));
        if !self.validate_intent(&intent) {
            return false;
        }
        let (session_id, turn) = {
            let mut state = self.write_state();
            let draft = state.drafts.current();
            let snapshot = SendSnapshot::new(
                intent.clone(),
                draft,
                state.send_scope(),
                state.agent_specs(),
                None,
                None,
            );
            state.drafts.stage(&snapshot);
            state.is_steering = true;
            let session_id = state.active_session_id();
            let turn = state.active_run_token();
            (session_id, turn)
        };
        // 锁外补投递落盘（UX-109c）
        self.flush_drafts_after_mutation();
        let Some(session_id) = session_id else {
            self.write_state().is_steering = false;
            return false;
        };
        let message = text.trim().to_string();
        let result = if mode == SendMode::FollowUp {
            self.api.follow_up(&session_id, &message).await
        } else {
            self.api.steer(&session_id, &message).await
        };
        let mut state = self.write_state();
        state.is_steering = false;
        match result {
            Ok(receipt) => {
                let queued =
                    receipt.disposition == "queued" || receipt.disposition == "follow_up";
                let confirmed =
                    receipt.success && (queued || receipt.disposition == "handled");
                if state.active_run_token() != turn {
                    return confirmed;
                }
                if !confirmed {
                    let message = state.set_error(format!("{label}未被接受，草稿已保留。"));
                    drop(state);
                    self.emit(StoreEvent::Error(message));
                } else if queued {
                    state.current_mut().queued_steers.push(message.clone());
                }
                confirmed
            }
            Err(crate::error::FachuanError::Http { status: 409, .. }) => {
                if state.active_run_token() == turn {
                    let message = state.set_error(format!("本轮对话已结束，{label}未送达"));
                    drop(state);
                    self.emit(StoreEvent::Error(message));
                }
                false
            }
            Err(error) => {
                if state.active_run_token() == turn {
                    let message = state.set_error(error.to_string());
                    drop(state);
                    self.emit(StoreEvent::Error(message));
                }
                false
            }
        }
    }

    /// Withdraw queued steers / follow-ups.
    pub async fn revoke_queued_steers(&self) {
        let (session_id, turn) = {
            let state = self.read_state();
            if state.current().map(|r| r.queued_steers.is_empty()).unwrap_or(true) {
                return;
            }
            (
                state.selection_key().session_id().map(str::to_string),
                state.active_run_token(),
            )
        };
        let Some(session_id) = session_id else {
            return;
        };
        match self.api.clear_queue(&session_id).await {
            Ok(receipt) => {
                let mut state = self.write_state();
                if state.active_run_token() == turn && receipt.success {
                    state.current_mut().queued_steers.clear();
                }
            }
            Err(error) => {
                let mut state = self.write_state();
                if state.active_run_token() == turn {
                    let message = state.set_error(error.to_string());
                    drop(state);
                    self.emit(StoreEvent::Error(message));
                }
            }
        }
    }

    /// Cancel one running tool call without ending the turn.
    pub async fn cancel_tool(&self, tool_call_id: &str) {
        if tool_call_id.is_empty() {
            return;
        }
        let (session_id, turn) = {
            let state = self.read_state();
            (
                state.selection_key().session_id().map(str::to_string),
                state.active_run_token(),
            )
        };
        let Some(session_id) = session_id else {
            return;
        };
        match self.api.cancel_tool(&session_id, tool_call_id).await {
            Ok(receipt) => {
                let mut state = self.write_state();
                if state.active_run_token() != turn {
                    return;
                }
                if receipt.ok {
                    let runtime = state.current_mut();
                    if let Some(index) = runtime.messages.iter().rposition(|message| {
                        message.role == MessageRole::Tool
                            && message.tool_call_id.as_deref() == Some(tool_call_id)
                            && message.tool_ended_at.is_none()
                    }) {
                        runtime.messages[index].tool_state = Some(ToolState::Stopped);
                        runtime.messages[index].tool_ended_at = Some(SystemTime::now());
                        drop(state);
                        self.emit(StoreEvent::Messages);
                    }
                } else if !receipt.reason.is_empty() {
                    let message = state.set_error(receipt.reason);
                    drop(state);
                    self.emit(StoreEvent::Error(message));
                }
            }
            Err(error) => {
                let mut state = self.write_state();
                if state.active_run_token() == turn {
                    let message = state.set_error(error.to_string());
                    drop(state);
                    self.emit(StoreEvent::Error(message));
                }
            }
        }
    }

    // MARK: - Background tasks

    /// Submit the draft as a background task.
    pub async fn submit_task(&self, text: &str) -> Option<AgentTaskReceipt> {
        if !self.prepare_input(text, &[]) {
            return None;
        }
        let intent = self.intent(Some(SendMode::Background));
        if !self.validate_intent(&intent) {
            return None;
        }
        let snapshot = {
            let mut state = self.write_state();
            let draft = state.drafts.current();
            let scope = state.send_scope();
            let agents = state.agent_specs();
            let snapshot = SendSnapshot::new(intent, draft, scope, agents, None, None);
            state.drafts.stage(&snapshot);
            snapshot
        };
        // 锁外补投递落盘（UX-109c）
        self.flush_drafts_after_mutation();
        let result = self
            .api
            .submit_task(&snapshot.text(), "", &snapshot.scope)
            .await;
        let mut state = self.write_state();
        match result {
            Ok(receipt) => {
                let valid = !receipt.session_id.trim().is_empty()
                    && !receipt.task_id.trim().is_empty()
                    && matches!(receipt.task_state.as_str(), "queued" | "running" | "succeeded");
                if !valid {
                    state.drafts.finish(&snapshot, false);
                    let message = state.set_error("未确认后台任务是否提交，草稿已保留。请先核对任务列表。");
                    drop(state);
                    self.emit(StoreEvent::Error(message));
                    // 锁外补投递落盘（UX-109c）
                    self.flush_drafts_after_mutation();
                    return None;
                }
                state.drafts.finish(&snapshot, true);
                drop(state);
                // 锁外补投递落盘（UX-109c）
                self.flush_drafts_after_mutation();
                self.refresh_sessions(false).await;
                Some(receipt)
            }
            Err(_) => {
                state.drafts.finish(&snapshot, false);
                let message = state.set_error("未确认后台任务是否提交，草稿已保留。请先核对任务列表。");
                drop(state);
                self.emit(StoreEvent::Error(message));
                // 锁外补投递落盘（UX-109c）
                self.flush_drafts_after_mutation();
                None
            }
        }
    }

    /// Cancel one background task. The target must be passed explicitly — the
    /// current selection is never used implicitly.
    pub async fn cancel_task(&self, session_id: &str) -> Option<TaskCancelReceipt> {
        {
            let state = self.read_state();
            let candidate = state
                .sessions
                .iter()
                .find(|session| session.session_id == session_id);
            let is_cancellable = candidate
                .map(|session| {
                    session.origin.as_deref() == Some("task")
                        && matches!(
                            session.task_state.as_deref(),
                            Some("queued") | Some("running")
                        )
                })
                .unwrap_or(false);
            if !is_cancellable {
                if state.selection_key().session_id() == Some(session_id) {
                    let mut state = self.write_state();
                    let message = state.set_error("任务已结束或不是后台任务。");
                    drop(state);
                    self.emit(StoreEvent::Error(message));
                }
                return None;
            }
        }
        match self.api.cancel_task(session_id).await {
            Ok(receipt) => {
                if !receipt.success && !receipt.message.is_empty() {
                    let mut state = self.write_state();
                    if state.selection_key().session_id() == Some(session_id) {
                        let message = state.set_error(receipt.message.clone());
                        drop(state);
                        self.emit(StoreEvent::Error(message));
                    }
                }
                self.refresh_sessions(false).await;
                Some(receipt)
            }
            Err(error) => {
                let mut state = self.write_state();
                if state.selection_key().session_id() == Some(session_id) {
                    let message = state.set_error(error.to_string());
                    drop(state);
                    self.emit(StoreEvent::Error(message));
                }
                None
            }
        }
    }

    // MARK: - History paging and recovery

    /// Fetch one older page (`before_id` = oldest persisted message on screen).
    pub async fn load_older_history(&self) {
        let (session_id, before_id, turn) = {
            let state = self.read_state();
            if state.is_loading_older
                || state.is_loading_history
                || state.is_streaming()
                || state.current().map(|r| r.no_more_history).unwrap_or(true)
            {
                return;
            }
            let Some(session_id) = state.selection_key().session_id().map(str::to_string) else {
                return;
            };
            let before_id = state
                .current()
                .and_then(|runtime| {
                    runtime
                        .messages
                        .iter()
                        .find_map(|message| message.server_id)
                });
            (session_id, before_id, state.active_run_token())
        };
        let Some(before_id) = before_id else {
            return;
        };
        self.write_state().is_loading_older = true;
        let rows = self.api.fetch_history(&session_id, 200, Some(before_id)).await;
        let mut state = self.write_state();
        state.is_loading_older = false;
        let Ok(rows) = rows else {
            return;
        };
        if state.selection_key().session_id() != Some(session_id.as_str())
            || state.active_run_token() != turn
        {
            return;
        }
        let runtime = state.current_mut();
        if rows.len() < 200 {
            runtime.no_more_history = true;
        }
        runtime.messages = transcript_reconciler::merge(
            &runtime.messages,
            &rows,
            ReconcilerPage::Older,
            &runtime.superseded,
        );
        drop(state);
        self.emit(StoreEvent::Messages);
    }

    /// User-triggered reconciliation: read-only, never re-submits.
    pub async fn synchronize(&self, turn_id: &str, owner: &DraftOwner) {
        let key = {
            let mut state = self.write_state();
            if !state.drafts.matches_owner(owner) || !state.is_scope_confirmed() {
                return;
            }
            let can_sync = state
                .active_run()
                .filter(|run| run.id == turn_id)
                .map(|run| run.phase.can_sync())
                .unwrap_or(false);
            if !can_sync {
                return;
            }
            let key = state.selection_key();
            if let Some(run) = state.current_mut().turn.as_mut() {
                run.phase = RunPhase::Reconciling;
            }
            key
        };
        let generation = self.read_state().stream_generation;
        self.reconcile(&key, turn_id, generation, false).await;
    }

    /// Logout / account switch: seal drafts, drop subscriptions and state.
    /// Nothing is aborted on the server on the user's behalf.
    pub fn invalidate(&self) {
        // 锁内只清理，先把旧草稿本换成占位书：封存前的最后一次落盘放锁外（UX-109c）。
        let mut previous = {
            let mut state = self.write_state();
            if !state.drafts.is_active() {
                return;
            }
            state.stream_generation = state.stream_generation.wrapping_add(1);
            if let Some(handle) = state.stream_abort.take() {
                handle.abort();
            }
            state.runs.remove_where(|_| true);
            state.current_scope = None;
            state.sessions.clear();
            state.scope_options.clear();
            state.skills.clear();
            state.usage = None;
            state.backends.clear();
            state.selected_agents.clear();
            state.selected_backend = None;
            state.selected_model = None;
            state.selected_thinking_level.clear();
            state.background = None;
            state.is_loading_history = false;
            state.is_loading_older = false;
            state.is_compacting = false;
            state.is_steering = false;
            state.folder_cache.clear();
            state.folder_requests.clear();
            std::mem::replace(
                &mut state.drafts,
                DraftBook::new(AccountNamespace::temporary(), None),
            )
        };
        // 旧书最后落盘在 flush_gate 内、锁外执行，随后封存并放回（UX-109c）。
        {
            let _gate = self.flush_gate.lock().unwrap_or_else(|error| error.into_inner());
            previous.flush();
        }
        previous.invalidate();
        self.write_state().drafts = previous;
    }
}

/// `can_steer` for a state snapshot (free function so it borrows only state).
fn self_can_steer(state: &StoreState) -> bool {
    state
        .active_run()
        .map(|run| run.is_streaming() && run.submitted && run.supports_steering)
        .unwrap_or(false)
}

fn folder_cache_key(scope: &SessionScope, subpath: &str) -> String {
    format!(
        "{}:{}:{}",
        scope.origin(),
        scope.ref_id.unwrap_or(0),
        subpath
    )
}

fn now_unix() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_secs() as i64)
        .unwrap_or(0)
}

// MARK: - Turn pipeline: drive / frames / stop / reconcile

/// What one consumed frame asks the caller to emit after the lock is released.
#[derive(Default)]
struct FrameEffect {
    messages: bool,
    approvals: bool,
    questions: bool,
    error: Option<String>,
}

impl CopilotStore {
    /// Run one turn from the frozen snapshot to settlement.
    ///
    /// Prepare (create session for a local draft, upload attachments, build the
    /// wire text) → open the SSE stream → fold every accepted frame through the
    /// turn's lane rules → settle and reconcile when there is no confirmed end.
    async fn drive_run(self, generation: u64, start_key: DraftKey, run_id: String) {
        let (key, session_id) = match self.prepare_turn(generation, &start_key, &run_id).await {
            Some(pair) => pair,
            None => return,
        };
        let stream_result = self.open_turn_stream(generation, &key, &run_id, &session_id).await;
        match stream_result {
            Ok(mut stream) => {
                while let Some(item) = stream.next().await {
                    if !self.run_is_live(generation, &key, &run_id) {
                        break;
                    }
                    match item {
                        Ok(frame) => {
                            let effect = self.consume_frame(&key, &run_id, frame, false);
                            self.emit_effect(effect);
                            let closed_all = {
                                let state = self.read_state();
                                state
                                    .runs
                                    .get(&key)
                                    .and_then(|runtime| runtime.turn.as_ref())
                                    .map(|run| run.id == run_id && run.closed_all())
                                    .unwrap_or(false)
                            };
                            if closed_all {
                                break;
                            }
                        }
                        Err(error) => {
                            let message = error.to_string();
                            {
                                let mut state = self.write_state();
                                if let Some(runtime) = state.runs.get_mut(&key) {
                                    let bubbles: Vec<String> = runtime
                                        .turn
                                        .as_ref()
                                        .filter(|run| run.id == run_id)
                                        .map(|run| run.bubble_ids())
                                        .unwrap_or_default();
                                    if let Some(run) = runtime.turn.as_mut().filter(|run| run.id == run_id) {
                                        run.phase = RunPhase::NeedsSync;
                                    }
                                    for bubble in runtime.messages.iter_mut() {
                                        if bubbles.contains(&bubble.id) && bubble.role == MessageRole::Assistant {
                                            bubble.streaming = false;
                                            bubble.failed = true;
                                        }
                                    }
                                    runtime.error_message = Some(message.clone());
                                }
                                state.runs.release(&key, &run_id);
                                if state.stream_generation == generation {
                                    state.stream_abort = None;
                                }
                            }
                            self.emit(StoreEvent::Error(message));
                            self.emit(StoreEvent::Messages);
                            self.emit(StoreEvent::StreamFinished);
                            return;
                        }
                    }
                }
            }
            Err(error) => {
                let message = error.to_string();
                let submitted = {
                    let mut state = self.write_state();
                    let StoreState { drafts, runs, .. } = &mut *state;
                    let submitted = runs
                        .get_mut(&key)
                        .and_then(|runtime| runtime.turn.as_ref())
                        .filter(|run| run.id == run_id)
                        .map(|run| run.submitted)
                        .unwrap_or(false);
                    if let Some(runtime) = runs.get_mut(&key) {
                        if let Some(run) = runtime.turn.as_mut().filter(|run| run.id == run_id) {
                            run.phase = if submitted {
                                if run.send_id.is_some()
                                    && !run.may_have_run
                                    && !run.received_frame
                                {
                                    RunPhase::Retryable
                                } else {
                                    RunPhase::NeedsSync
                                }
                            } else {
                                RunPhase::Retryable
                            };
                        }
                        runtime.error_message = Some(message.clone());
                        if submitted {
                            let bubbles: Vec<String> = runtime
                                .turn
                                .as_ref()
                                .filter(|run| run.id == run_id)
                                .map(|run| run.bubble_ids())
                                .unwrap_or_default();
                            for bubble in runtime.messages.iter_mut() {
                                if bubbles.contains(&bubble.id) && bubble.role == MessageRole::Assistant {
                                    bubble.streaming = false;
                                    bubble.failed = true;
                                }
                            }
                        }
                    }
                    if !submitted {
                        if let Some(send_id) = runs
                            .get(&key)
                            .and_then(|runtime| runtime.turn.as_ref())
                            .filter(|run| run.id == run_id)
                            .and_then(|run| run.send_id.clone())
                        {
                            if let Some(snapshot) = drafts.pending(&send_id, &key) {
                                drafts.finish(&snapshot, false);
                            }
                            drafts.hold(&send_id);
                        }
                    }
                    runs.release(&key, &run_id);
                    submitted
                };
                // 锁外补投递落盘（UX-109c）
                self.flush_drafts_after_mutation();
                let _ = submitted;
                self.emit(StoreEvent::Error(message));
                self.emit(StoreEvent::Messages);
                self.emit(StoreEvent::StreamFinished);
                let mut state = self.write_state();
                if state.stream_generation == generation {
                    state.stream_abort = None;
                }
                return;
            }
        }
        if self.run_is_live(generation, &key, &run_id) {
            self.end_subscription(&key, &run_id).await;
        } else {
            let mut state = self.write_state();
            if state.stream_generation == generation {
                state.stream_abort = None;
            }
        }
    }

    fn run_is_live(&self, generation: u64, key: &DraftKey, run_id: &str) -> bool {
        let state = self.read_state();
        state.stream_generation == generation && state.runs.contains(key, run_id)
    }

    /// Create the session (if the draft is local), upload attachments, build
    /// the wire text. Returns the session id to post to, or `None` on failure
    /// (the phase and error message are already recorded).
    async fn prepare_turn(
        &self,
        generation: u64,
        start_key: &DraftKey,
        run_id: &str,
    ) -> Option<(DraftKey, String)> {
        let (scope, agents, replacement, send_mode) = {
            let state = self.read_state();
            let run = state.runs.get(start_key)?.turn.as_ref()?;
            if run.id != run_id {
                return None;
            }
            (run.scope.clone(), run.agents.clone(), run.replacement.clone(), run.phase)
        };
        if replacement.is_some() {
            let session_id = start_key.session_id()?.to_string();
            let mut state = self.write_state();
            if let Some(run) = state
                .runs
                .get_mut(start_key)
                .and_then(|runtime| runtime.turn.as_mut())
                .filter(|run| run.id == run_id)
            {
                run.submitted = true;
                run.phase = RunPhase::Submitting;
            }
            let _ = (generation, send_mode);
            return Some((start_key.clone(), session_id));
        }

        // Create the session when the draft is still local.
        let mut key = start_key.clone();
        if key.session_id().is_none() {
            let agent_kind = agents.first().map(|spec| spec.kind.clone());
            let created = self
                .api
                .create_session("", agent_kind.as_deref(), &scope)
                .await;
            let session = match created {
                Ok(session) => session,
                Err(error) => {
                    let message = error.to_string();
                    self.fail_before_submission(start_key, run_id, &message, true);
                    return None;
                }
            };
            let actual = match session.business_scope() {
                Some(actual)
                    if !session.session_id.trim().is_empty()
                        && session.origin.as_deref() == Some(scope.origin())
                        && session.status != "archived"
                        && key.matches(&actual) =>
                {
                    actual
                }
                _ => {
                    let message = "新会话归属未确认，原稿已保留，请核对会话列表。".to_string();
                    self.fail_before_submission(start_key, run_id, &message, false);
                    self.refresh_sessions(false).await;
                    return None;
                }
            };
            let bound = {
                let mut state = self.write_state();
                let StoreState {
                    drafts, runs, sessions, ..
                } = &mut *state;
                let send_id = runs
                    .get(start_key)
                    .and_then(|runtime| runtime.turn.as_ref())
                    .filter(|run| run.id == run_id)
                    .and_then(|run| run.send_id.clone());
                let bound = drafts.bind_local(
                    start_key,
                    &session.session_id,
                    &actual,
                    send_id.as_deref(),
                );
                if let Some(bound_key) = bound.clone() {
                    runs.bind(start_key, &bound_key);
                    if let Some(run) = runs
                        .get_mut(&bound_key)
                        .and_then(|runtime| runtime.turn.as_mut())
                    {
                        run.phase = RunPhase::Submitting;
                    }
                    if !sessions.iter().any(|s| s.session_id == session.session_id) {
                        sessions.insert(0, session.clone());
                    }
                }
                if bound.is_some() {
                    state.sessions_request = state.next_request();
                }
                bound
            };
            // 锁外补投递落盘（UX-109c）
            self.flush_drafts_after_mutation();
            match bound {
                Some(bound_key) => {
                    self.emit(StoreEvent::Sessions);
                    key = bound_key;
                }
                None => {
                    let message = "不能安全绑定新会话，原稿已保留。".to_string();
                    self.fail_before_submission(start_key, run_id, &message, false);
                    return None;
                }
            }
        }

        let session_id = key.session_id()?.to_string();

        // Upload attachments and build the final wire text.
        let snapshot = {
            let state = self.read_state();
            let run = state.runs.get(&key)?.turn.as_ref()?;
            let send_id = run.send_id.clone()?;
            if run.id != run_id || run.wire.is_some() {
                None
            } else {
                state.drafts.pending(&send_id, &key)
            }
        };
        let _wire = {
            let mut wire_from_run = {
                let state = self.read_state();
                state
                    .runs
                    .get(&key)
                    .and_then(|runtime| runtime.turn.as_ref())
                    .and_then(|run| run.wire.clone())
            };
            if wire_from_run.is_none() {
                let Some(snapshot) = snapshot else {
                    let message = "发送原稿已失效。".to_string();
                    self.fail_before_submission(&key, run_id, &message, false);
                    return None;
                };
                let mut receipts = {
                    let state = self.read_state();
                    state
                        .runs
                        .get(&key)
                        .and_then(|runtime| runtime.turn.as_ref())
                        .map(|run| run.receipts.clone())
                        .unwrap_or_default()
                };
                for file in &snapshot.draft.attachments {
                    if receipts.contains_key(&file.id) {
                        continue;
                    }
                    let Some(data) = file.data.clone() else {
                        let message = format!("{} 需重新选择，请移除后重新添加。", file.filename);
                        self.fail_before_submission(&key, run_id, &message, false);
                        return None;
                    };
                    {
                        let mut state = self.write_state();
                        if let Some(run) = state
                            .runs
                            .get_mut(&key)
                            .and_then(|runtime| runtime.turn.as_mut())
                            .filter(|run| run.id == run_id)
                        {
                            run.phase = RunPhase::Uploading;
                            if let Some(progress) =
                                run.files.iter_mut().find(|progress| progress.id == file.id)
                            {
                                progress.state = crate::run_registry::UploadState::Uploading;
                            }
                        }
                    }
                    self.emit(StoreEvent::Messages);
                    match self
                        .api
                        .upload_attachment(&session_id, &file.filename, &file.mime, data)
                        .await
                    {
                        Ok(receipt) => {
                            if let Err(reason) =
                                OutgoingBuilder::attachment_block(&receipt, &snapshot.scope)
                            {
                                self.fail_before_submission(&key, run_id, &reason, false);
                                return None;
                            }
                            receipts.insert(file.id.clone(), receipt);
                            {
                                let mut state = self.write_state();
                                if let Some(run) = state
                                    .runs
                                    .get_mut(&key)
                                    .and_then(|runtime| runtime.turn.as_mut())
                                    .filter(|run| run.id == run_id)
                                {
                                    run.receipts.insert(
                                        file.id.clone(),
                                        receipts.get(&file.id).cloned().expect("just inserted"),
                                    );
                                    if let Some(progress) =
                                        run.files.iter_mut().find(|progress| progress.id == file.id)
                                    {
                                        progress.state = crate::run_registry::UploadState::Uploaded;
                                    }
                                }
                            }
                            self.emit(StoreEvent::Messages);
                        }
                        Err(error) => {
                            {
                                let mut state = self.write_state();
                                if let Some(run) = state
                                    .runs
                                    .get_mut(&key)
                                    .and_then(|runtime| runtime.turn.as_mut())
                                    .filter(|run| run.id == run_id)
                                {
                                    if let Some(progress) =
                                        run.files.iter_mut().find(|progress| progress.id == file.id)
                                    {
                                        progress.state = crate::run_registry::UploadState::Failed;
                                    }
                                }
                            }
                            let message = format!("{} 上传失败：{}", file.filename, error);
                            self.fail_before_submission(&key, run_id, &message, false);
                            return None;
                        }
                    }
                }
                let wire = match OutgoingBuilder::message(&snapshot, &receipts) {
                    Ok(wire) => wire,
                    Err(reason) => {
                        self.fail_before_submission(&key, run_id, &reason, false);
                        return None;
                    }
                };
                wire_from_run = Some(wire.clone());
                let mut state = self.write_state();
                // The user bubble should show exactly what was posted.
                let run_turn_id = run_id.to_string();
                if let Some(runtime) = state.runs.get_mut(&key) {
                    if let Some(user_id) = runtime
                        .turn
                        .as_ref()
                        .filter(|run| run.id == run_turn_id)
                        .and_then(|run| run.user_id.clone())
                    {
                        if let Some(user) = runtime.messages.iter_mut().find(|m| m.id == user_id) {
                            *user = Transcript::user_bubble(&user_id, &wire);
                            user.local_turn = Some(run_turn_id.clone());
                        }
                    }
                    if let Some(run) = runtime.turn.as_mut().filter(|run| run.id == run_turn_id) {
                        run.wire = wire_from_run.clone();
                        run.phase = RunPhase::Submitting;
                    }
                }
                self.emit(StoreEvent::Messages);
            }
            wire_from_run.unwrap_or_default()
        };

        let _ = (scope, send_mode);
        Some((key, session_id))
    }

    /// Open the SSE stream for a prepared turn (send or regenerate).
    async fn open_turn_stream(
        &self,
        generation: u64,
        key: &DraftKey,
        run_id: &str,
        session_id: &str,
    ) -> Result<BoxStream<'static, Result<SSEFrame, crate::error::FachuanError>>, crate::error::FachuanError> {
        let (replacement, agents, wire, idempotency_key) = {
            let state = self.read_state();
            let run = state
                .runs
                .get(key)
                .and_then(|runtime| runtime.turn.as_ref())
                .filter(|run| run.id == run_id)
                .ok_or(crate::error::FachuanError::Cancelled)?;
            (
                run.replacement.clone(),
                run.agents.clone(),
                run.wire.clone().unwrap_or_default(),
                run.idempotency_key.clone().unwrap_or_default(),
            )
        };
        {
            let mut state = self.write_state();
            if state.stream_generation == generation {
                state.is_loading_history = false;
            }
            if let Some(run) = state
                .runs
                .get_mut(key)
                .and_then(|runtime| runtime.turn.as_mut())
                .filter(|run| run.id == run_id)
            {
                run.submitted = true;
                run.phase = RunPhase::Submitting;
            }
        }
        self.emit(StoreEvent::Messages);
        match replacement {
            Some((from_message_id, mode)) => {
                let agent = agents.first().map(|spec| spec.kind.clone());
                self.api
                    .regenerate(session_id, from_message_id, &mode, agent.as_deref())
                    .await
            }
            None => {
                self.api
                    .send_message(session_id, &wire, &agents, &idempotency_key)
                    .await
            }
        }
    }

    /// Fold one frame into the turn. Returns what the caller must emit.
    fn consume_frame(&self, key: &DraftKey, run_id: &str, frame: SSEFrame, replay: bool) -> FrameEffect {
        let mut effect = FrameEffect::default();
        let mut ui_requests: Vec<(String, String, String)> = Vec::new();
        let mut device_calls: Vec<PendingDeviceToolCall> = Vec::new();
        {
            let mut state = self.write_state();
            let Some(runtime) = state.runs.get_mut(key) else {
                return effect;
            };
            let Some(run) = runtime.turn.as_mut().filter(|run| run.id == run_id) else {
                return effect;
            };
            let session_id = key.session_id().map(str::to_string);
            let mut event = frame.event.clone();
            if let Some(session_id) = session_id.as_deref() {
                if event.session_id.as_deref().is_some_and(|id| id != session_id) {
                    return effect;
                }
                event.session_id = Some(session_id.to_string());
            }
            if event.event_type == "done" {
                if let Some(id) = event.message_id {
                    if runtime.superseded.contains(&id)
                        || runtime.messages.iter().any(|message| message.server_id == Some(id))
                    {
                        return effect;
                    }
                }
            }
            if let Some(id) = event.approval_id.as_deref() {
                if runtime.decided.contains(id) {
                    return effect;
                }
            }
            if let Some(id) = event.question_id.as_deref() {
                if runtime.answered.contains(id) {
                    return effect;
                }
            }
            if !run.accept(&event, frame.id, replay) {
                return effect;
            }
            let lane = if run.multi() {
                event.agent.clone().unwrap_or_default()
            } else {
                String::new()
            };
            let bubble_id = run.bubbles.get(&lane).cloned();
            let turn_id = run.id.clone();
            if event.event_type == "done" {
                let Some(bubble_id) = bubble_id.clone() else {
                    return effect;
                };
                let mut message_id = event.message_id.filter(|id| *id > 0);
                let reason = event
                    .finish_reason
                    .clone()
                    .unwrap_or_else(|| "ok".to_string());
                if run.multi()
                    && run.degraded
                    && run.agents.first().map(|spec| spec.kind.as_str()) == Some(lane.as_str())
                    && event.agents.len() == 1
                    && event.agents.first().map(String::as_str) == Some(lane.as_str())
                    && run.started_lanes.len() == 1
                    && run.started_lanes.contains(&lane)
                {
                    let others: Vec<String> = run
                        .bubbles
                        .keys()
                        .filter(|other| *other != &lane)
                        .cloned()
                        .collect();
                    let unused: Vec<String> = others
                        .iter()
                        .filter_map(|other| run.bubbles.get(other).cloned())
                        .collect();
                    for other in &others {
                        run.skipped_lanes.insert(other.clone());
                        run.closed.insert(other.clone());
                    }
                    runtime.messages.retain(|message| !unused.contains(&message.id));
                }
                run.closed.insert(lane.clone());
                let ok_reason = matches!(reason.as_str(), "ok" | "degraded");
                if let Some(id) = message_id.take() {
                    if ok_reason && !run.failed.contains(&lane) {
                        if replay && run.replacement.is_some()
                            && !runtime.messages.iter().any(|message| message.id == bubble_id)
                        {
                            let mut placeholder = CopilotMessage {
                                id: bubble_id.clone(),
                                role: MessageRole::Assistant,
                                agent_kind: run.agents.first().map(|spec| spec.kind.clone()),
                                local_turn: Some(turn_id.clone()),
                                ..Default::default()
                            };
                            placeholder.local_turn = Some(turn_id.clone());
                            runtime.messages.push(placeholder);
                        }
                        run.confirmed.insert(lane.clone(), id);
                        if reason == "degraded" {
                            run.degraded = true;
                        }
                        let empty = runtime
                            .messages
                            .iter()
                            .find(|message| message.id == bubble_id)
                            .map(|message| message.content.is_empty())
                            .unwrap_or(true);
                        if replay || empty {
                            run.missing_bodies.insert(id);
                        }
                    } else {
                        run.failed.insert(lane.clone());
                    }
                } else if !ok_reason {
                    run.failed.insert(lane.clone());
                }
                if let Some(used) = event.context_used_tokens {
                    runtime.context_usage.0 = Some(used);
                    if let Some(total) = event.context_total_tokens {
                        runtime.context_usage.1 = Some(total);
                    }
                }
            }
            if event.event_type == "error" {
                if bubble_id.is_some() {
                    run.failed.insert(lane.clone());
                } else {
                    let unclosed: Vec<String> = run
                        .bubbles
                        .keys()
                        .filter(|other| !run.closed.contains(*other))
                        .cloned()
                        .collect();
                    for other in unclosed {
                        run.failed.insert(other);
                    }
                }
                run.record_error(event.code.as_deref(), event.detail.as_ref(), now_unix());
                let text = if run.duplicate {
                    "该提问已提交，正在核对已有结果。".to_string()
                } else {
                    event
                        .message
                        .clone()
                        .filter(|value| !value.is_empty())
                        .unwrap_or_else(|| "请求失败".to_string())
                };
                runtime.error_message = Some(text.clone());
                runtime.last_error_code = event.code.clone();
                runtime.last_error_scope = event.scope.clone();
                runtime.last_error_detail = event.detail.clone();
                effect.error = Some(text);
            }
            StreamAccumulator::apply_to_bubble(
                &event,
                &mut runtime.messages,
                bubble_id.as_deref(),
                Some(&turn_id),
                &mut runtime.approvals,
                &mut runtime.questions,
            );
            if let Some((output, input, cache_read, cache_write)) = StreamAccumulator::usage_from(&event) {
                run.output_tokens += output;
                run.input_tokens += input;
                run.cache_read_tokens += cache_read;
                run.cache_write_tokens += cache_write;
            }
            match event.event_type.as_str() {
                "delta" | "thinking" | "tool_call" | "tool_result" | "tool_cancelled"
                | "citations" | "done" | "error" => effect.messages = true,
                "approval_request" => effect.approvals = true,
                "question_request" => effect.questions = true,
                _ => {}
            }
            if !replay {
                match event.event_type.as_str() {
                    "ui_action" => {
                        if let Some(call_id) = event.call_id.clone().filter(|id| !id.is_empty()) {
                            if run.handled.insert(format!("action:{call_id}")) {
                                let action = event.action.clone().unwrap_or_default();
                                let supported = action == "ui_copilot_open";
                                runtime.ui_action_banner =
                                    Some((action, "running".to_string()));
                                ui_requests.push((
                                    format!("action:{call_id}"),
                                    if supported { "ok" } else { "aborted" }.to_string(),
                                    if supported { "ui_copilot_open" } else { "unsupported" }.to_string(),
                                ));
                            }
                        }
                    }
                    "ui_snapshot_request" => {
                        if let Some(request_id) = event.request_id.clone().filter(|id| !id.is_empty()) {
                            if run.handled.insert(format!("snapshot:{request_id}")) {
                                ui_requests.push((
                                    format!("snapshot:{request_id}"),
                                    String::new(),
                                    String::new(),
                                ));
                            }
                        }
                    }
                    // MAC-15：本机白名单工具请求 → 确认队列。白名单外的工具名 / 不合法的
                    // `call_id` 在这一步就丢弃（fail-closed），绝不入队也绝不上行。
                    "device_tool_call" => {
                        if let Some(pending) = crate::device_tool::pending_from_event(
                            &event,
                            session_id.as_deref().unwrap_or_default(),
                            "",
                        ) {
                            if run.handled.insert(format!("device:{}", pending.call_id)) {
                                device_calls.push(pending);
                            }
                        }
                    }
                    _ => {}
                }
            }
        }
        // 本机工具确认队列在锁外入队（去重靠 `device_tool_seen`：晚到的重放帧不能复活）。
        if !device_calls.is_empty() {
            let mut queued = false;
            {
                let mut state = self.write_state();
                let scope_name = state
                    .device_tool_scope
                    .as_ref()
                    .map(|scope| scope.display_name.clone())
                    .unwrap_or_default();
                const MAX_DEVICE_TOOL_PENDING: usize = 32;
                for mut pending in device_calls {
                    if !state.device_tool_seen.insert(pending.call_id.clone()) {
                        continue;
                    }
                    pending.scope_name = scope_name.clone();
                    state.device_tool_pending.push(pending);
                    queued = true;
                }
                // 队列上限：只保留最新的待确认请求，避免长时间登录被帧流撑爆内存。
                if state.device_tool_pending.len() > MAX_DEVICE_TOOL_PENDING {
                    let overflow = state.device_tool_pending.len() - MAX_DEVICE_TOOL_PENDING;
                    state.device_tool_pending.drain(..overflow);
                }
            }
            if queued {
                // 待确认卡片变了：复用 Approvals 事件，不新增 StoreEvent 变体。
                effect.approvals = true;
            }
        }
        // UI frame acknowledgements run after the state lock is released.
        for (tag, outcome, code) in ui_requests {
            let store = self.clone();
            let key = key.clone();
            let run_id = run_id.to_string();
            let tag_for_task = tag.clone();
            self.spawn_task(async move {
                if let Some(request_id) = tag.strip_prefix("snapshot:") {
                    let state = serde_json::Map::new();
                    let _ = store
                        .api
                        .submit_ui_snapshot(
                            request_id,
                            &state,
                            "native",
                            Some("原生端无页面状态"),
                            &[],
                            &[],
                            &state,
                        )
                        .await;
                    return;
                }
                let call_id = tag.strip_prefix("action:").unwrap_or(&tag).to_string();
                let detail = if code == "unsupported" {
                    "原生端无法执行该页面动作"
                } else {
                    ""
                };
                let _ = store
                    .api
                    .submit_ui_action_result(&call_id, &outcome, &code, detail, "native")
                    .await;
                tokio::time::sleep(std::time::Duration::from_millis(1200)).await;
                {
                    let mut state = store.write_state();
                    if let Some(runtime) = state.runs.get_mut(&key) {
                        if runtime
                            .turn
                            .as_ref()
                            .map(|run| run.id == run_id)
                            .unwrap_or(false)
                        {
                            runtime.ui_action_banner = None;
                        }
                    }
                }
                let _ = tag_for_task;
                store.emit(StoreEvent::Messages);
            });
        }
        effect
    }

    fn emit_effect(&self, effect: FrameEffect) {
        if effect.messages {
            self.emit(StoreEvent::Messages);
        }
        if effect.approvals {
            self.emit(StoreEvent::Approvals);
        }
        if effect.questions {
            self.emit(StoreEvent::Questions);
        }
        if let Some(message) = effect.error {
            self.emit(StoreEvent::Error(message));
        }
    }

    /// Natural end of a subscription: confirm when every lane finished with a
    /// positive server id; otherwise settle and reconcile.
    async fn end_subscription(&self, key: &DraftKey, run_id: &str) {
        let (phase_info, session_id) = {
            let mut state = self.write_state();
            let Some(runtime) = state.runs.get_mut(key) else {
                return;
            };
            let Some(run) = runtime
                .turn
                .as_ref()
                .filter(|run| run.id == run_id)
                .cloned()
            else {
                return;
            };
            settle_bubbles(runtime, &run);
            let info = (
                run.id.clone(),
                run.confirmed_all(),
                run.missing_bodies.is_empty(),
                run.replacement.is_some(),
                run.stop_requested,
                (),
                run.send_id.clone(),
            );
            let session_id = key.session_id().map(str::to_string);
            (info, session_id)
        };
        let (_, confirmed_all, no_missing, is_replacement, _stop, _kind, send_id) = phase_info;
        let key_for_bind = key.clone();
        if confirmed_all {
            {
                let mut state = self.write_state();
                let StoreState { drafts, runs, .. } = &mut *state;
                if let Some(original) = send_id.as_ref().and_then(|id| drafts.pending(id, key)) {
                    drafts.finish(&original, true);
                }
                if let Some(run) = runs
                    .get_mut(&key_for_bind)
                    .and_then(|runtime| runtime.turn.as_mut())
                    .filter(|run| run.id == run_id)
                {
                    run.wire = None;
                    run.receipts.clear();
                }
            }
            // 锁外补投递落盘（UX-109c）
            self.flush_drafts_after_mutation();
            if no_missing {
                self.complete_answer(key, run_id);
            }
            {
                let mut state = self.write_state();
                if let Some(run) = state
                    .runs
                    .get_mut(&key_for_bind)
                    .and_then(|runtime| runtime.turn.as_mut())
                    .filter(|run| run.id == run_id)
                {
                    run.phase = if run.degraded {
                        RunPhase::Degraded
                    } else {
                        RunPhase::Completed
                    };
                }
                state.runs.release(&key_for_bind, run_id);
            }
            self.emit(StoreEvent::Messages);
            self.emit(StoreEvent::StreamFinished);
            {
                let mut state = self.write_state();
                if state.stream_generation > 0 {
                    state.stream_abort = None;
                }
            }
            return;
        } else if let Some(id) = &send_id {
            self.write_state().drafts.hold(id);
            let mut state = self.write_state();
            if let Some(runtime) = state.runs.get_mut(&key_for_bind) {
                if runtime.error_message.is_none() {
                    runtime.error_message = Some(if is_replacement {
                        "新回答未确认，已保留原答。".to_string()
                    } else {
                        "未收到完成确认，原稿已保留。请先核对会话。".to_string()
                    });
                }
            }
        }
        // Release the single live slot unless this was a clean confirmed end.
        {
            let mut state = self.write_state();
            if let Some(run) = state
                .runs
                .get_mut(&key_for_bind)
                .and_then(|runtime| runtime.turn.as_mut())
                .filter(|run| run.id == run_id)
            {
                if run.confirmed_all() && run.missing_bodies.is_empty() && run.replacement.is_none() {
                    run.phase = if run.degraded {
                        RunPhase::Degraded
                    } else {
                        RunPhase::Completed
                    };
                }
            }
            state.runs.release(&key_for_bind, run_id);
            if state.stream_generation > 0 {
                state.stream_abort = None;
            }
        }
        if let Some(session_id) = session_id {
            if !(confirmed_all && no_missing && !is_replacement) {
                let generation = { self.read_state().stream_generation };
                self.reconcile(&key_for_bind, run_id, generation, false).await;
                return;
            }
            let _ = session_id;
        }
        self.emit(StoreEvent::Messages);
        self.emit(StoreEvent::StreamFinished);
    }

    /// User-triggered stop. One abort POST; 409 counts as acknowledged.
    pub async fn stop(&self) {
        let (key, run_id, session_id, submitted) = {
            let mut state = self.write_state();
            let Some(runtime) = state.runs.active() else {
                return;
            };
            let key = runtime.key.clone();
            let Some(run) = runtime.turn.clone() else {
                return;
            };
            if !run.is_streaming() || run.stop_requested {
                return;
            }
            let mut run = run;
            let submitted = run.submitted;
            let session_id = key.session_id().map(str::to_string);
            if !submitted {
                // Not sent yet: withdraw locally, never abort on the server.
                if let Some(run_mut) = state
                    .runs
                    .get_mut(&key)
                    .and_then(|runtime| runtime.turn.as_mut())
                {
                    run_mut.stop_requested = true;
                    run_mut.phase = RunPhase::Cancelled;
                }
                if let Some(handle) = state.stream_abort.take() {
                    handle.abort();
                }
                let snapshot_id = run.send_id.clone();
                if let Some(id) = snapshot_id {
                    state.drafts.hold(&id);
                }
                let run_id_for_release = run.id.clone();
                let runtime = state.runs.get_mut(&key).expect("runtime exists");
                if let Some(run_mut) = runtime.turn.clone() {
                    settle_bubbles(runtime, &run_mut);
                }
                state.runs.release(&key, &run_id_for_release);
                drop(state);
                self.emit(StoreEvent::Messages);
                self.emit(StoreEvent::StreamFinished);
                return;
            }
            run.stop_requested = true;
            run.phase = RunPhase::Stopping;
            if let Some(id) = run.send_id.clone() {
                state.drafts.hold(&id);
            }
            let abort_handle = state.stream_abort.take();
            let runtime = state.runs.get_mut(&key).expect("runtime exists");
            settle_bubbles(runtime, &run);
            (key, run.id, session_id, abort_handle)
        };
        if let Some(handle) = submitted {
            handle.abort();
        }
        let Some(session_id) = session_id else {
            return;
        };
        let acknowledged = match self.api.abort(&session_id).await {
            Ok(receipt) => {
                (receipt.success && receipt.disposition == "aborted")
                    || receipt.disposition == "not_running"
            }
            Err(crate::error::FachuanError::Http { status: 409, .. }) => true,
            Err(_) => false,
        };
        let _ = run_id;
        let generation = self.read_state().stream_generation;
        self.reconcile(&key, &run_id, generation, !acknowledged)
            .await;
    }

    /// Read-only reconciliation: replay control frames, one history page,
    /// pending cards and stats. Never re-submits or aborts.
    async fn reconcile(&self, key: &DraftKey, run_id: &str, generation: u64, stop_unknown: bool) {
        let Some(session_id) = key.session_id().map(str::to_string) else {
            return;
        };
        {
            let mut state = self.write_state();
            if let Some(run) = state
                .runs
                .get_mut(key)
                .and_then(|runtime| runtime.turn.as_mut())
                .filter(|run| run.id == run_id)
            {
                run.phase = RunPhase::Reconciling;
            }
            if state.stream_generation == generation {
                state.stream_abort = None;
            }
        }
        self.emit(StoreEvent::Messages);
        // 1) Control-frame replay after the last seen cursor.
        let (last_event_id, closed_all, duplicate, replay_allowed) = {
            let state = self.read_state();
            state
                .runs
                .get(key)
                .and_then(|runtime| runtime.turn.as_ref())
                .filter(|run| run.id == run_id)
                .map(|run| (run.last_event_id, run.closed_all(), run.duplicate, true))
                .unwrap_or((0, true, true, false))
        };
        if replay_allowed && last_event_id > 0 && !closed_all && !duplicate {
            if let Ok(events) = self.api.replay_events(&session_id, last_event_id).await {
                for event in events {
                    let still_live = self
                        .read_state()
                        .runs
                        .contains(key, run_id);
                    if !still_live {
                        return;
                    }
                    let effect = self.consume_frame(key, run_id, SSEFrame { id: None, event }, true);
                    self.emit_effect(effect);
                }
            }
        }
        // 2) One history page + pending + stats.
        let rows = self.api.fetch_history(&session_id, 200, None).await.ok();
        if let Some(rows) = rows {
            let mut state = self.write_state();
            if let Some(runtime) = state.runs.get_mut(key) {
                let streaming = runtime.turn.as_ref().map(|run| run.is_streaming());
                if streaming == Some(true) {
                    // A live subscription still owns the transcript.
                } else {
                    let run_id_opt = run_id.to_string();
                    let (confirmed_all, missing, is_replacement, has_send) = runtime
                        .turn
                        .as_ref()
                        .filter(|run| run.id == run_id_opt)
                        .map(|run| {
                            (
                                run.confirmed_all(),
                                run.missing_bodies.clone(),
                                run.replacement.is_some(),
                                run.send_id.clone(),
                            )
                        })
                        .unwrap_or((false, Default::default(), false, None));
                    let superseded = runtime.superseded.clone();
                    runtime.messages = transcript_reconciler::merge(
                        &runtime.messages,
                        &rows,
                        ReconcilerPage::Latest,
                        &superseded,
                    );
                    if !missing.is_empty() {
                        for row in &rows {
                            if !missing.contains(&row.message_id) || row.role != "assistant" {
                                continue;
                            }
                            let ok = !row.content.is_empty()
                                && row
                                    .metadata
                                    .as_ref()
                                    .and_then(|meta| meta.get("superseded"))
                                    .and_then(|value| value.as_bool())
                                    != Some(true)
                                && runtime.messages.iter().any(|message| {
                                    message.server_id == Some(row.message_id)
                                        && message.local_turn.as_deref() == Some(run_id)
                                        && message.content == row.content
                                        && !message.truncated
                                        && !message.failed
                                        && matches!(
                                            message.finish_reason.as_deref().unwrap_or("ok"),
                                            "ok" | "degraded"
                                        )
                                });
                            if ok {
                                if let Some(run) = runtime
                                    .turn
                                    .as_mut()
                                    .filter(|run| run.id == run_id_opt)
                                {
                                    run.missing_bodies.remove(&row.message_id);
                                }
                            }
                        }
                    }
                    let all_done = runtime
                        .turn
                        .as_ref()
                        .filter(|run| run.id == run_id_opt)
                        .map(|run| run.confirmed_all() && run.missing_bodies.is_empty())
                        .unwrap_or(false);
                    if all_done {
                        if let Some(id) = &has_send {
                            // Snapshot confirmation runs below after the lock.
                            let _ = id;
                        }
                        let _ = (confirmed_all, is_replacement);
                    }
                }
            }
        }
        // 3) Pending + stats refresh.
        self.refresh_pending(&session_id).await;
        if let Ok(stats) = self.api.session_stats(&session_id).await {
            let mut state = self.write_state();
            if let Some(runtime) = state.runs.get_mut(key) {
                runtime.context_usage = (stats.context_used_tokens, stats.context_total_tokens);
            }
        }
        // 4) Phase decision + release.
        let mut refresh_sessions = false;
        {
            let mut state = self.write_state();
            let StoreState { drafts, runs, .. } = &mut *state;
            let Some(runtime) = runs.get_mut(key) else {
                return;
            };
            let Some(run) = runtime.turn.as_mut().filter(|run| run.id == run_id) else {
                return;
            };
            let confirmed_all = run.confirmed_all();
            let missing = run.missing_bodies.is_empty();
            if confirmed_all && missing {
                if let Some(original) = run.send_id.as_ref().and_then(|id| drafts.pending(id, key)) {
                    drafts.finish(&original, true);
                }
                run.wire = None;
                run.receipts.clear();
                run.phase = if run.degraded {
                    RunPhase::Degraded
                } else {
                    RunPhase::Completed
                };
                if runtime.last_error_code.is_none() {
                    runtime.error_message = None;
                }
                refresh_sessions = true;
            } else if run.stop_requested {
                run.phase = if stop_unknown && !run.closed_all() {
                    RunPhase::StopUnknown
                } else {
                    RunPhase::Cancelled
                };
            } else if run.send_id.is_some()
                && !run.duplicate
                && !run.may_have_run
                && (!run.received_frame || run.rate_limited)
            {
                run.phase = RunPhase::Retryable;
            } else {
                run.phase = if run.failed.is_empty() {
                    RunPhase::NeedsSync
                } else {
                    RunPhase::Failed
                };
                if run.duplicate {
                    runtime.error_message =
                        Some("该提问已提交。请核对已有结果，不要重复发送。".to_string());
                }
            }
            state.runs.release(key, run_id);
        }
        // 锁外补投递落盘（UX-109c）
        self.flush_drafts_after_mutation();
        if let Some(runtime) = {
            let state = self.read_state();
            state.runs.get(key).cloned()
        } {
            if runtime
                .turn
                .as_ref()
                .map(|run| run.id == run_id && run.confirmed_all() && run.missing_bodies.is_empty())
                .unwrap_or(false)
            {
                self.complete_answer(key, run_id);
            }
        }
        self.emit(StoreEvent::Messages);
        self.emit(StoreEvent::StreamFinished);
        if refresh_sessions {
            self.refresh_sessions(false).await;
        }
    }

    /// First poll for a reproduce of the regenerate replacement and settle.
    fn complete_answer(&self, key: &DraftKey, run_id: &str) {
        let mut state = self.write_state();
        let Some(runtime) = state.runs.get_mut(key) else {
            return;
        };
        let Some(run) = runtime.turn.as_ref().filter(|run| run.id == run_id) else {
            return;
        };
        if !run.confirmed_all() || !run.missing_bodies.is_empty() {
            return;
        }
        let target = run.replacement.as_ref().map(|(id, _)| *id);
        let new_id = run.confirmed.get("").copied();
        if let (Some(target), Some(new_id)) = (target, new_id) {
            let old_index = runtime
                .messages
                .iter()
                .position(|message| message.server_id == Some(target) && message.role == MessageRole::Assistant);
            let new_index = runtime.messages.iter().position(|message| {
                message.server_id == Some(new_id) && message.local_turn.as_deref() == Some(run_id)
            });
            if let (Some(old_index), Some(new_index)) = (old_index, new_index) {
                if old_index != new_index && !runtime.messages[new_index].content.is_empty() {
                    let mut replacement = runtime.messages[new_index].clone();
                    replacement.id = runtime.messages[old_index].id.clone();
                    runtime.messages[old_index] = replacement;
                    runtime.messages.remove(new_index);
                    runtime.superseded.insert(target);
                }
            }
        }
    }

    /// Before-submission failure: drop the placeholders and return the snapshot
    /// to the retryable state (sets `creation_unknown` when a create POST may
    /// already have reached the server).
    fn fail_before_submission(&self, key: &DraftKey, run_id: &str, message: &str, creation_unknown: bool) {
        let mut state = self.write_state();
        let StoreState { drafts, runs, .. } = &mut *state;
        let Some(runtime) = runs.get_mut(key) else {
            return;
        };
        let Some(run) = runtime.turn.as_ref().filter(|run| run.id == run_id).cloned() else {
            return;
        };
        let bubbles = run.bubble_ids();
        runtime.messages.retain(|m| !bubbles.contains(&m.id));
        runtime.error_message = Some(message.to_string());
        if let Some(id) = run.send_id.clone() {
            if let Some(snapshot) = drafts.pending(&id, key) {
                drafts.finish(&snapshot, false);
            }
            drafts.hold(&id);
        }
        if let Some(run_mut) = runtime.turn.as_mut().filter(|run| run.id == run_id) {
            run_mut.phase = if creation_unknown {
                RunPhase::CreationUnknown
            } else if run_mut.is_streaming() {
                RunPhase::Retryable
            } else {
                RunPhase::Retryable
            };
            if creation_unknown {
                run_mut.phase = RunPhase::CreationUnknown;
            }
        }
        state.runs.release(key, run_id);
        drop(state);
        self.emit(StoreEvent::Messages);
        self.emit(StoreEvent::StreamFinished);
        // 锁外补投递落盘（UX-109c）
        self.flush_drafts_after_mutation();
    }
}

/// Settle assistant/tool bubbles after a turn stops or ends without a clean
/// confirmation (mirror of Apple's `settleBubbles`).
fn settle_bubbles(runtime: &mut SessionRuntime, run: &SessionRun) {
    runtime.queued_steers.clear();
    let turn_id = run.id.clone();
    let multi = run.multi();
    for message in runtime.messages.iter_mut() {
        if message.local_turn.as_deref() != Some(turn_id.as_str()) {
            continue;
        }
        match message.role {
            MessageRole::Assistant => {
                let lane = if multi {
                    message.agent_kind.clone().unwrap_or_default()
                } else {
                    String::new()
                };
                message.streaming = false;
                if !run.confirmed.contains_key(&lane) {
                    let cancelled = run.stop_requested
                        || message.finish_reason.as_deref() == Some("cancelled");
                    message.failed = !cancelled;
                    message.truncated = cancelled || !message.content.is_empty();
                    if message.server_id.is_none() && cancelled {
                        message.finish_reason = None;
                    }
                    if cancelled && message.finish_reason.is_none() {
                        message.finish_reason = Some("cancelled".to_string());
                    }
                }
            }
            MessageRole::Tool => {
                if message.streaming {
                    message.streaming = false;
                    message.tool_state = Some(
                        if run.stop_requested || run.confirmed_all() {
                            ToolState::Stopped
                        } else {
                            ToolState::Error
                        },
                    );
                    message.tool_ended_at = Some(SystemTime::now());
                }
            }
            MessageRole::User => {}
        }
    }
    if run.replacement.is_some() && !run.confirmed_all() {
        runtime.messages.retain(|message| {
            !(message.local_turn.as_deref() == Some(turn_id.as_str())
                && message.role == MessageRole::Assistant
                && message.content.is_empty()
                && message.server_id.is_none())
        });
    }
}



#[cfg(test)]
mod tests {
    use super::*;
    use crate::auth::BoxFuture;
    use crate::draft::ComposerDraft as _DraftAliasCheck;
    use crate::error::FachuanError;
    use crate::live_api::CopilotAPI;
    use crate::models::{
        AgentHistoryMessage, AgentSession, AbortReceipt, AgentSpec, ApprovalDecideResult,
        AttachmentReceipt, BackendOption, ClearQueueReceipt, CompactReceipt, FolderEntries,
        GlobalSearchResult, PendingApproval, PendingQuestion, QuestionAnswerReceipt,
        RegenerateMode, ScopeOption, SessionStats, SkillOut, SkillToggleReceipt, SteerReceipt,
        TaskCancelReceipt, ToolCancelReceipt, UsageSummary, SSEFrame,
    };
    use crate::models::{AgentStreamEvent, AgentTaskReceipt, MessageRole, ToolState};
    use futures_util::stream::BoxStream;
    use serde_json::Value;
    use std::collections::HashMap;
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::sync::Mutex;
    use std::time::Duration;

    type _UnusedDraft = _DraftAliasCheck;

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
        /// 每次 fetch_history 依次弹出一个 gate 并等待它被 notify（模拟慢响应/并发在途，UX-253c）。
        history_gates: Mutex<std::collections::VecDeque<Arc<tokio::sync::Notify>>>,
        /// 每次 compact 依次弹出一个 gate 并等待 notify（模拟压缩在途，UX-254b）。
        compact_gates: Mutex<std::collections::VecDeque<Arc<tokio::sync::Notify>>>,
        approvals: Mutex<Vec<PendingApproval>>,
        questions: Mutex<Vec<PendingQuestion>>,
        sent: Mutex<Vec<SentCall>>,
        abort_calls: AtomicUsize,
        decide_calls: Mutex<Vec<(String, bool, String)>>,
        answer_calls: Mutex<Vec<(String, Vec<QuestionAnswerItem>, bool)>>,
        deleted: Mutex<Vec<String>>,
        renamed: Mutex<Vec<(String, String)>>,
        next_stream: Mutex<Option<BoxStream<'static, Result<SSEFrame, FachuanError>>>>,
        send_error: Mutex<Option<FachuanError>>,
        list_error: Mutex<Option<FachuanError>>,
        created: Mutex<Vec<AgentSession>>,
        regenerate_stream: Mutex<Option<BoxStream<'static, Result<SSEFrame, FachuanError>>>>,
        mcp_servers: Mutex<McpServerListOut>,
        approval_mode: Mutex<GlobalApprovalModeOut>,
        device_tool_results: Mutex<Vec<crate::device_tool::LocalDeviceToolResult>>,
        created_skills: Mutex<Vec<SkillCreateRequest>>,
        deleted_skills: Mutex<Vec<String>>,
        #[allow(dead_code)]
        style: Mutex<u8>,
    }

    impl Default for MockInner {
        fn default() -> Self {
            Self {
                sessions: Mutex::new(Vec::new()),
                history: Mutex::new(HashMap::new()),
                history_gates: Mutex::new(std::collections::VecDeque::new()),
                compact_gates: Mutex::new(std::collections::VecDeque::new()),
                approvals: Mutex::new(Vec::new()),
                questions: Mutex::new(Vec::new()),
                sent: Mutex::new(Vec::new()),
                abort_calls: AtomicUsize::new(0),
                decide_calls: Mutex::new(Vec::new()),
                answer_calls: Mutex::new(Vec::new()),
                deleted: Mutex::new(Vec::new()),
                renamed: Mutex::new(Vec::new()),
                next_stream: Mutex::new(None),
                send_error: Mutex::new(None),
                list_error: Mutex::new(None),
                created: Mutex::new(Vec::new()),
                regenerate_stream: Mutex::new(None),
                mcp_servers: Mutex::new(McpServerListOut::default()),
                approval_mode: Mutex::new(GlobalApprovalModeOut {
                    mode: "ask".to_string(),
                    critical_protected: true,
                }),
                device_tool_results: Mutex::new(Vec::new()),
                created_skills: Mutex::new(Vec::new()),
                deleted_skills: Mutex::new(Vec::new()),
                style: Mutex::new(0),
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
                    ..Default::default()
                };
                self.inner.sessions.lock().unwrap().insert(0, session.clone());
                self.inner.created.lock().unwrap().push(session.clone());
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
                let gate = self.inner.history_gates.lock().unwrap().pop_front();
                if let Some(gate) = gate {
                    gate.notified().await;
                }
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
            Box::pin(async { Ok(Vec::new()) })
        }

        fn session_stats<'a>(
            &'a self,
            _session_id: &'a str,
        ) -> BoxFuture<'a, Result<SessionStats, FachuanError>> {
            Box::pin(async { Ok(SessionStats::default()) })
        }

        fn compact<'a>(
            &'a self,
            _session_id: &'a str,
        ) -> BoxFuture<'a, Result<CompactReceipt, FachuanError>> {
            Box::pin(async move {
                let gate = self.inner.compact_gates.lock().unwrap().pop_front();
                if let Some(gate) = gate {
                    gate.notified().await;
                }
                Ok(CompactReceipt {
                    compacted: true,
                    ..Default::default()
                })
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
            Box::pin(async { Ok(self.inner.approvals.lock().unwrap().clone()) })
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
            Box::pin(async { Ok(self.inner.questions.lock().unwrap().clone()) })
        }

        fn rate_message<'a>(
            &'a self,
            message_id: i64,
            rating: &'a str,
        ) -> BoxFuture<'a, Result<Value, FachuanError>> {
            Box::pin(async move { Ok(serde_json::json!({"message_id": message_id, "rating": rating})) })
        }

        fn upload_attachment<'a>(
            &'a self,
            _session_id: &'a str,
            filename: &'a str,
            mime: &'a str,
            _data: Vec<u8>,
        ) -> BoxFuture<'a, Result<AttachmentReceipt, FachuanError>> {
            Box::pin(async move {
                Ok(AttachmentReceipt {
                    attachment_id: "att-1".to_string(),
                    filename: filename.to_string(),
                    size: 12,
                    mime: mime.to_string(),
                    ..Default::default()
                })
            })
        }

        fn steer<'a>(
            &'a self,
            _session_id: &'a str,
            _message: &'a str,
        ) -> BoxFuture<'a, Result<SteerReceipt, FachuanError>> {
            Box::pin(async {
                Ok(SteerReceipt {
                    success: true,
                    disposition: "queued".to_string(),
                })
            })
        }

        fn follow_up<'a>(
            &'a self,
            _session_id: &'a str,
            _message: &'a str,
        ) -> BoxFuture<'a, Result<SteerReceipt, FachuanError>> {
            Box::pin(async {
                Ok(SteerReceipt {
                    success: true,
                    disposition: "follow_up".to_string(),
                })
            })
        }

        fn clear_queue<'a>(
            &'a self,
            _session_id: &'a str,
        ) -> BoxFuture<'a, Result<ClearQueueReceipt, FachuanError>> {
            Box::pin(async {
                Ok(ClearQueueReceipt {
                    success: true,
                    messages: Vec::new(),
                })
            })
        }

        fn cancel_tool<'a>(
            &'a self,
            _session_id: &'a str,
            tool_call_id: &'a str,
        ) -> BoxFuture<'a, Result<ToolCancelReceipt, FachuanError>> {
            Box::pin(async move {
                Ok(ToolCancelReceipt {
                    ok: true,
                    reason: String::new(),
                    tool_call_id: tool_call_id.to_string(),
                })
            })
        }

        fn replay_events<'a>(
            &'a self,
            _session_id: &'a str,
            _last_event_id: i64,
        ) -> BoxFuture<'a, Result<Vec<AgentStreamEvent>, FachuanError>> {
            Box::pin(async { Ok(Vec::new()) })
        }

        fn regenerate<'a>(
            &'a self,
            _session_id: &'a str,
            _from_message_id: i64,
            _mode: &'a RegenerateMode,
            _agent: Option<&'a str>,
        ) -> BoxFuture<'a, Result<BoxStream<'static, Result<SSEFrame, FachuanError>>, FachuanError>>
        {
            Box::pin(async move {
                let stream = self
                    .inner
                    .regenerate_stream
                    .lock()
                    .unwrap()
                    .take()
                    .unwrap_or_else(|| futures_util::stream::empty().boxed());
                Ok(stream)
            })
        }

        fn submit_task<'a>(
            &'a self,
            _message: &'a str,
            _title: &'a str,
            _scope: &'a SessionScope,
        ) -> BoxFuture<'a, Result<AgentTaskReceipt, FachuanError>> {
            Box::pin(async {
                Ok(AgentTaskReceipt {
                    session_id: "task-s".to_string(),
                    task_id: "task-1".to_string(),
                    task_state: "queued".to_string(),
                    title: String::new(),
                })
            })
        }

        fn cancel_task<'a>(
            &'a self,
            _session_id: &'a str,
        ) -> BoxFuture<'a, Result<TaskCancelReceipt, FachuanError>> {
            Box::pin(async {
                Ok(TaskCancelReceipt {
                    success: true,
                    task_state: "cancelled".to_string(),
                    message: String::new(),
                })
            })
        }

        fn task_status<'a>(
            &'a self,
            _session_id: &'a str,
        ) -> BoxFuture<'a, Result<AgentTaskReceipt, FachuanError>> {
            Box::pin(async {
                Ok(AgentTaskReceipt {
                    session_id: "task-s".to_string(),
                    task_id: "task-1".to_string(),
                    task_state: "running".to_string(),
                    title: String::new(),
                })
            })
        }

        fn fetch_skills(&self) -> BoxFuture<'_, Result<Vec<SkillOut>, FachuanError>> {
            Box::pin(async { Ok(Vec::new()) })
        }

        fn toggle_skill<'a>(
            &'a self,
            key: &'a str,
            enabled: bool,
        ) -> BoxFuture<'a, Result<SkillToggleReceipt, FachuanError>> {
            Box::pin(async move {
                Ok(SkillToggleReceipt {
                    key: key.to_string(),
                    enabled,
                })
            })
        }

        fn create_skill<'a>(
            &'a self,
            payload: &'a SkillCreateRequest,
        ) -> BoxFuture<'a, Result<SkillOut, FachuanError>> {
            Box::pin(async move {
                self.inner
                    .created_skills
                    .lock()
                    .unwrap()
                    .push(payload.clone());
                Ok(SkillOut {
                    key: "skill:new-1".to_string(),
                    name: "fictional".to_string(),
                    title: payload.title.clone(),
                    description: payload.description.clone(),
                    scope: payload.scope.clone(),
                    editable: true,
                    ..Default::default()
                })
            })
        }

        fn delete_skill<'a>(&'a self, key: &'a str) -> BoxFuture<'a, Result<(), FachuanError>> {
            Box::pin(async move {
                self.inner
                    .deleted_skills
                    .lock()
                    .unwrap()
                    .push(key.to_string());
                Ok(())
            })
        }

        fn fetch_mcp_servers(&self) -> BoxFuture<'_, Result<McpServerListOut, FachuanError>> {
            Box::pin(async { Ok(self.inner.mcp_servers.lock().unwrap().clone()) })
        }

        fn create_mcp_server<'a>(
            &'a self,
            payload: &'a McpServerCreateRequest,
        ) -> BoxFuture<'a, Result<ExternalMcpServerOut, FachuanError>> {
            Box::pin(async move {
                Ok(ExternalMcpServerOut {
                    id: "s-new".to_string(),
                    name: "fictional".to_string(),
                    title: payload.title.clone(),
                    url: payload.url.clone(),
                    enabled: payload.enabled,
                    ..Default::default()
                })
            })
        }

        fn update_mcp_server<'a>(
            &'a self,
            id: &'a str,
            payload: &'a McpServerUpdateRequest,
        ) -> BoxFuture<'a, Result<ExternalMcpServerOut, FachuanError>> {
            Box::pin(async move {
                Ok(ExternalMcpServerOut {
                    id: id.to_string(),
                    title: payload.title.clone().unwrap_or_default(),
                    ..Default::default()
                })
            })
        }

        fn toggle_mcp_server<'a>(
            &'a self,
            id: &'a str,
            enabled: bool,
        ) -> BoxFuture<'a, Result<ExternalMcpServerOut, FachuanError>> {
            Box::pin(async move {
                Ok(ExternalMcpServerOut {
                    id: id.to_string(),
                    enabled,
                    server_enabled: true,
                    ..Default::default()
                })
            })
        }

        fn probe_mcp_server<'a>(
            &'a self,
            id: &'a str,
        ) -> BoxFuture<'a, Result<McpServerProbeOut, FachuanError>> {
            Box::pin(async move {
                Ok(McpServerProbeOut {
                    ok: true,
                    tool_count: 4,
                    error: String::new(),
                    server: ExternalMcpServerOut {
                        id: id.to_string(),
                        tool_count: 4,
                        last_probe_status: "ok".to_string(),
                        ..Default::default()
                    },
                })
            })
        }

        fn delete_mcp_server<'a>(&'a self, _id: &'a str) -> BoxFuture<'a, Result<(), FachuanError>> {
            Box::pin(async { Ok(()) })
        }

        fn fetch_global_approval_mode(
            &self,
        ) -> BoxFuture<'_, Result<GlobalApprovalModeOut, FachuanError>> {
            Box::pin(async { Ok(self.inner.approval_mode.lock().unwrap().clone()) })
        }

        fn set_global_approval_mode<'a>(
            &'a self,
            mode: &'a GlobalApprovalMode,
        ) -> BoxFuture<'a, Result<GlobalApprovalModeOut, FachuanError>> {
            Box::pin(async move {
                let saved = GlobalApprovalModeOut {
                    mode: mode.as_str().to_string(),
                    critical_protected: true,
                };
                *self.inner.approval_mode.lock().unwrap() = saved.clone();
                Ok(saved)
            })
        }

        fn submit_device_tool_result<'a>(
            &'a self,
            result: &'a crate::device_tool::LocalDeviceToolResult,
        ) -> BoxFuture<'a, Result<crate::device_tool::DeviceToolResultReceipt, FachuanError>> {
            Box::pin(async move {
                self.inner
                    .device_tool_results
                    .lock()
                    .unwrap()
                    .push(result.clone());
                Ok(crate::device_tool::DeviceToolResultReceipt {
                    accepted: true,
                    success: true,
                    error: None,
                    note: None,
                })
            })
        }

        fn fetch_usage<'a>(&'a self, _days: i32) -> BoxFuture<'a, Result<UsageSummary, FachuanError>> {
            Box::pin(async { Ok(UsageSummary::default()) })
        }

        fn fetch_folder_entries<'a>(
            &'a self,
            _scope: &'a SessionScope,
            _subpath: &'a str,
        ) -> BoxFuture<'a, Result<FolderEntries, FachuanError>> {
            Box::pin(async {
                Ok(FolderEntries {
                    browsable: false,
                    ..Default::default()
                })
            })
        }

        fn create_folder_ref<'a>(
            &'a self,
            _session_id: &'a str,
            _kind: &'a str,
            _owner_id: i64,
            _subpath: &'a str,
        ) -> BoxFuture<'a, Result<AttachmentReceipt, FachuanError>> {
            Box::pin(async { Err(FachuanError::Network("未实现".into())) })
        }

        fn global_search<'a>(
            &'a self,
            _query: &'a str,
            _limit: i32,
        ) -> BoxFuture<'a, Result<GlobalSearchResult, FachuanError>> {
            Box::pin(async { Ok(GlobalSearchResult::default()) })
        }

        fn submit_ui_action_result<'a>(
            &'a self,
            _call_id: &'a str,
            _outcome: &'a str,
            _code: &'a str,
            _detail: &'a str,
            _observed_location: &'a str,
        ) -> BoxFuture<'a, Result<(), FachuanError>> {
            Box::pin(async { Ok(()) })
        }

        fn submit_ui_snapshot<'a>(
            &'a self,
            _request_id: &'a str,
            _state: &'a serde_json::Map<String, Value>,
            _route: &'a str,
            _note: Option<&'a str>,
            _available_actions: &'a [String],
            _blocked_actions: &'a [String],
            _private_state: &'a serde_json::Map<String, Value>,
        ) -> BoxFuture<'a, Result<(), FachuanError>> {
            Box::pin(async { Ok(()) })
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
            assert!(
                !remaining.is_zero(),
                "timed out waiting for {wanted:?}; saw {seen:?}"
            );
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
        mock.inner.sessions.lock().unwrap().push(AgentSession {
            session_id: "s-1".into(),
            title: "虚构会话".into(),
            origin: Some("chat".into()),
            ..Default::default()
        });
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
                session_id: Some("s-1".into()),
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

        store.load_sessions().await;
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
        mock.inner.sessions.lock().unwrap().push(AgentSession {
            session_id: "s-1".into(),
            title: "虚构会话".into(),
            origin: Some("chat".into()),
            ..Default::default()
        });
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
        store.load_sessions().await;
        store.select_session("s-1").await;
        drain(&rx);

        let accepted = store
            .send(
                "虚构提问".to_string(),
                vec![AgentSpec {
                    kind: "pi".into(),
                    model: None,
                    thinking_level: None,
                }],
            )
            .await;
        assert!(accepted);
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
    }

    #[tokio::test]
    async fn send_rejects_empty_missing_session_and_concurrent_stream_until_stopped() {
        let mock = MockApi::new();
        mock.inner.sessions.lock().unwrap().push(AgentSession {
            session_id: "s-1".into(),
            origin: Some("chat".into()),
            ..Default::default()
        });
        let (tx, _rx) = async_channel::unbounded::<StoreEvent>();
        let mock_handle = mock.clone();
        let store = CopilotStore::new(mock, tx);
        store.load_sessions().await;
        assert!(!store.send("   ".into(), Vec::new()).await);
        assert!(!store.send("有内容".into(), Vec::new()).await);

        store.select_session("s-1").await;
        // A stream that never finishes keeps the single slot busy.
        {
            let mut stream = mock_handle.inner.next_stream.lock().unwrap();
            *stream = Some(futures_util::stream::pending::<Result<SSEFrame, FachuanError>>().boxed());
        }
        assert!(store.send("第一条".into(), Vec::new()).await);
        assert!(store.is_streaming());
        assert!(!store.send("第二条".into(), Vec::new()).await);
        store.stop().await;
        assert!(!store.is_streaming());
    }

    #[tokio::test]
    async fn stop_marks_placeholder_cancelled_and_calls_abort() {
        let mock = MockApi::new();
        mock.inner.sessions.lock().unwrap().push(AgentSession {
            session_id: "s-1".into(),
            origin: Some("chat".into()),
            ..Default::default()
        });
        let pending = futures_util::stream::pending::<Result<SSEFrame, FachuanError>>().boxed();
        mock.set_stream(pending);
        let (tx, _rx) = async_channel::unbounded::<StoreEvent>();
        let mock_handle = mock.clone();
        let store = CopilotStore::new(mock, tx);
        store.load_sessions().await;
        store.select_session("s-1").await;
        assert!(store.send("要被停止的提问".into(), Vec::new()).await);
        tokio::time::sleep(Duration::from_millis(80)).await;
        store.stop().await;
        let assistant = store
            .messages()
            .into_iter()
            .find(|message| message.role == MessageRole::Assistant)
            .expect("placeholder");
        assert!(!assistant.streaming);
        assert_eq!(assistant.finish_reason.as_deref(), Some("cancelled"));
        assert!(mock_handle.inner.abort_calls.load(Ordering::SeqCst) >= 1);
    }

    #[tokio::test]
    async fn create_rename_delete_session_updates_list() {
        let mock = MockApi::new();
        let (tx, rx) = async_channel::unbounded::<StoreEvent>();
        let mock_handle = mock.clone();
        let store = CopilotStore::new(mock, tx);
        store.load_sessions().await;
        drain(&rx);

        let created = store
            .create_session("", None, SessionScope::chat())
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

        store.delete_session("s-new").await;
        assert!(store.sessions().is_empty());
        assert_eq!(
            mock_handle.inner.deleted.lock().unwrap().as_slice(),
            &["s-new".to_string()]
        );
    }

    #[tokio::test]
    async fn approve_and_answer_call_api_and_clear_pending_cards() {
        let mock = MockApi::new();
        mock.inner.sessions.lock().unwrap().push(AgentSession {
            session_id: "s-1".into(),
            origin: Some("chat".into()),
            ..Default::default()
        });
        mock.set_history("s-1", Vec::new());
        mock.set_pending(
            vec![PendingApproval {
                approval_id: "ap-1".into(),
                session_id: Some("s-1".into()),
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
        store.load_sessions().await;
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
    async fn errors_set_last_error_without_server_body() {
        let mock = MockApi::new();
        *mock.inner.list_error.lock().unwrap() = Some(FachuanError::Http {
            status: 500,
            body: "secret-server-body-虚构".to_string(),
        });
        let (tx, rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::new(mock, tx);
        store.load_sessions().await;
        let message = store.error_message().expect("error message");
        assert_eq!(message, "请求失败（HTTP 500）");
        assert!(!message.contains("secret-server-body"));
        assert!(drain(&rx)
            .iter()
            .any(|event| matches!(event, StoreEvent::Error(message) if message == "请求失败（HTTP 500）")));
        assert_eq!(store.last_error().as_deref(), Some("请求失败（HTTP 500）"));
    }

    #[tokio::test]
    async fn stream_initial_error_marks_placeholder_failed() {
        let mock = MockApi::new();
        mock.inner.sessions.lock().unwrap().push(AgentSession {
            session_id: "s-1".into(),
            origin: Some("chat".into()),
            ..Default::default()
        });
        mock.set_history("s-1", Vec::new());
        *mock.inner.send_error.lock().unwrap() = Some(FachuanError::Network("连接失败".into()));
        let (tx, rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::new(mock, tx);
        store.load_sessions().await;
        store.select_session("s-1").await;
        drain(&rx);
        assert!(store.send("会失败".into(), Vec::new()).await);
        let _ = wait_for_event(&rx, StoreEvent::StreamFinished).await;
        assert_eq!(store.error_message().as_deref(), Some("网络错误：连接失败"));
        let messages = store.messages();
        let assistant = messages
            .iter()
            .find(|m| m.role == MessageRole::Assistant)
            .expect("placeholder kept for a submitted failure");
        assert!(assistant.failed);
        assert!(!assistant.streaming);
        assert!(!store.is_streaming());
    }

    #[tokio::test]
    async fn multi_lane_frames_route_to_their_own_bubbles() {
        let mock = MockApi::new();
        mock.inner.sessions.lock().unwrap().push(AgentSession {
            session_id: "s-1".into(),
            origin: Some("chat".into()),
            ..Default::default()
        });
        mock.set_history("s-1", Vec::new());
        let mut d1 = delta("甲答");
        d1.agent = Some("pi".into());
        let mut d2 = delta("乙答");
        d2.agent = Some("dsh".into());
        let mut done1 = AgentStreamEvent::new("done");
        done1.agent = Some("pi".into());
        done1.message_id = Some(11);
        done1.finish_reason = Some("ok".into());
        let mut done2 = AgentStreamEvent::new("done");
        done2.agent = Some("dsh".into());
        done2.message_id = Some(12);
        done2.finish_reason = Some("ok".into());
        mock.set_stream(
            futures_util::stream::iter(vec![
                frame(d1),
                frame(d2),
                frame(done1),
                frame(done2),
            ])
            .boxed(),
        );
        let (tx, rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::new(mock, tx);
        store.load_sessions().await;
        store.select_session("s-1").await;
        drain(&rx);
        let agents = vec![
            AgentSpec {
                kind: "pi".into(),
                ..Default::default()
            },
            AgentSpec {
                kind: "dsh".into(),
                ..Default::default()
            },
        ];
        assert!(store.send("对比回答".into(), agents).await);
        let _ = wait_for_event(&rx, StoreEvent::StreamFinished).await;
        let assistants: Vec<_> = store
            .messages()
            .into_iter()
            .filter(|m| m.role == MessageRole::Assistant)
            .collect();
        assert_eq!(assistants.len(), 2);
        let pi = assistants
            .iter()
            .find(|m| m.agent_kind.as_deref() == Some("pi"))
            .expect("pi lane");
        let dsh = assistants
            .iter()
            .find(|m| m.agent_kind.as_deref() == Some("dsh"))
            .expect("dsh lane");
        assert_eq!(pi.content, "甲答");
        assert_eq!(dsh.content, "乙答");
        assert_eq!(pi.server_id, Some(11));
        assert_eq!(dsh.server_id, Some(12));
        assert!(!store.is_streaming());
    }

    #[tokio::test]
    async fn regenerate_replaces_target_answer_in_place() {
        let mock = MockApi::new();
        mock.inner.sessions.lock().unwrap().push(AgentSession {
            session_id: "s-1".into(),
            origin: Some("chat".into()),
            ..Default::default()
        });
        mock.set_history(
            "s-1",
            vec![
                AgentHistoryMessage {
                    message_id: 1,
                    role: "user".into(),
                    content: "原问题".into(),
                    ..Default::default()
                },
                AgentHistoryMessage {
                    message_id: 2,
                    role: "assistant".into(),
                    content: "旧回答".into(),
                    agent_kind: Some("pi".into()),
                    ..Default::default()
                },
            ],
        );
        let mut d = delta("新回答");
        d.agent = Some("pi".into());
        let mut done = AgentStreamEvent::new("done");
        done.agent = Some("pi".into());
        done.message_id = Some(22);
        done.finish_reason = Some("ok".into());
        *mock.inner.regenerate_stream.lock().unwrap() =
            Some(futures_util::stream::iter(vec![frame(d), frame(done)]).boxed());
        let (tx, rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::new(mock, tx);
        store.load_sessions().await;
        store.select_session("s-1").await;
        drain(&rx);
        store.regenerate(2, RegenerateMode::Regenerate);
        let _ = wait_for_event(&rx, StoreEvent::StreamFinished).await;
        let assistants: Vec<_> = store
            .messages()
            .into_iter()
            .filter(|m| m.role == MessageRole::Assistant)
            .collect();
        assert_eq!(assistants.len(), 1);
        assert_eq!(assistants[0].content, "新回答");
        assert_eq!(assistants[0].server_id, Some(22));
    }

    #[tokio::test]
    async fn drafts_start_and_local_selection_do_not_touch_sessions() {
        let mock = MockApi::new();
        let (tx, _rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::new(mock, tx);
        store.start_draft(SessionScope::chat());
        assert!(store.active_session_id().is_none());
        assert!(store.is_scope_confirmed());
        let owner = store.draft_owner();
        store.set_draft_text("本地新稿", &owner);
        assert_eq!(store.draft().text, "本地新稿");
        store.flush_drafts();
        // The current empty local draft is not listed as an "other" local draft.
        assert_eq!(store.local_drafts().len(), 0);
        store.start_draft(SessionScope::chat());
        assert_eq!(store.local_drafts().len(), 1);
    }

    /// pick_mention 的拒绝分支必须留下可读 error_message（UX-243，review/UX-242 低-1/低-2）。
    #[tokio::test]
    async fn pick_mention_rejections_always_leave_an_error_message() {
        let mock = MockApi::new();
        let (tx, _rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::new(mock, tx);
        let case_scope = SessionScope {
            kind: crate::ScopeKind::Case,
            ref_id: Some(21),
            title: "虚构案件".into(),
        };
        store.start_draft(case_scope.clone());
        let candidate = MentionCandidate {
            kind: "case".into(),
            ref_id: Some(21),
            label: "虚构案件".into(),
            sublabel: None,
            subpath: Some(".".into()),
            owner_kind: "case".into(),
            owner_id: 21,
        };

        // 1. 成功路径：合法候选真的加进去，且不留错误。
        let owner = store.draft_owner();
        assert!(store.pick_mention(candidate.clone(), &owner));
        assert_eq!(store.pending_mentions().len(), 1);
        assert!(store.error_message().is_none());

        // 2. 陈旧 owner：拒绝且给出提示（不再静默）。
        store.start_draft(case_scope.clone());
        assert!(!store.pick_mention(candidate.clone(), &owner));
        assert_eq!(store.pending_mentions().len(), 0);
        let message = store.error_message().expect("陈旧 owner 必须有提示");
        assert!(message.contains("草稿已变化"), "{}", message);

        // 3. 归属未确认（begin_selection 切到 kind=None 的会话选位，owner 取切换后的当前值，
        //    才能绕过 matches_owner 直达 is_scope_confirmed 分支）：同样要有提示。
        assert!(store.begin_selection("s-unknown"));
        let owner = store.draft_owner();
        assert!(!store.pick_mention(candidate.clone(), &owner));
        let message = store.error_message().expect("归属未确认必须有提示");
        assert!(message.contains("尚未确认当前归属"), "{}", message);
    }

    /// 陈旧 finish_selection（期间又切了会话）必须整条丢弃：不抢回选中、不清当前 loading（UX-253b，review/UX-253 中-1）。
    #[tokio::test]
    async fn stale_finish_selection_does_not_steal_selection_or_clear_loading() {
        let mock = MockApi::new();
        mock.inner.sessions.lock().unwrap().extend([
            AgentSession {
                session_id: "s-1".into(),
                origin: Some("chat".into()),
                ..Default::default()
            },
            AgentSession {
                session_id: "s-2".into(),
                origin: Some("chat".into()),
                ..Default::default()
            },
        ]);
        let (tx, rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::new(mock, tx);
        store.load_sessions().await;
        store.start_draft(SessionScope::chat());
        assert!(store.begin_selection("s-1"));
        assert!(store.begin_selection("s-2"));
        assert_eq!(store.active_session_id().as_deref(), Some("s-2"));
        assert!(store.is_loading_history(), "前提：s-2 正在加载历史");
        let _ = drain(&rx);
        // 旧请求迟到：应被整条丢弃。
        store.finish_selection("s-1").await;
        assert_eq!(
            store.active_session_id().as_deref(),
            Some("s-2"),
            "陈旧请求不得把选中抢回 s-1"
        );
        assert!(
            store.is_loading_history(),
            "陈旧请求不得清掉 s-2 的加载标志"
        );
        let events = drain(&rx);
        assert!(
            !events.iter().any(|event| matches!(event, StoreEvent::Messages)),
            "陈旧请求不应发出任何 Messages 事件: {events:?}"
        );
    }

    /// 同一会话被重选（两颗请求在途）：先到的旧响应不得清掉 is_loading_history（UX-253c，review/UX-253b 中-1）。
    #[tokio::test]
    async fn earlier_finish_selection_for_reselected_session_keeps_loading() {
        let mock = MockApi::new();
        mock.inner.sessions.lock().unwrap().push(AgentSession {
            session_id: "s-1".into(),
            origin: Some("chat".into()),
            ..Default::default()
        });
        // 两个 gate：让两颗 finish_selection 都挂在 fetch_history 上，模拟「两次请求在途」。
        let gate1 = Arc::new(tokio::sync::Notify::new());
        let gate2 = Arc::new(tokio::sync::Notify::new());
        {
            let mut gates = mock.inner.history_gates.lock().unwrap();
            gates.push_back(gate1.clone());
            gates.push_back(gate2.clone());
        }
        let (tx, rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::new(mock.clone(), tx);
        store.load_sessions().await;
        store.start_draft(SessionScope::chat());
        // 连点同一会话两次。
        assert!(store.begin_selection("s-1"));
        assert!(store.begin_selection("s-1"));
        assert!(store.is_loading_history());
        let _ = drain(&rx);

        let store1 = store.clone();
        let first = tokio::spawn(async move { store1.finish_selection("s-1").await });
        let store2 = store.clone();
        let second = tokio::spawn(async move { store2.finish_selection("s-1").await });
        // 等两个任务都推进到 fetch_history 的 gate 上（gate 队列被弹空）。
        for _ in 0..20 {
            if mock.inner.history_gates.lock().unwrap().is_empty() {
                break;
            }
            tokio::task::yield_now().await;
        }
        assert!(
            mock.inner.history_gates.lock().unwrap().is_empty(),
            "两颗请求都必须已进入 fetch_history"
        );

        // 先放行「旧响应」（request 较旧，history_request 已被后来的请求推到更新）。
        gate1.notify_one();
        first.await.unwrap();
        assert!(
            store.is_loading_history(),
            "旧响应不得清掉同一会话重选后的 loading 标志"
        );
        assert!(
            drain(&rx).is_empty(),
            "陈旧响应不应发任何事件（review/UX-253c 低-2）"
        );

        // 再放行最新请求：这时才清 loading 并落消息。
        gate2.notify_one();
        second.await.unwrap();
        assert!(!store.is_loading_history(), "最新请求收尾后应清 loading");
    }

    /// 无归属时 finish_selection 的清标志分支：无论有无旧错都要发一次事件，否则加载占位停住（UX-252c，review/UX-252b 低-1）。
    #[tokio::test]
    async fn finish_selection_without_scope_always_emits_after_clearing_loading() {
        // 1) 已有旧错：清 is_loading_history 后发 Messages（不再补新错）。
        // 会话必须在列表里但 business_scope() 为 None（origin=chat 却带 case_id），才会跳过
        // 开头的 refresh_sessions（否则 refresh_sessions 会把不在列表里的 runtime 连旧错一起删掉）。
        let mock = MockApi::new();
        mock.inner.sessions.lock().unwrap().push(AgentSession {
            session_id: "s-bad".into(),
            origin: Some("chat".into()),
            case_id: Some(5),
            ..Default::default()
        });
        let (tx, rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::new(mock, tx);
        store.load_sessions().await;
        // 构造前提：会话在列表里但无业务归属（否则会走 fetch_history 路径或 refresh_sessions 删 runtime）。
        assert!(
            store.sessions()[0].business_scope().is_none(),
            "构造前提：在列表里但无归属"
        );
        store.start_draft(SessionScope::chat());
        assert!(store.begin_selection("s-bad"));
        assert!(store.is_loading_history());
        // 旧错写在「切换后」的 runtime 上（begin_selection 会 reset_projection 换新 key）。
        store.set_error_message(Some("旧错"));
        let _ = drain(&rx);
        store.finish_selection("s-bad").await;
        assert!(!store.is_loading_history(), "必须清掉加载标志");
        let events = drain(&rx);
        assert!(
            events.iter().any(|event| matches!(event, StoreEvent::Messages)),
            "已有旧错时也要发事件让 UI 重跑 refresh: {events:?}"
        );
        assert!(
            !events.iter().any(|event| matches!(event, StoreEvent::Error(_))),
            "已有旧错时不该再补新错: {events:?}"
        );
        assert_eq!(store.error_message().as_deref(), Some("旧错"));

        // 2) 没有旧错：写一条可读错误并发 Error。
        let mock = MockApi::new();
        let (tx, rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::new(mock, tx);
        store.start_draft(SessionScope::chat());
        assert!(store.begin_selection("s-unknown"));
        assert!(store.is_loading_history());
        let _ = drain(&rx);
        store.finish_selection("s-unknown").await;
        assert!(!store.is_loading_history());
        let events = drain(&rx);
        assert!(
            events.iter().any(|event| matches!(event, StoreEvent::Error(_))),
            "没有旧错时应补 Error 事件: {events:?}"
        );
        // 两分支互斥：无旧错时只发 Error，不该同时发 Messages（review/UX-252c 低-2）。
        assert!(
            !events.iter().any(|event| matches!(event, StoreEvent::Messages)),
            "无旧错时只该发 Error: {events:?}"
        );
        assert!(store
            .error_message()
            .is_some_and(|message| message.contains("未能确认会话归属")));
    }

    /// 压缩进入/退出各发一次 Messages，is_compacting 随之翻转（UX-254b，review/UX-254 低-2）。
    #[tokio::test]
    async fn compact_emits_messages_on_enter_and_exit() {
        let mock = MockApi::new();
        mock.inner.sessions.lock().unwrap().push(AgentSession {
            session_id: "s-1".into(),
            origin: Some("chat".into()),
            ..Default::default()
        });
        let gate = Arc::new(tokio::sync::Notify::new());
        mock.inner.compact_gates.lock().unwrap().push_back(gate.clone());
        let (tx, rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::new(mock.clone(), tx);
        store.load_sessions().await;
        store.start_draft(SessionScope::chat());
        assert!(store.begin_selection("s-1"));
        let _ = drain(&rx);
        let store_for_task = store.clone();
        let task = tokio::spawn(async move { store_for_task.compact().await });
        for _ in 0..20 {
            if mock.inner.compact_gates.lock().unwrap().is_empty() {
                break;
            }
            tokio::task::yield_now().await;
        }
        assert!(
            mock.inner.compact_gates.lock().unwrap().is_empty(),
            "任务必须已进入 compact()（gate 已被弹出）"
        );
        assert!(store.is_compacting(), "压缩在途时应为 true");
        assert!(
            drain(&rx).iter().any(|event| matches!(event, StoreEvent::Messages)),
            "进入压缩要发 Messages 让 UI 显示「正在压缩上下文…」"
        );
        gate.notify_one();
        task.await.unwrap();
        assert!(!store.is_compacting(), "压缩结束应清标志");
        assert!(
            drain(&rx).iter().any(|event| matches!(event, StoreEvent::Messages)),
            "退出压缩也要发 Messages 让 UI 恢复"
        );
    }

    /// 压缩别的会话完成时不得清掉当前会话的 is_compacting（UX-254b，review/UX-254 低-3）。
    #[tokio::test]
    async fn compact_completion_of_other_session_keeps_current_compacting() {
        let mock = MockApi::new();
        mock.inner.sessions.lock().unwrap().extend([
            AgentSession {
                session_id: "s-1".into(),
                origin: Some("chat".into()),
                ..Default::default()
            },
            AgentSession {
                session_id: "s-2".into(),
                origin: Some("chat".into()),
                ..Default::default()
            },
        ]);
        let gate_a = Arc::new(tokio::sync::Notify::new());
        let gate_b = Arc::new(tokio::sync::Notify::new());
        {
            let mut gates = mock.inner.compact_gates.lock().unwrap();
            gates.push_back(gate_a.clone());
            gates.push_back(gate_b.clone());
        }
        let (tx, rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::new(mock.clone(), tx);
        store.load_sessions().await;
        store.start_draft(SessionScope::chat());
        assert!(store.begin_selection("s-1"));
        let _ = drain(&rx);
        let store_a = store.clone();
        let task_a = tokio::spawn(async move { store_a.compact().await });
        for _ in 0..20 {
            if mock.inner.compact_gates.lock().unwrap().len() == 1 {
                break;
            }
            tokio::task::yield_now().await;
        }
        assert!(
            mock.inner.compact_gates.lock().unwrap().len() == 1,
            "s-1 的 compact 必须已弹出第一个 gate"
        );
        assert!(store.is_compacting());

        // 切到 s-2 并开始压缩 s-2（begin_selection 的 reset_projection 会清掉 s-1 的压缩标志）。
        assert!(store.begin_selection("s-2"));
        let _ = drain(&rx);
        let store_b = store.clone();
        let task_b = tokio::spawn(async move { store_b.compact().await });
        for _ in 0..20 {
            if mock.inner.compact_gates.lock().unwrap().is_empty() {
                break;
            }
            tokio::task::yield_now().await;
        }
        assert!(
            mock.inner.compact_gates.lock().unwrap().is_empty(),
            "s-2 的 compact 必须已弹出第二个 gate"
        );
        assert!(store.is_compacting(), "s-2 压缩在途");

        // 旧的 s-1 压缩此刻返回：不能清掉 s-2 的「压缩中」。
        gate_a.notify_one();
        task_a.await.unwrap();
        assert!(
            store.is_compacting(),
            "别的会话的压缩完成不得清当前会话的 is_compacting"
        );
        gate_b.notify_one();
        task_b.await.unwrap();
        assert!(!store.is_compacting(), "s-2 自己完成才清");
    }

    /// 内存草稿存储：不碰真实文件与密钥环，只记最后一次写入内容（UX-109 单测用）。
    #[derive(Default)]
    struct MemoryDraftStorage {
        files: Mutex<Vec<(String, Vec<u8>)>>,
        writes: Mutex<usize>,
    }

    impl MemoryDraftStorage {
        fn bytes(&self, account: &AccountNamespace) -> Option<Vec<u8>> {
            self.files
                .lock()
                .unwrap()
                .iter()
                .find(|(id, _)| id == account.identifier())
                .map(|(_, bytes)| bytes.clone())
        }

        fn writes(&self) -> usize {
            *self.writes.lock().unwrap()
        }
    }

    impl crate::draft_storage::DraftStorage for MemoryDraftStorage {
        fn read(
            &self,
            account: &AccountNamespace,
        ) -> Result<Option<Vec<u8>>, crate::draft_storage::DraftStorageError> {
            Ok(self.bytes(account))
        }

        fn write(
            &self,
            data: &[u8],
            account: &AccountNamespace,
        ) -> Result<(), crate::draft_storage::DraftStorageError> {
            let mut files = self.files.lock().unwrap();
            files.retain(|(id, _)| id != account.identifier());
            files.push((account.identifier().to_string(), data.to_vec()));
            *self.writes.lock().unwrap() += 1;
            Ok(())
        }
    }

    #[tokio::test]
    async fn flush_drafts_runs_outside_lock_and_keeps_latest_text() {
        let storage = Arc::new(MemoryDraftStorage::default());
        let account = AccountNamespace::new("https://demo.example.test/api/v1", Some(9), None);
        let mock = MockApi::new();
        let (tx, _rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::with_account(mock, tx, account.clone(), Some(storage.clone()));
        store.start_draft(SessionScope::chat());
        let owner = store.draft_owner();
        store.set_draft_text("第一稿", &owner);
        let job = store.begin_flush_drafts().expect("有脏数据就应出落盘任务");
        // 任务尚未执行时就改了新文本：epoch 前进，旧快照必须整条丢弃。
        store.set_draft_text("第二稿", &owner);
        let before = storage.bytes(&account);
        assert!(job.run(), "过期快照按 latest-wins 跳过，仍算成功");
        assert_eq!(
            storage.bytes(&account),
            before,
            "过期快照不得写盘"
        );
        store.flush_drafts();
        let raw = String::from_utf8(storage.bytes(&account).expect("新稿已落盘")).expect("utf8");
        assert!(raw.contains("第二稿"));
        assert!(!raw.contains("第一稿"));
    }

    /// 换账号前必须把旧书的脏草稿刷到旧账号存档（UX-109b/109d 不变量）。
    #[tokio::test]
    async fn configure_account_flushes_previous_account_before_switching() {
        let storage = Arc::new(MemoryDraftStorage::default());
        let account_a = AccountNamespace::new("https://demo.example.test/api/v1", Some(9), None);
        let account_b = AccountNamespace::new("https://demo.example.test/api/v1", Some(10), None);
        let (tx, _rx) = async_channel::unbounded::<StoreEvent>();
        let store =
            CopilotStore::with_account(MockApi::new(), tx, account_a.clone(), Some(storage.clone()));
        store.start_draft(SessionScope::chat());
        let owner = store.draft_owner();
        store.set_draft_text("旧账号草稿", &owner);
        store.configure_account(account_b, Some(storage.clone()));
        let raw =
            String::from_utf8(storage.bytes(&account_a).expect("旧账号草稿已落盘")).expect("utf8");
        assert!(raw.contains("旧账号草稿"), "换账号前旧书必须先落盘");
    }

    /// 变更方法只 mark_dirty，Store 在释放写锁后补投递落盘：不显式调 `flush_drafts`
    /// 也能落盘，且不会在写锁内取读锁死锁（UX-109c 不变量）。
    #[tokio::test]
    async fn mutation_flushes_outside_lock_without_deadlock() {
        let storage = Arc::new(MemoryDraftStorage::default());
        let account = AccountNamespace::new("https://demo.example.test/api/v1", Some(9), None);
        let (tx, _rx) = async_channel::unbounded::<StoreEvent>();
        let store =
            CopilotStore::with_account(MockApi::new(), tx, account.clone(), Some(storage.clone()));
        store.start_draft(SessionScope::chat());
        let owner = store.draft_owner();
        store.set_draft_text("锁外补投递的草稿", &owner);
        // 单测未绑定 runtime：补投递同步执行，断言才有确定性。
        assert!(store.begin_selection("s-1"));
        let raw = String::from_utf8(storage.bytes(&account).expect("不显式 flush_drafts 也应已落盘"))
            .expect("utf8");
        assert!(raw.contains("锁外补投递的草稿"), "变更后必须由 Store 在锁外补投递落盘");
    }

    /// 登出封存前，旧草稿本必须在锁外先落最后一次盘（UX-109c 不变量）。
    #[tokio::test]
    async fn invalidate_flushes_previous_book_before_sealing() {
        let storage = Arc::new(MemoryDraftStorage::default());
        let account = AccountNamespace::new("https://demo.example.test/api/v1", Some(9), None);
        let (tx, _rx) = async_channel::unbounded::<StoreEvent>();
        let store =
            CopilotStore::with_account(MockApi::new(), tx, account.clone(), Some(storage.clone()));
        store.start_draft(SessionScope::chat());
        let owner = store.draft_owner();
        store.set_draft_text("登出前的草稿", &owner);
        store.invalidate();
        let raw = String::from_utf8(storage.bytes(&account).expect("封存前旧书必须已落盘"))
            .expect("utf8");
        assert!(raw.contains("登出前的草稿"), "封存前的最后落盘不得丢失");
        assert!(store.draft().text.is_empty(), "封存后的草稿本已清空");
    }

    /// 同 epoch 的第二份快照在首份写成功后应跳过，不再重复写盘（UX-109c review 低-3）。
    #[tokio::test]
    async fn second_flush_job_for_same_epoch_skips_when_not_dirty() {
        let storage = Arc::new(MemoryDraftStorage::default());
        let account = AccountNamespace::new("https://demo.example.test/api/v1", Some(9), None);
        let (tx, _rx) = async_channel::unbounded::<StoreEvent>();
        let store =
            CopilotStore::with_account(MockApi::new(), tx, account.clone(), Some(storage.clone()));
        store.start_draft(SessionScope::chat());
        let owner = store.draft_owner();
        store.set_draft_text("只该写一次", &owner);
        // 两次快照取自同一脏状态（同 epoch）：模拟 core 补投递 + shell 单飞各投一份。
        let first = store.begin_flush_drafts().expect("第一份");
        let second = store.begin_flush_drafts().expect("第二份");
        let before = storage.writes();
        assert!(first.run());
        assert_eq!(storage.writes(), before + 1, "第一份快照应写入");
        assert!(second.run(), "已不脏的同 epoch 快照跳过仍算成功");
        assert_eq!(storage.writes(), before + 1, "第二份快照不得重复写盘");
    }

    /// 同账号重复认证：新书必须读到旧书最后一次落盘的最新存档（UX-109b/109d 不变量）。
    #[tokio::test]
    async fn configure_account_repeat_same_account_reads_latest_archive() {
        let storage = Arc::new(MemoryDraftStorage::default());
        let account = AccountNamespace::new("https://demo.example.test/api/v1", Some(9), None);
        let (tx, _rx) = async_channel::unbounded::<StoreEvent>();
        let store =
            CopilotStore::with_account(MockApi::new(), tx, account.clone(), Some(storage.clone()));
        store.start_draft(SessionScope::chat());
        let owner = store.draft_owner();
        store.set_draft_text("第一版", &owner);
        store.flush_drafts();
        // 第二版故意不落盘：只有「先刷旧书、再 new 新书」的顺序才能让新书读到第二版
        //（先换书再刷旧书时，DraftBook::new 读盘看到的仍是第一版，UX-109e）。
        store.set_draft_text("第二版", &owner);
        store.configure_account(account.clone(), Some(storage.clone()));
        // 新书自带一条全新的当前空草稿，存档里的旧草稿以「其他本地草稿」形式恢复。
        let restored = store.local_drafts();
        assert_eq!(restored.len(), 1, "存档草稿应恢复为可选草稿");
        assert_eq!(restored[0].text, "第二版", "必须是最新存档而非首版");
    }

    /// 换账号后在途旧 book 的落盘 job 不得改写旧账号文件（UX-109e）。
    #[tokio::test]
    async fn stale_flush_job_after_account_switch_does_not_write() {
        let storage = Arc::new(MemoryDraftStorage::default());
        let account_a = AccountNamespace::new("https://demo.example.test/api/v1", Some(9), None);
        let account_b = AccountNamespace::new("https://demo.example.test/api/v1", Some(10), None);
        let (tx, _rx) = async_channel::unbounded::<StoreEvent>();
        let store =
            CopilotStore::with_account(MockApi::new(), tx, account_a.clone(), Some(storage.clone()));
        store.start_draft(SessionScope::chat());
        let owner = store.draft_owner();
        store.set_draft_text("A 账号旧稿", &owner);
        // 旧 job 快照 = "A 账号旧稿"；随后把 A 稿改成新内容再让 configure_account 落盘，
        // 这样「旧 job 若落盘」会把文件从新内容回退成旧稿，字节对比断言才有区分力（UX-110f）。
        let job = store.begin_flush_drafts().expect("有脏数据");
        store.set_draft_text("A 账号终稿", &owner);
        store.configure_account(account_b.clone(), Some(storage.clone()));
        let after_switch = storage
            .bytes(&account_a)
            .expect("configure_account 已把 A 的脏数据落盘");
        let after_raw = String::from_utf8(after_switch.clone()).expect("utf8");
        assert!(after_raw.contains("A 账号终稿"), "configure 应落盘最新稿");
        assert!(!after_raw.contains("A 账号旧稿"), "旧 job 快照不应覆盖终稿");
        assert!(job.run(), "过期 job 跳过仍算成功");
        assert_eq!(
            storage.bytes(&account_a),
            Some(after_switch),
            "换账号后的旧 job 不得再写旧账号文件"
        );
    }

    #[tokio::test]
    async fn local_draft_send_creates_session_binds_key_and_clears_editor() {
        let mock = MockApi::new();
        mock.set_history("s-new", Vec::new());
        let mut done = AgentStreamEvent::new("done");
        done.message_id = Some(77);
        done.finish_reason = Some("ok".into());
        mock.set_stream(futures_util::stream::iter(vec![frame(delta("收到")), frame(done)]).boxed());
        let (tx, rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::new(mock.clone(), tx);
        store.start_draft(SessionScope::chat());
        let owner = store.draft_owner();
        store.set_draft_text("新会话第一问", &owner);
        let intent = store.intent(Some(SendMode::Message));
        assert!(store.submit_send(intent));
        let _ = wait_for_event(&rx, StoreEvent::StreamFinished).await;
        assert_eq!(store.active_session_id().as_deref(), Some("s-new"));
        assert_eq!(store.draft().text, "");
        assert_eq!(store.draft().key.session_id(), Some("s-new"));
        let messages = store.messages();
        assert_eq!(messages[0].role, MessageRole::User);
        assert_eq!(messages[1].content, "收到");
        assert_eq!(messages[1].server_id, Some(77));
        assert_eq!(mock.inner.created.lock().unwrap().len(), 1);
        assert_eq!(mock.inner.sent.lock().unwrap().len(), 1);
    }

    #[tokio::test]
    async fn local_draft_rejects_protocol_markers_and_empty_text() {
        let mock = MockApi::new();
        let (tx, _rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::new(mock, tx);
        store.start_draft(SessionScope::chat());
        let owner = store.draft_owner();
        store.set_draft_text("正常提问 [当前业务：本委托“虚构” contract_id=1]", &owner);
        let intent = store.intent(Some(SendMode::Message));
        assert!(!store.submit_send(intent));
        let error = store.error_message().expect("error");
        assert!(error.contains("引用或归属标记"));
        store.set_draft_text("   ", &owner);
        let intent = store.intent(Some(SendMode::Message));
        assert!(!store.submit_send(intent));
    }

    /// 同一无效 intent 重复提交：每次都保留本次真实拒绝原因，不退化成兜底文案（UX-249e）。
    #[tokio::test]
    async fn repeated_invalid_submit_keeps_the_real_reason() {
        let mock = MockApi::new();
        let (tx, _rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::new(mock, tx);
        store.start_draft(SessionScope::chat());
        let owner = store.draft_owner();
        store.set_draft_text("正文含 [当前业务：本委托“虚构” contract_id=1]", &owner);
        for attempt in 0..2 {
            let intent = store.intent(Some(SendMode::Message));
            assert!(!store.submit_send(intent), "attempt {attempt}");
            let error = store.error_message().expect("必须留错误");
            assert!(error.contains("引用或归属标记"), "attempt {attempt}: {error}");
        }
        // 陈旧 owner 拒绝也要写原因（以前这一支不设 error，shell 只能弹旧错或兜底）。
        let stale_intent = store.intent(Some(SendMode::Message));
        store.start_draft(SessionScope::chat());
        store.set_draft_text("新稿", &store.draft_owner());
        assert!(!store.submit_send(stale_intent));
        let error = store.error_message().expect("陈旧 owner 也必须有原因");
        assert!(error.contains("草稿已变化"), "{error}");
    }

    #[tokio::test]
    async fn replay_ignores_non_control_frames_and_dedupes_ui_requests() {
        use crate::run_registry::SessionRun;
        let mock = MockApi::new();
        let (tx, _rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::new(mock, tx);
        store.start_draft(SessionScope::chat());
        let scope = SessionScope::chat();
        let intent = store.intent(Some(SendMode::Message));
        let draft = store.draft();
        let snapshot = SendSnapshot::new(intent, draft, scope.clone(), Vec::new(), None, None);
        let mut run = SessionRun::new(&snapshot, None, false);
        let mut delta_event = AgentStreamEvent::new("delta");
        delta_event.content = Some("重放正文".into());
        assert!(!run.accept(&delta_event, None, true));
        let mut approval = AgentStreamEvent::new("approval_request");
        approval.approval_id = Some("ap-9".into());
        assert!(run.accept(&approval, None, true));
        let mut action = AgentStreamEvent::new("ui_action");
        action.call_id = Some("call-1".into());
        action.action = Some("ui_copilot_open".into());
        assert!(run.accept(&action, None, false));
        assert!(run.handled.insert("action:call-1".into()));
        assert!(!run.handled.insert("action:call-1".into()));
    }

    /// MCP 服务列表 / 开关 / 拨测 / 删除与全局审批模式都要能把 store 里的快照推到最新。
    #[tokio::test]
    async fn mcp_servers_and_global_approval_mode_round_trip() {
        let mock = MockApi::new();
        *mock.inner.mcp_servers.lock().unwrap() = McpServerListOut {
            builtin_servers: Vec::new(),
            external_servers: vec![ExternalMcpServerOut {
                id: "s1".into(),
                title: "虚构服务".into(),
                url: "https://example.invalid/mcp".into(),
                enabled: true,
                approval_mode: "confirm_writes".into(),
                ..Default::default()
            }],
            can_manage_firm: false,
        };
        let (tx, _rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::new(mock.clone(), tx);

        store.load_mcp_servers().await;
        assert_eq!(store.mcp_servers().external_servers.len(), 1);

        let created = store
            .create_mcp_server(McpServerCreateRequest::new(
                "虚构新服务",
                "https://example.invalid/mcp2",
            ))
            .await
            .expect("create");
        assert_eq!(created.id, "s-new");
        assert!(store.mcp_servers().server("s-new").is_some());

        let updated = store
            .update_mcp_server(
                "s1",
                McpServerUpdateRequest {
                    title: Some("改过的标题".into()),
                    ..Default::default()
                },
            )
            .await
            .expect("update");
        assert_eq!(updated.title, "改过的标题");
        assert_eq!(store.mcp_servers().server("s1").unwrap().title, "改过的标题");

        store.toggle_mcp_server("s1", false).await;
        assert!(!store.mcp_servers().server("s1").unwrap().enabled);
        // 开关回执只带 id/enabled：其他字段变空也得保住列表里那一台不重复。
        assert_eq!(store.mcp_servers().external_servers.len(), 2);

        let probe = store.probe_mcp_server("s1").await.expect("probe");
        assert!(probe.ok);
        assert_eq!(
            store.mcp_servers().server("s1").unwrap().tool_count,
            4
        );
        assert_eq!(
            store.mcp_servers().server("s1").unwrap().last_probe_status,
            "ok"
        );

        store.delete_mcp_server("s1").await;
        assert!(store.mcp_servers().server("s1").is_none());
        assert_eq!(store.mcp_servers().external_servers.len(), 1);

        // 全局审批模式：默认 ask；改成 allow_all 以后端回执为准。
        assert_eq!(
            store.global_approval_mode().resolved_mode(),
            GlobalApprovalMode::Ask
        );
        store.load_global_approval_mode().await;
        store
            .set_global_approval_mode(GlobalApprovalMode::AllowAll)
            .await;
        let mode = store.global_approval_mode();
        assert_eq!(mode.resolved_mode(), GlobalApprovalMode::AllowAll);
        assert_eq!(mode.mode, "allow_all");
        assert!(mode.critical_protected);
        assert_eq!(
            mock.inner.approval_mode.lock().unwrap().mode,
            "allow_all".to_string()
        );
    }

    /// 新建技能直接入列表；删除以后端确认后才摸掉。
    #[tokio::test]
    async fn skill_create_and_delete_keep_list_in_sync() {
        let mock = MockApi::new();
        let (tx, _rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::new(mock.clone(), tx);

        let created = store
            .create_skill(SkillCreateRequest::new("虚构技能", "说明", "正文"))
            .await
            .expect("created");
        assert_eq!(created.key, "skill:new-1");
        assert_eq!(store.skills().len(), 1);
        assert_eq!(store.skills()[0].title, "虚构技能");
        assert_eq!(mock.inner.created_skills.lock().unwrap().len(), 1);

        // 同名 key 再次创建是替换，不重复追加。
        store
            .create_skill(SkillCreateRequest::new("虚构技能二版", "说明", "正文"))
            .await
            .expect("created again");
        assert_eq!(store.skills().len(), 1);
        assert_eq!(store.skills()[0].title, "虚构技能二版");

        store.delete_skill("skill:new-1").await;
        assert!(store.skills().is_empty());
        assert_eq!(
            mock.inner.deleted_skills.lock().unwrap().as_slice(),
            ["skill:new-1".to_string()]
        );
    }

    /// `device_tool_call` 帧：白名单外的工具 / 不合格的 call_id 一律丢弃；
    /// 同一帧重放不能重复入队；律师拒绝时回执 `denied`。
    #[tokio::test]
    async fn device_tool_call_frame_enqueues_whitelisted_calls_once() {
        let mock = MockApi::new();
        mock.inner.sessions.lock().unwrap().push(AgentSession {
            session_id: "s-1".into(),
            title: "虚构会话".into(),
            origin: Some("chat".into()),
            ..Default::default()
        });
        mock.set_history("s-1", Vec::new());

        let mut allowed = AgentStreamEvent::new("device_tool_call");
        allowed.call_id = Some("call-1".into());
        allowed.tool_name = Some("local_folder_list_and_grep".into());
        allowed.tool_args = Some(serde_json::json!({"subpath": "参考"}));
        allowed.requires_approval = Some(true);
        let mut unknown_tool = AgentStreamEvent::new("device_tool_call");
        unknown_tool.call_id = Some("call-2".into());
        unknown_tool.tool_name = Some("local_shell_exec".into());
        let mut bad_id = AgentStreamEvent::new("device_tool_call");
        bad_id.call_id = Some("call/3".into());
        bad_id.tool_name = Some("local_folder_list_and_grep".into());
        let mut done = AgentStreamEvent::new("done");
        done.message_id = Some(9);
        done.finish_reason = Some("ok".into());
        mock.set_stream(
            futures_util::stream::iter(vec![
                frame(allowed.clone()),
                // 同一 call_id 重放一次（同轮内去重）。
                frame(allowed),
                frame(unknown_tool),
                frame(bad_id),
                frame(done),
            ])
            .boxed(),
        );
        let (tx, rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::new(mock.clone(), tx);
        store.load_sessions().await;
        store.select_session("s-1").await;
        drain(&rx);

        assert!(
            store
                .send(
                    "虚构提问".to_string(),
                    vec![AgentSpec {
                        kind: "pi".into(),
                        model: None,
                        thinking_level: None,
                    }],
                )
                .await
        );
        wait_for_event(&rx, StoreEvent::StreamFinished).await;

        let pending = store.device_tool_pending();
        assert_eq!(pending.len(), 1, "{pending:?}");
        assert_eq!(pending[0].call_id, "call-1");
        assert_eq!(pending[0].session_id, "s-1");
        assert!(pending[0].request.requires_approval);
        // 未注入授权目录 → 范围名为空，执行也一律 denied。
        assert_eq!(store.device_tool_scope_name(), None);

        store.resolve_device_tool_call("call-1", false).await;
        assert!(store.device_tool_pending().is_empty());
        let results = mock.inner.device_tool_results.lock().unwrap().clone();
        assert_eq!(results.len(), 1);
        assert_eq!(
            results[0].status,
            crate::device_tool::LocalDeviceToolResultStatus::Denied
        );
        assert_eq!(results[0].output, "律师已拒绝本次本地工具执行");
        assert_eq!(results[0].tool_name, "local_folder_list_and_grep");

        // 对已决定的 call_id 再点一次：不重执行、不重复上行。
        store.resolve_device_tool_call("call-1", true).await;
        assert_eq!(mock.inner.device_tool_results.lock().unwrap().len(), 1);
    }

    /// 授权目录注入后允许执行：回执带真实目录列表；未授权时即使允许也 denied（fail-closed）。
    #[tokio::test]
    async fn device_tool_call_executes_only_inside_authorized_scope() {
        let mock = MockApi::new();
        mock.inner.sessions.lock().unwrap().push(AgentSession {
            session_id: "s-1".into(),
            title: "虚构会话".into(),
            origin: Some("chat".into()),
            ..Default::default()
        });
        mock.set_history("s-1", Vec::new());
        let root = std::env::temp_dir().join(format!("fachuan-store-device-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(root.join("参考")).unwrap();
        std::fs::write(root.join("参考").join("notes.md"), "虚构条款").unwrap();

        let mut first = AgentStreamEvent::new("device_tool_call");
        first.call_id = Some("call-1".into());
        first.tool_name = Some("local_folder_list_and_grep".into());
        first.tool_args = Some(serde_json::json!({"subpath": "参考"}));
        let mut second = AgentStreamEvent::new("device_tool_call");
        second.call_id = Some("call-2".into());
        second.tool_name = Some("local_folder_list_and_grep".into());
        second.tool_args = Some(serde_json::json!({"keyword": "条款"}));
        let mut done = AgentStreamEvent::new("done");
        done.message_id = Some(11);
        done.finish_reason = Some("ok".into());
        mock.set_stream(
            futures_util::stream::iter(vec![frame(first), frame(second), frame(done)]).boxed(),
        );
        let (tx, rx) = async_channel::unbounded::<StoreEvent>();
        let store = CopilotStore::new(mock.clone(), tx);
        store.load_sessions().await;
        store.select_session("s-1").await;
        drain(&rx);
        store.send(
            "虚构提问".to_string(),
            vec![AgentSpec {
                kind: "pi".into(),
                model: None,
                thinking_level: None,
            }],
        )
        .await;
        wait_for_event(&rx, StoreEvent::StreamFinished).await;
        assert_eq!(store.device_tool_pending().len(), 2);

        // 尚未授权目录：允许也 denied，不猜路径。
        store.resolve_device_tool_call("call-1", true).await;
        let results = mock.inner.device_tool_results.lock().unwrap().clone();
        assert_eq!(results.len(), 1);
        assert_eq!(
            results[0].status,
            crate::device_tool::LocalDeviceToolResultStatus::Denied
        );
        assert!(results[0].output.contains("尚未授权本机参考目录"));

        store.set_device_tool_scope(Some(crate::device_tool::LocalDeviceToolScope::new(
            &root,
            Some("虚构参考目录"),
        )));
        assert_eq!(
            store.device_tool_scope_name().as_deref(),
            Some("虚构参考目录")
        );
        store.resolve_device_tool_call("call-2", true).await;
        let results = mock.inner.device_tool_results.lock().unwrap().clone();
        assert_eq!(results.len(), 2);
        assert_eq!(
            results[1].status,
            crate::device_tool::LocalDeviceToolResultStatus::Ok
        );
        assert!(results[1].output.contains("参考/notes.md"), "{}", results[1].output);
        assert!(store.device_tool_pending().is_empty());

        store.set_device_tool_scope(None);
        assert_eq!(store.device_tool_scope_name(), None);
        let _ = std::fs::remove_dir_all(&root);
    }
}
