import Observation
import SwiftUI
import WebKit
import FachuanKit
import FachuanKitUI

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
            try {
              var parsed = new URL(url, location.href);
              var sameOrigin = parsed.origin === location.origin;
              var isRefresh = parsed.pathname.replace(/\\/$/, '').endsWith('/token/refresh');
            } catch (e) { sameOrigin = false; isRefresh = false; }
            if (isRefresh && sameOrigin && String(method).toUpperCase() === 'POST') {
              return new Promise(function (resolve) {
                var id = ++seq;
                var done = false;
                function finish(v) { if (done) return; done = true; delete pending[id]; resolve(v); }
                pending[id] = finish;
                var signal = init && init.signal;
                if (signal) {
                  if (signal.aborted) { finish(null); return; }
                  signal.addEventListener('abort', function () { finish(null); }, { once: true });
                }
                try {
                  window.webkit.messageHandlers.\(messageHandlerName).postMessage({ type: 'refresh', id: id });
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

// MARK: - Coordinator

/// 承载 `WKScriptMessageHandler` / `WKNavigationDelegate` / `WKUIDelegate` / `WKDownloadDelegate`。
///
/// 引用关系：`WKWebView` 强持有 `configuration` → 强持有 `userContentController` → 强持有本 Coordinator；
/// 本 Coordinator 只 `weak` 持有 `WKWebView`，避免循环引用（`dismantle` 时再移除 message handler）。
@MainActor
final class WebViewCoordinator: NSObject,
    WKScriptMessageHandler, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    private weak var webView: WKWebView?
    private var webURL: URL
    private var apiBaseURL: URL
    private var allowedOrigins: Set<String>
    private var lastLoadedURL: URL?
    private var currentTokens: (access: String, refresh: String)?
    private var lastHandledNavID: UUID?
    private var initialNavigationRequest: (id: UUID, path: String)?
    private var initialTokenSyncCompleted = false
    /// 内容进程连续终止计数：首次自动重载，仍终止才交给原生恢复占位（限次避免崩溃循环）。
    private var processTerminationCount = 0
    private var lastHandledRetryGeneration = 0
    private let recovery: WebRenderRecovery
    private let onAccessRequired: () -> Void
    private let onTokenReceived: (String, String) -> Void
    private let onLogout: () -> Void
    private let refreshHandler: () async -> (access: String, refresh: String)?

    init(
        webURL: URL,
        apiBaseURL: URL,
        onAccessRequired: @escaping () -> Void,
        tokens: (access: String, refresh: String)?,
        initialNavigationRequest: (id: UUID, path: String)? = nil,
        recovery: WebRenderRecovery,
        onTokenReceived: @escaping (String, String) -> Void,
        onLogout: @escaping () -> Void,
        refreshHandler: @escaping () async -> (access: String, refresh: String)?
    ) {
        self.webURL = webURL
        self.apiBaseURL = apiBaseURL
        self.allowedOrigins = OriginPolicy.allowedOrigins(for: webURL)
        self.recovery = recovery
        self.onAccessRequired = onAccessRequired
        self.currentTokens = tokens
        self.initialNavigationRequest = initialNavigationRequest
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
        dataStore: WKWebsiteDataStore,
        apiBaseURL: URL,
        webURL: URL
    ) -> WKWebView {
        let configuration = WKWebViewConfiguration()
        // 非持久化存储：注入的 token 只存在于当前 WebView 内存，不落 WebKit 磁盘。
        configuration.websiteDataStore = dataStore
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
        coordinator.applyTokens(to: webView, tokens: coordinator.currentTokens) {
            coordinator.finishInitialLoad()
        }
        return webView
    }

    /// 首次注入完同源 cookie 后再起首帧加载：如果壳层已经带了深链目标（例如从 Bot 点「在 Web 打开」），
    /// 直接加载目标页，避免首帧 `loadIfNeeded(force: true)` 把深链冲回 `/`。
    private func finishInitialLoad() {
        initialTokenSyncCompleted = true
        guard let webView else { return }
        if let nav = initialNavigationRequest,
           nav.id != lastHandledNavID,
           let target = resolvedNavigationURL(path: nav.path) {
            lastHandledNavID = nav.id
            initialNavigationRequest = nil
            lastLoadedURL = target
            webView.load(URLRequest(url: target))
            return
        }
        loadIfNeeded(force: true)
    }

    func resolvedNavigationURL(path: String) -> URL? {
        guard path.hasPrefix("/"), !path.hasPrefix("//"), !path.contains("\\"),
              path.rangeOfCharacter(from: .controlCharacters) == nil,
              let target = URL(string: path, relativeTo: webURL)?.absoluteURL,
              isAllowed(url: target),
              !target.pathComponents.contains(".."), !target.pathComponents.contains(".") else { return nil }
        return target
    }

    private func attach(_ webView: WKWebView) {
        self.webView = webView
    }

    func update(
        webURL: URL,
        apiBaseURL: URL,
        tokens: (access: String, refresh: String)?,
        navigationRequest: (id: UUID, path: String)? = nil,
        retryGeneration: Int = 0,
        webView: WKWebView
    ) {
        self.webView = webView
        self.apiBaseURL = apiBaseURL
        retryAfterRecovery(generation: retryGeneration, webView: webView)
        if self.webURL != webURL {
            self.webURL = webURL
            self.allowedOrigins = OriginPolicy.allowedOrigins(for: webURL)
            lastLoadedURL = nil
            if let webView = webView as WKWebView? {
                applyTokens(to: webView, tokens: currentTokens)
            }
        }
        let changed = (tokens?.access ?? "") != (currentTokens?.access ?? "")
            || (tokens?.refresh ?? "") != (currentTokens?.refresh ?? "")
        if changed {
            let wasSignedIn = !(currentTokens?.access ?? "").isEmpty
            currentTokens = tokens
            if (tokens?.access ?? "").isEmpty {
                didReloadForInjectedTokens = false
                if wasSignedIn {
                    // 登出/切号：丢弃旧账号已渲染页面与加载位置，随后由 loadIfNeeded 回到 Web 根入口（SPA 落到登录页）。
                    lastLoadedURL = nil
                    initialNavigationRequest = nil
                    processTerminationCount = 0
                }
            }
            applyTokens(to: webView, tokens: tokens)
            // 登录态从无到有：页面若已加载（可能停在 /login），注入后重载一次
            if !wasSignedIn, let token = tokens, !token.access.isEmpty,
               webView.url != nil, lastLoadedURL != nil, !didReloadForInjectedTokens {
                didReloadForInjectedTokens = true
                webView.reload()
            }
        }
        if !initialTokenSyncCompleted {
            if let nav = navigationRequest, nav.id != lastHandledNavID {
                initialNavigationRequest = nav
            }
            return
        }
        loadIfNeeded(force: false)
        if let nav = navigationRequest, nav.id != lastHandledNavID,
           let target = resolvedNavigationURL(path: nav.path) {
            lastHandledNavID = nav.id
            let pathLiteral = WebBridge.jsStringLiteral(nav.path)
            let js = """
            (function() {
              try {
                if (window.location.pathname + window.location.search === \(pathLiteral)) return;
                window.history.pushState({}, '', \(pathLiteral));
                window.dispatchEvent(new PopStateEvent('popstate'));
              } catch (e) {}
            })();
            """
            if webView.url != nil {
                webView.evaluateJavaScript(js, completionHandler: nil)
            } else {
                lastLoadedURL = target
                webView.load(URLRequest(url: target))
            }
        }
    }

    func loadIfNeeded(force: Bool) {
        guard let webView else { return }
        if !force, lastLoadedURL != nil { return }
        lastLoadedURL = webURL
        webView.load(URLRequest(url: webURL))
    }

    /// 原生恢复占位点「重新加载」：重置终止计数并按上次地址重载。
    func retryAfterRecovery(generation: Int, webView: WKWebView) {
        guard generation > lastHandledRetryGeneration else { return }
        lastHandledRetryGeneration = generation
        processTerminationCount = 0
        let target = lastLoadedURL ?? webURL
        lastLoadedURL = target
        webView.load(URLRequest(url: target))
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
    func applyTokens(
        to webView: WKWebView,
        tokens: (access: String, refresh: String)?,
        completion: (() -> Void)? = nil
    ) {
        currentTokens = tokens
        guard let host = webURL.host else {
            completion?()
            return
        }
        let isSecure = webURL.scheme?.lowercased() == "https"
        let access = tokens?.access ?? ""
        let refresh = tokens?.refresh ?? ""
        let expired = Date(timeIntervalSince1970: 0)
        let accessExpires = access.isEmpty ? expired : Date().addingTimeInterval(30 * 24 * 3600)
        let refreshExpires = refresh.isEmpty ? expired : Date().addingTimeInterval(30 * 24 * 3600)

        let cookieStore = webView.configuration.websiteDataStore.httpCookieStore
        let makeCookie: (String, String, Date) -> HTTPCookie? = { name, value, expires in
            let encoded = value.addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? ""
            let properties: [HTTPCookiePropertyKey: Any] = [
                .name: name,
                .value: encoded,
                .domain: host,
                .path: "/",
                .secure: isSecure ? "TRUE" : "FALSE",
                .expires: expires,
            ]
            return HTTPCookie(properties: properties)
        }
        let group = DispatchGroup()
        for (name, value, expires) in [
            (WebBridge.accessCookieName, access, accessExpires),
            (WebBridge.refreshCookieName, refresh, refreshExpires),
        ] {
            if let cookie = makeCookie(name, value, expires) {
                group.enter()
                cookieStore.setCookie(cookie) { group.leave() }
            }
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
        webView.evaluateJavaScript(script) { _, _ in
            group.notify(queue: .main) { completion?() }
        }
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
            didReloadForInjectedTokens = false
            let pair = (access: access, refresh: refresh)
            currentTokens = pair
            // cookie 必须同步（下一次导航的 documentStart 从 cookie 恢复 localStorage）
            if let webView { applyTokens(to: webView, tokens: pair) }
            onTokenReceived(access, refresh)
        case "logout":
            currentTokens = nil
            didReloadForInjectedTokens = true   // 登出后不自动 reload，停在登录页
            lastLoadedURL = nil
            if let webView {
                applyTokens(to: webView, tokens: nil)
                // 立刻清掉已渲染的旧账号页面；随后 store 轮换会重建 WebView 回到登录入口。
                webView.load(URLRequest(url: URL(string: "about:blank")!))
            }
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
            // 认证页使用无脚本、无凭证桥的独立 WebView，不能将外部站点加入桥白名单。
            if navigationAction.targetFrame?.isMainFrame == true,
               OriginPolicy.key(of: apiBaseURL) == OriginPolicy.key(of: webURL),
               OriginPolicy.isAccessLogin(url, for: webURL) {
                decisionHandler(.cancel)
                onAccessRequired()
                return
            }
            if navigationAction.targetFrame?.isMainFrame ?? true {
                WebBridge.openExternally(url)
            }
            decisionHandler(.cancel)
            return
        }
        // `a[download]` 这类明确的下载链接：转下载，不覆盖当前页面。
        if navigationAction.shouldPerformDownload {
            decisionHandler(.download)
            return
        }
        decisionHandler(.allow)
    }

    /// 响应阶段：WebView 展示不了的 MIME（zip / docx / xlsx …）或
    /// `Content-Disposition: attachment` 一律转下载，其余照旧 allow。
    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationResponse: WKNavigationResponse,
        decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void
    ) {
        if !navigationResponse.canShowMIMEType {
            decisionHandler(.download)
            return
        }
        if let http = navigationResponse.response as? HTTPURLResponse,
           let disposition = http.value(forHTTPHeaderField: "Content-Disposition"),
           disposition.lowercased().hasPrefix("attachment") {
            decisionHandler(.download)
            return
        }
        decisionHandler(.allow)
    }

    /// `.download` 决策之后 WebKit 把 `WKDownload` 交给原生：不设 delegate 就没人指定落盘路径。
    func webView(
        _ webView: WKWebView,
        navigationAction: WKNavigationAction,
        didBecome download: WKDownload
    ) {
        download.delegate = self
    }

    func webView(
        _ webView: WKWebView,
        navigationResponse: WKNavigationResponse,
        didBecome download: WKDownload
    ) {
        download.delegate = self
    }

    /// 已因为注入 token 而重载过一次的标记：避免 /login → 注入 → reload 死循环
    private var didReloadForInjectedTokens = false

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        processTerminationCount = 0
        // 页面加载完成后按当前 token 再写一次 localStorage（覆盖旧值）。
        applyTokens(to: webView, tokens: currentTokens)
        // SPA 在 boot 时就读 localStorage 判登录态：首帧落在 /login 说明注入晚了一步，
        // 注入完成后重载一次，让它带着新 token 重新启动（解决「两个 Tab 要登录两次」）。
        if let token = currentTokens, !token.access.isEmpty,
           let url = webView.url, url.path.hasPrefix("/login"),
           !didReloadForInjectedTokens {
            didReloadForInjectedTokens = true
            webView.reload()
        }
    }

    /// 内容进程被系统回收（内存压力等）：首次按上次地址自动重载，连续终止则交给原生恢复占位。
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        processTerminationCount += 1
        guard processTerminationCount > 1 else {
            if let url = lastLoadedURL ?? webView.url {
                webView.load(URLRequest(url: url))
            }
            return
        }
        recovery.showRecovery()
    }

    // MARK: WKUIDelegate（target=_blank / window.open / 文件上传）

    func webView(
        _ webView: WKWebView,
        createWebViewWith configuration: WKWebViewConfiguration,
        for navigationAction: WKNavigationAction,
        windowFeatures: WKWindowFeatures
    ) -> WKWebView? {
        guard let url = navigationAction.request.url else { return nil }
        if isAllowed(url: url) {
            // 单窗口壳没有多标签：站内 target=_blank / window.open 在当前 WebView 打开，不再静默丢弃。
            webView.load(URLRequest(url: url))
            return nil
        }
        WebBridge.openExternally(url)
        return nil
    }

    #if os(macOS)
    /// `<input type="file">`：macOS 用 NSOpenPanel 选文件回给 WebKit。
    /// iOS 侧这个 delegate 方法要 iOS 18.4+（部署目标 17.0），且需配
    /// UIDocumentPicker 的选中回调，本轮只保证 macOS 可用。
    func webView(
        _ webView: WKWebView,
        runOpenPanelWith parameters: WKOpenPanelParameters,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping ([URL]?) -> Void
    ) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.canChooseFiles = true
        completionHandler(panel.runModal() == .OK ? panel.urls : nil)
    }
    #endif

    // MARK: WKDownloadDelegate（macOS 11.3+ / iOS 14.5+，部署目标满足）

    /// 下载落盘位置：macOS 用 NSSavePanel 让用户选；iOS 先落临时目录。
    @MainActor
    func download(
        _ download: WKDownload,
        decideDestinationUsing response: URLResponse,
        suggestedFilename: String
    ) async -> URL? {
        #if os(macOS)
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        return panel.runModal() == .OK ? panel.url : nil
        #else
        return FileManager.default.temporaryDirectory.appendingPathComponent(suggestedFilename)
        #endif
    }

    /// 下载完成 / 失败：文件已写到目的地（或用户取消），原生不再弹任何提示。
    func downloadDidFinish(_ download: WKDownload) {}

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {}
}

// MARK: - SwiftUI 封装

/// Web 内容进程恢复状态：只在连续终止（首次自动重载仍失败）时显示原生恢复占位。
@MainActor
@Observable
final class WebRenderRecovery {
    private(set) var isShowingRecovery = false
    private(set) var retryGeneration = 0

    func showRecovery() { isShowingRecovery = true }

    func requestRetry() {
        isShowingRecovery = false
        retryGeneration &+= 1
    }
}

/// Web 标签外壳：在 WKWebView 之上叠一层内容进程恢复占位（固定通用文案，不渲染业务内容）。
@MainActor
struct WebTabView: View {
    let url: URL
    let apiBaseURL: URL
    let dataStore: WKWebsiteDataStore
    let onAccessRequired: () -> Void
    let tokens: (access: String, refresh: String)?
    let onTokenReceived: (String, String) -> Void
    let onLogout: () -> Void
    let refreshHandler: () async -> (access: String, refresh: String)?
    var navigationRequest: (id: UUID, path: String)? = nil
    var isActive: Bool = true

    @State private var recovery = WebRenderRecovery()

    var body: some View {
        WebContentView(
            url: url,
            apiBaseURL: apiBaseURL,
            dataStore: dataStore,
            onAccessRequired: onAccessRequired,
            tokens: tokens,
            onTokenReceived: onTokenReceived,
            onLogout: onLogout,
            refreshHandler: refreshHandler,
            navigationRequest: navigationRequest,
            recovery: recovery,
            retryGeneration: recovery.retryGeneration,
            isActive: isActive
        )
        .overlay {
            if recovery.isShowingRecovery {
                WebContentRecoveryView { recovery.requestRetry() }
            }
        }
    }
}

/// 内容进程连续终止后的原生恢复占位：只给原因与重试，不显示任何旧页面残留。
private struct WebContentRecoveryView: View {
    let onRetry: () -> Void

    var body: some View {
        ZStack {
            Rectangle()
                .fill(FachuanColor.background)
                .ignoresSafeArea()
            VStack(spacing: FachuanSpacing.md) {
                Image(systemName: "exclamationmark.triangle")
                    .font(.system(size: 24, weight: .semibold))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
                Text("网页内容已中断")
                    .font(FachuanType.title)
                    .foregroundStyle(FachuanColor.foreground)
                Text("系统回收了网页内容进程，页面已停止显示。")
                    .font(FachuanType.body)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: 320)
                Button("重新加载", action: onRetry)
                    .buttonStyle(.borderedProminent)
            }
            .padding(FachuanSpacing.xl)
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("web.recovery")
    }
}

@MainActor
private struct WebContentView {
    let url: URL
    let apiBaseURL: URL
    let dataStore: WKWebsiteDataStore
    let onAccessRequired: () -> Void
    let tokens: (access: String, refresh: String)?
    let onTokenReceived: (String, String) -> Void
    let onLogout: () -> Void
    let refreshHandler: () async -> (access: String, refresh: String)?
    let navigationRequest: (id: UUID, path: String)?
    let recovery: WebRenderRecovery
    let retryGeneration: Int
    let isActive: Bool

    func makeCoordinator() -> WebViewCoordinator {
        WebViewCoordinator(
            webURL: url,
            apiBaseURL: apiBaseURL,
            onAccessRequired: onAccessRequired,
            tokens: tokens,
            initialNavigationRequest: navigationRequest,
            recovery: recovery,
            onTokenReceived: onTokenReceived,
            onLogout: onLogout,
            refreshHandler: refreshHandler
        )
    }
}

#if os(iOS)
extension WebContentView: UIViewRepresentable {
    func makeUIView(context: Context) -> WKWebView {
        WebViewCoordinator.makeWebView(
            coordinator: context.coordinator,
            dataStore: dataStore,
            apiBaseURL: apiBaseURL,
            webURL: url
        )
    }

    func updateUIView(_ webView: WKWebView, context: Context) {
        context.coordinator.update(webURL: url, apiBaseURL: apiBaseURL, tokens: tokens, navigationRequest: navigationRequest, retryGeneration: retryGeneration, webView: webView)
    }

    static func dismantleUIView(_ uiView: WKWebView, coordinator: WebViewCoordinator) {
        coordinator.detach(from: uiView)
    }
}
#elseif os(macOS)
extension WebContentView: NSViewRepresentable {
    func makeNSView(context: Context) -> WKWebView {
        let webView = WebViewCoordinator.makeWebView(
            coordinator: context.coordinator,
            dataStore: dataStore,
            apiBaseURL: apiBaseURL,
            webURL: url
        )
        webView.isHidden = !isActive
        return webView
    }

    func updateNSView(_ webView: WKWebView, context: Context) {
        // 非激活标签必须设为 isHidden，否则 WKWebView 的 NSTrackingArea 会在 ZStack 底层继续劫持鼠标光标（变成 IBeam 选字态）。
        if webView.isHidden != !isActive {
            webView.isHidden = !isActive
        }
        context.coordinator.update(webURL: url, apiBaseURL: apiBaseURL, tokens: tokens, navigationRequest: navigationRequest, retryGeneration: retryGeneration, webView: webView)
    }

    static func dismantleNSView(_ nsView: WKWebView, coordinator: WebViewCoordinator) {
        coordinator.detach(from: nsView)
    }
}
#endif
