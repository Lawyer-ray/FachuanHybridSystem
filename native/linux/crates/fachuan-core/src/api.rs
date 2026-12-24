//! JSON API client with Bearer injection and one-shot 401 refresh/replay.

use std::net::IpAddr;
use std::sync::Arc;
use std::time::Duration;

use serde::de::DeserializeOwned;
use serde::Serialize;
use url::Url;

use crate::auth::TokenStore;
use crate::error::FachuanError;

const HTTP_CONNECT_TIMEOUT: Duration = Duration::from_secs(15);
const HTTP_READ_TIMEOUT: Duration = Duration::from_secs(60);
const TCP_KEEPALIVE: Duration = Duration::from_secs(30);
const USER_AGENT: &str = concat!("FachuanLinux/", env!("CARGO_PKG_VERSION"));

/// Whether requests to `base_url` should bypass the system proxy.
///
/// Loopback (`127.0.0.1`, `localhost`, `::1`) and private RFC1918 / link-local
/// intranet addresses bypass the proxy so local dev and LAN deployments never
/// accidentally route through a user's Clash / corporate proxy. Public hosts
/// (such as `https://app.xlaw.top`) honor the system proxy so law firms behind
/// an HTTP/HTTPS proxy can reach the server.
pub fn should_bypass_proxy(base_url: &str) -> bool {
    let Ok(url) = Url::parse(base_url) else {
        return false;
    };
    let Some(host) = url.host_str() else {
        return false;
    };
    let lower = host.trim_matches(|c| c == '[' || c == ']').to_ascii_lowercase();
    if lower == "localhost" || lower.ends_with(".local") {
        return true;
    }
    match lower.parse::<IpAddr>() {
        Ok(IpAddr::V4(v4)) => v4.is_loopback() || v4.is_private() || v4.is_link_local(),
        Ok(IpAddr::V6(v6)) => {
            v6.is_loopback()
                || (v6.segments()[0] & 0xfe00) == 0xfc00
                || (v6.segments()[0] & 0xffc0) == 0xfe80
        }
        Err(_) => false,
    }
}

/// Build a `reqwest::Client` with connect timeout, TCP keepalive, user-agent
/// and host-aware proxy policy. Pass `read_timeout = None` for SSE streams.
pub(crate) fn build_http_client(base_url: &str, read_timeout: Option<Duration>) -> reqwest::Client {
    let mut builder = reqwest::Client::builder()
        .connect_timeout(HTTP_CONNECT_TIMEOUT)
        .tcp_keepalive(Some(TCP_KEEPALIVE))
        .user_agent(USER_AGENT);
    if let Some(timeout) = read_timeout {
        builder = builder.read_timeout(timeout);
    }
    if should_bypass_proxy(base_url) {
        builder = builder.no_proxy();
    }
    builder.build().unwrap_or_else(|_| reqwest::Client::new())
}

#[derive(Clone)]
pub struct APIClient {
    base_url: String,
    token_store: Arc<dyn TokenStore>,
    http: reqwest::Client,
    sse_http: reqwest::Client,
}

impl APIClient {
    pub fn new(base_url: &str, token_store: Arc<dyn TokenStore>) -> Self {
        let http = build_http_client(base_url, Some(HTTP_READ_TIMEOUT));
        let sse_http = build_http_client(base_url, None);
        Self {
            base_url: base_url.to_string(),
            token_store,
            http,
            sse_http,
        }
    }

    pub fn base_url(&self) -> &str {
        &self.base_url
    }

    /// Long-lived HTTP client without a read timeout, used for SSE streams.
    pub(crate) fn http(&self) -> &reqwest::Client {
        &self.sse_http
    }

    pub(crate) fn token_store(&self) -> &Arc<dyn TokenStore> {
        &self.token_store
    }

    pub(crate) fn build_url(
        &self,
        path: &str,
        query: &[(&str, String)],
    ) -> Result<Url, FachuanError> {
        build_url(&self.base_url, path, query)
    }

    pub async fn get<T: DeserializeOwned>(
        &self,
        path: &str,
        query: &[(&str, String)],
    ) -> Result<T, FachuanError> {
        self.request_json(
            reqwest::Method::GET,
            path,
            query,
            None,
            None,
            "application/json",
        )
        .await
    }

    pub async fn post<T: DeserializeOwned, B: Serialize>(
        &self,
        path: &str,
        body: &B,
    ) -> Result<T, FachuanError> {
        let data = encode_json(body)?;
        self.request_json(
            reqwest::Method::POST,
            path,
            &[],
            Some(data),
            Some("application/json"),
            "application/json",
        )
        .await
    }

    pub async fn post_empty<T: DeserializeOwned>(&self, path: &str) -> Result<T, FachuanError> {
        self.request_json(
            reqwest::Method::POST,
            path,
            &[],
            None,
            None,
            "application/json",
        )
        .await
    }

    pub async fn patch<T: DeserializeOwned, B: Serialize>(
        &self,
        path: &str,
        body: &B,
    ) -> Result<T, FachuanError> {
        let data = encode_json(body)?;
        self.request_json(
            reqwest::Method::PATCH,
            path,
            &[],
            Some(data),
            Some("application/json"),
            "application/json",
        )
        .await
    }

    pub async fn delete<T: DeserializeOwned>(&self, path: &str) -> Result<T, FachuanError> {
        self.request_json(
            reqwest::Method::DELETE,
            path,
            &[],
            None,
            None,
            "application/json",
        )
        .await
    }

    pub async fn upload<T: DeserializeOwned>(
        &self,
        path: &str,
        filename: &str,
        mime: &str,
        data: Vec<u8>,
    ) -> Result<T, FachuanError> {
        let url = self.build_url(path, &[])?;
        let safe_filename = sanitize_filename(filename);
        let safe_mime = if mime.trim().is_empty() {
            "application/octet-stream".to_string()
        } else {
            mime.replace(['\r', '\n'], "")
        };
        let mut access = self.token_store.access_token().await;
        for attempt in 0..2 {
            let form = build_multipart_form(&data, &safe_filename, &safe_mime);
            let mut request = self
                .http
                .request(reqwest::Method::POST, url.clone())
                .header(reqwest::header::ACCEPT, "application/json")
                .multipart(form);
            if let Some(token) = access.as_deref().filter(|token| !token.is_empty()) {
                request = request.bearer_auth(token);
            }
            let response = request
                .send()
                .await
                .map_err(|e| FachuanError::Network(e.to_string()))?;
            let status = response.status();
            if status.as_u16() == 401 {
                if attempt == 0 {
                    let refreshed = self.token_store.refresh_tokens().await?;
                    // `TokenPair` 有 `Drop`（清零字段），只能 clone 不能移出。
                    access = Some(refreshed.access.clone());
                    continue;
                }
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
            return serde_json::from_slice::<T>(&bytes)
                .map_err(|_| FachuanError::Decoding("响应解析失败".into()));
        }
        Err(FachuanError::Unauthorized)
    }

    async fn request_json<T: DeserializeOwned>(
        &self,
        method: reqwest::Method,
        path: &str,
        query: &[(&str, String)],
        body: Option<Vec<u8>>,
        content_type: Option<&str>,
        accept: &str,
    ) -> Result<T, FachuanError> {
        let url = self.build_url(path, query)?;
        let mut access = self.token_store.access_token().await;
        for attempt in 0..2 {
            let mut request = self
                .http
                .request(method.clone(), url.clone())
                .header(reqwest::header::ACCEPT, accept);
            if let Some(bytes) = &body {
                request = request
                    .header(
                        reqwest::header::CONTENT_TYPE,
                        content_type.unwrap_or("application/json"),
                    )
                    .body(bytes.clone());
            }
            if let Some(token) = access.as_deref().filter(|token| !token.is_empty()) {
                request = request.bearer_auth(token);
            }
            let response = request
                .send()
                .await
                .map_err(|e| FachuanError::Network(e.to_string()))?;
            let status = response.status();
            if status.as_u16() == 401 {
                if attempt == 0 {
                    let refreshed = self.token_store.refresh_tokens().await?;
                    // `TokenPair` 有 `Drop`（清零字段），只能 clone 不能移出。
                    access = Some(refreshed.access.clone());
                    continue;
                }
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
            return serde_json::from_slice::<T>(&bytes)
                .map_err(|_| FachuanError::Decoding("响应解析失败".into()));
        }
        Err(FachuanError::Unauthorized)
    }
}

fn build_url(base_url: &str, path: &str, query: &[(&str, String)]) -> Result<Url, FachuanError> {
    let mut url = Url::parse(base_url)
        .map_err(|e| FachuanError::Network(format!("无效的服务地址：{e}")))?;
    let mut joined = url.path().trim_end_matches('/').to_string();
    joined.push('/');
    joined.push_str(path.trim_start_matches('/'));
    url.set_path(&joined);
    url.set_query(None);
    if !query.is_empty() {
        let mut pairs = url.query_pairs_mut();
        for (key, value) in query {
            pairs.append_pair(key, value);
        }
    }
    Ok(url)
}

fn encode_json<B: Serialize>(body: &B) -> Result<Vec<u8>, FachuanError> {
    serde_json::to_vec(body).map_err(|_| FachuanError::Decoding("请求体编码失败".into()))
}

fn sanitize_filename(filename: &str) -> String {
    let cleaned = filename.replace(['\r', '\n'], "");
    if cleaned.is_empty() {
        "attachment".to_string()
    } else {
        cleaned
    }
}

fn build_multipart_form(data: &[u8], filename: &str, mime: &str) -> reqwest::multipart::Form {
    let part = reqwest::multipart::Part::bytes(data.to_vec())
        .file_name(filename.to_string())
        .mime_str(mime);
    let part = match part {
        Ok(part) => part,
        Err(_) => reqwest::multipart::Part::bytes(data.to_vec())
            .file_name(filename.to_string())
            .mime_str("application/octet-stream")
            .expect("static mime type is valid"),
    };
    reqwest::multipart::Form::new().part("file", part)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::auth::BoxFuture;
    use crate::models::{AttachmentReceipt, TokenPair};
    use crate::test_util::{MockResponse, MockServer};
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::sync::Mutex;

    struct MockTokenStore {
        access: Mutex<Option<String>>,
        refreshed_access: String,
        refresh_calls: AtomicUsize,
    }

    impl MockTokenStore {
        fn new(access: &str, refreshed_access: &str) -> Arc<Self> {
            Arc::new(Self {
                access: Mutex::new(Some(access.to_string())),
                refreshed_access: refreshed_access.to_string(),
                refresh_calls: AtomicUsize::new(0),
            })
        }
    }

    impl TokenStore for MockTokenStore {
        fn access_token(&self) -> BoxFuture<'_, Option<String>> {
            let access = self.access.lock().unwrap().clone();
            Box::pin(async move { access })
        }
        fn refresh_tokens(&self) -> BoxFuture<'_, Result<TokenPair, FachuanError>> {
            self.refresh_calls.fetch_add(1, Ordering::SeqCst);
            let access = self.refreshed_access.clone();
            *self.access.lock().unwrap() = Some(access.clone());
            Box::pin(async move {
                Ok(TokenPair {
                    access,
                    refresh: "refresh-2".to_string(),
                })
            })
        }
    }

    #[tokio::test]
    async fn get_replays_once_after_401_refresh() {
        let server = MockServer::start(|req| {
            if req.path.split('?').next().unwrap_or("").ends_with("/agent/sessions") {
                if req.header("authorization") == Some("Bearer new-token") {
                    MockResponse::json(200, r#"[{"session_id":"s-1","title":"虚构会话"}]"#)
                } else {
                    MockResponse::json(401, r#"{"detail":"expired"}"#)
                }
            } else {
                MockResponse::json(404, "{}")
            }
        });
        let store = MockTokenStore::new("old-token", "new-token");
        let client = APIClient::new(&server.base_url, store.clone());
        let sessions: Vec<crate::models::AgentSession> = client
            .get(
                "agent/sessions",
                &[("limit", "10".to_string()), ("origin", "chat".to_string())],
            )
            .await
            .expect("get succeeds after replay");
        assert_eq!(sessions.len(), 1);
        assert_eq!(sessions[0].session_id, "s-1");
        assert_eq!(store.refresh_calls.load(Ordering::SeqCst), 1);
        assert_eq!(server.request_count(), 2);
        let requests = server.requests.lock().unwrap();
        assert_eq!(requests[0].header("authorization"), Some("Bearer old-token"));
        assert_eq!(requests[1].header("authorization"), Some("Bearer new-token"));
        assert!(requests[0].path.contains("limit=10"));
        assert!(requests[0].path.contains("origin=chat"));
    }

    #[tokio::test]
    async fn second_401_is_unauthorized() {
        let server = MockServer::start(|_| MockResponse::json(401, "{}"));
        let store = MockTokenStore::new("old-token", "new-token");
        let client = APIClient::new(&server.base_url, store.clone());
        let result: Result<serde_json::Value, _> = client.get("agent/backends", &[]).await;
        assert_eq!(result.unwrap_err(), FachuanError::Unauthorized);
        assert_eq!(store.refresh_calls.load(Ordering::SeqCst), 1);
        assert_eq!(server.request_count(), 2);
    }

    #[tokio::test]
    async fn http_error_body_is_truncated_and_not_displayed() {
        let long_body = format!("secret-body-{}-tail", "x".repeat(5000));
        let server = MockServer::start(move |_| MockResponse::json(500, long_body.clone()));
        let store = MockTokenStore::new("token", "token-2");
        let client = APIClient::new(&server.base_url, store);
        let err = client
            .get::<serde_json::Value>("agent/backends", &[])
            .await
            .unwrap_err();
        match &err {
            FachuanError::Http { status, body } => {
                assert_eq!(*status, 500);
                assert!(body.len() <= 2000, "body truncated to <= 2000 bytes");
                assert!(body.starts_with("secret-body-"));
            }
            other => panic!("expected Http error, got {other:?}"),
        }
        assert!(!err.to_string().contains("secret-body"));
        assert!(err.to_string().contains("500"));
    }

    #[tokio::test]
    async fn decoding_error_is_reported_without_body() {
        let server = MockServer::start(|_| MockResponse::json(200, "not-json-secret"));
        let store = MockTokenStore::new("token", "token-2");
        let client = APIClient::new(&server.base_url, store);
        let err = client
            .get::<serde_json::Value>("agent/backends", &[])
            .await
            .unwrap_err();
        assert!(matches!(err, FachuanError::Decoding(_)));
        assert!(!err.to_string().contains("not-json-secret"));
    }

    #[test]
    fn proxy_bypass_matches_loopback_and_private_networks_only() {
        assert!(should_bypass_proxy("http://127.0.0.1:8002/api/v1"));
        assert!(should_bypass_proxy("http://localhost:8002/api/v1"));
        assert!(should_bypass_proxy("http://[::1]:8002/api/v1"));
        assert!(should_bypass_proxy("http://192.168.100.109:8002/api/v1"));
        assert!(should_bypass_proxy("http://10.0.0.5/api/v1"));
        assert!(should_bypass_proxy("http://172.16.1.2/api/v1"));
        assert!(!should_bypass_proxy("https://app.xlaw.top/api/v1"));
        assert!(!should_bypass_proxy("https://demo.example.test/api/v1"));
    }

    #[tokio::test]
    async fn upload_sends_multipart_file() {
        let server = MockServer::start(|req| {
            if req.path.ends_with("/agent/sessions/s-1/attachments") {
                let content_type = req.header("content-type").unwrap_or_default().to_string();
                assert!(content_type.starts_with("multipart/form-data; boundary="));
                let body = String::from_utf8_lossy(&req.body);
                assert!(body.contains("name=\"file\""));
                assert!(body.contains("filename=\"虚构.txt\""));
                assert!(body.contains("虚构内容"));
                MockResponse::json(
                    200,
                    r#"{"attachment_id":"att-1","filename":"虚构.txt","size":12,"mime":"text/plain"}"#,
                )
            } else {
                MockResponse::json(404, "{}")
            }
        });
        let store = MockTokenStore::new("token", "token-2");
        let client = APIClient::new(&server.base_url, store);
        let receipt: AttachmentReceipt = client
            .upload(
                "agent/sessions/s-1/attachments",
                "虚构.txt",
                "text/plain",
                "虚构内容".as_bytes().to_vec(),
            )
            .await
            .expect("upload ok");
        assert_eq!(receipt.attachment_id, "att-1");
        assert_eq!(receipt.filename, "虚构.txt");
        assert_eq!(receipt.mime, "text/plain");
    }

    #[tokio::test]
    async fn post_patch_delete_send_methods_and_json_body() {
        let server = MockServer::start(|req| match (req.method.as_str(), req.path.as_str()) {
            ("POST", path) if path.ends_with("/agent/sessions") => {
                let body: serde_json::Value = serde_json::from_slice(&req.body).unwrap();
                assert_eq!(body["title"], "新会话");
                MockResponse::json(200, r#"{"session_id":"s-new","title":"新会话"}"#)
            }
            ("PATCH", path) if path.ends_with("/agent/sessions/s-new") => {
                let body: serde_json::Value = serde_json::from_slice(&req.body).unwrap();
                assert_eq!(body["title"], "改名");
                MockResponse::json(200, r#"{"session_id":"s-new","title":"改名"}"#)
            }
            ("DELETE", path) if path.ends_with("/agent/sessions/s-new") => {
                MockResponse::json(200, r#"{"deleted":1}"#)
            }
            _ => MockResponse::json(404, "{}"),
        });
        let store = MockTokenStore::new("token", "token-2");
        let client = APIClient::new(&server.base_url, store);
        let created: crate::models::AgentSession = client
            .post("agent/sessions", &serde_json::json!({"title":"新会话"}))
            .await
            .expect("post");
        assert_eq!(created.title, "新会话");
        let renamed: crate::models::AgentSession = client
            .patch("agent/sessions/s-new", &serde_json::json!({"title":"改名"}))
            .await
            .expect("patch");
        assert_eq!(renamed.title, "改名");
        let deleted: serde_json::Value = client
            .delete("agent/sessions/s-new")
            .await
            .expect("delete");
        assert_eq!(deleted["deleted"], 1);
    }

    #[test]
    fn truncate_utf8_never_splits_character() {
        let text = format!("{}尾", "中".repeat(1000));
        let bytes = text.as_bytes();
        let truncated = crate::error::truncate_utf8_bytes(bytes, 2000);
        assert!(truncated.len() <= 2000);
        assert!(truncated.is_char_boundary(truncated.len()));
    }
}
