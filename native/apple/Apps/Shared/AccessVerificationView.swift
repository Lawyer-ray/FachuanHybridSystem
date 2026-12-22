import FachuanKit
import SwiftUI
import WebKit

/// 公网网关的交互式验证。使用应用自己的临时存储，不装载 Web 标签的 JWT 注入脚本和消息桥。
struct AccessVerificationView: View {
    let site: URL
    let dataStore: WKWebsiteDataStore
    let session: URLSession
    let onVerified: () -> Void

    @State private var failed = false

    var body: some View {
        if failed {
            ContentUnavailableView {
                Label("未能完成访问验证", systemImage: "lock.shield")
            } description: {
                Text("请检查网络和服务器地址，然后重试。")
            } actions: {
                Button("重新验证") { failed = false }
            }
        } else {
            VerificationBrowser(site: site, dataStore: dataStore, session: session) { verified in
                if verified { onVerified() } else { failed = true }
            }
        }
    }
}

@MainActor
private struct VerificationBrowser {
    let site: URL
    let dataStore: WKWebsiteDataStore
    let session: URLSession
    let finish: (Bool) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(browser: self) }

    func makeBrowser(_ coordinator: Coordinator) -> WKWebView {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = dataStore
        let view = WKWebView(frame: .zero, configuration: configuration)
        view.navigationDelegate = coordinator
        // 重新从受保护站点发起 GET，绝不重放登录 POST 或将密码传给身份提供方。
        if let url = URL(string: "/", relativeTo: site)?.absoluteURL {
            view.load(URLRequest(url: url))
        }
        return view
    }

    final class Coordinator: NSObject, WKNavigationDelegate {
        private let browser: VerificationBrowser
        private var gateway: String?

        init(browser: VerificationBrowser) { self.browser = browser }

        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction) async -> WKNavigationActionPolicy {
            guard let url = action.request.url, url.scheme == "https", let origin = OriginPolicy.key(of: url) else {
                return .cancel
            }
            if origin == OriginPolicy.key(of: browser.site) { return .allow }
            if gateway == nil, OriginPolicy.isAccessLogin(url, for: browser.site) { gateway = origin }
            if origin == gateway { return .allow }
            if action.targetFrame?.isMainFrame == true { browser.finish(false) }
            return .cancel
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            guard let url = webView.url, OriginPolicy.key(of: url) == OriginPolicy.key(of: browser.site),
                  !url.path.hasPrefix("/cdn-cgi/") else { return }
            // 用户完成验证并回到服务原站后，仅让同站的原生 API 会话沿用本次访问授权。
            browser.dataStore.httpCookieStore.getAllCookies { [weak self] cookies in
                guard let self else { return }
                guard let cookie = cookies.first(where: { OriginPolicy.isSiteAccessCookie($0, for: self.browser.site) }),
                      let store = self.browser.session.configuration.httpCookieStorage else {
                    self.browser.finish(false)
                    return
                }
                store.setCookie(cookie)
                self.browser.finish(true)
            }
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            if (error as? URLError)?.code != .cancelled { browser.finish(false) }
        }
    }
}

#if os(macOS)
extension VerificationBrowser: NSViewRepresentable {
    func makeNSView(context: Context) -> WKWebView { makeBrowser(context.coordinator) }
    func updateNSView(_ view: WKWebView, context: Context) {}
}
#else
extension VerificationBrowser: UIViewRepresentable {
    func makeUIView(context: Context) -> WKWebView { makeBrowser(context.coordinator) }
    func updateUIView(_ view: WKWebView, context: Context) {}
}
#endif
