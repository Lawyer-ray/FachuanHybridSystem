import Foundation
import Observation

/// 界面拿到的是本轮状态值，不是网络任务或可变回执。
public struct UploadProgress: Identifiable, Equatable, Sendable {
    public enum State: String, Sendable {
        case waiting = "等待上传", uploading = "上传中", uploaded = "已上传", failed = "上传失败"
    }
    public let id: String
    public let filename: String
    public internal(set) var state: State
}

public struct RunStatus: Equatable, Sendable {
    public let id: UUID
    public let title: String
    public let files: [UploadProgress]
    public let canSync: Bool
    public let canRetry: Bool
    public let retryAfter: Date?
    public let needsCreationDecision: Bool
    public let blocksSend: Bool
    public let otherSessionID: String?
    public let otherSessionIDs: [String]

    public init(
        id: UUID,
        title: String,
        files: [UploadProgress],
        canSync: Bool,
        canRetry: Bool,
        retryAfter: Date?,
        needsCreationDecision: Bool,
        blocksSend: Bool,
        otherSessionID: String?,
        otherSessionIDs: [String]? = nil
    ) {
        self.id = id
        self.title = title
        self.files = files
        self.canSync = canSync
        self.canRetry = canRetry
        self.retryAfter = retryAfter
        self.needsCreationDecision = needsCreationDecision
        self.blocksSend = blocksSend
        self.otherSessionID = otherSessionID
        if let otherSessionIDs {
            self.otherSessionIDs = otherSessionIDs
        } else if let otherSessionID {
            self.otherSessionIDs = [otherSessionID]
        } else {
            self.otherSessionIDs = []
        }
    }
}

/// 一个登录实例一个注册表。选择只换投影；运行槽归订阅所有，不归窗口当前选中的会话所有。
///
/// A4 后续：不同会话可有上限地并发回答（同一会话仍单活）。达到上限时新发送被明确阻断，
/// 不能靠取消旧流来模拟并行；旧流的结果留在各自 `SessionRuntime`，切会话只换投影。
@MainActor @Observable
final class RunRegistry {
    /// 同时活跃的会话流上限（同一会话本身仍只允许一轮）。
    static let maxConcurrent = 3
    /// 满槽提示条的稳定视图 ID：避免每次读取计算属性生成新 UUID 导致 SwiftUI 每帧重建。
    static let fullSlotStatusID = UUID(uuidString: "00000000-0000-4000-8000-00000000A403")!
    /// 空闲会话运行时 LRU 上限（P1-11）：会话切得再多，也只把最近用过的这么多个 `SessionRuntime` 留在内存。
    static let idleSessionLimit = 8
    /// 允许回收的终态集合（保守口径：不在集合内一律不回收，宁可多留也不打断恢复/对账）。
    private static let terminalPhases: [SessionRun.Phase] = [.completed, .cancelled, .failed, .degraded]

    private var sessions: [DraftKey: SessionRuntime] = [:]
    private var activeRuns: [DraftKey: SessionRun] = [:]
    /// 按启动顺序保序记录活跃会话键，保证 `activeSessions` / 返回会话跳转稳定不跳变。
    private var activeOrder: [DraftKey] = []
    /// 空闲会话运行时 LRU 记账：每次访问递增计数，淘汰时取计数最小（最久未用）的键。
    private var lastUsed: [DraftKey: UInt64] = [:]
    private var accessClock: UInt64 = 0

    var activeCount: Int { activeRuns.count }

    /// 当前缓存的会话运行时个数（诊断 / 测试）。
    var cachedSessionCount: Int { sessions.count }

    func isCached(_ key: DraftKey) -> Bool { sessions[key] != nil }

    var activeSessions: [SessionRuntime] {
        activeOrder.compactMap { key in
            guard let session = sessions[key], let run = activeRuns[key], session.turn === run else { return nil }
            return session
        }
    }

    /// 当前所有在飞会话的真实 sessionID 集合（供侧栏「运行中」筛选与状态指示）。
    var activeSessionIDs: Set<String> {
        Set(activeOrder.compactMap(\.sessionID).filter { !$0.isEmpty })
    }

    /// 任一活跃会话（非 nil 即至少有一个在跑）；主要供测试与诊断，不用于容量判定。
    var active: SessionRuntime? { activeSessions.first }

    func project(_ key: DraftKey) -> SessionRuntime {
        if let cached = sessions[key] {
            touch(key)
            return cached
        }
        let session = SessionRuntime(key: key)
        // 未验证的中间态和没发过的空白新稿不进入注册表。
        if key.sessionID != nil, key.kind != nil {
            sessions[key] = session
            touch(key)
            // 每次新会话进缓存都顺手做一次 LRU 收缩，调用方无需各自记账。
            trimIdle(limit: Self.idleSessionLimit, keeping: [key])
        }
        return session
    }

    func hasActiveRun(sessionID: String) -> Bool {
        activeRuns.keys.contains { $0.sessionID == sessionID }
    }

    func activeOtherSession(excluding session: SessionRuntime) -> String? {
        activeOtherSessionIDs(excluding: session).first
    }

    func activeOtherSessionIDs(excluding session: SessionRuntime) -> [String] {
        activeSessions.compactMap { candidate in
            guard candidate.key != session.key, let id = candidate.key.sessionID, !id.isEmpty else { return nil }
            return id
        }
    }

    func begin(_ run: SessionRun, in session: SessionRuntime) {
        precondition(activeRuns[session.key] == nil, "同一会话只允许一轮活动流")
        precondition(activeRuns.count < Self.maxConcurrent, "并发会话槽已满，调用方应先经 checkRunSlot 阻断")
        sessions[session.key] = session
        touch(session.key)
        activeRuns[session.key] = run
        activeOrder.removeAll { $0 == session.key }
        activeOrder.append(session.key)
        trimIdle(limit: Self.idleSessionLimit, keeping: [session.key])
        TurnStatsLedger.shared.register(
            turnID: run.id,
            userID: run.userID,
            bubbleIDs: Array(run.bubbles.values),
            draftKey: session.key
        )
        session.turn?.task?.cancel()
        session.turn = run
        session.historyRequest = UUID()
        session.queuedSteers = []
        session.uiActionBanner = nil
        session.uiActionPath = nil
    }

    func bind(_ session: SessionRuntime, to key: DraftKey) {
        let oldKey = session.key
        if oldKey == key { return }
        let activeRun = activeRuns.removeValue(forKey: oldKey)
        sessions[oldKey] = nil
        dropUsage(oldKey)
        session.key = key
        sessions[key] = session
        touch(key)
        if let activeRun {
            activeRuns[key] = activeRun
            if let idx = activeOrder.firstIndex(of: oldKey) {
                activeOrder[idx] = key
            } else {
                activeOrder.append(key)
            }
        }
        TurnStatsLedger.shared.updateDraftKey(turnID: activeRun?.id ?? session.turn?.id, key: key)
        trimIdle(limit: Self.idleSessionLimit, keeping: [key])
    }

    func contains(_ session: SessionRuntime, _ run: SessionRun) -> Bool {
        sessions[session.key] === session && session.turn === run
    }

    /// 仍持有活动槽且就是该轮：任务循环与停止/对账入口用它，替代旧的全局单活判断。
    func isActive(_ session: SessionRuntime, _ run: SessionRun) -> Bool {
        activeRuns[session.key] === run && contains(session, run)
    }

    func release(_ session: SessionRuntime, _ run: SessionRun) {
        if activeRuns[session.key] === run {
            activeRuns.removeValue(forKey: session.key)
            activeOrder.removeAll { $0 == session.key }
        }
        // 收尾时间兜底：正常流式已在最后一栏 done 帧写入；未走到 done（断线/停止/
        // 首帧前失败）时以 release 时刻为终点。只落第一次（recordDone 幂等）。
        TurnStatsLedger.shared.recordDone(turnID: run.id)
    }

    /// 空闲 `SessionRuntime` LRU 回收：按最久未用淘汰「不在活跃 run、turn 已终态、且不在 keeping 里」
    /// 的会话，直到 `sessions.count <= limit`。有 active run 或未终态 turn（streaming/stopping/
    /// reconciling/stopUnknown/creationUnknown/needsSync/retryable…）的会话即使超限也绝不回收；
    /// 不动 `activeRuns` / `activeOrder`，也不清 `TurnStatsLedger`（已完成轮次的 tok/s 统计保留）。
    /// `keeping` 供调用方传入不能丢的键（当前选中会话、仍有可恢复待发稿的键）。
    func trimIdle(limit: Int = RunRegistry.idleSessionLimit, keeping: Set<DraftKey> = []) {
        let target = max(0, limit)
        guard sessions.count > target else { return }
        let candidates = sessions.keys.filter { key in
            guard activeRuns[key] == nil, !keeping.contains(key) else { return false }
            guard let turn = sessions[key]?.turn else { return true }
            return Self.terminalPhases.contains(turn.phase)
        }.sorted { (lastUsed[$0] ?? 0) < (lastUsed[$1] ?? 0) }
        var excess = sessions.count - target
        for key in candidates where excess > 0 {
            // 保守为要：只删 sessions 条目与 LRU 记账，不调用任何清理副作用。
            sessions[key] = nil
            dropUsage(key)
            excess -= 1
        }
    }

    private func touch(_ key: DraftKey) {
        accessClock &+= 1
        lastUsed[key] = accessClock
    }

    private func dropUsage(_ key: DraftKey) {
        lastUsed[key] = nil
    }

    /// 失权、删除和登出不请求服务器停止。把旧结果留在原账号的待核对区。
    func remove(where predicate: (DraftKey) -> Bool, drafts: DraftBook) {
        for (key, session) in sessions where predicate(key) {
            if let run = session.turn {
                run.deltaFlushTask?.cancel()
                run.deltaFlushTask = nil
                run.task?.cancel()
                if let id = run.sendID { drafts.hold(id) }
                TurnStatsLedger.shared.forget(turnID: run.id)
            }
            activeRuns.removeValue(forKey: key)
            activeOrder.removeAll { $0 == key }
            sessions[key] = nil
            dropUsage(key)
        }
    }
}

@MainActor @Observable
final class SessionRuntime {
    var key: DraftKey
    var turn: SessionRun?
    var historyRequest = UUID()
    var messages: [CopilotMessage] = []
    /// 活跃流式助手气泡的叶子缓冲（不触发 `SessionRuntime` 级观察失效，由对应 `MessageRow` 独立订阅）。
    @ObservationIgnored var liveBuffers: [String: StreamingMessageBuffer] = [:]
    var superseded: Set<Int> = []
    var approvals: [PendingApproval] = []
    var questions: [PendingQuestion] = []
    var decided: Set<String> = []
    var answered: Set<String> = []
    var queuedSteers: [String] = []
    var contextUsage = ContextUsage()
    var uiActionBanner: (action: String, state: String)?
    /// 该动作用到的站内路径（如 `ui_navigate` 的 path / `ui_copilot_open` 的业务归属），
    /// 让原生横幅的「在 Web 标签打开」落到目标页而不是当前业务首页。
    var uiActionPath: String?
    /// `activity.work` 结构化工作进展卡（本轮最新工作报告）。
    var activeWorkReport: WorkReport?
    /// `activity`（queued / degraded）与 `compaction` 实时运行提示条。
    var activityNotice: String?
    var errorMessage: String?
    var lastErrorCode: String?
    var lastErrorScope: String?
    var lastErrorDetail: [String: JSONValue]?
    var noMoreHistory = false

    init(key: DraftKey) { self.key = key }

    @discardableResult
    func ensureLiveBuffer(for bubbleID: String, seedingFrom message: CopilotMessage?) -> StreamingMessageBuffer {
        if let existing = liveBuffers[bubbleID] {
            return existing
        }
        let buffer = StreamingMessageBuffer(
            content: message?.content ?? "",
            thinking: message?.thinking ?? "",
            thinkingDone: message?.thinkingDone ?? false
        )
        liveBuffers[bubbleID] = buffer
        return buffer
    }

    func commitLiveBuffer(for bubbleID: String, removing: Bool) {
        guard let buffer = liveBuffers[bubbleID] else { return }
        if let index = messages.lastIndex(where: { $0.id == bubbleID }) {
            if messages[index].content != buffer.rawContent
                || messages[index].thinking != buffer.rawThinking
                || messages[index].thinkingDone != buffer.rawThinkingDone {
                messages[index].content = buffer.rawContent
                messages[index].thinking = buffer.rawThinking
                messages[index].thinkingDone = buffer.rawThinkingDone
            }
        }
        if removing {
            liveBuffers.removeValue(forKey: bubbleID)
        }
    }

    func commitAllLiveBuffers(removing: Bool) {
        guard !liveBuffers.isEmpty else { return }
        let snapshot = liveBuffers
        var updated = messages
        var changed = false
        for index in updated.indices {
            if let buffer = snapshot[updated[index].id] {
                if updated[index].content != buffer.rawContent
                    || updated[index].thinking != buffer.rawThinking
                    || updated[index].thinkingDone != buffer.rawThinkingDone {
                    updated[index].content = buffer.rawContent
                    updated[index].thinking = buffer.rawThinking
                    updated[index].thinkingDone = buffer.rawThinkingDone
                    changed = true
                }
            }
        }
        if changed {
            messages = updated
        }
        if removing {
            liveBuffers.removeAll()
        }
    }

    func resolvedMessages() -> [CopilotMessage] {
        let base = messages
        guard !liveBuffers.isEmpty else { return base }
        var out = base
        for index in out.indices {
            if let buffer = liveBuffers[out[index].id] {
                out[index].content = buffer.rawContent
                out[index].thinking = buffer.rawThinking
                out[index].thinkingDone = buffer.rawThinkingDone
            }
        }
        return out
    }
}

/// 订阅代次 id 每次都变；安全重试保留 sendID、幂等键、会话、回执和已编码的消息。
/// 原始文件只归 DraftBook 持有；运行结束后此处不保留另一份附件 Data。
@MainActor @Observable
final class SessionRun {
    enum Phase: Equatable {
        case creating, uploading, submitting, streaming, stopping, reconciling
        case creationUnknown, stopUnknown, retryable, needsSync, completed, degraded, cancelled, failed
    }

    let id = UUID()
    let sendID: UUID?
    let idempotencyKey: String?
    let scope: SessionScope
    let agents: [AgentSpec]
    let replacement: (id: Int, mode: RegenerateMode)?
    let userID: String?
    let bubbles: [String: String]
    let supportsSteering: Bool
    @ObservationIgnored var task: Task<Void, Never>?
    var phase: Phase
    var submitted = false
    var stopRequested = false
    var retryAfter: Date?
    var receipts: [String: AttachmentReceipt] = [:]
    var files: [UploadProgress] = []
    var wire: String?
    var restored: (editor: UUID, revision: UInt64)?
    @ObservationIgnored var lastEventID = 0
    var serverRuns: [String: String] = [:]
    var startedLanes: Set<String> = []
    var skippedLanes: Set<String> = []
    var closed: Set<String> = []
    var failed: Set<String> = []
    var confirmed: [String: Int] = [:]
    var missingBodies: Set<Int> = []
    var handled: Set<String> = []
    var receivedFrame = false
    var mayHaveRun = false
    var duplicate = false
    var rateLimited = false
    var degraded = false
    var inputTokens = 0
    var outputTokens = 0
    var cacheReadTokens = 0
    var cacheWriteTokens = 0
    /// B4：33ms 微批节流缓冲（仅合并同一气泡内的高频 delta/thinking，控制帧与终帧前同步刷空）。
    @ObservationIgnored var pendingDeltas: [String: String] = [:]
    @ObservationIgnored var pendingThinking: [String: String] = [:]
    @ObservationIgnored var lastTextFlush: ContinuousClock.Instant?
    @ObservationIgnored var deltaFlushTask: Task<Void, Never>?

    init(snapshot: SendSnapshot, previous: SessionRun?, supportsSteering: Bool) {
        sendID = snapshot.id
        idempotencyKey = snapshot.idempotencyKey
        scope = snapshot.scope
        agents = snapshot.agents
        self.supportsSteering = supportsSteering
        replacement = nil
        userID = UUID().uuidString
        let lanes = agents.count > 1 ? agents.map(\.kind) : [""]
        // 发出前 `CopilotStore.validate` 已经拒绝重复 kind；这里再防御一次，
        // 避免异常/旧状态让 `Dictionary(uniqueKeysWithValues:)` 直接运行时崩溃。
        bubbles = Dictionary(lanes.map { ($0, UUID().uuidString) }, uniquingKeysWith: { first, _ in first })
        let prior = previous?.sendID == snapshot.id ? previous : nil
        let reusable = prior?.receipts ?? [:]
        receipts = reusable
        wire = prior?.wire
        files = snapshot.draft.attachments.map {
            UploadProgress(id: $0.id, filename: $0.filename, state: reusable[$0.id] == nil ? .waiting : .uploaded)
        }
        phase = snapshot.draft.key.sessionID == nil ? .creating : (snapshot.draft.attachments.isEmpty ? .submitting : .uploading)
    }

    init(source: Int, mode: RegenerateMode, scope: SessionScope, agents: [AgentSpec], supportsSteering: Bool) {
        sendID = nil
        idempotencyKey = nil
        self.scope = scope
        self.agents = agents
        self.supportsSteering = supportsSteering
        replacement = (source, mode)
        userID = nil
        bubbles = ["": UUID().uuidString]
        phase = .submitting
    }

    var isStreaming: Bool { [.creating, .uploading, .submitting, .streaming].contains(phase) }
    var multi: Bool { bubbles.count > 1 }
    var closedAll: Bool { closed.count == bubbles.count }
    var confirmedAll: Bool { confirmed.count + skippedLanes.count == bubbles.count && failed.isEmpty }
    var bubbleIDs: Set<String> { Set(bubbles.values).union([userID].compactMap { $0 }) }

    func matchesRestored(_ draft: ComposerDraft) -> Bool {
        restored?.editor == draft.editorID && restored?.revision == draft.revision
    }
}
