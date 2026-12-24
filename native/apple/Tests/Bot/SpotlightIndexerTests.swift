import CoreSpotlight
import CryptoKit
import XCTest
import FachuanKit

/// W25-01：Spotlight 索引器的隐私契约（哈希指纹、遮罩清域、隐私字段白名单、diff/重试）。
/// 全部走内存 fake，**绝不触碰真实系统索引**（`CSSearchableIndex.default()` 在测试宿主里会留脏数据）。
@MainActor
private final class InMemorySpotlightBackend: SpotlightIndexBackend {
    private(set) var indexed: [CSSearchableItem] = []
    private(set) var deletedIdentifiers: [String] = []
    private(set) var deletedDomains: [String] = []
    private(set) var deleteAllCount = 0
    private(set) var indexAttempts = 0
    private(set) var batchSizes: [Int] = []
    var indexFailuresRemaining = 0

    func index(_ items: [CSSearchableItem]) async throws {
        indexAttempts += 1
        batchSizes.append(items.count)
        if indexFailuresRemaining > 0 {
            indexFailuresRemaining -= 1
            throw NSError(domain: "SpotlightIndexerTests", code: 1)
        }
        // 与 CSSearchableIndex 一致：按 uniqueIdentifier upsert（同 id 覆盖旧条目）。
        let incoming = Set(items.map(\.uniqueIdentifier))
        indexed.removeAll { incoming.contains($0.uniqueIdentifier) }
        indexed.append(contentsOf: items)
    }

    func delete(identifiers: [String]) async throws {
        deletedIdentifiers.append(contentsOf: identifiers)
        let removing = Set(identifiers)
        indexed.removeAll { removing.contains($0.uniqueIdentifier) }
    }

    func delete(domainIdentifiers: [String]) async throws {
        deletedDomains.append(contentsOf: domainIdentifiers)
        let removing = Set(domainIdentifiers)
        indexed.removeAll { removing.contains($0.domainIdentifier ?? "") }
    }

    func deleteAll() async throws {
        deleteAllCount += 1
        indexed.removeAll()
    }
}

@MainActor
final class SpotlightIndexerTests: XCTestCase {
    private let account = "acct-demo"
    private var domain: String { SpotlightIndexer.domainPrefix + account }

    private func makeDefaults() -> UserDefaults {
        let suite = "top.xlaw.fachuan.tests.spotlight.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return defaults
    }

    private func session(_ id: String, title: String, updatedAt: String, scopeName: String? = nil) -> AgentSession {
        AgentSession(sessionId: id, title: title, scopeName: scopeName, updatedAt: updatedAt)
    }

    private func makeIndexer(
        backend: InMemorySpotlightBackend,
        defaults: UserDefaults,
        legacy: InMemorySpotlightBackend? = nil
    ) -> SpotlightIndexer {
        SpotlightIndexer(
            index: backend,
            legacyIndex: legacy,
            defaults: defaults,
            debounce: .zero,
            retryDelay: .zero
        )
    }

    func testFingerprintPersistsOnlyTitleHashNotPlaintextTitle() async {
        let defaults = makeDefaults()
        let backend = InMemorySpotlightBackend()
        let indexer = makeIndexer(backend: backend, defaults: defaults)
        let title = "虚构客户房产分割方案"
        let rows = [session("s1", title: title, updatedAt: "2026-12-23T08:00:00.000Z")]

        indexer.sync(sessions: rows, accountID: account, enabled: true)
        await indexer.waitForPendingOperations()

        XCTAssertEqual(backend.indexed.count, 1)
        XCTAssertEqual(backend.indexed.first?.attributeSet.title, title)
        let stored = defaults.data(forKey: SpotlightIndexer.indexedStateKey) ?? Data()
        let json = String(decoding: stored, as: UTF8.self)
        XCTAssertFalse(json.contains(title), "UserDefaults 指纹表不得包含标题原文：\(json)")
        XCTAssertTrue(json.contains(SpotlightIndexer.titleHash(title)), "指纹表应只存标题哈希：\(json)")

        // 重启后同快照应短路，不重复 upsert（证明哈希指纹跨启动仍可用）。
        let restoredBackend = InMemorySpotlightBackend()
        let restored = makeIndexer(backend: restoredBackend, defaults: defaults)
        restored.sync(sessions: rows, accountID: account, enabled: true)
        await restored.waitForPendingOperations()
        XCTAssertTrue(restoredBackend.indexed.isEmpty)
        XCTAssertEqual(restoredBackend.indexAttempts, 0)
    }

    func testShieldMasksCurrentDomainAndBlocksWritesUntilResume() async {
        let defaults = makeDefaults()
        let backend = InMemorySpotlightBackend()
        let indexer = makeIndexer(backend: backend, defaults: defaults)
        let rows = [
            session("s1", title: "虚构标题一", updatedAt: "2026-12-23T08:00:00Z"),
            session("s2", title: "虚构标题二", updatedAt: "2026-12-23T07:00:00Z"),
        ]
        indexer.sync(sessions: rows, accountID: account, enabled: true)
        await indexer.waitForPendingOperations()
        XCTAssertEqual(backend.indexed.count, 2)

        // 锁屏 / lockOnInactive 遮罩 / 生物识别锁任一出现：只清当前账号域。
        indexer.maskForLock(accountID: account)
        await indexer.waitForPendingOperations()
        XCTAssertEqual(backend.deletedDomains, [domain])
        XCTAssertTrue(backend.indexed.isEmpty)

        // 遮罩期间会话刷新不得写回索引。
        let refreshed = rows + [session("s3", title: "虚构标题三", updatedAt: "2026-12-23T09:00:00Z")]
        indexer.sync(sessions: refreshed, accountID: account, enabled: true)
        await indexer.waitForPendingOperations()
        XCTAssertTrue(backend.indexed.isEmpty)

        // 遮罩撤下后按当前快照重建。
        indexer.resume(sessions: rows, accountID: account, enabled: true)
        await indexer.waitForPendingOperations()
        XCTAssertEqual(backend.indexed.count, 2)
    }

    func testLegacyPlaintextFingerprintStateIsPurgedOnInit() async throws {
        let defaults = makeDefaults()
        let legacy: [String: [String: [String: String]]] = [
            domain: ["acct-demo|s1": ["title": "虚构旧标题", "updatedAt": "2026-12-23T08:00:00Z"]]
        ]
        defaults.set(try JSONSerialization.data(withJSONObject: legacy), forKey: SpotlightIndexer.indexedStateKey)
        XCTAssertNotNil(defaults.data(forKey: SpotlightIndexer.indexedStateKey))

        let backend = InMemorySpotlightBackend()
        let indexer = makeIndexer(backend: backend, defaults: defaults)
        XCTAssertNil(defaults.data(forKey: SpotlightIndexer.indexedStateKey), "含标题原文的旧指纹表必须立即抹除")

        // 旧指纹被丢弃后，下一次同步必须全量重建（而不是误判成已索引）。
        indexer.sync(
            sessions: [session("s1", title: "虚构新标题", updatedAt: "2026-12-23T08:00:00Z")],
            accountID: account,
            enabled: true
        )
        await indexer.waitForPendingOperations()
        XCTAssertEqual(backend.indexed.count, 1)
        XCTAssertEqual(backend.indexed.first?.attributeSet.title, "虚构新标题")
    }

    func testClearAllDeletesEverythingAndDropsFingerprints() async {
        let defaults = makeDefaults()
        let backend = InMemorySpotlightBackend()
        let indexer = makeIndexer(backend: backend, defaults: defaults)
        indexer.sync(
            sessions: [session("s1", title: "虚构标题一", updatedAt: "2026-12-23T08:00:00Z")],
            accountID: account,
            enabled: true
        )
        await indexer.waitForPendingOperations()
        XCTAssertEqual(backend.indexed.count, 1)

        indexer.clearAll()
        await indexer.waitForPendingOperations()
        XCTAssertEqual(backend.deleteAllCount, 1)
        XCTAssertTrue(backend.indexed.isEmpty)
        let stored = defaults.data(forKey: SpotlightIndexer.indexedStateKey) ?? Data("{}".utf8)
        XCTAssertEqual(String(decoding: stored, as: UTF8.self), "{}")
    }

    func testAttributesWhitelistBatchAndCap() async {
        let defaults = makeDefaults()
        let backend = InMemorySpotlightBackend()
        let indexer = makeIndexer(backend: backend, defaults: defaults)
        let rows = (0 ..< 130).map { i in
            session(
                "s\(i)",
                title: "虚构标题\(i)",
                updatedAt: String(format: "2026-12-23T08:%02d:00Z", i % 60),
                scopeName: "虚构案名"
            )
        }
        indexer.sync(sessions: rows, accountID: account, enabled: true)
        await indexer.waitForPendingOperations()

        XCTAssertEqual(backend.indexed.count, SpotlightIndexer.maxIndexedSessions)
        XCTAssertEqual(backend.batchSizes, [100, 20])
        for item in backend.indexed {
            XCTAssertEqual(item.attributeSet.contentDescription, SpotlightIndexer.fixedDescription)
            XCTAssertEqual(item.attributeSet.keywords, SpotlightIndexer.fixedKeywords)
            XCTAssertFalse((item.attributeSet.contentDescription ?? "").contains("虚构案名"))
            XCTAssertNil(item.attributeSet.textContent)
        }
    }

    func testDiffDeletesRemovedSessionAndReindexesRenamedTitle() async {
        let defaults = makeDefaults()
        let backend = InMemorySpotlightBackend()
        let indexer = makeIndexer(backend: backend, defaults: defaults)
        let initial = [
            session("s1", title: "虚构标题一", updatedAt: "2026-12-23T08:00:00Z"),
            session("s2", title: "虚构标题二", updatedAt: "2026-12-23T07:00:00Z"),
        ]
        indexer.sync(sessions: initial, accountID: account, enabled: true)
        await indexer.waitForPendingOperations()

        let updated = [session("s1", title: "虚构标题一·改名", updatedAt: "2026-12-23T09:00:00Z")]
        indexer.sync(sessions: updated, accountID: account, enabled: true)
        await indexer.waitForPendingOperations()

        XCTAssertEqual(backend.deletedIdentifiers, [SpotlightIndexer.identifier(accountID: account, sessionID: "s2")])
        XCTAssertEqual(backend.indexed.map(\.uniqueIdentifier), [SpotlightIndexer.identifier(accountID: account, sessionID: "s1")])
        XCTAssertEqual(backend.indexed.first?.attributeSet.title, "虚构标题一·改名")
    }

    func testIndexFailureRetriesThreeTimesThenRecoversOnNextSync() async {
        let defaults = makeDefaults()
        let backend = InMemorySpotlightBackend()
        backend.indexFailuresRemaining = 3
        let indexer = makeIndexer(backend: backend, defaults: defaults)
        let rows = [session("s1", title: "虚构标题一", updatedAt: "2026-12-23T08:00:00Z")]

        indexer.sync(sessions: rows, accountID: account, enabled: true)
        await indexer.waitForPendingOperations()
        XCTAssertEqual(backend.indexAttempts, 3)
        XCTAssertTrue(backend.indexed.isEmpty)
        let stored = defaults.data(forKey: SpotlightIndexer.indexedStateKey) ?? Data("{}".utf8)
        XCTAssertEqual(String(decoding: stored, as: UTF8.self), "{}", "失败条目不得写入指纹表")

        // 下次刷新按「新增」重试并成功。
        indexer.sync(sessions: rows, accountID: account, enabled: true)
        await indexer.waitForPendingOperations()
        XCTAssertEqual(backend.indexed.count, 1)
    }
}
