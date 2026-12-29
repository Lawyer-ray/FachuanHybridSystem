import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// 侧栏 P1 性能回归（QUALITY §0 #6）：派生列表缓存只随输入变化重算、hover 不写父 `@State`、`AnyView` 拆除，
/// 以及 AUDIT P3-2 当前会话自动已读策略。
final class SessionListDerivedCacheTests: XCTestCase {
    // MARK: - 合成数据

    private func session(
        _ id: String,
        title: String = "",
        origin: String? = "chat",
        caseId: Int? = nil,
        contractId: Int? = nil,
        scopeName: String? = nil,
        taskState: String? = nil,
        updatedAt: String = "2026-12-20T10:00:00+08:00"
    ) -> AgentSession {
        AgentSession(
            sessionId: id, title: title, origin: origin,
            caseId: caseId, contractId: contractId, scopeName: scopeName,
            taskState: taskState, updatedAt: updatedAt
        )
    }

    private func key(
        sessions: [AgentSession],
        scopeOptions: [ScopeOption] = [],
        quickFilter: SessionQuickFilter = .recent,
        pinnedIDs: Set<String> = [],
        archivedIDs: Set<String> = [],
        pendingSessionIds: Set<String> = [],
        runningSessionIds: Set<String> = [],
        query: String = ""
    ) -> SessionListDerivedKey {
        SessionListDerivedKey(
            sessions: sessions,
            scopeOptions: scopeOptions,
            quickFilter: quickFilter,
            pinnedIDs: pinnedIDs,
            archivedIDs: archivedIDs,
            pendingSessionIds: pendingSessionIds,
            runningSessionIds: runningSessionIds,
            query: query
        )
    }

    // MARK: 1. 快照与直接计算同口径

    func testDerivedSnapshotMatchesDirectComputation() {
        let sessions = [
            session("chat-1", title: "劳动合同咨询", origin: "chat",
                    updatedAt: "2026-12-20T12:00:00+08:00"),
            session("contract-1", title: "采购合同审查", origin: "contract", contractId: 5,
                    scopeName: "某采购合同", updatedAt: "2026-12-20T11:00:00+08:00"),
            session("case-1", title: "诉讼方案", origin: "case", caseId: 10, contractId: 5,
                    scopeName: "张三诉李四案", updatedAt: "2026-12-20T10:00:00+08:00"),
            session("task-1", title: "后台任务", origin: "task", taskState: "running",
                    updatedAt: "2026-12-20T09:00:00+08:00"),
            session("archived-1", title: "旧会话归档", origin: "chat",
                    updatedAt: "2026-12-19T09:00:00+08:00"),
            session("pinned-1", title: "置顶会话", origin: "chat",
                    updatedAt: "2026-12-20T13:00:00+08:00"),
        ]
        let scopeOptions = [
            ScopeOption(id: "contract:5", kind: "contract", name: "某采购合同", contractId: 5),
            ScopeOption(id: "case:10", kind: "case", name: "张三诉李四案", contractId: 5),
        ]

        for quickFilter in SessionQuickFilter.allCases {
            for query in ["", "合同", "张三", "不存在"] {
                let input = key(
                    sessions: sessions,
                    scopeOptions: scopeOptions,
                    quickFilter: quickFilter,
                    pinnedIDs: ["pinned-1", "archived-1"],
                    archivedIDs: ["archived-1"],
                    pendingSessionIds: ["chat-1"],
                    runningSessionIds: ["task-1"],
                    query: query
                )
                let snapshot = SessionListDerivedSnapshot.compute(input)

                let expectedFiltered = SessionFilter.filter(
                    sessions,
                    quickFilter: quickFilter,
                    pinnedIDs: ["pinned-1", "archived-1"],
                    archivedIDs: ["archived-1"],
                    pendingSessionIds: ["chat-1"],
                    runningSessionIds: ["task-1"]
                )
                let expectedTree = SessionTreeBuilder.filter(
                    SessionTreeBuilder.build(sessions: expectedFiltered, scopeOptions: scopeOptions),
                    query: query
                )
                let expectedTimeGroups = SessionTimeGrouper.group(
                    SessionTimeGrouper.filter(expectedFiltered, scopeOptions: scopeOptions, query: query)
                )
                let expectedArchived = SessionFilter.archived(
                    sessions, archivedIDs: ["archived-1"], query: query
                )
                let expectedActiveCount = sessions.filter { $0.sessionId != "archived-1" }.count

                XCTAssertEqual(snapshot.key, input)
                XCTAssertEqual(snapshot.filtered, expectedFiltered, "quickFilter=\(quickFilter) query=\(query)")
                XCTAssertEqual(snapshot.tree, expectedTree, "quickFilter=\(quickFilter) query=\(query)")
                XCTAssertTrue(snapshot.timeGroups.isEmpty, "按项目时不计算时间分组")
                var byTime = input
                byTime.groupingMode = .byTime
                let timed = SessionListDerivedSnapshot.compute(byTime)
                XCTAssertTrue(timed.tree.isEmpty, "按时间时不创建项目树")
                XCTAssertEqual(timed.timeGroups, expectedTimeGroups, "quickFilter=\(quickFilter) query=\(query)")
                XCTAssertEqual(timed.archivedSessions, expectedArchived)
                XCTAssertEqual(timed.activeNonArchivedCount, expectedActiveCount)
                XCTAssertEqual(snapshot.archivedSessions, expectedArchived)
                XCTAssertEqual(snapshot.activeNonArchivedCount, expectedActiveCount)
            }
        }
    }

    // MARK: 2. 输入不变不重算；任一输入变化才重算

    func testDerivedCacheReusesSnapshotUntilAnyInputChanges() {
        let baseSessions = [
            session("a", title: "合同审查", origin: "contract", contractId: 5, scopeName: "项目A"),
            session("b", title: "通用咨询", origin: "chat"),
            session("archived", title: "归档", origin: "chat"),
        ]
        let baseOptions = [ScopeOption(id: "contract:5", kind: "contract", name: "项目A", contractId: 5)]
        let baseKey = key(
            sessions: baseSessions,
            scopeOptions: baseOptions,
            archivedIDs: ["archived"]
        )

        let cache = SessionListDerivedCache()
        XCTAssertNil(cache.cached(for: baseKey))
        XCTAssertEqual(cache.buildCount, 0)

        let first = cache.refresh(for: baseKey)
        XCTAssertEqual(cache.buildCount, 1)
        XCTAssertEqual(cache.cached(for: baseKey), first)

        // 重复刷新同键（模拟 hover / 折叠 / 焦点触发 body 重算）：不重算、不换快照。
        for _ in 0..<25 {
            let again = cache.refresh(for: baseKey)
            XCTAssertEqual(again, first)
        }
        XCTAssertEqual(cache.buildCount, 1, "输入不变时缓存必须直接命中，不再重跑 filter/build/group")

        // 逐项改动输入：每一项都必须让缓存失效并重算一次。
        var mutations: [(String, SessionListDerivedKey)] = []
        var changed = baseKey
        changed.sessions = baseSessions + [session("c", title: "新增", origin: "chat")]
        mutations.append(("sessions", changed))

        changed = baseKey
        changed.scopeOptions = baseOptions + [ScopeOption(id: "contract:6", kind: "contract", name: "项目B", contractId: 6)]
        mutations.append(("scopeOptions", changed))

        changed = baseKey
        changed.quickFilter = .pinned
        mutations.append(("quickFilter", changed))

        changed = baseKey
        changed.pinnedIDs = ["a"]
        mutations.append(("pinnedIDs", changed))

        changed = baseKey
        changed.archivedIDs = ["archived", "b"]
        mutations.append(("archivedIDs", changed))

        changed = baseKey
        changed.pendingSessionIds = ["a"]
        mutations.append(("pendingSessionIds", changed))

        changed = baseKey
        changed.runningSessionIds = ["b"]
        mutations.append(("runningSessionIds", changed))

        changed = baseKey
        changed.query = "项目A"
        mutations.append(("query", changed))

        changed = baseKey
        changed.groupingMode = .byTime
        mutations.append(("groupingMode", changed))

        for (name, nextKey) in mutations {
            XCTAssertNotEqual(nextKey, baseKey, "\(name) 必须纳入缓存键")
            XCTAssertNil(cache.cached(for: nextKey), "\(name) 变化后旧快照不得命中")
            let beforeCount = cache.buildCount
            let snapshot = cache.refresh(for: nextKey)
            XCTAssertEqual(cache.buildCount, beforeCount + 1, "\(name) 变化必须触发一次重算")
            XCTAssertEqual(snapshot.key, nextKey)
            XCTAssertEqual(snapshot, SessionListDerivedSnapshot.compute(nextKey), "\(name) 重算结果必须与直接计算一致")
        }
    }

    func testDerivedCacheFilterAndSearchResultsAreLiveAfterRefresh() {
        let sessions = [
            session("keep", title: "采购合同", origin: "contract", contractId: 5,
                    scopeName: "某采购合同", updatedAt: "2026-12-20T12:00:00+08:00"),
            session("drop", title: "无关会话", origin: "chat", updatedAt: "2026-12-20T11:00:00+08:00"),
        ]
        let cache = SessionListDerivedCache()
        var input = key(sessions: sessions)
        XCTAssertEqual(cache.refresh(for: input).filtered.map(\.sessionId), ["keep", "drop"])

        input.query = "采购"
        let searched = cache.refresh(for: input)
        XCTAssertEqual(searched.tree.flatMap { $0.sessions + $0.children.flatMap(\.sessions) }.map(\.sessionId), ["keep"])
        XCTAssertEqual(searched.archivedSessions, [])
        XCTAssertEqual(searched.activeNonArchivedCount, 2, "头部计数不受搜索影响")

        // 归档分区只按标题/归属名匹配查询词：清空查询后 drop 才出现在已归档分区，头部计数随之回落。
        input.archivedIDs = ["drop"]
        var archived = cache.refresh(for: input)
        XCTAssertEqual(archived.archivedSessions, [], "查询「采购」不命中已归档会话标题「无关会话」")
        XCTAssertEqual(archived.activeNonArchivedCount, 1)
        input.query = ""
        archived = cache.refresh(for: input)
        XCTAssertEqual(archived.tree.first { $0.kind == .contract }?.sessions.map(\.sessionId), ["keep"])
        XCTAssertEqual(archived.archivedSessions.map(\.sessionId), ["drop"])
    }

    func testTimeGroupingKeepsLocalDayBoundariesAndLegacyFormats() throws {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = try XCTUnwrap(TimeZone(secondsFromGMT: 8 * 3600))
        let now = try XCTUnwrap(calendar.date(from: DateComponents(year: 2026, month: 12, day: 24, hour: 12)))
        let rows = [
            session("midnight", updatedAt: "2026-12-23T16:00:00Z"),
            session("fraction", updatedAt: "2026-12-23T23:59:59.999999+08:00"),
            session("legacy", updatedAt: "Wed, 23 Dec 2026 14:00:00 GMT"),
            session("epoch", updatedAt: String(now.timeIntervalSince1970)),
            session("broken", updatedAt: "invalid"),
        ]
        let groups = SessionTimeGrouper.group(rows, now: now, calendar: calendar)
        XCTAssertEqual(groups.map(\.bucket), [.today, .yesterday, .earlier])
        XCTAssertEqual(Set(groups[0].sessions.map(\.sessionId)), ["midnight", "epoch"])
        XCTAssertEqual(Set(groups[1].sessions.map(\.sessionId)), ["fraction", "legacy"])
        XCTAssertEqual(groups[2].sessions.map(\.sessionId), ["broken"])
    }

    func testTimeGroupingSortsInstantsAcrossZonesAndKeepsSubmicrosecondBoundaries() throws {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = try XCTUnwrap(TimeZone(secondsFromGMT: 8 * 3600))
        let now = try XCTUnwrap(calendar.date(from: DateComponents(year: 2026, month: 12, day: 24, hour: 12)))
        let rows = [
            session("local", updatedAt: "2026-12-24T08:00:00+08:00"),
            session("utc", updatedAt: "2026-12-24T01:00:00Z"),
            session("epoch", updatedAt: String(now.timeIntervalSince1970)),
            session("nano", updatedAt: "2026-12-23T23:59:59.999999999+08:00"),
            session("badSecond", updatedAt: "2026-12-23T23:59:60+08:00"),
        ]
        let groups = SessionTimeGrouper.group(rows, now: now, calendar: calendar)
        XCTAssertEqual(groups.map(\.bucket), [.today, .yesterday, .earlier])
        XCTAssertEqual(groups.map { $0.sessions.map(\.sessionId) }, [["epoch", "utc", "local"], ["nano"], ["badSecond"]])
    }

    func testTimeGroupingCacheExpiresAtLocalMidnight() throws {
        let calendar = Calendar.current
        let day = calendar.startOfDay(for: Date(timeIntervalSince1970: 1_798_000_000))
        let tomorrow = try XCTUnwrap(calendar.date(byAdding: .day, value: 1, to: day))
        let cache = SessionListDerivedCache()
        var input = key(sessions: [session("recent", updatedAt: String(day.timeIntervalSince1970 + 3600))])
        input.groupingMode = .byTime
        input.groupingDay = day
        XCTAssertEqual(cache.refresh(for: input).timeGroups.map(\.bucket), [.today])
        XCTAssertEqual(cache.refresh(for: input).timeGroups.map(\.bucket), [.today])
        XCTAssertEqual(cache.buildCount, 1)
        input.groupingDay = tomorrow
        XCTAssertNil(cache.cached(for: input))
        XCTAssertEqual(cache.refresh(for: input).timeGroups.map(\.bucket), [.yesterday])
        XCTAssertEqual(cache.buildCount, 2)
    }

    // MARK: 3. AUDIT P3-2：当前会话自动已读策略

    func testReadPolicyAutoMarksOnlyWhenCurrentSessionUpdatedAtChangedWhileActivelyViewed() {
        let old = [
            session("current", title: "当前会话", updatedAt: "2026-12-20T10:00:00+08:00"),
            session("other", title: "其它会话", updatedAt: "2026-12-20T09:00:00+08:00"),
        ]
        let currentAdvanced = [
            session("current", title: "当前会话", updatedAt: "2026-12-20T10:05:00+08:00"),
            session("other", title: "其它会话", updatedAt: "2026-12-20T09:00:00+08:00"),
        ]
        let otherAdvanced = [
            session("current", title: "当前会话", updatedAt: "2026-12-20T10:00:00+08:00"),
            session("other", title: "其它会话", updatedAt: "2026-12-20T09:05:00+08:00"),
        ]

        // 正看着 Bot 标签且应用在前台：当前会话自己的 updatedAt 变化 → 标已读（正在看新回答）。
        XCTAssertTrue(SessionListReadPolicy.shouldAutoMarkCurrentRead(
            currentSessionId: "current", oldSessions: old, newSessions: currentAdvanced, isViewingActive: true
        ))
        // 只是列表轮询 / 其它会话更新 → 不写已读状态，其它会话仍能保留未读标记。
        XCTAssertFalse(SessionListReadPolicy.shouldAutoMarkCurrentRead(
            currentSessionId: "current", oldSessions: old, newSessions: old, isViewingActive: true
        ))
        XCTAssertFalse(SessionListReadPolicy.shouldAutoMarkCurrentRead(
            currentSessionId: "current", oldSessions: old, newSessions: otherAdvanced, isViewingActive: true
        ))
        // 切到 Web 标签 / 应用在后台：当前会话在后台更新回答 → 不无脑标已读，回来切走仍能看到未读点。
        XCTAssertFalse(SessionListReadPolicy.shouldAutoMarkCurrentRead(
            currentSessionId: "current", oldSessions: old, newSessions: currentAdvanced, isViewingActive: false
        ))
        // 没有当前会话 / 当前会话被删 → 不标已读。
        XCTAssertFalse(SessionListReadPolicy.shouldAutoMarkCurrentRead(
            currentSessionId: nil, oldSessions: old, newSessions: currentAdvanced, isViewingActive: true
        ))
        XCTAssertFalse(SessionListReadPolicy.shouldAutoMarkCurrentRead(
            currentSessionId: "current", oldSessions: old, newSessions: [otherAdvanced[1]], isViewingActive: true
        ))
        // 新出现当前会话（首帧/新建绑定）：旧列表没有该 ID → updatedAt 视为变化，活跃时标已读。
        XCTAssertTrue(SessionListReadPolicy.shouldAutoMarkCurrentRead(
            currentSessionId: "current", oldSessions: [], newSessions: old, isViewingActive: true
        ))
    }

    // MARK: 4. 结构守卫：hover 不写父 @State、AnyView 已拆除

    private var uiDir: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent() // FachuanKitTests
            .deletingLastPathComponent() // Tests
            .deletingLastPathComponent() // FachuanKit
            .deletingLastPathComponent() // apple
            .appendingPathComponent("FachuanKit/Sources/FachuanKitUI")
    }

    private func source(_ file: String) throws -> String {
        try String(contentsOf: uiDir.appendingPathComponent(file), encoding: .utf8)
    }

    func testSidebarHoverStateIsRowLocalAndParentHasNoHoverState() throws {
        let listView = try source("SessionListView.swift")
        XCTAssertFalse(listView.contains("hoveredSessionId"), "行 hover 不得再写父 SessionListView 的 @State")
        XCTAssertFalse(listView.contains("hoveredGroupId"), "组头 hover 不得再写父 SessionListView 的 @State")
        XCTAssertFalse(listView.contains("hoveredGroupToggle"), "分组切换 hover 不得再写父 @State")
        XCTAssertTrue(listView.contains("SessionListDerivedCache"), "派生列表必须走缓存")

        let row = try source("SessionSidebarRow.swift")
        XCTAssertFalse(row.contains("onHoverChanged"), "行不再回调父视图写 hover 状态")
        XCTAssertTrue(row.contains("@State private var isHovered = false"), "行/组头 hover 态自持")

        let controls = try source("SessionListView+Controls.swift")
        XCTAssertFalse(controls.contains("hoveredGroupToggle"))
    }

    func testSidebarProjectTreeHasNoAnyViewWrapper() throws {
        let list = try source("SessionListView+List.swift")
        XCTAssertFalse(list.contains("AnyView"), "projectGroupView 不得再包 AnyView")
        XCTAssertTrue(list.contains("SessionProjectGroupNodeView"), "递归项目树用具体 View 类型承接")
    }
}
