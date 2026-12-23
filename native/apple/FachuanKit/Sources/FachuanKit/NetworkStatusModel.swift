import Foundation

/// 设备接口状态（只表示本机接口是否可用，不等于服务器可达）。
public enum NetworkPathStatus: String, Sendable, Equatable {
    case unknown
    case satisfied
    case unsatisfied
}

/// 传输失败分类：设备离线与服务器不可达分开，timeout 不算离线。
public enum TransportFailureKind: Equatable, Sendable {
    case offline
    case hostNotFound
    case serverNotResponding
    case connectionLost
}

/// 基于 `URLError.Code` 与设备路径的纯分类器（禁止用 localizedDescription 做字符串匹配）。
public enum TransportFailureClassifier {
    public static func classify(_ error: URLError, path: NetworkPathStatus) -> TransportFailureKind? {
        switch error.code {
        case .cancelled:
            return nil
        case .notConnectedToInternet, .dataNotAllowed, .callIsActive, .internationalRoamingOff:
            return .offline
        case .cannotFindHost, .dnsLookupFailed:
            return path == .unsatisfied ? .offline : .hostNotFound
        case .cannotConnectToHost, .timedOut:
            return path == .unsatisfied ? .offline : .serverNotResponding
        case .networkConnectionLost:
            return path == .unsatisfied ? .offline : .connectionLost
        default:
            return path == .unsatisfied ? .offline : .serverNotResponding
        }
    }
}

/// 冷启动秒开的本地加密只读缓存展示状态。
public enum NetworkCacheState: Equatable, Sendable {
    case none
    case cachedSessions
    case cachedHistory
}

/// 离线恢复瞬间的待决上下文；只传布尔，不传业务内容。
public struct NetworkRecoveredContext: Equatable, Sendable {
    public let hadPendingWork: Bool

    public init(hadPendingWork: Bool) {
        self.hadPendingWork = hadPendingWork
    }
}

public enum NetworkStatusKind: Equatable, Sendable {
    case offline
    case serverUnreachable
    case cachedOnly
    case taskSyncStale
    case recovered
}

public enum NetworkStatusTone: Equatable, Sendable {
    case info
    case warning
    case success
    case neutral
}

/// 用户点「知道了」后的收起凭据：按 `(kind, offlineEpoch)` 记忆。
/// 离线只收起本轮离线；恢复后的服务器不可达/任务未同步/只读缓存提示不受影响。
public struct NetworkStatusDismissal: Equatable, Sendable {
    public let kind: NetworkStatusKind
    public let offlineEpoch: Int

    public init(kind: NetworkStatusKind, offlineEpoch: Int) {
        self.kind = kind
        self.offlineEpoch = offlineEpoch
    }
}

/// 单一网络/可达性横幅的纯值模型。
///
/// 所有文案固定由类型生成，不拼入错误原文、账号、会话 ID 或 URL；
/// 只提供只读「重新核对」与「知道了」，重试入口唯一保留在 `RunStatusView` / `errorBanner`。
public struct NetworkStatusModel: Equatable, Sendable {
    public let kind: NetworkStatusKind
    public let tone: NetworkStatusTone
    public let title: String
    public let detail: String?
    public let showsRecheckAction: Bool
    public let showsDismissAction: Bool
    public let isVisible: Bool
    public let accessibilityLabel: String

    public init(
        kind: NetworkStatusKind,
        tone: NetworkStatusTone,
        title: String,
        detail: String?,
        showsRecheckAction: Bool,
        showsDismissAction: Bool,
        isVisible: Bool,
        accessibilityLabel: String? = nil
    ) {
        self.kind = kind
        self.tone = tone
        self.title = title
        self.detail = detail
        self.showsRecheckAction = showsRecheckAction
        self.showsDismissAction = showsDismissAction
        self.isVisible = isVisible
        if let accessibilityLabel {
            self.accessibilityLabel = accessibilityLabel
        } else {
            self.accessibilityLabel = [title, detail].compactMap { $0 }.joined(separator: "，")
        }
    }

    /// 是否被用户「知道了」收起：只匹配同一类且同一离线 epoch。
    /// `.offline` 在下一轮离线（epoch 自增）自动重新出现；其它类型只收起当前这一类。
    public func isSuppressed(
        by dismissal: NetworkStatusDismissal?,
        currentOfflineEpoch: Int
    ) -> Bool {
        guard let dismissal else { return false }
        return kind == dismissal.kind && dismissal.offlineEpoch == currentOfflineEpoch
    }

    /// 显示/隐藏优先级：errorBanner 可见 → 让位；path unknown → 隐藏；
    /// unsatisfied → 按待重试/在飞/缓存/无缓存换文案；satisfied 且失败晚于成功 → 服务器不可达（不写“离线”）。
    public static func make(
        path: NetworkPathStatus,
        lastFailureKind: TransportFailureKind?,
        lastFailureAt: Date?,
        lastSuccessAt: Date?,
        cacheState: NetworkCacheState,
        isStreaming: Bool,
        runStatus: RunStatus?,
        taskSyncStaleConnectivity: Bool,
        hasErrorBanner: Bool,
        justRecovered: NetworkRecoveredContext?
    ) -> NetworkStatusModel? {
        guard !hasErrorBanner else { return nil }

        switch path {
        case .unknown:
            return nil
        case .unsatisfied:
            return offlineModel(cacheState: cacheState, isStreaming: isStreaming, runStatus: runStatus)
        case .satisfied:
            break
        }

        if let justRecovered {
            return recoveredModel(justRecovered)
        }
        if taskSyncStaleConnectivity {
            return NetworkStatusModel(
                kind: .taskSyncStale,
                tone: .warning,
                title: "任务状态未同步",
                detail: "网络正常，但任务状态同步失败；请点「重新核对」",
                showsRecheckAction: true,
                showsDismissAction: true,
                isVisible: true
            )
        }
        if let lastFailureKind, lastFailureKind != .offline, let failureAt = lastFailureAt,
           lastSuccessAt == nil || failureAt > (lastSuccessAt ?? .distantPast) {
            return serverUnreachableModel
        }
        if cacheState != .none {
            return cachedOnlyModel
        }
        return nil
    }

    private static func offlineModel(
        cacheState: NetworkCacheState,
        isStreaming: Bool,
        runStatus: RunStatus?
    ) -> NetworkStatusModel {
        if let runStatus, runStatus.canRetry || runStatus.retryAfter != nil {
            return NetworkStatusModel(
                kind: .offline,
                tone: .warning,
                title: "当前离线，原消息未确认送达",
                detail: "原稿已保留；恢复后请在下方点「重试同次发送」",
                showsRecheckAction: true,
                showsDismissAction: true,
                isVisible: true
            )
        }
        if isStreaming {
            return NetworkStatusModel(
                kind: .offline,
                tone: .warning,
                title: "网络已断开，本轮可能中断",
                detail: "已保留本地内容；恢复后先核对状态，不会自动重发",
                showsRecheckAction: true,
                showsDismissAction: true,
                isVisible: true
            )
        }
        if cacheState != .none {
            return NetworkStatusModel(
                kind: .offline,
                tone: .warning,
                title: "当前离线",
                detail: "正在显示本地加密只读缓存；恢复后只同步内容，不会自动重发消息",
                showsRecheckAction: true,
                showsDismissAction: true,
                isVisible: true
            )
        }
        return NetworkStatusModel(
            kind: .offline,
            tone: .warning,
            title: "当前离线",
            detail: "可继续编辑草稿；联网后再发送",
            showsRecheckAction: true,
            showsDismissAction: true,
            isVisible: true
        )
    }

    private static func recoveredModel(_ context: NetworkRecoveredContext) -> NetworkStatusModel {
        if context.hadPendingWork {
            return NetworkStatusModel(
                kind: .recovered,
                tone: .success,
                title: "网络已恢复",
                detail: "未自动重发；请先核对会话，再决定是否重试",
                showsRecheckAction: true,
                showsDismissAction: false,
                isVisible: true
            )
        }
        return NetworkStatusModel(
            kind: .recovered,
            tone: .success,
            title: "网络已恢复",
            detail: nil,
            showsRecheckAction: false,
            showsDismissAction: false,
            isVisible: true
        )
    }

    private static var serverUnreachableModel: NetworkStatusModel {
        NetworkStatusModel(
            kind: .serverUnreachable,
            tone: .warning,
            title: "服务器暂时无法连接",
            detail: "设备网络正常，但服务未响应；请检查网络/VPN 或稍后重试",
            showsRecheckAction: true,
            showsDismissAction: true,
            isVisible: true
        )
    }

    private static var cachedOnlyModel: NetworkStatusModel {
        NetworkStatusModel(
            kind: .cachedOnly,
            tone: .info,
            title: "正在显示本地加密只读缓存",
            detail: "联网后自动同步最新内容；不会自动重发消息",
            showsRecheckAction: false,
            showsDismissAction: true,
            isVisible: true
        )
    }
}
