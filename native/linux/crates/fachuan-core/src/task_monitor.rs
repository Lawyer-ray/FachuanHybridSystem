//! App-level monitoring of background tasks and pending cards.
//!
//! Pragmatic subset of Apple's `TaskMonitor.swift`: the data models
//! (`TaskItem`, `TaskNotice`, the pending index with its merge rules), the task
//! state machine (sticky terminal states, one notice per terminal transition)
//! and a single `poll_once()` pass. Apple owns a timer loop with presence
//! tracking inside the kit; core spawns nothing — the shell calls
//! [`TaskMonitor::poll_once`] on its own interval and drains
//! [`TaskMonitor::take_notices`].
//!
//! The pending index is the part with the sharpest edges:
//!
//! * entries are deduplicated by `(account, session_id, kind, item_id)`, so an
//!   SSE frame and a full snapshot describe one entry;
//! * a locally decided entry leaves a **tombstone** — a later, older snapshot
//!   must not resurrect it;
//! * a snapshot only deletes entries that arrived *before* the snapshot began
//!   (`arrived_seq <= snapshot_started_at`), so an in-flight SSE arrival is
//!   never swallowed by a snapshot that raced it;
//! * `/agent/questions/pending` is capped at 20 rows server-side, so a full
//!   page is not a complete snapshot and deletes nothing.
//!
//! Deviation from Apple: `PendingEntry::stale` reflects `waiter_dead` only.
//! Apple also expires an approval whose offline window passed
//! (`ApprovalWindow.isExpiredOffline`), which lives in lane A1's
//! `background_model`; core keeps the field so the rule can be attached without
//! churning this API.

use std::collections::{BTreeSet, HashMap, HashSet};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{SystemTime, UNIX_EPOCH};

use crate::live_api::CopilotAPI;
use crate::models::{
    AgentSession, AgentTaskReceipt, BackgroundOut, PendingApproval, PendingQuestion, SessionScope,
};

/// How often the shell polls when a poll pass succeeded.
pub const ACTIVE_POLL_SECONDS: u64 = 8;
pub const IDLE_POLL_SECONDS: u64 = 30;

/// Server page cap of `GET /agent/questions/pending`.
const PENDING_QUESTIONS_PAGE_LIMIT: usize = 20;

/// Lifecycle of one background task.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TaskItemState {
    Queued,
    Running,
    Succeeded,
    Failed,
    Cancelled,
    Unknown,
}

impl TaskItemState {
    pub fn parse(raw: Option<&str>) -> Self {
        match raw.map(|value| value.trim().to_ascii_lowercase()).as_deref() {
            Some("queued") => TaskItemState::Queued,
            Some("running") => TaskItemState::Running,
            Some("succeeded") => TaskItemState::Succeeded,
            Some("failed") => TaskItemState::Failed,
            Some("cancelled") => TaskItemState::Cancelled,
            _ => TaskItemState::Unknown,
        }
    }

    pub fn as_str(&self) -> &'static str {
        match self {
            TaskItemState::Queued => "queued",
            TaskItemState::Running => "running",
            TaskItemState::Succeeded => "succeeded",
            TaskItemState::Failed => "failed",
            TaskItemState::Cancelled => "cancelled",
            TaskItemState::Unknown => "unknown",
        }
    }

    pub fn is_active(&self) -> bool {
        matches!(self, TaskItemState::Queued | TaskItemState::Running)
    }

    pub fn is_terminal(&self) -> bool {
        matches!(
            self,
            TaskItemState::Succeeded | TaskItemState::Failed | TaskItemState::Cancelled
        )
    }
}

/// How confident we are that a row really is a background task.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TaskVerification {
    /// Confirmed by `origin == "task"` in the session list or by a task receipt.
    VerifiedTask,
    /// The session vanished or its task id changed; the row is kept for review.
    Unavailable,
}

/// One background task, keyed by its session id.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TaskItem {
    pub session_id: String,
    pub task_id: Option<String>,
    pub title: String,
    pub state: TaskItemState,
    pub task_error: Option<String>,
    pub task_finished_at: Option<String>,
    pub updated_at: Option<String>,
    pub scope: Option<SessionScope>,
    pub verification: TaskVerification,
}

impl TaskItem {
    pub fn id(&self) -> &str {
        &self.session_id
    }

    /// Version string of a terminal row; used as the notice dedupe suffix.
    pub fn terminal_version(&self) -> String {
        self.task_finished_at
            .clone()
            .or_else(|| self.updated_at.clone())
            .unwrap_or_default()
    }
}

/// A user-facing notification for one terminal transition. It carries a generic
/// title/body on purpose: never a case name, session title, error body or tool
/// argument (it may be rendered on a lock screen).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TaskNotice {
    pub account_id: String,
    pub session_id: String,
    pub task_id: Option<String>,
    pub state: TaskItemState,
    pub version: String,
}

impl TaskNotice {
    pub fn dedupe_key(&self) -> String {
        format!(
            "{}|{}|{}|{}|{}",
            self.account_id,
            self.session_id,
            self.task_id.clone().unwrap_or_default(),
            self.state.as_str(),
            self.version
        )
    }

    pub fn title(&self) -> &'static str {
        match self.state {
            TaskItemState::Succeeded => "后台任务已完成",
            TaskItemState::Failed => "后台任务失败",
            TaskItemState::Cancelled => "后台任务已取消",
            _ => "后台任务状态更新",
        }
    }

    pub fn body(&self) -> &'static str {
        match self.state {
            TaskItemState::Succeeded => "一项后台任务已完成，打开法穿查看。",
            TaskItemState::Failed => "一项后台任务未完成，打开法穿查看。",
            TaskItemState::Cancelled => "一项后台任务已取消。",
            _ => "一项后台任务状态已更新，打开法穿查看。",
        }
    }
}

/// Which kind of pending card an entry holds.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum PendingKind {
    Approval,
    Question,
}

impl PendingKind {
    pub fn as_str(&self) -> &'static str {
        match self {
            PendingKind::Approval => "approval",
            PendingKind::Question => "question",
        }
    }
}

/// Where an entry was last seen. Snapshots and SSE frames merge, never replace.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum PendingSource {
    Sse,
    Snapshot,
    Observed,
}

/// Whether the entry's session is one we can currently act on.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PendingOwnership {
    VerifiedSession,
    UnverifiedSession,
    Unassigned,
}

/// Identity of a pending card: `(account, session_id, kind, item_id)`.
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct PendingKey {
    pub account_id: String,
    /// Empty means the server gave no session id; it never matches a session.
    pub session_id: String,
    pub kind: PendingKind,
    pub item_id: String,
}

impl PendingKey {
    pub fn new(account_id: &str, session_id: Option<&str>, kind: PendingKind, item_id: &str) -> Self {
        Self {
            account_id: account_id.to_string(),
            session_id: normalize(session_id),
            kind,
            item_id: item_id.to_string(),
        }
    }
}

fn normalize(value: Option<&str>) -> String {
    value.map(|value| value.trim().to_string()).unwrap_or_default()
}

/// One pending card as merged from every source.
#[derive(Debug, Clone, PartialEq)]
pub struct PendingEntry {
    pub key: PendingKey,
    pub approval: Option<PendingApproval>,
    pub question: Option<PendingQuestion>,
    pub sources: BTreeSet<PendingSource>,
    pub ownership: PendingOwnership,
    pub stale: bool,
    pub arrived_seq: u64,
}

impl PendingEntry {
    pub fn id(&self) -> String {
        format!(
            "{}|{}|{}",
            self.key.session_id,
            self.key.kind.as_str(),
            self.key.item_id
        )
    }

    /// Only a non-stale entry of a verified session may be decided/answered.
    pub fn is_actionable(&self) -> bool {
        self.ownership == PendingOwnership::VerifiedSession && !self.stale
    }
}

/// The pending index shared by SSE frames and full snapshots.
#[derive(Debug, Clone, PartialEq)]
pub struct PendingIndex {
    account_id: String,
    entries: HashMap<PendingKey, PendingEntry>,
    /// Tombstones of locally decided entries.
    handled: HashSet<PendingKey>,
    sequence: u64,
}

impl PendingIndex {
    pub fn new(account_id: &str) -> Self {
        Self {
            account_id: account_id.to_string(),
            entries: HashMap::new(),
            handled: HashSet::new(),
            sequence: 0,
        }
    }

    pub fn account_id(&self) -> &str {
        &self.account_id
    }

    /// Sequence watermark a snapshot starts from.
    pub fn begin_snapshot(&self) -> u64 {
        self.sequence
    }

    fn make_key(&self, item_id: &str, session_id: Option<&str>, kind: PendingKind) -> PendingKey {
        PendingKey::new(&self.account_id, session_id, kind, item_id)
    }

    fn ownership(&self, session_id: &str, verified: &HashSet<String>) -> PendingOwnership {
        if session_id.is_empty() {
            PendingOwnership::Unassigned
        } else if verified.contains(session_id) {
            PendingOwnership::VerifiedSession
        } else {
            PendingOwnership::UnverifiedSession
        }
    }

    /// Field-wise merge: a snapshot may be sparser than the SSE frame that
    /// created the entry, so empty incoming fields never erase known ones.
    /// Only a snapshot's `waiter_dead` may clear the flag (it is authoritative
    /// about who is still waiting); an SSE `waiter_dead` only ever sets it.
    fn merge_approval(
        existing: Option<&PendingApproval>,
        incoming: &PendingApproval,
        from_snapshot: bool,
    ) -> PendingApproval {
        let Some(existing) = existing else {
            return incoming.clone();
        };
        let mut out = existing.clone();
        if !incoming.tool_name.is_empty() {
            out.tool_name = incoming.tool_name.clone();
        }
        if !is_empty_object(&incoming.tool_args) {
            out.tool_args = incoming.tool_args.clone();
        }
        if !incoming.message.is_empty() {
            out.message = incoming.message.clone();
        }
        if let Some(risk) = incoming.risk_level.as_deref().filter(|risk| !risk.is_empty()) {
            out.risk_level = Some(risk.to_string());
        }
        if incoming.needs_second_confirmation {
            out.needs_second_confirmation = true;
        }
        if let Some(agent) = incoming.agent.as_deref().filter(|agent| !agent.is_empty()) {
            out.agent = Some(agent.to_string());
        }
        if let Some(created) = incoming.created_at.as_deref().filter(|value| !value.is_empty()) {
            out.created_at = Some(created.to_string());
        }
        if normalize(out.session_id.as_deref()).is_empty() {
            if !normalize(incoming.session_id.as_deref()).is_empty() {
                out.session_id = incoming.session_id.clone();
            }
        }
        if from_snapshot {
            out.waiter_dead = incoming.waiter_dead;
        } else if incoming.waiter_dead {
            out.waiter_dead = true;
        }
        out
    }

    fn merge_question(existing: Option<&PendingQuestion>, incoming: &PendingQuestion) -> PendingQuestion {
        let Some(existing) = existing else {
            return incoming.clone();
        };
        let mut out = existing.clone();
        if !incoming.questions.is_empty() && out.questions.is_empty() {
            out.questions = incoming.questions.clone();
        }
        if out.timeout_seconds.is_none() {
            out.timeout_seconds = incoming.timeout_seconds;
        }
        if let Some(agent) = incoming.agent_kind.as_deref().filter(|agent| !agent.is_empty()) {
            out.agent_kind = Some(agent.to_string());
        }
        if let Some(submitted) = incoming.submitted.as_deref().filter(|value| !value.is_empty()) {
            out.submitted = Some(submitted.to_string());
        }
        if let Some(created) = incoming.created_at.as_deref().filter(|value| !value.is_empty()) {
            out.created_at = Some(created.to_string());
        }
        if normalize(Some(out.session_id.as_str())).is_empty()
            && !normalize(Some(incoming.session_id.as_str())).is_empty()
        {
            out.session_id = incoming.session_id.clone();
        }
        out
    }

    fn upsert_approval(
        &mut self,
        row: &PendingApproval,
        verified: &HashSet<String>,
        source: PendingSource,
    ) {
        let item_id = row.approval_id.trim();
        if item_id.is_empty() {
            return;
        }
        let sid = normalize(row.session_id.as_deref());
        let key = self.make_key(item_id, Some(&sid), PendingKind::Approval);
        if self.handled.contains(&key) {
            return;
        }
        let existing = self.entries.get(&key).cloned();
        let seq = match &existing {
            Some(existing) => existing.arrived_seq,
            None => {
                self.sequence = self.sequence.wrapping_add(1);
                self.sequence
            }
        };
        let merged = Self::merge_approval(
            existing.as_ref().and_then(|entry| entry.approval.as_ref()),
            row,
            source == PendingSource::Snapshot,
        );
        let mut sources = existing
            .as_ref()
            .map(|entry| entry.sources.clone())
            .unwrap_or_default();
        sources.insert(source);
        let ownership = self.ownership(&sid, verified);
        let stale = merged.waiter_dead;
        self.entries.insert(
            key.clone(),
            PendingEntry {
                key,
                approval: Some(merged),
                question: None,
                sources,
                ownership,
                stale,
                arrived_seq: seq,
            },
        );
    }

    fn upsert_question(
        &mut self,
        row: &PendingQuestion,
        verified: &HashSet<String>,
        source: PendingSource,
    ) {
        let item_id = row.question_id.trim();
        if item_id.is_empty() {
            return;
        }
        let sid = normalize(Some(row.session_id.as_str()));
        let key = self.make_key(item_id, Some(&sid), PendingKind::Question);
        if self.handled.contains(&key) {
            return;
        }
        let existing = self.entries.get(&key).cloned();
        let seq = match &existing {
            Some(existing) => existing.arrived_seq,
            None => {
                self.sequence = self.sequence.wrapping_add(1);
                self.sequence
            }
        };
        let merged = Self::merge_question(
            existing.as_ref().and_then(|entry| entry.question.as_ref()),
            row,
        );
        let mut sources = existing
            .as_ref()
            .map(|entry| entry.sources.clone())
            .unwrap_or_default();
        sources.insert(source);
        let ownership = self.ownership(&sid, verified);
        self.entries.insert(
            key.clone(),
            PendingEntry {
                key,
                approval: None,
                question: Some(merged),
                sources,
                ownership,
                stale: false,
                arrived_seq: seq,
            },
        );
    }

    pub fn ingest_sse_approval(&mut self, row: &PendingApproval, verified_session_ids: &HashSet<String>) {
        self.upsert_approval(row, verified_session_ids, PendingSource::Sse);
    }

    pub fn ingest_sse_question(&mut self, row: &PendingQuestion, verified_session_ids: &HashSet<String>) {
        self.upsert_question(row, verified_session_ids, PendingSource::Sse);
    }

    /// Merge a full approval snapshot. `complete == false` means "merge only".
    pub fn merge_approvals_snapshot(
        &mut self,
        rows: &[PendingApproval],
        verified_session_ids: &HashSet<String>,
        started_at: u64,
        complete: bool,
    ) {
        let mut seen: HashSet<PendingKey> = HashSet::new();
        for row in rows {
            let sid = normalize(row.session_id.as_deref());
            seen.insert(self.make_key(&row.approval_id, Some(&sid), PendingKind::Approval));
            self.upsert_approval(row, verified_session_ids, PendingSource::Snapshot);
        }
        if !complete {
            return;
        }
        let doomed: Vec<PendingKey> = self
            .entries
            .iter()
            .filter(|(key, entry)| {
                key.kind == PendingKind::Approval
                    && !seen.contains(key)
                    && entry.arrived_seq <= started_at
            })
            .map(|(key, _)| key.clone())
            .collect();
        for key in doomed {
            self.entries.remove(&key);
        }
    }

    /// Merge a question snapshot. `complete` must be `false` for a full server
    /// page (the endpoint is capped), otherwise absent rows would be deleted.
    pub fn merge_questions_snapshot(
        &mut self,
        rows: &[PendingQuestion],
        verified_session_ids: &HashSet<String>,
        started_at: u64,
        complete: bool,
    ) {
        let mut seen: HashSet<PendingKey> = HashSet::new();
        for row in rows {
            let sid = normalize(Some(row.session_id.as_str()));
            seen.insert(self.make_key(&row.question_id, Some(&sid), PendingKind::Question));
            self.upsert_question(row, verified_session_ids, PendingSource::Snapshot);
        }
        if !complete {
            return;
        }
        let doomed: Vec<PendingKey> = self
            .entries
            .iter()
            .filter(|(key, entry)| {
                key.kind == PendingKind::Question
                    && !seen.contains(key)
                    && entry.arrived_seq <= started_at
            })
            .map(|(key, _)| key.clone())
            .collect();
        for key in doomed {
            self.entries.remove(&key);
        }
    }

    /// Partial observation (e.g. a recovery pass that happened to read the
    /// current session's cards): merge only, never delete.
    pub fn observe_approvals(&mut self, rows: &[PendingApproval], verified_session_ids: &HashSet<String>) {
        for row in rows {
            self.upsert_approval(row, verified_session_ids, PendingSource::Observed);
        }
    }

    pub fn observe_questions(&mut self, rows: &[PendingQuestion], verified_session_ids: &HashSet<String>) {
        for row in rows {
            self.upsert_question(row, verified_session_ids, PendingSource::Observed);
        }
    }

    /// Tombstone a locally decided card.
    pub fn mark_handled(&mut self, key: PendingKey) {
        self.entries.remove(&key);
        self.handled.insert(key);
        self.sequence = self.sequence.wrapping_add(1);
    }

    pub fn key_for_approval(&self, approval_id: &str, session_id: Option<&str>) -> PendingKey {
        self.make_key(approval_id, session_id, PendingKind::Approval)
    }

    pub fn key_for_question(&self, question_id: &str, session_id: Option<&str>) -> PendingKey {
        self.make_key(question_id, session_id, PendingKind::Question)
    }

    pub fn entry_for_approval(&self, approval: &PendingApproval) -> Option<&PendingEntry> {
        if approval.approval_id.is_empty() {
            return None;
        }
        self.entries
            .get(&self.make_key(&approval.approval_id, approval.session_id.as_deref(), PendingKind::Approval))
    }

    pub fn entry_for_question(&self, question: &PendingQuestion) -> Option<&PendingEntry> {
        if question.question_id.is_empty() {
            return None;
        }
        self.entries.get(&self.make_key(
            &question.question_id,
            Some(question.session_id.as_str()),
            PendingKind::Question,
        ))
    }

    pub fn approvals_for_session(&self, session_id: Option<&str>) -> Vec<PendingApproval> {
        let Some(session_id) = session_id.filter(|id| !id.is_empty()) else {
            return Vec::new();
        };
        let mut rows: Vec<&PendingEntry> = self
            .entries
            .values()
            .filter(|entry| {
                entry.key.kind == PendingKind::Approval
                    && entry.key.session_id == session_id
                    && entry.ownership == PendingOwnership::VerifiedSession
            })
            .collect();
        rows.sort_by_key(|entry| entry.arrived_seq);
        rows.into_iter().filter_map(|entry| entry.approval.clone()).collect()
    }

    pub fn questions_for_session(&self, session_id: Option<&str>) -> Vec<PendingQuestion> {
        let Some(session_id) = session_id.filter(|id| !id.is_empty()) else {
            return Vec::new();
        };
        let mut rows: Vec<&PendingEntry> = self
            .entries
            .values()
            .filter(|entry| {
                entry.key.kind == PendingKind::Question
                    && entry.key.session_id == session_id
                    && entry.ownership == PendingOwnership::VerifiedSession
            })
            .collect();
        rows.sort_by_key(|entry| entry.arrived_seq);
        rows.into_iter().filter_map(|entry| entry.question.clone()).collect()
    }

    pub fn unassigned_entries(&self) -> Vec<PendingEntry> {
        self.entries_by_ownership(PendingOwnership::Unassigned)
    }

    pub fn unverified_entries(&self) -> Vec<PendingEntry> {
        self.entries_by_ownership(PendingOwnership::UnverifiedSession)
    }

    fn entries_by_ownership(&self, ownership: PendingOwnership) -> Vec<PendingEntry> {
        let mut rows: Vec<PendingEntry> = self
            .entries
            .values()
            .filter(|entry| entry.ownership == ownership)
            .cloned()
            .collect();
        rows.sort_by_key(|entry| entry.arrived_seq);
        rows
    }

    pub fn all_entries(&self) -> Vec<PendingEntry> {
        let mut rows: Vec<PendingEntry> = self.entries.values().cloned().collect();
        rows.sort_by_key(|entry| entry.arrived_seq);
        rows
    }

    pub fn is_handled(&self, key: &PendingKey) -> bool {
        self.handled.contains(key)
    }

    pub fn len(&self) -> usize {
        self.entries.len()
    }

    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }
}

fn is_empty_object(value: &serde_json::Value) -> bool {
    match value {
        serde_json::Value::Null => true,
        serde_json::Value::Object(map) => map.is_empty(),
        _ => false,
    }
}

/// Outcome of one poll pass, so the shell can pick its next interval.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TaskSyncState {
    Initial,
    Fresh,
    Stale,
    Unauthorized,
}

/// A pending card observed live (SSE) or in a recovery snapshot.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct PendingEvent {
    pub session_id: Option<String>,
    pub approval: Option<PendingApproval>,
    pub question: Option<PendingQuestion>,
}

struct TaskMonitorState {
    tasks: Vec<TaskItem>,
    pending: PendingIndex,
    background: HashMap<String, BackgroundOut>,
    verified_sessions: HashSet<String>,
    last_listed: HashSet<String>,
    terminal_observed: HashMap<String, TaskItemState>,
    active_observed: HashSet<String>,
    notified: HashSet<String>,
    notices: Vec<TaskNotice>,
    sessions_state: TaskSyncState,
    pending_state: TaskSyncState,
}

impl TaskMonitorState {
    fn base_key(&self, account_id: &str, session_id: &str, task_id: Option<&str>) -> String {
        format!("{account_id}|{session_id}|{}", task_id.unwrap_or_default())
    }

    fn upsert_task(&mut self, item: TaskItem) {
        match self
            .tasks
            .iter_mut()
            .find(|existing| existing.session_id == item.session_id)
        {
            Some(slot) => *slot = item,
            None => self.tasks.push(item),
        }
        self.tasks.sort_by(|left, right| {
            right
                .updated_at
                .clone()
                .unwrap_or_default()
                .cmp(&left.updated_at.clone().unwrap_or_default())
        });
    }

    /// Sticky terminal states: an observed terminal state is never downgraded
    /// back to running by a lagging list.
    fn resolve_state(&mut self, base_key: &str, parsed: TaskItemState) -> TaskItemState {
        if let Some(prior) = self.terminal_observed.get(base_key).copied() {
            if prior.is_terminal() && (parsed.is_active() || parsed == TaskItemState::Unknown) {
                return prior;
            }
        }
        if parsed.is_terminal() {
            self.terminal_observed.insert(base_key.to_string(), parsed);
        }
        parsed
    }

    /// Emit one notice per terminal transition, deduplicated by its key.
    fn handle_transition(&mut self, account_id: &str, item: &TaskItem) {
        let base_key = self.base_key(account_id, &item.session_id, item.task_id.as_deref());
        if item.state.is_active() {
            self.active_observed.insert(base_key);
            return;
        }
        if !item.state.is_terminal() {
            return;
        }
        self.terminal_observed.insert(base_key.clone(), item.state);
        if !self.active_observed.remove(&base_key) {
            return;
        }
        let notice = TaskNotice {
            account_id: account_id.to_string(),
            session_id: item.session_id.clone(),
            task_id: item.task_id.clone(),
            state: item.state,
            version: item.terminal_version(),
        };
        if self.notified.insert(notice.dedupe_key()) {
            self.notices.push(notice);
        }
    }
}

/// Monitors background tasks and pending cards for one account.
///
/// The shell owns the interval: call [`TaskMonitor::poll_once`] on a timer and
/// drain [`TaskMonitor::take_notices`] afterwards.
pub struct TaskMonitor {
    api: Arc<dyn CopilotAPI>,
    account_id: String,
    state: Mutex<TaskMonitorState>,
}

impl TaskMonitor {
    pub fn new(api: Arc<dyn CopilotAPI>, account_id: &str) -> Self {
        Self {
            api,
            account_id: account_id.to_string(),
            state: Mutex::new(TaskMonitorState {
                tasks: Vec::new(),
                pending: PendingIndex::new(account_id),
                background: HashMap::new(),
                verified_sessions: HashSet::new(),
                last_listed: HashSet::new(),
                terminal_observed: HashMap::new(),
                active_observed: HashSet::new(),
                notified: HashSet::new(),
                notices: Vec::new(),
                sessions_state: TaskSyncState::Initial,
                pending_state: TaskSyncState::Initial,
            }),
        }
    }

    fn lock(&self) -> MutexGuard<'_, TaskMonitorState> {
        self.state.lock().unwrap_or_else(|error| error.into_inner())
    }

    // MARK: - Snapshots

    pub fn tasks(&self) -> Vec<TaskItem> {
        self.lock().tasks.clone()
    }

    pub fn pending(&self) -> PendingIndex {
        self.lock().pending.clone()
    }

    pub fn background_for(&self, session_id: &str) -> Option<BackgroundOut> {
        self.lock().background.get(session_id).cloned()
    }

    pub fn task_state_for(&self, session_id: &str) -> Option<TaskItemState> {
        self.lock()
            .tasks
            .iter()
            .find(|item| item.session_id == session_id)
            .map(|item| item.state)
    }

    pub fn sessions_state(&self) -> TaskSyncState {
        self.lock().sessions_state
    }

    pub fn pending_state(&self) -> TaskSyncState {
        self.lock().pending_state
    }

    /// Drain the notices produced since the last call.
    pub fn take_notices(&self) -> Vec<TaskNotice> {
        let mut state = self.lock();
        std::mem::take(&mut state.notices)
    }

    pub fn has_active_work(&self) -> bool {
        let state = self.lock();
        state.tasks.iter().any(|item| item.state.is_active())
            || state
                .pending
                .all_entries()
                .iter()
                .any(|entry| entry.is_actionable())
    }

    // MARK: - Observations from the store

    /// Session ids the shell has confirmed belong to this account.
    pub fn register_session_ids(&self, ids: &[String]) {
        let mut state = self.lock();
        for id in ids {
            let trimmed = id.trim();
            if !trimmed.is_empty() {
                state.verified_sessions.insert(trimmed.to_string());
            }
        }
    }

    /// A pending card observed live on the SSE stream.
    pub fn observe(&self, event: &PendingEvent) {
        let mut state = self.lock();
        let verified = state.verified_sessions.clone();
        if let Some(approval) = &event.approval {
            state.pending.ingest_sse_approval(approval, &verified);
        }
        if let Some(question) = &event.question {
            state.pending.ingest_sse_question(question, &verified);
        }
    }

    /// A pending snapshot that is *not* complete (e.g. a recovery read).
    pub fn observe_pending(&self, approvals: &[PendingApproval], questions: &[PendingQuestion]) {
        let mut state = self.lock();
        let verified = state.verified_sessions.clone();
        state.pending.observe_approvals(approvals, &verified);
        state.pending.observe_questions(questions, &verified);
    }

    /// Tombstone a card the user already decided/answered.
    pub fn mark_handled(&self, kind: PendingKind, item_id: &str, session_id: Option<&str>) {
        let mut state = self.lock();
        let key = PendingKey::new(&self.account_id, session_id, kind, item_id);
        state.pending.mark_handled(key);
    }

    /// A submit-task receipt: the session is verified and the task state known.
    pub fn observe_task_receipt(&self, receipt: &AgentTaskReceipt) {
        if receipt.session_id.trim().is_empty() {
            return;
        }
        let mut state = self.lock();
        state
            .verified_sessions
            .insert(receipt.session_id.trim().to_string());
        let task_id = receipt.task_id.trim();
        let item = TaskItem {
            session_id: receipt.session_id.trim().to_string(),
            task_id: if task_id.is_empty() {
                None
            } else {
                Some(task_id.to_string())
            },
            title: receipt.title.clone(),
            state: TaskItemState::parse(Some(&receipt.task_state)),
            task_error: None,
            task_finished_at: None,
            updated_at: None,
            scope: state
                .tasks
                .iter()
                .find(|existing| existing.session_id == receipt.session_id)
                .and_then(|existing| existing.scope.clone()),
            verification: TaskVerification::VerifiedTask,
        };
        state.upsert_task(item.clone());
        state.handle_transition(&self.account_id, &item);
    }

    pub fn set_background(&self, background: BackgroundOut) {
        self.lock()
            .background
            .insert(background.session_id.clone(), background);
    }

    // MARK: - Polling

    /// One poll pass: session list (task states) + pending approvals/questions.
    ///
    /// Returns `false` when any read failed, so the shell can back off.
    pub async fn poll_once(&self) -> bool {
        let mut ok = true;

        match self.api.list_sessions(200, None, None, None).await {
            Ok(rows) => {
                let mut state = self.lock();
                state.sessions_state = TaskSyncState::Fresh;
                apply_session_rows(&mut state, &self.account_id, &rows);
            }
            Err(error) => {
                let mut state = self.lock();
                state.sessions_state = sync_state_for_error(&error);
                ok = false;
            }
        }

        let started_approvals = self.lock().pending.begin_snapshot();
        let verified = self.lock().verified_sessions.clone();
        match self.api.pending_approvals().await {
            Ok(rows) => {
                let mut state = self.lock();
                state
                    .pending
                    .merge_approvals_snapshot(&rows, &verified, started_approvals, true);
                if state.pending_state != TaskSyncState::Unauthorized {
                    state.pending_state = TaskSyncState::Fresh;
                }
            }
            Err(error) => {
                let mut state = self.lock();
                state.pending_state = sync_state_for_error(&error);
                ok = false;
            }
        }

        let started_questions = self.lock().pending.begin_snapshot();
        match self.api.pending_questions().await {
            Ok(rows) => {
                let mut state = self.lock();
                // The endpoint is capped server-side: a full page is not proof
                // that everything else is gone.
                let complete = rows.len() < PENDING_QUESTIONS_PAGE_LIMIT;
                state
                    .pending
                    .merge_questions_snapshot(&rows, &verified, started_questions, complete);
                if state.pending_state != TaskSyncState::Unauthorized {
                    state.pending_state = TaskSyncState::Fresh;
                }
            }
            Err(error) => {
                let mut state = self.lock();
                state.pending_state = sync_state_for_error(&error);
                ok = false;
            }
        }

        ok
    }

    /// Seconds the shell should wait before the next poll.
    pub fn next_poll_seconds(&self, last_ok: bool) -> u64 {
        let base = if self.has_active_work() {
            ACTIVE_POLL_SECONDS
        } else {
            IDLE_POLL_SECONDS
        };
        if last_ok {
            base
        } else {
            base * 2
        }
    }
}

fn apply_session_rows(state: &mut TaskMonitorState, account_id: &str, rows: &[AgentSession]) {
    let mut listed: HashSet<String> = HashSet::new();
    for row in rows {
        let session_id = row.session_id.trim();
        if session_id.is_empty() {
            continue;
        }
        listed.insert(session_id.to_string());
        let scope = row.business_scope();
        if scope.is_some() {
            state.verified_sessions.insert(session_id.to_string());
        }
        if row.origin.as_deref() != Some("task") {
            continue;
        }
        let task_id = row
            .task_id
            .as_deref()
            .map(str::trim)
            .filter(|id| !id.is_empty())
            .map(str::to_string);
        let base_key = state.base_key(account_id, session_id, task_id.as_deref());
        let resolved = state.resolve_state(&base_key, TaskItemState::parse(row.task_state.as_deref()));
        let item = TaskItem {
            session_id: session_id.to_string(),
            task_id,
            title: row.title.clone(),
            state: resolved,
            task_error: row.task_error.clone(),
            task_finished_at: row.task_finished_at.clone(),
            updated_at: Some(row.updated_at.clone()).filter(|value| !value.is_empty()),
            scope,
            verification: TaskVerification::VerifiedTask,
        };
        state.upsert_task(item.clone());
        state.handle_transition(account_id, &item);
    }
    state.last_listed = listed;
}

fn sync_state_for_error(error: &crate::error::FachuanError) -> TaskSyncState {
    match error {
        crate::error::FachuanError::Unauthorized => TaskSyncState::Unauthorized,
        crate::error::FachuanError::Http { status, .. } if *status == 401 || *status == 403 => {
            TaskSyncState::Unauthorized
        }
        _ => TaskSyncState::Stale,
    }
}

/// Current unix time in seconds; kept here so tests can reason about windows.
pub fn now_unix_seconds() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_secs() as i64)
        .unwrap_or(0)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::auth::BoxFuture;
    use crate::error::FachuanError;
    use crate::models::QuestionSpec;
    use std::sync::atomic::{AtomicUsize, Ordering};

    #[derive(Default)]
    struct MockApi {
        sessions: Mutex<Vec<AgentSession>>,
        approvals: Mutex<Vec<PendingApproval>>,
        questions: Mutex<Vec<PendingQuestion>>,
        fail_sessions: AtomicUsize,
    }

    impl MockApi {
        fn set_sessions(&self, rows: Vec<AgentSession>) {
            *self.sessions.lock().unwrap() = rows;
        }
        fn set_approvals(&self, rows: Vec<PendingApproval>) {
            *self.approvals.lock().unwrap() = rows;
        }
        #[allow(dead_code)]
        fn set_questions(&self, rows: Vec<PendingQuestion>) {
            *self.questions.lock().unwrap() = rows;
        }
    }

    #[allow(unused_variables)]
    impl CopilotAPI for MockApi {
        fn list_sessions<'a>(
            &'a self,
            _limit: i32,
            _origin: Option<&'a str>,
            _case_id: Option<i64>,
            _contract_id: Option<i64>,
        ) -> BoxFuture<'a, Result<Vec<AgentSession>, FachuanError>> {
            Box::pin(async move {
                if self.fail_sessions.load(Ordering::SeqCst) > 0 {
                    return Err(FachuanError::Http {
                        status: 503,
                        body: "upstream".into(),
                    });
                }
                Ok(self.sessions.lock().unwrap().clone())
            })
        }
        fn pending_approvals(&self) -> BoxFuture<'_, Result<Vec<PendingApproval>, FachuanError>> {
            Box::pin(async move { Ok(self.approvals.lock().unwrap().clone()) })
        }
        fn pending_questions(&self) -> BoxFuture<'_, Result<Vec<PendingQuestion>, FachuanError>> {
            Box::pin(async move { Ok(self.questions.lock().unwrap().clone()) })
        }
    }

    fn task_session(session_id: &str, state: &str, task_id: &str) -> AgentSession {
        AgentSession {
            session_id: session_id.to_string(),
            title: "虚构任务".into(),
            origin: Some("task".into()),
            task_state: Some(state.to_string()),
            task_id: Some(task_id.to_string()),
            updated_at: "2026-01-01T00:00:00Z".into(),
            ..Default::default()
        }
    }

    fn verified(ids: &[&str]) -> HashSet<String> {
        ids.iter().map(|id| id.to_string()).collect()
    }

    fn approval(id: &str, session_id: &str) -> PendingApproval {
        PendingApproval {
            approval_id: id.to_string(),
            session_id: Some(session_id.to_string()),
            tool_name: "bash".into(),
            tool_args: serde_json::json!({"cmd": "ls"}),
            ..Default::default()
        }
    }

    fn question(id: &str, session_id: &str) -> PendingQuestion {
        PendingQuestion {
            question_id: id.to_string(),
            session_id: session_id.to_string(),
            questions: vec![QuestionSpec {
                id: "q-a".into(),
                question: "选择虚构选项？".into(),
                ..Default::default()
            }],
            ..Default::default()
        }
    }

    #[test]
    fn task_item_state_parses_and_classifies() {
        assert_eq!(TaskItemState::parse(Some("queued")), TaskItemState::Queued);
        assert_eq!(TaskItemState::parse(Some(" RUNNING ")), TaskItemState::Running);
        assert_eq!(TaskItemState::parse(Some("succeeded")), TaskItemState::Succeeded);
        assert_eq!(TaskItemState::parse(Some("failed")), TaskItemState::Failed);
        assert_eq!(TaskItemState::parse(Some("cancelled")), TaskItemState::Cancelled);
        assert_eq!(TaskItemState::parse(Some("weird")), TaskItemState::Unknown);
        assert_eq!(TaskItemState::parse(None), TaskItemState::Unknown);
        assert!(TaskItemState::Queued.is_active());
        assert!(!TaskItemState::Succeeded.is_active());
        assert!(TaskItemState::Succeeded.is_terminal());
        assert!(!TaskItemState::Running.is_terminal());
    }

    #[test]
    fn pending_index_dedupes_by_account_session_kind_and_item_id() {
        let mut index = PendingIndex::new("acct-1");
        let verified = verified(&["s-1"]);
        index.ingest_sse_approval(&approval("ap-1", "s-1"), &verified);
        index.ingest_sse_approval(&approval("ap-1", "s-1"), &verified);
        assert_eq!(index.len(), 1);

        // Same item id in another session is a different entry.
        index.ingest_sse_approval(&approval("ap-1", "s-2"), &verified);
        assert_eq!(index.len(), 2);

        // A question with the same id is a different kind.
        index.ingest_sse_question(&question("ap-1", "s-1"), &verified);
        assert_eq!(index.len(), 3);

        // Empty ids are ignored.
        index.ingest_sse_approval(&approval("   ", "s-1"), &verified);
        index.ingest_sse_question(&question("", "s-1"), &verified);
        assert_eq!(index.len(), 3);
    }

    #[test]
    fn approval_merge_keeps_richer_sse_fields_and_lets_a_snapshot_clear_waiter_dead() {
        let mut index = PendingIndex::new("acct-1");
        let verified = verified(&["s-1"]);
        let mut sse = approval("ap-1", "s-1");
        sse.message = "需要审批".into();
        sse.risk_level = Some("high".into());
        sse.needs_second_confirmation = true;
        sse.agent = Some("pi".into());
        sse.created_at = Some("2026-01-01T00:00:00Z".into());
        index.ingest_sse_approval(&sse, &verified);

        // The snapshot row is sparser: it must not erase what SSE knew.
        let mut snapshot = approval("ap-1", "s-1");
        snapshot.tool_name = String::new();
        snapshot.tool_args = serde_json::json!({});
        snapshot.waiter_dead = true;
        let started = index.begin_snapshot();
        index.merge_approvals_snapshot(&[snapshot], &verified, started, true);

        let entry = index.all_entries().pop().expect("entry");
        let merged = entry.approval.clone().expect("approval");
        assert_eq!(merged.tool_name, "bash");
        assert_eq!(merged.message, "需要审批");
        assert_eq!(merged.risk_level.as_deref(), Some("high"));
        assert!(merged.needs_second_confirmation);
        assert_eq!(merged.agent.as_deref(), Some("pi"));
        assert!(merged.waiter_dead, "a snapshot may set waiter_dead");
        assert!(entry.stale, "waiter_dead marks the entry stale");
        assert!(!entry.is_actionable());

        // A later snapshot reporting the waiter alive clears the flag.
        let mut alive = approval("ap-1", "s-1");
        alive.waiter_dead = false;
        let started = index.begin_snapshot();
        index.merge_approvals_snapshot(&[alive], &verified, started, true);
        let entry = index.all_entries().pop().expect("entry");
        assert!(!entry.approval.clone().expect("approval").waiter_dead);
        assert!(!entry.stale);
        assert!(entry.is_actionable());
    }

    #[test]
    fn sse_waiter_dead_only_ever_sets_the_flag() {
        let mut index = PendingIndex::new("acct-1");
        let verified = verified(&["s-1"]);
        let mut dead = approval("ap-1", "s-1");
        dead.waiter_dead = true;
        index.ingest_sse_approval(&dead, &verified);
        // A later SSE frame cannot clear it.
        index.ingest_sse_approval(&approval("ap-1", "s-1"), &verified);
        let entry = index.all_entries().pop().expect("entry");
        assert!(entry.approval.clone().expect("approval").waiter_dead);
    }

    #[test]
    fn question_merge_fills_only_missing_fields() {
        let mut index = PendingIndex::new("acct-1");
        let verified = verified(&["s-1"]);
        let mut sse = question("q-1", "s-1");
        sse.timeout_seconds = Some(45.0);
        sse.agent_kind = Some("pi".into());
        index.ingest_sse_question(&sse, &verified);

        // The pending-questions endpoint only returns the spec list.
        let mut snapshot = question("q-1", "s-1");
        snapshot.timeout_seconds = None;
        snapshot.agent_kind = None;
        snapshot.questions.clear();
        snapshot.created_at = Some("2026-01-01T00:00:00Z".into());
        let started = index.begin_snapshot();
        index.merge_questions_snapshot(&[snapshot], &verified, started, true);

        let entry = index.all_entries().pop().expect("entry");
        let merged = entry.question.clone().expect("question");
        assert_eq!(merged.timeout_seconds, Some(45.0));
        assert_eq!(merged.agent_kind.as_deref(), Some("pi"));
        assert_eq!(merged.created_at.as_deref(), Some("2026-01-01T00:00:00Z"));
        assert_eq!(merged.questions.len(), 1, "known specs are kept");
        assert!(entry.is_actionable());
    }

    #[test]
    fn handled_entries_leave_a_tombstone_that_snapshots_cannot_resurrect() {
        let mut index = PendingIndex::new("acct-1");
        let verified = verified(&["s-1"]);
        index.ingest_sse_approval(&approval("ap-1", "s-1"), &verified);
        let key = index.key_for_approval("ap-1", Some("s-1"));
        index.mark_handled(key.clone());
        assert!(index.is_empty());
        assert!(index.is_handled(&key));

        let started = index.begin_snapshot();
        index.merge_approvals_snapshot(&[approval("ap-1", "s-1")], &verified, started, true);
        assert!(index.is_empty(), "an older snapshot must not resurrect a decided card");

        // A fresh id after the tombstone still arrives.
        index.merge_approvals_snapshot(&[approval("ap-2", "s-1")], &verified, started, true);
        assert_eq!(index.len(), 1);
    }

    #[test]
    fn snapshot_deletes_only_entries_that_arrived_before_it_started() {
        let mut index = PendingIndex::new("acct-1");
        let verified = verified(&["s-1"]);
        index.ingest_sse_approval(&approval("ap-old", "s-1"), &verified);

        let started = index.begin_snapshot();
        // An SSE frame lands while the snapshot is in flight.
        index.ingest_sse_approval(&approval("ap-new", "s-1"), &verified);
        index.merge_approvals_snapshot(&[], &verified, started, true);
        // ap-old is absent from the snapshot and arrived before it → removed.
        assert!(!index
            .all_entries()
            .iter()
            .any(|entry| entry.key.item_id == "ap-old"));
        assert!(
            index
                .all_entries()
                .iter()
                .any(|entry| entry.key.item_id == "ap-new"),
            "an entry that arrived while the snapshot was in flight survives it"
        );

        let started = index.begin_snapshot();
        index.ingest_sse_approval(&approval("ap-late", "s-1"), &verified);
        index.merge_approvals_snapshot(&[approval("ap-new", "s-1")], &verified, started, true);
        assert!(index
            .all_entries()
            .iter()
            .any(|entry| entry.key.item_id == "ap-late"));
    }

    #[test]
    fn incomplete_snapshots_never_delete_anything() {
        let mut index = PendingIndex::new("acct-1");
        let verified = verified(&["s-1"]);
        index.ingest_sse_question(&question("q-1", "s-1"), &verified);
        let started = index.begin_snapshot();
        index.merge_questions_snapshot(&[], &verified, started, false);
        assert_eq!(index.len(), 1, "merge-only snapshots keep every entry");
    }

    #[test]
    fn ownership_separates_verified_unverified_and_unassigned_cards() {
        let mut index = PendingIndex::new("acct-1");
        let verified = verified(&["s-known"]);
        index.ingest_sse_approval(&approval("ap-known", "s-known"), &verified);
        index.ingest_sse_approval(&approval("ap-unknown", "s-other"), &verified);
        let mut unassigned = approval("ap-nosession", "s-known");
        unassigned.session_id = None;
        index.ingest_sse_approval(&unassigned, &verified);

        assert_eq!(index.approvals_for_session(Some("s-known")).len(), 1);
        assert_eq!(index.unverified_entries().len(), 1);
        assert_eq!(index.unassigned_entries().len(), 1);
        // An entry without a session never shows up under any session.
        assert_eq!(index.approvals_for_session(Some("")).len(), 0);
        assert_eq!(index.approvals_for_session(None).len(), 0);
        assert!(!index.unverified_entries()[0].is_actionable());
    }

    #[test]
    fn partial_observations_merge_without_deleting() {
        let mut index = PendingIndex::new("acct-1");
        let verified = verified(&["s-1"]);
        index.observe_approvals(&[approval("ap-1", "s-1")], &verified);
        index.observe_approvals(&[], &verified);
        assert_eq!(index.len(), 1);
        let entry = index.all_entries().pop().expect("entry");
        assert!(entry.sources.contains(&PendingSource::Observed));
        assert!(entry.is_actionable());
    }

    #[test]
    fn entries_are_ordered_by_arrival() {
        let mut index = PendingIndex::new("acct-1");
        let verified = verified(&["s-1"]);
        index.ingest_sse_approval(&approval("ap-1", "s-1"), &verified);
        index.ingest_sse_approval(&approval("ap-2", "s-1"), &verified);
        index.ingest_sse_approval(&approval("ap-3", "s-1"), &verified);
        let ids: Vec<String> = index
            .approvals_for_session(Some("s-1"))
            .into_iter()
            .map(|row| row.approval_id)
            .collect();
        assert_eq!(ids, vec!["ap-1", "ap-2", "ap-3"]);
    }

    #[test]
    fn task_notice_text_never_carries_business_detail() {
        let notice = TaskNotice {
            account_id: "acct-1".into(),
            session_id: "s-1".into(),
            task_id: Some("task-1".into()),
            state: TaskItemState::Failed,
            version: "2026-01-01T00:00:00Z".into(),
        };
        assert_eq!(notice.title(), "后台任务失败");
        assert_eq!(notice.body(), "一项后台任务未完成，打开法穿查看。");
        assert!(notice.dedupe_key().contains("acct-1"));
        assert!(!notice.body().contains("虚构"));
    }

    #[tokio::test]
    async fn poll_once_collects_tasks_marks_verified_and_emits_one_notice() {
        let mock = Arc::new(MockApi::default());
        mock.set_sessions(vec![
            task_session("s-task", "running", "task-1"),
            AgentSession {
                session_id: "s-chat".into(),
                origin: Some("chat".into()),
                ..Default::default()
            },
        ]);
        mock.set_approvals(vec![approval("ap-1", "s-task")]);
        let monitor = TaskMonitor::new(mock.clone(), "acct-1");

        assert!(monitor.poll_once().await);
        let tasks = monitor.tasks();
        assert_eq!(tasks.len(), 1, "only origin=task rows become tasks");
        assert_eq!(tasks[0].session_id, "s-task");
        assert_eq!(tasks[0].state, TaskItemState::Running);
        assert_eq!(tasks[0].verification, TaskVerification::VerifiedTask);
        assert!(monitor.take_notices().is_empty(), "no notice while still running");

        // The pending card became actionable because the session was verified.
        let pending = monitor.pending();
        assert_eq!(pending.approvals_for_session(Some("s-task")).len(), 1);

        // The task finishes: exactly one notice.
        mock.set_sessions(vec![task_session("s-task", "succeeded", "task-1")]);
        mock.set_approvals(vec![]);
        assert!(monitor.poll_once().await);
        let notices = monitor.take_notices();
        assert_eq!(notices.len(), 1);
        assert_eq!(notices[0].state, TaskItemState::Succeeded);
        assert!(monitor.take_notices().is_empty(), "deduplicated by transition key");

        // A lagging list that still says running never downgrades the terminal state.
        mock.set_sessions(vec![task_session("s-task", "running", "task-1")]);
        assert!(monitor.poll_once().await);
        assert_eq!(monitor.task_state_for("s-task"), Some(TaskItemState::Succeeded));
        assert!(monitor.take_notices().is_empty());
    }

    #[tokio::test]
    async fn poll_once_reports_failures_and_cancelled_tasks_notice_once() {
        let mock = Arc::new(MockApi::default());
        mock.set_sessions(vec![task_session("s-task", "queued", "task-1")]);
        let monitor = TaskMonitor::new(mock.clone(), "acct-1");
        assert!(monitor.poll_once().await);

        mock.fail_sessions.store(1, Ordering::SeqCst);
        assert!(!monitor.poll_once().await);
        assert_eq!(monitor.sessions_state(), TaskSyncState::Stale);
        assert_eq!(
            monitor.next_poll_seconds(false),
            ACTIVE_POLL_SECONDS * 2,
            "a failed pass backs off while an active task is still running"
        );

        mock.fail_sessions.store(0, Ordering::SeqCst);
        mock.set_sessions(vec![task_session("s-task", "cancelled", "task-1")]);
        assert!(monitor.poll_once().await);
        let notices = monitor.take_notices();
        assert_eq!(notices.len(), 1);
        assert_eq!(notices[0].state, TaskItemState::Cancelled);
        assert!(notices[0].body().contains("已取消"));
    }

    #[tokio::test]
    async fn task_receipt_verifies_the_session_and_marks_its_pending_cards() {
        let mock = Arc::new(MockApi::default());
        let monitor = TaskMonitor::new(mock.clone(), "acct-1");
        monitor.observe_task_receipt(&AgentTaskReceipt {
            session_id: "s-task".into(),
            task_id: "task-9".into(),
            task_state: "queued".into(),
            title: "虚构任务".into(),
        });
        assert_eq!(monitor.task_state_for("s-task"), Some(TaskItemState::Queued));

        monitor.observe(&PendingEvent {
            session_id: Some("s-task".into()),
            approval: Some(approval("ap-1", "s-task")),
            question: None,
        });
        let pending = monitor.pending();
        let entry = pending.entry_for_approval(&approval("ap-1", "s-task")).expect("entry");
        assert_eq!(entry.ownership, PendingOwnership::VerifiedSession);
        assert!(entry.is_actionable());

        monitor.mark_handled(PendingKind::Approval, "ap-1", Some("s-task"));
        assert!(monitor.pending().is_empty());
    }

    #[test]
    fn register_session_ids_is_trimmed_and_ignores_blanks() {
        let mock = Arc::new(MockApi::default());
        let monitor = TaskMonitor::new(mock, "acct-1");
        monitor.register_session_ids(&[" s-1 ".into(), "   ".into(), "s-2".into()]);
        monitor.observe(&PendingEvent {
            session_id: Some("s-1".into()),
            approval: Some(approval("ap-1", "s-1")),
            question: None,
        });
        assert!(monitor
            .pending()
            .entry_for_approval(&approval("ap-1", "s-1"))
            .expect("entry")
            .is_actionable());
    }
}
