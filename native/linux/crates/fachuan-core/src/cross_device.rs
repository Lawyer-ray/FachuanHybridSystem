//! Cross-device sync pure models and reconciler.
//!
//! Port of Apple's `CrossDeviceModel.swift`, `CrossDeviceNoticeModels.swift` and
//! `CrossDeviceReconciler.swift`.
//!
//! Boundary: sessions, tasks, approvals, questions, reviews and synthesis follow
//! server state; the device keeps only operations awaiting server confirmation and
//! never optimistically executes them twice. Draft bodies, original attachments,
//! personal verification records, local cache and local selections never sync by
//! default; even with draft continuation explicitly enabled it requires permission,
//! encryption, version-conflict preservation, delete propagation and retention.

use std::collections::{BTreeSet, HashMap, HashSet};

use crate::models::{
    AgentSession, PendingApproval, PendingQuestion, QuestionAnswerReceipt, TaskCancelReceipt,
};
use crate::task_monitor::{TaskItem, TaskItemState};

// MARK: - Data classes and sync policy

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum CrossDeviceDataClass {
    Sessions,
    Tasks,
    Approvals,
    Questions,
    Reviews,
    Synthesis,
    LocalSelections,
    DraftBody,
    OriginalAttachments,
    PersonalVerificationRecords,
    LocalCache,
}

impl CrossDeviceDataClass {
    pub const ALL: [CrossDeviceDataClass; 11] = [
        Self::Sessions,
        Self::Tasks,
        Self::Approvals,
        Self::Questions,
        Self::Reviews,
        Self::Synthesis,
        Self::LocalSelections,
        Self::DraftBody,
        Self::OriginalAttachments,
        Self::PersonalVerificationRecords,
        Self::LocalCache,
    ];
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CrossDeviceDraftConflictPolicy {
    /// Cross-device draft continuation must keep both copies; silent overwrite is forbidden.
    PreserveBoth,
    Overwrite,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CrossDeviceDraftContinuationPolicy {
    pub explicitly_enabled: bool,
    pub explicit_permission: bool,
    pub encrypted: bool,
    pub version_conflict: CrossDeviceDraftConflictPolicy,
    pub delete_propagation: bool,
    pub retention_days: Option<i64>,
}

impl Default for CrossDeviceDraftContinuationPolicy {
    fn default() -> Self {
        Self {
            explicitly_enabled: false,
            explicit_permission: false,
            encrypted: false,
            version_conflict: CrossDeviceDraftConflictPolicy::PreserveBoth,
            delete_propagation: false,
            retention_days: None,
        }
    }
}

impl CrossDeviceDraftContinuationPolicy {
    /// All five requirements are mandatory: switch, permission, encryption, preserve-both, delete+retention.
    pub fn is_complete(&self) -> bool {
        self.explicitly_enabled
            && self.explicit_permission
            && self.encrypted
            && self.version_conflict == CrossDeviceDraftConflictPolicy::PreserveBoth
            && self.delete_propagation
            && self.retention_days.unwrap_or(0) > 0
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct CrossDeviceSyncPolicy {
    pub draft_continuation: Option<CrossDeviceDraftContinuationPolicy>,
}

impl CrossDeviceSyncPolicy {
    /// Default policy: sync only server-authoritative data, never local-private content.
    pub fn new_default() -> Self {
        Self {
            draft_continuation: None,
        }
    }

    pub fn server_confirmed_data_classes(&self) -> BTreeSet<CrossDeviceDataClass> {
        [
            CrossDeviceDataClass::Sessions,
            CrossDeviceDataClass::Tasks,
            CrossDeviceDataClass::Approvals,
            CrossDeviceDataClass::Questions,
            CrossDeviceDataClass::Reviews,
            CrossDeviceDataClass::Synthesis,
        ]
        .into_iter()
        .collect()
    }

    pub fn allows(&self, data_class: CrossDeviceDataClass) -> bool {
        match data_class {
            CrossDeviceDataClass::Sessions
            | CrossDeviceDataClass::Tasks
            | CrossDeviceDataClass::Approvals
            | CrossDeviceDataClass::Questions
            | CrossDeviceDataClass::Reviews
            | CrossDeviceDataClass::Synthesis => true,
            // Draft bodies only continue across devices when the complete policy is in place.
            CrossDeviceDataClass::DraftBody => self
                .draft_continuation
                .as_ref()
                .map(CrossDeviceDraftContinuationPolicy::is_complete)
                .unwrap_or(false),
            CrossDeviceDataClass::LocalSelections
            | CrossDeviceDataClass::OriginalAttachments
            | CrossDeviceDataClass::PersonalVerificationRecords
            | CrossDeviceDataClass::LocalCache => false,
        }
    }

    pub fn blocks_all_local_only_data(&self) -> bool {
        [
            CrossDeviceDataClass::LocalSelections,
            CrossDeviceDataClass::DraftBody,
            CrossDeviceDataClass::OriginalAttachments,
            CrossDeviceDataClass::PersonalVerificationRecords,
            CrossDeviceDataClass::LocalCache,
        ]
        .iter()
        .all(|data_class| !self.allows(*data_class))
    }
}

// MARK: - Account-isolated local keys

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum CrossDeviceLocalDataType {
    Selection,
    Draft,
    Pending,
    Cache,
}

impl CrossDeviceLocalDataType {
    pub const ALL: [CrossDeviceLocalDataType; 4] = [
        Self::Selection,
        Self::Draft,
        Self::Pending,
        Self::Cache,
    ];

    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Selection => "selection",
            Self::Draft => "draft",
            Self::Pending => "pending",
            Self::Cache => "cache",
        }
    }
}

/// Local selections/drafts/pending/cache must be keyed by account and device together.
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct CrossDeviceLocalKey {
    pub account_id: String,
    pub device_id: String,
    pub data_type: CrossDeviceLocalDataType,
    pub item_id: String,
}

impl CrossDeviceLocalKey {
    pub fn new(
        account_id: &str,
        device_id: &str,
        data_type: CrossDeviceLocalDataType,
        item_id: &str,
    ) -> Self {
        Self {
            account_id: account_id.to_string(),
            device_id: device_id.to_string(),
            data_type,
            item_id: item_id.to_string(),
        }
    }

    pub fn storage_key(&self) -> String {
        format!(
            "{}|{}|{}|{}",
            self.account_id,
            self.device_id,
            self.data_type.as_str(),
            self.item_id
        )
    }

    pub fn belongs_to(&self, account_id: &str, device_id: &str) -> bool {
        self.account_id == account_id && self.device_id == device_id
    }
}

// MARK: - Entity references (real server IDs)

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum CrossDeviceEntityKind {
    Session,
    Task,
    Approval,
    Question,
    Review,
    SynthesisJob,
    Synthesis,
}

#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct CrossDeviceEntityRef {
    pub kind: CrossDeviceEntityKind,
    pub session_id: Option<String>,
    pub task_id: Option<String>,
    pub approval_id: Option<String>,
    pub question_id: Option<String>,
    pub review_id: Option<String>,
    pub synthesis_job_id: Option<String>,
    pub synthesis_id: Option<String>,
}

impl CrossDeviceEntityRef {
    pub fn new(kind: CrossDeviceEntityKind) -> Self {
        Self {
            kind,
            session_id: None,
            task_id: None,
            approval_id: None,
            question_id: None,
            review_id: None,
            synthesis_job_id: None,
            synthesis_id: None,
        }
    }

    pub fn session(session_id: &str) -> Self {
        Self {
            session_id: Some(session_id.to_string()),
            ..Self::new(CrossDeviceEntityKind::Session)
        }
    }

    pub fn task(item: &TaskItem) -> Self {
        Self::task_ids(&item.session_id, item.task_id.as_deref())
    }

    pub fn task_ids(session_id: &str, task_id: Option<&str>) -> Self {
        Self {
            session_id: Some(session_id.to_string()),
            task_id: task_id.map(str::to_string),
            ..Self::new(CrossDeviceEntityKind::Task)
        }
    }

    pub fn approval(approval: &PendingApproval) -> Self {
        Self::approval_ids(approval.session_id.as_deref(), &approval.approval_id)
    }

    pub fn approval_ids(session_id: Option<&str>, approval_id: &str) -> Self {
        Self {
            session_id: session_id.map(str::to_string),
            approval_id: Some(approval_id.to_string()),
            ..Self::new(CrossDeviceEntityKind::Approval)
        }
    }

    pub fn question(question: &PendingQuestion) -> Self {
        Self::question_ids(&question.session_id, &question.question_id)
    }

    pub fn question_ids(session_id: &str, question_id: &str) -> Self {
        Self {
            session_id: Some(session_id.to_string()),
            question_id: Some(question_id.to_string()),
            ..Self::new(CrossDeviceEntityKind::Question)
        }
    }

    pub fn review(review_id: &str, session_id: &str) -> Self {
        Self {
            session_id: Some(session_id.to_string()),
            review_id: Some(review_id.to_string()),
            ..Self::new(CrossDeviceEntityKind::Review)
        }
    }

    pub fn synthesis_job(job_id: &str, session_id: &str) -> Self {
        Self {
            session_id: Some(session_id.to_string()),
            synthesis_job_id: Some(job_id.to_string()),
            ..Self::new(CrossDeviceEntityKind::SynthesisJob)
        }
    }

    pub fn synthesis(synthesis_id: &str, session_id: &str) -> Self {
        Self {
            session_id: Some(session_id.to_string()),
            synthesis_id: Some(synthesis_id.to_string()),
            ..Self::new(CrossDeviceEntityKind::Synthesis)
        }
    }

    /// Stable dedupe key built from real server IDs.
    pub fn canonical_key(&self) -> String {
        let session = self.session_id.as_deref().unwrap_or("");
        match self.kind {
            CrossDeviceEntityKind::Session => format!("session|{session}"),
            CrossDeviceEntityKind::Task => {
                format!("task|{session}|{}", self.task_id.as_deref().unwrap_or(""))
            }
            CrossDeviceEntityKind::Approval => format!(
                "approval|{session}|{}",
                self.approval_id.as_deref().unwrap_or("")
            ),
            CrossDeviceEntityKind::Question => format!(
                "question|{session}|{}",
                self.question_id.as_deref().unwrap_or("")
            ),
            CrossDeviceEntityKind::Review => {
                format!("review|{session}|{}", self.review_id.as_deref().unwrap_or(""))
            }
            CrossDeviceEntityKind::SynthesisJob => format!(
                "synthesis_job|{session}|{}",
                self.synthesis_job_id.as_deref().unwrap_or("")
            ),
            CrossDeviceEntityKind::Synthesis => format!(
                "synthesis|{session}|{}",
                self.synthesis_id.as_deref().unwrap_or("")
            ),
        }
    }
}

// MARK: - Operations and state

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum CrossDeviceAction {
    Approve,
    Reject,
    AnswerQuestion,
    SkipQuestion,
    CancelTask,
    AdoptReview,
    StartSynthesis,
    CancelSynthesis,
}

impl CrossDeviceAction {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Approve => "approve",
            Self::Reject => "reject",
            Self::AnswerQuestion => "answerQuestion",
            Self::SkipQuestion => "skipQuestion",
            Self::CancelTask => "cancelTask",
            Self::AdoptReview => "adoptReview",
            Self::StartSynthesis => "startSynthesis",
            Self::CancelSynthesis => "cancelSynthesis",
        }
    }
}

/// Locally initiated operation not yet confirmed by the server. `id` is the local idempotency key.
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct CrossDevicePendingOp {
    pub id: String,
    pub entity: CrossDeviceEntityRef,
    pub action: CrossDeviceAction,
    pub base_server_version: i64,
    pub created_at: Option<i64>,
}

impl CrossDevicePendingOp {
    pub fn new(
        id: &str,
        entity: CrossDeviceEntityRef,
        action: CrossDeviceAction,
        base_server_version: i64,
    ) -> Self {
        Self {
            id: id.to_string(),
            entity,
            action,
            base_server_version,
            created_at: None,
        }
    }

    pub fn dedupe_key(&self) -> String {
        format!("{}|{}", self.entity.canonical_key(), self.action.as_str())
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CrossDeviceState {
    pub device_id: String,
    pub account_id: String,
    pub last_synced_at: Option<i64>,
    pub pending_local_ops: Vec<CrossDevicePendingOp>,
    pub confirmed_server_version: i64,
}

impl CrossDeviceState {
    pub fn new(device_id: &str, account_id: &str) -> Self {
        Self {
            device_id: device_id.to_string(),
            account_id: account_id.to_string(),
            last_synced_at: None,
            pending_local_ops: Vec::new(),
            confirmed_server_version: 0,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum CrossDeviceOpOutcome {
    /// Server explicitly confirmed this operation took effect.
    Confirmed,
    /// Another device already handled it; never execute twice.
    PeerHandled,
    /// Pending item/operation no longer exists or expired.
    Expired,
    /// Server confirmed the task was cancelled.
    Cancelled,
    /// Question submitted after timeout: server records a receipt only, answer generation is untouched.
    AcceptedAfterTimeout { note: String },
    /// Server explicitly did not apply it (cancel not effective or task already finished).
    NotApplied { message: String },
    /// Server version conflict: keep local unconfirmed content, overwrite neither side.
    Conflict { server_version: i64 },
    /// Server rejected.
    Rejected { message: String },
    /// No receipt yet or unknown network outcome: keep pending op and refetch authoritative state.
    Unknown { message: String },
}

impl CrossDeviceOpOutcome {
    /// Only a definite server result removes the pending op from the local queue.
    pub fn removes_pending_op(&self) -> bool {
        matches!(
            self,
            Self::Confirmed
                | Self::PeerHandled
                | Self::Expired
                | Self::Cancelled
                | Self::AcceptedAfterTimeout { .. }
                | Self::NotApplied { .. }
                | Self::Rejected { .. }
        )
    }

    pub fn is_applied_by_server(&self) -> bool {
        matches!(self, Self::Confirmed | Self::Cancelled)
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CrossDeviceOpResolution {
    pub op_id: String,
    pub entity: CrossDeviceEntityRef,
    pub action: CrossDeviceAction,
    pub outcome: CrossDeviceOpOutcome,
}

impl CrossDeviceOpResolution {
    pub fn new(
        op_id: &str,
        entity: CrossDeviceEntityRef,
        action: CrossDeviceAction,
        outcome: CrossDeviceOpOutcome,
    ) -> Self {
        Self {
            op_id: op_id.to_string(),
            entity,
            action,
            outcome,
        }
    }

    pub fn display_message(&self) -> String {
        match &self.outcome {
            CrossDeviceOpOutcome::Confirmed => "服务端已确认生效。".to_string(),
            CrossDeviceOpOutcome::PeerHandled => "已由其他端处理，本机不会重复执行。".to_string(),
            CrossDeviceOpOutcome::Expired => "该操作已失效，本机未执行。".to_string(),
            CrossDeviceOpOutcome::Cancelled => "服务端已确认取消。".to_string(),
            CrossDeviceOpOutcome::AcceptedAfterTimeout { note } => {
                let trimmed = note.trim();
                let receipt = if trimmed.is_empty() {
                    "服务端已记录你的补交。".to_string()
                } else {
                    format!("服务端回执：{trimmed}")
                };
                format!("已超时，本轮已按假设继续；{receipt} 补交只记录回执，不会改变正在生成的回答。")
            }
            CrossDeviceOpOutcome::NotApplied { message } => {
                let trimmed = message.trim();
                if trimmed.is_empty() {
                    "操作未生效：服务端未确认生效，请以服务端状态为准。".to_string()
                } else {
                    format!("操作未生效：{trimmed}")
                }
            }
            CrossDeviceOpOutcome::Conflict { server_version } => format!(
                "版本冲突（服务端版本 {server_version}）：本地内容已保留，未覆盖服务端数据。"
            ),
            CrossDeviceOpOutcome::Rejected { message } => {
                let trimmed = message.trim();
                if trimmed.is_empty() {
                    "服务端未接受：未给出原因".to_string()
                } else {
                    format!("服务端未接受：{trimmed}")
                }
            }
            CrossDeviceOpOutcome::Unknown { message } => {
                let trimmed = message.trim();
                if trimmed.is_empty() {
                    "等待服务端确认：请重新拉取权威状态。".to_string()
                } else {
                    format!("等待服务端确认：{trimmed}")
                }
            }
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CrossDeviceServerOpResult {
    pub op_id: String,
    pub outcome: CrossDeviceOpOutcome,
    pub server_version: i64,
}

impl CrossDeviceServerOpResult {
    pub fn new(op_id: &str, outcome: CrossDeviceOpOutcome, server_version: i64) -> Self {
        Self {
            op_id: op_id.to_string(),
            outcome,
            server_version,
        }
    }
}

/// One authoritative snapshot. `connection_last_event_id` is only an SSE cursor.
#[derive(Debug, Clone, PartialEq)]
pub struct CrossDeviceServerSnapshot {
    pub account_id: String,
    pub server_version: i64,
    pub fetched_at: i64,
    pub sessions: Vec<AgentSession>,
    pub tasks: Vec<TaskItem>,
    pub pending_approvals: Vec<PendingApproval>,
    pub pending_questions: Vec<PendingQuestion>,
    pub review_ids: Vec<String>,
    pub synthesis_job_ids: Vec<String>,
    pub synthesis_ids: Vec<String>,
    pub handled_approval_ids: HashSet<String>,
    pub handled_question_ids: HashSet<String>,
    pub op_results: HashMap<String, CrossDeviceServerOpResult>,
    pub connection_last_event_id: Option<i64>,
}

impl CrossDeviceServerSnapshot {
    pub fn new(account_id: &str, server_version: i64, fetched_at: i64) -> Self {
        Self {
            account_id: account_id.to_string(),
            server_version,
            fetched_at,
            sessions: Vec::new(),
            tasks: Vec::new(),
            pending_approvals: Vec::new(),
            pending_questions: Vec::new(),
            review_ids: Vec::new(),
            synthesis_job_ids: Vec::new(),
            synthesis_ids: Vec::new(),
            handled_approval_ids: HashSet::new(),
            handled_question_ids: HashSet::new(),
            op_results: HashMap::new(),
            connection_last_event_id: None,
        }
    }
}

// MARK: - Notice and banner value models

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum CrossDeviceNoticeKind {
    Synced,
    PendingLocalOps,
    PeerHandled,
    Expired,
    OfflinePendingRecheck,
    PushUnavailable,
    VersionConflict,
    QuestionTimeoutReceipt,
    NotApplied,
    AccountMismatch,
    DraftLocalOnly,
    DraftConflict,
    ForegroundRecheck,
}

impl CrossDeviceNoticeKind {
    /// Banner copy is generated from the kind only, never interpolating sensitive data.
    pub fn default_message(&self) -> &'static str {
        match self {
            Self::Synced => "已与服务端同步。",
            Self::PendingLocalOps => "仍有未决操作待服务端确认，已保留在本地。",
            Self::PeerHandled => "已由其他端处理，本机不会重复执行。",
            Self::Expired => "该操作已失效，本机未执行。",
            Self::OfflinePendingRecheck => {
                "离线待补查：网络恢复后先重新拉取服务端权威状态，再对齐未决操作。"
            }
            Self::PushUnavailable => {
                "当前不支持推送：进程挂起/未运行不保证实时提醒，回到前台会自动补查。"
            }
            Self::VersionConflict => "版本冲突：已保留本地内容，未覆盖服务端数据。",
            Self::QuestionTimeoutReceipt => {
                "提问已超时：补交只记录回执，不会改变正在生成的回答。"
            }
            Self::NotApplied => "服务端未确认操作生效，请以服务端状态为准。",
            Self::AccountMismatch => "账号不一致：本地选择、草稿、待办与缓存保持隔离，未合并。",
            Self::DraftLocalOnly => "草稿正文默认仅保存在本机，不参与跨设备同步。",
            Self::DraftConflict => "草稿版本冲突：已保留本机草稿，未自动覆盖。",
            Self::ForegroundRecheck => "回到前台：已触发服务端状态补查。",
        }
    }

    pub fn default_tone(&self) -> CrossDeviceBannerTone {
        match self {
            Self::Synced => CrossDeviceBannerTone::Success,
            Self::PeerHandled
            | Self::Expired
            | Self::QuestionTimeoutReceipt
            | Self::ForegroundRecheck
            | Self::DraftLocalOnly => CrossDeviceBannerTone::Info,
            Self::PendingLocalOps
            | Self::OfflinePendingRecheck
            | Self::PushUnavailable
            | Self::VersionConflict
            | Self::NotApplied
            | Self::AccountMismatch
            | Self::DraftConflict => CrossDeviceBannerTone::Warning,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CrossDeviceBannerTone {
    Neutral,
    Info,
    Warning,
    Success,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CrossDeviceNotice {
    pub kind: CrossDeviceNoticeKind,
    pub message: String,
    pub tone: CrossDeviceBannerTone,
}

impl CrossDeviceNotice {
    pub fn new(kind: CrossDeviceNoticeKind) -> Self {
        Self {
            kind,
            message: kind.default_message().to_string(),
            tone: kind.default_tone(),
        }
    }

    pub fn with_message(kind: CrossDeviceNoticeKind, message: &str) -> Self {
        Self {
            kind,
            message: message.to_string(),
            tone: kind.default_tone(),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CrossDevicePushAvailability {
    Available,
    Unavailable,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CrossDeviceBannerModel {
    pub status_text: String,
    pub detail_text: Option<String>,
    pub notices: Vec<CrossDeviceNotice>,
    pub tone: CrossDeviceBannerTone,
    pub shows_recheck_action: bool,
    pub shows_dismiss_action: bool,
}

impl CrossDeviceBannerModel {
    pub fn is_visible(&self) -> bool {
        !self.status_text.is_empty() || !self.notices.is_empty()
    }

    pub fn accessibility_label(&self) -> String {
        let mut parts: Vec<String> = Vec::new();
        if !self.status_text.is_empty() {
            parts.push(self.status_text.clone());
        }
        if let Some(detail) = &self.detail_text {
            if !detail.is_empty() {
                parts.push(detail.clone());
            }
        }
        for notice in &self.notices {
            if !notice.message.is_empty() {
                parts.push(notice.message.clone());
            }
        }
        parts.join("；")
    }

    pub fn peer_handled_text(&self) -> Option<&str> {
        self.notices
            .iter()
            .find(|notice| notice.kind == CrossDeviceNoticeKind::PeerHandled)
            .map(|notice| notice.message.as_str())
    }

    pub fn offline_pending_text(&self) -> Option<&str> {
        self.notices
            .iter()
            .find(|notice| notice.kind == CrossDeviceNoticeKind::OfflinePendingRecheck)
            .map(|notice| notice.message.as_str())
    }

    pub fn push_unavailable_text(&self) -> Option<&str> {
        self.notices
            .iter()
            .find(|notice| notice.kind == CrossDeviceNoticeKind::PushUnavailable)
            .map(|notice| notice.message.as_str())
    }

    /// Rebuild fixed notice copy from kinds only; caller-supplied notice text is discarded.
    pub fn make(
        state: &CrossDeviceState,
        notices: &[CrossDeviceNotice],
        is_offline: bool,
        push: CrossDevicePushAvailability,
    ) -> Self {
        let mut seen: BTreeSet<u8> = BTreeSet::new();
        let mut sanitized: Vec<CrossDeviceNotice> = Vec::new();
        let mut append = |kind: CrossDeviceNoticeKind| {
            let key = kind as u8;
            if seen.insert(key) {
                sanitized.push(CrossDeviceNotice::new(kind));
            }
        };
        for notice in notices {
            append(notice.kind);
        }
        if is_offline {
            append(CrossDeviceNoticeKind::OfflinePendingRecheck);
        }
        if push == CrossDevicePushAvailability::Unavailable {
            append(CrossDeviceNoticeKind::PushUnavailable);
        }
        if !state.pending_local_ops.is_empty() && !is_offline {
            append(CrossDeviceNoticeKind::PendingLocalOps);
        }

        let account_mismatch = seen.contains(&(CrossDeviceNoticeKind::AccountMismatch as u8));
        let peer_handled = seen.contains(&(CrossDeviceNoticeKind::PeerHandled as u8));
        let pending = state.pending_local_ops.len();
        let (status_text, detail_text, tone) = if account_mismatch {
            (
                "账号不一致，已隔离".to_string(),
                Some("本地选择、草稿、待办与缓存不会与其他账号混用。".to_string()),
                CrossDeviceBannerTone::Warning,
            )
        } else if is_offline {
            let detail = if pending > 0 {
                format!("有 {pending} 项未决操作；网络恢复后先重新拉取权威状态，再对齐未决操作。")
            } else {
                "网络恢复后先重新拉取服务端权威状态，再对齐未决操作。".to_string()
            };
            ("离线待补查".to_string(), Some(detail), CrossDeviceBannerTone::Warning)
        } else if pending > 0 {
            (
                format!("同步中 · 待确认 {pending} 项"),
                Some("本机操作尚未获得服务端确认，不乐观执行第二次。".to_string()),
                CrossDeviceBannerTone::Info,
            )
        } else {
            (
                "已同步".to_string(),
                Some("操作结果以服务端确认为准。".to_string()),
                CrossDeviceBannerTone::Success,
            )
        };

        let shows_recheck =
            is_offline || pending > 0 || push == CrossDevicePushAvailability::Unavailable;
        Self {
            status_text,
            detail_text,
            notices: sanitized,
            tone,
            shows_recheck_action: shows_recheck,
            shows_dismiss_action: peer_handled,
        }
    }
}

// MARK: - Merge, recovery and conflict results

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CrossDeviceMergeResult {
    pub state: CrossDeviceState,
    pub resolutions: Vec<CrossDeviceOpResolution>,
    pub applied_op_ids: Vec<String>,
    pub peer_handled_op_ids: Vec<String>,
    pub retained_op_ids: Vec<String>,
    pub peer_handled_entities: Vec<CrossDeviceEntityRef>,
    pub notices: Vec<CrossDeviceNotice>,
    pub account_mismatch: bool,
    pub requires_authoritative_refresh: bool,
}

#[derive(Debug, Clone, PartialEq)]
pub struct CrossDevicePendingRefresh {
    pub active_approvals: Vec<PendingApproval>,
    pub active_questions: Vec<PendingQuestion>,
    pub peer_handled_approvals: Vec<PendingApproval>,
    pub peer_handled_questions: Vec<PendingQuestion>,
    pub expired_approval_ids: Vec<String>,
    pub expired_question_ids: Vec<String>,
    pub notices: Vec<CrossDeviceNotice>,
    pub account_mismatch: bool,
}

impl CrossDevicePendingRefresh {
    pub fn peer_handled_entity_refs(&self) -> Vec<CrossDeviceEntityRef> {
        let mut refs: Vec<CrossDeviceEntityRef> = self
            .peer_handled_approvals
            .iter()
            .map(CrossDeviceEntityRef::approval)
            .collect();
        refs.extend(
            self.peer_handled_questions
                .iter()
                .map(CrossDeviceEntityRef::question),
        );
        refs
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum CrossDeviceRecoveryStep {
    /// Refetch authoritative server state before aligning pending operations.
    RefetchAuthoritativeState { account_id: String },
    AlignPendingOps { op_ids: Vec<String> },
    /// Resumes the SSE connection only; `last_event_id` is not a sync protocol.
    ResumeConnection { last_event_id: i64 },
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CrossDeviceRecoveryPlan {
    pub steps: Vec<CrossDeviceRecoveryStep>,
    pub pending_op_ids: Vec<String>,
    pub connection_last_event_id: Option<i64>,
    pub authoritative_refresh_first: bool,
    pub should_resend_original_question: bool,
    pub notices: Vec<CrossDeviceNotice>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CrossDeviceForegroundCheck {
    pub should_recheck: bool,
    pub reason: String,
    pub notices: Vec<CrossDeviceNotice>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CrossDeviceDraftVersion {
    pub draft_id: String,
    pub account_id: String,
    pub device_id: String,
    pub revision: i64,
    /// Last revision aligned with the server; decides which side really changed.
    pub base_revision: i64,
    pub updated_at: Option<i64>,
}

impl CrossDeviceDraftVersion {
    pub fn new(
        draft_id: &str,
        account_id: &str,
        device_id: &str,
        revision: i64,
        base_revision: i64,
    ) -> Self {
        Self {
            draft_id: draft_id.to_string(),
            account_id: account_id.to_string(),
            device_id: device_id.to_string(),
            revision,
            base_revision,
            updated_at: None,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum CrossDeviceDraftMergeOutcome {
    Blocked { message: String },
    Unchanged,
    UseLocal { local_revision: i64, server_revision: i64 },
    UseServer { server_revision: i64 },
    ConflictPreserved {
        local: CrossDeviceDraftVersion,
        server: CrossDeviceDraftVersion,
        message: String,
    },
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CrossDeviceDraftMergeResult {
    pub outcome: CrossDeviceDraftMergeOutcome,
    pub kept_draft: Option<CrossDeviceDraftVersion>,
    pub notices: Vec<CrossDeviceNotice>,
}

// MARK: - Pure reconciler

pub struct CrossDeviceReconciler;

impl CrossDeviceReconciler {
    // MARK: Account isolation and local keys

    pub fn local_key(
        account_id: &str,
        device_id: &str,
        data_type: CrossDeviceLocalDataType,
        item_id: &str,
    ) -> CrossDeviceLocalKey {
        CrossDeviceLocalKey::new(account_id.trim(), device_id.trim(), data_type, item_id.trim())
    }

    // MARK: Authoritative merge

    /// Merge local state with one authoritative server snapshot. Only server results count.
    pub fn merge(
        state: &CrossDeviceState,
        server: &CrossDeviceServerSnapshot,
    ) -> CrossDeviceMergeResult {
        if state.account_id.is_empty()
            || server.account_id.is_empty()
            || state.account_id != server.account_id
        {
            return CrossDeviceMergeResult {
                state: state.clone(),
                resolutions: Vec::new(),
                applied_op_ids: Vec::new(),
                peer_handled_op_ids: Vec::new(),
                retained_op_ids: state.pending_local_ops.iter().map(|op| op.id.clone()).collect(),
                peer_handled_entities: Vec::new(),
                notices: vec![CrossDeviceNotice::new(CrossDeviceNoticeKind::AccountMismatch)],
                account_mismatch: true,
                requires_authoritative_refresh: false,
            };
        }

        let approvals_by_id: HashMap<&str, &PendingApproval> = server
            .pending_approvals
            .iter()
            .rev()
            .map(|approval| (approval.approval_id.as_str(), approval))
            .collect();
        let questions_by_id: HashMap<&str, &PendingQuestion> = server
            .pending_questions
            .iter()
            .rev()
            .map(|question| (question.question_id.as_str(), question))
            .collect();

        let mut kept_ops: Vec<CrossDevicePendingOp> = Vec::new();
        let mut resolutions: Vec<CrossDeviceOpResolution> = Vec::new();
        let mut applied_op_ids: Vec<String> = Vec::new();
        let mut peer_handled_op_ids: Vec<String> = Vec::new();
        let mut peer_handled_entities: Vec<CrossDeviceEntityRef> = Vec::new();
        let mut notice_kinds: Vec<CrossDeviceNoticeKind> = Vec::new();

        for op in &state.pending_local_ops {
            let outcome = match server.op_results.get(&op.id) {
                Some(result) => result.outcome.clone(),
                None => Self::inferred_outcome(op, server, &approvals_by_id, &questions_by_id),
            };
            resolutions.push(CrossDeviceOpResolution::new(
                &op.id,
                op.entity.clone(),
                op.action,
                outcome.clone(),
            ));
            if outcome.removes_pending_op() {
                if outcome.is_applied_by_server() {
                    applied_op_ids.push(op.id.clone());
                }
                match &outcome {
                    CrossDeviceOpOutcome::PeerHandled => {
                        peer_handled_op_ids.push(op.id.clone());
                        peer_handled_entities.push(op.entity.clone());
                        push_notice_kind(&mut notice_kinds, CrossDeviceNoticeKind::PeerHandled);
                    }
                    CrossDeviceOpOutcome::Expired => {
                        push_notice_kind(&mut notice_kinds, CrossDeviceNoticeKind::Expired);
                    }
                    CrossDeviceOpOutcome::AcceptedAfterTimeout { .. } => {
                        push_notice_kind(
                            &mut notice_kinds,
                            CrossDeviceNoticeKind::QuestionTimeoutReceipt,
                        );
                    }
                    CrossDeviceOpOutcome::NotApplied { .. } | CrossDeviceOpOutcome::Rejected { .. } => {
                        push_notice_kind(&mut notice_kinds, CrossDeviceNoticeKind::NotApplied);
                    }
                    _ => {}
                }
            } else {
                kept_ops.push(op.clone());
                match &outcome {
                    CrossDeviceOpOutcome::Conflict { .. } => {
                        push_notice_kind(&mut notice_kinds, CrossDeviceNoticeKind::VersionConflict);
                    }
                    _ => push_notice_kind(&mut notice_kinds, CrossDeviceNoticeKind::PendingLocalOps),
                }
            }
        }

        if !kept_ops.is_empty()
            && !notice_kinds.contains(&CrossDeviceNoticeKind::PendingLocalOps)
            && !notice_kinds.contains(&CrossDeviceNoticeKind::VersionConflict)
        {
            push_notice_kind(&mut notice_kinds, CrossDeviceNoticeKind::PendingLocalOps);
        }

        let mut next_state = state.clone();
        next_state.pending_local_ops = kept_ops.clone();
        next_state.confirmed_server_version = server.server_version;
        next_state.last_synced_at = Some(server.fetched_at);

        CrossDeviceMergeResult {
            state: next_state,
            resolutions,
            applied_op_ids,
            peer_handled_op_ids,
            retained_op_ids: kept_ops.iter().map(|op| op.id.clone()).collect(),
            peer_handled_entities,
            notices: notice_kinds.into_iter().map(CrossDeviceNotice::new).collect(),
            account_mismatch: false,
            requires_authoritative_refresh: !kept_ops.is_empty(),
        }
    }

    /// Refresh pending items: entries handled by another device are removed and marked `peerHandled`.
    pub fn refresh_pending(
        state: &CrossDeviceState,
        local_approvals: &[PendingApproval],
        local_questions: &[PendingQuestion],
        server: &CrossDeviceServerSnapshot,
    ) -> CrossDevicePendingRefresh {
        if state.account_id.is_empty()
            || server.account_id.is_empty()
            || state.account_id != server.account_id
        {
            return CrossDevicePendingRefresh {
                active_approvals: Vec::new(),
                active_questions: Vec::new(),
                peer_handled_approvals: Vec::new(),
                peer_handled_questions: Vec::new(),
                expired_approval_ids: Vec::new(),
                expired_question_ids: Vec::new(),
                notices: vec![CrossDeviceNotice::new(CrossDeviceNoticeKind::AccountMismatch)],
                account_mismatch: true,
            };
        }

        let server_approval_ids: HashSet<&str> = server
            .pending_approvals
            .iter()
            .map(|approval| approval.approval_id.as_str())
            .collect();
        let server_question_by_id: HashMap<&str, &PendingQuestion> = server
            .pending_questions
            .iter()
            .rev()
            .map(|question| (question.question_id.as_str(), question))
            .collect();

        let mut peer_approvals: Vec<PendingApproval> = Vec::new();
        let mut expired_approval_ids: Vec<String> = Vec::new();
        for approval in local_approvals {
            if server_approval_ids.contains(approval.approval_id.as_str()) {
                continue;
            }
            if server.handled_approval_ids.contains(&approval.approval_id) {
                peer_approvals.push(approval.clone());
            } else {
                expired_approval_ids.push(approval.approval_id.clone());
            }
        }

        let trimmed_submitted = |question: &PendingQuestion| -> String {
            question
                .submitted
                .as_deref()
                .map(|value| value.trim().to_string())
                .unwrap_or_default()
        };

        let mut active_questions: Vec<PendingQuestion> = Vec::new();
        let mut peer_questions: Vec<PendingQuestion> = Vec::new();
        let mut expired_question_ids: Vec<String> = Vec::new();
        for question in &server.pending_questions {
            if trimmed_submitted(question).is_empty() {
                active_questions.push(question.clone());
            } else {
                peer_questions.push(question.clone());
            }
        }
        for question in local_questions {
            let submitted = server_question_by_id
                .get(question.question_id.as_str())
                .map(|server_question| trimmed_submitted(server_question))
                .unwrap_or_default();
            let already_listed = peer_questions
                .iter()
                .any(|candidate| candidate.question_id == question.question_id);
            if !submitted.is_empty() {
                if !already_listed {
                    peer_questions.push(question.clone());
                }
                continue;
            }
            if server_question_by_id.contains_key(question.question_id.as_str()) {
                continue;
            }
            if server.handled_question_ids.contains(&question.question_id) {
                if !already_listed {
                    peer_questions.push(question.clone());
                }
            } else {
                expired_question_ids.push(question.question_id.clone());
            }
        }

        let mut notices: Vec<CrossDeviceNotice> = Vec::new();
        if !peer_approvals.is_empty() || !peer_questions.is_empty() {
            notices.push(CrossDeviceNotice::new(CrossDeviceNoticeKind::PeerHandled));
        }
        if !expired_approval_ids.is_empty() || !expired_question_ids.is_empty() {
            notices.push(CrossDeviceNotice::new(CrossDeviceNoticeKind::Expired));
        }
        CrossDevicePendingRefresh {
            active_approvals: server.pending_approvals.clone(),
            active_questions,
            peer_handled_approvals: peer_approvals,
            peer_handled_questions: peer_questions,
            expired_approval_ids,
            expired_question_ids,
            notices,
            account_mismatch: false,
        }
    }

    // MARK: Receipt interpretation

    /// Question receipt: an after-timeout submission only explains the receipt; it never
    /// promises to change the answer being generated.
    pub fn resolve_question_answer(
        op: &CrossDevicePendingOp,
        receipt: &QuestionAnswerReceipt,
        question: Option<&PendingQuestion>,
    ) -> CrossDeviceOpResolution {
        let outcome = if receipt.success {
            CrossDeviceOpOutcome::Confirmed
        } else if receipt.accepted == Some(true) {
            let note = receipt
                .note
                .as_deref()
                .map(|value| value.trim().to_string())
                .unwrap_or_default();
            CrossDeviceOpOutcome::AcceptedAfterTimeout { note }
        } else if let Some(error) = receipt
            .error
            .as_deref()
            .map(str::trim)
            .filter(|error| !error.is_empty())
        {
            CrossDeviceOpOutcome::Rejected {
                message: error.to_string(),
            }
        } else if question
            .and_then(|item| item.submitted.as_deref())
            .map(|value| !value.trim().is_empty())
            .unwrap_or(false)
        {
            CrossDeviceOpOutcome::PeerHandled
        } else {
            CrossDeviceOpOutcome::Unknown {
                message: "回答是否送达未知，请重新同步确认，不自动重发原问题。".to_string(),
            }
        };
        CrossDeviceOpResolution::new(&op.id, op.entity.clone(), op.action, outcome)
    }

    /// Cancel receipt: only an explicit server cancellation counts; not-applied or a finished
    /// task must never masquerade as success.
    pub fn resolve_cancel(
        op: &CrossDevicePendingOp,
        receipt: &TaskCancelReceipt,
        task: Option<&TaskItem>,
    ) -> CrossDeviceOpResolution {
        let receipt_state = TaskItemState::parse(Some(&receipt.task_state));
        let task_state = task.map(|item| item.state).unwrap_or(TaskItemState::Unknown);
        let terminal_state = if receipt_state.is_terminal() {
            Some(receipt_state)
        } else if task_state.is_terminal() {
            Some(task_state)
        } else {
            None
        };

        let outcome = if receipt.success {
            if receipt_state == TaskItemState::Cancelled {
                CrossDeviceOpOutcome::Cancelled
            } else if receipt.task_state.trim().is_empty()
                && (terminal_state.is_none() || terminal_state == Some(TaskItemState::Cancelled))
            {
                // Server success with no conflicting terminal state: treat the cancel as confirmed.
                CrossDeviceOpOutcome::Cancelled
            } else if let Some(state) = terminal_state.filter(|state| *state != TaskItemState::Cancelled) {
                CrossDeviceOpOutcome::NotApplied {
                    message: format!("服务端任务状态为 {}，取消未生效。", state.as_str()),
                }
            } else {
                CrossDeviceOpOutcome::Unknown {
                    message: "取消回执缺少已取消状态，待服务端补查。".to_string(),
                }
            }
        } else {
            let message = receipt.message.trim();
            if let Some(state) = terminal_state.filter(|state| *state != TaskItemState::Cancelled) {
                let detail = if message.is_empty() {
                    format!("服务端任务状态为 {}。", state.as_str())
                } else {
                    format!("{message}（服务端任务状态为 {}）", state.as_str())
                };
                CrossDeviceOpOutcome::NotApplied { message: detail }
            } else {
                CrossDeviceOpOutcome::NotApplied {
                    message: if message.is_empty() {
                        "服务端未确认取消。".to_string()
                    } else {
                        message.to_string()
                    },
                }
            }
        };
        CrossDeviceOpResolution::new(&op.id, op.entity.clone(), op.action, outcome)
    }

    // MARK: Offline recovery / foreground recheck / push copy

    /// Offline recovery: refetch authoritative state first, then align pending ops;
    /// `lastEventID` resumes the connection only and never resends the original question.
    pub fn recovery_plan(
        state: &CrossDeviceState,
        connection_last_event_id: Option<i64>,
    ) -> CrossDeviceRecoveryPlan {
        let pending_ids: Vec<String> = state
            .pending_local_ops
            .iter()
            .map(|op| op.id.clone())
            .collect();
        let mut steps = vec![CrossDeviceRecoveryStep::RefetchAuthoritativeState {
            account_id: state.account_id.clone(),
        }];
        if !pending_ids.is_empty() {
            steps.push(CrossDeviceRecoveryStep::AlignPendingOps {
                op_ids: pending_ids.clone(),
            });
        }
        if let Some(cursor) = connection_last_event_id.filter(|cursor| *cursor > 0) {
            steps.push(CrossDeviceRecoveryStep::ResumeConnection {
                last_event_id: cursor,
            });
        }
        CrossDeviceRecoveryPlan {
            steps,
            pending_op_ids: pending_ids,
            connection_last_event_id,
            authoritative_refresh_first: true,
            should_resend_original_question: false,
            notices: vec![CrossDeviceNotice::new(
                CrossDeviceNoticeKind::OfflinePendingRecheck,
            )],
        }
    }

    /// After suspension, returning to the foreground always rechecks; unavailable push states
    /// explicitly that real-time reminders are not guaranteed.
    pub fn foreground_recheck(
        state: &CrossDeviceState,
        push: CrossDevicePushAvailability,
    ) -> CrossDeviceForegroundCheck {
        let mut notices = vec![CrossDeviceNotice::new(CrossDeviceNoticeKind::ForegroundRecheck)];
        if push == CrossDevicePushAvailability::Unavailable {
            notices.push(CrossDeviceNotice::new(CrossDeviceNoticeKind::PushUnavailable));
        }
        if !state.pending_local_ops.is_empty() {
            notices.push(CrossDeviceNotice::new(CrossDeviceNoticeKind::PendingLocalOps));
        }
        let reason = if state.pending_local_ops.is_empty() {
            "回到前台补查：进程挂起期间可能错过状态变化，先重新拉取服务端权威状态。".to_string()
        } else {
            format!(
                "回到前台补查：先重新拉取服务端权威状态，再对齐 {} 项未决操作。",
                state.pending_local_ops.len()
            )
        };
        CrossDeviceForegroundCheck {
            should_recheck: true,
            reason,
            notices,
        }
    }

    pub fn push_notice(availability: CrossDevicePushAvailability) -> Option<&'static str> {
        match availability {
            CrossDevicePushAvailability::Available => None,
            CrossDevicePushAvailability::Unavailable => {
                Some(CrossDeviceNoticeKind::PushUnavailable.default_message())
            }
        }
    }

    // MARK: Draft merge (disabled by default)

    /// Draft bodies never sync by default; when explicitly enabled, concurrent edits on both
    /// sides keep the local draft and never auto-overwrite.
    pub fn merge_draft(
        local: Option<&CrossDeviceDraftVersion>,
        server: Option<&CrossDeviceDraftVersion>,
        policy: &CrossDeviceSyncPolicy,
    ) -> CrossDeviceDraftMergeResult {
        if !policy.allows(CrossDeviceDataClass::DraftBody) {
            return CrossDeviceDraftMergeResult {
                outcome: CrossDeviceDraftMergeOutcome::Blocked {
                    message: "草稿正文默认仅保存在本机，不参与跨设备同步。".to_string(),
                },
                kept_draft: local.cloned(),
                notices: vec![CrossDeviceNotice::new(CrossDeviceNoticeKind::DraftLocalOnly)],
            };
        }

        match (local, server) {
            (None, None) => CrossDeviceDraftMergeResult {
                outcome: CrossDeviceDraftMergeOutcome::Unchanged,
                kept_draft: None,
                notices: Vec::new(),
            },
            (Some(local), None) => CrossDeviceDraftMergeResult {
                outcome: CrossDeviceDraftMergeOutcome::UseLocal {
                    local_revision: local.revision,
                    server_revision: 0,
                },
                kept_draft: Some(local.clone()),
                notices: Vec::new(),
            },
            (None, Some(server)) => CrossDeviceDraftMergeResult {
                outcome: CrossDeviceDraftMergeOutcome::UseServer {
                    server_revision: server.revision,
                },
                kept_draft: Some(server.clone()),
                notices: Vec::new(),
            },
            (Some(local), Some(server)) => {
                if local.draft_id != server.draft_id || local.account_id != server.account_id {
                    let same_account = local.account_id == server.account_id;
                    let (kind, message) = if same_account {
                        (
                            CrossDeviceNoticeKind::DraftConflict,
                            "草稿标识不一致：已保留本机草稿，未合并。",
                        )
                    } else {
                        (
                            CrossDeviceNoticeKind::AccountMismatch,
                            "账号不一致：草稿保持本机隔离，未合并。",
                        )
                    };
                    return CrossDeviceDraftMergeResult {
                        outcome: CrossDeviceDraftMergeOutcome::Blocked {
                            message: message.to_string(),
                        },
                        kept_draft: Some(local.clone()),
                        notices: vec![CrossDeviceNotice::new(kind)],
                    };
                }
                if local.revision == server.revision {
                    return CrossDeviceDraftMergeResult {
                        outcome: CrossDeviceDraftMergeOutcome::Unchanged,
                        kept_draft: Some(local.clone()),
                        notices: Vec::new(),
                    };
                }
                if local.revision == local.base_revision && server.revision != local.base_revision {
                    return CrossDeviceDraftMergeResult {
                        outcome: CrossDeviceDraftMergeOutcome::UseServer {
                            server_revision: server.revision,
                        },
                        kept_draft: Some(server.clone()),
                        notices: Vec::new(),
                    };
                }
                if server.revision == local.base_revision && local.revision != local.base_revision {
                    return CrossDeviceDraftMergeResult {
                        outcome: CrossDeviceDraftMergeOutcome::UseLocal {
                            local_revision: local.revision,
                            server_revision: server.revision,
                        },
                        kept_draft: Some(local.clone()),
                        notices: Vec::new(),
                    };
                }
                CrossDeviceDraftMergeResult {
                    outcome: CrossDeviceDraftMergeOutcome::ConflictPreserved {
                        local: local.clone(),
                        server: server.clone(),
                        message: "草稿版本冲突：已保留本机草稿与服务端版本，未自动覆盖。".to_string(),
                    },
                    kept_draft: Some(local.clone()),
                    notices: vec![CrossDeviceNotice::new(CrossDeviceNoticeKind::DraftConflict)],
                }
            }
        }
    }

    // MARK: Inference when no receipt exists

    fn inferred_outcome(
        op: &CrossDevicePendingOp,
        server: &CrossDeviceServerSnapshot,
        approvals_by_id: &HashMap<&str, &PendingApproval>,
        questions_by_id: &HashMap<&str, &PendingQuestion>,
    ) -> CrossDeviceOpOutcome {
        let entity = &op.entity;
        match entity.kind {
            CrossDeviceEntityKind::Approval => {
                let Some(approval_id) = entity.approval_id.as_deref().filter(|id| !id.is_empty())
                else {
                    return CrossDeviceOpOutcome::Unknown {
                        message: "审批 ID 缺失，无法对齐。".to_string(),
                    };
                };
                if approvals_by_id.contains_key(approval_id) {
                    return CrossDeviceOpOutcome::Unknown {
                        message: "服务端仍显示待处理，等待确认。".to_string(),
                    };
                }
                if server.handled_approval_ids.contains(approval_id) {
                    return CrossDeviceOpOutcome::PeerHandled;
                }
                CrossDeviceOpOutcome::Expired
            }
            CrossDeviceEntityKind::Question => {
                let Some(question_id) = entity.question_id.as_deref().filter(|id| !id.is_empty())
                else {
                    return CrossDeviceOpOutcome::Unknown {
                        message: "提问 ID 缺失，无法对齐。".to_string(),
                    };
                };
                if let Some(question) = questions_by_id.get(question_id) {
                    let submitted = question
                        .submitted
                        .as_deref()
                        .map(|value| value.trim().is_empty())
                        .unwrap_or(true);
                    if !submitted {
                        return CrossDeviceOpOutcome::PeerHandled;
                    }
                    return CrossDeviceOpOutcome::Unknown {
                        message: "服务端仍显示待回答，等待确认。".to_string(),
                    };
                }
                if server.handled_question_ids.contains(question_id) {
                    return CrossDeviceOpOutcome::PeerHandled;
                }
                CrossDeviceOpOutcome::Expired
            }
            CrossDeviceEntityKind::Task => {
                let task = server.tasks.iter().find(|item| {
                    entity
                        .session_id
                        .as_deref()
                        .map(|sid| item.session_id == sid)
                        .unwrap_or(false)
                        || entity
                            .task_id
                            .as_deref()
                            .map(|tid| item.task_id.as_deref() == Some(tid))
                            .unwrap_or(false)
                });
                let Some(task) = task else {
                    return CrossDeviceOpOutcome::Expired;
                };
                match op.action {
                    CrossDeviceAction::CancelTask => match task.state {
                        TaskItemState::Cancelled => CrossDeviceOpOutcome::PeerHandled,
                        TaskItemState::Succeeded | TaskItemState::Failed => {
                            CrossDeviceOpOutcome::NotApplied {
                                message: format!(
                                    "服务端任务状态为 {}，取消未生效。",
                                    task.state.as_str()
                                ),
                            }
                        }
                        TaskItemState::Queued | TaskItemState::Running | TaskItemState::Unknown => {
                            CrossDeviceOpOutcome::Unknown {
                                message: "服务端任务仍在进行，等待取消确认。".to_string(),
                            }
                        }
                    },
                    _ => CrossDeviceOpOutcome::Unknown {
                        message: "等待服务端确认任务操作。".to_string(),
                    },
                }
            }
            CrossDeviceEntityKind::Review => {
                let Some(review_id) = entity.review_id.as_deref().filter(|id| !id.is_empty()) else {
                    return CrossDeviceOpOutcome::Unknown {
                        message: "评审 ID 缺失，无法对齐。".to_string(),
                    };
                };
                if server.review_ids.iter().any(|id| id == review_id) {
                    CrossDeviceOpOutcome::Unknown {
                        message: "评审仍存在，等待服务端确认采纳结果。".to_string(),
                    }
                } else {
                    CrossDeviceOpOutcome::Expired
                }
            }
            CrossDeviceEntityKind::SynthesisJob => {
                let Some(job_id) = entity.synthesis_job_id.as_deref().filter(|id| !id.is_empty())
                else {
                    return CrossDeviceOpOutcome::Unknown {
                        message: "综合任务 ID 缺失，无法对齐。".to_string(),
                    };
                };
                if server.synthesis_job_ids.iter().any(|id| id == job_id) {
                    CrossDeviceOpOutcome::Unknown {
                        message: "综合任务仍存在，等待服务端确认状态。".to_string(),
                    }
                } else {
                    CrossDeviceOpOutcome::Expired
                }
            }
            CrossDeviceEntityKind::Synthesis => {
                let Some(synthesis_id) = entity.synthesis_id.as_deref().filter(|id| !id.is_empty())
                else {
                    return CrossDeviceOpOutcome::Unknown {
                        message: "综合结论 ID 缺失，无法对齐。".to_string(),
                    };
                };
                if server.synthesis_ids.iter().any(|id| id == synthesis_id) {
                    CrossDeviceOpOutcome::Unknown {
                        message: "综合结论已存在，等待服务端确认。".to_string(),
                    }
                } else {
                    CrossDeviceOpOutcome::Expired
                }
            }
            CrossDeviceEntityKind::Session => {
                let Some(session_id) = entity.session_id.as_deref().filter(|id| !id.is_empty()) else {
                    return CrossDeviceOpOutcome::Unknown {
                        message: "会话 ID 缺失，无法对齐。".to_string(),
                    };
                };
                if server
                    .sessions
                    .iter()
                    .any(|session| session.session_id == session_id)
                {
                    CrossDeviceOpOutcome::Unknown {
                        message: "会话仍存在，等待服务端确认。".to_string(),
                    }
                } else {
                    CrossDeviceOpOutcome::Expired
                }
            }
        }
    }
}

fn push_notice_kind(kinds: &mut Vec<CrossDeviceNoticeKind>, kind: CrossDeviceNoticeKind) {
    if !kinds.contains(&kind) {
        kinds.push(kind);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::task_monitor::TaskVerification;

    const ACCOUNT: &str = "acc-lawyer-1";
    const DEVICE_A: &str = "device-a";
    const DEVICE_B: &str = "device-b";
    const EARLY: i64 = 1_800_000_000;
    const LATER: i64 = 1_800_000_030;

    fn make_approval(id: &str, session_id: Option<&str>) -> PendingApproval {
        PendingApproval {
            approval_id: id.to_string(),
            session_id: session_id.map(str::to_string),
            tool_name: "mcp__fachuan__write".to_string(),
            ..PendingApproval::default()
        }
    }

    fn make_question(id: &str, session_id: &str, submitted: Option<&str>) -> PendingQuestion {
        PendingQuestion {
            question_id: id.to_string(),
            session_id: session_id.to_string(),
            submitted: submitted.map(str::to_string),
            ..PendingQuestion::default()
        }
    }

    fn make_task(session_id: &str, task_id: &str, state: TaskItemState) -> TaskItem {
        TaskItem {
            session_id: session_id.to_string(),
            task_id: Some(task_id.to_string()),
            title: String::new(),
            state,
            task_error: None,
            task_finished_at: None,
            updated_at: None,
            scope: None,
            verification: TaskVerification::VerifiedTask,
        }
    }

    #[test]
    fn peer_handled_refresh_removes_approval_and_marks_peer_handled() {
        let approval = make_approval("appr-1", Some("sess-1"));
        let mut state = CrossDeviceState::new(DEVICE_B, ACCOUNT);
        state.last_synced_at = Some(EARLY);
        state.confirmed_server_version = 1;
        let mut server = CrossDeviceServerSnapshot::new(ACCOUNT, 2, LATER);
        server.handled_approval_ids.insert("appr-1".to_string());

        let refresh = CrossDeviceReconciler::refresh_pending(&state, &[approval.clone()], &[], &server);
        assert_eq!(
            refresh.peer_handled_approvals.iter().map(|a| a.approval_id.clone()).collect::<Vec<_>>(),
            vec!["appr-1"]
        );
        assert!(refresh.active_approvals.is_empty());
        assert!(refresh.expired_approval_ids.is_empty());
        assert_eq!(refresh.notices[0].kind, CrossDeviceNoticeKind::PeerHandled);
        assert!(refresh.notices[0].message.contains("已由其他端处理"));

        let op = CrossDevicePendingOp::new(
            "op-approve",
            CrossDeviceEntityRef::approval(&approval),
            CrossDeviceAction::Approve,
            1,
        );
        state.pending_local_ops = vec![op];
        let merged = CrossDeviceReconciler::merge(&state, &server);
        assert_eq!(merged.resolutions[0].outcome, CrossDeviceOpOutcome::PeerHandled);
        assert!(merged.state.pending_local_ops.is_empty());
        assert_eq!(
            merged.peer_handled_entities,
            vec![CrossDeviceEntityRef::approval(&approval)]
        );
        assert!(merged.applied_op_ids.is_empty());
        assert_eq!(merged.state.confirmed_server_version, 2);
        assert_eq!(merged.notices[0].kind, CrossDeviceNoticeKind::PeerHandled);
    }

    #[test]
    fn concurrent_operations_on_two_devices_apply_only_once_and_unmatched_expire() {
        let approval_ref = CrossDeviceEntityRef::approval_ids(Some("sess-1"), "appr-7");
        let op_a = CrossDevicePendingOp::new("op-a", approval_ref.clone(), CrossDeviceAction::Approve, 5);
        let op_b = CrossDevicePendingOp::new("op-b", approval_ref, CrossDeviceAction::Reject, 5);
        let state_a = CrossDeviceState {
            pending_local_ops: vec![op_a.clone()],
            confirmed_server_version: 5,
            ..CrossDeviceState::new(DEVICE_A, ACCOUNT)
        };
        let state_b = CrossDeviceState {
            pending_local_ops: vec![op_b.clone()],
            confirmed_server_version: 5,
            ..CrossDeviceState::new(DEVICE_B, ACCOUNT)
        };
        let mut server = CrossDeviceServerSnapshot::new(ACCOUNT, 6, LATER);
        server.handled_approval_ids.insert("appr-7".to_string());
        server.op_results.insert(
            op_a.id.clone(),
            CrossDeviceServerOpResult::new(&op_a.id, CrossDeviceOpOutcome::Confirmed, 6),
        );
        server.op_results.insert(
            op_b.id.clone(),
            CrossDeviceServerOpResult::new(&op_b.id, CrossDeviceOpOutcome::PeerHandled, 6),
        );

        let merged_a = CrossDeviceReconciler::merge(&state_a, &server);
        let merged_b = CrossDeviceReconciler::merge(&state_b, &server);
        assert_eq!(merged_a.applied_op_ids, vec!["op-a"]);
        assert!(merged_b.applied_op_ids.is_empty());
        assert_eq!(merged_b.peer_handled_op_ids, vec!["op-b"]);
        assert_eq!(merged_a.resolutions[0].outcome, CrossDeviceOpOutcome::Confirmed);
        assert_eq!(merged_b.resolutions[0].outcome, CrossDeviceOpOutcome::PeerHandled);
        assert!(merged_b.resolutions[0].display_message().contains("已由其他端处理"));

        let expired_state = CrossDeviceState {
            pending_local_ops: vec![op_b],
            confirmed_server_version: 5,
            ..CrossDeviceState::new("device-c", ACCOUNT)
        };
        let expired_server = CrossDeviceServerSnapshot::new(ACCOUNT, 6, LATER);
        let expired = CrossDeviceReconciler::merge(&expired_state, &expired_server);
        assert_eq!(expired.resolutions[0].outcome, CrossDeviceOpOutcome::Expired);
        assert!(expired.resolutions[0].display_message().contains("已失效"));
        assert!(expired.applied_op_ids.is_empty());
    }

    #[test]
    fn offline_recovery_refetches_authoritative_state_without_resending_question() {
        let question = make_question("q-9", "sess-9", None);
        let op = CrossDevicePendingOp::new(
            "op-answer",
            CrossDeviceEntityRef::question(&question),
            CrossDeviceAction::AnswerQuestion,
            3,
        );
        let mut state = CrossDeviceState::new(DEVICE_A, ACCOUNT);
        state.last_synced_at = Some(EARLY);
        state.pending_local_ops = vec![op];
        state.confirmed_server_version = 3;

        let plan = CrossDeviceReconciler::recovery_plan(&state, Some(42));
        assert!(plan.authoritative_refresh_first);
        assert_eq!(
            plan.steps[0],
            CrossDeviceRecoveryStep::RefetchAuthoritativeState {
                account_id: ACCOUNT.to_string()
            }
        );
        assert!(plan.steps.contains(&CrossDeviceRecoveryStep::AlignPendingOps {
            op_ids: vec!["op-answer".to_string()]
        }));
        assert_eq!(plan.connection_last_event_id, Some(42));
        assert!(plan
            .steps
            .contains(&CrossDeviceRecoveryStep::ResumeConnection { last_event_id: 42 }));
        assert!(!plan.should_resend_original_question);
        assert_eq!(plan.notices[0].kind, CrossDeviceNoticeKind::OfflinePendingRecheck);

        let mut server = CrossDeviceServerSnapshot::new(ACCOUNT, 4, LATER);
        server.pending_questions = vec![question];
        server.connection_last_event_id = Some(42);
        let merged = CrossDeviceReconciler::merge(&state, &server);
        assert_eq!(merged.state.pending_local_ops.len(), 1);
        assert_eq!(
            merged.resolutions[0].outcome,
            CrossDeviceOpOutcome::Unknown {
                message: "服务端仍显示待回答，等待确认。".to_string()
            }
        );
        assert!(merged.applied_op_ids.is_empty());
        assert!(merged.requires_authoritative_refresh);
    }

    #[test]
    fn last_event_id_is_connection_cursor_not_cross_device_protocol() {
        let approval = make_approval("appr-cursor", Some("sess-1"));
        let op = CrossDevicePendingOp::new(
            "op-cursor",
            CrossDeviceEntityRef::approval(&approval),
            CrossDeviceAction::Approve,
            7,
        );
        let mut state = CrossDeviceState::new(DEVICE_A, ACCOUNT);
        state.pending_local_ops = vec![op];
        state.confirmed_server_version = 7;

        let mut snapshot10 = CrossDeviceServerSnapshot::new(ACCOUNT, 8, LATER);
        snapshot10.pending_approvals = vec![approval.clone()];
        snapshot10.connection_last_event_id = Some(10);
        let mut snapshot99 = CrossDeviceServerSnapshot::new(ACCOUNT, 8, LATER);
        snapshot99.pending_approvals = vec![approval];
        snapshot99.connection_last_event_id = Some(99);

        let merged10 = CrossDeviceReconciler::merge(&state, &snapshot10);
        let merged99 = CrossDeviceReconciler::merge(&state, &snapshot99);
        assert_eq!(merged10.state.confirmed_server_version, 8);
        assert_ne!(merged99.state.confirmed_server_version, 99);
        assert_eq!(merged10, merged99);
        assert_eq!(merged10.state.pending_local_ops.len(), 1);

        let plan = CrossDeviceReconciler::recovery_plan(&state, Some(99));
        assert_eq!(plan.pending_op_ids, vec!["op-cursor"]);
        assert_eq!(plan.connection_last_event_id, Some(99));
    }

    #[test]
    fn accounts_are_strictly_isolated_for_local_keys_and_merge() {
        let approval = make_approval("appr-account", Some("sess-1"));
        let op = CrossDevicePendingOp::new(
            "op-account",
            CrossDeviceEntityRef::approval(&approval),
            CrossDeviceAction::Approve,
            2,
        );
        let state_a = CrossDeviceState {
            pending_local_ops: vec![op.clone()],
            confirmed_server_version: 2,
            ..CrossDeviceState::new(DEVICE_A, "acc-A")
        };
        let mut server_b = CrossDeviceServerSnapshot::new("acc-B", 9, LATER);
        server_b.pending_approvals = vec![approval.clone()];
        server_b.op_results.insert(
            op.id.clone(),
            CrossDeviceServerOpResult::new(&op.id, CrossDeviceOpOutcome::Confirmed, 9),
        );

        let merged = CrossDeviceReconciler::merge(&state_a, &server_b);
        assert!(merged.account_mismatch);
        assert_eq!(merged.state, state_a);
        assert!(merged.resolutions.is_empty());
        assert!(merged.applied_op_ids.is_empty());
        assert_eq!(merged.notices[0].kind, CrossDeviceNoticeKind::AccountMismatch);

        for data_type in CrossDeviceLocalDataType::ALL {
            let key_a = CrossDeviceReconciler::local_key("acc-A", DEVICE_A, data_type, "sess-1");
            let key_b = CrossDeviceReconciler::local_key("acc-B", DEVICE_A, data_type, "sess-1");
            assert_ne!(key_a, key_b);
            assert_ne!(key_a.storage_key(), key_b.storage_key());
            assert!(!key_a.belongs_to("acc-B", DEVICE_A));
            assert!(key_a.belongs_to("acc-A", DEVICE_A));
        }
        let refresh = CrossDeviceReconciler::refresh_pending(&state_a, &[approval], &[], &server_b);
        assert!(refresh.account_mismatch);
        assert!(refresh.active_approvals.is_empty());
        assert!(refresh.peer_handled_approvals.is_empty());
    }

    #[test]
    fn default_policy_never_syncs_local_only_data_and_draft_merge_needs_complete_policy() {
        let policy = CrossDeviceSyncPolicy::new_default();
        assert!(policy.blocks_all_local_only_data());
        for data_class in [
            CrossDeviceDataClass::DraftBody,
            CrossDeviceDataClass::LocalSelections,
            CrossDeviceDataClass::OriginalAttachments,
            CrossDeviceDataClass::PersonalVerificationRecords,
            CrossDeviceDataClass::LocalCache,
        ] {
            assert!(!policy.allows(data_class));
        }
        for data_class in [
            CrossDeviceDataClass::Sessions,
            CrossDeviceDataClass::Tasks,
            CrossDeviceDataClass::Approvals,
            CrossDeviceDataClass::Questions,
            CrossDeviceDataClass::Reviews,
            CrossDeviceDataClass::Synthesis,
        ] {
            assert!(policy.allows(data_class));
        }
        assert_eq!(policy.server_confirmed_data_classes().len(), 6);

        let incomplete = CrossDeviceDraftContinuationPolicy {
            explicitly_enabled: true,
            explicit_permission: true,
            encrypted: true,
            version_conflict: CrossDeviceDraftConflictPolicy::Overwrite,
            delete_propagation: true,
            retention_days: Some(30),
        };
        assert!(!incomplete.is_complete());
        let missing_retention = CrossDeviceDraftContinuationPolicy {
            retention_days: None,
            ..incomplete.clone()
        };
        assert!(!missing_retention.is_complete());
        let complete = CrossDeviceDraftContinuationPolicy {
            version_conflict: CrossDeviceDraftConflictPolicy::PreserveBoth,
            retention_days: Some(7),
            ..incomplete.clone()
        };
        assert!(complete.is_complete());
        let enabled = CrossDeviceSyncPolicy {
            draft_continuation: Some(complete),
        };
        assert!(enabled.allows(CrossDeviceDataClass::DraftBody));

        let local = CrossDeviceDraftVersion::new("draft-1", ACCOUNT, DEVICE_A, 2, 1);
        let server = CrossDeviceDraftVersion::new("draft-1", ACCOUNT, DEVICE_B, 3, 1);
        let blocked = CrossDeviceReconciler::merge_draft(Some(&local), Some(&server), &policy);
        assert!(matches!(blocked.outcome, CrossDeviceDraftMergeOutcome::Blocked { .. }));
        assert_eq!(blocked.kept_draft, Some(local.clone()));
        assert_eq!(blocked.notices[0].kind, CrossDeviceNoticeKind::DraftLocalOnly);

        let conflicted = CrossDeviceReconciler::merge_draft(Some(&local), Some(&server), &enabled);
        assert!(matches!(
            conflicted.outcome,
            CrossDeviceDraftMergeOutcome::ConflictPreserved { .. }
        ));
        assert_eq!(conflicted.kept_draft, Some(local));
        assert_eq!(conflicted.notices[0].kind, CrossDeviceNoticeKind::DraftConflict);
    }

    #[test]
    fn real_server_ids_map_to_canonical_keys_and_task_cancel_merges() {
        let task = make_task("sess-42", "task-77", TaskItemState::Running);
        let approval = make_approval("appr-88", Some("sess-42"));
        let question = make_question("q-99", "sess-42", None);

        let task_ref = CrossDeviceEntityRef::task(&task);
        assert_eq!(task_ref.kind, CrossDeviceEntityKind::Task);
        assert_eq!(task_ref.session_id.as_deref(), Some("sess-42"));
        assert_eq!(task_ref.task_id.as_deref(), Some("task-77"));
        assert_eq!(task_ref.canonical_key(), "task|sess-42|task-77");
        assert_eq!(CrossDeviceEntityRef::approval(&approval).canonical_key(), "approval|sess-42|appr-88");
        assert_eq!(CrossDeviceEntityRef::question(&question).canonical_key(), "question|sess-42|q-99");
        assert_eq!(CrossDeviceEntityRef::session("sess-42").canonical_key(), "session|sess-42");
        assert_eq!(CrossDeviceEntityRef::review("rev-55", "sess-42").canonical_key(), "review|sess-42|rev-55");
        assert_eq!(
            CrossDeviceEntityRef::synthesis_job("job-66", "sess-42").canonical_key(),
            "synthesis_job|sess-42|job-66"
        );
        assert_eq!(
            CrossDeviceEntityRef::synthesis("syn-44", "sess-42").canonical_key(),
            "synthesis|sess-42|syn-44"
        );

        let task_op = CrossDevicePendingOp::new("op-task", task_ref, CrossDeviceAction::CancelTask, 1);
        assert_eq!(task_op.dedupe_key(), "task|sess-42|task-77|cancelTask");
        let state = CrossDeviceState {
            pending_local_ops: vec![task_op.clone()],
            confirmed_server_version: 1,
            ..CrossDeviceState::new(DEVICE_A, ACCOUNT)
        };
        let mut server = CrossDeviceServerSnapshot::new(ACCOUNT, 2, LATER);
        server.tasks = vec![make_task("sess-42", "task-77", TaskItemState::Cancelled)];
        server.op_results.insert(
            task_op.id.clone(),
            CrossDeviceServerOpResult::new(&task_op.id, CrossDeviceOpOutcome::Cancelled, 2),
        );
        let merged = CrossDeviceReconciler::merge(&state, &server);
        assert_eq!(merged.applied_op_ids, vec!["op-task"]);
        assert!(merged.state.pending_local_ops.is_empty());
        assert_eq!(merged.resolutions[0].entity.canonical_key(), "task|sess-42|task-77");
    }

    #[test]
    fn push_unavailable_copy_and_foreground_recheck_are_explicit() {
        let message = CrossDeviceReconciler::push_notice(CrossDevicePushAvailability::Unavailable);
        assert!(message.unwrap().contains("进程挂起/未运行不保证实时提醒"));
        assert!(CrossDeviceReconciler::push_notice(CrossDevicePushAvailability::Available).is_none());

        let approval = make_approval("appr-foreground", Some("sess-1"));
        let op = CrossDevicePendingOp::new(
            "op-foreground",
            CrossDeviceEntityRef::approval(&approval),
            CrossDeviceAction::Approve,
            4,
        );
        let mut state = CrossDeviceState::new(DEVICE_A, ACCOUNT);
        state.last_synced_at = Some(EARLY);
        state.pending_local_ops = vec![op];
        state.confirmed_server_version = 4;

        let check = CrossDeviceReconciler::foreground_recheck(&state, CrossDevicePushAvailability::Unavailable);
        assert!(check.should_recheck);
        assert!(check.reason.contains("回到前台"));
        assert!(check.reason.contains("补查"));
        assert!(check.notices.iter().any(|n| n.kind == CrossDeviceNoticeKind::ForegroundRecheck));
        assert!(check.notices.iter().any(|n| n.kind == CrossDeviceNoticeKind::PendingLocalOps));
        assert!(check.notices.iter().any(|n| n.kind == CrossDeviceNoticeKind::PushUnavailable));

        let banner = CrossDeviceBannerModel::make(
            &state,
            &check.notices,
            false,
            CrossDevicePushAvailability::Unavailable,
        );
        assert!(banner.shows_recheck_action);
        assert!(banner.offline_pending_text().is_none());
        assert!(banner.status_text.contains("待确认 1 项"));
        assert_eq!(banner.push_unavailable_text(), message);
        assert!(banner.accessibility_label().contains("回到前台"));

        let idle = CrossDeviceState::new(DEVICE_A, ACCOUNT);
        let available = CrossDeviceReconciler::foreground_recheck(&idle, CrossDevicePushAvailability::Available);
        assert!(available.should_recheck);
        assert!(!available.notices.iter().any(|n| n.kind == CrossDeviceNoticeKind::PushUnavailable));
    }

    #[test]
    fn version_conflict_retains_local_pending_operation() {
        let approval = make_approval("appr-conflict", Some("sess-1"));
        let op = CrossDevicePendingOp::new(
            "op-conflict",
            CrossDeviceEntityRef::approval(&approval),
            CrossDeviceAction::Approve,
            1,
        );
        let state = CrossDeviceState {
            pending_local_ops: vec![op.clone()],
            confirmed_server_version: 1,
            ..CrossDeviceState::new(DEVICE_A, ACCOUNT)
        };
        let mut server = CrossDeviceServerSnapshot::new(ACCOUNT, 4, LATER);
        server.pending_approvals = vec![approval];
        server.op_results.insert(
            op.id.clone(),
            CrossDeviceServerOpResult::new(&op.id, CrossDeviceOpOutcome::Conflict { server_version: 4 }, 4),
        );
        let merged = CrossDeviceReconciler::merge(&state, &server);
        assert_eq!(
            merged.resolutions[0].outcome,
            CrossDeviceOpOutcome::Conflict { server_version: 4 }
        );
        assert_eq!(merged.state.pending_local_ops, vec![op]);
        assert_eq!(merged.retained_op_ids, vec!["op-conflict"]);
        assert_eq!(merged.state.confirmed_server_version, 4);
        assert!(merged.applied_op_ids.is_empty());
        assert!(merged.requires_authoritative_refresh);
        assert!(merged.notices.iter().any(|n| n.kind == CrossDeviceNoticeKind::VersionConflict));
        assert!(merged.resolutions[0].display_message().contains("本地内容已保留"));
    }

    #[test]
    fn cancel_receipt_never_pretends_cancellation_succeeded() {
        let running = make_task("sess-c", "task-c", TaskItemState::Running);
        let op = CrossDevicePendingOp::new(
            "op-cancel",
            CrossDeviceEntityRef::task(&running),
            CrossDeviceAction::CancelTask,
            2,
        );
        let not_cancelled = CrossDeviceReconciler::resolve_cancel(
            &op,
            &TaskCancelReceipt {
                success: false,
                task_state: "running".to_string(),
                message: "任务已开始，暂不支持中止".to_string(),
            },
            Some(&running),
        );
        assert_eq!(
            not_cancelled.outcome,
            CrossDeviceOpOutcome::NotApplied {
                message: "任务已开始，暂不支持中止".to_string()
            }
        );
        assert!(not_cancelled.display_message().contains("未生效"));
        assert!(!not_cancelled.display_message().contains("已取消"));

        let finished = make_task("sess-c", "task-c", TaskItemState::Succeeded);
        let contradictory = CrossDeviceReconciler::resolve_cancel(
            &op,
            &TaskCancelReceipt {
                success: true,
                task_state: "succeeded".to_string(),
                message: String::new(),
            },
            Some(&finished),
        );
        assert_eq!(
            contradictory.outcome,
            CrossDeviceOpOutcome::NotApplied {
                message: "服务端任务状态为 succeeded，取消未生效。".to_string()
            }
        );
        assert!(!contradictory.display_message().contains("已取消"));

        let cancelled_task = make_task("sess-c", "task-c", TaskItemState::Cancelled);
        let confirmed = CrossDeviceReconciler::resolve_cancel(
            &op,
            &TaskCancelReceipt {
                success: true,
                task_state: "cancelled".to_string(),
                message: String::new(),
            },
            Some(&cancelled_task),
        );
        assert_eq!(confirmed.outcome, CrossDeviceOpOutcome::Cancelled);
        assert_eq!(confirmed.display_message(), "服务端已确认取消。");
    }

    #[test]
    fn question_receipt_distinguishes_confirmed_timeout_peer_and_unknown() {
        let question = make_question("q-1", "sess-1", None);
        let op = CrossDevicePendingOp::new(
            "op-q",
            CrossDeviceEntityRef::question(&question),
            CrossDeviceAction::AnswerQuestion,
            1,
        );
        let confirmed = CrossDeviceReconciler::resolve_question_answer(
            &op,
            &QuestionAnswerReceipt {
                success: true,
                ..QuestionAnswerReceipt::default()
            },
            None,
        );
        assert_eq!(confirmed.outcome, CrossDeviceOpOutcome::Confirmed);

        let timeout_receipt = CrossDeviceReconciler::resolve_question_answer(
            &op,
            &QuestionAnswerReceipt {
                success: false,
                accepted: Some(true),
                note: Some(" 已记录 ".to_string()),
                error: None,
            },
            None,
        );
        assert_eq!(
            timeout_receipt.outcome,
            CrossDeviceOpOutcome::AcceptedAfterTimeout {
                note: "已记录".to_string()
            }
        );
        assert!(timeout_receipt.display_message().contains("不会改变正在生成的回答"));

        let rejected = CrossDeviceReconciler::resolve_question_answer(
            &op,
            &QuestionAnswerReceipt {
                success: false,
                accepted: Some(false),
                note: None,
                error: Some("已失效".to_string()),
            },
            None,
        );
        assert_eq!(
            rejected.outcome,
            CrossDeviceOpOutcome::Rejected {
                message: "已失效".to_string()
            }
        );

        let submitted = make_question("q-1", "sess-1", Some("已答"));
        let peer = CrossDeviceReconciler::resolve_question_answer(
            &op,
            &QuestionAnswerReceipt::default(),
            Some(&submitted),
        );
        assert_eq!(peer.outcome, CrossDeviceOpOutcome::PeerHandled);

        let unknown = CrossDeviceReconciler::resolve_question_answer(
            &op,
            &QuestionAnswerReceipt::default(),
            None,
        );
        assert!(matches!(unknown.outcome, CrossDeviceOpOutcome::Unknown { .. }));
    }

    #[test]
    fn banner_make_discards_caller_text_and_rebuilds_fixed_copy() {
        let state = CrossDeviceState::new(DEVICE_A, ACCOUNT);
        let notices = vec![CrossDeviceNotice::with_message(
            CrossDeviceNoticeKind::PeerHandled,
            "敏感账号 acc-secret 的审批 appr-9",
        )];
        let banner = CrossDeviceBannerModel::make(
            &state,
            &notices,
            false,
            CrossDevicePushAvailability::Available,
        );
        assert!(banner.is_visible());
        assert!(banner.shows_dismiss_action);
        assert_eq!(banner.status_text, "已同步");
        let peer = banner.peer_handled_text().expect("peer notice");
        assert!(!peer.contains("acc-secret"));
        assert!(peer.contains("已由其他端处理"));
        assert_eq!(banner.notices.len(), 1);

        let offline = CrossDeviceBannerModel::make(
            &state,
            &[],
            true,
            CrossDevicePushAvailability::Available,
        );
        assert_eq!(offline.status_text, "离线待补查");
        assert!(offline.shows_recheck_action);
        assert!(offline.offline_pending_text().is_some());
    }

    #[test]
    fn refresh_pending_reports_peer_submitted_questions_and_expired_ids() {
        let local_question = make_question("q-local", "sess-1", None);
        let expired_question = make_question("q-gone", "sess-1", None);
        let active_question = make_question("q-active", "sess-1", None);
        let answered_question = make_question("q-answered", "sess-1", Some("答案"));
        let state = CrossDeviceState::new(DEVICE_B, ACCOUNT);
        let mut server = CrossDeviceServerSnapshot::new(ACCOUNT, 3, LATER);
        server.pending_questions = vec![active_question, answered_question.clone()];

        let refresh = CrossDeviceReconciler::refresh_pending(
            &state,
            &[],
            &[local_question.clone(), expired_question, answered_question],
            &server,
        );
        assert_eq!(refresh.active_questions.len(), 1);
        assert_eq!(refresh.active_questions[0].question_id, "q-active");
        // Local questions unknown to the server and not marked handled are expired too.
        assert_eq!(refresh.expired_question_ids, vec!["q-local", "q-gone"]);
        let peer_ids: Vec<&str> = refresh
            .peer_handled_questions
            .iter()
            .map(|q| q.question_id.as_str())
            .collect();
        assert!(peer_ids.contains(&"q-answered"));
        assert!(!peer_ids.contains(&"q-local"));
        assert!(refresh.notices.iter().any(|n| n.kind == CrossDeviceNoticeKind::PeerHandled));
        assert!(refresh.notices.iter().any(|n| n.kind == CrossDeviceNoticeKind::Expired));
    }
}

