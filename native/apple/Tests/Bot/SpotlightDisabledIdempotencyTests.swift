import CoreSpotlight
import XCTest
import FachuanKit

/// QUALITY §0 Top #8：Spotlight 默认关闭时，每次会话刷新（`onSessionsRefreshed`）都会
/// 调 `sync(enabled: false)` → `clearAll()` 排一次整库 `deleteAll` + 旧索引迁移 + 落盘。
/// 修复后关闭态只在进入关闭态后清一次，重新启用后复位；`parseDate` 复用
/// `SessionFilter.parseTimestamp` 零分配快速解析，不再每次 new 两个 formatter。
@MainActor
private final class IdempotencySpotlightBackend: SpotlightIndexBackend {
    private(set) var indexed: [CSSearchableItem] = []
    private(set) var deleteAllCount = 0
    var deleteAllFailuresRemaining = 0

    func index(_ items: [CSSearchableItem]) async throws {
        let incoming = Set(items.map(\.uniqueIdentifier))
        indexed.removeAll { incoming.contains($0.uniqueIdentifier) }
        indexed.append(contentsOf: items)
    }

    func delete(identifiers: [String]) async throws {}

    func delete(domainIdentifiers: [String]) async throws {
        let removing = Set(domainIdentifiers)
        indexed.removeAll { removing.contains($0.domainIdentifier ?? "") }
    }

    func deleteAll() async throws {
        deleteAllCount += 1
        if deleteAllFailuresRemaining > 0 {
            deleteAllFailuresRemaining -= 1
            throw NSError(domain: "SpotlightDisabledIdempotencyTests", code: 1)
        }
        indexed.removeAll()
    }
}

@MainActor
final class SpotlightDisabledIdempotencyTests: XCTestCase {
    private let account = "acct-demo"
    private var domain: String { SpotlightIndexer.domainPrefix + account }

    private func makeDefaults() -> UserDefaults {
        let suite = "top.xlaw.fachuan.tests.spotlight.idem.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return defaults
    }

    private func session(_ id: String, title: String, updatedAt: String) -> AgentSession {
        AgentSession(sessionId: id, title: title, scopeName: nil, updatedAt: updatedAt)
    }

    private func makeIndexer(
        backend: IdempotencySpotlightBackend,
        defaults: UserDefaults
    ) -> SpotlightIndexer {
        SpotlightIndexer(
            index: backend,
            legacyIndex: nil,
            defaults: defaults,
            debounce: .zero,
            retryDelay: .zero
        )
    }

    // MARK: - 关闭态幂等

    func testDisabledSyncClearsOnlyOnceUntilReenabled() async {
        let defaults = makeDefaults()
        let backend = IdempotencySpotlightBackend()
        let indexer = makeIndexer(backend: backend, defaults: defaults)
        let rows = [session("s1", title: "虚构标题一", updatedAt: "2026-12-23T08:00:00Z")]

        // 默认关闭：连续多次刷新只清一次。
        indexer.sync(sessions: rows, accountID: account, enabled: false)
        indexer.sync(sessions: rows, accountID: account, enabled: false)
        indexer.sync(sessions: rows, accountID: account, enabled: false)
        await indexer.waitForPendingOperations()
        XCTAssertEqual(backend.deleteAllCount, 1, "关闭态连续刷新不得每次排 deleteAll")

        // 打开开关：正常建索引。
        indexer.sync(sessions: rows, accountID: account, enabled: true)
        await indexer.waitForPendingOperations()
        XCTAssertEqual(backend.indexed.count, 1)

        // 由开→关：清一次；后续关闭态刷新不再清。
        indexer.sync(sessions: rows, accountID: account, enabled: false)
        await indexer.waitForPendingOperations()
        XCTAssertEqual(backend.deleteAllCount, 2)
        XCTAssertTrue(backend.indexed.isEmpty)
        indexer.sync(sessions: rows, accountID: account, enabled: false)
        indexer.sync(sessions: rows, accountID: account, enabled: false)
        await indexer.waitForPendingOperations()
        XCTAssertEqual(backend.deleteAllCount, 2, "再次进入关闭态后重复刷新必须跳过")

        // 再次启用再关闭：又清一次。
        indexer.sync(sessions: rows, accountID: account, enabled: true)
        await indexer.waitForPendingOperations()
        XCTAssertEqual(backend.indexed.count, 1)
        indexer.sync(sessions: rows, accountID: account, enabled: false)
        await indexer.waitForPendingOperations()
        XCTAssertEqual(backend.deleteAllCount, 3)
        XCTAssertTrue(backend.indexed.isEmpty)
    }

    func testClearAllFailureResetsDisabledGuardSoNextSyncRetries() async {
        let defaults = makeDefaults()
        let backend = IdempotencySpotlightBackend()
        backend.deleteAllFailuresRemaining = 3 // 首次清空三次重试全失败
        let indexer = makeIndexer(backend: backend, defaults: defaults)
        let rows = [session("s1", title: "虚构标题一", updatedAt: "2026-12-23T08:00:00Z")]

        indexer.sync(sessions: rows, accountID: account, enabled: false)
        await indexer.waitForPendingOperations()
        XCTAssertEqual(backend.deleteAllCount, 3)

        // 上次清空失败：下一次关闭态刷新必须重试并成功，不能永久卡在「已清」。
        indexer.sync(sessions: rows, accountID: account, enabled: false)
        await indexer.waitForPendingOperations()
        XCTAssertEqual(backend.deleteAllCount, 4)

        // 这次成功后恢复幂等。
        indexer.sync(sessions: rows, accountID: account, enabled: false)
        await indexer.waitForPendingOperations()
        XCTAssertEqual(backend.deleteAllCount, 4)
    }

    // MARK: - parseDate 复用 SessionFilter.parseTimestamp

    func testParseDateMatchesSessionFilterAcrossSupportedFormats() {
        let samples = [
            "2026-12-24T04:00:00Z",
            "2026-12-24T04:00:00.500Z",
            "2026-12-24T04:00:00.123456Z",
            "2026-12-24T12:00:00+08:00",
            "2026-12-24 04:00:00",
            "2026-12-24T04:00:00",
            "  2026-12-24T04:00:00Z  ",
        ]
        for raw in samples {
            XCTAssertNotNil(SpotlightIndexer.parseDate(raw), "\(raw.debugDescription) 应能解析")
            XCTAssertEqual(
                SpotlightIndexer.parseDate(raw),
                SessionFilter.parseTimestamp(raw),
                "\(raw.debugDescription) 必须与 SessionFilter.parseTimestamp 一致"
            )
        }
        // 已知 epoch：2026-12-24T04:00:00Z = 1798084800
        XCTAssertEqual(
            SpotlightIndexer.parseDate("2026-12-24T04:00:00Z")?.timeIntervalSince1970 ?? .nan,
            1_798_084_800,
            accuracy: 0.0001
        )
        XCTAssertEqual(
            SpotlightIndexer.parseDate("2026-12-24T12:00:00+08:00"),
            SpotlightIndexer.parseDate("2026-12-24T04:00:00Z"),
            "时区偏移必须换算到同一时刻"
        )
        for invalid in ["", "   ", "not-a-timestamp", "2026-12-24"] {
            XCTAssertNil(SpotlightIndexer.parseDate(invalid), "\(invalid.debugDescription) 不应被解析成时间")
        }
    }

    // MARK: - desiredSnapshot 空列表与排序

    func testDesiredSnapshotEmptySessionsReturnsEmpty() {
        let snapshot = SpotlightIndexer.desiredSnapshot(sessions: [], accountID: account)
        XCTAssertTrue(snapshot.fingerprints.isEmpty)
        XCTAssertTrue(snapshot.titles.isEmpty)
    }

    func testDesiredSnapshotSortsByParsedDateDescendingAcrossFormats() {
        let rows = [
            session("older", title: "较旧", updatedAt: "2026-12-24T04:00:00Z"),
            session("newer", title: "较新", updatedAt: "2026-12-24T12:30:00+08:00"),
            session("auto", title: "", updatedAt: "2026-12-24T05:00:00Z"),
        ]
        let snapshot = SpotlightIndexer.desiredSnapshot(sessions: rows, accountID: account)
        // 12:30+08:00 = 04:30Z 最新；空标题不索引；仅剩 newer 与 older。
        XCTAssertEqual(snapshot.titles.count, 2)
        XCTAssertEqual(
            snapshot.titles[SpotlightIndexer.identifier(accountID: account, sessionID: "newer")],
            "较新"
        )
        XCTAssertNil(snapshot.titles[SpotlightIndexer.identifier(accountID: account, sessionID: "auto")])
        let item = SpotlightIndexer.makeItem(
            identifier: SpotlightIndexer.identifier(accountID: account, sessionID: "newer"),
            domain: domain,
            title: "较新",
            updatedAt: "2026-12-24T12:30:00+08:00"
        )
        XCTAssertEqual(
            item.attributeSet.contentModificationDate?.timeIntervalSince1970 ?? .nan,
            1_798_084_800 + 1800,
            accuracy: 0.0001
        )
    }
}
