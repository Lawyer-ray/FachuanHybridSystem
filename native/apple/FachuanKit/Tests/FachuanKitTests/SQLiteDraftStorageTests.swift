import CryptoKit
import Foundation
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// MAC-03 单测：行级加密 SQLite 草稿仓（WAL 多写者 / AAD 账号绑定 / 旧档迁移 / 退登清零）+ 分屏与置顶纯值。
@MainActor
final class SQLiteDraftStorageTests: XCTestCase {
    private let accountA = AccountNamespace(apiURL: URL(string: "https://h1.test/api/v1")!, userID: 101)
    private let accountB = AccountNamespace(apiURL: URL(string: "https://h1.test/api/v1")!, userID: 202)
    private let key = SymmetricKey(size: .bits256)

    private func tempDir(_ tag: String) -> URL {
        URL.temporaryDirectory.appending(path: "mac03-\(tag)-\(UUID().uuidString)", directoryHint: .isDirectory)
    }

    private func makeStorage(
        _ directory: URL,
        legacyDirectory: URL? = nil,
        windowClaim: String? = nil,
        keyProvider: SQLiteDraftStorage.KeyProvider? = nil
    ) -> SQLiteDraftStorage {
        let sharedKey = key
        return SQLiteDraftStorage(
            directory: directory,
            legacyDirectory: legacyDirectory ?? directory,
            windowClaim: windowClaim,
            keyProvider: keyProvider ?? { [sharedKey] _, _ in sharedKey }
        )
    }

    private func makeDraft(
        session: String,
        text: String,
        revision: UInt64 = 1,
        account: AccountNamespace
    ) -> ComposerDraft {
        let draftKey = DraftKey(account: account, destination: .session(session), scope: .chat)
        var draft = ComposerDraft(key: draftKey, revision: revision)
        draft.text = text
        return draft
    }

    private func makeSnapshot(draft: ComposerDraft) -> SendSnapshot {
        let epoch = SelectionEpoch(key: draft.key, login: UUID(), generation: UUID())
        let owner = DraftOwner(selection: epoch, editorID: draft.editorID)
        let intent = SendIntent(owner: owner, revision: draft.revision, mode: .message, targetRun: nil)
        return SendSnapshot(intent: intent, draft: draft, scope: .chat, agents: [])
    }

    private static func writeAll(_ storage: SQLiteDraftStorage, drafts: [ComposerDraft],
                                 account: AccountNamespace) async throws {
        for draft in drafts {
            try storage.saveDraft(draft, for: account)
            await Task.yield()
        }
    }

    private func encode(_ envelope: DraftArchiveEnvelope) throws -> Data {
        try JSONEncoder().encode(envelope)
    }

    // MARK: - 1. 双 Store 并发交错写 50 个不同草稿零丢数据

    func testTwoStoresConcurrentlyWriteFiftyDistinctDraftsWithoutLoss() async throws {
        let dir = tempDir("concurrent")
        let account = accountA
        let first = makeStorage(dir, windowClaim: "window-A")
        let second = makeStorage(dir, windowClaim: "window-B")
        let draftsA = (0..<25).map {
            makeDraft(session: "A-\($0)", text: "甲窗口草稿-\($0)", revision: UInt64($0 + 1), account: account)
        }
        let draftsB = (0..<25).map {
            makeDraft(session: "B-\($0)", text: "乙窗口草稿-\($0)", revision: UInt64($0 + 1), account: account)
        }

        let taskA = Task { @MainActor in try await Self.writeAll(first, drafts: draftsA, account: account) }
        let taskB = Task { @MainActor in try await Self.writeAll(second, drafts: draftsB, account: account) }
        try await taskA.value
        try await taskB.value

        let reopened = makeStorage(dir)
        XCTAssertEqual(try reopened.storedRowKeys(for: account).count, 50, "两实例交错写 50 个不同 draft_key 零丢数据")
        let restored = try JSONDecoder().decode(
            DraftArchiveEnvelope.self,
            from: try XCTUnwrap(try reopened.read(for: account))
        )
        XCTAssertEqual(restored.drafts.count, 50)
        for draft in draftsA + draftsB {
            XCTAssertEqual(restored.drafts[draft.key]?.text, draft.text)
            XCTAssertEqual(try reopened.loadDraft(for: draft.key, account: account)?.text, draft.text)
        }
    }

    // MARK: - 2. 同一 draft_key 后写覆盖前写

    func testSameDraftKeyLastWriteWinsAcrossRowAndArchivePaths() throws {
        let dir = tempDir("overwrite")
        let account = accountA
        let draftKey = DraftKey(account: account, destination: .session("S1"), scope: .chat)
        var v1 = ComposerDraft(key: draftKey, revision: 1)
        v1.text = "第一版"
        try makeStorage(dir).saveDraft(v1, for: account)

        var v2 = ComposerDraft(key: draftKey, revision: 2)
        v2.text = "第二版"
        try makeStorage(dir).write(try encode(DraftArchiveEnvelope(drafts: [draftKey: v2], outbox: [], lastKey: draftKey)),
                                   for: account)

        let reopened = makeStorage(dir)
        let loaded = try XCTUnwrap(try reopened.loadDraft(for: draftKey, account: account))
        XCTAssertEqual(loaded.text, "第二版")
        XCTAssertEqual(loaded.revision, 2)
        let restored = try JSONDecoder().decode(
            DraftArchiveEnvelope.self,
            from: try XCTUnwrap(try reopened.read(for: account))
        )
        XCTAssertEqual(restored.drafts[draftKey]?.text, "第二版")
        XCTAssertEqual(restored.lastKey, draftKey)
        XCTAssertEqual(try reopened.storedRowKeys(for: account).count, 2, "草稿行 + lastKey 行")
    }

    // MARK: - 3. 整档写入拆行、重启重开读回与文件加固

    func testArchiveWriteSplitsRowsSurvivesReopenAndHardensPermissions() throws {
        let dir = tempDir("archive-reopen")
        let account = accountA
        let draftKey = DraftKey(account: account, destination: .session("s-1"), scope: .chat)
        var draft = ComposerDraft(key: draftKey, revision: 3)
        draft.text = "重启后仍可恢复的草稿"
        let snapshot = makeSnapshot(draft: draft)
        let storage = makeStorage(dir)
        try storage.write(try encode(DraftArchiveEnvelope(drafts: [draftKey: draft], outbox: [snapshot], lastKey: draftKey)),
                          for: account)

        let dbURL = dir.appending(path: account.identifier)
        XCTAssertTrue(FileManager.default.fileExists(atPath: dbURL.path))
        let dbBytes = try Data(contentsOf: dbURL)
        XCTAssertNil(dbBytes.range(of: Data("重启后仍可恢复的草稿".utf8)), "数据库不得含明文草稿或待发快照正文")

        let rows = try storage.storedRowKeys(for: account)
        XCTAssertEqual(rows.count, 3, "ComposerDraft 与 RecoverableSend 各独立一行 + lastKey")
        XCTAssertTrue(rows.contains(SQLiteDraftStorage.rowKey(for: draftKey)))
        XCTAssertTrue(rows.contains("outbox:\(snapshot.id.uuidString)"))
        XCTAssertTrue(rows.contains(SQLiteDraftRowKey.lastKey))

        let reopened = makeStorage(dir)
        let restored = try JSONDecoder().decode(
            DraftArchiveEnvelope.self,
            from: try XCTUnwrap(try reopened.read(for: account))
        )
        XCTAssertEqual(restored.drafts[draftKey]?.text, "重启后仍可恢复的草稿")
        XCTAssertEqual(restored.drafts[draftKey]?.revision, 3)
        XCTAssertEqual(restored.outbox.map(\.id), [snapshot.id])
        XCTAssertEqual(restored.outbox.first?.draft.text, "重启后仍可恢复的草稿")
        XCTAssertEqual(restored.lastKey, draftKey)

        let dirPerms = (try FileManager.default.attributesOfItem(atPath: dir.path)[.posixPermissions] as? NSNumber)?.intValue
        let filePerms = (try FileManager.default.attributesOfItem(atPath: dbURL.path)[.posixPermissions] as? NSNumber)?.intValue
        XCTAssertEqual(dirPerms, 0o700)
        XCTAssertEqual(filePerms, 0o600)
        XCTAssertEqual(try dir.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup, true)
    }

    // MARK: - 4. DraftBook 整档协议经 SQLite 持久化并在重开后恢复

    func testDraftBookRoundTripsThroughSQLiteStorageAcrossReopen() throws {
        let dir = tempDir("draftbook")
        let account = accountA
        let book = DraftBook(account: account, storage: makeStorage(dir))
        XCTAssertFalse(book.memoryOnly)
        book.edit(book.owner) { $0.text = "DraftBook 整档经 SQLite 持久化" }
        book.flush()
        XCTAssertFalse(book.memoryOnly)
        let key = book.current.key
        book.invalidate()

        let reopened = DraftBook(account: account, storage: makeStorage(dir))
        XCTAssertFalse(reopened.memoryOnly)
        XCTAssertEqual(reopened.lastKey, key)
        reopened.select(key.destination, scope: .chat)
        XCTAssertEqual(reopened.current.text, "DraftBook 整档经 SQLite 持久化")
    }

    // MARK: - 5. 旧 Drafts-v1 自动无损升级 + 解密失败 orphan 隔离

    func testLegacySingleFileMigratesIntoDraftsV2AndKeepsMigratedBackup() throws {
        let root = tempDir("migration")
        let legacyDir = root.appending(path: "Drafts-v1", directoryHint: .isDirectory)
        let newDir = root.appending(path: "Drafts-v2", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: legacyDir, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        let account = accountA
        let draftKey = DraftKey(account: account, destination: .session("legacy-1"), scope: .chat)
        var draft = ComposerDraft(key: draftKey, revision: 7)
        draft.text = "旧档无损升级草稿"
        let legacyPlaintext = try encode(DraftArchiveEnvelope(drafts: [draftKey: draft], outbox: [], lastKey: draftKey))
        let legacyURL = legacyDir.appending(path: account.identifier)
        let sealed = try XCTUnwrap(try AES.GCM.seal(legacyPlaintext, using: key,
                                                    authenticating: Data(account.identifier.utf8)).combined)
        try sealed.write(to: legacyURL)

        let storage = makeStorage(newDir, legacyDirectory: legacyDir)
        let imported = try JSONDecoder().decode(
            DraftArchiveEnvelope.self,
            from: try XCTUnwrap(try storage.read(for: account))
        )
        XCTAssertEqual(imported.drafts[draftKey]?.text, "旧档无损升级草稿")

        let migratedURL = legacyDir.appending(path: account.identifier + ".migrated-v2")
        XCTAssertFalse(FileManager.default.fileExists(atPath: legacyURL.path))
        XCTAssertTrue(FileManager.default.fileExists(atPath: migratedURL.path), "旧档重命名保留为 .migrated-v2，不删除")
        XCTAssertEqual(try Data(contentsOf: migratedURL), sealed)
        XCTAssertTrue(FileManager.default.fileExists(atPath: newDir.appending(path: account.identifier).path))
        let legacyNames = try FileManager.default.contentsOfDirectory(atPath: legacyDir.path)
            .filter { $0.hasPrefix(account.identifier) }
        XCTAssertEqual(legacyNames, [account.identifier + ".migrated-v2"])

        let reopened = makeStorage(newDir, legacyDirectory: legacyDir)
        let again = try JSONDecoder().decode(
            DraftArchiveEnvelope.self,
            from: try XCTUnwrap(try reopened.read(for: account))
        )
        XCTAssertEqual(again.drafts[draftKey]?.text, "旧档无损升级草稿")
        XCTAssertEqual(try reopened.loadDraft(for: draftKey, account: account)?.revision, 7)
    }

    func testLegacyDecryptFailureQuarantinesOrphanWithoutOverwriting() throws {
        let root = tempDir("legacy-orphan")
        let legacyDir = root.appending(path: "Drafts-v1", directoryHint: .isDirectory)
        let newDir = root.appending(path: "Drafts-v2", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: legacyDir, withIntermediateDirectories: true)
        let account = accountA
        let legacyURL = legacyDir.appending(path: account.identifier)
        let sealed = try XCTUnwrap(try AES.GCM.seal(Data("旧密钥密文".utf8), using: SymmetricKey(size: .bits256),
                                                    authenticating: Data(account.identifier.utf8)).combined)
        try sealed.write(to: legacyURL)

        let storage = makeStorage(newDir, legacyDirectory: legacyDir)
        XCTAssertNil(try storage.read(for: account), "旧档解密失败按无旧档启动，绝不静默覆盖")
        let orphans = try FileManager.default.contentsOfDirectory(atPath: legacyDir.path)
            .filter { $0.hasPrefix(account.identifier + ".orphan-") }
        XCTAssertEqual(orphans.count, 1)
        XCTAssertEqual(try Data(contentsOf: legacyDir.appending(path: orphans[0])), sealed)
        XCTAssertFalse(FileManager.default.fileExists(atPath: legacyURL.path))
    }

    // MARK: - 6. 退登 wipe 删 -wal/-shm 与密钥；屏锁 evictKey

    func testWipeRemovesDatabaseWalShmAndMemoryKey() throws {
        let dir = tempDir("wipe")
        let account = accountA
        let sharedKey = key
        var keyReads = 0
        let storage = makeStorage(dir, keyProvider: { [sharedKey] _, _ in keyReads += 1; return sharedKey })
        let draft = makeDraft(session: "wipe-1", text: "退登清除草稿", account: account)
        try storage.saveDraft(draft, for: account)
        XCTAssertEqual(keyReads, 1)

        let dbURL = dir.appending(path: account.identifier)
        XCTAssertTrue(FileManager.default.fileExists(atPath: dbURL.path))
        // 模拟异常退出残留在磁盘上的 WAL/SHM（连接关闭后 SQLite 会清理；wipe 必须显式兜底）。
        let walURL = URL(fileURLWithPath: dbURL.path + "-wal")
        let shmURL = URL(fileURLWithPath: dbURL.path + "-shm")
        try Data([0x01]).write(to: walURL)
        try Data([0x02]).write(to: shmURL)

        try storage.wipe(for: account)
        XCTAssertFalse(FileManager.default.fileExists(atPath: dbURL.path))
        XCTAssertFalse(FileManager.default.fileExists(atPath: walURL.path))
        XCTAssertFalse(FileManager.default.fileExists(atPath: shmURL.path))
        XCTAssertNil(try storage.read(for: account))
        try storage.wipe(for: account)

        // 内存密钥已擦除：重建必须重新向 Provider 取密钥。
        try storage.saveDraft(draft, for: account)
        XCTAssertEqual(keyReads, 2)
    }

    func testWipeDeletesKeychainDraftKeyForAccount() throws {
        let dir = tempDir("keychain")
        let account = AccountNamespace(apiURL: URL(string: "https://h1.test/api/v1")!,
                                       userID: Int.random(in: 10_000_000...99_999_999))
        let storage = SQLiteDraftStorage(directory: dir, legacyDirectory: dir, windowClaim: "main")
        defer { try? storage.wipe(for: account) }
        do {
            try storage.saveDraft(makeDraft(session: "kc-1", text: "钥匙串密钥草稿", account: account), for: account)
        } catch {
            throw XCTSkip("测试环境钥匙串不可用：\(error)")
        }
        XCTAssertNoThrow(try LocalKeychainKeyStore.loadOrCreate(
            service: LocalKeychainKeyStore.draftsService, account: account.identifier, create: false
        ))
        try storage.wipe(for: account)
        XCTAssertThrowsError(try LocalKeychainKeyStore.loadOrCreate(
            service: LocalKeychainKeyStore.draftsService, account: account.identifier, create: false
        ), "wipe 必须删除 Keychain 草稿密钥")
        XCTAssertFalse(FileManager.default.fileExists(atPath: dir.appending(path: account.identifier).path))
    }

    func testEvictKeyReloadsProviderWithoutLosingDraft() throws {
        let dir = tempDir("evict")
        let account = accountA
        let sharedKey = key
        var reads = 0
        let storage = makeStorage(dir, keyProvider: { [sharedKey] _, _ in reads += 1; return sharedKey })
        let draft = makeDraft(session: "evict-1", text: "屏锁驱逐后仍可读", account: account)
        try storage.saveDraft(draft, for: account)
        XCTAssertEqual(reads, 1)
        XCTAssertEqual(try storage.loadDraft(for: draft.key, account: account)?.text, "屏锁驱逐后仍可读")
        XCTAssertEqual(reads, 1, "未驱逐前命中内存密钥")
        storage.evictKey(for: account)
        XCTAssertEqual(try storage.loadDraft(for: draft.key, account: account)?.text, "屏锁驱逐后仍可读")
        XCTAssertEqual(reads, 2, "屏锁驱逐后必须重新取密钥")
    }

    // MARK: - 7. AAD 绑定账号：跨账号拷贝读不到

    func testAccountBoundAADPreventsCrossAccountRead() throws {
        let dir = tempDir("aad")
        let storage = makeStorage(dir)
        let draft = makeDraft(session: "aad-1", text: "只属于甲账号", account: accountA)
        try storage.saveDraft(draft, for: accountA)
        let copied = try Data(contentsOf: dir.appending(path: accountA.identifier))
        try copied.write(to: dir.appending(path: accountB.identifier))

        let probe = makeStorage(dir)
        XCTAssertThrowsError(try probe.read(for: accountB), "跨账号拷贝数据库：AAD 绑定 account.identifier")
        let otherKey = DraftKey(account: accountB, destination: .session("aad-1"), scope: .chat)
        XCTAssertThrowsError(try probe.loadDraft(for: otherKey, account: accountB))
        XCTAssertEqual(try probe.loadDraft(for: draft.key, account: accountA)?.text, "只属于甲账号")
    }

    // MARK: - 8. 两个整档写者不同 draft_key 零覆盖冲突

    func testTwoStoresArchiveWritesOfDifferentKeysDoNotClobberEachOther() throws {
        let dir = tempDir("archive-multi")
        let account = accountA
        let first = makeStorage(dir)
        let second = makeStorage(dir)
        let keyA = DraftKey(account: account, destination: .session("A"), scope: .chat)
        let keyB = DraftKey(account: account, destination: .session("B"), scope: .chat)
        var draftA = ComposerDraft(key: keyA, revision: 1)
        draftA.text = "主窗草稿"
        var draftB = ComposerDraft(key: keyB, revision: 1)
        draftB.text = "副窗草稿"
        try first.write(try encode(DraftArchiveEnvelope(drafts: [keyA: draftA], outbox: [], lastKey: keyA)), for: account)
        try second.write(try encode(DraftArchiveEnvelope(drafts: [keyB: draftB], outbox: [], lastKey: keyB)), for: account)

        var updatedA = draftA
        updatedA.text = "主窗草稿第二版"
        updatedA.revision = 2
        try first.write(try encode(DraftArchiveEnvelope(drafts: [keyA: updatedA], outbox: [], lastKey: keyA)), for: account)

        let restored = try JSONDecoder().decode(
            DraftArchiveEnvelope.self,
            from: try XCTUnwrap(try makeStorage(dir).read(for: account))
        )
        XCTAssertEqual(restored.drafts[keyA]?.text, "主窗草稿第二版")
        XCTAssertEqual(restored.drafts[keyB]?.text, "副窗草稿", "差量写不得删除另一实例写入的不同 draft_key")
    }

    // MARK: - 9. 分屏布局阈值与窗口置顶纯值

    func testSplitPaneLayoutDecisionThresholdAndWorkspaceReserve() {
        let compact = SplitPaneLayoutDecision.decide(containerWidth: 1039, splitEnabled: true)
        XCTAssertFalse(compact.usesTwoColumns)
        XCTAssertTrue(compact.showsCompactSwitcher)
        XCTAssertEqual(compact.paneWidth, 1039)

        let wide = SplitPaneLayoutDecision.decide(containerWidth: 1040, splitEnabled: true)
        XCTAssertTrue(wide.usesTwoColumns)
        XCTAssertFalse(wide.showsCompactSwitcher)
        XCTAssertEqual(wide.availableWidth, 1040)
        XCTAssertEqual(wide.paneWidth, (1040 - SplitPaneLayoutDecision.dividerWidth) / 2)

        let disabled = SplitPaneLayoutDecision.decide(containerWidth: 1600, splitEnabled: false)
        XCTAssertFalse(disabled.usesTwoColumns)
        XCTAssertFalse(disabled.showsCompactSwitcher)
        XCTAssertEqual(disabled.paneWidth, 1600)

        let withWorkspace = SplitPaneLayoutDecision.decide(containerWidth: 1040, splitEnabled: true, workspaceWidth: 380)
        XCTAssertFalse(withWorkspace.usesTwoColumns, "扣掉共享成果区后不足 1040pt 必须退回单栏")
        XCTAssertTrue(withWorkspace.showsCompactSwitcher)
        XCTAssertEqual(withWorkspace.availableWidth, 1040 - 380 - SplitPaneLayoutDecision.dividerWidth)

        let wideWithWorkspace = SplitPaneLayoutDecision.decide(containerWidth: 1600, splitEnabled: true, workspaceWidth: 380)
        XCTAssertTrue(wideWithWorkspace.usesTwoColumns)
        XCTAssertEqual(wideWithWorkspace.availableWidth, 1600 - 380 - 1)
        XCTAssertEqual(wideWithWorkspace.paneWidth, (1600 - 380 - 1 - 1) / 2)

        let sanitized = SplitPaneLayoutDecision.decide(containerWidth: .nan, splitEnabled: true, workspaceWidth: .infinity)
        XCTAssertEqual(sanitized.containerWidth, 0)
        XCTAssertEqual(sanitized.availableWidth, 0)
        XCTAssertEqual(sanitized.paneWidth, 0)
        XCTAssertFalse(sanitized.usesTwoColumns)
        XCTAssertTrue(sanitized.showsCompactSwitcher)
        XCTAssertEqual(SplitPaneSide.primary.defaultTitle, "主会话")
        XCTAssertEqual(SplitPaneSide.secondary.defaultTitle, "对照会话")
    }

    func testWindowPinStateTogglesLevelTitlesAndRoundTrips() {
        let unpinned = WindowPinState()
        XCTAssertFalse(unpinned.isPinned)
        XCTAssertEqual(unpinned.level, .normal)
        XCTAssertEqual(unpinned.actionTitle, "置顶当前窗口")
        XCTAssertEqual(unpinned.statusText, "未置顶")
        XCTAssertEqual(unpinned.symbolName, "pin")

        let pinned = unpinned.toggled
        XCTAssertTrue(pinned.isPinned)
        XCTAssertEqual(pinned.level, .floating)
        XCTAssertEqual(pinned.actionTitle, "取消置顶窗口")
        XCTAssertEqual(pinned.statusText, "已置顶")
        XCTAssertEqual(pinned.symbolName, "pin.fill")
        XCTAssertEqual(WindowPinState(level: .floating), pinned)
        XCTAssertEqual(WindowPinState(level: .normal), unpinned)
        XCTAssertEqual(pinned.toggled, unpinned)
    }
}
