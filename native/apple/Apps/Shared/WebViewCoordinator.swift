import Foundation
import WebKit
import FachuanKit
import FachuanKitUI

/// 承载 `WKScriptMessageHandler` / `WKNavigationDelegate` / `WKUIDelegate` / `WKDownloadDelegate`。
///
/// 引用关系：`WKWebView` 强持有 `configuration` → 强持有 `userContentController` → 强持有本 Coordinator；
/// 本 Coordinator 只 `weak` 持有 `WKWebView`，避免循环引用（`dismantle` 时再移除 message handler）。
@MainActor
final class WebViewCoordinator: NSObject {
    weak var webView: WKWebView?
    var webURL: URL
    var apiBaseURL: URL
    private var allowedOrigins: Set<String>
    var lastLoadedURL: URL?
    var currentTokens: (access: String, refresh: String)?
    private var lastHandledNavID: UUID?
    private var initialNavigationRequest: (id: UUID, path: String)?
    private var initialTokenSyncCompleted = false
    /// 内容进程连续终止计数：首次自动重载，仍终止才交给原生恢复占位（限次避免崩溃循环）。
    var processTerminationCount = 0
    private var lastHandledRetryGeneration = 0
    /// 已因为注入 token 而重载过一次的标记：避免 /login → 注入 → reload 死循环
    var didReloadForInjectedTokens = false
    let recovery: WebRenderRecovery
    let firstLoad: WebFirstLoadState
    let onAccessRequired: () -> Void
    let onTokenReceived: (String, String) -> Void
    let onLogout: () -> Void
    let refreshHandler: () async -> (access: String, refresh: String)?
    /// MAC-06：WebBridge v2 内存上下文与回调容器（主控可注入共享实例读取 `activeContext`）。
    let bridgeState: WebBridgeState
    /// MAC-06：v2 消息旁路回调（含 `.unknown` / `.invalid`，便于主控接线与排障）。
    var onNativeBridgeEvent: ((NativeBridgeMessage) -> Void)?
    /// MAC-06：并排工作台标记；为 true 时 documentStart 注入 `window.__FACHUAN_NATIVE_SPLIT__`。
    var splitLayoutEnabled = false
    /// 切回 Bot 后延迟把 WebView 设为 `isHidden` 的在途任务（等 SwiftUI 的透明度过渡播完）。
    private var hideTask: Task<Void, Never>?
    /// 首次加载就绪探测的在途令牌（`#root` 有内容后才撤掉加载遮罩）。
    var firstLoadProbeToken: UUID?
    /// MAC-30：活动下载任务账本；归零后通知 WebLifecycleController（有下载不休眠）。
    private(set) var activeDownloadsCount = 0 {
        didSet { if activeDownloadsCount != oldValue { onActiveDownloadsChanged?(activeDownloadsCount) } }
    }
    var onActiveDownloadsChanged: ((Int) -> Void)?
    private var activeDownloads: [ObjectIdentifier: WKDownload] = [:]

    func trackDownloadBegan(_ download: WKDownload) {
        guard activeDownloads[ObjectIdentifier(download)] == nil else { return }
        activeDownloads[ObjectIdentifier(download)] = download
        activeDownloadsCount = activeDownloads.count
    }

    func trackDownloadEnded(_ download: WKDownload) {
        guard activeDownloads.removeValue(forKey: ObjectIdentifier(download)) != nil else { return }
        activeDownloadsCount = activeDownloads.count
    }

    /// MAC-30：休眠探针（fail-closed：无 WebView / 异常 / 非布尔一律 false，宁可不睡也不丢脏表单）。
    func probeCanHibernate(completion: @escaping @MainActor (Bool) -> Void) {
        guard let webView, let page = webView.url, !webView.isLoading else { completion(false); return }
        let js = """
        (function() {
          try {
            if (document.querySelector('dialog[open], [role="dialog"], [contenteditable="true"]')) return false;
            return typeof window.__fachuanCanHibernate === 'function' && window.__fachuanCanHibernate() === true;
          } catch (e) { return false; }
        })();
        """
        webView.evaluateJavaScript(js) { [weak self, weak webView] result, error in
            guard let webView, self?.webView === webView, webView.url == page, !webView.isLoading,
                  error == nil else { completion(false); return }
            completion((result as? Bool) == true)
        }
    }

    /// C-04 纵深防御：Web 入口必须通过 `DeploymentURLValidator`（https 或回环 http、无 userinfo/query/fragment）
    /// 且与当前 API 入口同源绑定，才允许写入 Keychain token cookie / localStorage；非法/不同源 origin 一律不注入。
    static func isTokenInjectionAllowed(_ url: URL, apiBaseURL: URL) -> Bool {
        if case .success = DeploymentURLValidator.validateWebURL(url.absoluteString, apiBaseURL: apiBaseURL) {
            return true
        }
        return false
    }

    init(
        webURL: URL,
        apiBaseURL: URL,
        onAccessRequired: @escaping () -> Void,
        tokens: (access: String, refresh: String)?,
        initialNavigationRequest: (id: UUID, path: String)? = nil,
        recovery: WebRenderRecovery,
        firstLoad: WebFirstLoadState,
        onTokenReceived: @escaping (String, String) -> Void,
        onLogout: @escaping () -> Void,
        refreshHandler: @escaping () async -> (access: String, refresh: String)?,
        bridgeState: WebBridgeState? = nil,
        splitLayout: Bool = false
    ) {
        self.webURL = webURL
        self.apiBaseURL = apiBaseURL
        // 同源绑定：未与 API 入口绑定的 Web 入口不获得任何原生桥白名单（fail-closed）。
        self.allowedOrigins = Self.isTokenInjectionAllowed(webURL, apiBaseURL: apiBaseURL)
            ? OriginPolicy.allowedOrigins(for: webURL) : []
        self.recovery = recovery
        self.firstLoad = firstLoad
        self.onAccessRequired = onAccessRequired
        self.currentTokens = tokens
        self.initialNavigationRequest = initialNavigationRequest
        self.onTokenReceived = onTokenReceived
        self.onLogout = onLogout
        self.refreshHandler = refreshHandler
        self.bridgeState = bridgeState ?? WebBridgeState()
        self.splitLayoutEnabled = splitLayout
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
        // MAC-06：v1 旧 `nativeAuth` 消息与 v2 业务语义桥都经路由代理；代理先做
        // `isMainFrame && isAllowed(origin)` 校验，再把 v2 信封交业务分发。
        controller.add(WebBridgeMessageRouter(coordinator: coordinator), name: WebBridge.messageHandlerName)
        WebBridge.installUserScripts(on: controller, apiBaseURL: apiBaseURL, splitLayout: coordinator.splitLayoutEnabled)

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
        webView: WKWebView,
        textScale: CGFloat? = nil,
        splitLayout: Bool? = nil
    ) {
        self.webView = webView
        self.apiBaseURL = apiBaseURL
        if let textScale { applyPageZoom(textScale, to: webView) }
        if let splitLayout { setSplitLayout(splitLayout, webView: webView) }
        retryAfterRecovery(generation: retryGeneration, webView: webView)
        // C-04：非法 Web 入口（非回环明文 http / 带 userinfo/query/fragment / 与 API 不同源）不切换目标、
        // 不更新 origin 白名单、不注入 token；保留上一次有效入口。API 与 Web 不再同源时撤销白名单。
        if self.webURL != webURL, Self.isTokenInjectionAllowed(webURL, apiBaseURL: apiBaseURL) {
            self.webURL = webURL
            self.allowedOrigins = OriginPolicy.allowedOrigins(for: webURL)
            lastLoadedURL = nil
            applyTokens(to: webView, tokens: currentTokens)
        } else if !Self.isTokenInjectionAllowed(self.webURL, apiBaseURL: apiBaseURL) {
            self.allowedOrigins = []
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
        activeDownloads.removeAll()
        activeDownloadsCount = 0
        hideTask?.cancel()
        hideTask = nil
        firstLoadProbeToken = nil
        self.webView = nil
    }

    /// WebView 的 `isHidden` 与 SwiftUI 顶层标签的淡入淡出对齐：
    /// - 切到 Web：立即取消隐藏，才能参与淡入；
    /// - 切回 Bot：等 `FachuanMotion.tabSwitchDuration` 淡出播完再隐藏，否则第一帧就硬切
    ///   （`isHidden` 不参与 SwiftUI 的 opacity 动画）；
    /// - Reduce Motion：无动画，立即隐藏。
    /// 仍必须最终设为 `isHidden`：否则 WKWebView 的 NSTrackingArea 会在 ZStack 底层
    /// 继续劫持鼠标光标（变成 IBeam 选字态，见 f7963a95e）。
    func updateVisibility(isActive: Bool, reduceMotion: Bool, webView: WKWebView) {
        if isActive {
            hideTask?.cancel()
            hideTask = nil
            if webView.isHidden { webView.isHidden = false }
            return
        }
        if reduceMotion {
            hideTask?.cancel()
            hideTask = nil
            if !webView.isHidden { webView.isHidden = true }
            return
        }
        guard !webView.isHidden, hideTask == nil else { return }
        hideTask = Task { @MainActor [weak self, weak webView] in
            // 多等 40ms 余量，避免动画最后一帧还没提交就隐藏。
            let waitMs = Int((FachuanMotion.tabSwitchDuration * 1000).rounded()) + 40
            try? await Task.sleep(for: .milliseconds(waitMs))
            guard let self, !Task.isCancelled, let webView else { return }
            self.hideTask = nil
            if !webView.isHidden { webView.isHidden = true }
        }
    }

    /// 写同源 cookie（documentStart 脚本从 cookie 读，保证下次导航拿到最新 token）+
    /// 立即更新当前页 localStorage。
    func applyTokens(
        to webView: WKWebView,
        tokens: (access: String, refresh: String)?,
        completion: (() -> Void)? = nil
    ) {
        currentTokens = tokens
        // C-04 纵深防御：`webURL` 未通过部署地址校验（非 https 且非回环 http / 含凭据/查询串）
        // 或与当前 `apiBaseURL` 不同源时，绝不写同源 cookie 或 localStorage token
        // （AppModel.webTabConfiguration 已前置拦截，这里再兜底，防止其它调用方绕过 gate 把任意 origin 交给 Coordinator）。
        guard let host = webURL.host, Self.isTokenInjectionAllowed(webURL, apiBaseURL: apiBaseURL) else {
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
            var properties: [HTTPCookiePropertyKey: Any] = [
                .name: name,
                .value: encoded,
                .domain: host,
                .path: "/",
                .expires: expires,
            ]
            // `HTTPCookie(properties:)` 只认 `.secure` 键是否出现，不解析其值（实测 .secure: "FALSE"
            // 仍得 isSecure=true）；http 页面（本地 dev `http://127.0.0.1:5090`）的 Secure cookie
            // 不会出现在 document.cookie，documentStart 脚本就读不到 token，SPA 先落 /login 再被
            // didFinish 重写 localStorage 后 reload 一次（首切 Web 闪登录页 + 多等一整轮加载）。
            // 所以非 https 时不能带 `.secure` 键。
            if isSecure { properties[.secure] = "TRUE" }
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
        // 首帧导航之前 `webView.url == nil`：当前文档是空的，evaluateJavaScript 既写不进
        // localStorage（SecurityError）又要白等一次脚本往返（实测 ≈100ms，约占首次打开 Web
        // 延迟的 1/4）。cookie 写完直接回调；真正的 documentStart 脚本会在导航开始时把 cookie
        // 同步进 localStorage。已经加载过页面后的 token 变更仍照旧即时写回当前页。
        guard webView.url != nil else {
            group.notify(queue: .main) { completion?() }
            return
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

    // MARK: - MAC-06 WebBridge v2 双向业务语义桥

    /// v2 信封分发入口（仅在路由代理校验主框架 + 同源后调用）。
    func handleNativeBridgeEnvelope(_ envelope: NativeBridgeEnvelope) {
        let message = NativeBridgeMessage.parse(envelope: envelope)
        bridgeState.apply(message)
        onNativeBridgeEvent?(message)
    }

    /// 把 Bot SSE 收到的 `ui_action` 交给已挂载 Web 执行；Web 通过 `uiActionAck` 回执。
    @discardableResult
    func dispatchUiAction(callId: String, action: String, payload: [String: JSONValue]) -> Bool {
        guard let command = NativeBridgeCommand.makeDispatchUiAction(
            callId: callId, action: action, payload: payload
        ) else { return false }
        return sendNativeBridgeCommand(command)
    }

    /// 向已挂载 Web 请求脱敏页面状态快照；Web 通过 `uiSnapshotReply` 回执。
    @discardableResult
    func requestUiSnapshot(requestId: String) -> Bool {
        guard let command = NativeBridgeCommand.makeRequestUiSnapshot(requestId: requestId) else { return false }
        return sendNativeBridgeCommand(command)
    }

    /// Bot 写回磁盘成功后通知并排 Web OnlyOffice 画布：`dirty` 表示磁盘已领先画布。
    @discardableResult
    func notifyOnlyOfficeDirty(_ event: OnlyOfficeDirtyEvent) -> Bool {
        sendNativeBridgeCommand(.onlyOfficeDirty(event))
    }

    /// 并排态开关：更新后续 documentStart 标记，并通知当前页（Web 端据此隐藏重复 AI 入口）。
    func setSplitLayout(_ enabled: Bool, webView: WKWebView) {
        guard splitLayoutEnabled != enabled else { return }
        splitLayoutEnabled = enabled
        WebBridge.installUserScripts(
            on: webView.configuration.userContentController,
            apiBaseURL: apiBaseURL,
            splitLayout: enabled
        )
        webView.evaluateJavaScript(WebBridge.splitLayoutToggleScript(enabled: enabled), completionHandler: nil)
    }

    /// Web 标签字号与原生 `settings.textScale` 统一（切 Tab 不再忽大忽小）。
    func applyPageZoom(_ textScale: CGFloat, to webView: WKWebView) {
        let zoom = FachuanTextScale.clamped(textScale)
        guard abs(webView.pageZoom - zoom) > 0.0001 else { return }
        webView.pageZoom = zoom
    }

    private func sendNativeBridgeCommand(_ command: NativeBridgeCommand) -> Bool {
        guard let webView, let script = WebBridge.nativeBridgeCommandScript(command) else { return false }
        webView.evaluateJavaScript(script, completionHandler: nil)
        return true
    }
}
