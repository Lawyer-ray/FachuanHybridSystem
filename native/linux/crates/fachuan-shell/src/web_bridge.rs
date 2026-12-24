//! WebView ↔ native bridge constants and the document-start bootstrap script.

use std::collections::HashSet;

use url::Url;

pub const MESSAGE_HANDLER_NAME: &str = "nativeAuth";
pub const API_BASE_URL_KEY: &str = "api_base_url";
pub const ACCESS_TOKEN_KEY: &str = "access_token";
pub const REFRESH_TOKEN_KEY: &str = "refresh_token";
pub const ACCESS_COOKIE_NAME: &str = "fachuan_access";
pub const REFRESH_COOKIE_NAME: &str = "fachuan_refresh";

/// JSON string literal (with surrounding quotes) safe to embed in JavaScript.
pub fn js_string_literal(value: &str) -> String {
    serde_json::to_string(value).unwrap_or_else(|_| "\"\"".to_string())
}

/// `documentStart` bootstrap script:
/// 1) write `api_base_url`;
/// 2) restore `access_token` / `refresh_token` in `localStorage` from the
///    same-origin cookies the native shell keeps up to date;
/// 3) intercept frontend `POST .../token/refresh` fetches and delegate them to
///    the native `AuthManager` single-flight refresh via the `nativeAuth` bridge.
/// `nonce` 是原生生成、每次主框架导航轮换的 per-document nonce：脚本先把它包进
/// `nativeAuth.postMessage`，原生侧校验不符即丢弃消息（UX-208）。
/// nonce 对主框架脚本可见（同源即信任边界），只挡跨源子帧。
pub fn bootstrap_script(api_base: &str, nonce: &str) -> String {
    let template = r#"(function () {
  var __fachuanNonce = __NONCE_LITERAL__;
  // 主框架里把 nonce 附在每条桥消息上；子帧里的 nativeAuth 是独立 JS 包装对象、
  // 进不了这段脚本，发出的消息不带 nonce，原生侧一律丢弃（UX-208）。
  try {
    var __bridge = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.nativeAuth;
    if (__bridge) {
      var __rawPost = __bridge.postMessage.bind(__bridge);
      Object.defineProperty(__bridge, 'postMessage', {
        value: function (msg) {
          try {
            if (msg && typeof msg === 'object') { msg.__nonce = __fachuanNonce; }
          } catch (e) {}
          return __rawPost(msg);
        },
        configurable: false,
        writable: false
      });
    }
  } catch (e) {}
  try { localStorage.setItem('api_base_url', __API_BASE_LITERAL__); } catch (e) {}
  try {
    var cookies = document.cookie.split('; ');
    var found = {};
    for (var i = 0; i < cookies.length; i++) {
      var kv = cookies[i].split('=');
      var k = kv.shift();
      if (k === 'fachuan_access' || k === 'fachuan_refresh') {
        try { found[k] = decodeURIComponent(kv.join('=')); } catch (e) {}
      }
    }
    if (found['fachuan_access']) {
      localStorage.setItem('access_token', found['fachuan_access']);
    }
    if (found['fachuan_refresh']) {
      localStorage.setItem('refresh_token', found['fachuan_refresh']);
    }
  } catch (e) {}
  if (window.__fachuanFetchPatched) return;
  window.__fachuanFetchPatched = true;
  var pending = {};
  var seq = 0;
  window.__fachuanResolveRefresh = function (id, payload) {
    var resolve = pending[id];
    if (!resolve) return;
    delete pending[id];
    resolve(payload);
  };
  var origFetch = window.fetch ? window.fetch.bind(window) : null;
  if (!origFetch) return;
  window.fetch = function (input, init) {
    var url = typeof input === 'string' ? input : (input && input.url) || '';
    var method = (init && init.method) || (input && input.method) || 'GET';
    var sameOrigin = false;
    var isRefresh = false;
    try {
      var parsed = new URL(url, location.href);
      // The dev frontend talks to the backend either same-origin (Vite proxy)
      // or cross-origin (api_base_url points at :8002 with CORS enabled). Both
      // must route `/token/refresh` through the native single-flight AuthManager.
      var apiBaseOrigin = '';
      try { apiBaseOrigin = new URL(__API_BASE_LITERAL__).origin; } catch (e) {}
      sameOrigin = parsed.origin === location.origin || (apiBaseOrigin && parsed.origin === apiBaseOrigin);
      isRefresh = parsed.pathname.replace(/\/$/, '').endsWith('/token/refresh');
    } catch (e) { sameOrigin = false; isRefresh = false; }
    if (isRefresh && sameOrigin && String(method).toUpperCase() === 'POST') {
      return new Promise(function (resolve, reject) {
        var id = ++seq;
        var done = false;
        function finish(v) { if (done) return; done = true; delete pending[id]; resolve(v); }
        function abort() {
          if (done) return; done = true; delete pending[id];
          reject(new DOMException('Aborted', 'AbortError'));
        }
        pending[id] = finish;
        var signal = init && init.signal;
        if (signal) {
          if (signal.aborted) { abort(); return; }
          signal.addEventListener('abort', abort, { once: true });
        }
        try {
          window.webkit.messageHandlers.nativeAuth.postMessage({ type: 'refresh', id: id });
        } catch (e) {
          finish(null);
        }
      }).then(function (payload) {
        if (payload && payload.access) {
          return new Response(JSON.stringify({ access: payload.access, refresh: payload.refresh }), {
            status: 200, headers: { 'Content-Type': 'application/json' }
          });
        }
        return new Response(JSON.stringify({ detail: 'refresh failed' }), {
          status: 401, headers: { 'Content-Type': 'application/json' }
        });
      });
    }
    return origFetch(input, init);
  };
})();"#;
    template
        .replace("__API_BASE_LITERAL__", &js_string_literal(api_base))
        .replace("__NONCE_LITERAL__", &js_string_literal(nonce))
}

/// Normalize a port: default ports (80/443) and `0` collapse to `None`.
pub fn normalized_port(scheme: &str, port: Option<u16>) -> Option<u16> {
    match port {
        Some(0) | None => None,
        Some(80) if scheme == "http" => None,
        Some(443) if scheme == "https" => None,
        Some(port) => Some(port),
    }
}

/// Origin key: `scheme://host[:port]` with normalized scheme/host/port.
pub fn origin_key(scheme: Option<&str>, host: Option<&str>, port: Option<u16>) -> Option<String> {
    let scheme = scheme?.to_ascii_lowercase();
    if scheme != "http" && scheme != "https" {
        return None;
    }
    let host = host?.to_ascii_lowercase();
    if host.is_empty() {
        return None;
    }
    match normalized_port(&scheme, port) {
        Some(port) => Some(format!("{scheme}://{host}:{port}")),
        None => Some(format!("{scheme}://{host}")),
    }
}

pub fn origin_key_of(url: &Url) -> Option<String> {
    origin_key(Some(url.scheme()), url.host_str(), url.port())
}

pub fn is_loopback(url: &Url) -> bool {
    matches!(
        url.host_str().map(|host| host.to_ascii_lowercase()).as_deref(),
        Some("127.0.0.1") | Some("localhost") | Some("::1") | Some("[::1]")
    )
}

/// Allowed navigation origins: the Web entry origin itself; when it is a
/// loopback address also `127.0.0.1` and `localhost` on the same scheme/port.
pub fn allowed_origins(web_url: &Url) -> HashSet<String> {
    let mut allowed = HashSet::new();
    if let Some(own) = origin_key_of(web_url) {
        allowed.insert(own);
    }
    if is_loopback(web_url) {
        let scheme = web_url.scheme().to_ascii_lowercase();
        let port = web_url.port().or_else(|| {
            if scheme == "https" {
                Some(443)
            } else {
                Some(80)
            }
        });
        for host in ["127.0.0.1", "localhost"] {
            if let Some(alias) = origin_key(Some(&scheme), Some(host), port) {
                allowed.insert(alias);
            }
        }
    }
    allowed
}

pub fn is_allowed(url: &Url, allowed: &HashSet<String>) -> bool {
    origin_key_of(url)
        .map(|key| allowed.contains(&key))
        .unwrap_or(false)
}

pub fn is_http_url(url: &Url) -> bool {
    matches!(url.scheme(), "http" | "https")
}

/// Cloudflare Access login URL (`*.cloudflareaccess.com/cdn-cgi/access/login/<host>`).
pub fn is_access_login_url(url: &Url) -> bool {
    let Some(host) = url.host_str() else {
        return false;
    };
    host.to_ascii_lowercase().ends_with(".cloudflareaccess.com")
        && url.path().starts_with("/cdn-cgi/access/login")
}

/// Whether two URLs share the same normalized origin.
#[allow(dead_code)]
pub fn same_origin(left: &Url, right: &Url) -> bool {
    match (origin_key_of(left), origin_key_of(right)) {
        (Some(left), Some(right)) => left == right,
        _ => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn allowed_origins_includes_loopback_aliases_and_rejects_foreign_hosts() {
        let entry = Url::parse("http://127.0.0.1:5090").unwrap();
        let allowed = allowed_origins(&entry);
        assert!(is_allowed(&Url::parse("http://localhost:5090/cases").unwrap(), &allowed));
        assert!(is_allowed(&Url::parse("http://127.0.0.1:5090/").unwrap(), &allowed));
        assert!(!is_allowed(&Url::parse("http://127.0.0.1:8002/").unwrap(), &allowed));
        assert!(!is_allowed(&Url::parse("https://evil.example.test/").unwrap(), &allowed));
    }

    /// 注入脚本必须带上本次导航的 nonce，并给 `postMessage` 装上附 nonce 的 wrapper（UX-208）。
    #[test]
    fn bootstrap_script_embeds_nonce_and_wraps_post_message() {
        let script = bootstrap_script("http://127.0.0.1:8002/api/v1", "nonce-abc");
        assert!(script.contains("\"nonce-abc\""));
        assert!(script.contains("msg.__nonce = __fachuanNonce"));
        assert!(script.contains("Object.defineProperty(__bridge, 'postMessage'"));
        assert!(script.contains("configurable: false"));
        assert!(script.contains("writable: false"));
        assert!(script.contains("http://127.0.0.1:8002/api/v1"));
    }

    #[test]
    fn detects_cloudflare_access_login_urls() {
        let ok = Url::parse("https://firm.cloudflareaccess.com/cdn-cgi/access/login/app.xlaw.top").unwrap();
        let bad = Url::parse("https://app.xlaw.top/cdn-cgi/access/login/app.xlaw.top").unwrap();
        assert!(is_access_login_url(&ok));
        assert!(!is_access_login_url(&bad));
    }
}
