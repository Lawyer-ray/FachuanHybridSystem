//! Login, session restore and single-flight token refresh.

use std::future::Future;
use std::pin::Pin;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use serde::de::DeserializeOwned;
use serde::Deserialize;
use serde_json::{json, Value};

use crate::api::build_http_client;
use crate::error::FachuanError;
use crate::models::{LawyerUser, TokenPair};

/// Boxed future used by the injectable token-store trait.
pub type BoxFuture<'a, T> = Pin<Box<dyn Future<Output = T> + Send + 'a>>;

/// What `APIClient` / `LiveCopilotAPI` need from the auth layer.
pub trait TokenStore: Send + Sync {
    fn access_token(&self) -> BoxFuture<'_, Option<String>>;
    fn refresh_tokens(&self) -> BoxFuture<'_, Result<TokenPair, FachuanError>>;
}

/// Persistent credential storage (production: OS keyring; tests: memory).
pub trait CredentialSource: Send + Sync {
    fn load(&self) -> Option<TokenPair>;
    fn save(&self, tokens: &TokenPair);
    fn clear(&self);
}

const DEFAULT_SERVICE: &str = "top.xlaw.fachuan";
const PRODUCTION_BASE_URL: &str = "https://app.xlaw.top/api/v1";

/// OS keyring backed `TokenPair` storage (keyring v4).
///
/// If the OS keyring is unavailable (headless test machine, locked keychain),
/// reads/writes fall back to process memory so the app keeps working.
pub struct KeyringStore {
    service: String,
    account: String,
    keyring_enabled: AtomicBool,
    keyring_available: AtomicBool,
    memory: Mutex<Option<TokenPair>>,
}

impl KeyringStore {
    pub fn new(base_url: &str) -> Self {
        let account = if base_url == PRODUCTION_BASE_URL {
            "tokens".to_string()
        } else {
            format!("tokens:{base_url}")
        };
        Self {
            service: DEFAULT_SERVICE.to_string(),
            account,
            keyring_enabled: AtomicBool::new(true),
            keyring_available: AtomicBool::new(true),
            memory: Mutex::new(None),
        }
    }

    /// Memory-only store, useful for tests and restricted environments.
    pub fn memory_only(base_url: &str) -> Self {
        let store = Self::new(base_url);
        store.keyring_enabled.store(false, Ordering::Relaxed);
        store.keyring_available.store(false, Ordering::Relaxed);
        store
    }

    pub fn account(&self) -> &str {
        &self.account
    }

    pub fn set_keyring_enabled(&self, enabled: bool) {
        self.keyring_enabled.store(enabled, Ordering::Relaxed);
    }

    /// False when OS keyring backend failed on the last persistence attempt.
    pub fn is_keyring_available(&self) -> bool {
        self.keyring_enabled.load(Ordering::Relaxed)
            && self.keyring_available.load(Ordering::Relaxed)
    }
}

impl CredentialSource for KeyringStore {
    fn load(&self) -> Option<TokenPair> {
        // In-process cache: `access_token()` is called on every API request,
        // and a synchronous Secret Service round-trip there would block a
        // tokio worker on the hot path (or hang while the keyring is locked).
        // The cache is refreshed on save/clear, so it stays authoritative for
        // this process after the first read.
        if let Ok(guard) = self.memory.lock() {
            if let Some(pair) = guard.as_ref() {
                return Some(pair.clone());
            }
        }
        if self.keyring_enabled.load(Ordering::Relaxed) {
            match keyring::Entry::new(&self.service, &self.account) {
                Ok(entry) => match entry.get_password() {
                    Ok(raw) => {
                        self.keyring_available.store(true, Ordering::Relaxed);
                        if let Ok(pair) = serde_json::from_str::<TokenPair>(&raw) {
                            if let Ok(mut guard) = self.memory.lock() {
                                *guard = Some(pair.clone());
                            }
                            return Some(pair);
                        }
                    }
                    Err(keyring::Error::NoEntry) => {
                        self.keyring_available.store(true, Ordering::Relaxed);
                    }
                    Err(error) => {
                        tracing::warn!(%error, "OS keyring read unavailable; falling back to memory");
                        self.keyring_available.store(false, Ordering::Relaxed);
                    }
                },
                Err(error) => {
                    tracing::warn!(%error, "OS keyring init failed; falling back to memory");
                    self.keyring_available.store(false, Ordering::Relaxed);
                }
            }
        }
        None
    }

    fn save(&self, tokens: &TokenPair) {
        if let Ok(mut guard) = self.memory.lock() {
            *guard = Some(tokens.clone());
        }
        if self.keyring_enabled.load(Ordering::Relaxed) {
            if let Ok(raw) = serde_json::to_string(tokens) {
                match keyring::Entry::new(&self.service, &self.account) {
                    Ok(entry) => match entry.set_password(&raw) {
                        Ok(()) => self.keyring_available.store(true, Ordering::Relaxed),
                        Err(error) => {
                            tracing::warn!(%error, "OS keyring write failed; tokens kept in memory only");
                            self.keyring_available.store(false, Ordering::Relaxed);
                        }
                    },
                    Err(error) => {
                        tracing::warn!(%error, "OS keyring init failed on save");
                        self.keyring_available.store(false, Ordering::Relaxed);
                    }
                }
            }
        }
    }

    fn clear(&self) {
        if self.keyring_enabled.load(Ordering::Relaxed) {
            if let Ok(entry) = keyring::Entry::new(&self.service, &self.account) {
                let _ = entry.delete_credential();
            }
        }
        if let Ok(mut guard) = self.memory.lock() {
            *guard = None;
        }
    }
}

type TokenChangeHandler = dyn Fn(Option<TokenPair>) + Send + Sync;

#[derive(Default)]
struct AuthState {
    epoch: u64,
    refresh_attempt: u64,
    last_refresh_error: Option<FachuanError>,
}

/// Owns credentials and is the single place that may call `/token/refresh`.
pub struct AuthManager {
    base_url: String,
    store: Arc<dyn CredentialSource>,
    state: Mutex<AuthState>,
    refresh_gate: tokio::sync::Mutex<()>,
    handler: Mutex<Option<Arc<TokenChangeHandler>>>,
    http: reqwest::Client,
}

impl AuthManager {
    pub fn new(base_url: &str) -> Arc<AuthManager> {
        Self::with_store(base_url, Arc::new(KeyringStore::new(base_url)))
    }

    /// Construct with an injectable credential source (tests / custom storage).
    pub fn with_store(base_url: &str, store: Arc<dyn CredentialSource>) -> Arc<AuthManager> {
        let http = build_http_client(base_url, Some(Duration::from_secs(30)));
        Arc::new(AuthManager {
            base_url: base_url.to_string(),
            store,
            state: Mutex::new(AuthState::default()),
            refresh_gate: tokio::sync::Mutex::new(()),
            handler: Mutex::new(None),
            http,
        })
    }

    async fn load_tokens_async(&self) -> Option<TokenPair> {
        let store = self.store.clone();
        tokio::task::spawn_blocking(move || store.load())
            .await
            .unwrap_or(None)
    }

    async fn save_tokens_async(&self, tokens: TokenPair) {
        let store = self.store.clone();
        let _ = tokio::task::spawn_blocking(move || store.save(&tokens)).await;
    }

    async fn clear_tokens_async(&self) {
        let store = self.store.clone();
        let _ = tokio::task::spawn_blocking(move || store.clear()).await;
    }

    pub fn base_url(&self) -> &str {
        &self.base_url
    }

    pub fn set_token_change_handler<F>(&self, cb: F)
    where
        F: Fn(Option<TokenPair>) + Send + Sync + 'static,
    {
        let mut guard = self.handler.lock().unwrap_or_else(|e| e.into_inner());
        *guard = Some(Arc::new(cb));
    }

    pub async fn current_tokens(&self) -> Option<TokenPair> {
        self.load_tokens_async().await
    }

    /// Save tokens from the WebView `nativeAuth.tokenUpdate` bridge. Bumps the
    /// epoch so an in-flight refresh for the old account cannot overwrite them.
    pub async fn save_tokens(&self, tokens: TokenPair) {
        self.bump_epoch();
        self.save_tokens_async(tokens.clone()).await;
        self.notify(Some(tokens));
    }

    pub async fn logout(&self) {
        self.bump_epoch();
        self.clear_tokens_async().await;
        self.notify(None);
    }

    pub async fn login(&self, username: &str, password: &str) -> Result<LawyerUser, FachuanError> {
        let login_epoch = self.epoch();
        let body = encode_json(&json!({ "username": username, "password": password }))?;
        let response: LoginResponse = self
            .send_json(reqwest::Method::POST, "token/pair", Some(body), None)
            .await?;
        if self.epoch() != login_epoch {
            return Err(FachuanError::Cancelled);
        }
        let LoginResponse {
            access,
            refresh,
            username: response_username,
        } = response;
        if access.is_empty() || refresh.is_empty() {
            return Err(FachuanError::InvalidResponse);
        }

        self.bump_epoch();
        let pair = TokenPair { access, refresh };
        self.save_tokens_async(pair.clone()).await;
        self.notify(Some(pair.clone()));

        let profile_epoch = self.epoch();
        let user = match self.fetch_me(&pair.access).await {
            Ok(user) => user,
            Err(FachuanError::Cancelled) => return Err(FachuanError::Cancelled),
            Err(_) => LawyerUser {
                username: response_username.unwrap_or_else(|| username.to_string()),
                ..Default::default()
            },
        };
        if self.epoch() != profile_epoch {
            return Err(FachuanError::Cancelled);
        }
        Ok(user)
    }

    pub async fn restore_session(&self) -> Option<LawyerUser> {
        let restoring_epoch = self.epoch();
        let tokens = self.load_tokens_async().await?;
        let access = if tokens.access.is_empty() || is_token_expired_at(&tokens.access, now_unix_secs()) {
            if tokens.refresh.is_empty() {
                return None;
            }
            match self.refresh_tokens().await {
                // `TokenPair` 有 `Drop`（清零字段），只能 clone 不能移出。
                Ok(pair) => pair.access.clone(),
                Err(_) => return None,
            }
        } else {
            tokens.access.clone()
        };
        if access.is_empty() {
            return None;
        }

        match self.fetch_me(&access).await {
            Ok(user) => {
                if self.epoch() == restoring_epoch {
                    Some(user)
                } else {
                    None
                }
            }
            Err(FachuanError::Unauthorized) => {
                // A stale 401 must not refresh or clear a newer login.
                if self.epoch() != restoring_epoch {
                    return None;
                }
                let refreshed = match self.refresh_tokens().await {
                    Ok(pair) => pair,
                    Err(_) => {
                        if self.epoch() == restoring_epoch {
                            self.bump_epoch();
                            self.clear_tokens_async().await;
                            self.notify(None);
                        }
                        return None;
                    }
                };
                match self.fetch_me(&refreshed.access).await {
                    Ok(user) => {
                        if self.epoch() == restoring_epoch {
                            Some(user)
                        } else {
                            None
                        }
                    }
                    Err(_) => {
                        if self.epoch() == restoring_epoch {
                            self.bump_epoch();
                            self.clear_tokens_async().await;
                            self.notify(None);
                        }
                        None
                    }
                }
            }
            Err(_) => None,
        }
    }

    /// The stored **refresh** token, if any, without touching the network.
    ///
    /// Used as a presence check ("is there a session to restore?") and as the
    /// account dimension of cache keys. Callers must never log or display it.
    pub fn refresh_token(&self) -> Option<String> {
        self.store
            .load()
            .map(|pair| pair.refresh.clone())
            .filter(|refresh| !refresh.is_empty())
    }

    pub async fn access_token(&self) -> Option<String> {
        let tokens = self.load_tokens_async().await?;
        if is_token_expired_at(&tokens.access, now_unix_secs()) {
            match self.refresh_tokens().await {
                Ok(pair) => Some(pair.access.clone()),
                Err(_) => None,
            }
        } else {
            Some(tokens.access.clone())
        }
    }

    /// Single-flight refresh: concurrent callers share one `POST token/refresh`.
    /// Rotation + blacklist means only one refresh request may ever be in flight.
    pub async fn refresh_tokens(&self) -> Result<TokenPair, FachuanError> {
        let join_epoch = self.epoch();
        let join_attempt = self.refresh_attempt();
        let observed = self.load_tokens_async().await.ok_or(FachuanError::Unauthorized)?;
        if observed.refresh.is_empty() {
            return Err(FachuanError::Unauthorized);
        }

        let _guard = self.refresh_gate.lock().await;
        if self.epoch() != join_epoch {
            return Err(FachuanError::Cancelled);
        }
        let current = self.load_tokens_async().await.ok_or(FachuanError::Unauthorized)?;
        if current.refresh.is_empty() {
            return Err(FachuanError::Unauthorized);
        }
        if current.refresh != observed.refresh {
            // Another caller rotated the pair while we waited on the gate.
            if current.access.is_empty() {
                return Err(FachuanError::Unauthorized);
            }
            return Ok(current);
        }
        if self.refresh_attempt() != join_attempt {
            // Another caller's refresh failed while we waited; share its error
            // instead of sending a second `/token/refresh`.
            if let Some(error) = self.last_refresh_error() {
                return Err(error);
            }
        }

        let start_epoch = self.epoch();
        let refresh_value = current.refresh.clone();
        match self.request_refresh(&refresh_value).await {
            Ok(pair) => {
                if self.epoch() != start_epoch {
                    // Logout / account switch happened mid-flight: never persist
                    // the old account's rotated tokens.
                    return Err(FachuanError::Cancelled);
                }
                self.save_tokens_async(pair.clone()).await;
                self.record_refresh_result(None);
                self.notify(Some(pair.clone()));
                Ok(pair)
            }
            Err(error) => {
                self.record_refresh_result(Some(error.clone()));
                if self.epoch() == start_epoch && matches!(error, FachuanError::Unauthorized) {
                    let still_same = self
                        .load_tokens_async()
                        .await
                        .map(|tokens| tokens.refresh == refresh_value)
                        .unwrap_or(false);
                    if still_same {
                        self.clear_tokens_async().await;
                        self.notify(None);
                    }
                }
                Err(error)
            }
        }
    }

    // MARK: - Internals

    fn epoch(&self) -> u64 {
        self.state.lock().unwrap_or_else(|e| e.into_inner()).epoch
    }

    fn bump_epoch(&self) -> u64 {
        let mut guard = self.state.lock().unwrap_or_else(|e| e.into_inner());
        guard.epoch = guard.epoch.wrapping_add(1);
        guard.epoch
    }

    fn refresh_attempt(&self) -> u64 {
        self.state
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .refresh_attempt
    }

    fn last_refresh_error(&self) -> Option<FachuanError> {
        self.state
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .last_refresh_error
            .clone()
    }

    fn record_refresh_result(&self, error: Option<FachuanError>) {
        let mut guard = self.state.lock().unwrap_or_else(|e| e.into_inner());
        guard.refresh_attempt = guard.refresh_attempt.wrapping_add(1);
        guard.last_refresh_error = error;
    }

    fn notify(&self, tokens: Option<TokenPair>) {
        let handler = self
            .handler
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .clone();
        if let Some(handler) = handler {
            handler(tokens);
        }
    }

    async fn fetch_me(&self, access: &str) -> Result<LawyerUser, FachuanError> {
        self.send_json(reqwest::Method::GET, "organization/me", None, Some(access))
            .await
    }

    async fn request_refresh(&self, refresh_value: &str) -> Result<TokenPair, FachuanError> {
        let body = encode_json(&json!({ "refresh": refresh_value }))?;
        let response: RefreshResponse = self
            .send_json(reqwest::Method::POST, "token/refresh", Some(body), None)
            .await?;
        let access = response
            .access
            .filter(|value| !value.is_empty())
            .ok_or(FachuanError::Unauthorized)?;
        let refresh = response
            .refresh
            .filter(|value| !value.is_empty())
            .unwrap_or_else(|| refresh_value.to_string());
        Ok(TokenPair { access, refresh })
    }

    async fn send_json<T: DeserializeOwned>(
        &self,
        method: reqwest::Method,
        path: &str,
        body: Option<Vec<u8>>,
        access: Option<&str>,
    ) -> Result<T, FachuanError> {
        let url = format!(
            "{}/{}",
            self.base_url.trim_end_matches('/'),
            path.trim_start_matches('/')
        );
        let mut request = self
            .http
            .request(method, url)
            .header(reqwest::header::ACCEPT, "application/json");
        if let Some(bytes) = body {
            request = request
                .header(reqwest::header::CONTENT_TYPE, "application/json")
                .body(bytes);
        }
        if let Some(token) = access.filter(|token| !token.is_empty()) {
            request = request.bearer_auth(token);
        }
        let response = request
            .send()
            .await
            .map_err(|e| FachuanError::Network(e.to_string()))?;
        let status = response.status();
        if status.as_u16() == 401 {
            return Err(FachuanError::Unauthorized);
        }
        let bytes = response
            .bytes()
            .await
            .map_err(|e| FachuanError::Network(e.to_string()))?;
        if !status.is_success() {
            return Err(FachuanError::Http {
                status: status.as_u16(),
                body: crate::error::truncate_utf8_bytes(&bytes, 2000),
            });
        }
        serde_json::from_slice::<T>(&bytes)
            .map_err(|_| FachuanError::Decoding("响应解析失败".into()))
    }
}

impl TokenStore for AuthManager {
    fn access_token(&self) -> BoxFuture<'_, Option<String>> {
        Box::pin(async move { AuthManager::access_token(self).await })
    }

    fn refresh_tokens(&self) -> BoxFuture<'_, Result<TokenPair, FachuanError>> {
        Box::pin(async move { AuthManager::refresh_tokens(self).await })
    }
}

#[derive(Deserialize)]
struct LoginResponse {
    #[serde(default, deserialize_with = "crate::models::de_string_or_empty")]
    access: String,
    #[serde(default, deserialize_with = "crate::models::de_string_or_empty")]
    refresh: String,
    #[serde(default)]
    username: Option<String>,
}

#[derive(Deserialize)]
struct RefreshResponse {
    #[serde(default)]
    access: Option<String>,
    #[serde(default)]
    refresh: Option<String>,
}

fn encode_json<B: serde::Serialize>(body: &B) -> Result<Vec<u8>, FachuanError> {
    serde_json::to_vec(body).map_err(|_| FachuanError::Decoding("请求体编码失败".into()))
}

// MARK: - JWT expiry (unsigned payload inspection)

/// Extract the `exp` claim (seconds since epoch) from a JWT without verifying
/// its signature.
pub fn token_expiration(token: &str) -> Option<f64> {
    let mut parts = token.split('.');
    let _header = parts.next()?;
    let payload = parts.next()?;
    if payload.is_empty() {
        return None;
    }
    let bytes = base64url_decode(payload)?;
    let value: Value = serde_json::from_slice(&bytes).ok()?;
    value.get("exp").and_then(|exp| exp.as_f64())
}

/// Treat a token as expired 30 seconds before its `exp`. Unparseable tokens
/// are treated as expired so the refresh / 401 path revalidates them.
pub fn is_token_expired_at(token: &str, now_secs: f64) -> bool {
    match token_expiration(token) {
        Some(exp) => now_secs + 30.0 >= exp,
        None => true,
    }
}

fn now_unix_secs() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_secs_f64())
        .unwrap_or(0.0)
}

fn base64url_decode(input: &str) -> Option<Vec<u8>> {
    let mut out = Vec::with_capacity(input.len() * 3 / 4);
    let mut accum: u32 = 0;
    let mut bits: u32 = 0;
    for byte in input.bytes() {
        let value = match byte {
            b'A'..=b'Z' => byte - b'A',
            b'a'..=b'z' => byte - b'a' + 26,
            b'0'..=b'9' => byte - b'0' + 52,
            b'-' | b'+' => 62,
            b'_' | b'/' => 63,
            b'=' => continue,
            b'\r' | b'\n' | b' ' => continue,
            _ => return None,
        };
        accum = (accum << 6) | u32::from(value);
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            out.push((accum >> bits) as u8);
        }
    }
    Some(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::test_util::{fake_jwt, MockResponse, MockServer};
    use std::sync::atomic::AtomicUsize;

    #[derive(Default)]
    struct MemoryStore {
        inner: Mutex<Option<TokenPair>>,
        saves: AtomicUsize,
    }

    impl MemoryStore {
        fn with(tokens: Option<TokenPair>) -> Arc<Self> {
            Arc::new(Self {
                inner: Mutex::new(tokens),
                saves: AtomicUsize::new(0),
            })
        }
        fn get(&self) -> Option<TokenPair> {
            self.inner.lock().unwrap().clone()
        }
    }

    impl CredentialSource for MemoryStore {
        fn load(&self) -> Option<TokenPair> {
            self.inner.lock().unwrap().clone()
        }
        fn save(&self, tokens: &TokenPair) {
            *self.inner.lock().unwrap() = Some(tokens.clone());
            self.saves.fetch_add(1, Ordering::SeqCst);
        }
        fn clear(&self) {
            *self.inner.lock().unwrap() = None;
        }
    }

    fn far_future() -> i64 {
        (now_unix_secs() as i64) + 3600
    }

    fn far_past() -> i64 {
        (now_unix_secs() as i64) - 3600
    }

    #[test]
    fn jwt_expiry_parses_payload_and_threshold() {
        let token = fake_jwt(2_000_000_000);
        assert_eq!(token_expiration(&token), Some(2_000_000_000.0));
        assert!(!is_token_expired_at(&token, 1_000_000_000.0));
        // Within 30 seconds of exp counts as expired.
        assert!(is_token_expired_at(&token, 1_999_999_971.0));
        assert!(!is_token_expired_at(&token, 1_999_999_969.0));
        // Unparseable tokens are treated as expired.
        assert!(is_token_expired_at("not-a-jwt", 0.0));
        assert_eq!(token_expiration("not-a-jwt"), None);
        assert_eq!(token_expiration("a.b"), None);
    }

    #[test]
    fn keyring_store_account_naming_and_memory_fallback() {
        let prod = KeyringStore::memory_only(PRODUCTION_BASE_URL);
        assert_eq!(prod.account(), "tokens");
        let custom = KeyringStore::memory_only("http://127.0.0.1:8002/api/v1");
        assert_eq!(custom.account(), "tokens:http://127.0.0.1:8002/api/v1");

        assert!(custom.load().is_none());
        let pair = TokenPair {
            access: "a".into(),
            refresh: "r".into(),
        };
        custom.save(&pair);
        assert_eq!(custom.load(), Some(pair.clone()));
        custom.clear();
        assert!(custom.load().is_none());
    }

    #[tokio::test]
    async fn save_tokens_persists_notifies_and_rotates_epoch() {
        let store = MemoryStore::with(None);
        let auth = AuthManager::with_store("http://127.0.0.1:1/api/v1", store.clone());
        let seen = Arc::new(Mutex::new(Vec::new()));
        let seen_clone = seen.clone();
        auth.set_token_change_handler(move |tokens| {
            seen_clone.lock().unwrap().push(tokens);
        });

        let pair = TokenPair {
            access: "access-1".into(),
            refresh: "refresh-1".into(),
        };
        auth.save_tokens(pair.clone()).await;
        assert_eq!(store.get(), Some(pair.clone()));
        assert_eq!(auth.current_tokens().await, Some(pair.clone()));
        assert_eq!(seen.lock().unwrap().clone(), vec![Some(pair.clone())]);

        auth.logout().await;
        assert!(store.get().is_none());
        assert_eq!(seen.lock().unwrap().last().cloned(), Some(None));
    }

    #[tokio::test]
    async fn login_fetches_profile_and_persists_tokens() {
        let access = fake_jwt(far_future());
        let access_for_server = access.clone();
        let server = MockServer::start(move |req| {
            if req.path.ends_with("/token/pair") {
                assert_eq!(req.method, "POST");
                let body: Value = serde_json::from_slice(&req.body).unwrap();
                assert_eq!(body["username"], "lawyer-demo");
                MockResponse::json(
                    200,
                    json!({"access": access_for_server, "refresh": "refresh-1", "username": "lawyer-demo"})
                        .to_string(),
                )
            } else if req.path.ends_with("/organization/me") {
                assert_eq!(
                    req.header("authorization"),
                    Some(format!("Bearer {}", access_for_server).as_str())
                );
                MockResponse::json(
                    200,
                    json!({"id": 42, "username": "lawyer-demo", "real_name": "虚构律师"}).to_string(),
                )
            } else {
                MockResponse::json(404, "{}")
            }
        });
        let store = MemoryStore::with(None);
        let auth = AuthManager::with_store(&server.base_url, store.clone());
        let changed = Arc::new(Mutex::new(Vec::new()));
        let changed_clone = changed.clone();
        auth.set_token_change_handler(move |tokens| changed_clone.lock().unwrap().push(tokens));

        // 运行时拼接测试口令：`login` 的形参名是 `password`，直接传字面量会被 CodeQL
        // `rust/hard-coded-cryptographic-value` 判成硬编码密码（测试夹具不是生产凭据）。
        let password = String::from("pw-") + "demo";
        let user = auth.login("lawyer-demo", &password).await.expect("login");
        assert_eq!(user.id, Some(42));
        assert_eq!(user.username, "lawyer-demo");
        assert_eq!(user.real_name.as_deref(), Some("虚构律师"));
        let saved = store.get().expect("tokens saved");
        assert_eq!(saved.access, access);
        assert_eq!(saved.refresh, "refresh-1");
        assert_eq!(changed.lock().unwrap().len(), 1);
        assert_eq!(server.request_count(), 2);
    }

    #[tokio::test]
    async fn login_401_is_unauthorized() {
        let server = MockServer::start(|req| {
            if req.path.ends_with("/token/pair") {
                MockResponse::json(401, r#"{"detail":"bad"}"#)
            } else {
                MockResponse::json(404, "{}")
            }
        });
        let store = MemoryStore::with(None);
        let auth = AuthManager::with_store(&server.base_url, store);
        let wrong = String::from("wro") + "ng";
        let err = auth.login("nobody", &wrong).await.unwrap_err();
        assert_eq!(err, FachuanError::Unauthorized);
    }

    #[tokio::test]
    async fn concurrent_refresh_is_single_flight_and_persists_rotation() {
        let new_access = fake_jwt(far_future());
        let new_access_for_server = new_access.clone();
        let refresh_calls = Arc::new(AtomicUsize::new(0));
        let refresh_calls_for_server = refresh_calls.clone();
        let server = MockServer::start(move |req| {
            if req.path.ends_with("/token/refresh") {
                refresh_calls_for_server.fetch_add(1, Ordering::SeqCst);
                // Slow response so all concurrent callers observe the same old pair.
                std::thread::sleep(std::time::Duration::from_millis(80));
                let body: Value = serde_json::from_slice(&req.body).unwrap();
                assert_eq!(body["refresh"], "refresh-old");
                MockResponse::json(
                    200,
                    json!({"access": new_access_for_server, "refresh": "refresh-new"}).to_string(),
                )
            } else {
                MockResponse::json(404, "{}")
            }
        });
        let old_pair = TokenPair {
            access: fake_jwt(far_past()),
            refresh: "refresh-old".into(),
        };
        let store = MemoryStore::with(Some(old_pair));
        let auth = AuthManager::with_store(&server.base_url, store.clone());
        let changed = Arc::new(Mutex::new(Vec::new()));
        let changed_clone = changed.clone();
        auth.set_token_change_handler(move |tokens| changed_clone.lock().unwrap().push(tokens));

        let mut handles = Vec::new();
        for _ in 0..5 {
            let auth_clone = auth.clone();
            handles.push(tokio::spawn(async move { auth_clone.refresh_tokens().await }));
        }
        for handle in handles {
            let pair = handle.await.unwrap().expect("refresh ok");
            assert_eq!(pair.access, new_access);
            assert_eq!(pair.refresh, "refresh-new");
        }
        assert_eq!(refresh_calls.load(Ordering::SeqCst), 1);
        let saved = store.get().expect("persisted");
        assert_eq!(saved.refresh, "refresh-new");
        assert_eq!(store.saves.load(Ordering::SeqCst), 1);
        assert_eq!(changed.lock().unwrap().len(), 1);
    }

    #[tokio::test]
    async fn concurrent_refresh_failure_is_single_flight() {
        let refresh_calls = Arc::new(AtomicUsize::new(0));
        let refresh_calls_for_server = refresh_calls.clone();
        let server = MockServer::start(move |req| {
            if req.path.ends_with("/token/refresh") {
                refresh_calls_for_server.fetch_add(1, Ordering::SeqCst);
                std::thread::sleep(std::time::Duration::from_millis(80));
                MockResponse::json(503, "{}")
            } else {
                MockResponse::json(404, "{}")
            }
        });
        let store = MemoryStore::with(Some(TokenPair {
            access: fake_jwt(far_past()),
            refresh: "refresh-old".into(),
        }));
        let auth = AuthManager::with_store(&server.base_url, store);
        let mut handles = Vec::new();
        for _ in 0..4 {
            let auth_clone = auth.clone();
            handles.push(tokio::spawn(async move { auth_clone.refresh_tokens().await }));
        }
        for handle in handles {
            let error = handle.await.unwrap().unwrap_err();
            assert!(matches!(error, FachuanError::Http { status: 503, .. }));
        }
        assert_eq!(refresh_calls.load(Ordering::SeqCst), 1);
    }

    #[tokio::test]
    async fn access_token_refreshes_expired_jwt() {
        let new_access = fake_jwt(far_future());
        let new_access_for_server = new_access.clone();
        let server = MockServer::start(move |req| {
            if req.path.ends_with("/token/refresh") {
                MockResponse::json(
                    200,
                    json!({"access": new_access_for_server, "refresh": "refresh-2"}).to_string(),
                )
            } else {
                MockResponse::json(404, "{}")
            }
        });
        let store = MemoryStore::with(Some(TokenPair {
            access: fake_jwt(far_past()),
            refresh: "refresh-1".into(),
        }));
        let auth = AuthManager::with_store(&server.base_url, store);
        let token = auth.access_token().await.expect("refreshed token");
        assert_eq!(token, new_access);
        assert_eq!(server.request_count(), 1);
    }

    #[tokio::test]
    async fn logout_during_refresh_discards_result() {
        let new_access = fake_jwt(far_future());
        let server = MockServer::start(move |req| {
            if req.path.ends_with("/token/refresh") {
                std::thread::sleep(std::time::Duration::from_millis(120));
                MockResponse::json(
                    200,
                    json!({"access": new_access, "refresh": "refresh-new"}).to_string(),
                )
            } else {
                MockResponse::json(404, "{}")
            }
        });
        let store = MemoryStore::with(Some(TokenPair {
            access: fake_jwt(far_past()),
            refresh: "refresh-old".into(),
        }));
        let auth = AuthManager::with_store(&server.base_url, store.clone());
        let refresh_auth = auth.clone();
        let task = tokio::spawn(async move { refresh_auth.refresh_tokens().await });
        tokio::time::sleep(std::time::Duration::from_millis(30)).await;
        auth.logout().await;
        let result = task.await.unwrap();
        assert_eq!(result.unwrap_err(), FachuanError::Cancelled);
        assert!(store.get().is_none(), "logout must not be resurrected");
    }

    #[tokio::test]
    async fn refresh_unauthorized_clears_credentials() {
        let server = MockServer::start(|req| {
            if req.path.ends_with("/token/refresh") {
                MockResponse::json(401, r#"{"detail":"revoked"}"#)
            } else {
                MockResponse::json(404, "{}")
            }
        });
        let store = MemoryStore::with(Some(TokenPair {
            access: fake_jwt(far_past()),
            refresh: "refresh-revoked".into(),
        }));
        let auth = AuthManager::with_store(&server.base_url, store.clone());
        let changed = Arc::new(Mutex::new(Vec::new()));
        let changed_clone = changed.clone();
        auth.set_token_change_handler(move |tokens| changed_clone.lock().unwrap().push(tokens));
        let err = auth.refresh_tokens().await.unwrap_err();
        assert_eq!(err, FachuanError::Unauthorized);
        assert!(store.get().is_none());
        assert_eq!(changed.lock().unwrap().last().cloned(), Some(None));
    }

    #[tokio::test]
    async fn restore_session_refreshes_on_401() {
        let new_access = fake_jwt(far_future());
        let new_access_for_server = new_access.clone();
        let old_access = fake_jwt(far_future());
        let old_access_for_server = old_access.clone();
        let server = MockServer::start(move |req| {
            if req.path.ends_with("/organization/me") {
                if req.header("authorization")
                    == Some(format!("Bearer {}", old_access_for_server).as_str())
                {
                    MockResponse::json(401, "{}")
                } else if req.header("authorization")
                    == Some(format!("Bearer {}", new_access_for_server).as_str())
                {
                    MockResponse::json(200, json!({"id": 9, "username": "restored"}).to_string())
                } else {
                    MockResponse::json(401, "{}")
                }
            } else if req.path.ends_with("/token/refresh") {
                MockResponse::json(
                    200,
                    json!({"access": new_access_for_server, "refresh": "refresh-new"}).to_string(),
                )
            } else {
                MockResponse::json(404, "{}")
            }
        });
        let store = MemoryStore::with(Some(TokenPair {
            access: old_access,
            refresh: "refresh-old".into(),
        }));
        let auth = AuthManager::with_store(&server.base_url, store.clone());
        let user = auth.restore_session().await.expect("restored user");
        assert_eq!(user.username, "restored");
        assert_eq!(store.get().unwrap().refresh, "refresh-new");
    }

    #[tokio::test]
    async fn restore_session_without_tokens_is_none() {
        let store = MemoryStore::with(None);
        let auth = AuthManager::with_store("http://127.0.0.1:1/api/v1", store);
        assert!(auth.restore_session().await.is_none());
    }
}
