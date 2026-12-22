//! Device settings persisted at `$XDG_CONFIG_HOME/top.xlaw.fachuan/settings.json`
//! (fallback `~/.config/top.xlaw.fachuan/settings.json`).
//!
//! `FACHUAN_API_BASE_URL` / `FACHUAN_WEB_URL` override the persisted URLs for the
//! running process only; the override values are never written back to disk.

use std::path::PathBuf;

use serde_json::{json, Value};

pub const DEFAULT_API_BASE_URL: &str = "http://127.0.0.1:8002/api/v1";
pub const DEFAULT_WEB_URL: &str = "http://127.0.0.1:5090";

/// Root config directory for this app (`$XDG_CONFIG_HOME/top.xlaw.fachuan`).
pub fn config_dir() -> Option<PathBuf> {
    if let Some(xdg) = std::env::var_os("XDG_CONFIG_HOME").filter(|value| !value.is_empty()) {
        return Some(PathBuf::from(xdg).join("top.xlaw.fachuan"));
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

    #[allow(dead_code)]
    pub fn label(self) -> &'static str {
        match self {
            Appearance::System => "跟随系统",
            Appearance::Light => "浅色",
            Appearance::Dark => "深色",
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
    pub api_base_from_env: bool,
    pub web_url_from_env: bool,
    stored_api_base_url: String,
    stored_web_url: String,
}

impl Settings {
    pub fn load() -> Self {
        let stored = read_settings_file();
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
            api_base_from_env: env_api.is_some(),
            web_url_from_env: env_web.is_some(),
            stored_api_base_url,
            stored_web_url,
        }
    }

    /// Persisted API base URL (shown in the settings dialog when env overrides it).
    pub fn stored_api_base_url(&self) -> &str {
        &self.stored_api_base_url
    }

    pub fn stored_web_url(&self) -> &str {
        &self.stored_web_url
    }

    /// Record a new stored API base URL. Takes effect on the next launch.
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
        let payload = json!({
            "api_base_url": self.stored_api_base_url,
            "web_url": self.stored_web_url,
            "appearance": self.appearance.as_str(),
            "notifications_enabled": self.notifications_enabled,
            "default_backend": self.default_backend,
        });
        let path = dir.join("settings.json");
        if let Ok(text) = serde_json::to_string_pretty(&payload) {
            let _ = std::fs::write(path, text);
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
