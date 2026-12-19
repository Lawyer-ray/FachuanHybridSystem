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

    /// JSON 字符串字面量（含引号），避免手工转义破坏 JS 语法。
    static func jsStringLiteral(_ value: String) -> String {
        guard let data = try? JSONSerialization.data(withJSONObject: [value]),
              let array = String(data: data, encoding: .utf8),
              array.hasPrefix("["), array.hasSuffix("]") else {
            return "\"\""
        }
        return String(array.dropFirst().dropLast())
    }

    /// 把 API 基地址写入 `localStorage.api_base_url`（供前端 `getApiBaseUrl()` 优先读取）。
    static func apiBaseURLJavaScript(apiBaseURL: URL) -> String? {
        let raw = apiBaseURL.absoluteString
        guard !raw.isEmpty else { return nil }
        return """
        try {
          localStorage.setItem('\(apiBaseURLKey)', \(jsStringLiteral(raw)));
        } catch (e) {}
        """
    }

    /// 把已登录 token 写入 `localStorage`；token 为空时不生成脚本。
    static func tokenJavaScript(token: (access: String, refresh: String)?) -> String? {
        guard let token, !token.access.isEmpty, !token.refresh.isEmpty else { return nil }
        return """
        try {
          localStorage.setItem('\(accessTokenKey)', \(jsStringLiteral(token.access)));
          localStorage.setItem('\(refreshTokenKey)', \(jsStringLiteral(token.refresh)));
        } catch (e) {}
        """
    }

    static func documentStartScript(source: String) -> WKUserScript {
        WKUserScript(source: source, injectionTime: .atDocumentStart, forMainFrameOnly: true)
    }

    static func openExternally(_ url: URL) {
        #if os(iOS)
        UIApplication.shared.open(url, options: [:], completionHandler: nil)
        #elseif os(macOS)
        NSWorkspace.shared.open(url)
        #endif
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
    private var allowedHosts: Set<String>
    private var lastLoadedURL: URL?
    private let tokenProvider: () -> (access: String, refresh: String)?
    private let onTokenReceived: (String, String) -> Void
    private let onLogout: () -> Void
    private var lastTokenRevision: Int

    init(
        webURL: URL,
        apiBaseURL: URL,
        tokenRevision: Int,
        tokenProvider: @escaping () -> (access: String, refresh: String)?,
        onTokenReceived: @escaping (String, String) -> Void,
        onLogout: @escaping () -> Void
    ) {
        self.webURL = webURL
        self.apiBaseURL = apiBaseURL
        self.allowedHosts = WebViewCoordinator.allowedHosts(for: webURL)
        self.lastTokenRevision = tokenRevision
        self.tokenProvider = tokenProvider
        self.onTokenReceived = onTokenReceived
        self.onLogout = onLogout
        super.init()
    }

    /// 白名单 = Web 入口主 host + `127.0.0.1` + `localhost`（本地联调）。
    static func allowedHosts(for webURL: URL) -> Set<String> {
        var hosts: Set<String> = ["127.0.0.1", "localhost"]
        if let host = webURL.host?.lowercased(), !host.isEmpty {
            hosts.insert(host)
        }
        return hosts
    }

    /// 创建配置好脚本与桥的 WebView（iOS / macOS 共用）。
    static func makeWebView(
        coordinator: WebViewCoordinator,
        apiBaseURL: URL,
        token: (access: String, refresh: String)?
    ) -> WKWebView {
        let configuration = WKWebViewConfiguration()
        let controller = configuration.userContentController
        controller.add(coordinator, name: WebBridge.messageHandlerName)
        if let source = WebBridge.apiBaseURLJavaScript(apiBaseURL: apiBaseURL) {
            controller.addUserScript(WebBridge.documentStartScript(source: source))
        }
        if let source = WebBridge.tokenJavaScript(token: token) {
            controller.addUserScript(WebBridge.documentStartScript(source: source))
        }

        let webView = WKWebView(frame: .zero, configuration: configuration)
        webView.navigationDelegate = coordinator
        webView.uiDelegate = coordinator
        #if os(iOS)
        webView.allowsBackForwardNavigationGestures = true
        #elseif os(macOS)
        webView.allowsBackForwardNavigationGestures = true
        #endif
        coordinator.attach(webView)
        coordinator.loadIfNeeded(force: true)
        return webView
    }

    private func attach(_ webView: WKWebView) {
        self.webView = webView
    }

    func update(webURL: URL, apiBaseURL: URL, tokenRevision: Int, webView: WKWebView) {
        self.webView = webView
        self.apiBaseURL = apiBaseURL
        if self.webURL != webURL {
            self.webURL = webURL
            self.allowedHosts = WebViewCoordinator.allowedHosts(for: webURL)
        }
        loadIfNeeded(force: false)
        if tokenRevision != lastTokenRevision {
            lastTokenRevision = tokenRevision
            injectTokens(into: webView)
        }
    }

    /// 登录态变化后把 token 写进当前页面的 localStorage（Web Tab 与 Bot Tab 共用登录）。
    func injectTokens(into webView: WKWebView) {
        if let source = WebBridge.tokenJavaScript(token: tokenProvider()) {
            webView.evaluateJavaScript(source, completionHandler: nil)
        } else {
            webView.evaluateJavaScript(
                "try { localStorage.removeItem('access_token'); localStorage.removeItem('refresh_token'); } catch (e) {}",
                completionHandler: nil
            )
        }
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

    /// 非 http/https scheme、或 host 不在白名单的导航：系统浏览器打开并 cancel。
    static func mustOpenExternally(url: URL, allowedHosts: Set<String>) -> Bool {
        guard let scheme = url.scheme?.lowercased(), scheme == "http" || scheme == "https" else {
            return true
        }
        guard let host = url.host?.lowercased(), !host.isEmpty else {
            return true
        }
        return !allowedHosts.contains(host)
    }

    // MARK: WKScriptMessageHandler（JS → 原生）

    func userContentController(
        _ userContentController: WKUserContentController,
        didReceive message: WKScriptMessage
    ) {
        guard message.name == WebBridge.messageHandlerName,
              let body = message.body as? [String: Any],
              let type = body["type"] as? String else {
            return
        }

        switch type {
        case "tokenUpdate":
            guard let access = body["access"] as? String,
                  let refresh = body["refresh"] as? String,
                  !access.isEmpty, !refresh.isEmpty else {
                return
            }
            onTokenReceived(access, refresh)
        case "logout":
            onLogout()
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
        if WebViewCoordinator.mustOpenExternally(url: url, allowedHosts: allowedHosts) {
            WebBridge.openExternally(url)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        // 页面加载完成后，如原生侧已有 token 再写一次 localStorage（覆盖旧值）。
        injectTokens(into: webView)
    }

    // MARK: WKUIDelegate（target=_blank / window.open）

    func webView(
        _ webView: WKWebView,
        createWebViewWith configuration: WKWebViewConfiguration,
        for navigationAction: WKNavigationAction,
        windowFeatures: WKWindowFeatures
    ) -> WKWebView? {
        if let url = navigationAction.request.url {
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
    let tokenRevision: Int
    let tokenProvider: () -> (access: String, refresh: String)?
    let onTokenReceived: (String, String) -> Void
    let onLogout: () -> Void

    init(
        url: URL,
        apiBaseURL: URL,
        tokenRevision: Int,
        tokenProvider: @escaping () -> (access: String, refresh: String)?,
        onTokenReceived: @escaping (String, String) -> Void,
        onLogout: @escaping () -> Void
    ) {
        self.url = url
        self.apiBaseURL = apiBaseURL
        self.tokenRevision = tokenRevision
        self.tokenProvider = tokenProvider
        self.onTokenReceived = onTokenReceived
        self.onLogout = onLogout
    }

    func makeCoordinator() -> WebViewCoordinator {
        WebViewCoordinator(
            webURL: url,
            apiBaseURL: apiBaseURL,
            tokenRevision: tokenRevision,
            tokenProvider: tokenProvider,
            onTokenReceived: onTokenReceived,
            onLogout: onLogout
        )
    }

    func makeUIView(context: Context) -> WKWebView {
        WebViewCoordinator.makeWebView(
            coordinator: context.coordinator,
            apiBaseURL: apiBaseURL,
            token: tokenProvider()
        )
    }

    func updateUIView(_ webView: WKWebView, context: Context) {
        context.coordinator.update(webURL: url, apiBaseURL: apiBaseURL, tokenRevision: tokenRevision, webView: webView)
    }

    static func dismantleUIView(_ uiView: WKWebView, coordinator: WebViewCoordinator) {
        coordinator.detach(from: uiView)
    }
}
#elseif os(macOS)
struct WebTabView: NSViewRepresentable {
    let url: URL
    let apiBaseURL: URL
    let tokenRevision: Int
    let tokenProvider: () -> (access: String, refresh: String)?
    let onTokenReceived: (String, String) -> Void
    let onLogout: () -> Void

    init(
        url: URL,
        apiBaseURL: URL,
        tokenRevision: Int,
        tokenProvider: @escaping () -> (access: String, refresh: String)?,
        onTokenReceived: @escaping (String, String) -> Void,
        onLogout: @escaping () -> Void
    ) {
        self.url = url
        self.apiBaseURL = apiBaseURL
        self.tokenRevision = tokenRevision
        self.tokenProvider = tokenProvider
        self.onTokenReceived = onTokenReceived
        self.onLogout = onLogout
    }

    func makeCoordinator() -> WebViewCoordinator {
        WebViewCoordinator(
            webURL: url,
            apiBaseURL: apiBaseURL,
            tokenRevision: tokenRevision,
            tokenProvider: tokenProvider,
            onTokenReceived: onTokenReceived,
            onLogout: onLogout
        )
    }

    func makeNSView(context: Context) -> WKWebView {
        WebViewCoordinator.makeWebView(
            coordinator: context.coordinator,
            apiBaseURL: apiBaseURL,
            token: tokenProvider()
        )
    }

    func updateNSView(_ webView: WKWebView, context: Context) {
        context.coordinator.update(webURL: url, apiBaseURL: apiBaseURL, tokenRevision: tokenRevision, webView: webView)
    }

    static func dismantleNSView(_ nsView: WKWebView, coordinator: WebViewCoordinator) {
        coordinator.detach(from: nsView)
    }
}
#endif
