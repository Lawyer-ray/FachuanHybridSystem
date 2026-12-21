//! Shell-side parity helpers for the client logic the Apple app keeps in
//! `FachuanKit` (session tree/filter, tool view/redaction/diff, citation view,
//! plain text, export, mention/slash menus).
//!
//! Each helper mirrors the Apple/Web rule set so the Linux shell behaves the same
//! while `fachuan-core` does not yet expose the equivalent module. Pure functions
//! only: no GTK and no I/O besides the export helpers.

use std::collections::HashSet;

use fachuan_core::{AgentSession, ScopeOption, SessionScope};

// MARK: - Session tree (mirrors SessionTree.swift)


#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum QuickFilter {
    Recent,
    Pinned,
    Pending,
    Running,
}

impl QuickFilter {
    pub fn title(self) -> &'static str {
        match self {
            QuickFilter::Recent => "最近",
            QuickFilter::Pinned => "置顶",
            QuickFilter::Pending => "待处理",
            QuickFilter::Running => "运行中",
        }
    }
}

pub fn filter_sessions(
    sessions: &[AgentSession],
    filter: QuickFilter,
    pinned_ids: &HashSet<String>,
    archived_ids: &HashSet<String>,
    pending_session_ids: &HashSet<String>,
    running_session_ids: &HashSet<String>,
) -> Vec<AgentSession> {
    let mapped = match filter {
        QuickFilter::Recent => fachuan_core::SessionQuickFilter::Recent,
        QuickFilter::Pinned => fachuan_core::SessionQuickFilter::Pinned,
        QuickFilter::Pending => fachuan_core::SessionQuickFilter::Pending,
        QuickFilter::Running => fachuan_core::SessionQuickFilter::Running,
    };
    fachuan_core::session_filter::SessionFilter::filter(
        sessions,
        mapped,
        pinned_ids,
        archived_ids,
        pending_session_ids,
        running_session_ids,
    )
}

pub fn archived_sessions(
    sessions: &[AgentSession],
    archived_ids: &HashSet<String>,
    query: &str,
) -> Vec<AgentSession> {
    fachuan_core::session_filter::SessionFilter::archived(sessions, archived_ids, query)
}

pub fn display_title(session: &AgentSession) -> String {
    let trimmed = session.title.trim();
    if trimmed.is_empty() {
        "新对话".to_string()
    } else {
        trimmed.to_string()
    }
}

pub fn scope_subtitle(session: &AgentSession) -> String {
    if let Some(name) = session
        .scope_name
        .as_deref()
        .map(str::trim)
        .filter(|name| !name.is_empty())
    {
        return name.to_string();
    }
    match session.origin.as_deref().unwrap_or("") {
        "case" => session
            .case_id
            .map(|id| format!("案件 #{id}"))
            .unwrap_or_default(),
        "contract" => session
            .contract_id
            .map(|id| format!("合同 #{id}"))
            .unwrap_or_default(),
        "task" => "后台任务".to_string(),
        "chat" => "通用对话".to_string(),
        _ => String::new(),
    }
}

/// Scope for a `ScopeOption` row (contract / case); `None` for unknown kinds.
pub fn scope_from_option(option: &ScopeOption) -> Option<SessionScope> {
    match option.kind.as_str() {
        "contract" => {
            let id = option
                .contract_id
                .or_else(|| option.id.rsplit(':').next().and_then(|raw| raw.parse().ok()))?;
            Some(SessionScope {
                kind: fachuan_core::ScopeKind::Contract,
                ref_id: Some(id),
                title: option.name.clone(),
            })
        }
        "case" => {
            let id = option.id.rsplit(':').next().and_then(|raw| raw.parse().ok())?;
            Some(SessionScope {
                kind: fachuan_core::ScopeKind::Case,
                ref_id: Some(id),
                title: option.name.clone(),
            })
        }
        _ => None,
    }
}

pub fn scope_label(scope: &SessionScope) -> String {
    let title = scope.title.trim();
    if !title.is_empty() {
        return title.to_string();
    }
    match scope.kind {
        fachuan_core::ScopeKind::Chat => "通用对话".to_string(),
        fachuan_core::ScopeKind::Contract => scope
            .ref_id
            .map(|id| format!("合同 #{id}"))
            .unwrap_or_else(|| "项目".to_string()),
        fachuan_core::ScopeKind::Case => scope
            .ref_id
            .map(|id| format!("案件 #{id}"))
            .unwrap_or_else(|| "案件".to_string()),
    }
}

// MARK: - Timestamps / display helpers

pub fn short_timestamp(raw: &str) -> String {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return String::new();
    }
    let date_part = trimmed.split('T').next().unwrap_or(trimmed);
    let time_part = trimmed
        .split('T')
        .nth(1)
        .or_else(|| trimmed.split_once(' ').map(|(_, time)| time))
        .unwrap_or("");
    let date = date_part
        .split('-')
        .skip(1)
        .collect::<Vec<_>>()
        .join("-");
    let time = time_part.chars().take(5).collect::<String>();
    if date.is_empty() && time.is_empty() {
        return trimmed.chars().take(16).collect();
    }
    if time.is_empty() {
        return date;
    }
    format!("{date} {time}")
}
