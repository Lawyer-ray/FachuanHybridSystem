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

/// 配置目录收紧到 `0700`（C-19：会话 ID / 已读时间不得对同机其他用户可读）。
#[cfg(unix)]
fn restrict_dir(path: &std::path::Path) {
    use std::os::unix::fs::PermissionsExt;
    let _ = std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o700));
}

#[cfg(not(unix))]
fn restrict_dir(_path: &std::path::Path) {}

/// 以 `0600` 原子写文件：先写同目录临时文件（`OpenOptionsExt::mode(0o600)`，新建即私密，
/// 不经过宽权限窗口），再 `rename` 覆盖；`umask` 只会更严格，不会放宽到组/其他用户。
#[cfg(unix)]
fn write_private_file(path: &std::path::Path, parent: &std::path::Path, data: &[u8]) -> std::io::Result<()> {
    use std::io::Write;
    use std::os::unix::fs::OpenOptionsExt;
    use std::os::unix::fs::PermissionsExt;
    let tmp = parent.join(format!(
        ".{}.tmp-{}",
        path.file_name()
            .and_then(|name| name.to_str())
            .unwrap_or("session_local"),
        std::process::id()
    ));
    let mut file = std::fs::OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(true)
        .mode(0o600)
        .open(&tmp)?;
    // 已存在的旧临时文件不因 create 重置权限，显式收紧一次。
    let _ = file.set_permissions(std::fs::Permissions::from_mode(0o600));
    file.write_all(data)?;
    file.sync_all()?;
    drop(file);
    match std::fs::rename(&tmp, path) {
        Ok(()) => {
            // rename 保留临时文件的 0600；再显式设一次，覆盖 rename 到已存在旧宽权限文件的情形。
            let _ = std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o600));
            Ok(())
        }
        Err(error) => {
            let _ = std::fs::remove_file(&tmp);
            Err(error)
        }
    }
}

#[cfg(not(unix))]
fn write_private_file(path: &std::path::Path, _parent: &std::path::Path, data: &[u8]) -> std::io::Result<()> {
    std::fs::write(path, data)
}

pub fn save(account: &str, state: &SessionLocalState) {
    let Some(path) = state_path(account) else {
        return;
    };
    let Some(parent) = path.parent() else {
        return;
    };
    if std::fs::create_dir_all(parent).is_err() {
        return;
    }
    restrict_dir(parent);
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
        let _ = write_private_file(&path, parent, text.as_bytes());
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

    /// C-19：会话本地文件必须 0600、父目录 0700（含已存在的宽权限旧目录/旧文件被收紧）。
    #[cfg(unix)]
    #[test]
    fn save_writes_private_file_and_directory_permissions() {
        use std::os::unix::fs::PermissionsExt;
        let base = std::env::temp_dir().join(format!(
            "fachuan-session-local-test-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        let dir = base.join("top.xlaw.fachuan");
        let path = dir.join("session_local_alice.json");
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o755)).unwrap();

        let mut state = SessionLocalState::default();
        state.toggle_pinned("session-1");
        state.mark_read("session-1", "2026-12-27T00:00:00Z");
        let payload = serde_json::to_string_pretty(&json!({
            "pinned_ids": ["session-1"],
            "archived_ids": [],
            "last_read_updated_at": state.last_read_updated_at,
        }))
        .unwrap();
        // 先造一个宽权限旧文件，确认原子替换后权限被收紧为 0600。
        std::fs::write(&path, "{}").unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o644)).unwrap();

        write_private_file(&path, &dir, payload.as_bytes()).unwrap();
        restrict_dir(&dir);

        let dir_mode = std::fs::metadata(&dir).unwrap().permissions().mode() & 0o777;
        let file_mode = std::fs::metadata(&path).unwrap().permissions().mode() & 0o777;
        assert_eq!(dir_mode, 0o700, "配置目录必须 0700");
        assert_eq!(file_mode, 0o600, "session_local_<account>.json 必须 0600");
        assert_eq!(std::fs::read_to_string(&path).unwrap(), payload);
        // 同目录不残留临时文件
        let leftovers: Vec<String> = std::fs::read_dir(&dir)
            .unwrap()
            .filter_map(|entry| entry.ok())
            .map(|entry| entry.file_name().to_string_lossy().to_string())
            .filter(|name| name.contains(".tmp-"))
            .collect();
        assert!(leftovers.is_empty(), "不得残留临时文件：{leftovers:?}");
        let _ = std::fs::remove_dir_all(&base);
    }
}
