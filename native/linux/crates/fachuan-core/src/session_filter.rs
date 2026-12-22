//! 侧边栏筛选 / 本机偏好 / 命令面板模型（对齐 Apple `FachuanKit/SessionFilter.swift`）。
//!
//! 本机偏好（置顶 / 归档 / 已读时间戳）没有服务端同步契约；会话筛选只按会话 ID 做视图过滤，
//! 不复制、不改写会话本身或其归属。

use crate::background_model::parse_timestamp;
use crate::models::{AgentSession, ScopeKind, ScopeOption, SessionScope};
use serde::{Deserialize, Serialize};
use std::cmp::Ordering;
use std::collections::{HashMap, HashSet};
use std::path::Path;

// MARK: - 快捷筛选

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum SessionQuickFilter {
    Recent,
    Pinned,
    Pending,
    Running,
}

impl SessionQuickFilter {
    pub fn raw_value(&self) -> &'static str {
        match self {
            SessionQuickFilter::Recent => "recent",
            SessionQuickFilter::Pinned => "pinned",
            SessionQuickFilter::Pending => "pending",
            SessionQuickFilter::Running => "running",
        }
    }

    pub fn title(&self) -> &'static str {
        match self {
            SessionQuickFilter::Recent => "最近",
            SessionQuickFilter::Pinned => "置顶",
            SessionQuickFilter::Pending => "待处理",
            SessionQuickFilter::Running => "运行中",
        }
    }

    pub fn system_image(&self) -> &'static str {
        match self {
            SessionQuickFilter::Recent => "clock",
            SessionQuickFilter::Pinned => "pin",
            SessionQuickFilter::Pending => "bell.badge",
            SessionQuickFilter::Running => "play.circle",
        }
    }
}

// MARK: - 本机偏好（置顶 / 归档 / 已读）

/// 仅本机的会话偏好：置顶、归档、已读时间戳。**没有服务端同步契约**，换设备不同步。
#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct SessionLocalState {
    /// 置顶会话 ID（只影响本机侧边栏筛选，不改服务端数据）。
    #[serde(rename = "pinnedIDs", default)]
    pub pinned_ids: HashSet<String>,
    /// 归档会话 ID（归入可折叠「已归档」分区，不删除会话）。
    #[serde(rename = "archivedIDs", default)]
    pub archived_ids: HashSet<String>,
    /// 会话 ID → 最近一次已读时的 `updated_at`；每个会话只保留一个时间戳，不记未读次数。
    #[serde(rename = "lastReadUpdatedAt", default)]
    pub last_read_updated_at: HashMap<String, String>,
}

/// `SessionLocalState` 的本机 JSON 存储；按账号隔离命名空间，避免跨登录泄漏。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SessionLocalStore {
    pub account_key: String,
}

impl SessionLocalStore {
    pub fn new(account_key: &str) -> Self {
        let trimmed = account_key.trim();
        Self {
            account_key: if trimmed.is_empty() {
                "anonymous".to_string()
            } else {
                trimmed.to_string()
            },
        }
    }

    pub fn storage_key(&self) -> String {
        format!("fachuan.sessionLocal.v1.{}", self.account_key)
    }

    /// 解析 JSON；非法或缺失一律回落到空状态（与 Swift `load()` 一致，不抛错）。
    pub fn load_json(&self, json: &str) -> SessionLocalState {
        serde_json::from_str(json).unwrap_or_default()
    }

    pub fn save_json(&self, state: &SessionLocalState) -> String {
        serde_json::to_string(state).unwrap_or_else(|_| "{}".to_string())
    }

    pub fn load_from_path(&self, path: &Path) -> SessionLocalState {
        match std::fs::read_to_string(path) {
            Ok(text) => self.load_json(&text),
            Err(_) => SessionLocalState::default(),
        }
    }

    /// 写入文件；返回是否成功（Swift `save` 失败时静默，这里把结果交给调用方）。
    pub fn save_to_path(&self, path: &Path, state: &SessionLocalState) -> bool {
        if let Some(parent) = path.parent() {
            if !parent.as_os_str().is_empty() {
                let _ = std::fs::create_dir_all(parent);
            }
        }
        match serde_json::to_string(state) {
            Ok(text) => std::fs::write(path, text).is_ok(),
            Err(_) => false,
        }
    }
}

// MARK: - 命令面板模型

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum SessionCommandGroup {
    RecentSessions,
    Scopes,
    Pending,
    Actions,
}

impl SessionCommandGroup {
    pub fn raw_value(&self) -> &'static str {
        match self {
            SessionCommandGroup::RecentSessions => "recentSessions",
            SessionCommandGroup::Scopes => "scopes",
            SessionCommandGroup::Pending => "pending",
            SessionCommandGroup::Actions => "actions",
        }
    }

    pub fn title(&self) -> &'static str {
        match self {
            SessionCommandGroup::RecentSessions => "最近会话",
            SessionCommandGroup::Scopes => "案件与合同",
            SessionCommandGroup::Pending => "待处理",
            SessionCommandGroup::Actions => "动作",
        }
    }
}

/// 命令面板动作：只做导航/发起，不直接执行审批、删除或写回。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum SessionCommandAction {
    NewSessionInScope,
    OpenTaskCenter,
    OpenMaterials,
}

impl SessionCommandAction {
    pub fn raw_value(&self) -> &'static str {
        match self {
            SessionCommandAction::NewSessionInScope => "newSessionInScope",
            SessionCommandAction::OpenTaskCenter => "openTaskCenter",
            SessionCommandAction::OpenMaterials => "openMaterials",
        }
    }

    pub fn title(&self) -> &'static str {
        match self {
            SessionCommandAction::NewSessionInScope => "新建本案会话",
            SessionCommandAction::OpenTaskCenter => "打开任务中心",
            SessionCommandAction::OpenMaterials => "打开本案材料",
        }
    }

    pub fn subtitle(&self) -> &'static str {
        match self {
            SessionCommandAction::NewSessionInScope => "按当前归属新建会话",
            SessionCommandAction::OpenTaskCenter => "查看待处理与后台运行任务",
            SessionCommandAction::OpenMaterials => "浏览当前案件 / 合同绑定文件夹",
        }
    }

    pub fn system_image(&self) -> &'static str {
        match self {
            SessionCommandAction::NewSessionInScope => "square.and.pencil",
            SessionCommandAction::OpenTaskCenter => "checklist",
            SessionCommandAction::OpenMaterials => "folder",
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub enum SessionCommandTarget {
    Session(String),
    Scope(ScopeOption),
    Action(SessionCommandAction),
}

#[derive(Debug, Clone, PartialEq)]
pub struct SessionCommandItem {
    pub id: String,
    pub title: String,
    pub subtitle: String,
    pub system_image: String,
    pub group: SessionCommandGroup,
    pub target: SessionCommandTarget,
}

#[derive(Debug, Clone, PartialEq)]
pub struct SessionCommandSection {
    pub group: SessionCommandGroup,
    pub items: Vec<SessionCommandItem>,
}

impl SessionCommandSection {
    pub fn id(&self) -> &'static str {
        self.group.raw_value()
    }
}

// MARK: - 纯函数筛选 / 排序

pub struct SessionFilter;

/// 任务状态里算「待处理」（排队 / 等待用户输入 / 等待审批）的取值。
pub const PENDING_TASK_STATES: &[&str] = &[
    "queued",
    "pending",
    "waiting",
    "waiting_input",
    "awaiting_approval",
    "awaiting_input",
];
/// 任务状态里算「运行中」的取值。
pub const RUNNING_TASK_STATES: &[&str] = &["running"];

impl SessionFilter {
    pub fn is_pending(session: &AgentSession, pending_session_ids: &HashSet<String>) -> bool {
        if pending_session_ids.contains(&session.session_id) {
            return true;
        }
        PENDING_TASK_STATES.contains(&normalized_task_state(session.task_state.as_deref()).as_str())
    }

    pub fn is_running(session: &AgentSession, running_session_ids: &HashSet<String>) -> bool {
        if running_session_ids.contains(&session.session_id) {
            return true;
        }
        RUNNING_TASK_STATES.contains(&normalized_task_state(session.task_state.as_deref()).as_str())
    }

    /// 快捷筛选：返回原 `AgentSession` 值（只按会话 ID 判断），并排除本机已归档会话。
    pub fn filter(
        sessions: &[AgentSession],
        quick_filter: SessionQuickFilter,
        pinned_ids: &HashSet<String>,
        archived_ids: &HashSet<String>,
        pending_session_ids: &HashSet<String>,
        running_session_ids: &HashSet<String>,
    ) -> Vec<AgentSession> {
        sessions
            .iter()
            .filter(|session| {
                if archived_ids.contains(&session.session_id) {
                    return false;
                }
                match quick_filter {
                    SessionQuickFilter::Recent => true,
                    SessionQuickFilter::Pinned => pinned_ids.contains(&session.session_id),
                    SessionQuickFilter::Pending => {
                        Self::is_pending(session, pending_session_ids)
                    }
                    SessionQuickFilter::Running => {
                        Self::is_running(session, running_session_ids)
                    }
                }
            })
            .cloned()
            .collect()
    }

    /// 本机已归档会话（可折叠分区内容）：按更新时间倒序，不删除会话。
    pub fn archived(
        sessions: &[AgentSession],
        archived_ids: &HashSet<String>,
        query: &str,
    ) -> Vec<AgentSession> {
        let rows: Vec<AgentSession> = sessions
            .iter()
            .filter(|session| {
                archived_ids.contains(&session.session_id)
                    && Self::matches(
                        &[
                            session.title.clone(),
                            session.scope_name.clone().unwrap_or_default(),
                        ],
                        query,
                    )
            })
            .cloned()
            .collect();
        Self::sorted_by_updated_at_desc(&rows)
    }

    pub fn sorted_by_updated_at_desc(sessions: &[AgentSession]) -> Vec<AgentSession> {
        let mut indexed: Vec<(AgentSession, Option<i64>)> = sessions
            .iter()
            .map(|s| (s.clone(), parse_timestamp(&s.updated_at)))
            .collect();
        indexed.sort_by(|(lhs, ldate), (rhs, rdate)| {
            match (ldate, rdate) {
                (Some(l), Some(r)) if l != r => return r.cmp(l),
                (Some(_), None) => return Ordering::Less,
                (None, Some(_)) => return Ordering::Greater,
                _ => {}
            }
            if lhs.updated_at != rhs.updated_at {
                return rhs.updated_at.cmp(&lhs.updated_at);
            }
            lhs.session_id.cmp(&rhs.session_id)
        });
        indexed.into_iter().map(|(s, _)| s).collect()
    }

    // MARK: 置顶 / 归档（仅本机）

    pub fn toggling_pinned(session_id: &str, mut state: SessionLocalState) -> SessionLocalState {
        if state.pinned_ids.contains(session_id) {
            state.pinned_ids.remove(session_id);
        } else {
            state.pinned_ids.insert(session_id.to_string());
        }
        state
    }

    pub fn toggling_archived(session_id: &str, mut state: SessionLocalState) -> SessionLocalState {
        if state.archived_ids.contains(session_id) {
            state.archived_ids.remove(session_id);
        } else {
            state.archived_ids.insert(session_id.to_string());
        }
        state
    }

    // MARK: 已读 / 未读（会话级时间戳，不计数）

    /// 是否未读：只比较会话 `updated_at` 与本机已读时间戳；没有已读记录时不标未读。
    pub fn is_unread(session: &AgentSession, last_read_updated_at: &HashMap<String, String>) -> bool {
        let seen = match last_read_updated_at.get(&session.session_id) {
            Some(value) => value.trim(),
            None => return false,
        };
        if seen.is_empty() {
            return false;
        }
        let current = session.updated_at.trim();
        if current.is_empty() {
            return false;
        }
        if seen == current {
            return false;
        }
        if let (Some(current_date), Some(seen_date)) = (parse_timestamp(current), parse_timestamp(seen)) {
            return current_date > seen_date;
        }
        true
    }

    /// 记录某会话已读到 `session.updated_at`：同一时间戳重复调用不改变状态，不累计次数。
    pub fn marking_read(
        session: &AgentSession,
        mut state: SessionLocalState,
    ) -> SessionLocalState {
        let current = session.updated_at.trim();
        if current.is_empty() {
            return state;
        }
        if let Some(existing) = state.last_read_updated_at.get(&session.session_id) {
            if existing.trim() == current {
                return state;
            }
            if let (Some(existing_date), Some(current_date)) =
                (parse_timestamp(existing), parse_timestamp(current))
            {
                if current_date < existing_date {
                    return state;
                }
            }
        }
        state
            .last_read_updated_at
            .insert(session.session_id.clone(), current.to_string());
        state
    }

    // MARK: 命令面板（中文过滤 + 分组）

    /// 生成命令面板分组：最近会话 / 案件与合同 / 待处理 / 动作。空分组不返回。
    #[allow(clippy::too_many_arguments)]
    pub fn command_sections(
        sessions: &[AgentSession],
        scope_options: &[ScopeOption],
        selected_scope: &SessionScope,
        pending_session_ids: &HashSet<String>,
        running_session_ids: &HashSet<String>,
        archived_ids: &HashSet<String>,
        query: &str,
        max_recent: usize,
        max_scopes: usize,
        include_open_materials: bool,
    ) -> Vec<SessionCommandSection> {
        let mut sections: Vec<SessionCommandSection> = Vec::new();

        // 最近会话（排除已归档）
        let active: Vec<AgentSession> = sessions
            .iter()
            .filter(|s| !archived_ids.contains(&s.session_id))
            .cloned()
            .collect();
        let matched_recent: Vec<AgentSession> = active
            .into_iter()
            .filter(|s| {
                Self::matches(
                    &[s.title.clone(), s.scope_name.clone().unwrap_or_default()],
                    query,
                )
            })
            .collect();
        let recent_items: Vec<SessionCommandItem> = Self::sorted_by_updated_at_desc(&matched_recent)
            .into_iter()
            .take(max_recent)
            .map(|session| SessionCommandItem {
                id: format!("session:{}", session.session_id),
                title: display_title(&session),
                subtitle: scope_subtitle(&session),
                system_image: "bubble.left".to_string(),
                group: SessionCommandGroup::RecentSessions,
                target: SessionCommandTarget::Session(session.session_id.clone()),
            })
            .collect();
        if !recent_items.is_empty() {
            sections.push(SessionCommandSection {
                group: SessionCommandGroup::RecentSessions,
                items: recent_items,
            });
        }

        // 案件与合同（归属选项）
        let mut scope_entries: Vec<(ScopeOption, &'static str)> = scope_options
            .iter()
            .filter(|option| Self::scope_from_option(option).is_some())
            .map(|option| {
                let kind_label = if option.kind == "case" { "案件" } else { "合同" };
                (option.clone(), kind_label)
            })
            .filter(|(option, kind_label)| {
                Self::matches(&[option.name.clone(), kind_label.to_string()], query)
            })
            .collect();
        scope_entries.sort_by(|(lhs, _), (rhs, _)| {
            lhs.name
                .to_lowercase()
                .cmp(&rhs.name.to_lowercase())
                .then_with(|| lhs.id.cmp(&rhs.id))
        });
        let scope_items: Vec<SessionCommandItem> = scope_entries
            .into_iter()
            .take(max_scopes)
            .map(|(option, kind_label)| SessionCommandItem {
                id: format!("scope:{}", option.id),
                title: option.name.clone(),
                subtitle: format!("{} · 新建会话", kind_label),
                system_image: if option.kind == "case" {
                    "folder.fill".to_string()
                } else {
                    "folder".to_string()
                },
                group: SessionCommandGroup::Scopes,
                target: SessionCommandTarget::Scope(option),
            })
            .collect();
        if !scope_items.is_empty() {
            sections.push(SessionCommandSection {
                group: SessionCommandGroup::Scopes,
                items: scope_items,
            });
        }

        // 待处理（含运行中任务）
        let pending_matched: Vec<AgentSession> = sessions
            .iter()
            .filter(|session| {
                let pending = Self::is_pending(session, pending_session_ids);
                let running = Self::is_running(session, running_session_ids);
                if !pending && !running {
                    return false;
                }
                let state_text = if pending { "待处理" } else { "运行中" };
                Self::matches(
                    &[
                        session.title.clone(),
                        session.scope_name.clone().unwrap_or_default(),
                        state_text.to_string(),
                    ],
                    query,
                )
            })
            .cloned()
            .collect();
        let pending_items: Vec<SessionCommandItem> = Self::sorted_by_updated_at_desc(&pending_matched)
            .into_iter()
            .take(max_recent)
            .map(|session| {
                let pending = Self::is_pending(&session, pending_session_ids);
                let state_text = if pending { "待处理" } else { "运行中" };
                let scope_text = scope_subtitle(&session);
                let subtitle = if scope_text.is_empty() {
                    state_text.to_string()
                } else {
                    format!("{} · {}", state_text, scope_text)
                };
                SessionCommandItem {
                    id: format!("pending:{}", session.session_id),
                    title: display_title(&session),
                    subtitle,
                    system_image: if pending { "bell.badge" } else { "play.circle" }.to_string(),
                    group: SessionCommandGroup::Pending,
                    target: SessionCommandTarget::Session(session.session_id.clone()),
                }
            })
            .collect();
        if !pending_items.is_empty() {
            sections.push(SessionCommandSection {
                group: SessionCommandGroup::Pending,
                items: pending_items,
            });
        }

        // 动作（只做导航/新建，不含审批、删除、写回）
        let mut actions: Vec<SessionCommandAction> = vec![
            SessionCommandAction::NewSessionInScope,
            SessionCommandAction::OpenTaskCenter,
        ];
        if include_open_materials && selected_scope.kind != ScopeKind::Chat && selected_scope.ref_id.is_some()
        {
            actions.push(SessionCommandAction::OpenMaterials);
        }
        let scope_label = selected_scope.title.trim();
        let current_scope_label = if scope_label.is_empty() {
            default_scope_title(selected_scope.kind)
        } else {
            scope_label
        };
        let action_items: Vec<SessionCommandItem> = actions
            .into_iter()
            .filter(|action| {
                Self::matches(
                    &[action.title().to_string(), action.subtitle().to_string()],
                    query,
                )
            })
            .map(|action| {
                let subtitle = if action == SessionCommandAction::NewSessionInScope {
                    format!("{} · {}", action.subtitle(), current_scope_label)
                } else {
                    action.subtitle().to_string()
                };
                SessionCommandItem {
                    id: format!("action:{}", action.raw_value()),
                    title: action.title().to_string(),
                    subtitle,
                    system_image: action.system_image().to_string(),
                    group: SessionCommandGroup::Actions,
                    target: SessionCommandTarget::Action(action),
                }
            })
            .collect();
        if !action_items.is_empty() {
            sections.push(SessionCommandSection {
                group: SessionCommandGroup::Actions,
                items: action_items,
            });
        }

        sections
    }

    /// 命令面板过滤：按空白分词，全部词都命中任一文本（中文按包含匹配）。
    pub fn matches(texts: &[String], query: &str) -> bool {
        let tokens: Vec<&str> = query.split_whitespace().collect();
        if tokens.is_empty() {
            return true;
        }
        let haystack = texts.join(" ").to_lowercase();
        tokens
            .iter()
            .all(|token| haystack.contains(&token.to_lowercase()))
    }

    pub fn scope_from_option(option: &ScopeOption) -> Option<SessionScope> {
        match option.kind.as_str() {
            "contract" => {
                let id = option
                    .contract_id
                    .or_else(|| option.id.rsplit(':').next()?.trim().parse::<i64>().ok())?;
                Some(SessionScope {
                    kind: ScopeKind::Contract,
                    ref_id: Some(id),
                    title: option.name.clone(),
                })
            }
            "case" => {
                let id = option.id.rsplit(':').next()?.trim().parse::<i64>().ok()?;
                Some(SessionScope {
                    kind: ScopeKind::Case,
                    ref_id: Some(id),
                    title: option.name.clone(),
                })
            }
            _ => None,
        }
    }

    pub fn quick_filter_title(filter: SessionQuickFilter) -> &'static str {
        filter.title()
    }
}

fn display_title(session: &AgentSession) -> String {
    let trimmed = session.title.trim();
    if trimmed.is_empty() {
        "新会话".to_string()
    } else {
        trimmed.to_string()
    }
}

fn scope_subtitle(session: &AgentSession) -> String {
    if let Some(name) = session.scope_name.as_deref() {
        let trimmed = name.trim();
        if !trimmed.is_empty() {
            return trimmed.to_string();
        }
    }
    match session.origin.as_deref().unwrap_or("") {
        "case" => session
            .case_id
            .map(|id| format!("案件 #{}", id))
            .unwrap_or_default(),
        "contract" => session
            .contract_id
            .map(|id| format!("合同 #{}", id))
            .unwrap_or_default(),
        "task" => "后台任务".to_string(),
        "chat" => "通用对话".to_string(),
        _ => String::new(),
    }
}

fn normalized_task_state(raw: Option<&str>) -> String {
    raw.unwrap_or("").trim().to_lowercase()
}

fn default_scope_title(kind: ScopeKind) -> &'static str {
    match kind {
        ScopeKind::Chat => "通用对话",
        ScopeKind::Contract => "项目",
        ScopeKind::Case => "子案件",
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn session(id: &str, title: &str, updated: &str) -> AgentSession {
        AgentSession {
            session_id: id.to_string(),
            title: title.to_string(),
            updated_at: updated.to_string(),
            ..Default::default()
        }
    }

    #[test]
    fn pending_and_running_use_ids_and_task_state() {
        let empty: HashSet<String> = HashSet::new();
        let queued = AgentSession {
            task_state: Some(" Waiting_Input ".into()),
            ..session("s-1", "样例", "2024-01-01T00:00:00Z")
        };
        assert!(SessionFilter::is_pending(&queued, &empty));
        assert!(!SessionFilter::is_running(&queued, &empty));

        let running = AgentSession {
            task_state: Some("running".into()),
            ..session("s-2", "样例", "2024-01-01T00:00:00Z")
        };
        assert!(SessionFilter::is_running(&running, &empty));

        let ids: HashSet<String> = ["s-3".to_string()].into_iter().collect();
        let plain = session("s-3", "样例", "2024-01-01T00:00:00Z");
        assert!(SessionFilter::is_pending(&plain, &ids));
    }

    #[test]
    fn quick_filter_excludes_archived_and_respects_view() {
        let sessions = vec![
            session("s-1", "甲", "2024-01-01T00:00:00Z"),
            session("s-2", "乙", "2024-01-02T00:00:00Z"),
            session("s-3", "丙", "2024-01-03T00:00:00Z"),
        ];
        let pinned: HashSet<String> = ["s-1".to_string(), "s-3".to_string()].into_iter().collect();
        let archived: HashSet<String> = ["s-3".to_string()].into_iter().collect();
        let empty: HashSet<String> = HashSet::new();

        let recent = SessionFilter::filter(
            &sessions,
            SessionQuickFilter::Recent,
            &pinned,
            &archived,
            &empty,
            &empty,
        );
        assert_eq!(recent.len(), 2);

        let pinned_only = SessionFilter::filter(
            &sessions,
            SessionQuickFilter::Pinned,
            &pinned,
            &archived,
            &empty,
            &empty,
        );
        assert_eq!(pinned_only.len(), 1);
        assert_eq!(pinned_only[0].session_id, "s-1");

        let archived_rows = SessionFilter::archived(&sessions, &archived, "");
        assert_eq!(archived_rows.len(), 1);
        assert_eq!(archived_rows[0].session_id, "s-3");
    }

    #[test]
    fn sorting_prefers_later_timestamps_then_id() {
        let sessions = vec![
            session("s-b", "乙", "2024-02-01T00:00:00Z"),
            session("s-a", "甲", "2024-02-01T00:00:00Z"),
            session("s-c", "丙", "not-a-date"),
        ];
        let sorted = SessionFilter::sorted_by_updated_at_desc(&sessions);
        let ids: Vec<&str> = sorted.iter().map(|s| s.session_id.as_str()).collect();
        assert_eq!(ids, vec!["s-a", "s-b", "s-c"]);
    }

    #[test]
    fn toggling_and_marking_read_are_idempotent() {
        let state = SessionLocalState::default();
        let pinned = SessionFilter::toggling_pinned("s-1", state);
        assert!(pinned.pinned_ids.contains("s-1"));
        let unpinned = SessionFilter::toggling_pinned("s-1", pinned.clone());
        assert!(!unpinned.pinned_ids.contains("s-1"));

        let archived = SessionFilter::toggling_archived("s-2", unpinned);
        assert!(archived.archived_ids.contains("s-2"));

        let session_later = session("s-1", "甲", "2024-03-02T00:00:00Z");
        let read_once = SessionFilter::marking_read(&session_later, archived);
        assert_eq!(
            read_once.last_read_updated_at.get("s-1").map(String::as_str),
            Some("2024-03-02T00:00:00Z")
        );
        let read_twice = SessionFilter::marking_read(&session_later, read_once.clone());
        assert_eq!(read_twice, read_once);

        // 更新之前的会话不会把已读时间戳回退
        let older = session("s-1", "甲", "2024-03-01T00:00:00Z");
        let after_older = SessionFilter::marking_read(&older, read_once.clone());
        assert_eq!(after_older, read_once);
        assert!(!SessionFilter::is_unread(&older, &read_once.last_read_updated_at));
        assert!(SessionFilter::is_unread(
            &session("s-1", "甲", "2024-03-03T00:00:00Z"),
            &read_once.last_read_updated_at
        ));
    }

    #[test]
    fn command_sections_group_and_filter_items() {
        let mut case_session = session("s-1", "股权质押分析", "2024-04-02T00:00:00Z");
        case_session.origin = Some("case".into());
        case_session.case_id = Some(9);
        case_session.scope_name = Some("样例案件九号".into());
        case_session.task_state = Some("queued".into());

        let scope_options = vec![
            ScopeOption {
                id: "case:9".into(),
                kind: "case".into(),
                name: "样例案件九号".into(),
                contract_id: None,
                status: None,
            },
            ScopeOption {
                id: "contract:5".into(),
                kind: "contract".into(),
                name: "样例合同五号".into(),
                contract_id: Some(5),
                status: None,
            },
        ];
        let selected = SessionScope {
            kind: ScopeKind::Case,
            ref_id: Some(9),
            title: "样例案件九号".into(),
        };
        let empty: HashSet<String> = HashSet::new();

        let sections = SessionFilter::command_sections(
            &[case_session],
            &scope_options,
            &selected,
            &empty,
            &empty,
            &empty,
            "",
            8,
            12,
            true,
        );
        let groups: Vec<SessionCommandGroup> = sections.iter().map(|s| s.group).collect();
        assert_eq!(
            groups,
            vec![
                SessionCommandGroup::RecentSessions,
                SessionCommandGroup::Scopes,
                SessionCommandGroup::Pending,
                SessionCommandGroup::Actions
            ]
        );
        // 动作里出现「打开本案材料」（选中了具体案件范围）
        let actions = &sections[3].items;
        assert_eq!(actions.len(), 3);
        assert!(actions[0].subtitle.contains("样例案件九号"));

        let filtered = SessionFilter::command_sections(
            &[],
            &scope_options,
            &selected,
            &empty,
            &empty,
            &empty,
            "合同",
            8,
            12,
            false,
        );
        assert_eq!(filtered.len(), 1);
        assert_eq!(filtered[0].group, SessionCommandGroup::Scopes);
        assert_eq!(filtered[0].items[0].id, "scope:contract:5");
    }

    #[test]
    fn local_store_round_trips_json_and_files() {
        let store = SessionLocalStore::new("  ");
        assert_eq!(store.account_key, "anonymous");
        assert_eq!(
            SessionLocalStore::new("acct-7").storage_key(),
            "fachuan.sessionLocal.v1.acct-7"
        );

        let state = SessionFilter::toggling_pinned("s-1", SessionLocalState::default());
        let json = store.save_json(&state);
        assert!(json.contains("pinnedIDs"));
        assert_eq!(store.load_json(&json), state);
        assert_eq!(store.load_json("not json"), SessionLocalState::default());

        let dir = std::env::temp_dir().join("fachuan-session-filter-test");
        let path = dir.join("local.json");
        assert!(store.save_to_path(&path, &state));
        assert_eq!(store.load_from_path(&path), state);
        let _ = std::fs::remove_file(&path);
        let _ = std::fs::remove_dir(&dir);
    }
}
