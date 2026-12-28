import Foundation
import XCTest
import FachuanKit

/// QUALITY §0 #5（P1）回归：`CopilotScreen` 每 body 投影收敛的纯逻辑契约。
///
/// 钉住四件事：
/// 1. `SessionStatusSnapshot.compute` 与旧 `CopilotScreen.sessionStatusIDs()` 逐行同口径
///    （activeStreaming → 可行动待办 → verified 任务 → 会话任务态 → 待处理优先互斥）；
/// 2. `SessionStatusCache` 同键命中不重算、输入键任一变化必须重算且结果立刻更新；
/// 3. `ReviewResolutionKey` 对消息身份 / 轮次 / 栏字段敏感，但对流式正文（content/thinking）不敏感；
/// 4. `ReviewResolutionCache` 同键不重算，且 `CopilotScreen.resolveReviewScope` 仍产出
///    与既有权威映射同口径的 ready / blocked 结果。
///
/// 标 `@MainActor`：`CopilotScreen` 是 SwiftUI `View`，其 static 成员在 Xcode 16.4 SDK 上
/// 被视为 main-actor-isolated，测试必须在主 actor 上调用。
@MainActor
final class MacR2CopilotScreenProjectionTests: XCTestCase {

    // MARK: - Helpers

    private func session(
        _ id: String,
        taskState: String? = nil,
        updatedAt: String = "2026-12-27T00:00:00Z"
    ) -> AgentSession {
        AgentSession(sessionId: id, title: id, taskState: taskState, updatedAt: updatedAt)
    }

    private func pendingIndex(_ build: (inout PendingIndex) -> Void) -> PendingIndex {
        var index = PendingIndex(accountID: "acct")
        build(&index)
        return index
    }

    private func reviewKey(
        sessionId: String = "S-1",
        windowComplete: Bool = true,
        selectedBackend: String? = "pi",
        selectedAgents: [String] = [],
        maxLanes: Int? = 3,
        messages: [CopilotMessage]
    ) -> ReviewResolutionKey {
        ReviewResolutionKey(
            sessionId: sessionId,
            windowComplete: windowComplete,
            selectedBackend: selectedBackend,
            selectedAgents: selectedAgents,
            maxLanes: maxLanes,
            messageCount: messages.count,
            messagesSignature: ReviewResolutionKey.messagesSignature(messages)
        )
    }

    // MARK: - 1. SessionStatusSnapshot.compute 与旧扫描同口径

    func testSessionStatusSnapshotAggregatesAllSourcesWithPendingPrecedence() {
        // 会话自带任务态：queued → pending、running → running、succeeded → 无。
        let sessions = [
            session("S-queued", taskState: "queued"),
            session("S-waiting", taskState: "awaiting_approval"),
            session("S-running", taskState: "running"),
            session("S-done", taskState: "succeeded"),
            session("S-stream", taskState: nil),
        ]
        // activeStreaming 里含一个同时 pending 的会话（S-waiting）→ 最终只能留在 pending。
        let activeStreaming: Set<String> = ["S-stream", "S-waiting"]

        // pending entries：S-a 可行动 → pending；S-unverified 未确认归属 → 忽略；
        // S-stale 已过期（createdAt 远早于 now）→ 忽略。
        let now = Date(timeIntervalSince1970: 1_800_000_000)
        let index = pendingIndex { index in
            index.ingestSSEApproval(
                PendingApproval(approvalId: "A-1", sessionId: "S-a", toolName: "write"),
                verifiedSessionIDs: ["S-a", "S-stale"],
                now: now
            )
            index.ingestSSEApproval(
                PendingApproval(approvalId: "A-2", sessionId: "S-unverified", toolName: "write"),
                verifiedSessionIDs: ["S-a"],
                now: now
            )
            index.ingestSSEApproval(
                PendingApproval(
                    approvalId: "A-3", sessionId: "S-stale", toolName: "write",
                    createdAt: "2020-01-01T00:00:00Z"
                ),
                verifiedSessionIDs: ["S-a", "S-stale"],
                now: now
            )
            // 空 sessionID 的待办永不算任何会话的 pending。
            index.ingestSSEQuestion(
                PendingQuestion(questionId: "Q-1", sessionId: "  ", questions: []),
                verifiedSessionIDs: ["S-a"]
            )
        }
        XCTAssertTrue(index.entries.values.contains { $0.isActionable && $0.key.sessionID == "S-a" })
        XCTAssertTrue(index.entries.values.contains { !$0.isActionable && $0.key.sessionID == "S-stale" })
        XCTAssertTrue(index.entries.values.contains { !$0.isActionable && $0.key.sessionID == "S-unverified" })

        // tasks：verified queued → pending；verified running → running；
        // unavailable → 忽略；空 sessionId → 忽略。
        let tasks = [
            TaskItem(sessionId: "S-task-queued", state: .queued, verification: .verifiedTask),
            TaskItem(sessionId: "S-task-running", state: .running, verification: .verifiedTask),
            TaskItem(sessionId: "S-task-unavailable", state: .running, verification: .unavailable),
            TaskItem(sessionId: "", state: .queued, verification: .verifiedTask),
            TaskItem(sessionId: "S-task-done", state: .succeeded, verification: .verifiedTask),
        ]

        let snapshot = SessionStatusSnapshot.compute(
            sessions: sessions,
            activeStreaming: activeStreaming,
            pendingEntries: index.entries,
            tasks: tasks
        )

        XCTAssertEqual(
            snapshot.pending,
            ["S-queued", "S-waiting", "S-a", "S-task-queued"],
            "pending = 会话任务态 + 可行动待办 + verified queued 任务；不含未确认/过期/空会话"
        )
        XCTAssertEqual(
            snapshot.running,
            ["S-running", "S-stream", "S-task-running"],
            "running = activeStreaming + 会话 running + verified running 任务，并减去 pending（待处理优先）"
        )
        XCTAssertTrue(snapshot.pending.isDisjoint(with: snapshot.running), "两集合在源头互斥")
    }

    func testSessionStatusSnapshotIgnoresUnverifiedQueuedTaskAndEmptySessionPending() {
        let index = pendingIndex { index in
            index.ingestSSEApproval(
                PendingApproval(approvalId: "A-empty", sessionId: nil, toolName: "x"),
                verifiedSessionIDs: ["S-1"]
            )
        }
        let snapshot = SessionStatusSnapshot.compute(
            sessions: [session("S-1", taskState: "queued")],
            activeStreaming: [],
            pendingEntries: index.entries,
            tasks: [TaskItem(sessionId: "S-x", state: .queued, verification: .unavailable)]
        )
        XCTAssertEqual(snapshot.pending, ["S-1"], "队列化任务未核验不进入 pending；空 sessionID 待办不算任何会话")
        XCTAssertTrue(snapshot.running.isEmpty)
    }

    // MARK: - 2. SessionStatusCache 命中不重算 / 输入变必重算

    func testSessionStatusCacheReusesSameKeyAndRebuildsOnAnyInputChange() {
        let baseSessions = [session("S-1", taskState: nil), session("S-2", taskState: "queued")]
        let baseKey = SessionStatusKey(
            sessions: baseSessions,
            activeStreaming: [],
            pending: PendingIndex(accountID: "acct"),
            tasks: []
        )

        var cache = SessionStatusCache()
        let first = cache.refresh(for: baseKey)
        XCTAssertEqual(cache.buildCount, 1)
        XCTAssertEqual(first.pending, ["S-2"])
        XCTAssertEqual(first.running, [])
        XCTAssertEqual(cache.cached(for: baseKey), first)

        // 同键再次刷新：不重算、不递增 buildCount。
        let second = cache.refresh(for: baseKey)
        XCTAssertEqual(cache.buildCount, 1, "输入不变时不得重算")
        XCTAssertEqual(second, first)

        // 1) sessions 变化（任务态变化）→ 必须重算并更新结果。
        var sessionsChanged = baseSessions
        sessionsChanged[0].taskState = "running"
        let sessionsKey = SessionStatusKey(
            sessions: sessionsChanged,
            activeStreaming: [],
            pending: PendingIndex(accountID: "acct"),
            tasks: []
        )
        XCTAssertNil(cache.cached(for: sessionsKey), "sessions 变化必须未命中缓存")
        let afterSessions = cache.refresh(for: sessionsKey)
        XCTAssertEqual(cache.buildCount, 2)
        XCTAssertEqual(afterSessions.running, ["S-1"])

        // 2) activeStreaming 变化 → 重算。
        let streamingKey = SessionStatusKey(
            sessions: sessionsChanged,
            activeStreaming: ["S-3"],
            pending: PendingIndex(accountID: "acct"),
            tasks: []
        )
        XCTAssertNil(cache.cached(for: streamingKey))
        let afterStreaming = cache.refresh(for: streamingKey)
        XCTAssertEqual(cache.buildCount, 3)
        XCTAssertEqual(afterStreaming.running, ["S-1", "S-3"])

        // 3) pending 变化 → 重算（可行动待办优先于 running）。
        let pending = pendingIndex { index in
            index.ingestSSEApproval(
                PendingApproval(approvalId: "A-1", sessionId: "S-1", toolName: "write"),
                verifiedSessionIDs: ["S-1"]
            )
        }
        let pendingKey = SessionStatusKey(
            sessions: sessionsChanged,
            activeStreaming: ["S-3"],
            pending: pending,
            tasks: []
        )
        XCTAssertNil(cache.cached(for: pendingKey))
        let afterPending = cache.refresh(for: pendingKey)
        XCTAssertEqual(cache.buildCount, 4)
        XCTAssertEqual(afterPending.pending, ["S-2", "S-1"])
        XCTAssertEqual(afterPending.running, ["S-3"], "S-1 进入 pending 后必须从 running 移除")

        // 4) tasks 变化 → 重算。
        let tasksKey = SessionStatusKey(
            sessions: sessionsChanged,
            activeStreaming: ["S-3"],
            pending: pending,
            tasks: [TaskItem(sessionId: "S-4", state: .running, verification: .verifiedTask)]
        )
        XCTAssertNil(cache.cached(for: tasksKey))
        let afterTasks = cache.refresh(for: tasksKey)
        XCTAssertEqual(cache.buildCount, 5)
        XCTAssertEqual(afterTasks.running, ["S-3", "S-4"])

        // 回到旧键同样不得误命中（缓存只保留最近一次输入）。
        XCTAssertNil(cache.cached(for: baseKey))
    }

    func testSessionStatusKeyCapturesEveryInputReadByLegacyScan() {
        let indexA = PendingIndex(accountID: "acct")
        let indexB = pendingIndex { index in
            index.ingestSSEApproval(
                PendingApproval(approvalId: "A-1", sessionId: "S-1", toolName: "write"),
                verifiedSessionIDs: ["S-1"]
            )
        }
        let base = SessionStatusKey(
            sessions: [session("S-1")],
            activeStreaming: [],
            pending: indexA,
            tasks: []
        )
        // 每一项旧输入变化都必须产生不等的 key。
        var sessionsCountChanged = base
        sessionsCountChanged.sessions = [session("S-1"), session("S-2")]
        XCTAssertNotEqual(base, sessionsCountChanged)

        var sessionStateChanged = base
        sessionStateChanged.sessions = [session("S-1", taskState: "running")]
        XCTAssertNotEqual(base, sessionStateChanged)

        var streamingChanged = base
        streamingChanged.activeStreaming = ["S-1"]
        XCTAssertNotEqual(base, streamingChanged)

        var pendingChanged = base
        pendingChanged.pending = indexB
        XCTAssertNotEqual(base, pendingChanged)

        var tasksChanged = base
        tasksChanged.tasks = [TaskItem(sessionId: "S-1", state: .queued, verification: .verifiedTask)]
        XCTAssertNotEqual(base, tasksChanged)
    }

    // MARK: - 3. ReviewResolutionKey 敏感性

    func testReviewMessagesSignatureIgnoresStreamingContentButTracksTurnFields() {
        let base = [
            CopilotMessage(id: "u1", serverId: 11, role: .user, content: "第一个问题"),
            CopilotMessage(id: "a1", serverId: 12, role: .assistant, content: "回答", agentKind: "pi"),
        ]
        let withDifferentContent = [
            CopilotMessage(id: "u1", serverId: 11, role: .user, content: "第一个问题（改）"),
            CopilotMessage(id: "a1", serverId: 12, role: .assistant, content: "更长更长的流式正文", thinking: "思考", agentKind: "pi"),
        ]
        XCTAssertEqual(
            ReviewResolutionKey.messagesSignature(base),
            ReviewResolutionKey.messagesSignature(withDifferentContent),
            "content/thinking 流式变化不影响评审范围解析，签名必须稳定（否则每 33ms 重算）"
        )

        // 轮次解析真正读到的字段变化必须改变签名。
        var serverIdChanged = base
        serverIdChanged[0].serverId = 99

        var idChanged = base
        idChanged[1].id = "a1-other"

        var agentKindChanged = base
        agentKindChanged[1].agentKind = "claude-agent"

        var countChanged = base
        countChanged.append(CopilotMessage(id: "u2", serverId: nil, role: .user, content: "新问题"))

        var orderChanged = [base[1], base[0]]

        for (label, messages) in [
            ("serverId", serverIdChanged),
            ("id", idChanged),
            ("agentKind", agentKindChanged),
            ("count", countChanged),
            ("order", orderChanged),
        ] {
            XCTAssertNotEqual(
                ReviewResolutionKey.messagesSignature(base),
                ReviewResolutionKey.messagesSignature(messages),
                "\(label) 变化必须改变消息签名"
            )
        }
    }

    func testReviewResolutionKeyChangesWithScopeAndLaneInputs() {
        let messages = [
            CopilotMessage(id: "u1", serverId: 11, role: .user, content: "问题"),
            CopilotMessage(id: "a1", serverId: 12, role: .assistant, content: "回答", agentKind: "pi"),
        ]
        let base = reviewKey(messages: messages)

        XCTAssertNotEqual(base, reviewKey(sessionId: "S-2", messages: messages), "切会话必须换代")
        XCTAssertNotEqual(base, reviewKey(windowComplete: false, messages: messages), "窗口完整性变化必须换代")
        XCTAssertNotEqual(base, reviewKey(selectedBackend: "dsh", messages: messages), "默认后端变化必须换代")
        XCTAssertNotEqual(base, reviewKey(selectedAgents: ["pi"], messages: messages), "参与栏变化必须换代")
        XCTAssertNotEqual(base, reviewKey(maxLanes: 1, messages: messages), "服务端 maxLanes 变化必须换代")
        XCTAssertEqual(base, reviewKey(messages: messages), "相同输入必须等值（同键不重算）")
    }

    // MARK: - 4. ReviewResolutionCache 命中不重算

    func testReviewResolutionCacheReusesSameKeyAndRebuildsWhenKeyChanges() {
        let messages = [
            CopilotMessage(id: "u1", serverId: 11, role: .user, content: "问题"),
            CopilotMessage(id: "a1", serverId: 12, role: .assistant, content: "回答", agentKind: "pi"),
        ]
        let keyA = reviewKey(messages: messages)
        let keyB = reviewKey(windowComplete: false, messages: messages)

        var cache = ReviewResolutionCache()
        var computeCalls = 0
        let resolver: (ReviewResolutionKey) -> ReviewScopeResolution = { key in
            computeCalls += 1
            return CopilotScreen.resolveReviewScope(
                sessionId: key.sessionId,
                windowComplete: key.windowComplete,
                messages: messages,
                selectedBackend: key.selectedBackend,
                selectedAgents: key.selectedAgents,
                maxLanes: key.maxLanes
            )
        }

        let first = cache.refresh(for: keyA, compute: resolver)
        XCTAssertEqual(computeCalls, 1)
        XCTAssertEqual(cache.buildCount, 1)
        XCTAssertNotNil(first.scope, "完整窗口 + 带 serverId 的用户消息 → ready")
        XCTAssertEqual(cache.cached(for: keyA), first)

        // 同键再次 refresh：不调用 compute、不递增 buildCount。
        let second = cache.refresh(for: keyA, compute: resolver)
        XCTAssertEqual(computeCalls, 1, "输入不变时不得重算 currentReviewScopeResolution")
        XCTAssertEqual(second, first)

        // 键变化 → 必须重算。
        let third = cache.refresh(for: keyB, compute: resolver)
        XCTAssertEqual(computeCalls, 2)
        XCTAssertEqual(cache.buildCount, 2)
        XCTAssertEqual(third.blockedReason, .missingAuthoritativeTurnMapping, "窗口不完整必须阻断，不能沿用旧 ready")
        XCTAssertNil(cache.cached(for: keyA), "缓存只保留最近一次输入")
    }

    // MARK: - 5. resolveReviewScope 与既有权威映射同口径

    func testResolveReviewScopeReadyUsesLatestUserTurnAndLanes() {
        let messages = [
            CopilotMessage(id: "u1", serverId: 11, role: .user, content: "第一轮"),
            CopilotMessage(id: "a1", serverId: 12, role: .assistant, content: "答一", agentKind: "pi"),
            CopilotMessage(id: "u2", serverId: 21, role: .user, content: "第二轮"),
            CopilotMessage(id: "a2", serverId: 22, role: .assistant, content: "答二", agentKind: "pi"),
            CopilotMessage(id: "a3", serverId: 23, role: .assistant, content: "答二-2", agentKind: "claude-agent"),
        ]
        let resolution = CopilotScreen.resolveReviewScope(
            sessionId: "S-1",
            windowComplete: true,
            messages: messages,
            selectedBackend: "pi",
            selectedAgents: [],
            maxLanes: 3
        )
        let scope = try? XCTUnwrap(resolution.scope)
        XCTAssertEqual(scope?.turnValue, 2)
        XCTAssertEqual(scope?.userMessageId, 21)
        XCTAssertEqual(scope?.agents, ["pi", "claude-agent"])
        XCTAssertNil(resolution.blockedReason)
    }

    func testResolveReviewScopeBlocksOnEmptySessionAndLaneOverflow() {
        let messages = [
            CopilotMessage(id: "u1", serverId: 11, role: .user, content: "问题"),
        ]
        let empty = CopilotScreen.resolveReviewScope(
            sessionId: "  ",
            windowComplete: true,
            messages: messages,
            selectedBackend: "pi",
            selectedAgents: [],
            maxLanes: nil
        )
        XCTAssertEqual(empty.blockedReason, .emptySession)

        let overflow = CopilotScreen.resolveReviewScope(
            sessionId: "S-1",
            windowComplete: true,
            messages: [
                CopilotMessage(id: "u1", serverId: 11, role: .user, content: "问题"),
                CopilotMessage(id: "a1", serverId: 12, role: .assistant, content: "答一", agentKind: "pi"),
                CopilotMessage(id: "a2", serverId: 13, role: .assistant, content: "答二", agentKind: "dsh"),
            ],
            selectedBackend: "pi",
            selectedAgents: [],
            maxLanes: 1
        )
        XCTAssertEqual(overflow.blockedReason, .exceedsServerLaneLimit(1))
    }

    func testResolveReviewScopeCompleteWindowFallsBackToUserCountWhenServerIdMissing() {
        // 刚发完一轮：本地 user 气泡还没有 serverId，完整窗口下按「第几条 user 消息」补轮次。
        let messages = [
            CopilotMessage(id: "u1", role: .user, content: "本地新问题"),
            CopilotMessage(id: "a1", role: .assistant, content: "本地回复", agentKind: "pi"),
        ]
        let resolution = CopilotScreen.resolveReviewScope(
            sessionId: "S-new",
            windowComplete: true,
            messages: messages,
            selectedBackend: "pi",
            selectedAgents: [],
            maxLanes: 3
        )
        let scope = try? XCTUnwrap(resolution.scope)
        XCTAssertEqual(scope?.turnValue, 1, "完整窗口下不因 user 消息未回填 serverId 而阻断")
        XCTAssertEqual(scope?.userMessageId, nil)
        XCTAssertEqual(scope?.agents, ["pi"])
    }
}
