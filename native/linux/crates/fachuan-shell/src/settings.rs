//! Device settings persisted at `$XDG_CONFIG_HOME/top.xlaw.fachuan/settings.json`
//! (fallback `~/.config/top.xlaw.fachuan/settings.json`) using atomic private
//! writes (`0600`).
//!
//! `FACHUAN_API_BASE_URL` / `FACHUAN_WEB_URL` override the persisted URLs for the
//! running process only; the override values are never written back to disk.

use std::path::{Path, PathBuf};

use serde_json::{json, Value};

pub const DEFAULT_API_BASE_URL: &str = "http://127.0.0.1:8002/api/v1";
pub const DEFAULT_WEB_URL: &str = "http://127.0.0.1:5090";
pub const DEFAULT_WINDOW_WIDTH: i32 = 1280;
pub const DEFAULT_WINDOW_HEIGHT: i32 = 840;
pub const MIN_WINDOW_WIDTH: i32 = 640;
pub const MIN_WINDOW_HEIGHT: i32 = 580;
/// 窄窗断点宽度（单位 sp）：窗口宽度 ≤ 此值时侧栏自动折叠为覆盖层（UX-210）。
/// 与 `app.rs` 里的 `AdwBreakpoint` 条件同源，避免两处字面量漂移。
pub const NARROW_BREAKPOINT_WIDTH: u32 = 700;

/// 侧栏开合是否需要写回 `sidebar_visible` 偏好（UX-210b）。
///
/// 折叠态（窄窗断点自动 collapsed）下开合侧栏是覆盖层瞬态，不写偏好；
/// 只有并排布局且与已存偏好不同才落盘。
pub fn sidebar_persist_needed(collapsed: bool, stored: bool, visible: bool) -> bool {
    !collapsed && stored != visible
}

/// Root config directory for this app (`$XDG_CONFIG_HOME/top.xlaw.fachuan`).
pub fn config_dir() -> Option<PathBuf> {
    if let Some(xdg) = std::env::var_os("XDG_CONFIG_HOME").filter(|value| !value.is_empty()) {
        let path = PathBuf::from(xdg);
        if path.is_absolute() {
            return Some(path.join("top.xlaw.fachuan"));
        }
    }
    let home = std::env::var_os("HOME").filter(|value| !value.is_empty())?;
    Some(PathBuf::from(home).join(".config").join("top.xlaw.fachuan"))
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Appearance {
    System,
    Light,
    Dark,
}

impl Appearance {
    pub fn parse(raw: &str) -> Self {
        match raw.trim().to_ascii_lowercase().as_str() {
            "light" => Appearance::Light,
            "dark" => Appearance::Dark,
            _ => Appearance::System,
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Appearance::System => "system",
            Appearance::Light => "light",
            Appearance::Dark => "dark",
        }
    }

    pub fn apply(self) {
        let scheme = match self {
            Appearance::System => libadwaita::ColorScheme::Default,
            Appearance::Light => libadwaita::ColorScheme::ForceLight,
            Appearance::Dark => libadwaita::ColorScheme::ForceDark,
        };
        libadwaita::StyleManager::default().set_color_scheme(scheme);
    }
}

#[derive(Clone, Debug)]
pub struct Settings {
    /// Effective API base URL (environment override wins over the stored value).
    pub api_base_url: String,
    /// Effective Web entry URL (environment override wins over the stored value).
    pub web_url: String,
    pub appearance: Appearance,
    pub notifications_enabled: bool,
    /// Empty means "no explicit default; let the backend choose".
    pub default_backend: String,
    pub window_width: i32,
    pub window_height: i32,
    pub window_maximized: bool,
    pub sidebar_visible: bool,
    /// 上次会话是否正常退出：启动时置 false，窗口正常关闭时置 true。
    /// 进程被强杀 / 崩溃时该值会停留在 false。
    pub clean_shutdown: bool,
    pub api_base_from_env: bool,
    pub web_url_from_env: bool,
    stored_api_base_url: String,
    stored_web_url: String,
}

impl Settings {
    pub fn load() -> Self {
        let stored = read_settings_file();
        Self::from_json(&stored)
    }

    fn from_json(stored: &Value) -> Self {
        let stored_api_base_url = stored
            .get("api_base_url")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|value| !value.is_empty())
            .unwrap_or(DEFAULT_API_BASE_URL)
            .to_string();
        let stored_web_url = stored
            .get("web_url")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|value| !value.is_empty())
            .unwrap_or(DEFAULT_WEB_URL)
            .to_string();
        let appearance = stored
            .get("appearance")
            .and_then(Value::as_str)
            .map(Appearance::parse)
            .unwrap_or(Appearance::System);
        let notifications_enabled = stored
            .get("notifications_enabled")
            .and_then(Value::as_bool)
            .unwrap_or(true);
        let default_backend = stored
            .get("default_backend")
            .and_then(Value::as_str)
            .unwrap_or("")
            .trim()
            .to_string();
        let window_width = stored
            .get("window_width")
            .and_then(Value::as_i64)
            .map(|v| (v as i32).clamp(MIN_WINDOW_WIDTH, 3840))
            .unwrap_or(DEFAULT_WINDOW_WIDTH);
        let window_height = stored
            .get("window_height")
            .and_then(Value::as_i64)
            .map(|v| (v as i32).clamp(MIN_WINDOW_HEIGHT, 2160))
            .unwrap_or(DEFAULT_WINDOW_HEIGHT);
        let window_maximized = stored
            .get("window_maximized")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        let sidebar_visible = stored
            .get("sidebar_visible")
            .and_then(Value::as_bool)
            .unwrap_or(true);
        let clean_shutdown = stored
            .get("clean_shutdown")
            .and_then(Value::as_bool)
            .unwrap_or(true);

        let env_api = std::env::var("FACHUAN_API_BASE_URL")
            .ok()
            .map(|value| value.trim().to_string())
            .filter(|value| !value.is_empty());
        let env_web = std::env::var("FACHUAN_WEB_URL")
            .ok()
            .map(|value| value.trim().to_string())
            .filter(|value| !value.is_empty());

        Self {
            api_base_url: env_api.clone().unwrap_or_else(|| stored_api_base_url.clone()),
            web_url: env_web.clone().unwrap_or_else(|| stored_web_url.clone()),
            appearance,
            notifications_enabled,
            default_backend,
            window_width,
            window_height,
            window_maximized,
            sidebar_visible,
            clean_shutdown,
            api_base_from_env: env_api.is_some(),
            web_url_from_env: env_web.is_some(),
            stored_api_base_url,
            stored_web_url,
        }
    }

    pub fn stored_api_base_url(&self) -> &str {
        &self.stored_api_base_url
    }

    pub fn stored_web_url(&self) -> &str {
        &self.stored_web_url
    }

    pub fn set_stored_api_base_url(&mut self, value: &str) {
        let trimmed = value.trim();
        if trimmed.is_empty() {
            return;
        }
        self.stored_api_base_url = trimmed.to_string();
        if !self.api_base_from_env {
            self.api_base_url = trimmed.to_string();
        }
    }

    pub fn set_stored_web_url(&mut self, value: &str) {
        let trimmed = value.trim();
        if trimmed.is_empty() {
            return;
        }
        self.stored_web_url = trimmed.to_string();
        if !self.web_url_from_env {
            self.web_url = trimmed.to_string();
        }
    }

    pub fn save(&self) {
        let Some(dir) = config_dir() else {
            return;
        };
        if std::fs::create_dir_all(&dir).is_err() {
            return;
        }
        restrict_dir(&dir);
        let payload = json!({
            "api_base_url": self.stored_api_base_url,
            "web_url": self.stored_web_url,
            "appearance": self.appearance.as_str(),
            "notifications_enabled": self.notifications_enabled,
            "default_backend": self.default_backend,
            "window_width": self.window_width,
            "window_height": self.window_height,
            "window_maximized": self.window_maximized,
            "sidebar_visible": self.sidebar_visible,
            "clean_shutdown": self.clean_shutdown,
        });
        let path = dir.join("settings.json");
        let tmp = dir.join(format!("settings.tmp-{}", std::process::id()));
        if let Ok(text) = serde_json::to_string_pretty(&payload) {
            if write_private_file(&tmp, text.as_bytes()).is_ok() {
                if std::fs::rename(&tmp, &path).is_err() {
                    let _ = std::fs::remove_file(&tmp);
                } else {
                    // rename 只保证原子替换，目录项本身仍需 fsync 才落盘（UX-204）。
                    sync_dir(&dir);
                }
            }
        }
    }
}

fn read_settings_file() -> Value {
    let Some(dir) = config_dir() else {
        return Value::Null;
    };
    let Ok(text) = std::fs::read_to_string(dir.join("settings.json")) else {
        return Value::Null;
    };
    serde_json::from_str::<Value>(&text).unwrap_or(Value::Null)
}

/// 把目录项刷到盘：`rename` 后不 fsync 目录，掉电可能回退到旧配置文件；
/// 这里只做持久性加固，失败不影响本次保存语义，只记告警。
#[cfg(unix)]
fn sync_dir(path: &Path) {
    match std::fs::File::open(path) {
        Ok(dir) => {
            if let Err(error) = dir.sync_all() {
                tracing::warn!(%error, "配置目录 fsync 失败");
            }
        }
        Err(error) => tracing::warn!(%error, "打开配置目录以 fsync 失败"),
    }
}

#[cfg(not(unix))]
fn sync_dir(_path: &Path) {}

#[cfg(unix)]
fn restrict_dir(path: &Path) {
    use std::os::unix::fs::PermissionsExt;
    let _ = std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o700));
}

#[cfg(not(unix))]
fn restrict_dir(_path: &Path) {}

#[cfg(unix)]
fn write_private_file(path: &Path, data: &[u8]) -> std::io::Result<()> {
    use std::io::Write;
    use std::os::unix::fs::OpenOptionsExt;
    let mut file = std::fs::OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(true)
        .mode(0o600)
        .open(path)?;
    file.write_all(data)?;
    file.sync_all()?;
    Ok(())
}

#[cfg(not(unix))]
fn write_private_file(path: &Path, data: &[u8]) -> std::io::Result<()> {
    std::fs::write(path, data)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn settings_from_json_applies_clamping_and_defaults() {
        let parsed = Settings::from_json(&json!({
            "api_base_url": "https://demo.example.test/api/v1",
            "web_url": "https://demo.example.test",
            "appearance": "dark",
            "notifications_enabled": false,
            "default_backend": "pi",
            "window_width": 200,
            "window_height": 99999,
            "window_maximized": true,
            "sidebar_visible": false
        }));
        assert_eq!(parsed.stored_api_base_url(), "https://demo.example.test/api/v1");
        assert_eq!(parsed.stored_web_url(), "https://demo.example.test");
        assert_eq!(parsed.appearance, Appearance::Dark);
        assert!(!parsed.notifications_enabled);
        assert_eq!(parsed.default_backend, "pi");
        assert_eq!(parsed.window_width, MIN_WINDOW_WIDTH);
        assert_eq!(parsed.window_height, 2160);
        assert!(parsed.window_maximized);
        assert!(!parsed.sidebar_visible);
        // 旧配置文件没有 `clean_shutdown`：按「上次正常退出」处理。
        assert!(parsed.clean_shutdown);
    }

    #[test]
    fn settings_clean_shutdown_parses_false() {
        let parsed = Settings::from_json(&json!({ "clean_shutdown": false }));
        assert!(!parsed.clean_shutdown);
    }

    #[test]
    fn appearance_parses_case_insensitively() {
        assert_eq!(Appearance::parse("LIGHT"), Appearance::Light);
        assert_eq!(Appearance::parse(" dark "), Appearance::Dark);
        assert_eq!(Appearance::parse("unknown"), Appearance::System);
    }

    #[test]
    fn sidebar_persist_needed_only_in_wide_layout() {
        assert!(sidebar_persist_needed(false, true, false));
        assert!(sidebar_persist_needed(false, false, true));
        assert!(!sidebar_persist_needed(false, true, true));
        assert!(!sidebar_persist_needed(true, true, false));
        assert!(!sidebar_persist_needed(true, false, true));
        // 并排布局且与偏好一致、以及折叠态下任何组合都不落盘（UX-210c）。
        assert!(!sidebar_persist_needed(false, false, false));
        assert!(!sidebar_persist_needed(true, false, false));
        assert!(!sidebar_persist_needed(true, true, true));
    }
}
