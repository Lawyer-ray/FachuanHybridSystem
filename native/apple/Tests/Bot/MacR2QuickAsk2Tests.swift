import CryptoKit
import Foundation
import XCTest
import FachuanKit

/// Quick Entry 2.0：速问面板听写 / 最近 5 个会话 / 随速问附件带入草稿的逻辑与源码守卫。
/// 不启动真实 NSPanel / 不走 TCC：纯逻辑 + AppModel 集成（隔离 URLProtocol）+ 源码守卫。
@MainActor
final class MacR2QuickAsk2Tests: XCTestCase {
    private actor QuickAsk2FixtureAuth: AppAuthentication {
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

    /// 只回读列表/历史/归属的只读传输：任何写请求直接失败（本测试不应发写请求）。
    private final class QuickAsk2FixtureTransport: URLProtocol, @unchecked Sendable {
        override class func canInit(with request: URLRequest) -> Bool { true }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
        override func stopLoading() {}

        override func startLoading() {
            guard let url = request.url, url.host == "quickask2.test", request.httpMethod == "GET" else {
                client?.urlProtocol(self, didFailWithError: URLError(.badURL))
                return
            }
            let body: String
            switch url.path {
            case "/api/v1/agent/sessions":
                // 虚构测试数据：排序、归档、空标题与重复 ID 覆盖。
                body = #"""
                [{"session_id":"s-old","title":"旧会话","origin":"chat","agent_kind":"pi","status":"active","llm_model":"","created_at":"2026-12-01T08:00:00Z","updated_at":"2026-12-01T08:00:00Z"},
                 {"session_id":"s-1","title":"示例会话一","origin":"chat","agent_kind":"pi","status":"active","llm_model":"","created_at":"2026-12-24T08:00:00Z","updated_at":"2026-12-24T08:00:00Z"},
                 {"session_id":"s-2","title":"示例会话二","origin":"chat","agent_kind":"pi","status":"active","llm_model":"","created_at":"2026-12-25T08:00:00Z","updated_at":"2026-12-25T08:00:00Z"},
                 {"session_id":"s-archived","title":"已归档会话","origin":"chat","agent_kind":"pi","status":"archived","llm_model":"","created_at":"2026-12-26T08:00:00Z","updated_at":"2026-12-26T08:00:00Z"},
                 {"session_id":"s-empty","title":"   ","origin":"chat","agent_kind":"pi","status":"active","llm_model":"","created_at":"2026-12-26T09:00:00Z","updated_at":"2026-12-26T09:00:00Z"},
                 {"session_id":"s-3","title":"示例会话三","origin":"chat","agent_kind":"pi","status":"active","llm_model":"","created_at":"2026-12-26T10:00:00Z","updated_at":"2026-12-26T10:00:00Z"}]
                """#
            case "/api/v1/contracts/contracts": body = #"{"items":[]}"#
            case "/api/v1/cases/cases": body = "[]"
            case _ where url.path.hasSuffix("/stats"):
                body = #"{"input_tokens":0,"output_tokens":0,"cache_read_tokens":0,"cache_write_tokens":0}"#
            default: body = "[]"
            }
            let response = HTTPURLResponse(
                url: url,
                statusCode: 200,
                httpVersion: nil,
                headerFields: ["Content-Type": "application/json"]
            )!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Data(body.utf8))
            client?.urlProtocolDidFinishLoading(self)
        }
    }

    private final class QuickAsk2EmptyDraftStorage: DraftStorage {
        func read(for account: AccountNamespace) throws -> Data? { nil }
        func write(_ data: Data, for account: AccountNamespace) throws {}
    }

    private func makeModel(defaults: UserDefaults) -> AppModel {
        defaults.set(false, forKey: "fachuan.notificationsEnabled")
        let settings = SettingsStore(defaults: defaults, environment: [
            "FACHUAN_API_BASE_URL": "https://quickask2.test/api/v1",
            "FACHUAN_WEB_URL": "https://quickask2.test",
        ])
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [QuickAsk2FixtureTransport.self]
        let key = SymmetricKey(size: .bits256)
        let cacheDirectory = URL.temporaryDirectory
            .appending(path: "macr2-quickask2-\(UUID().uuidString)", directoryHint: .isDirectory)
        return AppModel(
            settings: settings,
            session: URLSession(configuration: config),
            auth: QuickAsk2FixtureAuth(),
            draftStorage: { QuickAsk2EmptyDraftStorage() },
            cacheStore: EncryptedSQLiteCacheStore(
                directory: cacheDirectory,
                keyProvider: { _, _ in key }
            )
        )
    }

    private func waitFor(timeout: Duration = .seconds(5), _ condition: @MainActor () async -> Bool) async throws {
        let end = ContinuousClock.now + timeout
        while !(await condition()) {
            if ContinuousClock.now >= end { throw URLError(.timedOut) }
            try await Task.sleep(for: .milliseconds(5))
        }
    }

    private func session(
        _ id: String,
        title: String,
        status: String = "active",
        updatedAt: String = "2026-12-24T08:00:00Z"
    ) -> AgentSession {
        AgentSession(
            sessionId: id,
            title: title,
            status: status,
            origin: "chat",
            createdAt: updatedAt,
            updatedAt: updatedAt
        )
    }

    private func attachment(_ name: String, id: String = UUID().uuidString) -> OutgoingAttachment {
        OutgoingAttachment(id: id, filename: name, mime: "application/pdf", data: Data("demo".utf8))
    }

    // MARK: - 1. QuickAskRecentSessions.pick（纯逻辑）

    func testRecentSessionsPickSortsDescLimitsFiveAndSkipsArchivedOrEmptyIDs() {
        let rows = [
            session("a", title: "示例 A", updatedAt: "2026-12-24T08:00:00Z"),
            session("b", title: "示例 B", updatedAt: "2026-12-26T08:00:00Z"),
            session("c", title: "示例 C", updatedAt: "2026-12-25T08:00:00Z"),
            session("d", title: "示例 D", updatedAt: "2026-12-23T08:00:00Z"),
            session("e", title: "示例 E", updatedAt: "2026-12-22T08:00:00Z"),
            session("f", title: "示例 F", updatedAt: "2026-12-21T08:00:00Z"),
            session("g", title: "更旧", updatedAt: "2026-12-20T08:00:00Z"),
            session("  ", title: "空 ID", updatedAt: "2026-12-27T08:00:00Z"),
            session("local-archived", title: "本机归档", updatedAt: "2026-12-27T08:00:00Z"),
            session("server-archived", title: "服务端归档", status: "archived", updatedAt: "2026-12-27T08:00:00Z"),
        ]
        let picked = QuickAskRecentSessions.pick(rows, archivedIDs: ["local-archived"])

        XCTAssertEqual(picked.count, 5, "默认只取最近 5 个")
        XCTAssertEqual(picked.map(\.id), ["b", "c", "a", "d", "e"], "按 updatedAt 倒序，跳过归档与空 ID")
        XCTAssertEqual(picked.first?.title, "示例 B")

        let all = QuickAskRecentSessions.pick(rows, archivedIDs: ["local-archived"], limit: 20)
        XCTAssertEqual(all.map(\.id), ["b", "c", "a", "d", "e", "f", "g"], "非 5 上限时按同一排序齐全")
        XCTAssertTrue(QuickAskRecentSessions.pick(rows, limit: 0).isEmpty, "limit=0 返回空")
        XCTAssertTrue(QuickAskRecentSessions.pick([]).isEmpty)
    }

    func testRecentSessionsPickTrimsTitleFallsBackToNewSessionAndDedupesID() {
        let rows = [
            session("same", title: "第一次出现", updatedAt: "2026-12-26T08:00:00Z"),
            session("same", title: "重复出现", updatedAt: "2026-12-25T08:00:00Z"),
            session("blank", title: "   ", updatedAt: "2026-12-24T08:00:00Z"),
            session("padded", title: "  带空白  ", updatedAt: "2026-12-23T08:00:00Z"),
        ]
        let picked = QuickAskRecentSessions.pick(rows)
        XCTAssertEqual(picked.map(\.id), ["same", "blank", "padded"], "同 ID 去重保留首次出现")
        XCTAssertEqual(picked[0].title, "第一次出现")
        XCTAssertEqual(picked[1].title, "新会话", "空白标题回退「新会话」（对齐侧栏 displayTitle）")
        XCTAssertEqual(picked[2].title, "带空白", "标题首尾空白被裁掉")
    }

    // MARK: - 2. 听写 / 草稿 / 附件纯逻辑

    func testDictationCanToggleRespectsPrivacyAndLogin() {
        XCTAssertTrue(QuickAskDictation.canToggle(isPrivacyBlocked: false, isLoggedIn: true, isRecording: false))
        XCTAssertFalse(QuickAskDictation.canToggle(isPrivacyBlocked: true, isLoggedIn: true, isRecording: false), "隐私锁不可开始录音")
        XCTAssertFalse(QuickAskDictation.canToggle(isPrivacyBlocked: false, isLoggedIn: false, isRecording: false), "未登录不可开始录音")
        XCTAssertTrue(QuickAskDictation.canToggle(isPrivacyBlocked: true, isLoggedIn: false, isRecording: true), "录音中始终允许停止")
        XCTAssertEqual(QuickAskDictation.accessibilityLabel(isRecording: false), "语音听写")
        XCTAssertEqual(QuickAskDictation.accessibilityLabel(isRecording: true), "停止语音听写")
        XCTAssertEqual(QuickAskDictation.helpText(isRecording: false), "语音听写输入")
        XCTAssertEqual(QuickAskDictation.helpText(isRecording: true), "点击停止语音听写")
    }

    func testDraftPolicyHasContentAndAutoSendRules() {
        let file = attachment("示例合同.pdf")
        XCTAssertFalse(QuickAskDraftPolicy.hasContent(text: "  \n", attachments: []))
        XCTAssertTrue(QuickAskDraftPolicy.hasContent(text: "请核查第 8 条", attachments: []))
        XCTAssertTrue(QuickAskDraftPolicy.hasContent(text: "", attachments: [file]), "只有附件也可带入草稿")

        func canSend(
            text: String = "请核查第 8 条",
            attachments: [OutgoingAttachment] = [],
            scope: Bool = true,
            streaming: Bool = false,
            submitting: Bool = false,
            creating: Bool = false,
            blocks: Bool = false
        ) -> Bool {
            QuickAskDraftPolicy.canAutoSend(
                text: text,
                attachments: attachments,
                isScopeConfirmed: scope,
                isStreaming: streaming,
                isSubmitting: submitting,
                isCreatingSession: creating,
                runStatusBlocksSend: blocks
            )
        }

        XCTAssertTrue(canSend())
        XCTAssertTrue(canSend(attachments: [file]), "正文 + 附件可直发")
        XCTAssertFalse(canSend(text: "   "), "空正文不可直发")
        XCTAssertFalse(canSend(text: "", attachments: [file]), "只有附件不可直发（OutgoingBuilder 要求正文非空）")
        XCTAssertFalse(canSend(scope: false), "归属未确认不可直发")
        XCTAssertFalse(canSend(streaming: true))
        XCTAssertFalse(canSend(submitting: true))
        XCTAssertFalse(canSend(creating: true))
        XCTAssertFalse(canSend(blocks: true), "运行态阻断发送时不可直发")
        let tooMany = (0...AttachmentIntake.maxCount).map { attachment("示例\($0).pdf", id: "f\($0)") }
        XCTAssertFalse(canSend(attachments: tooMany), "超过附件上限不可直发")
    }

    func testAttachmentDraftMergeDedupesAndRejectsOverflow() {
        let first = attachment("示例一.pdf", id: "id-1")
        let second = attachment("示例二.pdf", id: "id-2")
        let duplicate = attachment("示例一重复.pdf", id: "id-1")

        let merged = QuickAskAttachmentDraft.merge(existing: [first], incoming: [duplicate, second])
        XCTAssertEqual(merged.attachments.map(\.id), ["id-1", "id-2"], "同 ID 去重且保持原顺序")
        XCTAssertTrue(merged.rejected.isEmpty)

        let capped = QuickAskAttachmentDraft.merge(existing: [first, second], incoming: [attachment("示例三.pdf", id: "id-3")], maxCount: 2)
        XCTAssertEqual(capped.attachments.map(\.id), ["id-1", "id-2"], "超过上限不并入")
        XCTAssertEqual(capped.rejected, ["一次最多添加 2 个附件，多余文件已忽略。"], "超限必须说明原因而不是静默忽略")
    }

    // MARK: - 3. AppModel 集成（隔离传输，不启动 GUI）

    func testQuickAskRecentSessionsRequireLoginAndPrivacyShield() async throws {
        let defaults = UserDefaults(suiteName: "macr2-quickask2-\(UUID().uuidString)")!
        let app = makeModel(defaults: defaults)
        XCTAssertTrue(app.quickAskRecentSessions().isEmpty, "未登录不暴露最近会话")

        await app.login(username: "1", password: "")
        try await waitFor { app.user != nil && app.store?.sessions.isEmpty == false }
        let recent = app.quickAskRecentSessions()
        XCTAssertEqual(recent.map(\.id), ["s-3", "s-empty", "s-2", "s-1", "s-old"], "排除服务端归档后按时间倒序取前 5")
        XCTAssertEqual(recent[1].title, "新会话", "空白标题回退「新会话」")

        app.applyMacScreenLockState(true)
        XCTAssertTrue(app.quickAskRecentSessions().isEmpty, "系统锁屏遮罩时不暴露会话列表")
        app.applyMacScreenLockState(false)

        app.settings.lockOnInactive = true
        app.applyAppScenePhase(active: false)
        XCTAssertTrue(app.quickAskRecentSessions().isEmpty, "lockOnInactive 切后台遮罩时不暴露会话列表")
        app.applyAppScenePhase(active: true)
        app.settings.lockOnInactive = false
        XCTAssertEqual(app.quickAskRecentSessions().map(\.id).first, "s-3")

        await app.logout()
        XCTAssertTrue(app.quickAskRecentSessions().isEmpty, "退登后不暴露最近会话")
    }

    func testOpenQuickAskRecentSessionNavigatesOnlyToVerifiedSession() async throws {
        let defaults = UserDefaults(suiteName: "macr2-quickask2-\(UUID().uuidString)")!
        let app = makeModel(defaults: defaults)
        await app.login(username: "1", password: "")
        try await waitFor { app.user != nil && app.store?.sessions.isEmpty == false }

        // 伪造 ID：不在列表里，刷新后仍不存在 → 不切换
        await app.openQuickAskRecentSession("forged-session")
        XCTAssertNotEqual(app.store?.currentSessionId, "forged-session")
        XCTAssertTrue(app.quickAskRecentSessions().contains { $0.id == "s-3" })

        await app.logout()
    }

    func testOpenQuickAskRecentSessionSwitchesExistingSessionAndRequestsBotTab() async throws {
        // 在隔离传输下先切到一条会话再切回另一条，验证导航意图与不误发内容。
        let defaults = UserDefaults(suiteName: "macr2-quickask2-\(UUID().uuidString)")!
        let app = makeModel(defaults: defaults)
        await app.login(username: "1", password: "")
        try await waitFor { app.user != nil && app.store?.sessions.isEmpty == false }
        _ = try? await app.store?.selectSession("s-1")
        app.requestedTab = nil

        await app.openQuickAskRecentSession("s-2")
        XCTAssertEqual(app.store?.currentSessionId, "s-2")
        XCTAssertEqual(app.requestedTab?.isBot, true, "打开最近会话必须切回 Bot 标签")

        await app.logout()
    }

    func testIngestEcosystemDraftCarriesAttachmentsAndTextWithoutAutoSending() async throws {
        let defaults = UserDefaults(suiteName: "macr2-quickask2-\(UUID().uuidString)")!
        let app = makeModel(defaults: defaults)
        await app.login(username: "1", password: "")
        try await waitFor { app.user != nil && app.store != nil }
        let store = try XCTUnwrap(app.store)
        let file = attachment("示例合同.pdf")

        app.ingestEcosystemDraft(text: "  请核查第 8 条  ", attachments: [file], autoSend: false)
        XCTAssertTrue(store.draft.text.contains("请核查第 8 条"))
        XCTAssertEqual(store.draft.attachments.map(\.filename), ["示例合同.pdf"], "附件进入当前草稿")
        XCTAssertEqual(app.requestedTab?.isBot, true)
        XCTAssertFalse(store.isStreaming)

        // 纯附件 + autoSend=true：不得提交（正文为空 OutgoingBuilder 会拒绝，所以不触发发送）
        let attachmentOnly = store.draft.attachments.count
        app.ingestEcosystemDraft(text: "   ", attachments: [attachment("示例补充.pdf")], autoSend: true)
        XCTAssertEqual(store.draft.attachments.count, attachmentOnly + 1, "附件继续并入草稿")
        XCTAssertFalse(store.isStreaming, "无正文不触发自动发送")
        XCTAssertTrue(store.messages.isEmpty, "不得产生任何本地消息气泡")

        // 超过 maxCount 的附件在模型入口截断，不写入草稿
        let before = store.draft.attachments.count
        let many = (0..<(AttachmentIntake.maxCount + 3)).map { attachment("示例批量\($0).pdf") }
        app.ingestEcosystemDraft(text: "批量", attachments: many, autoSend: false)
        XCTAssertLessThanOrEqual(store.draft.attachments.count - before, AttachmentIntake.maxCount)

        await app.logout()
    }

    // MARK: - 4. 源码守卫（面板听写 / 最近会话 / 附件接线 + 隐私锁）

    private var appleRoot: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent() // Bot
            .deletingLastPathComponent() // Tests
            .deletingLastPathComponent() // apple
    }

    private func source(_ relativePath: String) throws -> String {
        try String(contentsOf: appleRoot.appendingPathComponent(relativePath), encoding: .utf8)
    }

    func testQuickAskPanelWiresDictationRecentSessionsAndAttachments() throws {
        let panel = try source("Apps/macOS/QuickAskPanelController.swift")
        XCTAssertTrue(panel.contains("let dictation = SpeechDictationController()"), "速问复用现有听写控制器")
        XCTAssertTrue(panel.contains("toggleDictation("), "听写入口统一走 controller")
        XCTAssertTrue(panel.contains("dictation.isRecording"), "按钮需反映录音态")
        XCTAssertTrue(panel.contains("QuickAskDictation.canToggle("), "听写按钮可用态走纯函数")
        XCTAssertTrue(panel.contains("QuickAskDictation.accessibilityLabel("), "听写按钮有 accessibility label")
        XCTAssertTrue(panel.contains("dictation.stop()"), "收起/消失/隐私遮罩时必须停录音")
        XCTAssertTrue(panel.contains(".onDisappear { dictation.stop() }"))
        XCTAssertTrue(panel.contains(".onExitCommand"), "Esc 仍收起面板并停录音")
        XCTAssertTrue(panel.contains("dictation.errorMessage"), "权限/设备报错显示短提示")

        XCTAssertTrue(panel.contains("private var recentSessions: [QuickAskRecentSession]"), "最近会话为派生值")
        XCTAssertTrue(panel.contains("model.quickAskRecentSessions()"), "最近会话来自 AppModel")
        XCTAssertTrue(panel.contains("recentSessionRow("), "最近会话逐行渲染")
        XCTAssertTrue(panel.contains("openRecentSession(session.id)"), "点击行打开对应会话")
        XCTAssertTrue(panel.contains("打开最近会话："), "最近会话行有 accessibility label")
        XCTAssertFalse(panel.contains("model.ingestEcosystemPrompt"), "点击最近会话不得把速问文本发送/带入旧会话")

        XCTAssertTrue(panel.contains(".onDrop(of: [UTType.fileURL, UTType.image]"), "支持拖入文件/图片")
        XCTAssertTrue(panel.contains("AttachmentIntake.load(from: fileURLs)"), "拖入/粘贴文件走统一附件准入")
        XCTAssertTrue(panel.contains("QuickAskAttachmentDraft.merge("), "附件合并走纯函数（去重/上限）")
        XCTAssertTrue(panel.contains("model.ingestEcosystemDraft("), "带入草稿/直接发送统一走带货附件入口")
        XCTAssertTrue(panel.contains("DraftAttachment.maxBytes"), "粘贴图片同样受 20MB 上限约束")
    }

    func testQuickAskPanelKeepsPrivacyGuardsOnNewSurfaces() throws {
        let panel = try source("Apps/macOS/QuickAskPanelController.swift")
        // 隐私锁 / 未登录时不显示最近会话；不渲染输入/听写/附件区。
        XCTAssertTrue(panel.contains("guard !isPrivacyBlocked, model.user != nil else { return [] }"))
        XCTAssertTrue(panel.contains("guard !isPrivacyBlocked, model.user != nil else { return }"))
        XCTAssertTrue(panel.contains("guard !isPrivacyBlocked, model.user != nil, !providers.isEmpty else { return false }"))
        XCTAssertTrue(panel.contains("guard blocked else { return }"), "遮罩生效即停听写并清空输入/附件")
        // 听写权限弹窗在途时不因非活跃面板失焦而收起；迟到启动在面板隐藏时立刻停止。
        XCTAssertTrue(panel.contains("guard !QuickAskPanelController.shared.isDictationStarting else { return }"))
        XCTAssertTrue(panel.contains("self.dictation.stop()"), "面板收起后迟到启动必须停掉")
    }

    func testEcosystemModelAddsQuickAskHelpers() throws {
        let ecosystem = try source("Apps/Shared/AppModel+Ecosystem.swift")
        XCTAssertTrue(ecosystem.contains("func quickAskRecentSessions("))
        XCTAssertTrue(ecosystem.contains("guard user != nil, !isPrivacyShielded, let store else { return [] }"))
        XCTAssertTrue(ecosystem.contains("SessionLocalStore(accountKey:"), "排除本机归档（与侧栏同源）")
        XCTAssertTrue(ecosystem.contains("func openQuickAskRecentSession("))
        XCTAssertTrue(ecosystem.contains("OpenEventBridge.shared.showMainWindow()"), "点击最近会话唤起主窗")
        XCTAssertTrue(ecosystem.contains("func ingestEcosystemDraft("))
        XCTAssertTrue(ecosystem.contains("store.addAttachments(bounded, for: store.draftOwner)"))
        // 既有输入/附件入口语义保持不变
        XCTAssertTrue(ecosystem.contains("func ingestEcosystemPrompt("))
        XCTAssertTrue(ecosystem.contains("func ingestEcosystemAttachments("))
    }
}
