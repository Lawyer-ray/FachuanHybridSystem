import XCTest
@testable import FachuanKit

/// P1-11：`RunRegistry` 空闲 `SessionRuntime` LRU 回收（上限 `idleSessionLimit = 8`）。
/// 只用虚构会话 ID；不触碰 `maxConcurrent` / `activeOrder` / `TurnStatsLedger` 既有语义。
@MainActor
final class RunRegistryLRUTests: XCTestCase {
    private let account = AccountNamespace(apiURL: URL(string: "https://lru.test/api/v1")!, userID: 11)
    private let agents = [AgentSpec(kind: "pi")]

    private func key(_ id: String) -> DraftKey {
        DraftKey(account: account, destination: .session(id), scope: .chat)
    }

    private func run(source: Int = 1) -> SessionRun {
        SessionRun(source: source, mode: .regenerate, scope: .chat, agents: agents, supportsSteering: false)
    }

    /// 1) 超过上限时按最久未用淘汰；再访问会刷新 LRU 位置。
    func testExcessIdleSessionsEvictLeastRecentlyUsedAndTouchRefreshesOrder() {
        let registry = RunRegistry()
        let keys = (1...8).map { key("lru-idle-\($0)") }
        for key in keys { _ = registry.project(key) }
        XCTAssertEqual(registry.cachedSessionCount, 8)

        // 重新 project 第 1 个：它变成最近使用，第 2 个变成最久未用。
        let first = registry.project(keys[0])
        XCTAssertTrue(registry.project(keys[0]) === first)

        let ninth = key("lru-idle-9")
        _ = registry.project(ninth)

        XCTAssertEqual(registry.cachedSessionCount, 8)
        XCTAssertTrue(registry.isCached(keys[0]), "刚访问过的会话不应被淘汰")
        XCTAssertFalse(registry.isCached(keys[1]), "最久未用的会话应先被淘汰")
        XCTAssertTrue(registry.isCached(ninth))
    }

    /// 2) 有 active run 的会话即使 turn 已到终态也不回收，`activeCount` / `activeSessions` 不受影响。
    func testActiveRunSessionIsNeverEvicted() {
        let registry = RunRegistry()
        let activeKey = key("lru-active-1")
        let session = registry.project(activeKey)
        let activeRun = run(source: 2)
        registry.begin(activeRun, in: session)
        activeRun.phase = .completed

        for index in 2...16 { _ = registry.project(key("lru-active-\(index)")) }

        XCTAssertTrue(registry.isCached(activeKey))
        XCTAssertEqual(registry.activeCount, 1)
        XCTAssertTrue(registry.activeSessions.contains { $0 === session })
        XCTAssertEqual(registry.cachedSessionCount, RunRegistry.idleSessionLimit)
    }

    /// 3) 非终态 turn（streaming/stopping/reconciling/stopUnknown/creationUnknown/needsSync/retryable）
    /// 即使不在 activeRuns 里也绝不回收。
    func testNonTerminalTurnSessionsAreNeverEvicted() {
        let registry = RunRegistry()
        let protectedPhases: [SessionRun.Phase] = [
            .streaming, .stopping, .reconciling, .stopUnknown, .creationUnknown, .needsSync, .retryable,
        ]
        let protectedKeys = protectedPhases.enumerated().map { key("lru-phase-\($0.offset)") }
        for (index, phase) in protectedPhases.enumerated() {
            let session = registry.project(protectedKeys[index])
            let pending = run(source: 10 + index)
            pending.phase = phase
            session.turn = pending
        }
        // 再塞入一批空闲会话把上限撑爆。
        for index in 0..<10 { _ = registry.project(key("lru-phase-idle-\(index)")) }

        for (index, phase) in protectedPhases.enumerated() {
            XCTAssertTrue(registry.isCached(protectedKeys[index]), "\(phase) 不应被回收")
        }
        XCTAssertEqual(registry.cachedSessionCount, RunRegistry.idleSessionLimit, "只裁空闲会话，不超上限")
    }

    /// 3b) 终态 turn（completed/cancelled/failed/degraded）允许回收。
    func testTerminalTurnSessionsAreEvictable() {
        let registry = RunRegistry()
        let phases: [SessionRun.Phase] = [.completed, .cancelled, .failed, .degraded]
        let keys = phases.enumerated().map { key("lru-terminal-\($0.offset)") }
        for (index, phase) in phases.enumerated() {
            let session = registry.project(keys[index])
            let done = run(source: 20 + index)
            done.phase = phase
            session.turn = done
        }
        XCTAssertEqual(registry.cachedSessionCount, 4)

        registry.trimIdle(limit: 0)
        XCTAssertEqual(registry.cachedSessionCount, 0)
        for key in keys { XCTAssertFalse(registry.isCached(key)) }
    }

    /// 4) `keeping`（如当前选中键 / 有可恢复待发稿的键）优先于 LRU，不被回收。
    func testKeepingSetProtectsSessionsFromTrim() {
        let registry = RunRegistry()
        let keys = (1...8).map { key("lru-keep-\($0)") }
        for key in keys { _ = registry.project(key) }

        registry.trimIdle(limit: 3, keeping: [keys[0], keys[1]])

        XCTAssertEqual(registry.cachedSessionCount, 3)
        XCTAssertTrue(registry.isCached(keys[0]), "keeping 中的键必须保留")
        XCTAssertTrue(registry.isCached(keys[1]), "keeping 中的键必须保留")
        XCTAssertTrue(registry.isCached(keys[7]), "keeping 之外剩余的是最近使用的会话")
        for index in 2...6 { XCTAssertFalse(registry.isCached(keys[index])) }
    }

    /// 5) 被回收后再 `project` 会新建一个空 `SessionRuntime`，不复活旧消息数组。
    func testProjectAfterEvictionCreatesFreshRuntime() {
        let registry = RunRegistry()
        let target = key("lru-recreate-1")
        let original = registry.project(target)
        original.messages = [CopilotMessage(role: .user, content: "虚构历史")]

        registry.trimIdle(limit: 0)
        XCTAssertFalse(registry.isCached(target))

        let recreated = registry.project(target)
        XCTAssertFalse(recreated === original, "回收后必须重新创建运行时")
        XCTAssertTrue(recreated.messages.isEmpty)
        XCTAssertTrue(registry.isCached(target))
    }

    /// 6) `bind` 迁移键：旧键清掉、新键接管同一实例并刷新 LRU 位置。
    func testBindMigratesLRUTrackingToNewKey() {
        let registry = RunRegistry()
        let oldKey = DraftKey(account: account, destination: .local(UUID()), scope: .chat)
        let session = registry.project(oldKey)
        XCTAssertFalse(registry.isCached(oldKey), "未绑定本地稿不进入缓存")

        // 先占满 8 个空闲会话，再 bind：旧键不残留，新键按最近使用接管。
        let others = (2...9).map { key("lru-bound-\($0)") }
        for key in others { _ = registry.project(key) }
        let realKey = key("lru-bound-1")
        registry.bind(session, to: realKey)
        XCTAssertTrue(session.key == realKey)
        XCTAssertTrue(registry.isCached(realKey))
        XCTAssertFalse(registry.isCached(oldKey))

        // 再多一个会话时，超限淘汰的是最久未用的旧会话，而不是刚 bind 的新键。
        let tenth = key("lru-bound-10")
        _ = registry.project(tenth)
        XCTAssertTrue(registry.isCached(realKey), "bind 后的新键应记为最近使用")
        XCTAssertFalse(registry.isCached(others[0]), "最久未用的旧键先被淘汰")
        XCTAssertEqual(registry.cachedSessionCount, RunRegistry.idleSessionLimit)
    }

    /// 7) 未超上限时 `trimIdle` 不动任何实例（同一引用保留）。
    func testTrimDoesNothingWithinLimit() {
        let registry = RunRegistry()
        let keys = (1...RunRegistry.idleSessionLimit).map { key("lru-within-\($0)") }
        let sessions = keys.map { registry.project($0) }

        registry.trimIdle(limit: RunRegistry.idleSessionLimit)
        registry.trimIdle(limit: RunRegistry.idleSessionLimit, keeping: [keys[0]])

        XCTAssertEqual(registry.cachedSessionCount, RunRegistry.idleSessionLimit)
        for (index, key) in keys.enumerated() {
            XCTAssertTrue(registry.project(key) === sessions[index])
        }
    }

    /// 8) 回收只删 sessions/LRU 记账，不清 `TurnStatsLedger`（已完成轮次的 tok/s 统计保留）。
    func testTrimDoesNotForgetTurnStatsLedger() {
        let registry = RunRegistry()
        let target = key("lru-stats-1")
        let session = registry.project(target)
        let done = run(source: 30)
        registry.begin(done, in: session)
        done.phase = .completed
        registry.release(session, done)
        let bubbleID = done.bubbles[""]!

        registry.trimIdle(limit: 0)

        XCTAssertFalse(registry.isCached(target))
        XCTAssertNotNil(TurnStatsLedger.shared.stats(forBubbleID: bubbleID), "trim 不应清已完成轮次的统计")
        TurnStatsLedger.shared.forget(turnID: done.id)
    }
}
