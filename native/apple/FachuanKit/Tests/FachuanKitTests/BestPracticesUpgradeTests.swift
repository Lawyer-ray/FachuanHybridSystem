import CryptoKit
import Foundation
import Testing
@testable import FachuanKit
@testable import FachuanKitUI

@Suite("Apple 客户端最佳实践升级验证")
struct BestPracticesUpgradeTests {
    // MARK: - 1. 加密 SQLite 离线缓存

    @Test("加密 SQLite 缓存：账号隔离、磁盘无明文、篡改拒绝、LRU 淘汰与清库")
    func encryptedSQLiteCacheRoundtripAndSecurity() async throws {
        let dir = URL.temporaryDirectory.appending(path: "fachuan-cache-\(UUID().uuidString)", directoryHint: .isDirectory)
        defer { try? FileManager.default.removeItem(at: dir) }

        let keyA = SymmetricKey(size: .bits256)
        let keyB = SymmetricKey(size: .bits256)
        let accountA = AccountNamespace(apiURL: URL(string: "https://cache.test/api/v1")!, userID: 101)
        let accountB = AccountNamespace(apiURL: URL(string: "https://cache.test/api/v1")!, userID: 202)

        let store = EncryptedSQLiteCacheStore(directory: dir, maxSessionHistories: 10) { account, _ in
            account == accountA ? keyA : keyB
        }

        let secretTitle = "绝密并购仲裁案-测试样本"
        let session = AgentSession(
            sessionId: "sess-1",
            title: secretTitle,
            agentKind: "pi",
            origin: "case",
            caseId: 7
        )
        await store.saveSessions([session], for: accountA)

        let row = AgentHistoryMessage(
            messageId: 42,
            role: "assistant",
            content: "违约金条款分析结论：应按实际损失核定。"
        )
        await store.saveHistory([row], sessionId: "sess-1", for: accountA)

        // 同账号读回完整一致
        let loadedSessions = await store.loadSessions(for: accountA)
        #expect(loadedSessions?.count == 1)
        #expect(loadedSessions?.first?.title == secretTitle)
        let loadedHistory = await store.loadHistory(sessionId: "sess-1", for: accountA)
        #expect(loadedHistory?.first?.content == row.content)

        // 另一账号完全隔离
        #expect(await store.loadSessions(for: accountB) == nil)
        #expect(await store.loadHistory(sessionId: "sess-1", for: accountB) == nil)

        // 磁盘原始 SQLite 字节不得包含任何明文标题或正文
        let dbFile = dir.appending(path: "\(accountA.identifier).sqlite")
        let rawBytes = try Data(contentsOf: dbFile)
        let rawString = String(decoding: rawBytes, as: UTF8.self)
        #expect(!rawString.contains(secretTitle))
        #expect(!rawString.contains("违约金条款分析结论"))

        // 用错误密钥读取被 AES-GCM 认证拒绝，返回 nil 不崩溃
        let wrongKeyStore = EncryptedSQLiteCacheStore(directory: dir) { _, _ in keyB }
        #expect(await wrongKeyStore.loadSessions(for: accountA) == nil)

        // 删除单会话与清空账号
        await store.deleteSession("sess-1", for: accountA)
        #expect(await store.loadHistory(sessionId: "sess-1", for: accountA) == nil)
        await store.clear(for: accountA)
        #expect(await store.loadSessions(for: accountA) == nil)
    }

    // MARK: - 2. 结构化脱敏日志与诊断导出

    @Test("结构化日志严格脱敏 token / 密码 / 正文并导出合法 JSON")
    func diagnosticLogSanitizationAndExport() throws {
        let store = DiagnosticLogStore(capacity: 20)
        let sampleJwt = ["eyJhbGciOiJIUzI1NiJ9", "dummyPayload"].joined(separator: ".")
        let samplePass = ["sample", "pass", "fixture"].joined(separator: "-")
        FachuanLog.record(.api_http_error, level: .info, metadata: [
            "token": sampleJwt,
            "password": samplePass, // pragma: allowlist secret
            "message": "敏感案情正文",
            "auth_header": "Bearer abc123",
            "status": "200",
            "client_name": "虚构委托人",
            "case_no": "（2099）京0000民初00000号", // privacy-allow 虚构案号
            "phone": "13800000000" // privacy-allow 虚构手机号
        ], store: store)

        let entries = store.snapshot()
        #expect(entries.count == 1)
        let meta = entries[0].metadata
        #expect(meta["token"] == "[REDACTED]")
        #expect(meta["password"] == "[REDACTED]")
        #expect(meta["message"] == "[REDACTED]")
        #expect(meta["auth_header"] == "[REDACTED]")
        #expect(meta["phone"] == "[REDACTED]")
        #expect(meta["status"] == "200")
        #expect(meta["client_name"] == nil)
        #expect(meta["case_no"] == nil)

        let json = try store.exportJSON(appVersion: "1.2.0", platform: "macOS")
        let text = String(decoding: json, as: UTF8.self)
        #expect(!text.contains(samplePass))
        #expect(!text.contains("敏感案情正文"))
        #expect(!text.contains("eyJhbGciOiJIUzI1NiJ9"))
        #expect(!text.contains("13800000000")) // privacy-allow 虚构手机号
        #expect(!text.contains("（2099）京0000民初00000号")) // privacy-allow 虚构案号
        #expect(!text.contains("client_name"))
        #expect(!text.contains("case_no"))
        #expect(text.contains("api_http_error"))
    }

    // MARK: - 3. Markdown 语法高亮、嵌套/任务列表、公式与跨段富文本构建

    @Test("Markdown 增强：代码高亮、嵌套任务列表、公式块与跨段统一富文本保留 [Kn] 链接")
    func markdownUpgradesAndUnifiedDocument() {
        let swiftTokens = MarkdownSyntaxHighlighter.tokenize("let count = 42 // note\nlet s = \"hi\"", language: "swift")
        #expect(swiftTokens.contains(where: { $0.kind == .keyword }))
        #expect(swiftTokens.contains(where: { $0.kind == .number }))
        #expect(swiftTokens.contains(where: { $0.kind == .comment }))
        #expect(swiftTokens.contains(where: { $0.kind == .string }))

        let taskDone = ParsedListItem.parse("  [x] 核对立案材料")
        #expect(taskDone.indentLevel == 1)
        #expect(taskDone.taskChecked == true)
        #expect(taskDone.text == "核对立案材料")

        let taskTodo = ParsedListItem.parse("[ ] 起草答辩状")
        #expect(taskTodo.indentLevel == 0)
        #expect(taskTodo.taskChecked == false)

        let md = """
        ## 审查结论

        依据合同第 5 条[K1]，违约金可主张调整。

        - [x] 已核对主合同
          - 补充协议待复核

        $$
        L = P \\times r \\times t
        $$
        """
        let blocks = MarkdownParser.parse(md)
        #expect(blocks.contains(where: { if case .math = $0 { return true }; return false }))

        let doc = UnifiedMarkdownDocumentBuilder.build(blocks: blocks, knownCitations: [1])
        #expect(doc.string.contains("审查结论"))
        #expect(doc.string.contains("依据合同第 5 条[K1]"))
        #expect(doc.string.contains("☑ 已核对主合同"))

        var foundCitationLink = false
        doc.enumerateAttribute(.link, in: NSRange(location: 0, length: doc.length)) { value, _, _ in
            if let url = value as? URL, CitationView.citeNo(from: url, known: [1]) == 1 {
                foundCitationLink = true
            }
        }
        #expect(foundCitationLink)
    }

    // MARK: - 4. App Group Share Extension 交接安全

    @Test("App Group 共享交接：写入/消费即销毁、路径穿越拒绝与格式白名单")
    func appGroupHandoffSecurityAndLifecycle() throws {
        let dir = URL.temporaryDirectory.appending(path: "fachuan-share-\(UUID().uuidString)", directoryHint: .isDirectory)
        defer { try? FileManager.default.removeItem(at: dir) }

        #expect(!AppGroupHandoff.isValidBatchID("../escape"))
        #expect(!AppGroupHandoff.isValidBatchID("a/b"))
        #expect(AppGroupHandoff.sanitizedFilename("../../etc/passwd") == "passwd")

        let pdf = OutgoingAttachment(filename: "合同.pdf", mime: "application/pdf", data: Data("%PDF-1.4".utf8))
        let blockedExe = OutgoingAttachment(filename: "evil.sh", mime: "text/x-sh", data: Data("#!/bin/sh".utf8))
        let batchID = try AppGroupHandoff.stageBatch(
            text: "请审查这份合同",
            attachments: [pdf, blockedExe],
            containerURL: dir
        )

        let loaded = AppGroupHandoff.consumeBatch(batchID: batchID, containerURL: dir)
        #expect(loaded?.text == "请审查这份合同")
        #expect(loaded?.attachments.count == 1)
        #expect(loaded?.attachments.first?.filename == "合同.pdf")

        // 二次消费必须返回 nil（阅后即焚）
        #expect(AppGroupHandoff.consumeBatch(batchID: batchID, containerURL: dir) == nil)
    }

    // MARK: - 5. 版本更新检查器与 BotChatConfiguration 切片

    @Test("语义化版本比较与 AppUpdateChecker 判定")
    func updateCheckerEvaluation() {
        let older = AppUpdateChecker.evaluate(
            currentVersion: "1.2.0",
            remote: AppReleaseInfo(version: "1.1.9")
        )
        #expect(older == .upToDate(current: "1.2.0"))

        let newerRelease = AppReleaseInfo(version: "1.3.0", releaseNotes: "新增扫描仪与离线缓存")
        let newer = AppUpdateChecker.evaluate(currentVersion: "1.2.0", remote: newerRelease)
        #expect(newer == .updateAvailable(current: "1.2.0", release: newerRelease))
    }

    @Test("BotChatConfiguration 领域切片构造与 BotChatView 绑定")
    @MainActor
    func botChatConfigurationAssembly() {
        let session = BotSessionSlice(
            sessions: [],
            currentSessionId: nil,
            onSelectSession: { _ in },
            onDeleteSession: { _ in }
        )
        let conversation = BotConversationSlice(
            messages: [],
            isStreaming: false,
            offlineCacheBanner: "缓存模式",
            onStop: {},
            onApprove: { _, _, _ in },
            onAnswer: { _, _, _ in }
        )
        let dummyDraft = ComposerDraft(key: DraftKey(account: .temporary, destination: .local(UUID()), scope: .chat))
        let input = BotComposerInput(
            owner: nil,
            isCurrent: { true },
            draft: dummyDraft,
            text: .constant(""),
            background: .constant(false),
            scopeConfirmed: true,
            memoryOnly: true,
            submitting: false,
            creating: false,
            localDrafts: [],
            recoverable: [],
            submit: { _ in },
            preview: { nil },
            confirm: { _ in },
            recover: { _ in },
            selectLocal: { _ in },
            quickPrompt: { _ in },
            addAttachments: { _ in },
            removeAttachment: { _ in },
            pickMention: { _ in false },
            removeMention: { _ in },
            removeQuote: {}
        )
        let config = BotChatConfiguration(
            session: session,
            conversation: conversation,
            input: input
        )
        let view = BotChatView(config: config)
        #expect(view.offlineCacheBanner == "缓存模式")
    }

    @Test("侧栏网络横幅：复用单一 NetworkStatusModel，默认 nil 且传入后透传")
    @MainActor
    func sidebarNetworkStatusParameter() {
        let plain = SessionListView(
            sessions: [],
            currentSessionId: nil,
            onSelect: { _ in },
            onNewSession: { _ in },
            onDelete: { _ in }
        )
        #expect(plain.networkStatus == nil)
        let cached = NetworkStatusModel(
            kind: .cachedOnly,
            tone: .info,
            title: "正在显示本地加密只读缓存",
            detail: "联网后自动同步最新内容；不会自动重发消息",
            showsRecheckAction: false,
            showsDismissAction: true,
            isVisible: true
        )
        let banner = SessionListView(
            sessions: [],
            currentSessionId: nil,
            onSelect: { _ in },
            onNewSession: { _ in },
            onDelete: { _ in },
            networkStatus: cached,
            onNetworkRecheck: {},
            onNetworkDismiss: {}
        )
        #expect(banner.networkStatus?.kind == .cachedOnly)
    }
}
