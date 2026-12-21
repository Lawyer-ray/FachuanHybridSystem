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
}

/// 一个登录实例一个注册表。选择只换投影；单活槽归订阅所有，不归窗口当前选中的会话所有。
@MainActor @Observable
final class RunRegistry {
    private var sessions: [DraftKey: SessionRuntime] = [:]
    private(set) var active: SessionRuntime?

    func project(_ key: DraftKey) -> SessionRuntime {
        if let cached = sessions[key] { return cached }
        let session = SessionRuntime(key: key)
        // 未验证的中间态和没发过的空白新稿不进入注册表。
        if key.sessionID != nil, key.kind != nil { sessions[key] = session }
        return session
    }

    func begin(_ run: SessionRun, in session: SessionRuntime) {
        precondition(active == nil)
        sessions[session.key] = session
        active = session
        session.turn?.task?.cancel()
        session.turn = run
        session.historyRequest = UUID()
        session.queuedSteers = []
        session.uiActionBanner = nil
        session.uiActionPath = nil
    }

    func bind(_ session: SessionRuntime, to key: DraftKey) {
        sessions[session.key] = nil
        session.key = key
        sessions[key] = session
    }

    func contains(_ session: SessionRuntime, _ run: SessionRun) -> Bool {
        sessions[session.key] === session && session.turn === run
    }

    func release(_ session: SessionRuntime, _ run: SessionRun) {
        if active === session, session.turn === run { active = nil }
    }

    /// 失权、删除和登出不请求服务器停止。把旧结果留在原账号的待核对区。
    func remove(where predicate: (DraftKey) -> Bool, drafts: DraftBook) {
        for (key, session) in sessions where predicate(key) {
            if let run = session.turn {
                run.task?.cancel()
                if let id = run.sendID { drafts.hold(id) }
            }
            if active === session { active = nil }
            sessions[key] = nil
        }
    }
}

@MainActor @Observable
final class SessionRuntime {
    var key: DraftKey
    var turn: SessionRun?
    var historyRequest = UUID()
    var messages: [CopilotMessage] = []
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
    var errorMessage: String?
    var lastErrorCode: String?
    var lastErrorScope: String?
    var lastErrorDetail: [String: JSONValue]?
    var noMoreHistory = false

    init(key: DraftKey) { self.key = key }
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
    var lastEventID = 0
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
