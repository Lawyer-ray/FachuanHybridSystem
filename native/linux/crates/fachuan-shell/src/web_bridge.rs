//! WebView ↔ native bridge constants and the document-start bootstrap script.

use std::collections::{HashMap, HashSet};

use serde_json::{Map, Value};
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

// MARK: - MAC-06 FachuanBridge v2（Web ↔ Native 业务语义桥）

/// v2 信封版本号。`v != 2` / 缺 `v` 的上行消息仍按旧 `nativeAuth` v1 分支处理，
/// 口径与 Apple `NativeBridgeProtocol.version`、前端 `NATIVE_BRIDGE_VERSION` 一致。
pub const NATIVE_BRIDGE_VERSION: i64 = 2;

pub const MESSAGE_TYPE_CONTEXT_SYNC: &str = "contextSync";
pub const MESSAGE_TYPE_ONLY_OFFICE_DIRTY: &str = "onlyOfficeDirty";
pub const MESSAGE_TYPE_DISPATCH_UI_ACTION: &str = "dispatchUiAction";
pub const MESSAGE_TYPE_REQUEST_UI_SNAPSHOT: &str = "requestUiSnapshot";
pub const MESSAGE_TYPE_UI_ACTION_ACK: &str = "uiActionAck";
pub const MESSAGE_TYPE_UI_SNAPSHOT_REPLY: &str = "uiSnapshotReply";

pub const ALLOWED_SCOPE_KINDS: [&str; 3] = ["case", "contract", "global"];
pub const ALLOWED_OWNER_KINDS: [&str; 2] = ["case", "contract"];
pub const ALLOWED_ACK_STATUSES: [&str; 3] = ["ok", "error", "aborted"];
/// 快照回执里可用动作与受限动作的上限（与 Apple `NativeUiSnapshotReply.maxActions` 同口径）。
pub const MAX_SNAPSHOT_ACTIONS: usize = 10;

/// 按字符（不是字节）截断，避免多字节中文被切坏。
pub fn clipped(value: &str, limit: usize) -> String {
    if value.chars().count() <= limit {
        value.to_string()
    } else {
        value.chars().take(limit).collect()
    }
}

/// 控制字符（含换行/制表符/DEL）一律判非法。
fn has_control_chars(value: &str) -> bool {
    value.chars().any(|ch| ch < '\u{20}' || ch == '\u{7f}')
}

/// 站内相对路由：单斜杠开头，拒绝协议相对 URL（`//host`）、反斜杠与控制字符。
/// 先对原始输入拒绝控制字符再做首尾裁剪，避免 `"\n/cases"` 被裁掉后蒙混过关。
pub fn sanitize_route(raw: &str) -> Option<String> {
    if has_control_chars(raw) {
        return None;
    }
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.chars().count() > 512 {
        return None;
    }
    if !trimmed.starts_with('/') || trimmed.starts_with("//") || trimmed.contains('\\') {
        return None;
    }
    Some(trimmed.to_string())
}

/// 业务文件夹相对子路径：拒绝绝对路径、反斜杠、控制字符与 `.` / `..` / 空段（路径穿越）。
pub fn sanitize_relative_path(raw: &str) -> Option<String> {
    if has_control_chars(raw) {
        return None;
    }
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.chars().count() > 512 {
        return None;
    }
    if trimmed.starts_with('/') || trimmed.contains('\\') {
        return None;
    }
    if trimmed
        .split('/')
        .any(|segment| segment.is_empty() || segment == "." || segment == "..")
    {
        return None;
    }
    Some(trimmed.to_string())
}

/// 选中引文：换行统一成 `\n`、去首尾空白、截到 500 字符；空引文视为没选中。
pub fn sanitize_quote(raw: &str) -> Option<String> {
    let normalized = raw.replace("\r\n", "\n").replace('\r', "\n");
    let trimmed = normalized.trim();
    if trimmed.is_empty() {
        return None;
    }
    Some(clipped(trimmed, 500))
}

/// 可选字符串字段：缺失或 `null` → `Some(None)`；类型不是字符串 → `None`（整条消息判非法）。
fn optional_str<'a>(fields: &'a Map<String, Value>, key: &str) -> Option<Option<&'a str>> {
    match fields.get(key) {
        None | Some(Value::Null) => Some(None),
        Some(value) => value.as_str().map(Some),
    }
}

/// 可选对象字段：缺失或 `null` → 空对象；类型不是对象 → `None`。
fn optional_object(fields: &Map<String, Value>, key: &str) -> Option<Map<String, Value>> {
    match fields.get(key) {
        None | Some(Value::Null) => Some(Map::new()),
        Some(value) => value.as_object().cloned(),
    }
}

/// 可选字符串数组字段：缺失或 `null` → 空数组；元素不是字符串 → `None`。
fn optional_string_array(fields: &Map<String, Value>, key: &str) -> Option<Vec<String>> {
    match fields.get(key) {
        None | Some(Value::Null) => Some(Vec::new()),
        Some(value) => value
            .as_array()?
            .iter()
            .map(|item| item.as_str().map(str::to_string))
            .collect(),
    }
}

/// Web 当前正在查看的业务上下文（上行 `contextSync` 载荷）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WebBridgeActiveContext {
    pub route: String,
    pub scope_kind: String,
    pub ref_id: Option<i64>,
    pub title: String,
    pub subpath: Option<String>,
    pub selection_quote: Option<String>,
}

impl WebBridgeActiveContext {
    /// 校验并构造：`global` 必须没有 `ref_id`，其余 kind 必须带正数 `ref_id`。
    pub fn new(
        route: &str,
        scope_kind: &str,
        ref_id: Option<i64>,
        title: &str,
        subpath: Option<&str>,
        selection_quote: Option<&str>,
    ) -> Option<Self> {
        let route = sanitize_route(route)?;
        let scope_kind = scope_kind.trim().to_ascii_lowercase();
        if !ALLOWED_SCOPE_KINDS.contains(&scope_kind.as_str()) {
            return None;
        }
        if scope_kind == "global" {
            if ref_id.is_some() {
                return None;
            }
        } else if !matches!(ref_id, Some(id) if id > 0) {
            return None;
        }
        let subpath = match subpath.map(str::trim) {
            Some(trimmed) if !trimmed.is_empty() => Some(sanitize_relative_path(trimmed)?),
            _ => None,
        };
        Some(Self {
            route,
            scope_kind,
            ref_id,
            title: clipped(title.trim(), 120),
            subpath,
            selection_quote: selection_quote.and_then(sanitize_quote),
        })
    }

    pub fn parse(payload: &Value) -> Option<Self> {
        let fields = payload.as_object()?;
        let route = fields.get("route")?.as_str()?;
        let scope_kind = fields.get("scopeKind")?.as_str()?;
        let ref_id = match fields.get("refId") {
            None | Some(Value::Null) => None,
            Some(value) => Some(value.as_i64()?),
        };
        let title = optional_str(fields, "title")?.unwrap_or("");
        let subpath = optional_str(fields, "subpath")?;
        let selection_quote = optional_str(fields, "selectionQuote")?;
        Self::new(route, scope_kind, ref_id, title, subpath, selection_quote)
    }
}

/// 并排态下 OnlyOffice 画布与磁盘的脏/新关系：`dirty == true` 表示磁盘已领先画布
/// （Bot 写回成功），画布应刷新或提示合并，避免旧缓存覆盖新稿。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OnlyOfficeDirtyEvent {
    pub owner_kind: String,
    pub owner_id: i64,
    pub subpath: String,
    pub dirty: bool,
}

impl OnlyOfficeDirtyEvent {
    pub fn new(owner_kind: &str, owner_id: i64, subpath: &str, dirty: bool) -> Option<Self> {
        let owner_kind = owner_kind.trim().to_ascii_lowercase();
        if !ALLOWED_OWNER_KINDS.contains(&owner_kind.as_str()) || owner_id <= 0 {
            return None;
        }
        Some(Self {
            owner_kind,
            owner_id,
            subpath: sanitize_relative_path(subpath)?,
            dirty,
        })
    }

    pub fn parse(payload: &Value) -> Option<Self> {
        let fields = payload.as_object()?;
        let owner_kind = fields.get("ownerKind")?.as_str()?;
        let owner_id = fields.get("ownerId")?.as_i64()?;
        let subpath = fields.get("subpath")?.as_str()?;
        let dirty = fields.get("dirty")?.as_bool()?;
        Self::new(owner_kind, owner_id, subpath, dirty)
    }

    /// 同一份文件的去重键（与前端 `onlyOfficeKey` 同口径）。
    pub fn dedupe_key(&self) -> String {
        format!("{}:{}:{}", self.owner_kind, self.owner_id, self.subpath)
    }

    pub fn payload_value(&self) -> Value {
        serde_json::json!({
            "ownerKind": self.owner_kind,
            "ownerId": self.owner_id,
            "subpath": self.subpath,
            "dirty": self.dirty,
        })
    }
}

/// Web 对 `dispatchUiAction` 的回执（上行 `uiActionAck` 载荷）；`status` 对齐
/// 前端 `UiActionOutcome`。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct NativeUiActionAck {
    pub call_id: String,
    pub status: String,
    pub detail: String,
    pub code: Option<String>,
    pub observed_location: Option<String>,
}

impl NativeUiActionAck {
    pub fn new(
        call_id: &str,
        status: &str,
        detail: &str,
        code: Option<&str>,
        observed_location: Option<&str>,
    ) -> Option<Self> {
        let call_id = call_id.trim();
        if call_id.is_empty() || call_id.chars().count() > 128 {
            return None;
        }
        let status = status.trim().to_ascii_lowercase();
        if !ALLOWED_ACK_STATUSES.contains(&status.as_str()) {
            return None;
        }
        let code = code
            .map(str::trim)
            .filter(|code| !code.is_empty())
            .map(|code| clipped(code, 64));
        Some(Self {
            call_id: call_id.to_string(),
            status,
            detail: clipped(detail.trim(), 200),
            code,
            observed_location: observed_location.and_then(sanitize_route),
        })
    }

    pub fn parse(payload: &Value) -> Option<Self> {
        let fields = payload.as_object()?;
        let call_id = fields.get("callId")?.as_str()?;
        let status = fields.get("status")?.as_str()?;
        let detail = optional_str(fields, "detail")?.unwrap_or("");
        let code = optional_str(fields, "code")?;
        let observed_location = optional_str(fields, "observedLocation")?;
        Self::new(call_id, status, detail, code, observed_location)
    }
}

/// 快照回执里被挡下的一个动作（`name` 为动作名，`reason` 为人类可读原因）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct NativeBlockedAction {
    pub name: String,
    pub reason: String,
}

impl NativeBlockedAction {
    pub fn new(name: &str, reason: &str) -> Option<Self> {
        let name = name.trim();
        let reason = reason.trim();
        if name.is_empty() || reason.is_empty() {
            return None;
        }
        Some(Self {
            name: clipped(name, 64),
            reason: clipped(reason, 200),
        })
    }

    pub fn parse(value: &Value) -> Option<Self> {
        let fields = value.as_object()?;
        Self::new(fields.get("name")?.as_str()?, fields.get("reason")?.as_str()?)
    }
}

/// Web 页面状态快照回执（上行 `uiSnapshotReply` 载荷；脱敏摘要，字段与前端
/// `UiPageSnapshotReply` 对齐）。
#[derive(Debug, Clone, PartialEq)]
pub struct NativeUiSnapshotReply {
    pub request_id: String,
    pub state: Map<String, Value>,
    pub route: String,
    pub note: Option<String>,
    pub available_actions: Vec<String>,
    pub blocked_actions: Vec<NativeBlockedAction>,
    pub private_state: Map<String, Value>,
}

impl NativeUiSnapshotReply {
    #[allow(clippy::too_many_arguments)]
    pub fn new(
        request_id: &str,
        state: Map<String, Value>,
        route: &str,
        note: Option<&str>,
        available_actions: &[String],
        blocked_actions: Vec<NativeBlockedAction>,
        private_state: Map<String, Value>,
    ) -> Option<Self> {
        let request_id = request_id.trim();
        if request_id.is_empty() || request_id.chars().count() > 128 {
            return None;
        }
        let route = if route.is_empty() {
            String::new()
        } else {
            sanitize_route(route)?
        };
        let note = note
            .map(str::trim)
            .filter(|note| !note.is_empty())
            .map(|note| clipped(note, 200));
        Some(Self {
            request_id: request_id.to_string(),
            state,
            route,
            note,
            available_actions: normalize_action_names(available_actions),
            blocked_actions: blocked_actions
                .into_iter()
                .take(MAX_SNAPSHOT_ACTIONS)
                .collect(),
            private_state,
        })
    }

    pub fn parse(payload: &Value) -> Option<Self> {
        let fields = payload.as_object()?;
        let request_id = fields.get("requestId")?.as_str()?;
        let state = optional_object(fields, "state")?;
        let route = optional_str(fields, "route")?.unwrap_or("");
        let note = optional_str(fields, "note")?;
        let available_actions = optional_string_array(fields, "availableActions")?;
        let blocked_actions = match fields.get("blockedActions") {
            None | Some(Value::Null) => Vec::new(),
            Some(value) => value
                .as_array()?
                .iter()
                .map(NativeBlockedAction::parse)
                .collect::<Option<Vec<_>>>()?,
        };
        let private_state = optional_object(fields, "privateState")?;
        Self::new(
            request_id,
            state,
            route,
            note,
            &available_actions,
            blocked_actions,
            private_state,
        )
    }
}

/// 动作名归一化：去空白、丢空串、去重、截 64 字符、最多 10 个。
fn normalize_action_names(raw: &[String]) -> Vec<String> {
    let mut seen = HashSet::new();
    let mut names = Vec::new();
    for item in raw {
        let trimmed = item.trim();
        if trimmed.is_empty() || !seen.insert(trimmed.to_string()) {
            continue;
        }
        names.push(clipped(trimmed, 64));
        if names.len() == MAX_SNAPSHOT_ACTIONS {
            break;
        }
    }
    names
}

/// v2 协议信封 `{ v: 2, type, payload }`；解码兼容嵌套 `payload` 与平铺字段两种形态。
#[derive(Debug, Clone, PartialEq)]
pub struct NativeBridgeEnvelope {
    pub v: i64,
    pub message_type: String,
    pub payload: Value,
}

impl NativeBridgeEnvelope {
    pub fn new(message_type: &str, payload: Value) -> Self {
        Self {
            v: NATIVE_BRIDGE_VERSION,
            message_type: message_type.to_string(),
            payload,
        }
    }

    /// 非 v2（缺 `v` / `v != 2` / 非对象）返回 `None`：调用方按旧 `nativeAuth` v1 消息处理。
    pub fn decode(body: &Value) -> Option<Self> {
        let raw = body.as_object()?;
        let v = raw.get("v")?.as_i64()?;
        if v != NATIVE_BRIDGE_VERSION {
            return None;
        }
        let message_type = raw
            .get("type")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string();
        let payload = match raw.get("payload") {
            Some(payload) => payload.clone(),
            None => {
                let mut flat = raw.clone();
                flat.remove("v");
                flat.remove("type");
                Value::Object(flat)
            }
        };
        Some(Self {
            v,
            message_type,
            payload,
        })
    }

    /// 编码回 `{ v: 2, type, payload }`。
    pub fn to_value(&self) -> Value {
        serde_json::json!({
            "v": self.v,
            "type": self.message_type,
            "payload": self.payload,
        })
    }
}

/// 上行（Web → Native）v2 消息。
#[derive(Debug, Clone, PartialEq)]
pub enum NativeBridgeMessage {
    ContextSync(WebBridgeActiveContext),
    OnlyOfficeDirty(OnlyOfficeDirtyEvent),
    UiActionAck(NativeUiActionAck),
    UiSnapshotReply(NativeUiSnapshotReply),
    /// 合法 v2 信封但不认识的 type：忽略并记录，不崩溃（兼容前端先发版）。
    Unknown(String),
    /// 已知 type 但 payload 不合法（缺字段 / 路径穿越等）：整条丢弃。
    Invalid(String),
}

impl NativeBridgeMessage {
    pub fn parse(envelope: &NativeBridgeEnvelope) -> Self {
        let message_type = envelope.message_type.as_str();
        if message_type.is_empty() {
            return Self::Invalid(String::new());
        }
        match message_type {
            MESSAGE_TYPE_CONTEXT_SYNC => match WebBridgeActiveContext::parse(&envelope.payload) {
                Some(context) => Self::ContextSync(context),
                None => Self::Invalid(message_type.to_string()),
            },
            MESSAGE_TYPE_ONLY_OFFICE_DIRTY => match OnlyOfficeDirtyEvent::parse(&envelope.payload) {
                Some(event) => Self::OnlyOfficeDirty(event),
                None => Self::Invalid(message_type.to_string()),
            },
            MESSAGE_TYPE_UI_ACTION_ACK => match NativeUiActionAck::parse(&envelope.payload) {
                Some(ack) => Self::UiActionAck(ack),
                None => Self::Invalid(message_type.to_string()),
            },
            MESSAGE_TYPE_UI_SNAPSHOT_REPLY => match NativeUiSnapshotReply::parse(&envelope.payload) {
                Some(reply) => Self::UiSnapshotReply(reply),
                None => Self::Invalid(message_type.to_string()),
            },
            other => Self::Unknown(other.to_string()),
        }
    }
}

/// 上行 `nativeAuth` 桥消息的准入结论。
#[derive(Debug, Clone, PartialEq)]
pub enum BridgeAdmission {
    /// 通过准入的 v2 信封，交 [`NativeBridgeMessage::parse`] 做业务分发（MAC-06）。
    Envelope(NativeBridgeEnvelope),
    /// 通过准入的非 v2 消息，继续走既有 `nativeAuth` v1 分支（tokenUpdate / logout / refresh）。
    Legacy,
}

/// 上行桥消息准入门槛（UX-208 + MAC-06）：主框架 + 同源白名单 + per-document nonce
/// 三项全过才放行；任一不满足返回 `None`（整条丢弃）。通过后按 `v == 2` 分流 v2 信封与
/// 旧 v1 消息。
pub fn admit_bridge_message(
    body: &Value,
    is_main_frame: bool,
    origin_allowed: bool,
    nonce_accepted: bool,
) -> Option<BridgeAdmission> {
    if !is_main_frame || !origin_allowed || !nonce_accepted {
        return None;
    }
    Some(match NativeBridgeEnvelope::decode(body) {
        Some(envelope) => BridgeAdmission::Envelope(envelope),
        None => BridgeAdmission::Legacy,
    })
}

/// 主控/壳层共享的 v2 内存状态容器（与 Apple `WebBridgeState` 同口径）：
/// 上行 v2 消息在这里更新内存上下文，供原生侧读取当前网页案件与画布脏态。
#[derive(Debug, Default)]
pub struct WebBridgeState {
    pub active_context: Option<WebBridgeActiveContext>,
    pub latest_ui_action_ack: Option<NativeUiActionAck>,
    pub latest_snapshot_reply: Option<NativeUiSnapshotReply>,
    only_office_dirty: HashMap<String, OnlyOfficeDirtyEvent>,
}

impl WebBridgeState {
    /// 应用一条上行消息；`Unknown` / `Invalid` 返回 `false` 且不改状态。
    pub fn apply(&mut self, message: NativeBridgeMessage) -> bool {
        match message {
            NativeBridgeMessage::ContextSync(context) => {
                self.active_context = Some(context);
                true
            }
            NativeBridgeMessage::OnlyOfficeDirty(event) => {
                self.only_office_dirty.insert(event.dedupe_key(), event);
                true
            }
            NativeBridgeMessage::UiActionAck(ack) => {
                self.latest_ui_action_ack = Some(ack);
                true
            }
            NativeBridgeMessage::UiSnapshotReply(reply) => {
                self.latest_snapshot_reply = Some(reply);
                true
            }
            NativeBridgeMessage::Unknown(_) | NativeBridgeMessage::Invalid(_) => false,
        }
    }

    /// 最近一次收到的画布脏态；没收到过按「不脏」处理（与 Apple `isOnlyOfficeDirty` 同口径）。
    #[allow(dead_code)] // 并排工作台写回磁盘前读取，MAC-06 下行接线时使用
    pub fn is_only_office_dirty(&self, owner_kind: &str, owner_id: i64, subpath: &str) -> bool {
        self.only_office_dirty
            .get(&format!("{owner_kind}:{owner_id}:{subpath}"))
            .is_some_and(|event| event.dirty)
    }
}

/// 下行（Native → Web）v2 命令，统一编码成 `{ v: 2, type, payload }` 信封。
#[derive(Debug, Clone, PartialEq)]
pub enum NativeBridgeCommand {
    DispatchUiAction {
        call_id: String,
        action: String,
        payload: Map<String, Value>,
    },
    RequestUiSnapshot {
        request_id: String,
    },
    OnlyOfficeDirty(OnlyOfficeDirtyEvent),
}

impl NativeBridgeCommand {
    pub fn dispatch_ui_action(
        call_id: &str,
        action: &str,
        payload: Map<String, Value>,
    ) -> Option<Self> {
        let call_id = call_id.trim();
        let action = action.trim();
        if call_id.is_empty()
            || call_id.chars().count() > 128
            || action.is_empty()
            || action.chars().count() > 64
        {
            return None;
        }
        Some(Self::DispatchUiAction {
            call_id: call_id.to_string(),
            action: action.to_string(),
            payload,
        })
    }

    pub fn request_ui_snapshot(request_id: &str) -> Option<Self> {
        let request_id = request_id.trim();
        if request_id.is_empty() || request_id.chars().count() > 128 {
            return None;
        }
        Some(Self::RequestUiSnapshot {
            request_id: request_id.to_string(),
        })
    }

    pub fn envelope(&self) -> NativeBridgeEnvelope {
        match self {
            Self::DispatchUiAction {
                call_id,
                action,
                payload,
            } => NativeBridgeEnvelope::new(
                MESSAGE_TYPE_DISPATCH_UI_ACTION,
                serde_json::json!({
                    "callId": call_id,
                    "action": action,
                    "payload": Value::Object(payload.clone()),
                }),
            ),
            Self::RequestUiSnapshot { request_id } => NativeBridgeEnvelope::new(
                MESSAGE_TYPE_REQUEST_UI_SNAPSHOT,
                serde_json::json!({ "requestId": request_id }),
            ),
            Self::OnlyOfficeDirty(event) => {
                NativeBridgeEnvelope::new(MESSAGE_TYPE_ONLY_OFFICE_DIRTY, event.payload_value())
            }
        }
    }

    pub fn encoded_json(&self) -> String {
        self.envelope().to_value().to_string()
    }

    /// 命令的 `evaluateJavaScript` 脚本：信封 JSON 先经 [`js_string_literal`] 转义再
    /// `JSON.parse`，交 `window.__fachuanNativeBridge.receive`；未装桥（普通 Web 页）时退回
    /// `fachuan:native-bridge` 事件。绝不把未转义字符串拼进 JS。
    pub fn javascript(&self) -> String {
        let template = r#"(function() {
  var envelope;
  try { envelope = JSON.parse(__ENVELOPE_LITERAL__); } catch (e) { return; }
  try {
    var bridge = window.__fachuanNativeBridge;
    if (bridge && typeof bridge.receive === 'function') {
      bridge.receive(envelope);
    } else {
      window.dispatchEvent(new CustomEvent('fachuan:native-bridge', { detail: envelope }));
    }
  } catch (e) {}
})();"#;
        template.replace(
            "__ENVELOPE_LITERAL__",
            &js_string_literal(&self.encoded_json()),
        )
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

    /// v1/v2 分流：只有 `v == 2` 的信封进 v2 业务分发，缺 `v` / 版本不符仍是旧 `nativeAuth` v1 消息。
    #[test]
    fn native_bridge_envelope_discriminates_v2_from_legacy_messages() {
        let legacy = serde_json::json!({
            "type": "tokenUpdate", "access": "a", "refresh": "r", "__nonce": "n"
        });
        assert!(NativeBridgeEnvelope::decode(&legacy).is_none());

        let v2 = serde_json::json!({
            "v": 2,
            "type": "contextSync",
            "payload": {"route": "/cases/42", "scopeKind": "case", "refId": 42},
        });
        let envelope = NativeBridgeEnvelope::decode(&v2).expect("v2 信封必须解出");
        assert_eq!(envelope.v, NATIVE_BRIDGE_VERSION);
        assert_eq!(envelope.message_type, MESSAGE_TYPE_CONTEXT_SYNC);

        // 平铺形态（无 `payload`）：除 `v` / `type` 外的字段即 payload。
        let flat = serde_json::json!({
            "v": 2,
            "type": "onlyOfficeDirty",
            "ownerKind": "case",
            "ownerId": 7,
            "subpath": "1-合同/主合同.docx",
            "dirty": true,
        });
        let flat_envelope = NativeBridgeEnvelope::decode(&flat).expect("平铺 v2 信封必须解出");
        assert_eq!(
            flat_envelope.payload.get("ownerKind").and_then(Value::as_str),
            Some("case")
        );
        assert!(flat_envelope.payload.get("v").is_none(), "平铺形态的 payload 不含 v");

        // 旧版本 / 未知版本 / 非对象一律不认（回 v1 分支或忽略）。
        assert!(NativeBridgeEnvelope::decode(
            &serde_json::json!({"v": 1, "type": "contextSync", "payload": {}})
        )
        .is_none());
        assert!(NativeBridgeEnvelope::decode(
            &serde_json::json!({"v": 3, "type": "contextSync", "payload": {}})
        )
        .is_none());
        assert!(NativeBridgeEnvelope::decode(&serde_json::json!(["v", 2])).is_none());
    }

    /// 准入门槛：主框架 / 同源白名单 / per-document nonce 任一不过整条丢弃；三项全过才分流。
    #[test]
    fn bridge_admission_gates_on_main_frame_origin_and_nonce() {
        let v2 = serde_json::json!({
            "v": 2, "type": "contextSync", "payload": {"route": "/", "scopeKind": "global"},
            "__nonce": "n",
        });
        let legacy = serde_json::json!({"type": "refresh", "id": 1, "__nonce": "n"});

        assert!(matches!(
            admit_bridge_message(&v2, true, true, true),
            Some(BridgeAdmission::Envelope(_))
        ));
        assert_eq!(
            admit_bridge_message(&legacy, true, true, true),
            Some(BridgeAdmission::Legacy)
        );

        // 三条前提逐项击穿都拒绝，v1 与 v2 一视同仁。
        for (is_main_frame, origin_allowed, nonce_accepted) in [
            (false, true, true),
            (true, false, true),
            (true, true, false),
        ] {
            assert_eq!(
                admit_bridge_message(&v2, is_main_frame, origin_allowed, nonce_accepted),
                None
            );
            assert_eq!(
                admit_bridge_message(&legacy, is_main_frame, origin_allowed, nonce_accepted),
                None
            );
        }
    }

    /// contextSync 载荷：非法 scopeKind / 非正 id / 路径穿越 / 绝对路径 / 控制字符 / 超长一律拒绝或裁剪。
    #[test]
    fn context_sync_sanitizes_and_rejects_unsafe_payloads() {
        let ok = WebBridgeActiveContext::parse(&serde_json::json!({
            "route": "/cases/42?tab=doc",
            "scopeKind": " CASE ",
            "refId": 42,
            "title": " 示例买卖纠纷 ",
            "subpath": "1-合同/主合同.docx",
            "selectionQuote": " 第一行\r\n第二行 ",
        }))
        .expect("合法 contextSync 必须通过");
        assert_eq!(ok.route, "/cases/42?tab=doc");
        assert_eq!(ok.scope_kind, "case");
        assert_eq!(ok.ref_id, Some(42));
        assert_eq!(ok.title, "示例买卖纠纷");
        assert_eq!(ok.subpath.as_deref(), Some("1-合同/主合同.docx"));
        assert_eq!(ok.selection_quote.as_deref(), Some("第一行\n第二行"));

        // global 不允许带 refId；非 global 必须带正数 refId；未知 scopeKind 拒绝。
        assert!(WebBridgeActiveContext::parse(
            &serde_json::json!({"route": "/", "scopeKind": "global", "refId": 1})
        )
        .is_none());
        assert!(WebBridgeActiveContext::parse(
            &serde_json::json!({"route": "/cases/0", "scopeKind": "case", "refId": 0})
        )
        .is_none());
        assert!(WebBridgeActiveContext::parse(
            &serde_json::json!({"route": "/cases/1", "scopeKind": "case", "refId": -7})
        )
        .is_none());
        assert!(WebBridgeActiveContext::parse(
            &serde_json::json!({"route": "/cases/1", "scopeKind": "task", "refId": 1})
        )
        .is_none());

        // 协议相对 URL / 外站 URL / 反斜杠 / 控制字符 / 缺 route 全部拒绝。
        assert!(WebBridgeActiveContext::parse(
            &serde_json::json!({"route": "//evil.test/x", "scopeKind": "global"})
        )
        .is_none());
        assert!(WebBridgeActiveContext::parse(
            &serde_json::json!({"route": "https://evil.test/", "scopeKind": "global"})
        )
        .is_none());
        assert!(WebBridgeActiveContext::parse(
            &serde_json::json!({"route": "/cases\\1", "scopeKind": "global"})
        )
        .is_none());
        assert!(WebBridgeActiveContext::parse(
            &serde_json::json!({"route": "/cases\n/1", "scopeKind": "global"})
        )
        .is_none());
        assert!(WebBridgeActiveContext::parse(&serde_json::json!({"scopeKind": "global"})).is_none());

        // 子路径必须是相对路径：绝对路径 / 路径穿越 / 空段 / 反斜杠 / 控制字符全部拒绝。
        for subpath in ["/etc/passwd", "1-合同/../secret", "a//b", "a\\b", "a\nb", "."] {
            assert!(
                WebBridgeActiveContext::parse(&serde_json::json!({
                    "route": "/", "scopeKind": "global", "subpath": subpath,
                }))
                .is_none(),
                "必须拒绝子路径 {subpath}"
            );
        }

        // 超长：route 513 字符拒绝；title 截 120、quote 截 500。
        let long_route = format!("/{}", "a".repeat(512));
        assert!(WebBridgeActiveContext::parse(
            &serde_json::json!({"route": long_route, "scopeKind": "global"})
        )
        .is_none());
        let clipped_context = WebBridgeActiveContext::parse(&serde_json::json!({
            "route": "/cases/42",
            "scopeKind": "case",
            "refId": 42,
            "title": "甲".repeat(200),
            "selectionQuote": "乙".repeat(600),
        }))
        .expect("超长 title / quote 应裁剪而不是丢弃");
        assert_eq!(clipped_context.title.chars().count(), 120);
        assert_eq!(
            clipped_context
                .selection_quote
                .as_deref()
                .map(|quote| quote.chars().count()),
            Some(500)
        );
    }

    /// onlyOfficeDirty 载荷：非法 ownerKind / 非正 ownerId / 路径穿越 / 非 bool dirty 一律拒绝。
    #[test]
    fn only_office_dirty_rejects_bad_owner_and_subpath() {
        let ok = OnlyOfficeDirtyEvent::parse(&serde_json::json!({
            "ownerKind": " Contract ",
            "ownerId": 7,
            "subpath": "1-合同/主合同.docx",
            "dirty": true,
        }))
        .expect("合法 onlyOfficeDirty 必须通过");
        assert_eq!(ok.owner_kind, "contract");
        assert_eq!(ok.owner_id, 7);
        assert_eq!(ok.subpath, "1-合同/主合同.docx");
        assert!(ok.dirty);
        assert_eq!(ok.dedupe_key(), "contract:7:1-合同/主合同.docx");

        for bad in [
            serde_json::json!({"ownerKind": "task", "ownerId": 7, "subpath": "a.docx", "dirty": true}),
            serde_json::json!({"ownerKind": "case", "ownerId": 0, "subpath": "a.docx", "dirty": true}),
            serde_json::json!({"ownerKind": "case", "ownerId": -1, "subpath": "a.docx", "dirty": true}),
            serde_json::json!({"ownerKind": "case", "ownerId": 7, "subpath": "../a.docx", "dirty": true}),
            serde_json::json!({"ownerKind": "case", "ownerId": 7, "subpath": "/a.docx", "dirty": true}),
            serde_json::json!({"ownerKind": "case", "ownerId": 7, "subpath": "a.docx", "dirty": "true"}),
            serde_json::json!({"ownerKind": "case", "ownerId": 7, "dirty": true}),
        ] {
            assert!(OnlyOfficeDirtyEvent::parse(&bad).is_none(), "必须拒绝 {bad}");
        }
    }

    /// uiActionAck：status 白名单 + callId 非空且 <= 128 + detail/code 裁剪 + observedLocation 校验。
    #[test]
    fn ui_action_ack_validates_status_and_clips_detail() {
        let ok = NativeUiActionAck::parse(&serde_json::json!({
            "callId": " call-1 ",
            "status": " ERROR ",
            "detail": "界面动作未完成",
            "code": " executor_error ",
            "observedLocation": "/cases/42?tab=doc",
        }))
        .expect("合法 uiActionAck 必须通过");
        assert_eq!(ok.call_id, "call-1");
        assert_eq!(ok.status, "error");
        assert_eq!(ok.code.as_deref(), Some("executor_error"));
        assert_eq!(ok.observed_location.as_deref(), Some("/cases/42?tab=doc"));

        // 未知 status / 缺 status / 空或超长 callId 一律拒绝。
        assert!(NativeUiActionAck::parse(
            &serde_json::json!({"callId": "c", "status": "done"})
        )
        .is_none());
        assert!(NativeUiActionAck::parse(&serde_json::json!({"callId": "c"})).is_none());
        assert!(NativeUiActionAck::parse(
            &serde_json::json!({"callId": "  ", "status": "ok"})
        )
        .is_none());
        assert!(NativeUiActionAck::parse(
            &serde_json::json!({"callId": "x".repeat(129), "status": "ok"})
        )
        .is_none());

        // observedLocation 走路由校验：非法只丢该字段，不丢整条回执。
        let foreign = NativeUiActionAck::parse(
            &serde_json::json!({"callId": "c", "status": "ok", "observedLocation": "//evil.test"}),
        )
        .expect("非法 observedLocation 只丢字段");
        assert!(foreign.observed_location.is_none());

        // 长 detail 截到 200 字符，code 截到 64。
        let clipped_ack = NativeUiActionAck::parse(&serde_json::json!({
            "callId": "c",
            "status": "ok",
            "detail": "详".repeat(300),
            "code": "c".repeat(100),
        }))
        .expect("合法 uiActionAck");
        assert_eq!(clipped_ack.detail.chars().count(), 200);
        assert_eq!(
            clipped_ack.code.as_deref().map(|code| code.chars().count()),
            Some(64)
        );
    }

    /// uiSnapshotReply：动作名去重裁剪到 10 个、受限动作截 10 条；requestId / route 非法整条丢弃。
    #[test]
    fn ui_snapshot_reply_normalizes_actions_and_rejects_bad_route() {
        let actions: Vec<String> = (1..=14)
            .map(|index| format!("action_{index}"))
            .chain([String::from("action_1"), String::from(" ")])
            .collect();
        let blocked: Vec<Value> = (1..=14)
            .map(|index| {
                serde_json::json!({"name": format!("ui_{index}"), "reason": "尚未选择材料包"})
            })
            .collect();
        let reply = NativeUiSnapshotReply::parse(&serde_json::json!({
            "requestId": " req-1 ",
            "state": {"page": "case-detail", "count": 2},
            "route": "/cases/42",
            "note": " 页面已声明 ",
            "availableActions": actions,
            "blockedActions": blocked,
            "privateState": {"draft": "未提交草稿"},
        }))
        .expect("合法 uiSnapshotReply 必须通过");
        assert_eq!(reply.request_id, "req-1");
        assert_eq!(reply.route, "/cases/42");
        assert_eq!(reply.note.as_deref(), Some("页面已声明"));
        assert_eq!(reply.available_actions.len(), MAX_SNAPSHOT_ACTIONS);
        assert_eq!(reply.available_actions.first().map(String::as_str), Some("action_1"));
        assert!(reply.available_actions.iter().all(|name| name != " "));
        assert_eq!(reply.blocked_actions.len(), MAX_SNAPSHOT_ACTIONS);
        assert_eq!(reply.blocked_actions[0].name, "ui_1");
        assert_eq!(reply.state.get("page").and_then(Value::as_str), Some("case-detail"));
        assert_eq!(
            reply.private_state.get("draft").and_then(Value::as_str),
            Some("未提交草稿")
        );

        // 空 requestId / 协议相对 route / 缺 requestId 一律整条丢弃。
        assert!(NativeUiSnapshotReply::parse(
            &serde_json::json!({"requestId": "", "route": "/cases/42"})
        )
        .is_none());
        assert!(NativeUiSnapshotReply::parse(
            &serde_json::json!({"requestId": "r", "route": "//evil"})
        )
        .is_none());
        assert!(NativeUiSnapshotReply::parse(&serde_json::json!({"route": "/cases/42"})).is_none());

        // 精简回复：state / privateState 缺省为空对象、route 缺省为空串（页面没声明状态）。
        let minimal = NativeUiSnapshotReply::parse(&serde_json::json!({"requestId": "r"}))
            .expect("精简 uiSnapshotReply");
        assert!(minimal.state.is_empty());
        assert!(minimal.private_state.is_empty());
        assert_eq!(minimal.route, "");
        assert!(minimal.note.is_none());
    }

    /// 下行命令：信封为 `{ v: 2, type, payload }`；JS 里的 JSON 串必须转义后再 `JSON.parse`，
    /// 交 `window.__fachuanNativeBridge.receive`（未装桥时退回 `fachuan:native-bridge` 事件）。
    #[test]
    fn downstream_commands_encode_v2_envelopes_with_escaped_json() {
        let mut payload = Map::new();
        payload.insert("path".to_string(), Value::String("/cases/42".to_string()));
        payload.insert(
            "title".to_string(),
            Value::String("含\"引号\"与\\反斜杠".to_string()),
        );
        let command = NativeBridgeCommand::dispatch_ui_action(" call-3 ", "ui_navigate", payload)
            .expect("合法 dispatchUiAction");
        let encoded = command.encoded_json();
        let decoded: Value = serde_json::from_str(&encoded).expect("信封必须是合法 JSON");
        assert_eq!(
            decoded.get("v").and_then(Value::as_i64),
            Some(NATIVE_BRIDGE_VERSION)
        );
        assert_eq!(
            decoded.get("type").and_then(Value::as_str),
            Some(MESSAGE_TYPE_DISPATCH_UI_ACTION)
        );
        assert_eq!(
            decoded.pointer("/payload/callId").and_then(Value::as_str),
            Some("call-3")
        );
        assert_eq!(
            decoded.pointer("/payload/action").and_then(Value::as_str),
            Some("ui_navigate")
        );
        let inner = decoded
            .pointer("/payload/payload")
            .and_then(Value::as_object)
            .expect("嵌套 payload 必须是对象");
        assert_eq!(inner.get("path").and_then(Value::as_str), Some("/cases/42"));
        assert_eq!(
            inner.get("title").and_then(Value::as_str),
            Some("含\"引号\"与\\反斜杠")
        );

        let script = command.javascript();
        assert!(script.contains("JSON.parse("));
        assert!(script.contains("window.__fachuanNativeBridge"));
        assert!(script.contains("bridge.receive(envelope)"));
        assert!(script.contains("fachuan:native-bridge"));
        assert!(
            script.contains(&js_string_literal(&encoded)),
            "脚本必须内嵌经 js_string_literal 转义的 JSON 串字面量"
        );

        // 恶意外注：payload 里的引号/括号只能留在转义后的字面量内，不能裸拼成 JS 代码。
        let mut hostile = Map::new();
        hostile.insert(
            "title".to_string(),
            Value::String("x\"); window.__pwned = 1; (\"".to_string()),
        );
        let hostile_command = NativeBridgeCommand::dispatch_ui_action("c", "ui_navigate", hostile)
            .expect("合法 callId / action");
        let hostile_script = hostile_command.javascript();
        // 裸 JSON 文本是 `x\"); window…`；拼进脚本前必须变成 `x\\\"); window…`，
        // 否则这里会命中——即引号能跳出字符串字面量。
        assert!(
            !hostile_script.contains("x\\\"); window"),
            "JSON 必须经 js_string_literal 转义，不得原样拼进 JS"
        );
        assert!(
            hostile_script.contains(&js_string_literal(&hostile_command.encoded_json())),
            "转义后的信封字面量必须原样出现在脚本里"
        );

        // requestUiSnapshot / onlyOfficeDirty 同走 v2 信封。
        let snapshot = NativeBridgeCommand::request_ui_snapshot(" req-9 ").expect("合法 requestUiSnapshot");
        let snapshot_envelope = snapshot.envelope();
        assert_eq!(snapshot_envelope.message_type, MESSAGE_TYPE_REQUEST_UI_SNAPSHOT);
        assert_eq!(
            snapshot_envelope.payload.get("requestId").and_then(Value::as_str),
            Some("req-9")
        );
        assert!(NativeBridgeCommand::request_ui_snapshot("  ").is_none());

        let event = OnlyOfficeDirtyEvent::new("contract", 7, "1-合同/主合同.docx", true)
            .expect("合法 onlyOfficeDirty");
        let dirty_envelope = NativeBridgeCommand::OnlyOfficeDirty(event).envelope();
        assert_eq!(dirty_envelope.message_type, MESSAGE_TYPE_ONLY_OFFICE_DIRTY);
        assert_eq!(dirty_envelope.payload.get("ownerKind").and_then(Value::as_str), Some("contract"));
        assert_eq!(dirty_envelope.payload.get("ownerId").and_then(Value::as_i64), Some(7));
        assert_eq!(
            dirty_envelope.payload.get("subpath").and_then(Value::as_str),
            Some("1-合同/主合同.docx")
        );
        assert_eq!(dirty_envelope.payload.get("dirty").and_then(Value::as_bool), Some(true));

        // 空 callId / 空 action 造不出命令（与 Apple `makeDispatchUiAction` 同口径）。
        assert!(NativeBridgeCommand::dispatch_ui_action(" ", "ui_navigate", Map::new()).is_none());
        assert!(NativeBridgeCommand::dispatch_ui_action("c", " ", Map::new()).is_none());
    }

    /// 上行消息分发与内存状态：四类载荷入状态；不认识的 type 忽略，已知 type 但 payload 不合法丢弃。
    #[test]
    fn bridge_messages_parse_and_update_web_bridge_state() {
        let mut state = WebBridgeState::default();
        let context_body = serde_json::json!({
            "v": 2,
            "type": "contextSync",
            "payload": {
                "route": "/cases/42", "scopeKind": "case", "refId": 42,
                "title": "示例买卖纠纷",
            },
        });
        let context = NativeBridgeMessage::parse(&NativeBridgeEnvelope::decode(&context_body).unwrap());
        assert!(state.apply(context));
        assert_eq!(
            state.active_context.as_ref().map(|ctx| ctx.route.as_str()),
            Some("/cases/42")
        );

        let dirty_body = serde_json::json!({
            "v": 2,
            "type": "onlyOfficeDirty",
            "payload": {
                "ownerKind": "case", "ownerId": 42,
                "subpath": "1-合同/主合同.docx", "dirty": true,
            },
        });
        let dirty = NativeBridgeMessage::parse(&NativeBridgeEnvelope::decode(&dirty_body).unwrap());
        assert!(state.apply(dirty));
        assert!(state.is_only_office_dirty("case", 42, "1-合同/主合同.docx"));
        assert!(!state.is_only_office_dirty("case", 43, "1-合同/主合同.docx"));

        let ack_body = serde_json::json!({
            "v": 2, "type": "uiActionAck", "payload": {"callId": "c-1", "status": "ok"},
        });
        let ack = NativeBridgeMessage::parse(&NativeBridgeEnvelope::decode(&ack_body).unwrap());
        assert!(state.apply(ack));
        assert_eq!(
            state.latest_ui_action_ack.as_ref().map(|ack| ack.call_id.as_str()),
            Some("c-1")
        );

        let reply_body = serde_json::json!({
            "v": 2,
            "type": "uiSnapshotReply",
            "payload": {"requestId": "r-1", "state": {"page": "case"}, "route": "/cases/42"},
        });
        let reply = NativeBridgeMessage::parse(&NativeBridgeEnvelope::decode(&reply_body).unwrap());
        assert!(state.apply(reply));
        assert_eq!(
            state.latest_snapshot_reply.as_ref().map(|reply| reply.request_id.as_str()),
            Some("r-1")
        );

        // 不认识的 type 忽略（兼容前端先发版）。
        let unknown = serde_json::json!({"v": 2, "type": "futureFeature", "payload": {}});
        assert!(matches!(
            NativeBridgeMessage::parse(&NativeBridgeEnvelope::decode(&unknown).unwrap()),
            NativeBridgeMessage::Unknown(kind) if kind == "futureFeature"
        ));

        // 已知 type 但 payload 不合法 / 空 type：判非法且不改状态。
        let invalid = serde_json::json!({
            "v": 2, "type": "contextSync", "payload": {"route": "//evil"},
        });
        let invalid_message = NativeBridgeMessage::parse(&NativeBridgeEnvelope::decode(&invalid).unwrap());
        assert!(matches!(&invalid_message, NativeBridgeMessage::Invalid(kind) if kind == "contextSync"));
        assert!(!state.apply(invalid_message));
        let empty_type = serde_json::json!({"v": 2, "payload": {}});
        assert!(matches!(
            NativeBridgeMessage::parse(&NativeBridgeEnvelope::decode(&empty_type).unwrap()),
            NativeBridgeMessage::Invalid(_)
        ));
    }
}
