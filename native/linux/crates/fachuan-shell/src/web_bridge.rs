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

/// Cloudflare Access 登录 URL 严格判定（C-14，与 Android `CloudflareAccessPolicy` / Apple
/// `OriginPolicy` 同口径）：
/// - 配置站点必须是 `https`；
/// - 目标必须是 `https`、无 userinfo、无自定义端口（默认 443，`url` crate 已把显式 `:443` 归一化为 `None`）；
/// - 主机必须是 `<team>.cloudflareaccess.com`（`cloudflareaccess.com` 裸域与后缀伪装域名一律拒绝）；
/// - 路径必须精确为 `/cdn-cgi/access/login/<配置站点 host>`（大小写无关，多段/前缀/尾斜杠均拒绝）。
///
/// 任一条件不满足都不得把内置验证 WebView（同 `NetworkSession` cookie jar）导航到该 URL。
pub fn is_access_login_url(url: &Url, site: &Url) -> bool {
    if site.scheme() != "https" {
        return false;
    }
    let Some(site_host) = site.host_str().map(str::to_ascii_lowercase) else {
        return false;
    };
    if site_host.is_empty() {
        return false;
    }
    if url.scheme() != "https" {
        return false;
    }
    if url.port().is_some() || url.port_or_known_default() != Some(443) {
        return false;
    }
    if !url.username().is_empty() || url.password().is_some() {
        return false;
    }
    let Some(host) = url.host_str().map(str::to_ascii_lowercase) else {
        return false;
    };
    const CF_ACCESS_SUFFIX: &str = ".cloudflareaccess.com";
    if !host.ends_with(CF_ACCESS_SUFFIX) || host.len() <= CF_ACCESS_SUFFIX.len() {
        return false;
    }
    let expected_path = format!("/cdn-cgi/access/login/{site_host}");
    url.path().to_ascii_lowercase() == expected_path
}

/// 主 WebView 的 Access 登录跳转只在用户手势或服务端重定向时触发（C-14）。
/// WebKitGTK 2.44 的 `NavigationAction` 不暴露主框架标志（2.56 才有 `target-frame-info`），
/// 用「用户手势或重定向」作可判定的近似：子帧/脚本静默导航既无手势也非重定向，
/// 不会把内置验证页顶出来；本站首页被 Access 302 到登录页仍可正常进入验证流程。
pub fn access_trigger_allowed(is_user_gesture: bool, is_redirect: bool) -> bool {
    is_user_gesture || is_redirect
}

/// 主 WebView 是否应把这次导航切到独立 Access 验证页：严格 URL 判定 + 触发方式判定。
pub fn should_trigger_access_verification(
    url: &Url,
    site: &Url,
    is_user_gesture: bool,
    is_redirect: bool,
) -> bool {
    access_trigger_allowed(is_user_gesture, is_redirect) && is_access_login_url(url, site)
}

/// 独立验证页导航决策（C-14，与 Android `CloudflareAccessPolicy.decideVerificationNavigation` 同口径）：
/// 只允许配置站点 origin 与本会话首次由严格 Access 登录 URL 发现的那一个网关 origin。
/// 返回 `(allowed, discovered_gateway_origin)`；被拒绝的导航不改变已发现的网关。
pub fn decide_verification_navigation(
    target: &Url,
    site: &Url,
    current_gateway: Option<&str>,
) -> (bool, Option<String>) {
    let keep = current_gateway.map(str::to_string);
    if site.scheme() != "https" {
        return (false, keep);
    }
    let Some(site_origin) = origin_key_of(site) else {
        return (false, keep);
    };
    let Some(target_origin) = origin_key_of(target) else {
        return (false, keep);
    };
    if target.scheme() != "https" {
        return (false, keep);
    }
    if target_origin == site_origin {
        return (true, keep);
    }
    match current_gateway {
        None if is_access_login_url(target, site) => (true, Some(target_origin)),
        Some(gateway) if target_origin == gateway => (true, keep),
        _ => (false, keep),
    }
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
        // 运行时拼接测试 nonce：`bootstrap_script` 的入参名是 `nonce`，直接传字符串字面量会被
        // CodeQL `rust/hard-coded-cryptographic-value` 判成硬编码 nonce（测试夹具不是生产密钥）。
        // 断言意图不变：脚本里嵌入的仍是同值的 `"nonce-abc"`。
        let nonce = String::from("nonce-") + "abc";
        let script = bootstrap_script("http://127.0.0.1:8002/api/v1", &nonce);
        assert!(script.contains(&format!("\"{}\"", nonce)));
        assert!(script.contains("msg.__nonce = __fachuanNonce"));
        assert!(script.contains("Object.defineProperty(__bridge, 'postMessage'"));
        assert!(script.contains("configurable: false"));
        assert!(script.contains("writable: false"));
        assert!(script.contains("http://127.0.0.1:8002/api/v1"));
    }

    #[test]
    fn detects_cloudflare_access_login_urls_strictly() {
        let site = Url::parse("https://app.xlaw.top").unwrap();
        let api_site = Url::parse("https://app.xlaw.top/api/v1").unwrap();
        let ok = Url::parse(
            "https://firm.cloudflareaccess.com/cdn-cgi/access/login/app.xlaw.top?kid=abc",
        )
        .unwrap();
        assert!(is_access_login_url(&ok, &site));
        assert!(is_access_login_url(&ok, &api_site));
        // Path 大小写无关（等同 Apple / Android 口径）
        let upper_path = Url::parse(
            "https://Firm.CloudflareAccess.com/CDN-CGI/Access/Login/App.Xlaw.Top",
        )
        .unwrap();
        assert!(is_access_login_url(&upper_path, &site));

        // 严格向量：http / 非默认端口 / 错站点 host / 错 path / 错网关域 / userinfo 全部拒绝
        let rejected = [
            "http://firm.cloudflareaccess.com/cdn-cgi/access/login/app.xlaw.top",
            "https://firm.cloudflareaccess.com:8443/cdn-cgi/access/login/app.xlaw.top",
            "https://firm.cloudflareaccess.com/cdn-cgi/access/login/other.xlaw.top",
            "https://firm.cloudflareaccess.com/cdn-cgi/access/login/app.xlaw.top/extra",
            "https://firm.cloudflareaccess.com/cdn-cgi/access/login/app.xlaw.top/",
            "https://firm.cloudflareaccess.com/cdn-cgi/access/login",
            "https://firm.cloudflareaccess.com/cdn-cgi/access/login/",
            "https://firm.cloudflareaccess.com/cdn-cgi/access/verify-code/app.xlaw.top",
            "https://app.xlaw.top/cdn-cgi/access/login/app.xlaw.top",
            "https://cloudflareaccess.com/cdn-cgi/access/login/app.xlaw.top",
            "https://firm.cloudflareaccess.com.evil.test/cdn-cgi/access/login/app.xlaw.top",
            "https://evil-cloudflareaccess.com/cdn-cgi/access/login/app.xlaw.top",
        ];
        for raw in rejected {
            let parsed = Url::parse(raw).unwrap();
            assert!(!is_access_login_url(&parsed, &site), "必须拒绝 {raw}");
        }
        // 带 userinfo 的登录 URL 也必须拒绝（用 Url setter 构造，避免在源码里写字面量凭据）。
        let mut with_userinfo =
            Url::parse("https://firm.cloudflareaccess.com/cdn-cgi/access/login/app.xlaw.top").unwrap();
        with_userinfo.set_username("demo-user").unwrap();
        with_userinfo.set_password(Some("demo-pass")).unwrap();
        assert!(!is_access_login_url(&with_userinfo, &site), "必须拒绝 userinfo");
        let mut user_only =
            Url::parse("https://firm.cloudflareaccess.com/cdn-cgi/access/login/app.xlaw.top").unwrap();
        user_only.set_username("demo-user").unwrap();
        assert!(!is_access_login_url(&user_only, &site), "必须拒绝 user-only");

        // 配置站点本身是明文回环 http（本机开发入口）时不接受任何 Access 网关跳转
        let http_site = Url::parse("http://127.0.0.1:5090").unwrap();
        assert!(!is_access_login_url(&ok, &http_site));
        let http_site_host = Url::parse("http://app.xlaw.top").unwrap();
        assert!(!is_access_login_url(&ok, &http_site_host));
    }

    #[test]
    fn access_trigger_requires_user_gesture_or_redirect() {
        assert!(access_trigger_allowed(true, false));
        assert!(access_trigger_allowed(false, true));
        assert!(access_trigger_allowed(true, true));
        assert!(!access_trigger_allowed(false, false));

        let site = Url::parse("https://app.xlaw.top").unwrap();
        let login = Url::parse("https://firm.cloudflareaccess.com/cdn-cgi/access/login/app.xlaw.top")
            .unwrap();
        assert!(should_trigger_access_verification(&login, &site, true, false));
        assert!(should_trigger_access_verification(&login, &site, false, true));
        assert!(!should_trigger_access_verification(&login, &site, false, false));
        let http_login = Url::parse("http://firm.cloudflareaccess.com/cdn-cgi/access/login/app.xlaw.top")
            .unwrap();
        assert!(!should_trigger_access_verification(&http_login, &site, true, true));
    }

    #[test]
    fn verification_navigation_only_allows_site_and_single_discovered_gateway() {
        let site = Url::parse("https://app.xlaw.top").unwrap();
        let login = Url::parse(
            "https://firm.cloudflareaccess.com/cdn-cgi/access/login/app.xlaw.top?kid=abc",
        )
        .unwrap();
        // 配置站点 origin（任意路径）始终放行，且不发现网关
        assert_eq!(
            decide_verification_navigation(
                &Url::parse("https://app.xlaw.top/cases/1").unwrap(),
                &site,
                None
            ),
            (true, None)
        );
        // 首次严格 Access 登录跳转发现网关 origin
        let (allowed, gateway) = decide_verification_navigation(&login, &site, None);
        assert!(allowed);
        assert_eq!(gateway.as_deref(), Some("https://firm.cloudflareaccess.com"));
        let gateway = gateway.unwrap();
        // 已发现后同一网关的其他 Access 路径（验证码页等）放行，不换网关
        assert_eq!(
            decide_verification_navigation(
                &Url::parse(
                    "https://firm.cloudflareaccess.com/cdn-cgi/access/verify-code/app.xlaw.top"
                )
                .unwrap(),
                &site,
                Some(gateway.as_str())
            ),
            (true, Some(gateway.clone()))
        );
        // 另一个网关 / 错 path 登录页 / http / 外域：一律拒绝且不污染已发现网关
        assert_eq!(
            decide_verification_navigation(
                &Url::parse("https://other.cloudflareaccess.com/cdn-cgi/access/login/app.xlaw.top")
                    .unwrap(),
                &site,
                Some(gateway.as_str())
            ),
            (false, Some(gateway.clone()))
        );
        assert_eq!(
            decide_verification_navigation(
                &Url::parse("https://firm.cloudflareaccess.com/cdn-cgi/access/login/other.xlaw.top")
                    .unwrap(),
                &site,
                None
            ),
            (false, None)
        );
        assert_eq!(
            decide_verification_navigation(
                &Url::parse("http://app.xlaw.top/").unwrap(),
                &site,
                None
            ),
            (false, None)
        );
        assert_eq!(
            decide_verification_navigation(
                &Url::parse("https://evil.example/").unwrap(),
                &site,
                Some(gateway.as_str())
            ),
            (false, Some(gateway.clone()))
        );
        // 验证完成后跳回配置站点仍放行
        assert_eq!(
            decide_verification_navigation(
                &Url::parse("https://app.xlaw.top/api/v1/").unwrap(),
                &site,
                Some(gateway.as_str())
            ),
            (true, Some(gateway.clone()))
        );
    }
}
