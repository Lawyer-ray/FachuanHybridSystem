import AppKit
import CryptoKit
import SwiftUI
import XCTest
import FachuanKit
@testable import FachuanKitUI

/// 无 App 宿主的壳层测试。身份、URL 会话、偏好、设备密钥和文件目录全部隔离。
private actor FixtureAuth: AppAuthentication {
    private var pair: TokenPair?
    private var handler: (@Sendable (TokenPair?) -> Void)?
    private var hold = false
    private var paused: CheckedContinuation<Void, Never>?
    private var unavailable = false
    var isPaused: Bool { paused != nil }
    private var restoreCalls = 0
    private var loginCalls = 0
    private var registerCalls = 0
    /// 下一次 register 的响应；未设时返回「首位用户已激活」。
    private var nextRegisterResponse: RegisterResponse?
    /// 下一次 register 的抛错；优先于响应。
    private var nextRegisterError: FachuanAPIError?
    var calls: (restore: Int, login: Int, register: Int) { (restoreCalls, loginCalls, registerCalls) }
    var lastRegisterInput: (username: String, password: String, realName: String?, phone: String?)?
    func setNextRegisterResponse(_ response: RegisterResponse?) { nextRegisterResponse = response }
    func failNextRegister(_ error: FachuanAPIError?) { nextRegisterError = error }
    func pauseNextRestore() { hold = true }
    func failNextRestore() { unavailable = true }
    func release() { paused?.resume(); paused = nil }
    func setTokenChangeHandler(_ handler: (@Sendable (TokenPair?) -> Void)?) { self.handler = handler }
    func accessToken() -> String? { pair?.access }
    func refreshToken() -> String? { pair?.refresh }
    func save(tokens: TokenPair) { pair = tokens; handler?(pair) }
    func clear() { pair = nil; handler?(nil) }
    func logout() { clear() }
    func refreshTokens() throws -> TokenPair {
        guard let pair else { throw FachuanAPIError.unauthorized }
        return pair
    }
    func login(username: String, password: String) throws -> LawyerUser {
        loginCalls += 1
        save(tokens: TokenPair(access: username, refresh: UUID().uuidString))
        return user(username)
    }
    func register(
        username: String,
        password: String,
        realName: String?,
        phone: String?
    ) throws -> RegisterResponse {
        registerCalls += 1
        lastRegisterInput = (username, password, realName, phone)
        if let error = nextRegisterError {
            nextRegisterError = nil
            throw error
        }
        let response = nextRegisterResponse ?? RegisterResponse(success: true)
        nextRegisterResponse = nil
        return response
    }
    func restoreSession() async -> LawyerUser? {
        restoreCalls += 1
        guard let name = pair?.access else { return nil }
        if unavailable { unavailable = false; return nil }
        if hold {
            hold = false
            await withCheckedContinuation { paused = $0 }
        }
        return user(name)
    }
    private func user(_ name: String) -> LawyerUser {
        LawyerUser(id: name == "inactive" ? 1 : Int(name), username: name, isActive: name != "inactive")
    }
}

private final class FakeNotificationSink: AppNotificationSink, @unchecked Sendable {
    private let lock = NSLock()
    private var _posts: [(title: String, body: String, identifier: String, userInfo: [String: String])] = []
    private var _withdrawn: [[String]] = []
    private var _authorizationRequests = 0

    var posts: [(title: String, body: String, identifier: String, userInfo: [String: String])] { lock.withLock { _posts } }
    var withdrawn: [[String]] { lock.withLock { _withdrawn } }
    var authorizationRequests: Int { lock.withLock { _authorizationRequests } }

    func requestAuthorization() async { lock.withLock { _authorizationRequests += 1 } }
    func post(title: String, body: String, identifier: String, userInfo: [String: String]) {
        lock.withLock { _posts.append((title, body, identifier, userInfo)) }
    }
    func withdraw(_ identifiers: [String]) { lock.withLock { _withdrawn.append(identifiers) } }
}

private final class FixtureTransport: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        guard let url = request.url, request.httpMethod == "GET", ["h1.test", "h2.test"].contains(url.host) else {
            XCTFail("装配测试不应有写请求或真实地址")
            client?.urlProtocol(self, didFailWithError: URLError(.badURL))
            return
        }
        let body: String
        switch url.path {
        case "/api/v1/agent/sessions":
            body = #"""
            [{"session_id":"A","title":"甲","origin":"case","case_id":1,"scope_name":"采购","agent_kind":"pi","status":"active","llm_model":"","created_at":"","updated_at":""},
             {"session_id":"B","title":"乙","origin":"case","case_id":2,"scope_name":"租赁","agent_kind":"pi","status":"active","llm_model":"","created_at":"","updated_at":""}]
            """#
        case "/api/v1/contracts/contracts": body = #"{"items":[]}"#
        case "/api/v1/cases/cases": body = #"[{"id":1,"name":"采购"},{"id":2,"name":"租赁"}]"#
        case _ where url.path.hasSuffix("/stats"):
            body = #"{"input_tokens":0,"output_tokens":0,"cache_read_tokens":0,"cache_write_tokens":0}"#
        default: body = "[]"
        }
        let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
}

/// 专用于首发的隔离传输：第一次消息流以空 EOF 结束，点同次重试才返回正文与终帧。
private final class FirstSendTransport: URLProtocol, @unchecked Sendable {
    private static let lock = NSLock()
    nonisolated(unsafe) private static var posts: [String] = []
    static var writes: [String] { lock.withLock { posts } }
    static func reset() { lock.withLock { posts = [] } }
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        guard let url = request.url, url.host == "first.test" else {
            XCTFail("不得请求外部地址")
            client?.urlProtocol(self, didFailWithError: URLError(.badURL))
            return
        }
        let row = #"{"session_id":"created","title":"首发","origin":"chat","agent_kind":"pi","status":"active","llm_model":"","created_at":"","updated_at":""}"#
        let body: String
        var mime = "application/json"
        switch (request.httpMethod, url.path) {
        case ("GET", "/api/v1/agent/sessions"): body = Self.writes.isEmpty ? "[]" : "[\(row)]"
        case ("GET", "/api/v1/contracts/contracts"): body = #"{"items":[]}"#
        case ("GET", "/api/v1/cases/cases"): body = #"[{"id":1,"name":"采购"}]"#
        case ("GET", _): body = "[]"
        case ("POST", "/api/v1/agent/sessions"):
            Self.lock.withLock { Self.posts.append("create") }
            body = row
        case ("POST", "/api/v1/agent/sessions/created/messages"):
            Self.lock.withLock { Self.posts.append("message") }
            mime = "text/event-stream"
            body = Self.writes.count == 2 ? "" : "data: {\"type\":\"delta\",\"content\":\"已收到\"}\n\ndata: {\"type\":\"done\",\"message_id\":8,\"finish_reason\":\"ok\"}\n\n"
        default:
            XCTFail("只允许首发会话和普通消息")
            client?.urlProtocol(self, didFailWithError: URLError(.badURL))
            return
        }
        let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type": mime])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
}

/// 端到端真窗口发送测试传输：首发创建会话 + 两轮真实 SSE 流式回话。
private final class LiveChatRoundTripTransport: URLProtocol, @unchecked Sendable {
    private static let lock = NSLock()
    nonisolated(unsafe) private static var messageTurns = 0
    nonisolated(unsafe) private static var sessionCreated = false
    static func reset() {
        lock.withLock {
            messageTurns = 0
            sessionCreated = false
        }
    }
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        guard let url = request.url, url.host == "e2e.test" else {
            XCTFail("端到端测试不得访问外部地址")
            client?.urlProtocol(self, didFailWithError: URLError(.badURL))
            return
        }
        let sessionJSON = #"{"session_id":"live-1","title":"实测会话","origin":"chat","agent_kind":"pi","status":"active","llm_model":"kimi-2.6","created_at":"2026-12-24T11:30:00Z","updated_at":"2026-12-24T11:30:00Z"}"#
        let body: String
        var mime = "application/json"
        switch (request.httpMethod, url.path) {
        case ("GET", "/api/v1/agent/sessions"):
            let created = Self.lock.withLock { Self.sessionCreated }
            body = created ? "[\(sessionJSON)]" : "[]"
        case ("GET", "/api/v1/agent/backends"):
            body = #"[{"kind":"pi","label":"Pydantic AI","description":"默认","available":true,"reason":"","models":["kimi-2.6"],"default_model":"kimi-2.6","thinking_levels":["off","low","high"]}]"#
        case ("GET", "/api/v1/contracts/contracts"): body = #"{"items":[]}"#
        case ("GET", "/api/v1/cases/cases"): body = "[]"
        case ("GET", _): body = "[]"
        case ("POST", "/api/v1/agent/sessions"):
            Self.lock.withLock { Self.sessionCreated = true }
            body = sessionJSON
        case ("POST", "/api/v1/agent/sessions/live-1/messages"):
            let turn = Self.lock.withLock { () -> Int in
                Self.messageTurns += 1
                return Self.messageTurns
            }
            mime = "text/event-stream"
            let reply = turn == 1 ? "收到，这是第一轮回复" : "收到，这是第二轮回复"
            let msgID = 100 + turn
            body = "data: {\"type\":\"delta\",\"content\":\"\(reply)\"}\n\ndata: {\"type\":\"done\",\"session_id\":\"live-1\",\"message_id\":\(msgID),\"finish_reason\":\"ok\"}\n\n"
        default:
            body = "{}"
        }
        let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type": mime])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
}

@MainActor
final class BotAssemblyTests: XCTestCase {
    private let directory = URL.temporaryDirectory.appending(path: UUID().uuidString, directoryHint: .isDirectory)
    private let key = SymmetricKey(size: .bits256)
    private let auth = FixtureAuth()
    /// 单测用注册口令（仅测试样本，非真实凭据）。
    private let samplePassword = "sample-passwd" // pragma: allowlist secret

    private func model(host: String = "h1.test", notificationsEnabled: Bool = false,
                       sink: (any AppNotificationSink)? = nil) -> AppModel {
        let defaults = UserDefaults(suiteName: UUID().uuidString)!
        defaults.register(defaults: ["fachuan.draft.A": "未知归属", "fachuan.draft.new": "旧稿",
                                     "fachuan.lastSessionId": "B", "fachuan.notificationsEnabled": notificationsEnabled])
        defaults.set(notificationsEnabled, forKey: "fachuan.notificationsEnabled")
        let settings = SettingsStore(defaults: defaults, environment: [
            "FACHUAN_API_BASE_URL": "https://\(host)/api/v1", "FACHUAN_WEB_URL": "https://\(host)",
        ])
        let config = URLSessionConfiguration.ephemeral
        switch host {
        case "first.test": config.protocolClasses = [FirstSendTransport.self]
        case "e2e.test": config.protocolClasses = [LiveChatRoundTripTransport.self]
        default: config.protocolClasses = [FixtureTransport.self]
        }
        return AppModel(settings: settings, session: URLSession(configuration: config), auth: auth,
                        draftStorage: { [directory, key] in
            ProtectedDraftStorage(directory: directory, keyProvider: { _, _ in key })
        }, cacheStore: EncryptedSQLiteCacheStore(
            directory: directory.appending(path: "cache", directoryHint: .isDirectory),
            keyProvider: { [key] _, _ in key }
        ), notificationSink: sink)
    }

    private func waitFor(_ condition: @MainActor () async -> Bool) async throws {
        try await waitFor(timeout: .seconds(3), condition)
    }

    private func waitFor(timeout: Duration, _ condition: @MainActor () async -> Bool) async throws {
        let end = ContinuousClock.now + timeout
        while !(await condition()) {
            if ContinuousClock.now >= end { throw URLError(.timedOut) }
            try await Task.sleep(for: .milliseconds(5))
        }
    }

    /// 等 SwiftUI 把最新草稿绑定经 `updateNSView` 回写到原生编辑器（`Coordinator.parent` 被整份换新）。
    /// 固定 `Task.sleep(50ms)` 在慢 runner 上可能不够：待提交闭包（`parent.onKey` → `input.submit`）
    /// 仍携带上一次呈现捕获的 `SendIntent.revision`，回车会被 `草稿已更改，请重新确认。` 拒绝。
    /// 这里在 `parent.focusRequest` 打标记；它被下一次真实 `updateNSView` 整份替换即说明
    /// 包含刚输入草稿（新 revision）的 SwiftUI 呈现已抵达原生编辑器，允许回车。
    private func waitForComposerRefresh(
        _ editor: NSTextView,
        timeout: Duration = .seconds(20)
    ) async throws {
        let coordinator = try XCTUnwrap(editor.delegate as? ComposerNativeEditor.Coordinator)
        let marker = UUID()
        coordinator.parent.focusRequest = marker
        try await waitFor(timeout: timeout) { coordinator.parent.focusRequest != marker }
    }

    private func ready(_ app: AppModel, session: String = "A") async throws -> CopilotStore {
        try await waitFor { app.store?.currentSessionId == session && app.store?.isScopeConfirmed == true }
        return try XCTUnwrap(app.store)
    }

    func testWindowRestorationPolicyMapsThreeStatesToQuitAlwaysKeepsWindows() {
        let suite = "w1802-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }

        let settings = SettingsStore(defaults: defaults, environment: [:])
        XCTAssertEqual(settings.windowRestorationPolicy, "system")
        XCTAssertNil(defaults.object(forKey: "NSQuitAlwaysKeepsWindows"))

        settings.windowRestorationPolicy = "always"
        XCTAssertEqual(defaults.object(forKey: "NSQuitAlwaysKeepsWindows") as? Bool, true)
        XCTAssertEqual(defaults.string(forKey: "fachuan.windowRestorationPolicy"), "always")

        // 重建实例：持久化值 + Darwin 键回放
        let reloaded = SettingsStore(defaults: defaults, environment: [:])
        XCTAssertEqual(reloaded.windowRestorationPolicy, "always")
        XCTAssertEqual(defaults.object(forKey: "NSQuitAlwaysKeepsWindows") as? Bool, true)

        // 外部删除 Darwin 键后重建：init 回放自愈
        defaults.removeObject(forKey: "NSQuitAlwaysKeepsWindows")
        let healed = SettingsStore(defaults: defaults, environment: [:])
        XCTAssertEqual(healed.windowRestorationPolicy, "always")
        XCTAssertEqual(defaults.object(forKey: "NSQuitAlwaysKeepsWindows") as? Bool, true)

        settings.windowRestorationPolicy = "never"
        XCTAssertEqual(defaults.object(forKey: "NSQuitAlwaysKeepsWindows") as? Bool, false)

        settings.windowRestorationPolicy = "system"
        XCTAssertNil(defaults.object(forKey: "NSQuitAlwaysKeepsWindows"))

        // 非法持久化值回退 system，且清掉外部残留的 Darwin 键
        defaults.set("bogus", forKey: "fachuan.windowRestorationPolicy")
        defaults.set(true, forKey: "NSQuitAlwaysKeepsWindows")
        let normalized = SettingsStore(defaults: defaults, environment: [:])
        XCTAssertEqual(normalized.windowRestorationPolicy, "system")
        XCTAssertNil(defaults.object(forKey: "NSQuitAlwaysKeepsWindows"))
    }

    func testR04R05FirstQuickPromptAndManualRetryUseOneCreatedSessionAndKeepNextDraft() async throws {
        FirstSendTransport.reset()
        let app = model(host: "first.test")
        await app.login(username: "1", password: "")
        let store = try XCTUnwrap(app.store)
        try await waitFor { !store.scopeOptions.isEmpty }
        XCTAssertNil(store.currentSessionId)
        XCTAssertTrue(FirstSendTransport.writes.isEmpty)
        let empty = BotComposerInput(store: store)
        empty.quickPrompt("空态首问")
        empty.quickPrompt("重复点击")
        let next = BotComposerInput(store: store)
        next.text.wrappedValue = "正在打的下一问"
        try await waitFor { store.runStatus?.canRetry == true }
        XCTAssertEqual(store.currentSessionId, "created")
        let retryInput = BotComposerInput(store: store)
        let turn = try XCTUnwrap(retryInput.status?.id)
        XCTAssertEqual(retryInput.owner?.selection.generation, next.owner?.selection.generation)
        XCTAssertFalse(next.isCurrent()) // 同一编辑器焦点，旧键的附件回调仍作废。
        next.text.wrappedValue = "迟到输入"
        next.retry(turn)
        XCTAssertEqual(FirstSendTransport.writes, ["create", "message"])
        retryInput.synchronize(turn)
        try await waitFor { store.runStatus?.canRetry == true }
        XCTAssertEqual(FirstSendTransport.writes, ["create", "message"])
        retryInput.retry(turn)
        retryInput.retry(turn)
        try await waitFor { store.runStatus == nil && store.messages.last?.serverId == 8 }
        XCTAssertEqual(FirstSendTransport.writes, ["create", "message", "message"])
        XCTAssertEqual(store.messages.map(\.content), ["空态首问", "已收到"])
        XCTAssertEqual(store.draft.text, "正在打的下一问")
        XCTAssertTrue(store.recoverableSends.isEmpty)
        await app.logout()
    }

    func testMacBotSidebarLayoutRespectsActualSplitViewLimitsAtMinimumWindow() async throws {
        _ = NSApplication.shared
        let app = model()
        await app.login(username: "1", password: "")
        let store = try await ready(app)
        store.setDraftText("窗口缩放不换稿", for: store.draftOwner)
        let initial = store.draft
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1340, height: 900),
                              styleMask: [.titled, .resizable], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        defer { window.close() }
        window.contentViewController = NSHostingController(rootView: BotTabView(model: app, onWebLogin: {}))
        func sidebar(in view: NSView) -> NSSplitViewItem? {
            if let split = view as? NSSplitView, let controller = split.delegate as? NSSplitViewController,
               let item = controller.splitViewItems.first, item.behavior == .sidebar { return item }
            for subview in view.subviews { if let found = sidebar(in: subview) { return found } }
            return nil
        }
        let content = try XCTUnwrap(window.contentView)
        for size in [NSSize(width: 1340, height: 900), NSSize(width: 900, height: 600)] {
            window.setContentSize(size)
            try await waitFor {
                content.layoutSubtreeIfNeeded()
                return (sidebar(in: content)?.viewController.view.bounds.width ?? 0) > 0
            }
            let item = try XCTUnwrap(sidebar(in: content))
            // 测系统的分栏项而不是 SwiftUI 声明值；工具栏修饰顺序曾让实际宽度回落到 140 pt。
            let policy = ChatLayoutPolicy.default
            XCTAssertEqual(item.minimumThickness, policy.sidebarMinimumWidth, accuracy: 1)
            // 侧栏上限随可用宽度夹紧（给聊天保底 520 + 分栏 chrome），不得硬hover 在 368 把分栏撑出窗口。
            let expectedMax = min(
                policy.sidebarMaximumWidth,
                size.width - policy.layoutChromeAllowance - policy.dividerWidth - policy.chatMinimumWidth
            )
            XCTAssertEqual(item.maximumThickness, expectedMax, accuracy: 1)
            XCTAssertLessThanOrEqual(item.maximumThickness, policy.sidebarMaximumWidth + 1)
            let measured = item.viewController.view.bounds.width
            XCTAssertGreaterThanOrEqual(measured, policy.sidebarMinimumWidth - 1)
            XCTAssertLessThanOrEqual(measured, policy.sidebarMaximumWidth + 1)
            XCTAssertGreaterThanOrEqual(size.width - measured, policy.chatMinimumWidth)
            XCTAssertEqual(store.draft, initial)
        }
        await app.logout()
    }

    func testR02NativeAndWebLogoutAccountSwitchAndDeployment() async throws {
        let app = model()
        await app.login(username: "1", password: "")
        let first = try await ready(app)
        XCTAssertTrue(first.draft.isEmpty) // 未归属的旧偏好不参与恢复
        let input = BotComposerInput(store: first)
        XCTAssertTrue(input.isCurrent())
        input.text.wrappedValue = "只有甲可见"
        input.background.wrappedValue = true
        input.addAttachments([OutgoingAttachment(filename: "甲.txt", mime: "text/plain", data: Data([1]))])
        await app.selectSession("B")
        XCTAssertFalse(input.isCurrent())
        XCTAssertTrue(first.draft.isEmpty)
        await app.logout()
        XCTAssertNil(app.user)
        XCTAssertNil(app.store)
        XCTAssertNil(app.lastSessionId)
        XCTAssertTrue(first.sessions.isEmpty && first.scopeOptions.isEmpty && first.draft.isEmpty)
        await app.login(username: "2", password: "")
        let second = try await ready(app)
        XCTAssertTrue(second.draft.isEmpty)
        app.saveWebTokens(access: "1", refresh: UUID().uuidString)
        XCTAssertNil(app.store)
        let returned = try await ready(app, session: "B")
        await app.selectSession("A")
        input.text.wrappedValue = "旧绑定"
        input.addAttachments([OutgoingAttachment(filename: "迟到.txt", mime: "text/plain", data: Data([2]))])
        XCTAssertEqual(returned.draft.text, "只有甲可见")
        XCTAssertEqual(returned.draft.sendMode, .background)
        XCTAssertEqual(returned.draft.attachments.map(\.needsReselection), [true])
        app.webLogout()
        XCTAssertTrue(returned.draft.isEmpty && returned.sessions.isEmpty)
        XCTAssertNil(app.tokens)
        XCTAssertNil(app.store)
        await app.login(username: "unknown", password: "")
        let unknown = try await ready(app)
        XCTAssertTrue(unknown.draftsInMemoryOnly && unknown.draft.isEmpty)
        await app.logout()
        let other = model(host: "h2.test")
        await other.login(username: "1", password: "")
        let fresh = try await ready(other)
        XCTAssertTrue(fresh.draft.isEmpty)
        await other.logout()
    }

    func testR03AndR07ComposerRejectsOldCallbacksAndBackgroundMaterials() async throws {
        // 与正式 BotTabView 共用装配；FixtureTransport 会把任意写请求判为失败。
        let app = model()
        await app.login(username: "1", password: "")
        let store = try await ready(app)
        let first = BotComposerInput(store: store)
        first.text.wrappedValue = "甲案提问"
        first.background.wrappedValue = true
        let file = OutgoingAttachment(filename: "甲.txt", mime: "text/plain", data: Data([1]))
        first.addAttachments([file])
        let mention = MentionCandidate(kind: "document", label: "甲.txt", subpath: "目录/甲.txt", ownerKind: "case", ownerId: 1)
        XCTAssertTrue(first.pickMention(mention))
        store.setPendingQuote(.init(kind: "case", ownerId: 1, subpath: "目录/甲.txt", name: "甲.txt", text: "虚构选段"),
                              for: store.draftOwner)

        // 每次呈现捕获对应 revision。点后台时必须检查整稿，而非只取文字。
        let filled = BotComposerInput(store: store)
        let original = store.draft
        filled.submit(.background)
        XCTAssertTrue(store.errorMessage?.contains("普通发送") == true)
        XCTAssertFalse(store.isSubmitting)
        XCTAssertEqual(store.draft, original)

        await app.selectSession("B")
        let other = BotComposerInput(store: store)
        XCTAssertTrue(other.draft.isEmpty)
        XCTAssertFalse(other.background.wrappedValue)
        other.text.wrappedValue = "乙案提问"
        filled.text.wrappedValue = "延迟的甲案输入"
        filled.quickPrompt("甲案快捷卡")
        filled.submit(.background)
        XCTAssertEqual(store.draft.text, "乙案提问")
        XCTAssertFalse(store.draft.hasMaterials)
        XCTAssertNil(store.errorMessage)

        await app.selectSession("A")
        XCTAssertFalse(filled.isCurrent())
        filled.removeAttachment(file.id)
        filled.removeMention(0)
        filled.removeQuote()
        other.addAttachments([file])
        XCTAssertEqual(store.draft, original)
        await app.logout()
    }

    func testR02OldWebResponseCannotReattachAndFailedIdentityCheckCanRetry() async throws {
        let app = model()
        await auth.pauseNextRestore()
        app.saveWebTokens(access: "1", refresh: UUID().uuidString)
        try await waitFor { await self.auth.isPaused }
        let replacement = UUID().uuidString
        await auth.failNextRestore()
        app.saveWebTokens(access: "2", refresh: replacement)
        try await waitFor { !app.isRestoring }
        XCTAssertNil(app.store)
        XCTAssertNotNil(app.loginError)
        app.saveWebTokens(access: "2", refresh: replacement)
        await auth.release()
        let second = try await ready(app)
        XCTAssertNil(app.loginError)
        XCTAssertEqual(app.user?.id, 2)
        XCTAssertTrue(app.store === second)
        app.saveWebTokens(access: "2", refresh: replacement)
        XCTAssertTrue(app.store === second)
        await app.logout()
    }

    func testR02InactiveIdentityCannotOpenTheAccountsPrivateDraft() async throws {
        let app = model()
        await app.login(username: "1", password: "")
        let store = try await ready(app)
        store.setDraftText("停用前的草稿", for: store.draftOwner)
        await app.logout()
        app.saveWebTokens(access: "inactive", refresh: UUID().uuidString)
        try await waitFor { !app.isRestoring }
        XCTAssertNil(app.user)
        XCTAssertNil(app.store)
        XCTAssertNil(app.tokens)
        XCTAssertNotNil(app.loginError)
        await app.login(username: "1", password: "")
        let reactivated = try await ready(app)
        XCTAssertEqual(reactivated.draft.text, "停用前的草稿")
        XCTAssertNil(app.loginError)
        await app.logout()
    }

    func testR02ExpiredCredentialViewCannotReadOrRefreshAsTheNextUser() async throws {
        let old = LoginCredentials(auth)
        _ = try await auth.login(username: "1", password: "")
        old.invalidate()
        _ = try await auth.login(username: "2", password: "")
        do { _ = try await old.accessToken(); XCTFail("不应返回新用户凭据") } catch is CancellationError {}
        do { _ = try await old.refreshTokens(); XCTFail("不应为旧请求刷新新凭据") } catch is CancellationError {}
    }

    func testR11R13AppOwnsSingleMonitorGatesNotificationsAndValidatesTaps() async throws {
        let sink = FakeNotificationSink()
        let app = model(notificationsEnabled: false, sink: sink)
        await app.login(username: "1", password: "")
        let store = try await ready(app)
        let monitor = try XCTUnwrap(app.taskMonitor)
        XCTAssertTrue(monitor.isRunning)
        monitor.stop() // 避免后台定时请求干扰断言
        monitor.start()
        XCTAssertTrue(app.taskMonitor === monitor, "每个账号只一个监控器")

        // 关闭通知：任务转终态不发系统通知（应用内 monitor.tasks 仍更新）。
        monitor.observe(receipt: AgentTaskReceipt(sessionId: "T", taskId: "t1", taskState: "queued", title: "虚构任务"))
        monitor.observe(receipt: AgentTaskReceipt(sessionId: "T", taskId: "t1", taskState: "succeeded", title: "虚构任务"))
        XCTAssertEqual(monitor.taskState(for: "T"), .succeeded)
        XCTAssertTrue(sink.posts.isEmpty)

        // 打开开关后才有授权请求；任务再次转终态仅一条、文案脱敏。
        app.settings.notificationsEnabled = true
        app.notificationsSettingChanged(true)
        try await waitFor { sink.authorizationRequests == 1 }
        monitor.observe(receipt: AgentTaskReceipt(sessionId: "T2", taskId: "t2", taskState: "running", title: "虚构任务二"))
        monitor.observe(receipt: AgentTaskReceipt(sessionId: "T2", taskId: "t2", taskState: "failed", title: "虚构任务二"))
        monitor.observe(receipt: AgentTaskReceipt(sessionId: "T2", taskId: "t2", taskState: "failed", title: "虚构任务二"))
        XCTAssertEqual(sink.posts.count, 1)
        XCTAssertEqual(sink.posts.first?.title, "后台任务失败")
        XCTAssertFalse(sink.posts.first?.title.contains("虚构任务二") == true)
        XCTAssertFalse(sink.posts.first?.body.contains("虚构任务二") == true)
        XCTAssertEqual(sink.posts.first?.userInfo["sessionId"], "T2")

        // 通知点击：伪造会话不导航；合法会话才切到该会话（不调用任何审批/写入）。
        let forged = try XCTUnwrap(sink.posts.first?.userInfo).merging(["sessionId": "forged-id"]) { _, v in v }
        app.handleNotificationTap(userInfo: forged)
        try await Task.sleep(for: .milliseconds(30))
        XCTAssertNotEqual(store.currentSessionId, "forged-id")
        app.handleNotificationTap(userInfo: sink.posts.first!.userInfo)
        try await waitFor { store.currentSessionId == "T2" }

        // 退登：监控器停止、撤回通知、清空账号投影。
        await app.logout()
        XCTAssertNil(app.taskMonitor)
        XCTAssertFalse(monitor.isRunning)
        XCTAssertEqual(sink.withdrawn.last?.isEmpty, false, "退登撤回本次登录投递的通知")
    }

    /// MAC-R1-002 端到端：写草稿→flush→落盘→文件 mtime/字节确实变化→退登重登（模拟重启，
    /// AppModel 重新构造 ProtectedDraftStorage + CopilotStore 读回档案）→ 草稿仍在且一致。
    /// 旧缺陷下 `DraftBook.storage == nil`，全程不落盘、`draftsInMemoryOnly == true`。
    func testMacR1002DraftPersistsAcrossStorageReopen() async throws {
        let app = model()
        await app.login(username: "1", password: "")
        let store = try await ready(app, session: "A")
        XCTAssertFalse(store.draftsInMemoryOnly, "密钥可用且无旧档时 storage 必须就位，不能一上来就 memoryOnly")
        store.setDraftText("MAC-R1-002 持久化验证草稿", for: store.draftOwner)
        store.flushDrafts()
        XCTAssertFalse(store.draftsInMemoryOnly)

        let account = AccountNamespace(apiURL: URL(string: "https://h1.test/api/v1")!, userID: 1)
        let file = directory.appending(path: account.identifier)
        XCTAssertTrue(FileManager.default.fileExists(atPath: file.path), "flush 后必须落盘加密档案")
        let beforeBytes = try Data(contentsOf: file)
        XCTAssertNil(beforeBytes.range(of: Data("MAC-R1-002".utf8)), "档案不得含明文草稿")
        let beforeMtime = try XCTUnwrap(file.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate)
        try await Task.sleep(for: .milliseconds(30))

        // 再改一次并 flush：文件 mtime/内容必须变化（旧缺陷下全程不变）。
        store.setDraftText("MAC-R1-002 持久化验证草稿 第二版", for: store.draftOwner)
        store.flushDrafts()
        let afterBytes = try Data(contentsOf: file)
        XCTAssertNotEqual(afterBytes, beforeBytes, "flush 必须重写加密档案")
        let afterMtime = try XCTUnwrap(file.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate)
        XCTAssertGreaterThan(afterMtime, beforeMtime, "flush 必须更新档案 mtime")

        // 模拟重启：退登（封存）→ 重新登录（AppModel 新构造 ProtectedDraftStorage + CopilotStore 读回）。
        await app.logout()
        await app.login(username: "1", password: "")
        let reopenedStore = try await ready(app, session: "A")
        XCTAssertFalse(reopenedStore.draftsInMemoryOnly, "重启后必须能从密文档案恢复（memoryOnly == false）")
        XCTAssertEqual(reopenedStore.draft.text, "MAC-R1-002 持久化验证草稿 第二版")
        await app.logout()
    }

    /// MAC-R1-002 孤儿旧档：档案在、密钥永久丢失（历史上迁移删旧项双区误删留下的真实状态）。
    /// `ProtectedDraftStorage.read` 必须保留原件为 `.orphan-<ts>` 备份并返回 nil，
    /// 让 DraftBook 用新密钥重建可写档案（`draftsInMemoryOnly == false`），不静默丢且不永久降级。
    func testMacR1002OrphanedArchiveQuarantinedAndNewDraftWrites() async throws {
        let account = AccountNamespace(apiURL: URL(string: "https://h1.test/api/v1")!, userID: 1)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let file = directory.appending(path: account.identifier)

        // 用「旧密钥」写一份旧档；真实事故状态下旧 keychain 项已没，
        // keychainKey(create: false) 抛 errSecItemNotFound（不会白送一把新钥匙）。
        let oldKey = SymmetricKey(size: .bits256)
        let oldPlain = Data("旧密钥时代无法再解开的密文".utf8)
        let sealed = try XCTUnwrap(try AES.GCM.seal(oldPlain, using: oldKey, authenticating: Data(account.identifier.utf8)).combined)
        try sealed.write(to: file)

        let defaults = UserDefaults(suiteName: UUID().uuidString)!
        let settings = SettingsStore(defaults: defaults, environment: [
            "FACHUAN_API_BASE_URL": "https://h1.test/api/v1", "FACHUAN_WEB_URL": "https://h1.test",
        ])
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [FixtureTransport.self]
        let draftDirectory = directory
        let newKey = key
        var keyLost = true
        let app = AppModel(
            settings: settings,
            session: URLSession(configuration: config),
            auth: auth,
            draftStorage: {
                ProtectedDraftStorage(directory: draftDirectory) { _, create in
                    if keyLost && !create { throw KeychainStoreError.unexpectedStatus(errSecItemNotFound) }
                    return newKey
                }
            },
            cacheStore: EncryptedSQLiteCacheStore(
                directory: draftDirectory.appending(path: "cache", directoryHint: .isDirectory),
                keyProvider: { [newKey] _, _ in newKey }
            )
        )
        await app.login(username: "1", password: "")
        let store = try await ready(app, session: "A")
        XCTAssertFalse(store.draftsInMemoryOnly, "孤儿旧档隔离后应以新密钥重建可写档案")
        let orphans = try FileManager.default.contentsOfDirectory(atPath: directory.path)
            .filter { $0.hasPrefix(account.identifier + ".orphan-") }
        XCTAssertEqual(orphans.count, 1, "旧密文必须保留为 orphan 备份，不能静默丢弃")
        XCTAssertEqual(try Data(contentsOf: directory.appending(path: orphans[0])), sealed, "orphan 备份必须与旧密文逐字节一致")

        // 新密钥重建的档案可写可恢复（write 走 create: true，keyProvider 给新钥匙）。
        store.setDraftText("新密钥重建后的草稿", for: store.draftOwner)
        store.flushDrafts()
        XCTAssertFalse(store.draftsInMemoryOnly)
        await app.logout()
        keyLost = false
        await app.login(username: "1", password: "")
        let reopened = try await ready(app, session: "A")
        XCTAssertFalse(reopened.draftsInMemoryOnly)
        XCTAssertEqual(reopened.draft.text, "新密钥重建后的草稿")
        await app.logout()
    }

    /// 「草稿仅本次可用」数据链路：`CopilotStore.draftsInMemoryOnly` → `BotComposerInput(store:)` → `memoryOnlyNotice`。
    /// 持久化可用时为 nil（不显示）；storage == nil（副窗口 / 未验证身份）时为 README:75 文案。
    func testMacR1002ComposerInputCarriesMemoryOnlyNotice() async throws {
        let app = model()
        await app.login(username: "1", password: "")
        let persistent = try await ready(app, session: "A")
        XCTAssertFalse(persistent.draftsInMemoryOnly)
        let persistentInput = BotComposerInput(store: persistent)
        XCTAssertFalse(persistentInput.memoryOnly)
        XCTAssertNil(persistentInput.memoryOnlyNotice, "正常落盘时输入区不显示降级提示")

        // 副窗口（AppModel.makeSecondaryWindowStore 传 storage: nil）→ memoryOnly → 必须提示。
        let secondary = try XCTUnwrap(app.makeSecondaryWindowStore())
        XCTAssertTrue(secondary.draftsInMemoryOnly)
        let secondaryInput = BotComposerInput(store: secondary)
        XCTAssertTrue(secondaryInput.memoryOnly)
        XCTAssertEqual(secondaryInput.memoryOnlyNotice, "身份或存储保护不可用，草稿仅本次可用")
        await app.logout()
    }

    func testR02ProtectedArchiveRequiresOriginalKeyAndAccountEvenAfterFileCopy() async throws {
        let base = URL(string: "https://h1.test/api/v1")!
        let first = AccountNamespace(apiURL: base, userID: 1)
        let second = AccountNamespace(apiURL: base, userID: 2)
        let bytes = Data("虚构选段与正文".utf8)
        let storage = ProtectedDraftStorage(directory: directory) { [key] _, _ in key }
        try storage.write(bytes, for: first)
        let file = directory.appending(path: first.identifier)
        let sealed = try Data(contentsOf: file)
        XCTAssertNil(sealed.range(of: bytes))
        XCTAssertEqual(try directory.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup, true)
        let reopened = ProtectedDraftStorage(directory: directory) { [key] _, create in
            XCTAssertFalse(create)
            return key
        }
        XCTAssertEqual(try reopened.read(for: first), bytes)
        try sealed.write(to: directory.appending(path: second.identifier))
        XCTAssertThrowsError(try reopened.read(for: second))
        let wrongKey = ProtectedDraftStorage(directory: directory) { _, _ in SymmetricKey(size: .bits256) }
        XCTAssertThrowsError(try wrongKey.read(for: first))
        let locked = ProtectedDraftStorage(directory: directory) { _, create in
            XCTAssertFalse(create)
            throw CocoaError(.fileReadNoPermission)
        }
        XCTAssertThrowsError(try locked.read(for: first))
        XCTAssertEqual(try Data(contentsOf: file), sealed)
    }

    func testProtectedDraftStorageEvictsMemoryKeyWipesArchiveAndHardensPermissions() throws {
        let base = URL(string: "https://h1.test/api/v1")!
        let account = AccountNamespace(apiURL: base, userID: 7)
        var reads = 0
        let storage = ProtectedDraftStorage(directory: directory) { [key] _, _ in
            reads += 1
            return key
        }
        let plaintext = Data("虚构草稿：屏锁驱逐内存密钥验证".utf8)
        try storage.write(plaintext, for: account)
        XCTAssertEqual(reads, 1)
        XCTAssertEqual(try storage.read(for: account), plaintext)
        XCTAssertEqual(reads, 1, "未驱逐前命中内存密钥")

        // 屏锁/退后台：只擦内存密钥，磁盘密文保留，下次读取按需重取密钥
        storage.evictMemoryKeys()
        XCTAssertEqual(try storage.read(for: account), plaintext, "驱逐后仍可解密同一份密文")
        XCTAssertEqual(reads, 2, "驱逐后必须重新向 Provider/Keychain 取密钥")

        // 静态加密补全：目录 0700、密文文件 0600
        let file = directory.appending(path: account.identifier)
        let dirPerms = (try FileManager.default.attributesOfItem(atPath: directory.path)[.posixPermissions] as? NSNumber)?.intValue
        let filePerms = (try FileManager.default.attributesOfItem(atPath: file.path)[.posixPermissions] as? NSNumber)?.intValue
        XCTAssertEqual(dirPerms, 0o700)
        XCTAssertEqual(filePerms, 0o600)

        // 销毁闭环：删密文文件 + 擦内存密钥 + 删 Keychain 项（此处自定义 Provider 不碰系统钥匙串），幂等
        try storage.wipe(for: account)
        XCTAssertFalse(FileManager.default.fileExists(atPath: file.path))
        XCTAssertNil(try storage.read(for: account))
        try storage.wipe(for: account)
    }

    func testScreenLockEvictsInMemoryKeysAndKeepsEncryptedDraftReadableAfterUnlock() async throws {
        let defaults = UserDefaults(suiteName: "w2608-\(UUID().uuidString)")!
        let settings = SettingsStore(defaults: defaults, environment: [
            "FACHUAN_API_BASE_URL": "https://h1.test/api/v1", "FACHUAN_WEB_URL": "https://h1.test",
        ])
        settings.biometricLockEnabled = true
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [FixtureTransport.self]
        var draftKeyReads = 0
        let directory = self.directory
        let key = self.key
        let app = AppModel(
            settings: settings,
            session: URLSession(configuration: config),
            auth: auth,
            draftStorage: {
                ProtectedDraftStorage(directory: directory) { _, _ in
                    draftKeyReads += 1
                    return key
                }
            },
            cacheStore: EncryptedSQLiteCacheStore(
                directory: directory.appending(path: "cache", directoryHint: .isDirectory),
                keyProvider: { _, _ in key }
            )
        )
        await app.login(username: "1", password: "")
        let store = try await ready(app, session: "A")
        store.setDraftText("虚构草稿：锁屏即擦", for: store.draftOwner)
        store.flushDrafts()
        let baseline = draftKeyReads
        XCTAssertGreaterThanOrEqual(baseline, 1)
        store.setDraftText("虚构草稿：未锁屏时命中内存密钥", for: store.draftOwner)
        store.flushDrafts()
        XCTAssertEqual(draftKeyReads, baseline, "未驱逐前命中内存密钥")

        // 与 AppModel 注册的 DistributedNotificationCenter 回调同一处理入口：系统锁屏 → 驱逐内存密钥。
        // 用 applyMacScreenLockState 而不是真的 post 系统通知，避免把 com.apple.screenIsLocked 广播给本机其它 App。
        await MainActor.run { app.applyMacScreenLockState(true) }
        XCTAssertTrue(app.isMacScreenLocked)
        store.setDraftText("虚构草稿：解锁后透明重取", for: store.draftOwner)
        store.flushDrafts()
        XCTAssertEqual(draftKeyReads, baseline + 1, "锁屏必须驱逐草稿内存密钥")

        await MainActor.run { app.applyMacScreenLockState(false) }
        XCTAssertFalse(app.isMacScreenLocked)
        XCTAssertEqual(store.draft.text, "虚构草稿：解锁后透明重取")

        // 显式销毁本机加密数据：草稿密文文件与缓存库一并删除
        try await app.destroyLocalEncryptedData()
        let draftLeftovers = try FileManager.default.contentsOfDirectory(atPath: directory.path)
            .filter { $0.count == 64 }
        XCTAssertTrue(draftLeftovers.isEmpty, "销毁后不得残留草稿密文文件")
        await app.logout()
    }

    func testD4SecondaryWindowIsolatesSelectionAndNeverClobbersPrimaryEncryptedDraftArchive() async throws {
        let app = model()
        await app.login(username: "1", password: "")
        let primary = try await ready(app, session: "A")
        primary.setDraftText("主窗口持久化甲案草稿", for: primary.draftOwner)
        primary.flushDrafts()

        let secondary = try XCTUnwrap(app.makeSecondaryWindowStore())
        XCTAssertTrue(app.isOwnedStore(primary))
        XCTAssertTrue(app.isOwnedStore(secondary))
        XCTAssertTrue(secondary.draftsInMemoryOnly, "辅助窗口遵循单写者原则，不抢写主窗口加密草稿档案")

        try await waitFor { !secondary.sessions.isEmpty }
        await secondary.selectSession("B")
        XCTAssertEqual(secondary.currentSessionId, "B")
        XCTAssertEqual(primary.currentSessionId, "A", "辅助窗口切换会话不得影响主窗口当前会话")

        secondary.setDraftText("辅助窗口乙案临时草稿", for: secondary.draftOwner)
        secondary.flushDrafts()
        XCTAssertEqual(primary.draft.text, "主窗口持久化甲案草稿")

        // 辅助窗口新建本地草稿同样受 isOwnedStore 放行，且不影响主窗口
        secondary.startDraft(scope: SessionScope(kind: .caseGroup, refId: 2, title: "租赁"))
        XCTAssertNil(secondary.currentSessionId)
        XCTAssertEqual(primary.currentSessionId, "A")

        // 退登后主/辅窗口 Store 一并收回，重新登录验证主窗口磁盘加密草稿未被辅助窗口覆盖
        await app.logout()
        XCTAssertFalse(app.isOwnedStore(secondary))
        XCTAssertTrue(secondary.sessions.isEmpty && secondary.draft.isEmpty)

        await app.login(username: "1", password: "")
        let restored = try await ready(app, session: "A")
        XCTAssertEqual(restored.draft.text, "主窗口持久化甲案草稿")
        await app.logout()
    }

    func testDeepLinkOpenURLRoutesSafelyAndClearsLiveServicesOnLogout() async throws {
        let app = model()
        await app.login(username: "1", password: "")
        let store = try await ready(app, session: "A")
        XCTAssertNotNil(app.memoryNoteAPI)
        XCTAssertNotNil(app.reviewSynthesisAPI)
        XCTAssertNotNil(app.docWorkspaceAPI)

        // 任务中心与微信来件深链：切回 Bot 标签并生成非空触发令牌
        app.handleOpenURL(URL(string: "fachuan://task-center")!)
        XCTAssertEqual(app.requestedTab?.isBot, true)
        let firstTrigger = try XCTUnwrap(app.requestedOpenTaskCenter)

        app.handleOpenURL(URL(string: "fachuan://wechat-intake")!)
        XCTAssertNotEqual(app.requestedOpenTaskCenter, firstTrigger)

        // 业务深链：切到 Web 标签并构造站内相对路径；拒绝 // 外部协议相对跳转
        app.handleOpenURL(URL(string: "fachuan://case/2")!)
        XCTAssertEqual(app.requestedTab?.isBot, false)
        XCTAssertEqual(app.requestedWebPath?.path, "/cases/2")
        app.openInWeb(path: "//evil.example/phish")
        XCTAssertEqual(app.requestedWebPath?.path, "/cases/2")

        // 会话深链：只允许切到当前账号已核验会话，伪造 sessionId 不导航
        app.handleOpenURL(URL(string: "fachuan://session/forged-session")!)
        try await Task.sleep(for: .milliseconds(30))
        XCTAssertEqual(store.currentSessionId, "A")

        app.handleOpenURL(URL(string: "fachuan://session/B")!)
        try await waitFor { store.currentSessionId == "B" }
        XCTAssertEqual(app.requestedTab?.isBot, true)

        await app.logout()
        XCTAssertNil(app.memoryNoteAPI)
        XCTAssertNil(app.reviewSynthesisAPI)
        XCTAssertNil(app.docWorkspaceAPI)
        XCTAssertNil(app.requestedOpenTaskCenter)
    }

    func testDeepLinkBeforeLoginQueuesUntilAttachAndLogoutClearsQueue() async throws {
        let app = model()

        // 未登录时收到深链：先入队，不提前改 UI 意图；登录 attach 后补消费
        app.handleOpenURL(URL(string: "fachuan://case/2")!)
        XCTAssertNil(app.requestedWebPath)
        await app.login(username: "1", password: "")
        _ = try await ready(app, session: "A")
        XCTAssertEqual(app.requestedTab?.isBot, false)
        XCTAssertEqual(app.requestedWebPath?.path, "/cases/2")

        // 合同深链映射到前端真实路由 /projects/:id
        app.handleOpenURL(URL(string: "fachuan://contract/7")!)
        XCTAssertEqual(app.requestedWebPath?.path, "/projects/7")

        // 显式登出清空待处理队列，换号后不会消费旧深链
        app.handleOpenURL(URL(string: "fachuan://case/9")!)
        await app.logout()
        await app.login(username: "2", password: "")
        _ = try await ready(app, session: "A")
        XCTAssertNil(app.requestedWebPath)
        await app.logout()
    }

    func testSecondaryWindowInvalidatesOnAccountSwitchAndPreservesWebNavIntent() async throws {
        let app = model()
        await app.login(username: "1", password: "")
        _ = try await ready(app, session: "A")
        let oldSecondary = try XCTUnwrap(app.makeSecondaryWindowStore())
        XCTAssertTrue(app.isOwnedStore(oldSecondary))

        // 切账号（不经退出直接换凭据）必须吊销旧辅助窗口 Store，并能为新账号重新派生
        await app.login(username: "2", password: "")
        _ = try await ready(app, session: "A")
        XCTAssertFalse(app.isOwnedStore(oldSecondary), "换账号后旧辅助窗口 Store 不得继续归属当前登录代次")
        let newSecondary = try XCTUnwrap(app.makeSecondaryWindowStore())
        XCTAssertTrue(app.isOwnedStore(newSecondary))
        XCTAssertFalse(oldSecondary === newSecondary)

        app.openInWeb(path: FachuanRoutes.contractWebPath(42))
        XCTAssertEqual(app.requestedTab?.isBot, false)
        XCTAssertEqual(app.requestedWebPath?.path, "/projects/42")
        app.openInWeb(path: "https://evil.example/phish")
        XCTAssertEqual(app.requestedWebPath?.path, "/projects/42")

        await app.logout()
    }

    func testBiometricLockLifecycleAndEcosystemIntake() async throws {
        var fakeNow = Date(timeIntervalSince1970: 1_000_000)
        let lock = BiometricLockController(
            authenticator: { _ in .success },
            now: { fakeNow }
        )
        lock.bindAccount("acct-1", enabled: true)
        XCTAssertFalse(lock.isLocked)

        // 后台停留超过 5 分钟回到前台必须锁住
        lock.noteBackgrounded(enabled: true)
        fakeNow = fakeNow.addingTimeInterval(360)
        lock.noteBecameActive(enabled: true, timeoutMinutes: 5)
        XCTAssertTrue(lock.isLocked)

        let shielded = lock.shieldState(accountID: "acct-1", sceneShielded: false, deviceLocked: false)
        XCTAssertTrue(shielded.isShielded)
        XCTAssertEqual(shielded.unlockPrompt, .unlockRequired)

        // 生物识别认证成功后解除遮罩
        await lock.unlock()
        XCTAssertFalse(lock.isLocked)

        // 换账号自动重锁
        lock.bindAccount("acct-2", enabled: true)
        XCTAssertTrue(lock.isLocked)
        XCTAssertEqual(lock.lastPrompt, .accountChanged)

        // 生态入口速问带入当前草稿
        let app = model()
        await app.login(username: "1", password: "")
        let store = try await ready(app, session: "A")
        app.ingestEcosystemPrompt("请核查第 8 条违约责任", autoSend: false)
        XCTAssertTrue(store.draft.text.contains("请核查第 8 条违约责任"))
        XCTAssertEqual(app.requestedTab?.isBot, true)

        await app.logout()
    }

    // MARK: - 注册（POST /organization/register）

    func testRegisterPendingApprovalStopsAtOutcomeWithoutLogin() async {
        await auth.setNextRegisterResponse(RegisterResponse(
            success: true,
            user: LawyerUser(username: "newlawyer", isAdmin: false, isActive: false),
            requiresApproval: true,
            setupInProgress: false,
            message: "注册成功，请等待管理员审批后登录"
        ))
        let app = model()
        await app.register(username: "  newlawyer ", password: samplePassword, realName: " ", phone: "13800000000")

        XCTAssertNil(app.registerError)
        XCTAssertEqual(app.registrationOutcome?.isPendingApproval, true)
        XCTAssertEqual(app.registrationOutcome?.message, "注册成功，请等待管理员审批后登录")
        XCTAssertNil(app.user, "待审批账号不得建立会话")
        XCTAssertFalse(app.isRegistering)
        let calls = await auth.calls
        XCTAssertEqual(calls.register, 1)
        XCTAssertEqual(calls.login, 0, "待审批用户不应尝试登录")
        let input = await auth.lastRegisterInput
        XCTAssertEqual(input?.username, "newlawyer")
        XCTAssertEqual(input?.password, samplePassword)
        XCTAssertNil(input?.realName, "仅空白的选填字段应传 nil")
        XCTAssertEqual(input?.phone, "13800000000") // privacy-allow
    }

    func testRegisterFirstUserLogsInAndClearsOutcomeOnSuccess() async {
        await auth.setNextRegisterResponse(RegisterResponse(
            success: true,
            user: LawyerUser(username: "firstuser", isAdmin: true, isActive: true),
            requiresApproval: false,
            setupInProgress: true,
            message: "注册成功，系统正在初始化..."
        ))
        let app = model()
        await app.register(username: "firstuser", password: samplePassword)
        _ = try? await ready(app)

        XCTAssertNil(app.registrationOutcome, "自动登录成功直接进系统，不停在结果页")
        XCTAssertNil(app.registerError)
        XCTAssertNil(app.loginError)
        XCTAssertNotNil(app.user)
        let calls = await auth.calls
        XCTAssertEqual(calls.register, 1)
        XCTAssertEqual(calls.login, 1, "首位用户注册后应走同一登录链路")
        await app.logout()
    }

    func testRegisterValidatesInputsBeforeCallingBackend() async {
        let app = model()
        await app.register(username: "ab", password: samplePassword)
        XCTAssertEqual(app.registerError, "用户名至少 3 个字符")
        await app.register(username: "lawyer", password: "short") // pragma: allowlist secret
        XCTAssertEqual(app.registerError, "密码至少 8 位")
        let calls = await auth.calls
        XCTAssertEqual(calls.register, 0)
    }

    func testRegisterBusinessFailureShowsServerMessage() async {
        await auth.setNextRegisterResponse(RegisterResponse(success: false, message: "注册信息无效或用户名已存在"))
        let app = model()
        await app.register(username: "lawyer", password: samplePassword)
        XCTAssertEqual(app.registerError, "注册信息无效或用户名已存在")
        XCTAssertNil(app.registrationOutcome)
        XCTAssertFalse(app.isRegistering)
    }

    func testRegisterNetworkFailureMapsToReadableMessage() async {
        await auth.failNextRegister(.http(status: 429, body: #"{"message":"请求过于频繁,请 17 秒后重试"}"#))
        let app = model()
        await app.register(username: "lawyer", password: samplePassword)
        XCTAssertEqual(app.registerError, "请求过于频繁,请 17 秒后重试")
        XCTAssertFalse(app.isRegistering)
    }

    func testRegisterFailClosedWithoutAPIURL() async {
        let defaults = UserDefaults(suiteName: UUID().uuidString)!
        let settings = SettingsStore(defaults: defaults, environment: [
            "FACHUAN_API_BASE_URL": "ftp://bad.example.test/api/v1",
            "FACHUAN_WEB_URL": "https://h1.test",
        ])
        let app = AppModel(
            settings: settings,
            session: URLSession(configuration: .ephemeral),
            auth: auth,
            draftStorage: { [directory, key] in
                ProtectedDraftStorage(directory: directory, keyProvider: { _, _ in key })
            },
            cacheStore: EncryptedSQLiteCacheStore(
                directory: directory.appending(path: "cache", directoryHint: .isDirectory),
                keyProvider: { [key] _, _ in key }
            )
        )
        await app.register(username: "lawyer", password: samplePassword)
        XCTAssertEqual(app.registerError, "服务器地址配置无效，无法注册。请在设置中修正 API 地址后重新启动应用。")
        let calls = await auth.calls
        XCTAssertEqual(calls.register, 0, "fail-closed 启动不得发起注册请求")
    }

    func testLeaveRegistrationClearsOutcomeAndError() async {
        await auth.setNextRegisterResponse(RegisterResponse(success: true, requiresApproval: true, message: "等审批"))
        let app = model()
        await app.register(username: "lawyer", password: samplePassword)
        XCTAssertNotNil(app.registrationOutcome)
        app.beginRegistration()
        XCTAssertNil(app.registrationOutcome)
        XCTAssertNil(app.registerError)
        await app.register(username: "lawyer", password: samplePassword)
        app.leaveRegistration()
        XCTAssertNil(app.registrationOutcome)
        XCTAssertNil(app.registerError)
        XCTAssertFalse(app.isRegistering)
    }

    func testInvalidStartupConfigurationIsFailClosedWithoutAuthOrNetwork() async {
        let defaults = UserDefaults(suiteName: UUID().uuidString)!
        let settings = SettingsStore(defaults: defaults, environment: [
            "FACHUAN_API_BASE_URL": "ftp://bad.example.test/api/v1",
            "FACHUAN_WEB_URL": "https://h1.test",
        ])
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [FixtureTransport.self]
        let app = AppModel(settings: settings, session: URLSession(configuration: config), auth: auth,
                           draftStorage: { [directory, key] in
            ProtectedDraftStorage(directory: directory, keyProvider: { _, _ in key })
        }, cacheStore: EncryptedSQLiteCacheStore(
            directory: directory.appending(path: "cache", directoryHint: .isDirectory),
            keyProvider: { [key] _, _ in key }
        ))
        XCTAssertNil(app.apiURL, "启动配置非法时 AppModel 不得持有可用 API 地址")
        XCTAssertEqual(app.startupConfigurationIssue, .unsupportedScheme("ftp"))

        await app.restore()
        XCTAssertFalse(app.isRestoring)
        XCTAssertNil(app.user)
        await app.login(username: "1", password: "")
        XCTAssertNil(app.user)
        XCTAssertEqual(app.loginError, "服务器地址配置无效，无法登录。请在设置中修正 API 地址后重新启动应用。")
        let calls = await auth.calls
        XCTAssertEqual(calls.restore, 0, "fail-closed 启动不得读取钥匙串/恢复会话")
        XCTAssertEqual(calls.login, 0, "fail-closed 启动不得发起登录请求")
        XCTAssertNil(app.makeSecondaryWindowStore())
    }

    func testMacWindowLiveComposerTypesAndReceivesStreamingReplyFromHomeAndFollowUp() async throws {
        _ = NSApplication.shared
        LiveChatRoundTripTransport.reset()
        let app = model(host: "e2e.test")
        await app.login(username: "1", password: "")
        // 端到端链路含真实 SwiftUI 首帧布局 + SSE 流；慢 runner/高负载下 3s 默认超时不够，单独放宽。
        let waitTimeout = Duration.seconds(20)
        try await waitFor(timeout: waitTimeout) { app.store?.isScopeConfirmed == true }
        let store = try XCTUnwrap(app.store)
        XCTAssertTrue(store.messages.isEmpty, "首页应为空态")

        let window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1280, height: 860),
            styleMask: [.titled, .resizable],
            backing: .buffered,
            defer: false
        )
        window.isReleasedWhenClosed = false
        defer { window.close() }
        window.contentViewController = NSHostingController(rootView: BotTabView(model: app, onWebLogin: {}))
        let content = try XCTUnwrap(window.contentView)

        func findTextView(in view: NSView) -> NSTextView? {
            if let tv = view as? NSTextView, tv.isEditable { return tv }
            for subview in view.subviews {
                if let found = findTextView(in: subview) { return found }
            }
            return nil
        }

        // 1) 首页居中态找到真实 NSTextView，验证默认开启后端最高思考强度，输入文字并用裸回车发送
        try await waitFor(timeout: waitTimeout) {
            content.layoutSubtreeIfNeeded()
            return findTextView(in: content) != nil
        }
        try await waitFor(timeout: waitTimeout) { !store.backends.isEmpty }
        XCTAssertEqual(store.selectedThinkingLevel, "high", "加载后端后应默认启用当前支持的最高思考档位")

        let homeEditor = try XCTUnwrap(findTextView(in: content))
        homeEditor.insertText("你好，请核对第一轮", replacementRange: NSRange(location: 0, length: 0))
        XCTAssertEqual(store.draft.text, "你好，请核对第一轮")
        // 等 SwiftUI 把最新草稿绑定回写到原生编辑器；待提交闭包携带最新 revision 再回车。
        try await waitForComposerRefresh(homeEditor, timeout: waitTimeout)

        let plainReturn = try XCTUnwrap(NSEvent.keyEvent(
            with: .keyDown,
            location: .zero,
            modifierFlags: [],
            timestamp: 0,
            windowNumber: window.windowNumber,
            context: nil,
            characters: "\r",
            charactersIgnoringModifiers: "\r",
            isARepeat: false,
            keyCode: 36
        ))
        homeEditor.keyDown(with: plainReturn)

        do {
            try await waitFor(timeout: waitTimeout) {
                store.messages.contains { $0.role == .assistant && !$0.streaming && $0.content == "收到，这是第一轮回复" }
            }
        } catch {
            XCTFail("第一轮未收到回复: session=\(store.currentSessionId ?? "nil") err=\(store.errorMessage ?? "nil") draft=\(store.draft.text) msgs=\(store.messages.map { "\($0.role.rawValue):\($0.content):s=\($0.streaming)" })")
            throw error
        }
        XCTAssertEqual(store.currentSessionId, "live-1")
        XCTAssertTrue(store.draft.text.isEmpty, "首轮发送后草稿应清空")

        // 2) 从首页切换到活跃消息页后，再次在真实 NSTextView 输入并发送第二轮追问
        try await waitFor(timeout: waitTimeout) {
            content.layoutSubtreeIfNeeded()
            return findTextView(in: content) != nil
        }
        let chatEditor = try XCTUnwrap(findTextView(in: content))
        chatEditor.insertText("继续核对第二轮", replacementRange: NSRange(location: 0, length: 0))
        XCTAssertEqual(store.draft.text, "继续核对第二轮")
        try await waitForComposerRefresh(chatEditor, timeout: waitTimeout)
        chatEditor.keyDown(with: plainReturn)

        do {
            try await waitFor(timeout: waitTimeout) {
                store.messages.contains { $0.role == .assistant && !$0.streaming && $0.content == "收到，这是第二轮回复" }
            }
        } catch {
            XCTFail("第二轮未收到回复: session=\(store.currentSessionId ?? "nil") err=\(store.errorMessage ?? "nil") draft=\(store.draft.text) msgs=\(store.messages.map { "\($0.role.rawValue):\($0.content):s=\($0.streaming)" })")
            throw error
        }
        XCTAssertEqual(store.messages.filter { $0.role == .assistant }.count, 2)
        await app.logout()
    }
}
