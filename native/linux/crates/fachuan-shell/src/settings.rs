//! Device settings persisted at `$XDG_CONFIG_HOME/top.xlaw.fachuan/settings.json`
//! (fallback `~/.config/top.xlaw.fachuan/settings.json`) using atomic private
//! writes (`0600`).
//!
//! `FACHUAN_API_BASE_URL` / `FACHUAN_WEB_URL` override the persisted URLs for the
//! running process only; the override values are never written back to disk.
//!
//! C-03 / C-05：默认指向生产 HTTPS 部署（`https://app.xlaw.top`），本机开发栈只在显式
//! `FACHUAN_DEBUG_LOCAL=1` 或 Debug 构建下生效；环境变量 / 历史地址与设置页保存全部走
//! `fachuan_core::validate_deployment_url`（仅 https 或回环 http、拒 userinfo/query/fragment）。

use std::path::{Path, PathBuf};

use fachuan_core::{
    debug_local_enabled, resolve_api_base_url, resolve_web_url, validate_deployment_url,
    DeploymentUrlIssue, LOCAL_API_BASE_URL, LOCAL_WEB_URL, PRODUCTION_API_BASE_URL,
    PRODUCTION_WEB_URL,
};
use serde_json::{json, Value};

/// 生产 HTTPS 默认（Release）。本机开发栈 `http://127.0.0.1:8002/api/v1` 仅在
/// `debug_local_enabled` 为真时作默认值，见 `Settings::from_json`。
pub const DEFAULT_API_BASE_URL: &str = PRODUCTION_API_BASE_URL;
pub const DEFAULT_WEB_URL: &str = PRODUCTION_WEB_URL;
pub const DEFAULT_WINDOW_WIDTH: i32 = 1280;
pub const DEFAULT_WINDOW_HEIGHT: i32 = 840;
pub const MIN_WINDOW_WIDTH: i32 = 640;
pub const MIN_WINDOW_HEIGHT: i32 = 580;
/// 窄窗断点宽度（单位 sp）：窗口宽度 ≤ 此值时侧栏自动折叠为覆盖层（UX-210）。
/// 与 `app.rs` 里的 `AdwBreakpoint` 条件同源，避免两处字面量漂移。
pub const NARROW_BREAKPOINT_WIDTH: u32 = 700;

/// 应用内界面字号倍率（对齐 macOS `FachuanTextScale`）：默认 1.0 与既有界面一致，
/// 1.0 落在 0.1 步进网格上；纯函数供设置页按钮、样式表生成与单测共用。
pub mod text_scale {
    /// 默认倍率（100%）。
    pub const DEFAULT: f64 = 1.0;
    /// 用户可调区间：下限 0.9 保住最小字号不跌破可读基线。
    pub const MIN: f64 = 0.9;
    /// 用户可调区间上限。
    pub const MAX: f64 = 1.6;
    /// 防御性 clamp 下限（吸收越界持久化值 / NaN）。
    pub const CLAMP_MIN: f64 = 0.85;
    /// 防御性 clamp 上限。
    pub const CLAMP_MAX: f64 = 1.65;
    /// 步进：−/+ 每次 0.1。
    pub const STEP: f64 = 0.1;

    /// 持久化值入界；非有限值（NaN / inf）回落默认。
    pub fn clamped(value: f64) -> f64 {
        if !value.is_finite() {
            return DEFAULT;
        }
        value.clamp(CLAMP_MIN, CLAMP_MAX)
    }

    /// 步进后吸附到 0.1 网格并钳在用户可调区间（对齐 Apple `stepped(_:by:)`）。
    pub fn stepped(value: f64, delta: f64) -> f64 {
        if !value.is_finite() || !delta.is_finite() {
            return DEFAULT;
        }
        let snapped = ((value + delta) / STEP).round() * STEP;
        snapped.clamp(MIN, MAX)
    }

    /// 百分比整数显示（1.0 → 100，1.6 → 160）。
    pub fn percent(value: f64) -> i32 {
        (value * 100.0).round() as i32
    }

    /// 是否就是默认倍率（步进后的浮点误差内）。
    pub fn is_default(value: f64) -> bool {
        (value - DEFAULT).abs() < 0.001
    }
}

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
    /// 应用内界面字号倍率（对齐 macOS `FachuanTextScale`，见 [`text_scale`]）。
    pub text_scale: f64,
    /// 上次会话是否正常退出：启动时置 false，窗口正常关闭时置 true。
    /// 进程被强杀 / 崩溃时该值会停留在 false。
    pub clean_shutdown: bool,
    pub api_base_from_env: bool,
    pub web_url_from_env: bool,
    /// 启动时 Web 地址网关校验失败的原因（fail-closed：不创建 Web tab、不注入 token）。
    /// 原始输入保留在 `web_url`（供设置页显示并修正）。
    pub web_url_issue: Option<String>,
    /// 启动时 API 地址被拒绝（环境变量 / 历史值非法被忽略）的原因，供界面显式提示。
    pub api_base_issue: Option<String>,
    stored_api_base_url: String,
    stored_web_url: String,
}

/// 「恢复默认设置」的 6 项目标值（见 `Settings::reset_defaults`）。
///
/// `text_scale` 是 `f64`，所以这里只派生 `PartialEq`（不再有 `Eq`）。
#[derive(Clone, Debug, PartialEq)]
pub struct ResetDefaults {
    pub appearance: Appearance,
    pub notifications_enabled: bool,
    pub default_backend: String,
    pub text_scale: f64,
    pub stored_api_base_url: String,
    pub stored_web_url: String,
}

impl Settings {
    pub fn load() -> Self {
        let stored = read_settings_file();
        Self::from_json(&stored)
    }

    fn from_json(stored: &Value) -> Self {
        Self::from_json_with_env(stored, |key| std::env::var(key).ok(), debug_local_default())
    }

    /// 纯函数入口：环境变量由调用方注入（便于单测，不依赖进程环境）。
    fn from_json_with_env(
        stored: &Value,
        env: impl Fn(&str) -> Option<String>,
        debug_local: bool,
    ) -> Self {
        let stored_raw_api = stored
            .get("api_base_url")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|value| !value.is_empty());
        let stored_raw_web = stored
            .get("web_url")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|value| !value.is_empty());
        // 历史/手改的非法地址不参与默认回填：stored_* 只有通过校验才保留，否则落回默认。
        let stored_api_base_url = stored_raw_api
            .filter(|raw| validate_deployment_url(raw).is_ok())
            .map(str::to_string)
            .unwrap_or_else(|| default_api_base_url(debug_local));
        // Web 地址非法时保留原始输入（fail-closed，不回退默认），由 resolve_web_url 产出 issue。
        let stored_web_url = stored_raw_web
            .map(str::to_string)
            .unwrap_or_else(|| default_web_url(debug_local));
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
        // 旧配置文件没有 `text_scale`：按默认 1.0；越界/手改值走 clamp 入界。
        let text_scale = stored
            .get("text_scale")
            .and_then(Value::as_f64)
            .map(text_scale::clamped)
            .unwrap_or(text_scale::DEFAULT);

        let env_api = env("FACHUAN_API_BASE_URL")
            .map(|value| value.trim().to_string())
            .filter(|value| !value.is_empty());
        let env_web = env("FACHUAN_WEB_URL")
            .map(|value| value.trim().to_string())
            .filter(|value| !value.is_empty());

        // API 地址：合法 env > 合法历史/默认（invalid override 被忽略并报原因，绝不用于请求）。
        let api_resolution = resolve_api_base_url(env_api.as_deref(), stored_raw_api, debug_local);
        let api_base_issue = if api_resolution.from_env {
            None
        } else {
            env_api
                .as_deref()
                .and_then(|raw| validate_deployment_url(raw).err())
                .map(|issue| format!("FACHUAN_API_BASE_URL 无效（已忽略）：{}", issue.message()))
                .or_else(|| {
                    stored_raw_api
                        .and_then(|raw| validate_deployment_url(raw).err())
                        .map(|issue| {
                            format!("已保存的服务器地址无效（已忽略）：{}", issue.message())
                        })
                })
        };

        // Web 地址：非法 env / 历史值 fail-closed（url=None，不建 Web tab、不注入 token）；
        // 保留原始输入供设置页显示与修正。
        let web_resolution = resolve_web_url(env_web.as_deref(), stored_raw_web, debug_local);
        let web_from_env = web_resolution.url.is_some() && web_resolution.from_env;
        let (web_url, web_url_issue) = match web_resolution.url {
            Some(valid) => (valid, None),
            None => (
                env_web
                    .clone()
                    .or_else(|| stored_raw_web.map(str::to_string))
                    .unwrap_or_default(),
                Some(
                    web_resolution
                        .issue
                        .map(|issue| issue.message())
                        .unwrap_or_else(|| "Web 地址无效".to_string()),
                ),
            ),
        };

        Self {
            api_base_url: api_resolution.url,
            web_url,
            appearance,
            notifications_enabled,
            default_backend,
            window_width,
            window_height,
            window_maximized,
            sidebar_visible,
            text_scale,
            clean_shutdown,
            api_base_from_env: api_resolution.from_env,
            web_url_from_env: web_from_env,
            web_url_issue,
            api_base_issue,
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

    /// 校验并保存 API 地址（C-05：非法输入 fail-closed，不覆盖已存值）。
    pub fn set_stored_api_base_url(&mut self, value: &str) -> Result<(), DeploymentUrlIssue> {
        let normalized = validate_deployment_url(value)?;
        self.stored_api_base_url = normalized.clone();
        if !self.api_base_from_env {
            self.api_base_url = normalized;
        }
        self.api_base_issue = None;
        Ok(())
    }

    /// 校验并保存 Web 地址（C-05：非法输入 fail-closed，不覆盖已存值）。
    pub fn set_stored_web_url(&mut self, value: &str) -> Result<(), DeploymentUrlIssue> {
        let normalized = validate_deployment_url(value)?;
        self.stored_web_url = normalized.clone();
        if !self.web_url_from_env {
            self.web_url = normalized;
        }
        self.web_url_issue = None;
        Ok(())
    }

    /// 「恢复默认设置」的目标值（纯函数，便于单测）：设置页里用户可改的 6 项回到默认——
    /// 外观跟随系统、通知开启、默认后端留空（自动）、界面字号 100%、两个已存地址回到默认部署地址。
    /// 窗口尺寸/最大化/侧栏可见等非设置页项不参与重置（R1 P2④）。
    pub fn reset_defaults() -> ResetDefaults {
        ResetDefaults {
            appearance: Appearance::System,
            notifications_enabled: true,
            default_backend: String::new(),
            text_scale: text_scale::DEFAULT,
            stored_api_base_url: default_api_base_url(debug_local_default()),
            stored_web_url: default_web_url(debug_local_default()),
        }
    }

    /// 应用「恢复默认」：只改设置页可改的 6 项；环境变量覆盖的**生效**地址不被覆盖
    ///（只重置 `stored_*`，下次无 env 时生效）；清掉 URL 校验 issue。返回是否真的发生了变化。
    pub fn apply_reset_defaults(&mut self, defaults: &ResetDefaults) -> bool {
        let mut changed = false;
        if self.appearance != defaults.appearance {
            self.appearance = defaults.appearance;
            changed = true;
        }
        if self.notifications_enabled != defaults.notifications_enabled {
            self.notifications_enabled = defaults.notifications_enabled;
            changed = true;
        }
        if self.default_backend != defaults.default_backend {
            self.default_backend = defaults.default_backend.clone();
            changed = true;
        }
        if self.text_scale != defaults.text_scale {
            self.text_scale = defaults.text_scale;
            changed = true;
        }
        if self.stored_api_base_url != defaults.stored_api_base_url
            || self.api_base_issue.is_some()
        {
            if self.set_stored_api_base_url(&defaults.stored_api_base_url).is_ok() {
                changed = true;
            }
        }
        if self.stored_web_url != defaults.stored_web_url || self.web_url_issue.is_some() {
            if self.set_stored_web_url(&defaults.stored_web_url).is_ok() {
                changed = true;
            }
        }
        changed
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
            "text_scale": self.text_scale,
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

/// Debug 构建或显式 `FACHUAN_DEBUG_LOCAL=1` 才默认本机开发栈；Release 默认生产 HTTPS。
fn debug_local_default() -> bool {
    debug_local_enabled(
        std::env::var("FACHUAN_DEBUG_LOCAL").ok().as_deref(),
        cfg!(debug_assertions),
    )
}

fn default_api_base_url(debug_local: bool) -> String {
    if debug_local {
        LOCAL_API_BASE_URL
    } else {
        DEFAULT_API_BASE_URL
    }
    .to_string()
}

fn default_web_url(debug_local: bool) -> String {
    if debug_local {
        LOCAL_WEB_URL
    } else {
        DEFAULT_WEB_URL
    }
    .to_string()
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
        let parsed = Settings::from_json_with_env(
            &json!({
                "api_base_url": "https://demo.example.test/api/v1",
                "web_url": "https://demo.example.test",
                "appearance": "dark",
                "notifications_enabled": false,
                "default_backend": "pi",
                "window_width": 200,
                "window_height": 99999,
                "window_maximized": true,
                "sidebar_visible": false
            }),
            |_| None,
            false,
        );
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
        let parsed = Settings::from_json_with_env(&json!({ "clean_shutdown": false }), |_| None, false);
        assert!(!parsed.clean_shutdown);
    }

    #[test]
    fn release_defaults_to_production_https_and_local_only_with_debug_local() {
        let release =
            Settings::from_json_with_env(&json!({}), |_| None, false);
        assert_eq!(release.api_base_url, "https://app.xlaw.top/api/v1");
        assert_eq!(release.web_url, "https://app.xlaw.top");
        assert_eq!(release.stored_api_base_url(), "https://app.xlaw.top/api/v1");
        assert_eq!(release.stored_web_url(), "https://app.xlaw.top");
        assert!(release.api_base_issue.is_none());
        assert!(release.web_url_issue.is_none());
        assert!(!release.api_base_from_env);

        let local = Settings::from_json_with_env(&json!({}), |_| None, true);
        assert_eq!(local.api_base_url, "http://127.0.0.1:8002/api/v1");
        assert_eq!(local.web_url, "http://127.0.0.1:5090");
    }

    #[test]
    fn invalid_stored_urls_are_rejected_fail_closed() {
        // 历史/手改的明文公网 API 地址被忽略 → 回落生产 HTTPS（绝不用于请求）。
        let parsed = Settings::from_json_with_env(
            &json!({
                "api_base_url": "http://192.168.1.5:8002/api/v1",
                "web_url": "http://attacker.example"
            }),
            |_| None,
            false,
        );
        assert_eq!(parsed.api_base_url, "https://app.xlaw.top/api/v1");
        assert_eq!(parsed.stored_api_base_url(), "https://app.xlaw.top/api/v1");
        assert!(parsed.api_base_issue.is_some());
        // Web 地址 fail-closed：保留原始输入与 issue（不建 Web tab、不注入 token）。
        assert_eq!(parsed.web_url, "http://attacker.example");
        assert!(parsed.web_url_issue.is_some());
        assert_eq!(parsed.stored_web_url(), "http://attacker.example");
    }

    #[test]
    fn invalid_env_overrides_do_not_win_over_safe_defaults() {
        let parsed = Settings::from_json_with_env(
            &json!({}),
            |key| match key {
                "FACHUAN_API_BASE_URL" => Some("http://10.0.0.5:8002/api/v1".to_string()),
                "FACHUAN_WEB_URL" => Some("http://attacker.example".to_string()),
                _ => None,
            },
            false,
        );
        assert_eq!(parsed.api_base_url, "https://app.xlaw.top/api/v1");
        assert!(!parsed.api_base_from_env);
        assert!(parsed.api_base_issue.is_some());
        assert_eq!(parsed.web_url, "http://attacker.example");
        assert!(parsed.web_url_issue.is_some());
        assert!(!parsed.web_url_from_env);
    }

    #[test]
    fn valid_env_overrides_are_used_and_never_persisted() {
        let parsed = Settings::from_json_with_env(
            &json!({}),
            |key| match key {
                "FACHUAN_API_BASE_URL" => Some("https://staging.example.test/api/v1".to_string()),
                "FACHUAN_WEB_URL" => Some("https://staging.example.test/".to_string()),
                _ => None,
            },
            false,
        );
        assert_eq!(parsed.api_base_url, "https://staging.example.test/api/v1");
        assert_eq!(parsed.web_url, "https://staging.example.test");
        assert!(parsed.api_base_from_env);
        assert!(parsed.web_url_from_env);
        assert!(parsed.api_base_issue.is_none());
        assert!(parsed.web_url_issue.is_none());
        // 不写回存储值（仍为默认）。
        assert_eq!(parsed.stored_api_base_url(), "https://app.xlaw.top/api/v1");
        assert_eq!(parsed.stored_web_url(), "https://app.xlaw.top");
    }

    #[test]
    fn setters_validate_and_reject_plaintext_non_loopback() {
        let mut settings = Settings::from_json_with_env(&json!({}), |_| None, false);
        let before_api = settings.stored_api_base_url().to_string();
        let before_web = settings.stored_web_url().to_string();

        let api_err = settings.set_stored_api_base_url("http://192.168.1.5:8002/api/v1");
        assert!(api_err.is_err());
        assert_eq!(settings.stored_api_base_url(), before_api);
        assert_eq!(settings.api_base_url, before_api);

        let web_err = settings.set_stored_web_url("http://attacker.example");
        assert!(web_err.is_err());
        assert_eq!(settings.stored_web_url(), before_web);

        // 合法 https 与回环 http 放行并归一化（去尾斜杠）。
        assert!(settings.set_stored_api_base_url("https://api.example.test/api/v1/").is_ok());
        assert_eq!(settings.stored_api_base_url(), "https://api.example.test/api/v1");
        assert_eq!(settings.api_base_url, "https://api.example.test/api/v1");
        assert!(settings.set_stored_web_url("http://127.0.0.1:5090/").is_ok());
        assert_eq!(settings.stored_web_url(), "http://127.0.0.1:5090");
        assert_eq!(settings.web_url, "http://127.0.0.1:5090");
        assert!(settings.web_url_issue.is_none());
    }

    #[test]
    fn appearance_parses_case_insensitively() {
        assert_eq!(Appearance::parse("LIGHT"), Appearance::Light);
        assert_eq!(Appearance::parse(" dark "), Appearance::Dark);
        assert_eq!(Appearance::parse("unknown"), Appearance::System);
    }

    /// 「恢复默认」：6 项回到默认，窗口/侧栏/退出标记不动；再点一次返回未变化（幂等）。
    #[test]
    fn apply_reset_defaults_resets_only_settings_page_fields() {
        let mut settings = Settings::from_json_with_env(
            &json!({
                "appearance": "dark",
                "notifications_enabled": false,
                "default_backend": "pi",
                "text_scale": 1.4,
                "window_width": 1600,
                "window_height": 1000,
                "window_maximized": true,
                "sidebar_visible": false,
                "clean_shutdown": false
            }),
            |_| None,
            true,
        );
        assert!(settings.set_stored_api_base_url("https://staging.example.test/api/v1").is_ok());
        assert!(settings.set_stored_web_url("https://staging.example.test").is_ok());

        let defaults = Settings::reset_defaults();
        assert!(settings.apply_reset_defaults(&defaults));
        assert_eq!(settings.appearance, Appearance::System);
        assert!(settings.notifications_enabled);
        assert_eq!(settings.default_backend, "");
        assert_eq!(settings.text_scale, text_scale::DEFAULT);
        assert_eq!(settings.stored_api_base_url(), defaults.stored_api_base_url);
        assert_eq!(settings.stored_web_url(), defaults.stored_web_url);
        assert!(settings.api_base_issue.is_none());
        assert!(settings.web_url_issue.is_none());
        // 非设置页项保持原样。
        assert_eq!(settings.window_width, 1600);
        assert_eq!(settings.window_height, 1000);
        assert!(settings.window_maximized);
        assert!(!settings.sidebar_visible);
        assert!(!settings.clean_shutdown);
        // 幂等：已经是默认值后再点不报变化。
        assert!(!settings.apply_reset_defaults(&defaults));
    }

    /// 环境变量覆盖下恢复默认：只重置 stored_*，生效地址仍由 env 决定（不被打回默认）。
    #[test]
    fn reset_defaults_does_not_override_effective_env_urls() {
        let mut settings = Settings::from_json_with_env(
            &json!({ "api_base_url": "https://staging.example.test/api/v1" }),
            |key| match key {
                "FACHUAN_API_BASE_URL" => Some("https://env.example.test/api/v1".to_string()),
                "FACHUAN_WEB_URL" => Some("https://env.example.test".to_string()),
                _ => None,
            },
            false,
        );
        let defaults = Settings::reset_defaults();
        assert!(settings.apply_reset_defaults(&defaults));
        assert_eq!(settings.stored_api_base_url(), defaults.stored_api_base_url);
        assert_eq!(settings.stored_web_url(), defaults.stored_web_url);
        assert_eq!(settings.api_base_url, "https://env.example.test/api/v1");
        assert_eq!(settings.web_url, "https://env.example.test");
    }

    /// 非法历史 Web 地址（fail-closed 带 issue）也能被「恢复默认」修好并清掉 issue。
    #[test]
    fn reset_defaults_clears_url_issues_from_invalid_stored_values() {
        let mut settings = Settings::from_json_with_env(
            &json!({ "web_url": "http://attacker.example" }),
            |_| None,
            false,
        );
        assert!(settings.web_url_issue.is_some());
        let defaults = Settings::reset_defaults();
        assert!(settings.apply_reset_defaults(&defaults));
        assert!(settings.web_url_issue.is_none());
        assert_eq!(settings.web_url, defaults.stored_web_url);
    }

    /// 字号纯函数与 Apple `FachuanTextScale` 同契约：默认 1.0、可调 0.9..1.6、
    /// clamp 0.85..1.65、步进 0.1、百分比与默认判定。
    #[test]
    fn text_scale_helpers_mirror_apple_fachuan_text_scale() {
        assert_eq!(text_scale::DEFAULT, 1.0);
        assert_eq!((text_scale::MIN, text_scale::MAX), (0.9, 1.6));
        assert_eq!((text_scale::CLAMP_MIN, text_scale::CLAMP_MAX), (0.85, 1.65));
        assert_eq!(text_scale::STEP, 0.1);

        // clamped：越界入界，NaN / inf 回落默认。
        assert_eq!(text_scale::clamped(3.0), 1.65);
        assert_eq!(text_scale::clamped(0.1), 0.85);
        assert_eq!(text_scale::clamped(f64::NAN), 1.0);
        assert_eq!(text_scale::clamped(f64::INFINITY), 1.0);
        assert_eq!(text_scale::clamped(1.3), 1.3);

        // stepped：吸附到 0.1 网格并钳在可调区间（不回落到 1.65 / 0.85）。
        assert!((text_scale::stepped(1.0, 0.1) - 1.1).abs() < 1e-9);
        assert!((text_scale::stepped(1.3, -0.1) - 1.2).abs() < 1e-9);
        assert_eq!(text_scale::stepped(1.6, 0.1), 1.6);
        assert_eq!(text_scale::stepped(0.9, -0.1), 0.9);
        assert_eq!(text_scale::stepped(f64::NAN, 0.1), 1.0);

        // 逐次步进仍在网格上，且从 0.9 走到 1.0 会被认作默认。
        let mut value = text_scale::DEFAULT;
        for _ in 0..6 {
            value = text_scale::stepped(value, text_scale::STEP);
        }
        assert_eq!(text_scale::percent(value), 160);
        assert!(!text_scale::is_default(value));
        assert!(text_scale::is_default(text_scale::stepped(0.9, 0.1)));

        assert_eq!(text_scale::percent(1.0), 100);
        assert_eq!(text_scale::percent(1.25), 125);
        assert_eq!(text_scale::percent(0.9), 90);
    }

    /// `text_scale` 持久化：缺省 1.0；字节越界走 clamp；旧配置（无该键）不报错。
    #[test]
    fn settings_text_scale_defaults_and_clamps_from_json() {
        let default = Settings::from_json_with_env(&json!({}), |_| None, false);
        assert_eq!(default.text_scale, 1.0);

        let stored = Settings::from_json_with_env(&json!({ "text_scale": 1.3 }), |_| None, false);
        assert_eq!(stored.text_scale, 1.3);

        let too_big = Settings::from_json_with_env(&json!({ "text_scale": 9.0 }), |_| None, false);
        assert_eq!(too_big.text_scale, text_scale::CLAMP_MAX);

        let too_small = Settings::from_json_with_env(&json!({ "text_scale": 0.2 }), |_| None, false);
        assert_eq!(too_small.text_scale, text_scale::CLAMP_MIN);

        // 非数字（如旧版手写的字符串）回落默认。
        let malformed = Settings::from_json_with_env(&json!({ "text_scale": "big" }), |_| None, false);
        assert_eq!(malformed.text_scale, 1.0);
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
