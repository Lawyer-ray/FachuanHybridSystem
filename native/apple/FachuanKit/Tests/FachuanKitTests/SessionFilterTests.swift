import XCTest
@testable import FachuanKit

/// 会话导航与命令面板的纯函数契约：快捷筛选、本机置顶/归档/已读、命令面板中文过滤分组。
final class SessionFilterTests: XCTestCase {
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

    // MARK: 1. 筛选不改归属、不复制

    func testFilterKeepsOriginalSessionValuesAndOwnership() {
        let chat = session("c1", title: "通用咨询", origin: "chat")
        let contract = session("m1", title: "合同会话", origin: "contract",
                               contractId: 5, scopeName: "某委托合同")
        let caseSession = session("k1", title: "案件会话", origin: "case",
                                  caseId: 10, contractId: 5, scopeName: "张三诉李四案")
        let sessions = [chat, contract, caseSession]

        let pinned = SessionFilter.filter(sessions, quickFilter: .pinned, pinnedIDs: ["m1", "k1"])
        XCTAssertEqual(pinned.map(\.sessionId), ["m1", "k1"])
        // 返回的是原会话值：归属、标题、时间均未被改写，也没有复制出新 ID。
        XCTAssertEqual(pinned[0], contract)
        XCTAssertEqual(pinned[1], caseSession)
        XCTAssertEqual(Set(pinned.map(\.sessionId)).count, pinned.count)
        XCTAssertTrue(pinned.allSatisfy { row in sessions.contains(where: { $0 == row }) })

        // 用筛选结果建树，案件仍挂在原合同组下，通用对话仍是聊天组。
        let tree = SessionTreeBuilder.build(sessions: pinned, scopeOptions: [
            ScopeOption(id: "contract:5", kind: "contract", name: "某委托合同", contractId: 5),
            ScopeOption(id: "case:10", kind: "case", name: "张三诉李四案", contractId: 5),
        ])
        XCTAssertEqual(tree.map(\.kind), [.contract])
        XCTAssertEqual(tree.first?.sessions.map(\.sessionId), ["m1"])
        XCTAssertEqual(tree.first?.children.first?.sessions.map(\.sessionId), ["k1"])
        XCTAssertEqual(tree.first?.children.first?.refId, 10)

        let pending = SessionFilter.filter(sessions, quickFilter: .pending, pendingSessionIds: ["c1"])
        XCTAssertEqual(pending, [chat])
        XCTAssertEqual(pending.first?.origin, "chat")
        XCTAssertEqual(pending.first?.caseId, nil)
    }

    // MARK: 2. 置顶仅本机、按账号隔离

    func testPinnedStateIsLocalPerAccountAndDoesNotMutateSessions() {
        let suiteName = "SessionFilterTests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let rows = [session("s1", title: "甲"), session("s2", title: "乙")]
        let pinnedState = SessionFilter.togglingPinned("s1", in: SessionLocalState())
        XCTAssertEqual(pinnedState.pinnedIDs, ["s1"])

        SessionLocalStore(accountKey: "alice", defaults: defaults).save(pinnedState) // pragma: allowlist secret
        let alice = SessionLocalStore(accountKey: "alice", defaults: defaults).load() // pragma: allowlist secret
        let bob = SessionLocalStore(accountKey: "bob", defaults: defaults).load()
        XCTAssertEqual(alice.pinnedIDs, ["s1"])
        XCTAssertTrue(bob.pinnedIDs.isEmpty, "置顶只存在本机且按账号隔离，不跨登录泄漏")

        let aliceFiltered = SessionFilter.filter(rows, quickFilter: .pinned, pinnedIDs: alice.pinnedIDs)
        XCTAssertEqual(aliceFiltered.map(\.sessionId), ["s1"])
        XCTAssertEqual(aliceFiltered.first, rows[0], "置顶筛选不修改会话本身")
        XCTAssertTrue(SessionFilter.filter(rows, quickFilter: .pinned, pinnedIDs: bob.pinnedIDs).isEmpty)

        let unpinned = SessionFilter.togglingPinned("s1", in: alice)
        XCTAssertTrue(unpinned.pinnedIDs.isEmpty)
        XCTAssertEqual(rows.map(\.sessionId), ["s1", "s2"])
    }

    // MARK: 3. 归档是可折叠分区而非删除

    func testArchivedSessionMovesToCollapsibleSectionWithoutDeleting() {
        let a = session("a", title: "旧案归档", updatedAt: "2026-12-19T09:00:00+08:00")
        let b = session("b", title: "当前会话", updatedAt: "2026-12-20T09:00:00+08:00")
        let rows = [a, b]

        let state = SessionFilter.togglingArchived("a", in: SessionLocalState())
        XCTAssertEqual(state.archivedIDs, ["a"])

        let recent = SessionFilter.filter(rows, quickFilter: .recent, archivedIDs: state.archivedIDs)
        XCTAssertEqual(recent.map(\.sessionId), ["b"])
        let archived = SessionFilter.archived(rows, archivedIDs: state.archivedIDs)
        XCTAssertEqual(archived.map(\.sessionId), ["a"])
        XCTAssertEqual(archived.first, a, "归档只是分区，原会话内容不变")
        XCTAssertEqual(rows.map(\.sessionId), ["a", "b"], "归档不删除输入里的会话")
        XCTAssertEqual(SessionFilter.archived(rows, archivedIDs: state.archivedIDs, query: "不存在"), [])

        let restored = SessionFilter.togglingArchived("a", in: state)
        XCTAssertTrue(restored.archivedIDs.isEmpty)
        XCTAssertEqual(SessionFilter.filter(rows, quickFilter: .recent, archivedIDs: restored.archivedIDs).map(\.sessionId),
                       ["a", "b"])
    }

    // MARK: 4. 待处理 / 运行中过滤

    func testPendingAndRunningFiltersUseTaskStateOrInjectedIDs() {
        let queued = session("queued", taskState: "queued")
        let pendingInjected = session("pending-param", taskState: "succeeded")
        let running = session("running", taskState: " Running ")
        let runningInjected = session("running-param", taskState: nil)
        let done = session("done", taskState: "succeeded")
        let archivedPending = session("archived-pending", taskState: "queued")
        let rows = [queued, pendingInjected, running, runningInjected, done, archivedPending]

        let pending = SessionFilter.filter(
            rows, quickFilter: .pending,
            archivedIDs: ["archived-pending"],
            pendingSessionIds: ["pending-param"]
        )
        XCTAssertEqual(pending.map(\.sessionId), ["queued", "pending-param"])

        let runningRows = SessionFilter.filter(
            rows, quickFilter: .running,
            archivedIDs: ["archived-pending"],
            runningSessionIds: ["running-param"]
        )
        XCTAssertEqual(runningRows.map(\.sessionId), ["running", "running-param"])
        XCTAssertFalse(runningRows.contains(where: { $0.sessionId == "done" }))
        XCTAssertTrue(SessionFilter.isPending(session("waiting", taskState: "awaiting_approval")))
        XCTAssertFalse(SessionFilter.isPending(done))
        XCTAssertFalse(SessionFilter.isRunning(done))
    }

    func testRowStatusPriorityAndNormalization() {
        XCTAssertEqual(
            SessionFilter.rowStatus(for: session("a", taskState: nil), runningSessionIds: ["a"]),
            .running
        )
        XCTAssertEqual(
            SessionFilter.rowStatus(for: session("b", taskState: "succeeded"), pendingSessionIds: ["b"]),
            .pending
        )
        XCTAssertEqual(SessionFilter.rowStatus(for: session("c", taskState: "awaiting_approval")), .pending)
        XCTAssertEqual(SessionFilter.rowStatus(for: session("d", taskState: " Running ")), .running)
        XCTAssertEqual(SessionFilter.rowStatus(for: session("g", taskState: "queued")), .pending)
        XCTAssertEqual(
            SessionFilter.rowStatus(
                for: session("e", taskState: nil),
                pendingSessionIds: ["e"],
                runningSessionIds: ["e"]
            ),
            .pending,
            "同时命中时待处理优先：审批/提问等待时流仍活跃，必须先让用户看见待处理"
        )
        XCTAssertNil(SessionFilter.rowStatus(for: session("f", taskState: "succeeded")))
        XCTAssertEqual(SessionRowStatus.running.label, "运行中")
        XCTAssertEqual(SessionRowStatus.pending.label, "待处理")
        XCTAssertEqual(SessionRowStatus.running.systemImage, "play.circle")
        XCTAssertEqual(SessionRowStatus.pending.systemImage, "bell.badge")
    }

    func testCommandPaletteAndQuickFilterShareStatusPriority() {
        let both = session("both", title: "等待审批的会话", origin: nil, taskState: "running",
                           updatedAt: "2026-12-20T12:00:00+08:00")
        let runningOnly = session("run", title: "正在生成的会话", origin: nil, taskState: "running",
                                  updatedAt: "2026-12-20T11:00:00+08:00")
        let rows = [both, runningOnly]
        let pendingIds: Set<String> = ["both"]
        let runningIds: Set<String> = ["both", "run"]

        // 快捷筛选：同时命中只归「待处理」，两档互斥、计数不重复。
        XCTAssertEqual(
            SessionFilter.filter(rows, quickFilter: .pending,
                                 pendingSessionIds: pendingIds, runningSessionIds: runningIds)
                .map(\.sessionId),
            ["both"]
        )
        XCTAssertEqual(
            SessionFilter.filter(rows, quickFilter: .running,
                                 pendingSessionIds: pendingIds, runningSessionIds: runningIds)
                .map(\.sessionId),
            ["run"],
            "同时命中时只归入待处理，运行中筛选与计数不重复"
        )

        // 快捷筛选计数（侧栏筛选条 / quickFilterCounts）与 filter 同口径：
        // 同时命中者只计「待处理」，不在「待处理」「运行中」两档重复计数。
        let counts = SessionFilter.quickFilterCounts(
            rows, pendingSessionIds: pendingIds, runningSessionIds: runningIds
        )
        XCTAssertEqual(counts[.pending], 1)
        XCTAssertEqual(counts[.running], 1, "同时命中者只归待处理：运行中计数不再包含 both")
        XCTAssertEqual(counts[.recent], 2)

        // 命令面板：副标题/图标/搜索词都取同一个 rowStatus，优先级与行内一致。
        let sections = SessionFilter.commandSections(
            sessions: rows, scopeOptions: [], selectedScope: .chat,
            pendingSessionIds: pendingIds, runningSessionIds: runningIds, query: ""
        )
        let items = sections.first { $0.group == .pending }?.items ?? []
        XCTAssertEqual(items.map(\.title), ["等待审批的会话", "正在生成的会话"])
        XCTAssertEqual(items.first?.subtitle, "待处理")
        XCTAssertEqual(items.first?.systemImage, "bell.badge")
        XCTAssertEqual(items.last?.subtitle, "运行中")
        XCTAssertEqual(items.last?.systemImage, "play.circle")
        XCTAssertEqual(SessionCommandGroup.pending.title, "待处理与运行中")

        // 搜索词只看当前显示的状态词：同时命中者显示「待处理」，不再以「运行中」命中。
        let runningQuery = SessionFilter.commandSections(
            sessions: rows, scopeOptions: [], selectedScope: .chat,
            pendingSessionIds: pendingIds, runningSessionIds: runningIds, query: "运行中"
        )
        XCTAssertEqual(runningQuery.first { $0.group == .pending }?.items.map(\.title), ["正在生成的会话"])
    }

    // MARK: 5. 命令面板：中文过滤 + 分组（无破坏性动作）

    func testCommandPaletteChineseFilterGroupingAndNoDestructiveActions() {
        let recent = session("r1", title: "劳动争议仲裁咨询", updatedAt: "2026-12-20T12:00:00+08:00")
        let contractSession = session("r2", title: "合同审查要点", origin: "contract",
                                      contractId: 5, scopeName: "某建设工程合同",
                                      updatedAt: "2026-12-20T11:00:00+08:00")
        let pendingReview = session("p1", title: "等待审批的保全申请", taskState: "queued",
                                    updatedAt: "2026-12-20T10:00:00+08:00")
        let archived = session("archived", title: "已归档劳动争议", updatedAt: "2026-12-20T13:00:00+08:00")
        let rows = [recent, contractSession, pendingReview, archived]
        let options = [
            ScopeOption(id: "contract:5", kind: "contract", name: "某建设工程合同", contractId: 5),
            ScopeOption(id: "case:10", kind: "case", name: "张三诉李四借款案", contractId: 5),
        ]
        let selectedScope = SessionScope(kind: .caseGroup, refId: 10, title: "张三诉李四借款案")

        let all = SessionFilter.commandSections(
            sessions: rows, scopeOptions: options, selectedScope: selectedScope,
            pendingSessionIds: ["p1"], archivedIDs: ["archived"], query: "",
            includeOpenMaterials: true
        )
        XCTAssertEqual(all.map(\.group), [.recentSessions, .scopes, .pending, .actions])
        XCTAssertEqual(all.first?.items.map(\.title),
                       ["劳动争议仲裁咨询", "合同审查要点", "等待审批的保全申请"],
                       "最近会话按 updatedAt 倒序且排除归档")
        // 归属选项按名称 localizedCaseInsensitiveCompare 排序：中文 collation 结果随系统
        // locale 变化（en-US 与 zh-CN 不同），用同一比较器推期望顺序，避免把 CI locale 钉死。
        let expectedScopes = ["某建设工程合同", "张三诉李四借款案"]
            .sorted { $0.localizedCaseInsensitiveCompare($1) == .orderedAscending }
        XCTAssertEqual(all.first { $0.group == .scopes }?.items.map(\.title), expectedScopes)
        let actionItems = all.first { $0.group == .actions }?.items ?? []
        XCTAssertEqual(actionItems.compactMap { item -> SessionCommandAction? in
            if case .action(let action) = item.target { return action }
            return nil
        }, [.newSessionInScope, .openTaskCenter, .openMaterials])
        XCTAssertFalse(actionItems.contains { $0.title.contains("审批") || $0.title.contains("删除") || $0.title.contains("写回") },
                       "命令面板不提供审批 / 删除 / 写回动作")

        let labor = SessionFilter.commandSections(
            sessions: rows, scopeOptions: options, selectedScope: selectedScope,
            pendingSessionIds: ["p1"], archivedIDs: ["archived"], query: "劳动"
        )
        XCTAssertEqual(labor.map(\.group), [.recentSessions])
        XCTAssertEqual(labor.first?.items.map(\.title), ["劳动争议仲裁咨询"])

        let scopeHit = SessionFilter.commandSections(
            sessions: rows, scopeOptions: options, selectedScope: selectedScope,
            pendingSessionIds: ["p1"], archivedIDs: ["archived"], query: "借款"
        )
        XCTAssertEqual(scopeHit.map(\.group), [.scopes])
        XCTAssertEqual(scopeHit.first?.items.first?.title, "张三诉李四借款案")
        if case .scope(let option)? = scopeHit.first?.items.first?.target {
            XCTAssertEqual(option.id, "case:10")
            XCTAssertEqual(SessionFilter.scope(from: option)?.kind, .caseGroup)
            XCTAssertEqual(SessionFilter.scope(from: option)?.refId, 10)
        } else {
            XCTFail("案件结果应携带归属 ScopeOption")
        }

        let multiToken = SessionFilter.commandSections(
            sessions: rows, scopeOptions: options, selectedScope: selectedScope,
            archivedIDs: ["archived"], query: "工程 合同"
        )
        XCTAssertEqual(multiToken.map(\.group), [.recentSessions, .scopes])
        XCTAssertEqual(multiToken.first { $0.group == .scopes }?.items.map(\.title), ["某建设工程合同"])

        let actionHit = SessionFilter.commandSections(
            sessions: rows, scopeOptions: options, selectedScope: selectedScope,
            archivedIDs: ["archived"], query: "任务中心"
        )
        XCTAssertEqual(actionHit.map(\.group), [.actions])
        XCTAssertEqual(actionHit.first?.items.map(\.title), ["打开任务中心"])

        let pendingHit = SessionFilter.commandSections(
            sessions: rows, scopeOptions: options, selectedScope: selectedScope,
            pendingSessionIds: ["p1"], archivedIDs: ["archived"], query: "待处理"
        )
        // 查询「待处理」也会命中动作「打开任务中心」（副标题含“查看待处理与后台运行任务”），
        // 但待处理分组必须在前，且命中项是待处理会话。
        XCTAssertEqual(pendingHit.first?.group, SessionCommandGroup.pending)
        XCTAssertEqual(pendingHit.first?.items.first?.title, "等待审批的保全申请")
        XCTAssertTrue(pendingHit.first?.items.first?.subtitle.contains("待处理") == true)
        let pendingActions = pendingHit.flatMap(\.items).filter {
            if case .action = $0.target { return true }
            return false
        }
        let allowedTitles: Set<String> = ["新建本案会话", "打开任务中心", "打开本案材料"]
        XCTAssertTrue(pendingActions.allSatisfy { allowedTitles.contains($0.title) },
                      "命令面板动作只含新建/任务中心/材料，不含审批/删除/写回")
    }

    // MARK: 6. 未读只按会话时间戳，不随轮询次数变化

    func testUnreadUsesSessionTimestampNotPollingCount() {
        let original = session("s1", title: "会话", updatedAt: "2026-12-20T10:00:00+08:00")
        var state = SessionLocalState()

        XCTAssertFalse(SessionFilter.isUnread(original, lastReadUpdatedAt: state.lastReadUpdatedAt),
                       "没有本机已读记录时不凭轮询标未读")
        state = SessionFilter.markingRead(original, in: state)
        XCTAssertEqual(state.lastReadUpdatedAt, ["s1": "2026-12-20T10:00:00+08:00"])
        XCTAssertFalse(SessionFilter.isUnread(original, lastReadUpdatedAt: state.lastReadUpdatedAt))

        // 反复轮询（同一 updatedAt 多次到达）不改变未读状态，也不累计任何次数。
        let beforePolling = state
        for _ in 0..<50 {
            state = SessionFilter.markingRead(original, in: state)
            XCTAssertFalse(SessionFilter.isUnread(original, lastReadUpdatedAt: state.lastReadUpdatedAt))
        }
        XCTAssertEqual(state, beforePolling)

        // 会话产生新更新后才变为未读；重复观察不会让状态漂移。
        let newer = session("s1", title: "会话", updatedAt: "2026-12-20T10:05:00+08:00")
        for _ in 0..<20 {
            XCTAssertTrue(SessionFilter.isUnread(newer, lastReadUpdatedAt: state.lastReadUpdatedAt))
        }
        state = SessionFilter.markingRead(newer, in: state)
        XCTAssertFalse(SessionFilter.isUnread(newer, lastReadUpdatedAt: state.lastReadUpdatedAt))

        // 晚到的旧时间戳不回退已读进度。
        let stale = session("s1", title: "会话", updatedAt: "2026-12-20T10:02:00+08:00")
        let afterStale = SessionFilter.markingRead(stale, in: state)
        XCTAssertEqual(afterStale.lastReadUpdatedAt["s1"], "2026-12-20T10:05:00+08:00")

        // 其他会话 ID 不复用 s1 的已读时间戳。
        let other = session("s2", title: "会话二", updatedAt: "2026-12-20T10:00:00+08:00")
        XCTAssertFalse(SessionFilter.isUnread(other, lastReadUpdatedAt: state.lastReadUpdatedAt))
        XCTAssertNil(state.lastReadUpdatedAt["s2"])
    }

    // MARK: 快捷筛选计数：一次遍历，口径与 filter 一致

    func testQuickFilterCountsMatchFilterForEveryFilter() {
        let rows = [
            session("c1", title: "通用咨询"),
            session("m1", title: "合同会话", origin: "contract", contractId: 5),
            session("p1", title: "等待审批", taskState: "awaiting_approval"),
            session("r1", title: "运行中", taskState: "running"),
            session("r2", title: "运行中（参数）", taskState: "running"),
            session("archived", title: "已归档"),
        ]
        let pinned: Set<String> = ["m1", "archived"]
        let archived: Set<String> = ["archived"]
        let pending: Set<String> = ["c1"]
        let running: Set<String> = ["r1"]

        let counts = SessionFilter.quickFilterCounts(
            rows, pinnedIDs: pinned, archivedIDs: archived,
            pendingSessionIds: pending, runningSessionIds: running
        )
        for filter in SessionQuickFilter.allCases {
            let expected = SessionFilter.filter(
                rows, quickFilter: filter, pinnedIDs: pinned, archivedIDs: archived,
                pendingSessionIds: pending, runningSessionIds: running
            ).count
            XCTAssertEqual(counts[filter], expected, "计数必须与 filter 同口径：\(filter.rawValue)")
        }
        XCTAssertEqual(counts[.recent], 5, "已归档会话不计入任何快捷筛选")
        XCTAssertEqual(counts[.pinned], 1, "已归档的置顶会话不计入置顶")
        XCTAssertEqual(counts[.pending], 2, "任务状态命中与 ID 命中都计入待处理")
        XCTAssertEqual(counts[.running], 2)
    }

    func testQuickFilterCountsEmptySessionsReturnZeroForAllFilters() {
        let counts = SessionFilter.quickFilterCounts([])
        XCTAssertEqual(SessionQuickFilter.allCases.map { counts[$0] ?? -1 }, [0, 0, 0, 0])
    }

    // MARK: 7. 兜底通知按窗口令牌过滤

    func testWindowNotificationMatchesOnlyTargetToken() {
        let tokenA = UUID()
        let tokenB = UUID()
        XCTAssertTrue(SessionWindowNotification.matches(notificationObject: tokenA, windowToken: tokenA))
        XCTAssertFalse(SessionWindowNotification.matches(notificationObject: tokenB, windowToken: tokenA))
        XCTAssertFalse(SessionWindowNotification.matches(notificationObject: nil, windowToken: tokenA))
        XCTAssertFalse(SessionWindowNotification.matches(notificationObject: tokenA, windowToken: nil))
        XCTAssertTrue(SessionWindowNotification.matches(
            notificationObject: nil,
            userInfo: [SessionWindowNotification.windowTokenKey: tokenA.uuidString],
            windowToken: tokenA
        ))
        XCTAssertFalse(SessionWindowNotification.matches(
            notificationObject: nil,
            userInfo: [SessionWindowNotification.windowTokenKey: tokenB.uuidString],
            windowToken: tokenA
        ))
    }

    // MARK: 7b. 双门控：窗口令牌 && 所在标签激活

    func testWindowNotificationShouldHandleRequiresActiveAndMatchingToken() {
        let tokenA = UUID()
        let tokenB = UUID()
        let cases: [(object: Any?, userInfo: [AnyHashable: Any]?, windowToken: UUID?,
                     isActive: Bool, allowUntargeted: Bool, expected: Bool)] = [
            (tokenA, nil, tokenA, true, false, true),
            (tokenA, nil, tokenA, false, false, false),
            (tokenB, nil, tokenA, true, false, false),
            (nil, [SessionWindowNotification.windowTokenKey: tokenA.uuidString], tokenA, true, false, true),
            (nil, nil, nil, true, false, false),
            (nil, nil, nil, true, true, true),
            (nil, nil, nil, false, true, false)
        ]
        for item in cases {
            XCTAssertEqual(
                SessionWindowNotification.shouldHandle(
                    notificationObject: item.object, userInfo: item.userInfo,
                    windowToken: item.windowToken, isActive: item.isActive,
                    allowUntargeted: item.allowUntargeted
                ),
                item.expected,
                "token=\(String(describing: item.windowToken)) active=\(item.isActive) "
                    + "allowUntargeted=\(item.allowUntargeted)"
            )
        }
    }

    // MARK: 8. 分组「显示更多 / 收起」

    func testGroupFoldShowsLimitAndKeepsCollapseExit() {
        let rows = (1...10).map { session("s\($0)", title: "会话\($0)") }

        let collapsed = SessionFilter.foldingGroup(rows, expanded: false, limit: 8)
        XCTAssertEqual(collapsed.visible.map(\.sessionId), (1...8).map { "s\($0)" })
        XCTAssertEqual(collapsed.hiddenCount, 2)
        XCTAssertTrue(collapsed.isOverflowing)

        let expanded = SessionFilter.foldingGroup(rows, expanded: true, limit: 8)
        XCTAssertEqual(expanded.visible.map(\.sessionId), rows.map(\.sessionId))
        XCTAssertEqual(expanded.hiddenCount, 0)
        XCTAssertTrue(expanded.isOverflowing, "展开后保留「收起」出口")

        // 搜索态强制全展开，但不改调用方的 expanded 状态；视图用 !isSearching 抑制「收起」。
        let searching = SessionFilter.foldingGroup(rows, expanded: false, isSearching: true, limit: 8)
        XCTAssertEqual(searching.visible.count, 10)
        XCTAssertEqual(searching.hiddenCount, 0)
        XCTAssertTrue(searching.isOverflowing)

        let small = SessionFilter.foldingGroup(Array(rows.prefix(8)), expanded: false, limit: 8)
        XCTAssertEqual(small.visible.count, 8)
        XCTAssertEqual(small.hiddenCount, 0)
        XCTAssertFalse(small.isOverflowing, "未超过上限的组不出现展开/收起按钮")
    }

    func testGroupExpansionStoreIsLocalPerAccountAndCleansUp() {
        let suiteName = "SessionFilterTests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let storeA = SessionGroupExpansionStore(accountKey: "alice", defaults: defaults) // pragma: allowlist secret
        let storeB = SessionGroupExpansionStore(accountKey: "bob", defaults: defaults)
        storeA.save(["contract:5", "case:10"])

        XCTAssertEqual(storeA.load(), ["contract:5", "case:10"])
        XCTAssertTrue(storeB.load().isEmpty, "展开状态按账号隔离，不跨登录泄漏")

        storeA.save([])
        XCTAssertTrue(storeA.load().isEmpty)
        XCTAssertNil(defaults.object(forKey: storeA.storageKey), "全部收起后移除 key，不残留空数组")

        XCTAssertNotEqual(storeA.storageKey,
                          SessionLocalStore(accountKey: "alice", defaults: defaults).storageKey, // pragma: allowlist secret
                          "展开状态用独立 key，不改动 SessionLocalState 的 Codable 形状")
    }
}
