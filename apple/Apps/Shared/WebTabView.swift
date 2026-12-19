import SwiftUI
import WebKit

#if os(iOS)
import UIKit
#elseif os(macOS)
import AppKit
#endif

// MARK: - 桥协议常量与脚本

/// WebView ↔ 原生桥的常量与脚本生成。
/// 键名与前端 `frontend/src/lib/token.ts`（access_token / refresh_token）和
/// `frontend/src/lib/api.ts`（api_base_url）保持一致。
enum WebBridge {
    static let messageHandlerName = "nativeAuth"
    static let apiBaseURLKey = "api_base_url"
    static let accessTokenKey = "access_token"
    static let refreshTokenKey = "refresh_token"
    static let accessCookieName = "fachuan_access"
    static let refreshCookieName = "fachuan_refresh"

    /// JSON 字符串字面量（含引号），避免手工转义破坏 JS 语法。
    static func jsStringLiteral(_ value: String) -> String {
        guard let data = try? JSONSerialization.data(withJSONObject: [value]),
              let array = String(data: data, encoding: .utf8),
              array.hasPrefix("["), array.hasSuffix("]") else {
            return "\"\""
        }
        return String(array.dropFirst().dropLast())
    }

    /// `documentStart` 引导脚本：
    /// 1) 写 `api_base_url`；
    /// 2) 从同源 cookie（原生刷新后即时写入）读 token 写 localStorage —— cookie 同步可读，
    ///    每次导航拿到的都是最新 token，不把 token 焊死在 user script 里；
    /// 3) 拦截前端对 `/token/refresh` 的 fetch，转交原生 `AuthManager` 单飞刷新
    ///    （后端 refresh 轮换 + 黑名单：只允许一个刷新方）。
    static func bootstrapScript(apiBaseURL: URL) -> String {
        let apiLiteral = jsStringLiteral(apiBaseURL.absoluteString)
        return """
        (function () {
          try { localStorage.setItem('\(apiBaseURLKey)', \(apiLiteral)); } catch (e) {}
          try {
            var cookies = document.cookie.split('; ');
            var found = {};
            for (var i = 0; i < cookies.length; i++) {
              var kv = cookies[i].split('=');
              var k = kv.shift();
              if (k === '\(accessCookieName)' || k === '\(refreshCookieName)') {
                found[k] = decodeURIComponent(kv.join('='));
              }
            }
            if (found['\(accessCookieName)'] && found['\(refreshCookieName)']) {
              localStorage.setItem('\(accessTokenKey)', found['\(accessCookieName)']);
              localStorage.setItem('\(refreshTokenKey)', found['\(refreshCookieName)']);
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
            if (url.indexOf('/token/refresh') !== -1 && String(method).toUpperCase() === 'POST') {
              return new Promise(function (resolve) {
                var id = ++seq;
                pending[id] = resolve;
                try {
                  window.webkit.messageHandlers.\(messageHandlerName).postMessage({ type: 'refresh', id: id });
                } catch (e) {
                  resolve(null);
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
        })();
        """
    }

    static func documentStartScript(source: String) -> WKUserScript {
        WKUserScript(source: source, injectionTime: .atDocumentStart, forMainFrameOnly: true)
    }

    /// 外链只放行 http/https（`file:` / 自定义 scheme / `data:` 一律丢弃）。
    static func openExternally(_ url: URL) {
        guard let scheme = url.scheme?.lowercased(), scheme == "http" || scheme == "https" else { return }
        #if os(iOS)
        UIApplication.shared.open(url, options: [:], completionHandler: nil)
        #elseif os(macOS)
        NSWorkspace.shared.open(url)
        #endif
    }
}

// MARK: - Origin helpers

/// 页面 origin 判定：scheme + host + port 严格一致。
///
/// 白名单 = Web 入口自身 origin；只有入口本身是回环地址时才额外放行 `127.0.0.1` /
/// `localhost`（本地联调）。生产入口是 https 公网域名，绝不放行本机端口——否则
/// 页面里的链接/LLM 输出可把 token 带到本机服务。
enum OriginPolicy {
    static func key(scheme: String?, host: String?, port: Int?) -> String? {
        guard let scheme = scheme?.lowercased(), scheme == "http" || scheme == "https",
              let host = host?.lowercased(), !host.isEmpty else { return nil }
        if let port { return "\(scheme)://\(host):\(port)" }
        return "\(scheme)://\(host)"
    }

    static func key(of url: URL) -> String? {
        key(scheme: url.scheme, host: url.host, port: url.port)
    }

    static func isLoopback(_ url: URL) -> Bool {
        guard let host = url.host?.lowercased() else { return false }
        return host == "127.0.0.1" || host == "localhost" || host == "::1"
    }

    static func allowedOrigins(for webURL: URL) -> Set<String> {
        var allowed: Set<String> = []
        if let own = key(of: webURL) { allowed.insert(own) }
        if isLoopback(webURL) {
            let port = webURL.port ?? 80
            allowed.insert("http://127.0.0.1:\(port)")
            allowed.insert("http://localhost:\(port)")
        }
        return allowed
    }
}

// MARK: - Coordinator

/// 承载 `WKScriptMessageHandler` / `WKNavigationDelegate` / `WKUIDelegate`。
///
/// 引用关系：`WKWebView` 强持有 `configuration` → 强持有 `userContentController` → 强持有本 Coordinator；
/// 本 Coordinator 只 `weak` 持有 `WKWebView`，避免循环引用（`dismantle` 时再移除 message handler）。
final class WebViewCoordinator: NSObject, WKScriptMessageHandler, WKNavigationDelegate, WKUIDelegate {
    private weak var webView: WKWebView?
    private var webURL: URL
    private var apiBaseURL: URL
    private var allowedOrigins: Set<String>
    private var lastLoadedURL: URL?
    private var currentTokens: (access: String, refresh: String)?
    private let onTokenReceived: (String, String) -> Void
    private let onLogout: () -> Void
    private let refreshHandler: () async -> (access: String, refresh: String)?

    init(
        webURL: URL,
        apiBaseURL: URL,
        tokens: (access: String, refresh: String)?,
        onTokenReceived: @escaping (String, String) -> Void,
        onLogout: @escaping () -> Void,
        refreshHandler: @escaping () async -> (access: String, refresh: String)?
    ) {
        self.webURL = webURL
        self.apiBaseURL = apiBaseURL
        self.allowedOrigins = OriginPolicy.allowedOrigins(for: webURL)
        self.currentTokens = tokens
        self.onTokenReceived = onTokenReceived
        self.onLogout = onLogout
        self.refreshHandler = refreshHandler
        super.init()
    }

    /// 是否本站页面（scheme + host + port 严格一致）。
    func isAllowed(url: URL) -> Bool {
        guard let origin = OriginPolicy.key(of: url) else { return false }
        return allowedOrigins.contains(origin)
    }

    func isAllowed(origin: WKSecurityOrigin) -> Bool {
        guard let key = OriginPolicy.key(scheme: origin.protocol, host: origin.host, port: origin.port) else {
            return false
        }
        return allowedOrigins.contains(key)
    }

    /// 创建配置好脚本与桥的 WebView（iOS / macOS 共用）。
    static func makeWebView(
        coordinator: WebViewCoordinator,
        apiBaseURL: URL,
        webURL: URL
    ) -> WKWebView {
        let configuration = WKWebViewConfiguration()
        // 非持久化存储：注入的 token 只存在于当前 WebView 内存，不落 WebKit 磁盘。
        configuration.websiteDataStore = .nonPersistent()
        let controller = configuration.userContentController
        controller.add(coordinator, name: WebBridge.messageHandlerName)
        controller.addUserScript(
            WebBridge.documentStartScript(source: WebBridge.bootstrapScript(apiBaseURL: apiBaseURL))
        )

        let webView = WKWebView(frame: .zero, configuration: configuration)
        webView.navigationDelegate = coordinator
        webView.uiDelegate = coordinator
        webView.allowsBackForwardNavigationGestures = true
        coordinator.attach(webView)
        coordinator.applyTokens(to: webView, tokens: coordinator.currentTokens)
        coordinator.loadIfNeeded(force: true)
        return webView
    }

    private func attach(_ webView: WKWebView) {
        self.webView = webView
    }

    func update(webURL: URL, apiBaseURL: URL, tokens: (access: String, refresh: String)?, webView: WKWebView) {
        self.webView = webView
        self.apiBaseURL = apiBaseURL
        if self.webURL != webURL {
            self.webURL = webURL
            self.allowedOrigins = OriginPolicy.allowedOrigins(for: webURL)
        }
        let changed = (tokens?.access ?? "") != (currentTokens?.access ?? "")
            || (tokens?.refresh ?? "") != (currentTokens?.refresh ?? "")
        if changed {
            currentTokens = tokens
            applyTokens(to: webView, tokens: tokens)
        }
        loadIfNeeded(force: false)
    }

    func loadIfNeeded(force: Bool) {
        guard let webView else { return }
        if !force, lastLoadedURL == webURL { return }
        lastLoadedURL = webURL
        webView.load(URLRequest(url: webURL))
    }

    func detach(from webView: WKWebView) {
        webView.configuration.userContentController.removeScriptMessageHandler(
            forName: WebBridge.messageHandlerName
        )
        webView.navigationDelegate = nil
        webView.uiDelegate = nil
        self.webView = nil
    }

    /// 写同源 cookie（documentStart 脚本从 cookie 读，保证下次导航拿到最新 token）+
    /// 立即更新当前页 localStorage。
    func applyTokens(to webView: WKWebView, tokens: (access: String, refresh: String)?) {
        currentTokens = tokens
        guard let host = webURL.host else { return }
        let isSecure = webURL.scheme?.lowercased() == "https"
        let access = tokens?.access ?? ""
        let refresh = tokens?.refresh ?? ""
        let expired = Date(timeIntervalSince1970: 0)
        let expires = access.isEmpty ? expired : Date().addingTimeInterval(30 * 24 * 3600)

        let cookieStore = webView.configuration.websiteDataStore.httpCookieStore
        let makeCookie: (String, String) -> HTTPCookie? = { name, value in
            let encoded = value.addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? ""
            var properties: [HTTPCookiePropertyKey: Any] = [
                .name: name,
                .value: encoded,
                .domain: host,
                .path: "/",
                .secure: isSecure ? "TRUE" : "FALSE",
                .expires: name == WebBridge.accessCookieName ? expires : (refresh.isEmpty ? expired : Date().addingTimeInterval(30 * 24 * 3600)),
            ]
            // 清理时 value 为空串也写一次，配合 expires=1970 让 WebKit 删 cookie
            if name == WebBridge.refreshCookieName && refresh.isEmpty {
                properties[.expires] = expired
            }
            return HTTPCookie(properties: properties)
        }
        if let accessCookie = makeCookie(WebBridge.accessCookieName, access) {
            cookieStore.setCookie(accessCookie, completionHandler: nil)
        }
        if let refreshCookie = makeCookie(WebBridge.refreshCookieName, refresh) {
            cookieStore.setCookie(refreshCookie, completionHandler: nil)
        }
        let script: String
        if access.isEmpty || refresh.isEmpty {
            script = """
            try {
              localStorage.removeItem('\(WebBridge.accessTokenKey)');
              localStorage.removeItem('\(WebBridge.refreshTokenKey)');
            } catch (e) {}
            """
        } else {
            script = """
            try {
              localStorage.setItem('\(WebBridge.accessTokenKey)', \(WebBridge.jsStringLiteral(access)));
              localStorage.setItem('\(WebBridge.refreshTokenKey)', \(WebBridge.jsStringLiteral(refresh)));
            } catch (e) {}
            """
        }
        webView.evaluateJavaScript(script, completionHandler: nil)
    }

    // MARK: WKScriptMessageHandler（JS → 原生）

    func userContentController(
        _ userContentController: WKUserContentController,
        didReceive message: WKScriptMessage
    ) {
        guard message.name == WebBridge.messageHandlerName else { return }
        // 只信任本站主框架发来的消息：iframe / 第三方页面不能覆盖 Keychain 或触发登出。
        guard message.frameInfo.isMainFrame else { return }
        guard isAllowed(origin: message.frameInfo.securityOrigin) else { return }
        guard let body = message.body as? [String: Any],
              let type = body["type"] as? String else { return }

        switch type {
        case "tokenUpdate":
            guard let access = body["access"] as? String,
                  let refresh = body["refresh"] as? String,
                  !access.isEmpty, !refresh.isEmpty else { return }
            currentTokens = (access: access, refresh: refresh)
            onTokenReceived(access, refresh)
        case "logout":
            currentTokens = nil
            if let webView { applyTokens(to: webView, tokens: nil) }
            onLogout()
        case "refresh":
            guard let id = body["id"] as? Int else { return }
            let handler = refreshHandler
            Task { @MainActor [weak self] in
                let pair = await handler()
                let payload: String
                if let pair {
                    payload = "{\"access\":\(WebBridge.jsStringLiteral(pair.access)),\"refresh\":\(WebBridge.jsStringLiteral(pair.refresh))}"
                } else {
                    payload = "null"
                }
                if let pair {
                    self?.currentTokens = pair
                    if let webView = self?.webView {
                        self?.applyTokens(to: webView, tokens: pair)
                    }
                }
                self?.webView?.evaluateJavaScript(
                    "window.__fachuanResolveRefresh(\(id), \(payload))",
                    completionHandler: nil
                )
            }
        default:
            break
        }
    }

    // MARK: WKNavigationDelegate

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationAction: WKNavigationAction,
        decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
    ) {
        guard let url = navigationAction.request.url else {
            decisionHandler(.allow)
            return
        }
        if let scheme = url.scheme?.lowercased(), scheme == "about" || scheme == "blob" {
            decisionHandler(.allow)
            return
        }
        if !isAllowed(url: url) {
            if navigationAction.targetFrame?.isMainFrame ?? true {
                WebBridge.openExternally(url)
            }
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        // 页面加载完成后按当前 token 再写一次 localStorage（覆盖旧值）。
        applyTokens(to: webView, tokens: currentTokens)
    }

    // MARK: WKUIDelegate（target=_blank / window.open）

    func webView(
        _ webView: WKWebView,
        createWebViewWith configuration: WKWebViewConfiguration,
        for navigationAction: WKNavigationAction,
        windowFeatures: WKWindowFeatures
    ) -> WKWebView? {
        if let url = navigationAction.request.url, !isAllowed(url: url) {
            WebBridge.openExternally(url)
        }
        return nil
    }
}

// MARK: - SwiftUI 封装

#if os(iOS)
struct WebTabView: UIViewRepresentable {
    let url: URL
    let apiBaseURL: URL
    let tokens: (access: String, refresh: String)?
    let onTokenReceived: (String, String) -> Void
    let onLogout: () -> Void
    let refreshHandler: () async -> (access: String, refresh: String)?

    init(
        url: URL,
        apiBaseURL: URL,
        tokens: (access: String, refresh: String)?,
        onTokenReceived: @escaping (String, String) -> Void,
        onLogout: @escaping () -> Void,
        refreshHandler: @escaping () async -> (access: String, refresh: String)?
    ) {
        self.url = url
        self.apiBaseURL = apiBaseURL
        self.tokens = tokens
        self.onTokenReceived = onTokenReceived
        self.onLogout = onLogout
        self.refreshHandler = refreshHandler
    }

    func makeCoordinator() -> WebViewCoordinator {
        WebViewCoordinator(
            webURL: url,
            apiBaseURL: apiBaseURL,
            tokens: tokens,
            onTokenReceived: onTokenReceived,
            onLogout: onLogout,
            refreshHandler: refreshHandler
        )
    }

    func makeUIView(context: Context) -> WKWebView {
        WebViewCoordinator.makeWebView(
            coordinator: context.coordinator,
            apiBaseURL: apiBaseURL,
            webURL: url
        )
    }

    func updateUIView(_ webView: WKWebView, context: Context) {
        context.coordinator.update(webURL: url, apiBaseURL: apiBaseURL, tokens: tokens, webView: webView)
    }

    static func dismantleUIView(_ uiView: WKWebView, coordinator: WebViewCoordinator) {
        coordinator.detach(from: uiView)
    }
}
#elseif os(macOS)
struct WebTabView: NSViewRepresentable {
    let url: URL
    let apiBaseURL: URL
    let tokens: (access: String, refresh: String)?
    let onTokenReceived: (String, String) -> Void
    let onLogout: () -> Void
    let refreshHandler: () async -> (access: String, refresh: String)?

    init(
        url: URL,
        apiBaseURL: URL,
        tokens: (access: String, refresh: String)?,
        onTokenReceived: @escaping (String, String) -> Void,
        onLogout: @escaping () -> Void,
        refreshHandler: @escaping () async -> (access: String, refresh: String)?
    ) {
        self.url = url
        self.apiBaseURL = apiBaseURL
        self.tokens = tokens
        self.onTokenReceived = onTokenReceived
        self.onLogout = onLogout
        self.refreshHandler = refreshHandler
    }

    func makeCoordinator() -> WebViewCoordinator {
        WebViewCoordinator(
            webURL: url,
            apiBaseURL: apiBaseURL,
            tokens: tokens,
            onTokenReceived: onTokenReceived,
            onLogout: onLogout,
            refreshHandler: refreshHandler
        )
    }

    func makeNSView(context: Context) -> WKWebView {
        WebViewCoordinator.makeWebView(
            coordinator: context.coordinator,
            apiBaseURL: apiBaseURL,
            webURL: url
        )
    }

    func updateNSView(_ webView: WKWebView, context: Context) {
        context.coordinator.update(webURL: url, apiBaseURL: apiBaseURL, tokens: tokens, webView: webView)
    }

    static func dismantleNSView(_ nsView: WKWebView, coordinator: WebViewCoordinator) {
        coordinator.detach(from: nsView)
    }
}
#endif
