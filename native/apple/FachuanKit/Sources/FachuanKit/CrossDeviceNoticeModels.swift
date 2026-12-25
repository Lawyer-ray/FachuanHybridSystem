import Foundation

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
