//! Shared deployment URL validation / defaults (C-03 / C-05).
//!
//! Mirrors the Apple `DeploymentURLValidator` and Windows `DeploymentUrl` rules so every native
//! client enforces the same policy:
//! - only `http` / `https` schemes;
//! - no userinfo, query or fragment;
//! - non-loopback hosts must use `https` (plaintext `http` only for 127.0.0.1 / localhost / ::1);
//! - Release defaults to the production HTTPS deployment; the local dev stack is opt-in via
//!   `FACHUAN_DEBUG_LOCAL=1` or a debug build.

use std::fmt;

use url::Url;

pub const PRODUCTION_API_BASE_URL: &str = "https://app.xlaw.top/api/v1";
pub const PRODUCTION_WEB_URL: &str = "https://app.xlaw.top";
pub const LOCAL_API_BASE_URL: &str = "http://127.0.0.1:8002/api/v1";
pub const LOCAL_WEB_URL: &str = "http://127.0.0.1:5090";

/// Validation failure reason; each message names an actionable fix and never echoes the raw input.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum DeploymentUrlIssue {
    Empty,
    Malformed,
    UnsupportedScheme(String),
    MissingHost,
    CredentialsNotAllowed,
    QueryOrFragmentNotAllowed,
    InvalidPort,
    PlaintextHttpNotAllowed,
}

impl DeploymentUrlIssue {
    pub fn message(&self) -> String {
        match self {
            Self::Empty => "地址不能为空".to_string(),
            Self::Malformed => "地址格式不正确，示例：https://app.xlaw.top/api/v1".to_string(),
            Self::UnsupportedScheme(scheme) if scheme.is_empty() => {
                "只支持 http / https，当前是 空 scheme".to_string()
            }
            Self::UnsupportedScheme(scheme) => {
                format!("只支持 http / https，当前是 {scheme}://")
            }
            Self::MissingHost => "缺少主机名".to_string(),
            Self::CredentialsNotAllowed => "地址里不能包含用户名或密码".to_string(),
            Self::QueryOrFragmentNotAllowed => {
                "地址里不能包含 ? 查询参数或 # 锚点".to_string()
            }
            Self::InvalidPort => "端口无效（需在 1–65535 之间）".to_string(),
            Self::PlaintextHttpNotAllowed => {
                "非本机地址必须使用 https；本机联调仅允许 127.0.0.1 / localhost / ::1".to_string()
            }
        }
    }
}

impl fmt::Display for DeploymentUrlIssue {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.message())
    }
}

impl std::error::Error for DeploymentUrlIssue {}

/// True only for the explicit loopback aliases (IPv4 / localhost / IPv6).
pub fn is_loopback_host(host: &str) -> bool {
    matches!(
        host.to_ascii_lowercase().as_str(),
        "127.0.0.1" | "localhost" | "::1" | "[::1]"
    )
}

/// Validates and normalizes a deployment URL. Returns the normalized string (lowercase
/// scheme/host, no trailing slash) or the first failing rule.
pub fn validate_deployment_url(raw: &str) -> Result<String, DeploymentUrlIssue> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return Err(DeploymentUrlIssue::Empty);
    }
    if trimmed.chars().any(|c| c.is_whitespace() || c.is_control()) {
        return Err(DeploymentUrlIssue::Malformed);
    }
    let url = Url::parse(trimmed).map_err(|_| DeploymentUrlIssue::Malformed)?;
    let scheme = url.scheme().to_ascii_lowercase();
    if scheme != "http" && scheme != "https" {
        return Err(DeploymentUrlIssue::UnsupportedScheme(scheme));
    }
    if !url.username().is_empty() || url.password().is_some() {
        return Err(DeploymentUrlIssue::CredentialsNotAllowed);
    }
    if url.query().is_some() || url.fragment().is_some() {
        return Err(DeploymentUrlIssue::QueryOrFragmentNotAllowed);
    }
    let host = url.host_str().unwrap_or("");
    if host.is_empty() {
        return Err(DeploymentUrlIssue::MissingHost);
    }
    if matches!(url.port(), Some(0)) {
        return Err(DeploymentUrlIssue::InvalidPort);
    }
    if scheme == "http" && !is_loopback_host(host) {
        return Err(DeploymentUrlIssue::PlaintextHttpNotAllowed);
    }
    let mut normalized = url.to_string();
    while normalized.ends_with('/') {
        normalized.pop();
    }
    Ok(normalized)
}

/// Local dev stack is only enabled by an explicit `FACHUAN_DEBUG_LOCAL=1` or a debug build.
pub fn debug_local_enabled(env_flag: Option<&str>, debug_build: bool) -> bool {
    debug_build || env_flag.map(|value| value.trim() == "1").unwrap_or(false)
}

/// Result of resolving the effective API base URL at startup.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ResolvedApiBaseUrl {
    /// Always a validated URL: invalid overrides are ignored (never used).
    pub url: String,
    pub from_env: bool,
}

/// Effective API base URL: valid env override > valid stored value > production HTTPS default
/// (or the local dev stack when `debug_local` is on). Invalid overrides are rejected, not used.
pub fn resolve_api_base_url(
    env_api: Option<&str>,
    stored: Option<&str>,
    debug_local: bool,
) -> ResolvedApiBaseUrl {
    let default = if debug_local {
        LOCAL_API_BASE_URL
    } else {
        PRODUCTION_API_BASE_URL
    };
    if let Some(raw) = env_api.map(str::trim).filter(|value| !value.is_empty()) {
        if let Ok(valid) = validate_deployment_url(raw) {
            return ResolvedApiBaseUrl {
                url: valid,
                from_env: true,
            };
        }
    }
    let fallback = stored
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .and_then(|raw| validate_deployment_url(raw).ok())
        .unwrap_or_else(|| default.to_string());
    ResolvedApiBaseUrl {
        url: fallback,
        from_env: false,
    }
}

/// Effective Web entry URL: `None` means fail-closed (do not create the Web tab / inject tokens)
/// with the accompanying issue; an invalid stored/env value never falls back to another origin.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ResolvedWebUrl {
    pub url: Option<String>,
    pub from_env: bool,
    pub issue: Option<DeploymentUrlIssue>,
}

pub fn resolve_web_url(
    env_web: Option<&str>,
    stored: Option<&str>,
    debug_local: bool,
) -> ResolvedWebUrl {
    if let Some(raw) = env_web.map(str::trim).filter(|value| !value.is_empty()) {
        return match validate_deployment_url(raw) {
            Ok(valid) => ResolvedWebUrl {
                url: Some(valid),
                from_env: true,
                issue: None,
            },
            Err(issue) => ResolvedWebUrl {
                url: None,
                from_env: false,
                issue: Some(issue),
            },
        };
    }
    if let Some(raw) = stored.map(str::trim).filter(|value| !value.is_empty()) {
        return match validate_deployment_url(raw) {
            Ok(valid) => ResolvedWebUrl {
                url: Some(valid),
                from_env: false,
                issue: None,
            },
            Err(issue) => ResolvedWebUrl {
                url: None,
                from_env: false,
                issue: Some(issue),
            },
        };
    }
    ResolvedWebUrl {
        url: Some(if debug_local {
            LOCAL_WEB_URL.to_string()
        } else {
            PRODUCTION_WEB_URL.to_string()
        }),
        from_env: false,
        issue: None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accepts_https_and_loopback_http_only() {
        assert_eq!(
            validate_deployment_url("  https://app.xlaw.top/api/v1  ").unwrap(),
            "https://app.xlaw.top/api/v1"
        );
        assert_eq!(
            validate_deployment_url("HTTPS://APP.XLAW.TOP").unwrap(),
            "https://app.xlaw.top"
        );
        assert_eq!(
            validate_deployment_url("https://staging.example.test/api/v1/").unwrap(),
            "https://staging.example.test/api/v1"
        );
        for loopback in [
            "http://127.0.0.1:8002/api/v1",
            "http://localhost:5090",
            "http://[::1]:5090",
        ] {
            assert_eq!(validate_deployment_url(loopback).unwrap(), loopback);
        }
    }

    #[test]
    fn rejects_plaintext_to_non_loopback_and_malformed_urls() {
        assert_eq!(
            validate_deployment_url("http://192.168.1.5:8002/api/v1"),
            Err(DeploymentUrlIssue::PlaintextHttpNotAllowed)
        );
        assert_eq!(
            validate_deployment_url("http://app.xlaw.top/api/v1"),
            Err(DeploymentUrlIssue::PlaintextHttpNotAllowed)
        );
        assert_eq!(
            validate_deployment_url("http://127.0.0.1.evil.example/"),
            Err(DeploymentUrlIssue::PlaintextHttpNotAllowed)
        );
        assert_eq!(
            validate_deployment_url("https://user:pw@app.xlaw.top/api/v1"), // pragma: allowlist secret（测试 URL userinfo，非真实凭据）
            Err(DeploymentUrlIssue::CredentialsNotAllowed)
        );
        assert_eq!(
            validate_deployment_url("https://app.xlaw.top/api/v1?x=1"),
            Err(DeploymentUrlIssue::QueryOrFragmentNotAllowed)
        );
        assert_eq!(
            validate_deployment_url("https://app.xlaw.top/api/v1#frag"),
            Err(DeploymentUrlIssue::QueryOrFragmentNotAllowed)
        );
        assert_eq!(
            validate_deployment_url("ftp://app.xlaw.top"),
            Err(DeploymentUrlIssue::UnsupportedScheme("ftp".to_string()))
        );
        assert_eq!(
            validate_deployment_url("file:///tmp/x"),
            Err(DeploymentUrlIssue::UnsupportedScheme("file".to_string()))
        );
        assert_eq!(
            validate_deployment_url("not a url"),
            Err(DeploymentUrlIssue::Malformed)
        );
        assert_eq!(validate_deployment_url("   "), Err(DeploymentUrlIssue::Empty));
    }

    #[test]
    fn debug_local_flag_is_explicit_only() {
        assert!(debug_local_enabled(Some("1"), false));
        assert!(debug_local_enabled(None, true));
        assert!(!debug_local_enabled(Some("0"), false));
        assert!(!debug_local_enabled(None, false));
        assert!(!debug_local_enabled(Some(" true "), false));
    }

    #[test]
    fn api_base_resolution_prefers_valid_env_then_valid_stored_then_default() {
        let env = resolve_api_base_url(
            Some("https://api.example.test/api/v1"),
            Some("https://stored.example.test/api/v1"),
            false,
        );
        assert_eq!(env.url, "https://api.example.test/api/v1");
        assert!(env.from_env);

        // Invalid env override is ignored; valid stored value is used.
        let rejected_env = resolve_api_base_url(
            Some("http://192.168.1.5:8002/api/v1"),
            Some("https://stored.example.test/api/v1"),
            false,
        );
        assert_eq!(rejected_env.url, "https://stored.example.test/api/v1");
        assert!(!rejected_env.from_env);

        // Both invalid → production HTTPS by default, local stack only in debug-local.
        let prod = resolve_api_base_url(
            Some("http://192.168.1.5:8002/api/v1"),
            Some("http://evil.example/api/v1"),
            false,
        );
        assert_eq!(prod.url, PRODUCTION_API_BASE_URL);
        let local = resolve_api_base_url(None, None, true);
        assert_eq!(local.url, LOCAL_API_BASE_URL);
    }

    #[test]
    fn web_url_resolution_fails_closed_on_invalid_env_or_stored() {
        let prod = resolve_web_url(None, None, false);
        assert_eq!(prod.url.as_deref(), Some(PRODUCTION_WEB_URL));
        assert_eq!(prod.issue, None);

        let env = resolve_web_url(Some("https://web.example.test/"), Some("https://stored.example.test"), false);
        assert_eq!(env.url.as_deref(), Some("https://web.example.test"));
        assert!(env.from_env);

        // Invalid env fails closed even when a valid stored value exists (no silent origin switch).
        let bad_env = resolve_web_url(Some("http://attacker.example"), Some("https://stored.example.test"), false);
        assert_eq!(bad_env.url, None);
        assert_eq!(bad_env.issue, Some(DeploymentUrlIssue::PlaintextHttpNotAllowed));

        let bad_stored = resolve_web_url(None, Some("https://attacker.example?x=1"), false);
        assert_eq!(bad_stored.url, None);
        assert_eq!(bad_stored.issue, Some(DeploymentUrlIssue::QueryOrFragmentNotAllowed));

        let local = resolve_web_url(None, None, true);
        assert_eq!(local.url.as_deref(), Some(LOCAL_WEB_URL));
    }
}
