import Foundation

// MARK: - 跨设备同步纯模型
//
// 边界：会话、任务、审批、提问、评审、综合结论以服务端状态为准；本机只保留
// 待服务端确认的操作，不做乐观二次执行。草稿正文、原始附件、个人核验记录、
// 本地缓存以及本地选择默认不进跨设备同步；即使显式开启草稿续写，也必须同时
// 满足权限、加密、版本冲突保留、删除传播与保留期要求。

// MARK: - 数据类别与同步策略

public enum CrossDeviceDataClass: String, CaseIterable, Equatable, Sendable {
    case sessions
    case tasks
    case approvals
    case questions
    case reviews
    case synthesis
    case localSelections
    case draftBody
    case originalAttachments
    case personalVerificationRecords
    case localCache
}

public enum CrossDeviceDraftConflictPolicy: String, Equatable, Sendable {
    /// 跨设备续写只允许保留本机与服务端两份草稿信息，禁止静默覆盖。
    case preserveBoth
    case overwrite
}

public struct CrossDeviceDraftContinuationPolicy: Equatable, Sendable {
    public let explicitlyEnabled: Bool
    public let explicitPermission: Bool
    public let encrypted: Bool
    public let versionConflict: CrossDeviceDraftConflictPolicy
    public let deletePropagation: Bool
    public let retentionDays: Int?

    public init(
        explicitlyEnabled: Bool = false,
        explicitPermission: Bool = false,
        encrypted: Bool = false,
        versionConflict: CrossDeviceDraftConflictPolicy = .preserveBoth,
        deletePropagation: Bool = false,
        retentionDays: Int? = nil
    ) {
        self.explicitlyEnabled = explicitlyEnabled
        self.explicitPermission = explicitPermission
        self.encrypted = encrypted
        self.versionConflict = versionConflict
        self.deletePropagation = deletePropagation
        self.retentionDays = retentionDays
    }

    /// 五项要求缺一不可：单独开关、明确权限、加密、冲突保留、删除传播与保留期。
    public var isComplete: Bool {
        explicitlyEnabled
            && explicitPermission
            && encrypted
            && versionConflict == .preserveBoth
            && deletePropagation
            && (retentionDays ?? 0) > 0
    }
}

public struct CrossDeviceSyncPolicy: Equatable, Sendable {
    public let draftContinuation: CrossDeviceDraftContinuationPolicy?

    /// 默认策略：只同步服务端权威数据，不同步任何本机私有内容。
    public static let `default` = CrossDeviceSyncPolicy(draftContinuation: nil)

    public init(draftContinuation: CrossDeviceDraftContinuationPolicy? = nil) {
        self.draftContinuation = draftContinuation
    }

    public var serverConfirmedDataClasses: Set<CrossDeviceDataClass> {
        [.sessions, .tasks, .approvals, .questions, .reviews, .synthesis]
    }

    public func allows(_ dataClass: CrossDeviceDataClass) -> Bool {
        switch dataClass {
        case .sessions, .tasks, .approvals, .questions, .reviews, .synthesis:
            return true
        case .draftBody:
            // 草稿正文只有在完整策略齐备时才允许跨设备续写，默认关闭。
            return draftContinuation?.isComplete == true
        case .localSelections, .originalAttachments, .personalVerificationRecords, .localCache:
            return false
        }
    }

    public var blocksAllLocalOnlyData: Bool {
        [.localSelections, .draftBody, .originalAttachments, .personalVerificationRecords, .localCache]
            .allSatisfy { !allows($0) }
    }
}

// MARK: - 账号隔离的本地键

public enum CrossDeviceLocalDataType: String, CaseIterable, Equatable, Hashable, Sendable {
    case selection
    case draft
    case pending
    case cache
}

/// 本地选择 / 草稿 / 待办 / 缓存必须连同账号与设备一起作为键，禁止跨账号复用。
public struct CrossDeviceLocalKey: Hashable, Equatable, Sendable {
    public let accountID: String
    public let deviceID: String
    public let type: CrossDeviceLocalDataType
    public let itemID: String

    public init(accountID: String, deviceID: String, type: CrossDeviceLocalDataType, itemID: String) {
        self.accountID = accountID
        self.deviceID = deviceID
        self.type = type
        self.itemID = itemID
    }

    public var storageKey: String {
        "\(accountID)|\(deviceID)|\(type.rawValue)|\(itemID)"
    }

    public func belongs(to accountID: String, deviceID: String) -> Bool {
        self.accountID == accountID && self.deviceID == deviceID
    }
}

// MARK: - 领域实体引用（复用真实服务端 ID）

public enum CrossDeviceEntityKind: String, CaseIterable, Equatable, Sendable {
    case session
    case task
    case approval
    case question
    case review
    case synthesisJob
    case synthesis
}

public struct CrossDeviceEntityRef: Hashable, Equatable, Sendable {
    public let kind: CrossDeviceEntityKind
    /// `AgentSession.sessionId` / `TaskItem.sessionId` / 各类待办携带的会话 ID。
    public let sessionID: String?
    /// `TaskItem.taskId`（不是本地临时 ID）。
    public let taskID: String?
    /// `PendingApproval.approvalId`。
    public let approvalID: String?
    /// `PendingQuestion.questionId`。
    public let questionID: String?
    /// 后端 `Review.review_id`。
    public let reviewID: String?
    /// 后端 `SynthesisJob.job_id`。
    public let synthesisJobID: String?
    /// 后端 `Synthesis.synthesis_id`。
    public let synthesisID: String?

    public init(
        kind: CrossDeviceEntityKind,
        sessionID: String? = nil,
        taskID: String? = nil,
        approvalID: String? = nil,
        questionID: String? = nil,
        reviewID: String? = nil,
        synthesisJobID: String? = nil,
        synthesisID: String? = nil
    ) {
        self.kind = kind
        self.sessionID = sessionID
        self.taskID = taskID
        self.approvalID = approvalID
        self.questionID = questionID
        self.reviewID = reviewID
        self.synthesisJobID = synthesisJobID
        self.synthesisID = synthesisID
    }

    public static func session(_ sessionID: String) -> CrossDeviceEntityRef {
        CrossDeviceEntityRef(kind: .session, sessionID: sessionID)
    }

    public static func task(_ item: TaskItem) -> CrossDeviceEntityRef {
        CrossDeviceEntityRef(kind: .task, sessionID: item.sessionId, taskID: item.taskId)
    }

    public static func task(sessionID: String, taskID: String?) -> CrossDeviceEntityRef {
        CrossDeviceEntityRef(kind: .task, sessionID: sessionID, taskID: taskID)
    }

    public static func approval(_ approval: PendingApproval) -> CrossDeviceEntityRef {
        CrossDeviceEntityRef(kind: .approval, sessionID: approval.sessionId, approvalID: approval.approvalId)
    }

    public static func approval(sessionID: String?, approvalID: String) -> CrossDeviceEntityRef {
        CrossDeviceEntityRef(kind: .approval, sessionID: sessionID, approvalID: approvalID)
    }

    public static func question(_ question: PendingQuestion) -> CrossDeviceEntityRef {
        CrossDeviceEntityRef(kind: .question, sessionID: question.sessionId, questionID: question.questionId)
    }

    public static func question(sessionID: String, questionID: String) -> CrossDeviceEntityRef {
        CrossDeviceEntityRef(kind: .question, sessionID: sessionID, questionID: questionID)
    }

    public static func review(reviewID: String, sessionID: String) -> CrossDeviceEntityRef {
        CrossDeviceEntityRef(kind: .review, sessionID: sessionID, reviewID: reviewID)
    }

    public static func synthesisJob(jobID: String, sessionID: String) -> CrossDeviceEntityRef {
        CrossDeviceEntityRef(kind: .synthesisJob, sessionID: sessionID, synthesisJobID: jobID)
    }

    public static func synthesis(synthesisID: String, sessionID: String) -> CrossDeviceEntityRef {
        CrossDeviceEntityRef(kind: .synthesis, sessionID: sessionID, synthesisID: synthesisID)
    }

    /// 合并与去重使用的稳定键，包含真实服务端 ID。
    public var canonicalKey: String {
        switch kind {
        case .session:
            return "session|\(sessionID ?? "")"
        case .task:
            return "task|\(sessionID ?? "")|\(taskID ?? "")"
        case .approval:
            return "approval|\(sessionID ?? "")|\(approvalID ?? "")"
        case .question:
            return "question|\(sessionID ?? "")|\(questionID ?? "")"
        case .review:
            return "review|\(sessionID ?? "")|\(reviewID ?? "")"
        case .synthesisJob:
            return "synthesis_job|\(sessionID ?? "")|\(synthesisJobID ?? "")"
        case .synthesis:
            return "synthesis|\(sessionID ?? "")|\(synthesisID ?? "")"
        }
    }
}

// MARK: - 操作与状态

public enum CrossDeviceAction: String, CaseIterable, Equatable, Sendable {
    case approve
    case reject
    case answerQuestion
    case skipQuestion
    case cancelTask
    case adoptReview
    case startSynthesis
    case cancelSynthesis
}

/// 本机已发起但尚未得到服务端确认的操作。`id` 是本机幂等键，实体通过真实服务端 ID 标识。
public struct CrossDevicePendingOp: Identifiable, Equatable, Hashable, Sendable {
    public let id: String
    public let entity: CrossDeviceEntityRef
    public let action: CrossDeviceAction
    public let baseServerVersion: Int
    public let createdAt: Date?

    public init(
        id: String,
        entity: CrossDeviceEntityRef,
        action: CrossDeviceAction,
        baseServerVersion: Int = 0,
        createdAt: Date? = nil
    ) {
        self.id = id
        self.entity = entity
        self.action = action
        self.baseServerVersion = baseServerVersion
        self.createdAt = createdAt
    }

    public var dedupeKey: String {
        "\(entity.canonicalKey)|\(action.rawValue)"
    }
}

public struct CrossDeviceState: Equatable, Sendable {
    public let deviceID: String
    public let accountID: String
    public var lastSyncedAt: Date?
    public var pendingLocalOps: [CrossDevicePendingOp]
    public var confirmedServerVersion: Int

    public init(
        deviceID: String,
        accountID: String,
        lastSyncedAt: Date? = nil,
        pendingLocalOps: [CrossDevicePendingOp] = [],
        confirmedServerVersion: Int = 0
    ) {
        self.deviceID = deviceID
        self.accountID = accountID
        self.lastSyncedAt = lastSyncedAt
        self.pendingLocalOps = pendingLocalOps
        self.confirmedServerVersion = confirmedServerVersion
    }
}

public enum CrossDeviceOpOutcome: Equatable, Sendable {
    /// 服务端明确确认本次操作已生效。
    case confirmed
    /// 已被另一台设备处理，本机不得重复执行。
    case peerHandled
    /// 待办/操作已失效（不存在或已超时移除）。
    case expired
    /// 服务端确认任务已取消。
    case cancelled
    /// 提问超时后补交：服务端只记录回执，不改变正在生成的回答。
    case acceptedAfterTimeout(note: String)
    /// 服务端明确未执行（例如取消请求未生效或任务已结束）。
    case notApplied(message: String)
    /// 服务端版本冲突：保留本地未确认内容，不覆盖任何一侧。
    case conflict(serverVersion: Int)
    /// 服务端拒绝。
    case rejected(message: String)
    /// 尚无服务端回执或网络未知：保留未决操作，等待重拉权威状态。
    case unknown(message: String)

    /// 是否应从本地未决队列移除：只有拿到服务端确定结果才移除。
    public var removesPendingOp: Bool {
        switch self {
        case .confirmed, .peerHandled, .expired, .cancelled, .acceptedAfterTimeout, .notApplied, .rejected:
            return true
        case .conflict, .unknown:
            return false
        }
    }

    public var isAppliedByServer: Bool {
        switch self {
        case .confirmed, .cancelled:
            return true
        default:
            return false
        }
    }
}

public struct CrossDeviceOpResolution: Equatable, Sendable {
    public let opID: String
    public let entity: CrossDeviceEntityRef
    public let action: CrossDeviceAction
    public let outcome: CrossDeviceOpOutcome

    public init(opID: String, entity: CrossDeviceEntityRef, action: CrossDeviceAction, outcome: CrossDeviceOpOutcome) {
        self.opID = opID
        self.entity = entity
        self.action = action
        self.outcome = outcome
    }

    public var displayMessage: String {
        switch outcome {
        case .confirmed:
            return "服务端已确认生效。"
        case .peerHandled:
            return "已由其他端处理，本机不会重复执行。"
        case .expired:
            return "该操作已失效，本机未执行。"
        case .cancelled:
            return "服务端已确认取消。"
        case .acceptedAfterTimeout(let note):
            let trimmed = note.trimmingCharacters(in: .whitespacesAndNewlines)
            let receipt = trimmed.isEmpty ? "服务端已记录你的补交。" : "服务端回执：\(trimmed)"
            return "已超时，本轮已按假设继续；\(receipt) 补交只记录回执，不会改变正在生成的回答。"
        case .notApplied(let message):
            let trimmed = message.trimmingCharacters(in: .whitespacesAndNewlines)
            return "操作未生效：\(trimmed.isEmpty ? "服务端未确认生效，请以服务端状态为准。" : trimmed)"
        case .conflict(let serverVersion):
            return "版本冲突（服务端版本 \(serverVersion)）：本地内容已保留，未覆盖服务端数据。"
        case .rejected(let message):
            let trimmed = message.trimmingCharacters(in: .whitespacesAndNewlines)
            return "服务端未接受：\(trimmed.isEmpty ? "未给出原因" : trimmed)"
        case .unknown(let message):
            let trimmed = message.trimmingCharacters(in: .whitespacesAndNewlines)
            return "等待服务端确认：\(trimmed.isEmpty ? "请重新拉取权威状态。" : trimmed)"
        }
    }
}

public struct CrossDeviceServerOpResult: Equatable, Sendable {
    public let opID: String
    public let outcome: CrossDeviceOpOutcome
    public let serverVersion: Int

    public init(opID: String, outcome: CrossDeviceOpOutcome, serverVersion: Int = 0) {
        self.opID = opID
        self.outcome = outcome
        self.serverVersion = serverVersion
    }
}

/// 一次权威快照。`connectionLastEventID` 只是 SSE 连接恢复游标，不参与跨设备状态合并。
public struct CrossDeviceServerSnapshot: Equatable, Sendable {
    public let accountID: String
    public let serverVersion: Int
    public let fetchedAt: Date
    public let sessions: [AgentSession]
    public let tasks: [TaskItem]
    public let pendingApprovals: [PendingApproval]
    public let pendingQuestions: [PendingQuestion]
    public let reviewIDs: [String]
    public let synthesisJobIDs: [String]
    public let synthesisIDs: [String]
    public let handledApprovalIDs: Set<String>
    public let handledQuestionIDs: Set<String>
    public let opResults: [String: CrossDeviceServerOpResult]
    public let connectionLastEventID: Int?

    public init(
        accountID: String,
        serverVersion: Int,
        fetchedAt: Date = Date(),
        sessions: [AgentSession] = [],
        tasks: [TaskItem] = [],
        pendingApprovals: [PendingApproval] = [],
        pendingQuestions: [PendingQuestion] = [],
        reviewIDs: [String] = [],
        synthesisJobIDs: [String] = [],
        synthesisIDs: [String] = [],
        handledApprovalIDs: Set<String> = [],
        handledQuestionIDs: Set<String> = [],
        opResults: [String: CrossDeviceServerOpResult] = [:],
        connectionLastEventID: Int? = nil
    ) {
        self.accountID = accountID
        self.serverVersion = serverVersion
        self.fetchedAt = fetchedAt
        self.sessions = sessions
        self.tasks = tasks
        self.pendingApprovals = pendingApprovals
        self.pendingQuestions = pendingQuestions
        self.reviewIDs = reviewIDs
        self.synthesisJobIDs = synthesisJobIDs
        self.synthesisIDs = synthesisIDs
        self.handledApprovalIDs = handledApprovalIDs
        self.handledQuestionIDs = handledQuestionIDs
        self.opResults = opResults
        self.connectionLastEventID = connectionLastEventID
    }
}
