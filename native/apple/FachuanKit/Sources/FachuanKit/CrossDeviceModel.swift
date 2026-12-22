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

// MARK: - 提示与横幅值模型

public enum CrossDeviceNoticeKind: String, CaseIterable, Equatable, Hashable, Sendable {
    case synced
    case pendingLocalOps
    case peerHandled
    case expired
    case offlinePendingRecheck
    case pushUnavailable
    case versionConflict
    case questionTimeoutReceipt
    case notApplied
    case accountMismatch
    case draftLocalOnly
    case draftConflict
    case foregroundRecheck

    /// 所有横幅文案固定由类型生成，不拼入账号、设备、审批号、错误原文等敏感数据。
    public var defaultMessage: String {
        switch self {
        case .synced:
            return "已与服务端同步。"
        case .pendingLocalOps:
            return "仍有未决操作待服务端确认，已保留在本地。"
        case .peerHandled:
            return "已由其他端处理，本机不会重复执行。"
        case .expired:
            return "该操作已失效，本机未执行。"
        case .offlinePendingRecheck:
            return "离线待补查：网络恢复后先重新拉取服务端权威状态，再对齐未决操作。"
        case .pushUnavailable:
            return "当前不支持推送：进程挂起/未运行不保证实时提醒，回到前台会自动补查。"
        case .versionConflict:
            return "版本冲突：已保留本地内容，未覆盖服务端数据。"
        case .questionTimeoutReceipt:
            return "提问已超时：补交只记录回执，不会改变正在生成的回答。"
        case .notApplied:
            return "服务端未确认操作生效，请以服务端状态为准。"
        case .accountMismatch:
            return "账号不一致：本地选择、草稿、待办与缓存保持隔离，未合并。"
        case .draftLocalOnly:
            return "草稿正文默认仅保存在本机，不参与跨设备同步。"
        case .draftConflict:
            return "草稿版本冲突：已保留本机草稿，未自动覆盖。"
        case .foregroundRecheck:
            return "回到前台：已触发服务端状态补查。"
        }
    }

    public var defaultTone: CrossDeviceBannerTone {
        switch self {
        case .synced:
            return .success
        case .peerHandled, .expired, .questionTimeoutReceipt, .foregroundRecheck, .draftLocalOnly:
            return .info
        case .pendingLocalOps, .offlinePendingRecheck, .pushUnavailable, .versionConflict, .notApplied, .accountMismatch, .draftConflict:
            return .warning
        }
    }
}

public enum CrossDeviceBannerTone: String, Equatable, Sendable {
    case neutral
    case info
    case warning
    case success
}

public struct CrossDeviceNotice: Equatable, Hashable, Sendable {
    public let kind: CrossDeviceNoticeKind
    public let message: String
    public let tone: CrossDeviceBannerTone

    public init(kind: CrossDeviceNoticeKind, message: String? = nil, tone: CrossDeviceBannerTone? = nil) {
        self.kind = kind
        self.message = message ?? kind.defaultMessage
        self.tone = tone ?? kind.defaultTone
    }
}

public enum CrossDevicePushAvailability: String, Equatable, Sendable {
    case available
    case unavailable
}

public struct CrossDeviceBannerModel: Equatable, Sendable {
    public let statusText: String
    public let detailText: String?
    public let notices: [CrossDeviceNotice]
    public let tone: CrossDeviceBannerTone
    public let showsRecheckAction: Bool
    public let showsDismissAction: Bool

    public init(
        statusText: String,
        detailText: String? = nil,
        notices: [CrossDeviceNotice] = [],
        tone: CrossDeviceBannerTone = .info,
        showsRecheckAction: Bool = false,
        showsDismissAction: Bool = false
    ) {
        self.statusText = statusText
        self.detailText = detailText
        self.notices = notices
        self.tone = tone
        self.showsRecheckAction = showsRecheckAction
        self.showsDismissAction = showsDismissAction
    }

    public var isVisible: Bool {
        !statusText.isEmpty || !notices.isEmpty
    }

    public var accessibilityLabel: String {
        ([statusText, detailText].compactMap { $0 } + notices.map(\.message))
            .filter { !$0.isEmpty }
            .joined(separator: "；")
    }

    public var peerHandledText: String? {
        notices.first { $0.kind == .peerHandled }?.message
    }

    public var offlinePendingText: String? {
        notices.first { $0.kind == .offlinePendingRecheck }?.message
    }

    public var pushUnavailableText: String? {
        notices.first { $0.kind == .pushUnavailable }?.message
    }

    /// 只接受值入参；传入的任意 notice 文案会被丢弃，按 kind 重建固定文案，避免把敏感原文显示到横幅。
    public static func make(
        state: CrossDeviceState,
        notices: [CrossDeviceNotice] = [],
        isOffline: Bool = false,
        push: CrossDevicePushAvailability = .available
    ) -> CrossDeviceBannerModel {
        var seen: Set<CrossDeviceNoticeKind> = []
        var sanitized: [CrossDeviceNotice] = []
        func append(_ kind: CrossDeviceNoticeKind) {
            guard seen.insert(kind).inserted else { return }
            sanitized.append(CrossDeviceNotice(kind: kind))
        }
        for notice in notices { append(notice.kind) }
        if isOffline { append(.offlinePendingRecheck) }
        if push == .unavailable { append(.pushUnavailable) }
        if !state.pendingLocalOps.isEmpty && !isOffline { append(.pendingLocalOps) }

        let accountMismatch = seen.contains(.accountMismatch)
        let statusText: String
        let detailText: String?
        let tone: CrossDeviceBannerTone
        if accountMismatch {
            statusText = "账号不一致，已隔离"
            detailText = "本地选择、草稿、待办与缓存不会与其他账号混用。"
            tone = .warning
        } else if isOffline {
            statusText = "离线待补查"
            let pending = state.pendingLocalOps.count
            detailText = pending > 0
                ? "有 \(pending) 项未决操作；网络恢复后先重新拉取权威状态，再对齐未决操作。"
                : "网络恢复后先重新拉取服务端权威状态，再对齐未决操作。"
            tone = .warning
        } else if !state.pendingLocalOps.isEmpty {
            statusText = "同步中 · 待确认 \(state.pendingLocalOps.count) 项"
            detailText = "本机操作尚未获得服务端确认，不乐观执行第二次。"
            tone = .info
        } else {
            statusText = "已同步"
            detailText = "操作结果以服务端确认为准。"
            tone = .success
        }

        let showsRecheck = isOffline || !state.pendingLocalOps.isEmpty || push == .unavailable
        let showsDismiss = seen.contains(.peerHandled)
        return CrossDeviceBannerModel(
            statusText: statusText,
            detailText: detailText,
            notices: sanitized,
            tone: tone,
            showsRecheckAction: showsRecheck,
            showsDismissAction: showsDismiss
        )
    }

    public static func make(
        state: CrossDeviceState,
        merge: CrossDeviceMergeResult,
        isOffline: Bool = false,
        push: CrossDevicePushAvailability = .available
    ) -> CrossDeviceBannerModel {
        make(state: state, notices: merge.notices, isOffline: isOffline, push: push)
    }
}

// MARK: - 合并、恢复与冲突结果

public struct CrossDeviceMergeResult: Equatable, Sendable {
    public let state: CrossDeviceState
    public let resolutions: [CrossDeviceOpResolution]
    public let appliedOpIDs: [String]
    public let peerHandledOpIDs: [String]
    public let retainedOpIDs: [String]
    public let peerHandledEntities: [CrossDeviceEntityRef]
    public let notices: [CrossDeviceNotice]
    public let accountMismatch: Bool
    public let requiresAuthoritativeRefresh: Bool

    public init(
        state: CrossDeviceState,
        resolutions: [CrossDeviceOpResolution] = [],
        appliedOpIDs: [String] = [],
        peerHandledOpIDs: [String] = [],
        retainedOpIDs: [String] = [],
        peerHandledEntities: [CrossDeviceEntityRef] = [],
        notices: [CrossDeviceNotice] = [],
        accountMismatch: Bool = false,
        requiresAuthoritativeRefresh: Bool = false
    ) {
        self.state = state
        self.resolutions = resolutions
        self.appliedOpIDs = appliedOpIDs
        self.peerHandledOpIDs = peerHandledOpIDs
        self.retainedOpIDs = retainedOpIDs
        self.peerHandledEntities = peerHandledEntities
        self.notices = notices
        self.accountMismatch = accountMismatch
        self.requiresAuthoritativeRefresh = requiresAuthoritativeRefresh
    }
}

public struct CrossDevicePendingRefresh: Equatable, Sendable {
    public let activeApprovals: [PendingApproval]
    public let activeQuestions: [PendingQuestion]
    public let peerHandledApprovals: [PendingApproval]
    public let peerHandledQuestions: [PendingQuestion]
    public let expiredApprovalIDs: [String]
    public let expiredQuestionIDs: [String]
    public let notices: [CrossDeviceNotice]
    public let accountMismatch: Bool

    public init(
        activeApprovals: [PendingApproval] = [],
        activeQuestions: [PendingQuestion] = [],
        peerHandledApprovals: [PendingApproval] = [],
        peerHandledQuestions: [PendingQuestion] = [],
        expiredApprovalIDs: [String] = [],
        expiredQuestionIDs: [String] = [],
        notices: [CrossDeviceNotice] = [],
        accountMismatch: Bool = false
    ) {
        self.activeApprovals = activeApprovals
        self.activeQuestions = activeQuestions
        self.peerHandledApprovals = peerHandledApprovals
        self.peerHandledQuestions = peerHandledQuestions
        self.expiredApprovalIDs = expiredApprovalIDs
        self.expiredQuestionIDs = expiredQuestionIDs
        self.notices = notices
        self.accountMismatch = accountMismatch
    }

    public var peerHandledEntityRefs: [CrossDeviceEntityRef] {
        peerHandledApprovals.map(CrossDeviceEntityRef.approval)
            + peerHandledQuestions.map(CrossDeviceEntityRef.question)
    }
}

public enum CrossDeviceRecoveryStep: Equatable, Sendable {
    /// 先重拉服务端权威状态，之后才对齐未决操作。
    case refetchAuthoritativeState(accountID: String)
    case alignPendingOps([String])
    /// 仅用于恢复 SSE 连接；`lastEventID` 不是跨设备同步协议，也不会触发重发原问题。
    case resumeConnection(lastEventID: Int)
}

public struct CrossDeviceRecoveryPlan: Equatable, Sendable {
    public let steps: [CrossDeviceRecoveryStep]
    public let pendingOpIDs: [String]
    public let connectionLastEventID: Int?
    public let authoritativeRefreshFirst: Bool
    public let shouldResendOriginalQuestion: Bool
    public let notices: [CrossDeviceNotice]

    public init(
        steps: [CrossDeviceRecoveryStep],
        pendingOpIDs: [String] = [],
        connectionLastEventID: Int? = nil,
        authoritativeRefreshFirst: Bool = true,
        shouldResendOriginalQuestion: Bool = false,
        notices: [CrossDeviceNotice] = []
    ) {
        self.steps = steps
        self.pendingOpIDs = pendingOpIDs
        self.connectionLastEventID = connectionLastEventID
        self.authoritativeRefreshFirst = authoritativeRefreshFirst
        self.shouldResendOriginalQuestion = shouldResendOriginalQuestion
        self.notices = notices
    }
}

public struct CrossDeviceForegroundCheck: Equatable, Sendable {
    public let shouldRecheck: Bool
    public let reason: String
    public let notices: [CrossDeviceNotice]

    public init(shouldRecheck: Bool, reason: String, notices: [CrossDeviceNotice] = []) {
        self.shouldRecheck = shouldRecheck
        self.reason = reason
        self.notices = notices
    }
}

public struct CrossDeviceDraftVersion: Equatable, Sendable {
    public let draftID: String
    public let accountID: String
    public let deviceID: String
    public let revision: Int
    /// 本稿上次与服务端对齐时的版本；用于判断哪一侧真正改过。
    public let baseRevision: Int
    public let updatedAt: Date?

    public init(
        draftID: String,
        accountID: String,
        deviceID: String,
        revision: Int,
        baseRevision: Int = 0,
        updatedAt: Date? = nil
    ) {
        self.draftID = draftID
        self.accountID = accountID
        self.deviceID = deviceID
        self.revision = revision
        self.baseRevision = baseRevision
        self.updatedAt = updatedAt
    }
}

public enum CrossDeviceDraftMergeOutcome: Equatable, Sendable {
    case blocked(message: String)
    case unchanged
    case useLocal(localRevision: Int, serverRevision: Int)
    case useServer(serverRevision: Int)
    case conflictPreserved(local: CrossDeviceDraftVersion, server: CrossDeviceDraftVersion, message: String)
}

public struct CrossDeviceDraftMergeResult: Equatable, Sendable {
    public let outcome: CrossDeviceDraftMergeOutcome
    public let keptDraft: CrossDeviceDraftVersion?
    public let notices: [CrossDeviceNotice]

    public init(
        outcome: CrossDeviceDraftMergeOutcome,
        keptDraft: CrossDeviceDraftVersion? = nil,
        notices: [CrossDeviceNotice] = []
    ) {
        self.outcome = outcome
        self.keptDraft = keptDraft
        self.notices = notices
    }
}

// MARK: - 纯函数合并器

public enum CrossDeviceReconciler {
    // MARK: 账号隔离与本地键

    public static func localKey(
        accountID: String,
        deviceID: String,
        type: CrossDeviceLocalDataType,
        itemID: String
    ) -> CrossDeviceLocalKey {
        CrossDeviceLocalKey(
            accountID: accountID.trimmingCharacters(in: .whitespacesAndNewlines),
            deviceID: deviceID.trimmingCharacters(in: .whitespacesAndNewlines),
            type: type,
            itemID: itemID.trimmingCharacters(in: .whitespacesAndNewlines)
        )
    }

    // MARK: 服务端权威合并

    /// 将本机状态与一次服务端权威快照合并。只按服务端结果计数，不做乐观执行。
    public static func merge(
        state: CrossDeviceState,
        server: CrossDeviceServerSnapshot
    ) -> CrossDeviceMergeResult {
        guard !state.accountID.isEmpty,
              !server.accountID.isEmpty,
              state.accountID == server.accountID else {
            return CrossDeviceMergeResult(
                state: state,
                retainedOpIDs: state.pendingLocalOps.map(\.id),
                notices: [CrossDeviceNotice(kind: .accountMismatch)],
                accountMismatch: true
            )
        }

        let approvalsByID = Dictionary(
            server.pendingApprovals.map { ($0.approvalId, $0) },
            uniquingKeysWith: { first, _ in first }
        )
        let questionsByID = Dictionary(
            server.pendingQuestions.map { ($0.questionId, $0) },
            uniquingKeysWith: { first, _ in first }
        )

        var keptOps: [CrossDevicePendingOp] = []
        var resolutions: [CrossDeviceOpResolution] = []
        var appliedOpIDs: [String] = []
        var peerHandledOpIDs: [String] = []
        var peerHandledEntities: [CrossDeviceEntityRef] = []
        var noticeKinds: [CrossDeviceNoticeKind] = []

        func appendNotice(_ kind: CrossDeviceNoticeKind) {
            if !noticeKinds.contains(kind) { noticeKinds.append(kind) }
        }

        for op in state.pendingLocalOps {
            let outcome: CrossDeviceOpOutcome
            if let result = server.opResults[op.id] {
                outcome = result.outcome
            } else {
                outcome = inferredOutcome(
                    for: op,
                    server: server,
                    approvalsByID: approvalsByID,
                    questionsByID: questionsByID
                )
            }
            let resolution = CrossDeviceOpResolution(
                opID: op.id,
                entity: op.entity,
                action: op.action,
                outcome: outcome
            )
            resolutions.append(resolution)

            if outcome.removesPendingOp {
                if outcome.isAppliedByServer { appliedOpIDs.append(op.id) }
                if case .peerHandled = outcome {
                    peerHandledOpIDs.append(op.id)
                    peerHandledEntities.append(op.entity)
                    appendNotice(.peerHandled)
                }
                switch outcome {
                case .expired:
                    appendNotice(.expired)
                case .acceptedAfterTimeout:
                    appendNotice(.questionTimeoutReceipt)
                case .notApplied, .rejected:
                    appendNotice(.notApplied)
                default:
                    break
                }
            } else {
                keptOps.append(op)
                switch outcome {
                case .conflict:
                    appendNotice(.versionConflict)
                default:
                    appendNotice(.pendingLocalOps)
                }
            }
        }

        if !keptOps.isEmpty && !noticeKinds.contains(.pendingLocalOps) && !noticeKinds.contains(.versionConflict) {
            appendNotice(.pendingLocalOps)
        }

        var nextState = state
        nextState.pendingLocalOps = keptOps
        nextState.confirmedServerVersion = server.serverVersion
        nextState.lastSyncedAt = server.fetchedAt

        return CrossDeviceMergeResult(
            state: nextState,
            resolutions: resolutions,
            appliedOpIDs: appliedOpIDs,
            peerHandledOpIDs: peerHandledOpIDs,
            retainedOpIDs: keptOps.map(\.id),
            peerHandledEntities: peerHandledEntities,
            notices: noticeKinds.map { CrossDeviceNotice(kind: $0) },
            accountMismatch: false,
            requiresAuthoritativeRefresh: !keptOps.isEmpty
        )
    }

    /// 刷新待办时识别另一端已处理的条目：从本机待办移除并标 `peerHandled`，不误报成自己执行。
    public static func refreshPending(
        state: CrossDeviceState,
        localApprovals: [PendingApproval],
        localQuestions: [PendingQuestion],
        server: CrossDeviceServerSnapshot
    ) -> CrossDevicePendingRefresh {
        guard !state.accountID.isEmpty,
              !server.accountID.isEmpty,
              state.accountID == server.accountID else {
            return CrossDevicePendingRefresh(
                notices: [CrossDeviceNotice(kind: .accountMismatch)],
                accountMismatch: true
            )
        }

        let serverApprovalIDs = Set(server.pendingApprovals.map(\.approvalId))
        let serverQuestionByID = Dictionary(
            server.pendingQuestions.map { ($0.questionId, $0) },
            uniquingKeysWith: { first, _ in first }
        )

        var peerApprovals: [PendingApproval] = []
        var expiredApprovalIDs: [String] = []
        for approval in localApprovals {
            if serverApprovalIDs.contains(approval.approvalId) { continue }
            if server.handledApprovalIDs.contains(approval.approvalId) {
                peerApprovals.append(approval)
            } else {
                expiredApprovalIDs.append(approval.approvalId)
            }
        }

        var activeQuestions: [PendingQuestion] = []
        var peerQuestions: [PendingQuestion] = []
        var expiredQuestionIDs: [String] = []
        for question in server.pendingQuestions {
            let submitted = question.submitted?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            if submitted.isEmpty {
                activeQuestions.append(question)
            } else {
                peerQuestions.append(question)
            }
        }
        for question in localQuestions {
            let submitted = serverQuestionByID[question.questionId]?.submitted?
                .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            if !submitted.isEmpty {
                if !peerQuestions.contains(where: { $0.questionId == question.questionId }) {
                    peerQuestions.append(question)
                }
                continue
            }
            if serverQuestionByID[question.questionId] != nil { continue }
            if server.handledQuestionIDs.contains(question.questionId) {
                if !peerQuestions.contains(where: { $0.questionId == question.questionId }) {
                    peerQuestions.append(question)
                }
            } else {
                expiredQuestionIDs.append(question.questionId)
            }
        }

        var notices: [CrossDeviceNotice] = []
        if !peerApprovals.isEmpty || !peerQuestions.isEmpty {
            notices.append(CrossDeviceNotice(kind: .peerHandled))
        }
        if !expiredApprovalIDs.isEmpty || !expiredQuestionIDs.isEmpty {
            notices.append(CrossDeviceNotice(kind: .expired))
        }
        return CrossDevicePendingRefresh(
            activeApprovals: server.pendingApprovals,
            activeQuestions: activeQuestions,
            peerHandledApprovals: peerApprovals,
            peerHandledQuestions: peerQuestions,
            expiredApprovalIDs: expiredApprovalIDs,
            expiredQuestionIDs: expiredQuestionIDs,
            notices: notices,
            accountMismatch: false
        )
    }

    // MARK: 回执解释

    /// 提问回执：超时后补交只解释回执，绝不承诺改变正在生成的回答。
    public static func resolveQuestionAnswer(
        op: CrossDevicePendingOp,
        receipt: QuestionAnswerReceipt,
        question: PendingQuestion? = nil
    ) -> CrossDeviceOpResolution {
        let outcome: CrossDeviceOpOutcome
        if receipt.success {
            outcome = .confirmed
        } else if receipt.accepted == true {
            let note = receipt.note?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            outcome = .acceptedAfterTimeout(note: note)
        } else if let error = receipt.error?.trimmingCharacters(in: .whitespacesAndNewlines), !error.isEmpty {
            outcome = .rejected(message: error)
        } else if question?.submitted?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty == false {
            outcome = .peerHandled
        } else {
            outcome = .unknown(message: "回答是否送达未知，请重新同步确认，不自动重发原问题。")
        }
        return CrossDeviceOpResolution(opID: op.id, entity: op.entity, action: op.action, outcome: outcome)
    }

    /// 取消回执：只有服务端确认取消才算成功；未生效或任务已结束时不得冒充取消成功。
    public static func resolveCancel(
        op: CrossDevicePendingOp,
        receipt: TaskCancelReceipt,
        task: TaskItem? = nil
    ) -> CrossDeviceOpResolution {
        let receiptState = TaskItem.State.parse(receipt.taskState)
        let taskState = task?.state ?? .unknown
        let terminalState: TaskItem.State? = {
            if receiptState.isTerminal { return receiptState }
            if taskState.isTerminal { return taskState }
            return nil
        }()

        let outcome: CrossDeviceOpOutcome
        if receipt.success {
            if receiptState == .cancelled {
                outcome = .cancelled
            } else if receipt.taskState.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                      terminalState == nil || terminalState == .cancelled {
                // 服务端 success 且没有返回冲突的终态：按取消已确认处理。
                outcome = .cancelled
            } else if let terminalState, terminalState != .cancelled {
                outcome = .notApplied(message: "服务端任务状态为 \(terminalState.rawValue)，取消未生效。")
            } else {
                outcome = .unknown(message: "取消回执缺少已取消状态，待服务端补查。")
            }
        } else {
            let message = receipt.message.trimmingCharacters(in: .whitespacesAndNewlines)
            if let terminalState, terminalState != .cancelled {
                let detail = message.isEmpty ? "服务端任务状态为 \(terminalState.rawValue)。" : "\(message)（服务端任务状态为 \(terminalState.rawValue)）"
                outcome = .notApplied(message: detail)
            } else {
                outcome = .notApplied(message: message.isEmpty ? "服务端未确认取消。" : message)
            }
        }
        return CrossDeviceOpResolution(opID: op.id, entity: op.entity, action: op.action, outcome: outcome)
    }

    // MARK: 离线恢复 / 前台补查 / 推送说明

    /// 断网恢复：先重拉权威状态对齐未决操作；`lastEventID` 只用于连接恢复，不重发原问题。
    public static func recoveryPlan(
        state: CrossDeviceState,
        connectionLastEventID: Int? = nil
    ) -> CrossDeviceRecoveryPlan {
        let pendingIDs = state.pendingLocalOps.map(\.id)
        var steps: [CrossDeviceRecoveryStep] = [
            .refetchAuthoritativeState(accountID: state.accountID),
        ]
        if !pendingIDs.isEmpty {
            steps.append(.alignPendingOps(pendingIDs))
        }
        if let cursor = connectionLastEventID, cursor > 0 {
            steps.append(.resumeConnection(lastEventID: cursor))
        }
        return CrossDeviceRecoveryPlan(
            steps: steps,
            pendingOpIDs: pendingIDs,
            connectionLastEventID: connectionLastEventID,
            authoritativeRefreshFirst: true,
            shouldResendOriginalQuestion: false,
            notices: [CrossDeviceNotice(kind: .offlinePendingRecheck)]
        )
    }

    /// iOS 挂起后回到前台一律补查；推送不可用时明确提示不保证实时提醒。
    public static func foregroundRecheck(
        state: CrossDeviceState,
        push: CrossDevicePushAvailability = .unavailable
    ) -> CrossDeviceForegroundCheck {
        var notices: [CrossDeviceNotice] = [CrossDeviceNotice(kind: .foregroundRecheck)]
        if push == .unavailable {
            notices.append(CrossDeviceNotice(kind: .pushUnavailable))
        }
        if !state.pendingLocalOps.isEmpty {
            notices.append(CrossDeviceNotice(kind: .pendingLocalOps))
        }
        let reason: String
        if state.pendingLocalOps.isEmpty {
            reason = "回到前台补查：进程挂起期间可能错过状态变化，先重新拉取服务端权威状态。"
        } else {
            reason = "回到前台补查：先重新拉取服务端权威状态，再对齐 \(state.pendingLocalOps.count) 项未决操作。"
        }
        return CrossDeviceForegroundCheck(shouldRecheck: true, reason: reason, notices: notices)
    }

    public static func pushNotice(for availability: CrossDevicePushAvailability) -> String? {
        switch availability {
        case .available:
            return nil
        case .unavailable:
            return CrossDeviceNoticeKind.pushUnavailable.defaultMessage
        }
    }

    // MARK: 草稿合并（默认关闭）

    /// 草稿正文默认不同步；显式开启后，双端各自修改产生冲突时保留本机草稿，不自动覆盖。
    public static func mergeDraft(
        local: CrossDeviceDraftVersion?,
        server: CrossDeviceDraftVersion?,
        policy: CrossDeviceSyncPolicy = .default
    ) -> CrossDeviceDraftMergeResult {
        guard policy.allows(.draftBody) else {
            return CrossDeviceDraftMergeResult(
                outcome: .blocked(message: "草稿正文默认仅保存在本机，不参与跨设备同步。"),
                keptDraft: local,
                notices: [CrossDeviceNotice(kind: .draftLocalOnly)]
            )
        }

        switch (local, server) {
        case (nil, nil):
            return CrossDeviceDraftMergeResult(outcome: .unchanged)
        case (let local?, nil):
            return CrossDeviceDraftMergeResult(
                outcome: .useLocal(localRevision: local.revision, serverRevision: 0),
                keptDraft: local
            )
        case (nil, let server?):
            return CrossDeviceDraftMergeResult(
                outcome: .useServer(serverRevision: server.revision),
                keptDraft: server
            )
        case (let local?, let server?):
            guard local.draftID == server.draftID, local.accountID == server.accountID else {
                let sameAccount = local.accountID == server.accountID
                let kind: CrossDeviceNoticeKind = sameAccount ? .draftConflict : .accountMismatch
                let message = sameAccount
                    ? "草稿标识不一致：已保留本机草稿，未合并。"
                    : "账号不一致：草稿保持本机隔离，未合并。"
                return CrossDeviceDraftMergeResult(
                    outcome: .blocked(message: message),
                    keptDraft: local,
                    notices: [CrossDeviceNotice(kind: kind)]
                )
            }
            if local.revision == server.revision {
                return CrossDeviceDraftMergeResult(outcome: .unchanged, keptDraft: local)
            }
            if local.revision == local.baseRevision, server.revision != local.baseRevision {
                return CrossDeviceDraftMergeResult(
                    outcome: .useServer(serverRevision: server.revision),
                    keptDraft: server
                )
            }
            if server.revision == local.baseRevision, local.revision != local.baseRevision {
                return CrossDeviceDraftMergeResult(
                    outcome: .useLocal(localRevision: local.revision, serverRevision: server.revision),
                    keptDraft: local
                )
            }
            return CrossDeviceDraftMergeResult(
                outcome: .conflictPreserved(
                    local: local,
                    server: server,
                    message: "草稿版本冲突：已保留本机草稿与服务端版本，未自动覆盖。"
                ),
                keptDraft: local,
                notices: [CrossDeviceNotice(kind: .draftConflict)]
            )
        }
    }

    // MARK: 无回执时的推断

    private static func inferredOutcome(
        for op: CrossDevicePendingOp,
        server: CrossDeviceServerSnapshot,
        approvalsByID: [String: PendingApproval],
        questionsByID: [String: PendingQuestion]
    ) -> CrossDeviceOpOutcome {
        let entity = op.entity
        switch entity.kind {
        case .approval:
            guard let approvalID = entity.approvalID, !approvalID.isEmpty else {
                return .unknown(message: "审批 ID 缺失，无法对齐。")
            }
            if approvalsByID[approvalID] != nil {
                return .unknown(message: "服务端仍显示待处理，等待确认。")
            }
            if server.handledApprovalIDs.contains(approvalID) {
                return .peerHandled
            }
            return .expired

        case .question:
            guard let questionID = entity.questionID, !questionID.isEmpty else {
                return .unknown(message: "提问 ID 缺失，无法对齐。")
            }
            if let question = questionsByID[questionID] {
                let submitted = question.submitted?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                if !submitted.isEmpty {
                    return .peerHandled
                }
                return .unknown(message: "服务端仍显示待回答，等待确认。")
            }
            if server.handledQuestionIDs.contains(questionID) {
                return .peerHandled
            }
            return .expired

        case .task:
            let task = server.tasks.first { item in
                if let sid = entity.sessionID, item.sessionId == sid { return true }
                if let tid = entity.taskID, item.taskId == tid { return true }
                return false
            }
            guard let task else { return .expired }
            switch op.action {
            case .cancelTask:
                switch task.state {
                case .cancelled:
                    // 没拿到本操作的确认回执时不把它算作本机生效，按服务端已处理对待。
                    return .peerHandled
                case .succeeded, .failed:
                    return .notApplied(message: "服务端任务状态为 \(task.state.rawValue)，取消未生效。")
                case .queued, .running, .unknown:
                    return .unknown(message: "服务端任务仍在进行，等待取消确认。")
                }
            default:
                return .unknown(message: "等待服务端确认任务操作。")
            }

        case .review:
            guard let reviewID = entity.reviewID, !reviewID.isEmpty else {
                return .unknown(message: "评审 ID 缺失，无法对齐。")
            }
            return server.reviewIDs.contains(reviewID)
                ? .unknown(message: "评审仍存在，等待服务端确认采纳结果。")
                : .expired

        case .synthesisJob:
            guard let jobID = entity.synthesisJobID, !jobID.isEmpty else {
                return .unknown(message: "综合任务 ID 缺失，无法对齐。")
            }
            return server.synthesisJobIDs.contains(jobID)
                ? .unknown(message: "综合任务仍存在，等待服务端确认状态。")
                : .expired

        case .synthesis:
            guard let synthesisID = entity.synthesisID, !synthesisID.isEmpty else {
                return .unknown(message: "综合结论 ID 缺失，无法对齐。")
            }
            return server.synthesisIDs.contains(synthesisID)
                ? .unknown(message: "综合结论已存在，等待服务端确认。")
                : .expired

        case .session:
            guard let sessionID = entity.sessionID, !sessionID.isEmpty else {
                return .unknown(message: "会话 ID 缺失，无法对齐。")
            }
            return server.sessions.contains(where: { $0.sessionId == sessionID })
                ? .unknown(message: "会话仍存在，等待服务端确认。")
                : .expired
        }
    }
}
