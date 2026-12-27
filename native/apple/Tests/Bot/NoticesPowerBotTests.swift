import CryptoKit
import Foundation
import XCTest
@testable import FachuanKit

/// 2026-12-27 macOS 原生客户端 R2 壳层行为测试：
/// - NOW-2：回答完成 / 审批到达 / 提问到达三类通知统一经 `AppModel.postNotification` 闸控与去重；
///   文案固定通用、绝不带案名/会话标题/提问正文/工具名与参数；`detachAccount` 统一 withdraw。
/// - NOW-3：运行中防睡眠断言（`PowerAssertionState` + 可注入 `SleepActivityControlling`）：
///   活跃 run 计数 > 0 恰好 begin 一次，归零/退登/账号交接立即 end 一次，状态机幂等。
@MainActor
final class NoticesPowerBotTests: XCTestCase {
    // MARK: - Test doubles

    private actor BotTestAuth: AppAuthentication {
        private var pair: TokenPair?
        private var handler: (@Sendable (TokenPair?) -> Void)?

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
            save(tokens: TokenPair(access: username, refresh: UUID().uuidString))
            return LawyerUser(id: Int(username) ?? 1, username: username, isActive: true)
        }
        func register(username: String, password: String, realName: String?, phone: String?) throws -> RegisterResponse {
            RegisterResponse(success: true)
        }
        func restoreSession() async -> LawyerUser? {
            guard let name = pair?.access else { return nil }
            return LawyerUser(id: Int(name) ?? 1, username: name, isActive: true)
        }
    }

    /// 记录三类通知（title / body / identifier / userInfo）与 withdraw 请求。
    private final class RecordingNotificationSink: AppNotificationSink, @unchecked Sendable {
        struct Post: Equatable {
            let title: String
            let body: String
            let identifier: String
            let userInfo: [String: String]
        }

        private let lock = NSLock()
        private var _posts: [Post] = []
        private var _withdrawn: [String] = []
        private var _authorizationRequests = 0

        var posts: [Post] { lock.withLock { _posts } }
        var withdrawn: [String] { lock.withLock { _withdrawn } }
        var authorizationRequests: Int { lock.withLock { _authorizationRequests } }

        func requestAuthorization() async { lock.withLock { _authorizationRequests += 1 } }
        func authorizationState() async -> AppNotificationAuthorizationState { .authorized }
        func post(title: String, body: String, identifier: String, userInfo: [String: String]) {
            lock.withLock { _posts.append(Post(title: title, body: body, identifier: identifier, userInfo: userInfo)) }
        }
        func withdraw(_ identifiers: [String]) {
            lock.withLock { _withdrawn.append(contentsOf: identifiers) }
        }
    }

    /// NOW-3：可注入的防睡眠断言替身，记录 begin/end 次数。
    private final class FakeSleepActivity: SleepActivityControlling, @unchecked Sendable {
        private let lock = NSLock()
        private var _begins = 0
        private var _ends = 0
        var begins: Int { lock.withLock { _begins } }
        var ends: Int { lock.withLock { _ends } }
        func begin() { lock.withLock { _begins += 1 } }
        func end() { lock.withLock { _ends += 1 } }
    }

    /// 虚构传输：会话列表直接含一个 chat 会话（live-1），消息 POST 走真实 SSE（delta + done）。
    /// `failNextTurn` 时下一轮以 error 帧收尾，用于验证失败终态通知。
    private final class NoticesTransport: URLProtocol, @unchecked Sendable {
        final class State: @unchecked Sendable {
            private let lock = NSLock()
            private var _turns = 0
            private var _failNext = false
            var turns: Int { lock.withLock { _turns } }
            var failNext: Bool { lock.withLock { _failNext } }
            func setFailNext(_ value: Bool) { lock.withLock { _failNext = value } }
            func nextTurn() -> Int { lock.withLock { _turns += 1; return _turns } }
        }

        static let state = State()

        override class func canInit(with request: URLRequest) -> Bool { true }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
        override func stopLoading() {}

        override func startLoading() {
            guard let url = request.url, url.host == "notices.test" else {
                XCTFail("通知测试不得访问外部地址")
                client?.urlProtocol(self, didFailWithError: URLError(.badURL))
                return
            }
            let sessionJSON = #"{"session_id":"live-1","title":"示例会话标题","origin":"chat","agent_kind":"pi","status":"active","llm_model":"example-model","created_at":"","updated_at":""}"#
            let body: String
            var mime = "application/json"
            switch (request.httpMethod, url.path) {
            case ("GET", "/api/v1/agent/sessions"):
                body = "[\(sessionJSON)]"
            case ("GET", "/api/v1/agent/backends"):
                body = #"[{"kind":"pi","label":"示例后端","description":"默认","available":true,"reason":"","models":["example-model"],"default_model":"example-model","thinking_levels":["off","low","high"]}]"#
            case ("GET", "/api/v1/contracts/contracts"): body = #"{"items":[]}"#
            case ("GET", "/api/v1/cases/cases"): body = "[]"
            case ("GET", _): body = "[]"
            case ("POST", "/api/v1/agent/sessions/live-1/messages"):
                let turn = Self.state.nextTurn()
                mime = "text/event-stream"
                if Self.state.failNext {
                    Self.state.setFailNext(false)
                    body = "data: {\"type\":\"delta\",\"content\":\"示例半截正文\"}\n\n"
                        + "data: {\"type\":\"error\",\"code\":\"tool_error\",\"message\":\"示例失败原因\"}\n\n"
                } else {
                    body = "data: {\"type\":\"delta\",\"content\":\"示例回答正文第\(turn)轮\"}\n\n"
                        + "data: {\"type\":\"done\",\"session_id\":\"live-1\",\"message_id\":\(100 + turn),\"finish_reason\":\"ok\"}\n\n"
                }
            default:
                body = "{}"
            }
            let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type": mime])!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Data(body.utf8))
            client?.urlProtocolDidFinishLoading(self)
        }
    }

    private let directory = URL.temporaryDirectory
        .appending(path: "notices-power-\(UUID().uuidString)", directoryHint: .isDirectory)
    private let key = SymmetricKey(size: .bits256)

    private func makeModel(notificationsEnabled: Bool = true,
                           sink: (any AppNotificationSink)? = nil,
                           sleep: (any SleepActivityControlling)? = nil) -> AppModel {
        let suite = "notices-power-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.set(notificationsEnabled, forKey: "fachuan.notificationsEnabled")
        let settings = SettingsStore(defaults: defaults, environment: [
            "FACHUAN_API_BASE_URL": "https://notices.test/api/v1",
            "FACHUAN_WEB_URL": "https://notices.test",
        ])
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [NoticesTransport.self]
        let directory = self.directory
        let key = self.key
        return AppModel(
            settings: settings,
            session: URLSession(configuration: config),
            auth: BotTestAuth(),
            draftStorage: { EmptyNoticesDraftStorage() },
            cacheStore: EncryptedSQLiteCacheStore(
                directory: directory.appending(path: "cache", directoryHint: .isDirectory),
                keyProvider: { _, _ in key }
            ),
            notificationSink: sink,
            sleepActivity: sleep
        )
    }

    private func waitFor(timeout: Duration = .seconds(5), _ condition: @MainActor () async -> Bool) async throws {
        let end = ContinuousClock.now + timeout
        while !(await condition()) {
            if ContinuousClock.now >= end { throw URLError(.timedOut) }
            try await Task.sleep(for: .milliseconds(5))
        }
    }

    /// 登录并等待 store 选中 live-1 会话、归属已确认。
    private func loginReady(_ app: AppModel) async throws -> CopilotStore {
        await app.login(username: "1", password: "")
        try await waitFor { app.store?.currentSessionId == "live-1" && app.store?.isScopeConfirmed == true }
        return try XCTUnwrap(app.store)
    }

    /// 在当前会话发一轮消息并等待 run 结束（`store.isStreaming == false` 且 activeRunCount == 0）。
    private func sendTurn(_ store: CopilotStore, text: String) async throws -> Task<Void, Never> {
        let before = store.runtime.turn?.id
        store.setDraftText(text, for: store.draftOwner)
        let task = try XCTUnwrap(store.submit(store.intent()))
        try await waitFor { store.runtime.turn?.id != before && !store.isStreaming && store.activeRunCount == 0 }
        return task
    }

    override func setUp() async throws {
        NoticesTransport.state.setFailNext(false)
    }

    // MARK: - NOW-2：回答完成通知

    func testAnswerCompletedPostsFixedGenericNoticeOnceAndHidesSensitiveText() async throws {
        let sink = RecordingNotificationSink()
        let app = makeModel(sink: sink)
        let store = try await loginReady(app)
        let accountID = try XCTUnwrap(app.monitorAccountID)

        // 在 AppModel 之外再套一层记录，扣住真实 runId 以验证重复回调去重。
        var captured: [RunFinishNotice] = []
        let wired = store.onRunFinished
        store.onRunFinished = { notice in
            captured.append(notice)
            wired?(notice)
        }

        let task = try await sendTurn(store, text: "示例提问：请核对演示合同")
        await task.value
        try await waitFor { !sink.posts.isEmpty }

        XCTAssertEqual(captured.count, 1, "成功终态只回调一次 onRunFinished")
        XCTAssertEqual(captured.first?.outcome, .completed)
        XCTAssertEqual(captured.first?.sessionId, "live-1")

        let post = try XCTUnwrap(sink.posts.first)
        XCTAssertEqual(post.title, "回答已完成")
        XCTAssertEqual(post.body, "法穿已回答，打开查看。")
        XCTAssertEqual(post.userInfo["sessionId"], "live-1")
        XCTAssertEqual(post.userInfo["accountID"], accountID)
        XCTAssertEqual(post.userInfo["kind"], "answer_completed")
        XCTAssertEqual(post.userInfo["noticeID"], captured.first.map {
            AppNoticeCopy.answerDedupeKey(accountID: accountID, sessionId: "live-1", runId: $0.runId)
        })
        // 不泄密：文案与 userInfo 都不含提问/回答/会话标题/模型/后端名。
        let joined = [post.title, post.body].joined(separator: "|") + "|" + post.userInfo.values.joined(separator: "|")
        for secret in ["示例提问", "演示合同", "示例回答正文", "示例会话标题", "example-model", "示例后端"] {
            XCTAssertFalse(joined.contains(secret), "回答完成通知不得泄露：\(secret)")
        }

        // 同 run 的业务回调（onRunFinished 重复触发）→ AppModel 侧去重，不再发第二条。
        if let notice = captured.first { store.onRunFinished?(notice) }
        try await Task.sleep(for: .milliseconds(40))
        XCTAssertEqual(sink.posts.count, 1, "同一 run 重复回调不得重复通知")
        await app.logout()
    }

    func testAnswerFailedOutcomePostsFailureCopyThroughRealWiring() async throws {
        let sink = RecordingNotificationSink()
        let app = makeModel(sink: sink)
        let store = try await loginReady(app)
        NoticesTransport.state.setFailNext(true)

        let task = try await sendTurn(store, text: "示例失败提问")
        await task.value
        try await waitFor { !sink.posts.isEmpty }
        let post = try XCTUnwrap(sink.posts.first)
        XCTAssertEqual(post.title, "回答生成失败")
        XCTAssertEqual(post.body, "本轮回答未完成，打开法穿查看。")
        XCTAssertEqual(post.userInfo["kind"], "answer_failed")
        XCTAssertFalse(post.body.contains("示例失败原因"))
        XCTAssertFalse(post.body.contains("示例半截正文"))
        XCTAssertEqual(sink.posts.count, 1)
        await app.logout()
    }

    func testForegroundViewingSameSessionSkipsAnswerCompletedNotice() async throws {
        let sink = RecordingNotificationSink()
        let app = makeModel(sink: sink)
        let store = try await loginReady(app)

        // 第一轮无 presence（可视为后台/不可见）：应发通知。
        let first = try await sendTurn(store, text: "第一轮")
        await first.value
        try await waitFor { sink.posts.count == 1 }

        // 登记 presence：应用在前台、Bot 可见、窗口可见，且当前正在看 live-1。
        let token = UUID()
        app.updatePresence(token: token, windowVisible: true, appActive: true, botVisible: true)
        XCTAssertEqual(store.currentSessionId, "live-1")
        XCTAssertTrue(app.isViewingSessionInForeground("live-1", in: store))

        // 第二轮在「前台正在看该会话」时完成：跳过回答完成通知。
        let second = try await sendTurn(store, text: "第二轮")
        await second.value
        try await Task.sleep(for: .milliseconds(60))
        XCTAssertEqual(sink.posts.count, 1, "前台正在看该会话时回答完成不打扰")

        // 但完成的是「另一个会话」时仍应提醒（跳过只针对正在看的会话）。
        let otherNotice = RunFinishNotice(sessionId: "other-session", runId: UUID(), outcome: .completed)
        app.notifyRunFinished(otherNotice, from: store, accountID: try XCTUnwrap(app.monitorAccountID), epoch: app.loginEpoch)
        XCTAssertEqual(sink.posts.count, 2, "非当前查看会话的回答完成仍提醒")
        XCTAssertEqual(sink.posts.last?.userInfo["sessionId"], "other-session")

        app.removePresence(token: token)
        // 切到 Web 标签（botVisible = false）→ 不算正在看，恢复提醒。
        app.updatePresence(token: token, windowVisible: true, appActive: true, botVisible: false)
        XCTAssertFalse(app.isViewingSessionInForeground("live-1", in: store))
        let third = try await sendTurn(store, text: "第三轮")
        await third.value
        try await waitFor { sink.posts.count == 3 }
        app.removePresence(token: token)
        await app.logout()
    }

    // MARK: - NOW-2：审批到达 / 提问到达

    func testPendingApprovalAndQuestionArrivePostFixedCopyOnceAndDeduplicate() async throws {
        let sink = RecordingNotificationSink()
        let app = makeModel(sink: sink)
        let store = try await loginReady(app)
        let accountID = try XCTUnwrap(app.monitorAccountID)

        let approval = PendingApproval(
            approvalId: "ap-1",
            sessionId: "live-1",
            toolName: "write_file",
            toolArgs: ["path": .string("示例合同.docx"), "content": .string("示例写入内容")],
            message: "请求写入示例合同.docx"
        )
        let approvalEvent = PendingEvent(sessionId: "live-1", approval: approval)
        store.onPendingEvent?(approvalEvent)
        XCTAssertEqual(sink.posts.count, 1)
        let apPost = try XCTUnwrap(sink.posts.first)
        XCTAssertEqual(apPost.title, "需要审批")
        XCTAssertEqual(apPost.body, "有一项操作等待你确认，打开法穿查看。")
        XCTAssertEqual(apPost.userInfo["sessionId"], "live-1")
        XCTAssertEqual(apPost.userInfo["accountID"], accountID)
        XCTAssertEqual(apPost.userInfo["kind"], "approval")
        XCTAssertEqual(apPost.userInfo["itemID"], "ap-1")
        XCTAssertEqual(apPost.userInfo["noticeID"], AppNoticeCopy.pendingDedupeKey(accountID: accountID, kind: .approval, sessionId: "live-1", itemID: "ap-1"))
        let apJoined = [apPost.title, apPost.body].joined(separator: "|") + "|" + apPost.userInfo.values.joined(separator: "|")
        for secret in ["write_file", "示例合同", "示例写入内容", "请求写入"] {
            XCTAssertFalse(apJoined.contains(secret), "审批通知不得泄露：\(secret)")
        }

        // SSE 重放同一 approvalId：不重复提醒。
        store.onPendingEvent?(approvalEvent)
        store.onPendingEvent?(PendingEvent(sessionId: "live-1", approval: PendingApproval(
            approvalId: "ap-1", sessionId: "live-1", toolName: "write_file", toolArgs: [:], message: ""
        )))
        XCTAssertEqual(sink.posts.count, 1, "同一审批重复事件只提醒一次")

        // 新的 approvalId：再提醒一次。
        store.onPendingEvent?(PendingEvent(sessionId: "live-1", approval: PendingApproval(
            approvalId: "ap-2", sessionId: "live-1", toolName: "delete_file", toolArgs: [:], message: ""
        )))
        XCTAssertEqual(sink.posts.count, 2)

        // 提问到达：固定文案，不写提问正文/选项。
        let question = PendingQuestion(
            questionId: "q-1",
            sessionId: "live-1",
            questions: [QuestionSpec(id: "q-opt", question: "请选择示例合同范本？", options: [QuestionOption(label: "范本甲")])]
        )
        let questionEvent = PendingEvent(sessionId: "live-1", question: question)
        store.onPendingEvent?(questionEvent)
        XCTAssertEqual(sink.posts.count, 3)
        let qPost = try XCTUnwrap(sink.posts.last)
        XCTAssertEqual(qPost.title, "需要回答提问")
        XCTAssertEqual(qPost.body, "有一个提问等待你回答，打开法穿查看。")
        XCTAssertEqual(qPost.userInfo["kind"], "question")
        XCTAssertEqual(qPost.userInfo["itemID"], "q-1")
        XCTAssertEqual(qPost.userInfo["sessionId"], "live-1")
        let qJoined = [qPost.title, qPost.body].joined(separator: "|") + "|" + qPost.userInfo.values.joined(separator: "|")
        for secret in ["请选择示例合同范本", "范本甲", "q-opt"] {
            XCTAssertFalse(qJoined.contains(secret), "提问通知不得泄露：\(secret)")
        }
        // SSE 重放同一 questionId：不重复提醒。
        store.onPendingEvent?(questionEvent)
        XCTAssertEqual(sink.posts.count, 3)

        // 处理完成后清理去重键；同一 ID 若再次被服务端激活可重新提醒。
        store.onPendingHandled?(.approval, "ap-1", "live-1")
        store.onPendingEvent?(approvalEvent)
        XCTAssertEqual(sink.posts.count, 4, "处理完成后同 ID 再次到达可重新提醒")

        // 审批/提问为高优先级：即使前台正在看该会话也照常发系统通知（仅去重）。
        let token = UUID()
        app.updatePresence(token: token, windowVisible: true, appActive: true, botVisible: true)
        store.onPendingEvent?(PendingEvent(sessionId: "live-1", approval: PendingApproval(
            approvalId: "ap-3", sessionId: "live-1", toolName: "run", toolArgs: [:], message: ""
        )))
        XCTAssertEqual(sink.posts.count, 5, "审批/提问到达不做前台跳过")
        app.removePresence(token: token)
        await app.logout()
    }

    // MARK: - NOW-2：闸控 + 退登撤回

    func testNotificationsDisabledOrLoggedOutSuppressAllThreeKinds() async throws {
        let sink = RecordingNotificationSink()
        let app = makeModel(notificationsEnabled: false, sink: sink)
        let store = try await loginReady(app)
        let accountID = try XCTUnwrap(app.monitorAccountID)

        // 开关关闭：三类都不发。
        let task = try await sendTurn(store, text: "关闭通知时的一轮")
        await task.value
        store.onPendingEvent?(PendingEvent(sessionId: "live-1", approval: PendingApproval(
            approvalId: "ap-off", sessionId: "live-1", toolName: "t", toolArgs: [:], message: ""
        )))
        store.onPendingEvent?(PendingEvent(sessionId: "live-1", question: PendingQuestion(
            questionId: "q-off", sessionId: "live-1", questions: [QuestionSpec(id: "o", question: "示例提问")]
        )))
        try await Task.sleep(for: .milliseconds(40))
        XCTAssertTrue(sink.posts.isEmpty, "notificationsEnabled 关闭时三类通知都不发")

        // 打开开关后：回答完成（新一轮）与审批/提问均发。
        app.settings.notificationsEnabled = true
        let second = try await sendTurn(store, text: "打开通知后的一轮")
        await second.value
        try await waitFor { sink.posts.count == 1 }
        store.onPendingEvent?(PendingEvent(sessionId: "live-1", approval: PendingApproval(
            approvalId: "ap-on", sessionId: "live-1", toolName: "t", toolArgs: [:], message: ""
        )))
        store.onPendingEvent?(PendingEvent(sessionId: "live-1", question: PendingQuestion(
            questionId: "q-on", sessionId: "live-1", questions: [QuestionSpec(id: "o", question: "示例提问")]
        )))
        XCTAssertEqual(sink.posts.count, 3)

        // 退登后（user == nil）：即便绕过拆线直接调用也不再发。
        await app.logout()
        XCTAssertEqual(sink.posts.count, 3)
        app.settings.notificationsEnabled = true
        app.notifyPendingArrived(
            PendingEvent(sessionId: "live-1", approval: PendingApproval(
                approvalId: "ap-after-logout", sessionId: "live-1", toolName: "t", toolArgs: [:], message: ""
            )),
            accountID: accountID,
            epoch: app.loginEpoch
        )
        app.notifyRunFinished(
            RunFinishNotice(sessionId: "live-1", runId: UUID(), outcome: .completed),
            from: store,
            accountID: accountID,
            epoch: app.loginEpoch
        )
        XCTAssertEqual(sink.posts.count, 3, "未登录（user == nil）不发通知")
    }

    func testLogoutWithdrawsAllPostedIdentifiersAndClearsDedupe() async throws {
        let sink = RecordingNotificationSink()
        let app = makeModel(sink: sink)
        let store = try await loginReady(app)

        store.onPendingEvent?(PendingEvent(sessionId: "live-1", approval: PendingApproval(
            approvalId: "ap-w1", sessionId: "live-1", toolName: "t", toolArgs: [:], message: ""
        )))
        store.onPendingEvent?(PendingEvent(sessionId: "live-1", question: PendingQuestion(
            questionId: "q-w1", sessionId: "live-1", questions: [QuestionSpec(id: "o", question: "示例提问")]
        )))
        let task = try await sendTurn(store, text: "通知撤回测试")
        await task.value
        try await waitFor { sink.posts.count == 3 }

        let identifiers = sink.posts.map(\.identifier)
        XCTAssertEqual(Set(identifiers).count, 3, "每条通知 identifier 唯一")
        XCTAssertEqual(Set(app.notificationIDs), Set(identifiers), "三类通知 identifier 都进入 notificationIDs 统一撤回表")
        XCTAssertTrue(sink.withdrawn.isEmpty)

        await app.logout()
        XCTAssertEqual(Set(sink.withdrawn), Set(identifiers), "detachAccount 统一 withdraw 三类通知")
        XCTAssertTrue(app.notificationIDs.isEmpty)
        XCTAssertEqual(app.noticeDedup.count, 0, "退登清空通知去重键")
    }

    // MARK: - NOW-3：运行中防睡眠

    func testSleepAssertionHoldsOnceAcrossActiveRunsAndReleasesOnFinishAndLogout() async throws {
        let sink = RecordingNotificationSink()
        let sleep = FakeSleepActivity()
        let app = makeModel(sink: sink, sleep: sleep)
        let store = try await loginReady(app)
        let accountID = try XCTUnwrap(app.monitorAccountID)
        let epoch = app.loginEpoch
        XCTAssertEqual(sleep.begins, 0)
        XCTAssertEqual(sleep.ends, 0)
        XCTAssertFalse(app.powerAssertion.isHolding)

        // 单个活跃 run：begin 一次。
        app.updateActiveRuns(store: store, count: 1, accountID: accountID, epoch: epoch)
        XCTAssertTrue(app.powerAssertion.isHolding)
        XCTAssertEqual(sleep.begins, 1)
        XCTAssertEqual(sleep.ends, 0)
        // 计数变化（1 → 2 → 1）：不重复 begin。
        app.updateActiveRuns(store: store, count: 2, accountID: accountID, epoch: epoch)
        app.updateActiveRuns(store: store, count: 1, accountID: accountID, epoch: epoch)
        XCTAssertEqual(sleep.begins, 1)
        XCTAssertEqual(sleep.ends, 0)
        // 第二窗口（辅助 store）也在跑：仍是同一个断言。
        let secondary = try XCTUnwrap(app.makeSecondaryWindowStore())
        app.updateActiveRuns(store: secondary, count: 1, accountID: accountID, epoch: epoch)
        XCTAssertEqual(sleep.begins, 1, "多个窗口/多个 run 只持有一个断言")
        // 主 store 归零但辅助 store 仍在跑：不断言提前释放。
        app.updateActiveRuns(store: store, count: 0, accountID: accountID, epoch: epoch)
        XCTAssertTrue(app.powerAssertion.isHolding)
        XCTAssertEqual(sleep.ends, 0)
        // 全部归零：end 一次。
        app.updateActiveRuns(store: secondary, count: 0, accountID: accountID, epoch: epoch)
        XCTAssertFalse(app.powerAssertion.isHolding)
        XCTAssertEqual(sleep.begins, 1)
        XCTAssertEqual(sleep.ends, 1)
        // 重复零：幂等。
        app.updateActiveRuns(store: store, count: 0, accountID: accountID, epoch: epoch)
        XCTAssertEqual(sleep.ends, 1)

        // 退登（detachAccount）兜底释放：持有中断言时立刻 end。
        app.updateActiveRuns(store: store, count: 2, accountID: accountID, epoch: epoch)
        XCTAssertTrue(app.powerAssertion.isHolding)
        XCTAssertEqual(sleep.begins, 2)
        await app.logout()
        XCTAssertFalse(app.powerAssertion.isHolding)
        XCTAssertEqual(sleep.ends, 2, "退登/账号交接立即释放防睡眠断言")
        XCTAssertTrue(app.activeRunsByStore.isEmpty)
    }

    func testRealStreamingTurnDrivesPowerAssertionBeginAndEndThroughStoreHooks() async throws {
        let sink = RecordingNotificationSink()
        let sleep = FakeSleepActivity()
        let app = makeModel(sink: sink, sleep: sleep)
        let store = try await loginReady(app)

        // 真实 SSE 流：store 在 begin/end 活跃计数时会经 onActiveRunCountChanged 驱动断言。
        let task = try await sendTurn(store, text: "真实流式一轮")
        await task.value
        try await waitFor { !app.powerAssertion.isHolding && sleep.ends == sleep.begins }
        XCTAssertEqual(sleep.begins, 1, "一轮真实流式恰好 begin 一次")
        XCTAssertEqual(sleep.ends, 1, "流式结束归零后恰好 end 一次")
        XCTAssertFalse(app.powerAssertion.isHolding)

        // 真实停止路径同样归零释放。
        await app.logout()
    }
}

/// 不落盘的草稿存储（测试隔离，不触碰 Keychain / 应用支持目录）。
private final class EmptyNoticesDraftStorage: DraftStorage {
    func read(for account: AccountNamespace) throws -> Data? { nil }
    func write(_ data: Data, for account: AccountNamespace) throws {}
}
