//! Per-account local session preferences: pinned / archived / last-read at.
//!
//! Stored at `$XDG_CONFIG_HOME/top.xlaw.fachuan/session_local_<account>.json`;
//! there is no server contract for these flags, so they never sync across devices.

use std::collections::{HashMap, HashSet};

use serde_json::{json, Value};

use crate::settings::config_dir;

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct SessionLocalState {
    pub pinned_ids: HashSet<String>,
    pub archived_ids: HashSet<String>,
    /// session id → the `updated_at` value last seen as read.
    pub last_read_updated_at: HashMap<String, String>,
}

impl SessionLocalState {
    pub fn is_pinned(&self, session_id: &str) -> bool {
        self.pinned_ids.contains(session_id)
    }

    pub fn is_archived(&self, session_id: &str) -> bool {
        self.archived_ids.contains(session_id)
    }

    pub fn toggle_pinned(&mut self, session_id: &str) -> bool {
        if self.pinned_ids.remove(session_id) {
            false
        } else {
            self.pinned_ids.insert(session_id.to_string());
            true
        }
    }

    pub fn toggle_archived(&mut self, session_id: &str) -> bool {
        if self.archived_ids.remove(session_id) {
            false
        } else {
            self.archived_ids.insert(session_id.to_string());
            true
        }
    }

    /// Whether the session changed since it was last read. No read record means
    /// "not unread", so repeated polls are idempotent.
    pub fn is_unread(&self, session_id: &str, updated_at: &str) -> bool {
        let Some(seen) = self
            .last_read_updated_at
            .get(session_id)
            .map(|value| value.trim())
            .filter(|value| !value.is_empty())
        else {
            return false;
        };
        let current = updated_at.trim();
        if current.is_empty() || seen == current {
            return false;
        }
        true
    }

    /// Mark the session read up to `updated_at`. Older timestamps never regress.
    pub fn mark_read(&mut self, session_id: &str, updated_at: &str) {
        let current = updated_at.trim();
        if current.is_empty() {
            return;
        }
        if let Some(existing) = self.last_read_updated_at.get(session_id) {
            if existing.trim() == current || existing.trim() > current {
                return;
            }
        }
        self.last_read_updated_at
            .insert(session_id.to_string(), current.to_string());
    }
}

/// Sanitized account namespace so different logins never share local flags.
pub fn account_key(account: &str) -> String {
    let raw = account.trim();
    if raw.is_empty() {
        return "anonymous".to_string();
    }
    raw.chars()
        .map(|ch| {
            if ch.is_ascii_alphanumeric() || ch == '_' || ch == '-' {
                ch
            } else {
                '_'
            }
        })
        .collect()
}

fn state_path(account: &str) -> Option<std::path::PathBuf> {
    let dir = config_dir()?;
    Some(dir.join(format!("session_local_{}.json", account_key(account))))
}

pub fn load(account: &str) -> SessionLocalState {
    let Some(path) = state_path(account) else {
        return SessionLocalState::default();
    };
    let Ok(text) = std::fs::read_to_string(path) else {
        return SessionLocalState::default();
    };
    let Ok(value) = serde_json::from_str::<Value>(&text) else {
        return SessionLocalState::default();
    };
    let strings = |key: &str| -> HashSet<String> {
        value
            .get(key)
            .and_then(Value::as_array)
            .map(|items| {
                items
                    .iter()
                    .filter_map(Value::as_str)
                    .map(str::to_string)
                    .collect()
            })
            .unwrap_or_default()
    };
    let last_read = value
        .get("last_read_updated_at")
        .and_then(Value::as_object)
        .map(|fields| {
            fields
                .iter()
                .filter_map(|(key, value)| {
                    value.as_str().map(|text| (key.clone(), text.to_string()))
                })
                .collect()
        })
        .unwrap_or_default();
    SessionLocalState {
        pinned_ids: strings("pinned_ids"),
        archived_ids: strings("archived_ids"),
        last_read_updated_at: last_read,
    }
}

pub fn save(account: &str, state: &SessionLocalState) {
    let Some(path) = state_path(account) else {
        return;
    };
    if let Some(parent) = path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    let mut pinned: Vec<&String> = state.pinned_ids.iter().collect();
    pinned.sort();
    let mut archived: Vec<&String> = state.archived_ids.iter().collect();
    archived.sort();
    let payload = json!({
        "pinned_ids": pinned,
        "archived_ids": archived,
        "last_read_updated_at": state.last_read_updated_at,
    });
    if let Ok(text) = serde_json::to_string_pretty(&payload) {
        let _ = std::fs::write(path, text);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 撤销 = 再 toggle 一次：两次切换后必须回到初始偏好。
    #[test]
    fn toggle_pinned_twice_restores() {
        let mut state = SessionLocalState::default();
        assert!(!state.is_pinned("session-1"));
        assert!(state.toggle_pinned("session-1"));
        assert!(state.is_pinned("session-1"));
        assert!(!state.toggle_pinned("session-1"));
        assert_eq!(state, SessionLocalState::default());
    }
}
