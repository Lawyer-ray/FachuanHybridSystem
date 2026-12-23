//! Run bookkeeping: which turn is running, on which lane, and what a frame is
//! allowed to touch.
//!
//! Port of Apple's `RunRegistry.swift` + the `SessionRun.accept` rules from
//! `CopilotStore+Events.swift`. Apple keeps this state inside `@MainActor`
//! classes observed by SwiftUI; here it is plain data owned by
//! `CopilotStore`'s `RwLock`, so every decision is a synchronous method on the
//! state it reads.
//!
//! Two rules carry most of the weight:
//!
//! * **One live run per login.** `RunRegistry::active` is the single slot a
//!   subscription belongs to; it is *not* the currently selected session.
//! * **A frame must be admitted before it is applied.** [`SessionRun::accept`]
//!   rejects frames whose lane is unknown, already closed, whose `run_id`
//!   belongs to another run, whose SSE cursor went backwards, or — for replay —
//!   anything that is not a control frame. A rejected frame must not advance
//!   the cursor or touch any bubble.

use std::collections::{BTreeMap, BTreeSet};

use serde_json::Value;

use crate::draft::{DraftKey, SendSnapshot};
use crate::models::{
    AgentSpec, AgentStreamEvent, AttachmentReceipt, CopilotMessage, PendingApproval, PendingQuestion,
    RegenerateMode, ScopeKind, SessionScope,
};

/// Upload progress of one attachment of the current run.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct UploadProgress {
    pub id: String,
    pub filename: String,
    pub state: UploadState,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum UploadState {
    Waiting,
    Uploading,
    Uploaded,
    Failed,
}

impl UploadState {
    pub fn label(&self) -> &'static str {
        match self {
            UploadState::Waiting => "等待上传",
            UploadState::Uploading => "上传中",
            UploadState::Uploaded => "已上传",
            UploadState::Failed => "上传失败",
        }
    }
}

/// Lifecycle of one turn. Only `Completed`/`Degraded` come from a confirmed
/// terminal frame; everything else is either in flight or awaiting a check.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RunPhase {
    Creating,
    Uploading,
    Submitting,
    Streaming,
    Stopping,
    Reconciling,
    CreationUnknown,
    StopUnknown,
    Retryable,
    NeedsSync,
    Completed,
    Degraded,
    Cancelled,
    Failed,
}

impl RunPhase {
    /// Phases in which the turn still owns the single run slot.
    pub fn is_streaming(&self) -> bool {
        matches!(
            self,
            RunPhase::Creating
                | RunPhase::Uploading
                | RunPhase::Submitting
                | RunPhase::Streaming
        )
    }

    /// Phases in which a new send must wait.
    pub fn blocks_send(&self) -> bool {
        matches!(
            self,
            RunPhase::Stopping
                | RunPhase::StopUnknown
                | RunPhase::CreationUnknown
                | RunPhase::Reconciling
        )
    }

    /// Phases where a user-triggered reconciliation read is meaningful.
    pub fn can_sync(&self) -> bool {
        matches!(
            self,
            RunPhase::NeedsSync
                | RunPhase::StopUnknown
                | RunPhase::CreationUnknown
                | RunPhase::Cancelled
                | RunPhase::Failed
                | RunPhase::Retryable
        )
    }
}

/// One turn: bubbles, lanes, confirmations and the SSE cursor.
#[derive(Debug, Clone)]
pub struct SessionRun {
    pub id: String,
    pub send_id: Option<String>,
    pub idempotency_key: Option<String>,
    pub scope: SessionScope,
    pub agents: Vec<AgentSpec>,
    /// `(source message id, mode)` for a regenerate/continue turn.
    pub replacement: Option<(i64, RegenerateMode)>,
    pub user_id: Option<String>,
    /// lane agent kind → assistant bubble id. The single-lane key is `""`.
    pub bubbles: BTreeMap<String, String>,
    pub supports_steering: bool,
    pub phase: RunPhase,
    pub submitted: bool,
    pub stop_requested: bool,
    /// Rate-limit wait deadline, unix seconds.
    pub retry_after: Option<i64>,
    pub receipts: std::collections::HashMap<String, AttachmentReceipt>,
    pub files: Vec<UploadProgress>,
    pub wire: Option<String>,
    pub last_event_id: i64,
    pub server_runs: BTreeMap<String, String>,
    pub started_lanes: BTreeSet<String>,
    pub skipped_lanes: BTreeSet<String>,
    pub closed: BTreeSet<String>,
    pub failed: BTreeSet<String>,
    /// lane → confirmed server message id.
    pub confirmed: BTreeMap<String, i64>,
    pub missing_bodies: BTreeSet<i64>,
    /// `action:<call_id>` / `snapshot:<request_id>` already answered.
    pub handled: BTreeSet<String>,
    pub received_frame: bool,
    pub may_have_run: bool,
    pub duplicate: bool,
    pub rate_limited: bool,
    pub degraded: bool,
    pub output_tokens: i64,
    pub input_tokens: i64,
    pub cache_read_tokens: i64,
    pub cache_write_tokens: i64,
}

/// Events a replay is allowed to re-apply. Anything else (delta, usage,
/// ui_action, …) must never be executed twice.
const REPLAY_CONTROL_TYPES: [&str; 5] = [
    "approval_request",
    "question_request",
    "citations",
    "error",
    "done",
];

/// Frame types that carry no lane and therefore may arrive outside a lane.
const LANE_FREE_TYPES: [&str; 7] = [
    "meta",
    "activity",
    "usage",
    "approval_request",
    "question_request",
    "error",
    "done",
];

impl SessionRun {
    /// Start a turn for a staged send snapshot.
    pub fn new(snapshot: &SendSnapshot, previous: Option<&SessionRun>, supports_steering: bool) -> Self {
        let lanes: Vec<String> = if snapshot.agents.len() > 1 {
            snapshot.agents.iter().map(|spec| spec.kind.clone()).collect()
        } else {
            vec![String::new()]
        };
        let mut bubbles = BTreeMap::new();
        for lane in lanes {
            // Duplicate kinds are rejected before submit; keep the first bubble
            // if an old snapshot still carries them.
            bubbles.entry(lane).or_insert_with(|| uuid::Uuid::new_v4().to_string());
        }
        let prior = previous.filter(|prior| prior.send_id == Some(snapshot.id.clone()));
        let receipts = prior.map(|prior| prior.receipts.clone()).unwrap_or_default();
        let files = snapshot
            .draft
            .attachments
            .iter()
            .map(|file| UploadProgress {
                id: file.id.clone(),
                filename: file.filename.clone(),
                state: if receipts.contains_key(&file.id) {
                    UploadState::Uploaded
                } else {
                    UploadState::Waiting
                },
            })
            .collect();
        let phase = if snapshot.draft.key.session_id().is_none() {
            RunPhase::Creating
        } else if snapshot.draft.attachments.is_empty() {
            RunPhase::Submitting
        } else {
            RunPhase::Uploading
        };
        Self {
            id: uuid::Uuid::new_v4().to_string(),
            send_id: Some(snapshot.id.clone()),
            idempotency_key: snapshot.idempotency_key.clone(),
            scope: snapshot.scope.clone(),
            agents: snapshot.agents.clone(),
            replacement: None,
            user_id: Some(uuid::Uuid::new_v4().to_string()),
            bubbles,
            supports_steering,
            phase,
            submitted: false,
            stop_requested: false,
            retry_after: None,
            receipts,
            files,
            wire: prior.and_then(|prior| prior.wire.clone()),
            last_event_id: 0,
            server_runs: BTreeMap::new(),
            started_lanes: BTreeSet::new(),
            skipped_lanes: BTreeSet::new(),
            closed: BTreeSet::new(),
            failed: BTreeSet::new(),
            confirmed: BTreeMap::new(),
            missing_bodies: BTreeSet::new(),
            handled: BTreeSet::new(),
            received_frame: false,
            may_have_run: false,
            duplicate: false,
            rate_limited: false,
            degraded: false,
            output_tokens: 0,
            input_tokens: 0,
            cache_read_tokens: 0,
            cache_write_tokens: 0,
        }
    }

    /// Start a regenerate / continue turn: one lane, no new user bubble.
    pub fn for_regenerate(
        source_message_id: i64,
        mode: RegenerateMode,
        scope: SessionScope,
        agents: Vec<AgentSpec>,
        supports_steering: bool,
    ) -> Self {
        let mut bubbles = BTreeMap::new();
        bubbles.insert(String::new(), uuid::Uuid::new_v4().to_string());
        Self {
            id: uuid::Uuid::new_v4().to_string(),
            send_id: None,
            idempotency_key: None,
            scope,
            agents,
            replacement: Some((source_message_id, mode)),
            user_id: None,
            bubbles,
            supports_steering,
            phase: RunPhase::Submitting,
            submitted: false,
            stop_requested: false,
            retry_after: None,
            receipts: std::collections::HashMap::new(),
            files: Vec::new(),
            wire: None,
            last_event_id: 0,
            server_runs: BTreeMap::new(),
            started_lanes: BTreeSet::new(),
            skipped_lanes: BTreeSet::new(),
            closed: BTreeSet::new(),
            failed: BTreeSet::new(),
            confirmed: BTreeMap::new(),
            missing_bodies: BTreeSet::new(),
            handled: BTreeSet::new(),
            received_frame: false,
            may_have_run: false,
            duplicate: false,
            rate_limited: false,
            degraded: false,
            output_tokens: 0,
            input_tokens: 0,
            cache_read_tokens: 0,
            cache_write_tokens: 0,
        }
    }

    pub fn is_streaming(&self) -> bool {
        self.phase.is_streaming()
    }

    /// More than one lane is answering side by side.
    pub fn multi(&self) -> bool {
        self.bubbles.len() > 1
    }

    pub fn closed_all(&self) -> bool {
        self.closed.len() == self.bubbles.len()
    }

    /// Every lane confirmed (or explicitly skipped) and none failed.
    pub fn confirmed_all(&self) -> bool {
        self.confirmed.len() + self.skipped_lanes.len() == self.bubbles.len() && self.failed.is_empty()
    }

    /// Bubble ids this turn owns (user bubble included).
    pub fn bubble_ids(&self) -> Vec<String> {
        let mut ids: Vec<String> = self.bubbles.values().cloned().collect();
        if let Some(user_id) = &self.user_id {
            ids.push(user_id.clone());
        }
        ids
    }

    pub fn bubble_for(&self, lane: &str) -> Option<&String> {
        self.bubbles.get(lane)
    }

    /// Admit one frame. Returns `false` when the frame must be ignored — in
    /// that case nothing (not even the cursor) may change.
    pub fn accept(&mut self, event: &AgentStreamEvent, cursor: Option<i64>, replay: bool) -> bool {
        if replay && !REPLAY_CONTROL_TYPES.contains(&event.event_type.as_str()) {
            return false;
        }
        let agent = event.agent.clone().unwrap_or_default();
        let lane = if self.multi() { agent.clone() } else { String::new() };
        if self.multi() && agent.is_empty() {
            if !LANE_FREE_TYPES.contains(&event.event_type.as_str()) {
                return false;
            }
        } else {
            if !self.bubbles.contains_key(&lane) || self.closed.contains(&lane) {
                return false;
            }
            if !self.multi() && !agent.is_empty() {
                if let Some(expected) = self.agents.first().map(|spec| spec.kind.as_str()) {
                    if expected != agent {
                        return false;
                    }
                }
            }
        }
        if let Some(cursor) = cursor {
            if cursor <= self.last_event_id {
                return false;
            }
        }
        if let Some(server) = event.run_id.as_deref().filter(|id| !id.is_empty()) {
            // A replay window is session-wide and may include a later turn;
            // only live frames may teach this lane its run id.
            if replay && self.server_runs.get(&lane).map(String::as_str) != Some(server) {
                return false;
            }
            if let Some(expected) = self.server_runs.get(&lane) {
                if expected != server {
                    return false;
                }
            }
            if self
                .server_runs
                .iter()
                .any(|(other_lane, value)| other_lane != &lane && value == server)
            {
                return false;
            }
            self.server_runs.insert(lane.clone(), server.to_string());
        } else if replay && event.event_type == "done" && self.server_runs.contains_key(&lane) {
            return false;
        }
        if let Some(cursor) = cursor {
            self.last_event_id = cursor;
        }
        if self.multi() && !lane.is_empty() {
            self.started_lanes.insert(lane);
        }
        if event.event_type == "activity" && event.status.as_deref() == Some("degraded") {
            self.degraded = true;
        }
        self.received_frame = true;
        if !replay {
            self.phase = RunPhase::Streaming;
        }
        if !["meta", "activity", "error"].contains(&event.event_type.as_str()) {
            self.may_have_run = true;
        }
        true
    }

    /// Record an `error` frame's code/detail. `duplicate_message` marks the turn
    /// as "already submitted"; `rate_limited` records how long to wait.
    pub fn record_error(&mut self, code: Option<&str>, detail: Option<&Value>, now_unix: i64) {
        match code.map(|value| value.to_ascii_lowercase()).as_deref() {
            Some("duplicate_message") => self.duplicate = true,
            Some("rate_limited") => self.rate_limited = true,
            _ => {}
        }
        let delay = detail.and_then(|detail| {
            let object = detail.as_object()?;
            ["retry_after_seconds", "retry_after", "retryAfterSeconds"]
                .iter()
                .find_map(|key| object.get(*key))
                .and_then(|value| {
                    value
                        .as_i64()
                        .or_else(|| value.as_f64().map(|seconds| seconds as i64))
                        .or_else(|| value.as_str().and_then(|raw| raw.parse::<i64>().ok()))
                })
        });
        if let Some(seconds) = delay.filter(|seconds| *seconds > 0) {
            self.retry_after = Some(now_unix + seconds);
        }
    }

    /// Record an HTTP failure: only a JSON body with `code` / `detail` teaches
    /// us anything, and the raw body is never carried into a message.
    pub fn record_http_failure(&mut self, status: u16, body: &str, now_unix: i64) {
        let parsed: Option<Value> = serde_json::from_str(body).ok();
        let detail = parsed.as_ref().and_then(|value| {
            value
                .get("detail")
                .filter(|detail| detail.is_object())
                .or(Some(value))
        });
        let code = detail
            .and_then(|detail| detail.get("code"))
            .and_then(|code| code.as_str())
            .map(|code| code.to_string());
        self.record_error(code.as_deref(), detail, now_unix);
        if status == 429 {
            self.rate_limited = true;
        }
    }
}

/// Per-destination projection: messages, pending cards and per-turn bookkeeping
/// that always belong to one draft destination.
#[derive(Debug, Clone)]
pub struct SessionRuntime {
    pub key: DraftKey,
    pub turn: Option<SessionRun>,
    /// Bumped whenever a history page is requested (and on `begin()` of a new run);
    /// a late page whose request id no longer matches is dropped.
    pub history_request: u64,
    pub messages: Vec<CopilotMessage>,
    /// Assistant server ids replaced by a regenerate in this session.
    pub superseded: BTreeSet<i64>,
    pub approvals: Vec<PendingApproval>,
    pub questions: Vec<PendingQuestion>,
    /// Approval / question ids already decided locally; a late snapshot or
    /// replay must not resurrect them.
    pub decided: BTreeSet<String>,
    pub answered: BTreeSet<String>,
    pub queued_steers: Vec<String>,
    pub context_usage: (Option<i64>, Option<i64>),
    pub ui_action_banner: Option<(String, String)>,
    pub error_message: Option<String>,
    pub last_error_code: Option<String>,
    pub last_error_scope: Option<String>,
    pub last_error_detail: Option<Value>,
    pub no_more_history: bool,
}

impl SessionRuntime {
    pub fn new(key: DraftKey) -> Self {
        Self {
            key,
            turn: None,
            history_request: 0,
            messages: Vec::new(),
            superseded: BTreeSet::new(),
            approvals: Vec::new(),
            questions: Vec::new(),
            decided: BTreeSet::new(),
            answered: BTreeSet::new(),
            queued_steers: Vec::new(),
            context_usage: (None, None),
            ui_action_banner: None,
            error_message: None,
            last_error_code: None,
            last_error_scope: None,
            last_error_detail: None,
            no_more_history: false,
        }
    }

    pub fn clear_error(&mut self) {
        self.error_message = None;
        self.last_error_code = None;
        self.last_error_scope = None;
        self.last_error_detail = None;
    }

    /// Drop the projection (messages + pending) while keeping the destination.
    pub fn clear_projection(&mut self) {
        self.messages.clear();
        self.approvals.clear();
        self.questions.clear();
        self.queued_steers.clear();
        self.context_usage = (None, None);
        self.ui_action_banner = None;
        self.clear_error();
        self.no_more_history = false;
    }
}

/// One registry per login. Selection only swaps the projection; the single
/// active slot belongs to the subscription, not to whichever session is shown.
#[derive(Debug, Default)]
pub struct RunRegistry {
    sessions: BTreeMap<DraftKey, SessionRuntime>,
    active: Option<DraftKey>,
}

impl RunRegistry {
    pub fn new() -> Self {
        Self::default()
    }

    /// The runtime for `key`, created on demand.
    ///
    /// Deviation from Apple: Apple returns a detached `SessionRuntime` for keys
    /// it refuses to register (an unconfirmed scope, an unsent blank local
    /// draft) and cannot hand out a reference afterwards. Here the runtime is
    /// always kept so callers can hold `&mut`; it is still pure memory, and
    /// [`RunRegistry::prune_local_drafts`] drops the abandoned ones.
    pub fn project(&mut self, key: &DraftKey) -> &mut SessionRuntime {
        self.sessions
            .entry(key.clone())
            .or_insert_with(|| SessionRuntime::new(key.clone()))
    }

    /// Drop local-draft runtimes that are neither the kept key nor carrying a turn.
    pub fn prune_local_drafts(&mut self, keep: &DraftKey) {
        let doomed: Vec<DraftKey> = self
            .sessions
            .iter()
            .filter(|(key, runtime)| {
                key.session_id().is_none() && *key != keep && runtime.turn.is_none()
            })
            .map(|(key, _)| key.clone())
            .collect();
        for key in doomed {
            self.sessions.remove(&key);
        }
    }

    pub fn get(&self, key: &DraftKey) -> Option<&SessionRuntime> {
        self.sessions.get(key)
    }

    pub fn get_mut(&mut self, key: &DraftKey) -> Option<&mut SessionRuntime> {
        self.sessions.get_mut(key)
    }

    pub fn active_key(&self) -> Option<&DraftKey> {
        self.active.as_ref()
    }

    pub fn active(&self) -> Option<&SessionRuntime> {
        self.active.as_ref().and_then(|key| self.sessions.get(key))
    }

    pub fn active_phase(&self) -> Option<RunPhase> {
        self.active().and_then(|runtime| runtime.turn.as_ref()).map(|run| run.phase)
    }

    /// Put `run` in the single live slot of `key`. Callers must have checked
    /// that the slot is free.
    pub fn begin(&mut self, key: &DraftKey, run: SessionRun) {
        let runtime = self.project(key);
        runtime.turn = Some(run);
        runtime.history_request = runtime.history_request.wrapping_add(1);
        runtime.queued_steers.clear();
        runtime.ui_action_banner = None;
        self.active = Some(key.clone());
    }

    /// The created session replaced the local draft key of a running turn.
    pub fn bind(&mut self, from: &DraftKey, to: &DraftKey) {
        if let Some(mut runtime) = self.sessions.remove(from) {
            runtime.key = to.clone();
            self.sessions.insert(to.clone(), runtime);
        }
        if self.active.as_ref() == Some(from) {
            self.active = Some(to.clone());
        }
    }

    /// True when `key` still owns `run` (same runtime instance and same turn id).
    pub fn contains(&self, key: &DraftKey, run_id: &str) -> bool {
        self.sessions
            .get(key)
            .and_then(|runtime| runtime.turn.as_ref())
            .map(|run| run.id == run_id)
            .unwrap_or(false)
    }

    /// The turn finished on its own: free the slot but keep the turn's last
    /// state on the runtime so the shell can still render its status.
    pub fn release(&mut self, key: &DraftKey, run_id: &str) {
        if self.active.as_ref() == Some(key) && self.contains(key, run_id) {
            self.active = None;
        }
    }

    /// Drop every runtime whose key matches `predicate`. Nothing is sent to the
    /// server here: a lost key pair, a delete or a logout never authorizes an
    /// abort on the user's behalf.
    pub fn remove_where<F: Fn(&DraftKey) -> bool>(&mut self, predicate: F) {
        let doomed: Vec<DraftKey> = self
            .sessions
            .keys()
            .filter(|key| predicate(key))
            .cloned()
            .collect();
        for key in doomed {
            self.sessions.remove(&key);
            if self.active.as_ref() == Some(&key) {
                self.active = None;
            }
        }
    }

    pub fn keys(&self) -> Vec<DraftKey> {
        self.sessions.keys().cloned().collect()
    }
}

/// Convenience for `send_scope`-style callers: a scope whose ref id is set but
/// title empty gets a human label from the loaded scope options.
pub fn resolve_scope_title(scope: &SessionScope, scope_options: &[crate::models::ScopeOption]) -> SessionScope {
    let mut scope = scope.clone();
    if let Some(id) = scope.ref_id {
        if scope.title.trim().is_empty() {
            let key = format!("{}:{}", scope.origin(), id);
            scope.title = scope_options
                .iter()
                .find(|option| option.id == key)
                .map(|option| option.name.clone())
                .unwrap_or_else(|| match scope.kind {
                    ScopeKind::Case => format!("案件 #{id}"),
                    _ => format!("合同 #{id}"),
                });
        }
    }
    scope
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::draft::{ComposerDraft, DraftDestination, DraftKey, SendIntent, DraftOwner, SelectionEpoch, SendMode};
    use crate::draft_storage::AccountNamespace;

    fn draft_key() -> DraftKey {
        DraftKey::new(
            AccountNamespace::new("https://demo.example.test/api/v1", Some(1), None),
            DraftDestination::Session("s-1".into()),
            Some(&SessionScope::chat()),
        )
    }

    fn snapshot(agents: Vec<AgentSpec>) -> SendSnapshot {
        let key = draft_key();
        let draft = ComposerDraft::new(key.clone());
        let owner = DraftOwner {
            selection: SelectionEpoch {
                key,
                login: "l".into(),
                generation: "g".into(),
            },
            editor_id: draft.editor_id.clone(),
        };
        SendSnapshot::new(
            SendIntent {
                owner,
                revision: 0,
                mode: SendMode::Message,
                target_run: None,
            },
            draft,
            SessionScope::chat(),
            agents,
            None,
            None,
        )
    }

    fn spec(kind: &str) -> AgentSpec {
        AgentSpec {
            kind: kind.to_string(),
            model: None,
            thinking_level: None,
        }
    }

    fn event(kind: &str) -> AgentStreamEvent {
        AgentStreamEvent::new(kind)
    }

    fn delta(content: &str, agent: Option<&str>) -> AgentStreamEvent {
        let mut event = event("delta");
        event.content = Some(content.to_string());
        event.agent = agent.map(|agent| agent.to_string());
        event
    }

    #[test]
    fn single_lane_run_creates_one_bubble_and_starts_submitting() {
        let snapshot = snapshot(vec![spec("pi")]);
        let run = SessionRun::new(&snapshot, None, true);
        assert_eq!(run.bubbles.len(), 1);
        assert!(!run.multi());
        assert_eq!(run.user_id.as_deref().map(|id| id.len()), Some(36));
        assert_eq!(run.phase, RunPhase::Submitting, "session already exists, no attachments");
        assert!(run.is_streaming());
        assert_eq!(run.idempotency_key, snapshot.idempotency_key);
        assert_eq!(run.bubble_ids().len(), 2);
    }

    #[test]
    fn multi_lane_run_keys_bubbles_by_agent_kind() {
        let snapshot = snapshot(vec![spec("pi"), spec("codex"), spec("qoder")]);
        let run = SessionRun::new(&snapshot, None, false);
        assert_eq!(run.bubbles.len(), 3);
        assert!(run.multi());
        assert!(run.bubbles.contains_key("pi"));
        assert!(run.bubbles.contains_key("codex"));
        assert!(!run.bubbles.contains_key(""));
        assert_eq!(
            run.bubbles.values().collect::<BTreeSet<_>>().len(),
            3,
            "every lane gets its own bubble id"
        );
    }

    #[test]
    fn local_draft_starts_creating_and_attachments_add_an_upload_phase() {
        let mut local = snapshot(vec![spec("pi")]);
        local.draft.key = DraftKey::new(
            AccountNamespace::new("https://demo.example.test/api/v1", Some(1), None),
            DraftDestination::Local("local-1".into()),
            Some(&SessionScope::chat()),
        );
        let creating = SessionRun::new(&local, None, false);
        assert_eq!(creating.phase, RunPhase::Creating, "no session yet");

        let mut with_file = snapshot(vec![spec("pi")]);
        with_file.draft.attachments.push(crate::draft::DraftAttachment::new(
            "att-1".into(),
            "虚构.pdf".into(),
            "application/pdf".into(),
            vec![1],
        ));
        let uploading = SessionRun::new(&with_file, None, false);
        assert_eq!(uploading.phase, RunPhase::Uploading);
        assert_eq!(uploading.files.len(), 1);
        assert_eq!(uploading.files[0].state, UploadState::Waiting);
    }

    #[test]
    fn retry_reuses_receipts_wire_and_idempotency_key_of_the_same_send() {
        let snap = snapshot(vec![spec("pi")]);
        let mut first = SessionRun::new(&snap, None, false);
        first.wire = Some("已编码的消息".into());
        first.receipts.insert(
            "att-1".into(),
            AttachmentReceipt {
                attachment_id: "att-1".into(),
                filename: "虚构.pdf".into(),
                ..Default::default()
            },
        );
        let second = SessionRun::new(&snap, Some(&first), false);
        assert_eq!(second.idempotency_key, first.idempotency_key);
        assert_eq!(second.wire.as_deref(), Some("已编码的消息"));
        assert_ne!(second.id, first.id, "each subscription generation is new");
        // A different snapshot never inherits anything.
        let other = snapshot(vec![spec("pi")]);
        let unrelated = SessionRun::new(&other, Some(&first), false);
        assert!(unrelated.wire.is_none());
        assert!(unrelated.receipts.is_empty());
    }

    #[test]
    fn single_lane_accept_routes_by_lane_and_rejects_foreign_agents() {
        let snap = snapshot(vec![spec("pi")]);
        let mut run = SessionRun::new(&snap, None, false);
        assert!(run.accept(&delta("你好", None), Some(1), false));
        assert!(run.accept(&delta("你好", Some("pi")), Some(2), false));
        assert!(
            !run.accept(&delta("别人的", Some("codex")), Some(3), false),
            "a frame for another agent must not land in the single lane"
        );
        assert_eq!(run.last_event_id, 2, "rejected frames never advance the cursor");
    }

    #[test]
    fn multi_lane_accept_requires_a_known_open_lane() {
        let snap = snapshot(vec![spec("pi"), spec("codex")]);
        let mut run = SessionRun::new(&snap, None, false);
        assert!(run.accept(&delta("甲的正文", Some("pi")), Some(1), false));
        assert_eq!(run.started_lanes.iter().cloned().collect::<Vec<_>>(), vec!["pi"]);
        assert!(!run.accept(&delta("未知栏", Some("qoder")), Some(2), false));

        // Lane-free control frames are allowed outside a lane.
        let approval = event("approval_request");
        assert!(run.accept(&approval, Some(3), false));
        assert!(!run.accept(&delta("无名栏的正文", None), Some(4), false));
    }

    #[test]
    fn closed_lane_rejects_late_frames() {
        let snap = snapshot(vec![spec("pi"), spec("codex")]);
        let mut run = SessionRun::new(&snap, None, false);
        let mut done = event("done");
        done.agent = Some("pi".into());
        done.message_id = Some(70);
        assert!(run.accept(&done, Some(1), false));
        run.closed.insert("pi".into());
        assert!(!run.accept(&delta("迟到正文", Some("pi")), Some(2), false));
        assert!(run.accept(&delta("另一栏仍在跑", Some("codex")), Some(3), false));
        assert!(!run.closed_all());
    }

    #[test]
    fn cursor_never_goes_backwards() {
        let snap = snapshot(vec![spec("pi")]);
        let mut run = SessionRun::new(&snap, None, false);
        assert!(run.accept(&delta("一", None), Some(5), false));
        assert!(!run.accept(&delta("二", None), Some(5), false));
        assert!(!run.accept(&delta("三", None), Some(4), false));
        assert!(run.accept(&delta("四", None), Some(6), false));
        assert_eq!(run.last_event_id, 6);
    }

    #[test]
    fn run_id_is_bound_per_lane_and_never_shared() {
        let snap = snapshot(vec![spec("pi"), spec("codex")]);
        let mut run = SessionRun::new(&snap, None, false);
        let mut frame = delta("甲", Some("pi"));
        frame.run_id = Some("run-a".into());
        assert!(run.accept(&frame, Some(1), false));
        // Same run id on another lane is impossible.
        let mut other_lane = delta("乙", Some("codex"));
        other_lane.run_id = Some("run-a".into());
        assert!(!run.accept(&other_lane, Some(2), false));
        // Another run id on the same lane is a different run.
        let mut other_run = delta("甲2", Some("pi"));
        other_run.run_id = Some("run-b".into());
        assert!(!run.accept(&other_run, Some(3), false));
    }

    #[test]
    fn replay_only_admits_control_frames() {
        let snap = snapshot(vec![spec("pi")]);
        let mut run = SessionRun::new(&snap, None, false);
        assert!(!run.accept(&delta("回放的正文", None), None, true));
        let mut usage = event("usage");
        usage.output_tokens = Some(3);
        assert!(!run.accept(&usage, None, true));
        let ui = event("ui_action");
        assert!(!run.accept(&ui, None, true));
        for kind in REPLAY_CONTROL_TYPES {
            let mut frame = event(kind);
            frame.agent = Some("pi".into());
            assert!(
                run.accept(&frame, None, true),
                "{kind} must be replayable"
            );
        }
        assert_eq!(run.last_event_id, 0, "replay frames carry no cursor");
    }

    #[test]
    fn replay_done_without_run_id_is_rejected_once_a_run_is_known() {
        let snap = snapshot(vec![spec("pi")]);
        let mut run = SessionRun::new(&snap, None, false);
        let mut live = delta("正文", None);
        live.run_id = Some("run-a".into());
        assert!(run.accept(&live, Some(1), false));
        let done = event("done");
        assert!(!run.accept(&done, None, true), "an anonymous replay done is not ours");
        let mut replayed_done = event("done");
        replayed_done.run_id = Some("run-a".into());
        assert!(run.accept(&replayed_done, None, true));
    }

    #[test]
    fn degraded_activity_sets_the_flag_and_phase_moves_to_streaming() {
        let snap = snapshot(vec![spec("pi")]);
        let mut run = SessionRun::new(&snap, None, false);
        let mut activity = event("activity");
        activity.status = Some("degraded".into());
        assert!(run.accept(&activity, Some(1), false));
        assert!(run.degraded);
        assert_eq!(run.phase, RunPhase::Streaming);
        assert!(!run.may_have_run, "activity alone does not prove the model ran");
        assert!(run.received_frame);
    }

    #[test]
    fn record_error_marks_duplicate_rate_limit_and_retry_after() {
        let snap = snapshot(vec![spec("pi")]);
        let mut run = SessionRun::new(&snap, None, false);
        run.record_error(Some("duplicate_message"), None, 1_000);
        assert!(run.duplicate);
        assert_eq!(run.retry_after, None);

        let mut rate = SessionRun::new(&snap, None, false);
        rate.record_error(
            Some("rate_limited"),
            Some(&serde_json::json!({"retry_after_seconds": 30})),
            1_000,
        );
        assert!(rate.rate_limited);
        assert_eq!(rate.retry_after, Some(1_030));
    }

    #[test]
    fn record_http_failure_reads_only_json_fields_and_429_marks_rate_limit() {
        let snap = snapshot(vec![spec("pi")]);
        let mut run = SessionRun::new(&snap, None, false);
        run.record_http_failure(
            409,
            r#"{"detail":{"code":"duplicate_message","retry_after_seconds":5}}"#,
            2_000,
        );
        assert!(run.duplicate);
        assert_eq!(run.retry_after, Some(2_005));

        let mut limited = SessionRun::new(&snap, None, false);
        limited.record_http_failure(429, "not json 密文响应体", 3_000);
        assert!(limited.rate_limited);
        assert_eq!(limited.retry_after, None);
        assert!(!limited.duplicate);
    }

    #[test]
    fn confirmations_gate_completion_per_lane() {
        let snap = snapshot(vec![spec("pi"), spec("codex")]);
        let mut run = SessionRun::new(&snap, None, false);
        run.confirmed.insert("pi".into(), 70);
        assert!(!run.confirmed_all());
        run.confirmed.insert("codex".into(), 71);
        assert!(run.confirmed_all());
        run.failed.insert("codex".into());
        assert!(!run.confirmed_all(), "a failed lane is never a confirmed turn");

        let mut skipped = SessionRun::new(&snap, None, false);
        skipped.confirmed.insert("pi".into(), 70);
        skipped.skipped_lanes.insert("codex".into());
        assert!(skipped.confirmed_all(), "a skipped lane counts as settled");
    }

    #[test]
    fn registry_projects_runtimes_and_keeps_one_active_slot() {
        let mut registry = RunRegistry::new();
        let key = draft_key();
        let snap = snapshot(vec![spec("pi")]);
        let run_id = {
            let run = SessionRun::new(&snap, None, false);
            let id = run.id.clone();
            registry.begin(&key, run);
            id
        };
        assert_eq!(registry.active_key(), Some(&key));
        assert!(registry.contains(&key, &run_id));
        assert_eq!(registry.active_phase(), Some(RunPhase::Submitting));

        // A second destination projects on demand but never steals the slot.
        let other_key = DraftKey::new(
            AccountNamespace::new("https://demo.example.test/api/v1", Some(1), None),
            DraftDestination::Session("s-2".into()),
            Some(&SessionScope::chat()),
        );
        let _ = registry.project(&other_key);
        assert_eq!(registry.active_key(), Some(&key));

        registry.release(&key, &run_id);
        assert_eq!(registry.active_key(), None);
        let _ = registry.get(&key).expect("runtime kept for later rendering");
    }

    #[test]
    fn registry_bind_moves_the_active_slot_to_the_created_session() {
        let mut registry = RunRegistry::new();
        let local = DraftKey::new(
            AccountNamespace::new("https://demo.example.test/api/v1", Some(1), None),
            DraftDestination::Local("local-1".into()),
            Some(&SessionScope::chat()),
        );
        let snap = snapshot(vec![spec("pi")]);
        let run = SessionRun::new(&snap, None, false);
        registry.begin(&local, run);
        let real = draft_key();
        registry.bind(&local, &real);
        assert_eq!(registry.active_key(), Some(&real));
        assert!(registry.get(&local).is_none());
        assert!(registry.get(&real).is_some());
    }

    #[test]
    fn registry_remove_where_clears_matching_keys_and_the_slot() {
        let mut registry = RunRegistry::new();
        let key = draft_key();
        let snap = snapshot(vec![spec("pi")]);
        registry.begin(&key, SessionRun::new(&snap, None, false));
        registry.remove_where(|key| key.session_id() == Some("s-1"));
        assert_eq!(registry.active_key(), None);
        assert!(registry.get(&key).is_none());
        assert!(registry.keys().is_empty());
    }

    #[test]
    fn scope_title_falls_back_to_scope_options_or_a_label() {
        let scope = SessionScope {
            kind: ScopeKind::Case,
            ref_id: Some(42),
            title: String::new(),
        };
        let options = vec![crate::models::ScopeOption {
            id: "case:42".into(),
            kind: "case".into(),
            name: "虚构项目".into(),
            contract_id: None,
            status: None,
        }];
        assert_eq!(resolve_scope_title(&scope, &options).title, "虚构项目");
        assert_eq!(resolve_scope_title(&scope, &[]).title, "案件 #42");
        let contract = SessionScope {
            kind: ScopeKind::Contract,
            ref_id: Some(7),
            title: "已有标题".into(),
        };
        assert_eq!(resolve_scope_title(&contract, &[]).title, "已有标题");
    }
}
