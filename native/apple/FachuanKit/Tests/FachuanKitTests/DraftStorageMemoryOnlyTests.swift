import CryptoKit
import Security
import SwiftUI
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// MAC-R1-002 回归（FachuanKit 范围、离线可跑）：
/// 1. 根因实证：`LocalKeychainKeyStore` / `KeychainStore` 的旧 login → DP 迁移删除查询
///    必须显式带 `kSecUseDataProtectionKeychain = false`；缺省的 `SecItemDelete` 会**双区命中**
///    （macOS 实测会同时删掉 DP 区与旧 login 区），导致「密钥写进 DP 后立刻删旧项」把刚写的 DP 项
///    也删掉，旧草稿档案永久解不开 → `DraftBook.storage == nil, memoryOnly == true`。
/// 2. `BotComposerInput.memoryOnlyNotice` 的文案与显隐（README:75 承诺）。
/// 3. `EnvironmentValues.draftStorageMemoryOnly` 默认值与可注入性。
@MainActor
final class DraftStorageMemoryOnlyTests: XCTestCase {
    private func namespace(_ url: String = "https://h1.test/api/v1", user: Int? = 1) -> AccountNamespace {
        AccountNamespace(apiURL: URL(string: url)!, userID: user)
    }

    private func randomService() -> String {
        "top.xlaw.fachuan.tests.drafts.\(UUID().uuidString)"
    }

    // MARK: - 1. 迁移删除查询必须显式限定区域

    /// 根因钉死：`dataProtection: false` 的查询必须带 `kSecUseDataProtectionKeychain = false`。
    /// 修复前该键只在 `dataProtection == true` 时出现 → 缺省查询双区命中 DP + 旧区。
    func testScopedQueriesExplicitlyPinZoneOnMacOS() {
        #if os(macOS)
        for service in [LocalKeychainKeyStore.draftsService, LocalKeychainKeyStore.cacheService] {
            let dpTrue = LocalKeychainKeyStore.scopedQuery(service: service, account: "acct", dataProtection: true)
            let dpFalse = LocalKeychainKeyStore.scopedQuery(service: service, account: "acct", dataProtection: false)
            XCTAssertEqual(dpTrue[kSecUseDataProtectionKeychain as String] as? Bool, true, "DP 区查询必须显式 true")
            XCTAssertEqual(dpFalse[kSecUseDataProtectionKeychain as String] as? Bool, false, "旧 login 区查询必须显式 false")
            XCTAssertEqual(dpFalse[kSecAttrService as String] as? String, service)
            XCTAssertEqual(dpFalse[kSecAttrAccount as String] as? String, "acct")
            XCTAssertEqual(dpFalse[kSecAttrSynchronizable as String] as? Bool, false)
        }
        // KeychainStore（token）同口径：迁移删旧项也只删旧区。
        let store = KeychainStore(service: "top.xlaw.fachuan.tests.tok", account: "tokens", useDataProtectionKeychain: true)
        let dpTrue = store.queryDictionary(dataProtection: true, account: "tokens")
        let dpFalse = store.queryDictionary(dataProtection: false, account: "tokens")
        XCTAssertEqual(dpTrue[kSecUseDataProtectionKeychain as String] as? Bool, true)
        XCTAssertEqual(dpFalse[kSecUseDataProtectionKeychain as String] as? Bool, false)
        #endif
    }

    /// 真实 keychain 分区语义（临时随机 service，结束清理；不碰真实账号项）：
    /// 旧 login 项 + DP 项共存时，显式 `false` 删除只删旧区，DP 项保留；
    /// 缺省查询（修复前缺陷形状）会把两区一起删——修复前本断言会失败。
    func testScopedDeleteOnlyRemovesLegacyZoneAndKeepsDPKey() throws {
        #if os(macOS)
        let service = randomService()
        let account = "acct"
        defer { LocalKeychainKeyStore.delete(service: service, account: account) }

        let legacyKey = Data(repeating: 0x11, count: 32)
        var legacyAdd: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecAttrSynchronizable as String: false,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
            kSecValueData as String: legacyKey,
            kSecUseDataProtectionKeychain as String: false,
        ]
        var cleanup: [String: Any] = legacyAdd
        cleanup.removeValue(forKey: kSecValueData as String)
        SecItemDelete(cleanup as CFDictionary)
        let addStatus = SecItemAdd(legacyAdd as CFDictionary, nil)
        guard addStatus == errSecSuccess else {
            throw XCTSkip("测试环境钥匙串不可用（errSec \(addStatus)），跳过真实分区语义验证")
        }

        // 修复后的读取：命中旧项 → 尽力迁 DP（有 entitlement 时成功）→ 只删旧区。
        let loaded = try LocalKeychainKeyStore.loadOrCreate(service: service, account: account, create: false)
        XCTAssertEqual(loaded.withUnsafeBytes { Data($0) }, legacyKey)

        var dpQuery = LocalKeychainKeyStore.scopedQuery(service: service, account: account, dataProtection: true)
        dpQuery[kSecReturnData as String] = true
        dpQuery[kSecMatchLimit as String] = kSecMatchLimitOne
        var dpItem: CFTypeRef?
        let dpStatus = SecItemCopyMatching(dpQuery as CFDictionary, &dpItem)
        if dpStatus == errSecSuccess {
            // 有 DP entitlement 的环境：DP 副本必须还在（不能被删旧项顺带删掉）。
            XCTAssertEqual(dpItem as? Data, legacyKey, "迁移后 DP 项必须保留，不能被删旧项的缺省查询双区误删")
            var legacyQuery = LocalKeychainKeyStore.scopedQuery(service: service, account: account, dataProtection: false)
            legacyQuery[kSecReturnData as String] = true
            legacyQuery[kSecMatchLimit as String] = kSecMatchLimitOne
            XCTAssertEqual(SecItemCopyMatching(legacyQuery as CFDictionary, nil), errSecItemNotFound, "旧项迁移后应只删旧区")
        } else {
            // 无 DP entitlement 的未签名 CLI：写 DP 返回 -34018，旧项按契约保留以便下次重试。
            XCTAssertEqual(dpStatus, errSecItemNotFound)
            let again = try LocalKeychainKeyStore.loadOrCreate(service: service, account: account, create: false)
            XCTAssertEqual(again.withUnsafeBytes { Data($0) }, legacyKey, "迁移失败必须保留旧项，不能丢密钥")
        }
        #endif
    }

    // MARK: - 2. 「草稿仅本次可用」数据链路与文案

    func testMemoryOnlyNoticeMatchesREADMEAndHiddenWhenPersistent() async throws {
        XCTAssertEqual(BotComposerInput.memoryOnlyNoticeText, "身份或存储保护不可用，草稿仅本次可用")

        // 存储可用（memoryOnly == false）→ 不显示提示。
        let persistent = CopilotStore(
            api: MemoryOnlyFixtureAPI(),
            account: namespace(),
            storage: MemoryDraftStorage()
        )
        XCTAssertFalse(persistent.draftsInMemoryOnly)
        let persistentInput = makeInput(memoryOnly: persistent.draftsInMemoryOnly)
        XCTAssertFalse(persistentInput.memoryOnly)
        XCTAssertNil(persistentInput.memoryOnlyNotice)

        // 存储不可用（storage == nil，副窗口 / 身份不可靠）→ memoryOnly == true → 文案与 README 一致。
        let degraded = CopilotStore(api: MemoryOnlyFixtureAPI(), account: namespace(), storage: nil)
        XCTAssertTrue(degraded.draftsInMemoryOnly)
        let degradedInput = makeInput(memoryOnly: degraded.draftsInMemoryOnly)
        XCTAssertTrue(degradedInput.memoryOnly)
        XCTAssertEqual(degradedInput.memoryOnlyNotice, "身份或存储保护不可用，草稿仅本次可用")

        // 保护抛错（钥匙串锁定 / 档案损坏）→ DraftBook 降级 memoryOnly。
        let storage = MemoryDraftStorage()
        storage.readError = CocoaError(.fileReadNoPermission)
        let locked = CopilotStore(api: MemoryOnlyFixtureAPI(), account: namespace(), storage: storage)
        XCTAssertTrue(locked.draftsInMemoryOnly)
        XCTAssertEqual(makeInput(memoryOnly: locked.draftsInMemoryOnly).memoryOnlyNotice, "身份或存储保护不可用，草稿仅本次可用")

        // 副窗口契约（AppModel.makeSecondaryWindowStore 传 storage: nil）同样命中文案。
        let secondary = CopilotStore(api: MemoryOnlyFixtureAPI(), account: namespace(), storage: nil)
        XCTAssertTrue(secondary.draftsInMemoryOnly)
        XCTAssertEqual(makeInput(memoryOnly: secondary.draftsInMemoryOnly).memoryOnlyNotice, BotComposerInput.memoryOnlyNoticeText)
    }

    /// 应用层 `BotComposerInput(store:)` 在 Apps/Shared/BotTabView.swift（Spike 层，不在 Kit）；
    /// 这里用同一字段（`memoryOnly`）构造，验证 `memoryOnlyNotice` 只读该字段。
    private func makeInput(memoryOnly: Bool) -> BotComposerInput {
        BotComposerInput(
            owner: nil, isCurrent: { true }, draft: ComposerDraft(), text: .constant(""),
            background: .constant(false), scopeConfirmed: true, memoryOnly: memoryOnly,
            submitting: false, creating: false, localDrafts: [], recoverable: [],
            submit: { _ in }, preview: { nil }, confirm: { _ in }, recover: { _ in },
            selectLocal: { _ in }, quickPrompt: { _ in }, addAttachments: { _ in },
            removeAttachment: { _ in }, pickMention: { _ in false }, removeMention: { _ in },
            removeQuote: {}
        )
    }

    /// `ComposerView` 读的是环境值而不是构造参数：默认 false（既有预览/调用点不显示提示），
    /// 根注入 true 才显示。断言环境键默认值与可读写语义。
    func testDraftStorageMemoryOnlyEnvironmentDefaultAndMutation() {
        var values = EnvironmentValues()
        XCTAssertFalse(values.draftStorageMemoryOnly, "默认不显示提示，避免普通调用点/预览误显")
        values.draftStorageMemoryOnly = true
        XCTAssertTrue(values.draftStorageMemoryOnly)
    }
}

@MainActor
private final class MemoryDraftStorage: DraftStorage {
    var readError: Error?
    func read(for account: AccountNamespace) throws -> Data? {
        if let readError { throw readError }
        return nil
    }
    func write(_ data: Data, for account: AccountNamespace) throws {}
}

/// 最小 CopilotAPI 桩：只关心 `DraftBook` 的 `memoryOnly` 投影，不发任何请求。
/// 域补充方法走协议默认实现（未实现即抛错）。
private struct MemoryOnlyFixtureAPI: CopilotAPI {
    func listSessions(limit: Int, origin: String?, caseId: Int?, contractId: Int?) async throws -> [AgentSession] { [] }
    func createSession(title: String, agentKind: String?, scope: SessionScope) async throws -> AgentSession {
        AgentSession(sessionId: "s-fixture", title: title)
    }
    func renameSession(sessionId: String, title: String) async throws -> AgentSession {
        AgentSession(sessionId: sessionId, title: title)
    }
    func deleteSession(sessionId: String) async throws -> Int { 1 }
    func fetchHistory(sessionId: String, limit: Int, beforeId: Int?) async throws -> [AgentHistoryMessage] { [] }
    func fetchBackends() async throws -> [BackendOption] { [] }
    func sessionStats(sessionId: String) async throws -> SessionStats {
        SessionStats(outputTokens: 0, inputTokens: 0, cacheReadTokens: 0, cacheWriteTokens: 0)
    }
    func compact(sessionId: String) async throws -> CompactReceipt { CompactReceipt(compacted: false) }
    func fetchScopeOptions() async throws -> [ScopeOption] { [] }
    func steer(sessionId: String, message: String) async throws -> SteerReceipt { SteerReceipt(success: false, disposition: "none") }
    func followUp(sessionId: String, message: String) async throws -> SteerReceipt { SteerReceipt(success: false, disposition: "none") }
    func clearQueue(sessionId: String) async throws -> ClearQueueReceipt { ClearQueueReceipt(success: true, messages: []) }
    func cancelTool(sessionId: String, toolCallId: String) async throws -> ToolCancelReceipt { ToolCancelReceipt(ok: false, toolCallId: toolCallId) }
    func replayEvents(sessionId: String, lastEventId: Int) async throws -> [AgentStreamEvent] { [] }
    func sendMessage(sessionId: String, message: String, agents: [AgentSpec], idempotencyKey: String) async throws -> AsyncThrowingStream<SSEFrame, Error> {
        AsyncThrowingStream { $0.finish() }
    }
    func regenerate(sessionId: String, fromMessageId: Int, mode: RegenerateMode, agent: String?) async throws -> AsyncThrowingStream<SSEFrame, Error> {
        AsyncThrowingStream { $0.finish() }
    }
    func abort(sessionId: String) async throws -> AbortReceipt { AbortReceipt(success: false, disposition: "not_running") }
    func decideApproval(approvalId: String, approved: Bool, reason: String) async throws -> ApprovalDecideResult {
        ApprovalDecideResult(success: false, approved: approved, error: nil)
    }
    func pendingApprovals() async throws -> [PendingApproval] { [] }
    func answerQuestion(questionId: String, answers: [QuestionAnswerItem], skipped: Bool) async throws -> QuestionAnswerReceipt {
        QuestionAnswerReceipt(success: false)
    }
    func pendingQuestions() async throws -> [PendingQuestion] { [] }
    func rateMessage(messageId: Int, rating: String) async throws -> RatingReceipt { RatingReceipt(messageId: messageId, rating: rating) }
    func uploadAttachment(sessionId: String, filename: String, mime: String, data: Data) async throws -> AttachmentReceipt {
        AttachmentReceipt(attachmentId: "a-1", filename: filename, size: data.count, mime: mime)
    }
}
