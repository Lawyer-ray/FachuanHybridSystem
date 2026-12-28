import Foundation
import WebKit
import FachuanKit
#if os(macOS)
import AppKit
#endif

// MARK: - WKScriptMessageHandler（JS → 原生）

extension WebViewCoordinator: WKScriptMessageHandler {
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
                _ = try? await self?.webView?.evaluateJavaScript(
                    "window.__fachuanResolveRefresh(\(id), \(payload))"
                )
            }
        default:
            break
        }
    }
}

// MARK: - WKNavigationDelegate

extension WebViewCoordinator: WKNavigationDelegate {
    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationAction: WKNavigationAction,
        decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void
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
        decisionHandler: @escaping @MainActor (WKNavigationResponsePolicy) -> Void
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
        trackDownloadBegan(download)
    }

    func webView(
        _ webView: WKWebView,
        navigationResponse: WKNavigationResponse,
        didBecome download: WKDownload
    ) {
        download.delegate = self
        trackDownloadBegan(download)
    }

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
            // 这次文档马上会被 reload 替换，不要在旧文档上起首帧探测；等 reload 的 didFinish 再起。
            firstLoadProbeToken = nil
            webView.reload()
            return
        }
        beginFirstContentPoll(webView: webView)
    }

    /// 导航失败（服务器不可达等）也要撤掉首次加载遮罩，避免无限挡屏；错误展示留给系统页面。
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        markFirstLoadReadyIfNeeded()
    }

    func webView(
        _ webView: WKWebView,
        didFailProvisionalNavigation navigation: WKNavigation!,
        withError error: Error
    ) {
        if (error as? URLError)?.code != .cancelled { markFirstLoadReadyIfNeeded() }
    }

    private func markFirstLoadReadyIfNeeded() {
        firstLoadProbeToken = nil
        if !firstLoad.isReady { firstLoad.markReady() }
    }

    /// `didFinish` 只代表文档加载完，React 还要再挂 `#root`（实测本地 dev 迟 ≈170ms、
    /// 生产包迟 ≈30ms）。在 SPA 真正挂出内容前保持原生加载遮罩，避免首帧白闪。
    /// 最多轮询 20 次 ≈1.2s，超时无条件落终态（遮罩不能永远盖着）。
    private func beginFirstContentPoll(webView: WKWebView) {
        guard !firstLoad.isReady else { return }
        // 每次 didFinish 都重开一轮探测：旧文档的轮询因 token 不匹配自行退出。
        let token = UUID()
        firstLoadProbeToken = token
        pollFirstContent(webView: webView, token: token, attempt: 0)
    }

    private func pollFirstContent(webView: WKWebView, token: UUID, attempt: Int) {
        guard firstLoadProbeToken == token else { return }
        guard attempt < 20 else {
            markFirstLoadReadyIfNeeded()
            return
        }
        let js = """
        (function() {
          var root = document.querySelector('#root');
          if (root && root.childElementCount > 0) return true;
          var body = document.body;
          return !!(body && body.innerText && body.innerText.trim().length > 0);
        })()
        """
        webView.evaluateJavaScript(js) { [weak self, weak webView] result, _ in
            guard let self, self.firstLoadProbeToken == token else { return }
            let ready = (result as? NSNumber)?.boolValue ?? false
            if ready {
                self.markFirstLoadReadyIfNeeded()
            } else if let webView {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.06) { [weak self, weak webView] in
                    guard let self, let webView, self.firstLoadProbeToken == token else { return }
                    self.pollFirstContent(webView: webView, token: token, attempt: attempt + 1)
                }
            } else {
                self.markFirstLoadReadyIfNeeded()
            }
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
}

// MARK: - WKUIDelegate（target=_blank / window.open / 文件上传）

extension WebViewCoordinator: WKUIDelegate {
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
        completionHandler: @escaping @MainActor ([URL]?) -> Void
    ) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.canChooseFiles = true
        completionHandler(panel.runModal() == .OK ? panel.urls : nil)
    }
    #endif
}

// MARK: - WKDownloadDelegate（macOS 11.3+ / iOS 14.5+，部署目标满足）

extension WebViewCoordinator: WKDownloadDelegate {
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
    func downloadDidFinish(_ download: WKDownload) {
        trackDownloadEnded(download)
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        trackDownloadEnded(download)
    }
}
