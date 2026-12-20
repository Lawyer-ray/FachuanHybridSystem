import Foundation

// MARK: - 多窗口会话状态

/// 窗口当前选中的目标：已有会话或本窗口新建的本地稿。选择只属于该窗口。
public enum WindowSelection: Hashable, Sendable, Codable {
    case session(String)
    case localDraft(UUID)

    public var sessionID: String? {
        if case .session(let id) = self { return id }
        return nil
    }
}

/// 窗口内阅读位置：顶部消息 ID 与是否贴底。只属于窗口，不写入草稿。
public struct WindowReadingPosition: Equatable, Sendable, Codable {
    public var topMessageID: String?
    public var isAtBottom: Bool

    public init(topMessageID: String? = nil, isAtBottom: Bool = true) {
        self.topMessageID = topMessageID
        self.isAtBottom = isAtBottom
    }
}

/// 单个窗口的独立会话状态。
///
/// 每个窗口用自己的 `token` 标识，独立保存当前选择、各目标的阅读位置与草稿；
/// 不存在所有窗口共用的 `currentSessionId`。账户、认证代次与任务索引统一放在
/// `WindowSessionCoordinator.shared`，窗口不各自复制。
public struct WindowSessionState: Identifiable, Equatable, Sendable {
    public let token: UUID
    public private(set) var selection: WindowSelection
    public private(set) var readingPositions: [WindowSelection: WindowReadingPosition]
    public private(set) var drafts: [WindowSelection: String]

    public init(token: UUID = UUID(), selection: WindowSelection = .localDraft(UUID())) {
        self.token = token
        self.selection = selection
        readingPositions = [selection: WindowReadingPosition()]
        drafts = [selection: ""]
    }

    public var id: UUID { token }

    /// 本窗口自己的当前会话 ID；别的窗口切换会话不会改写它。
    public var currentSessionId: String? { selection.sessionID }

    public var currentReadingPosition: WindowReadingPosition { readingPosition(for: selection) }
    public var currentDraft: String { draft(for: selection) }

    public mutating func select(_ selection: WindowSelection) {
        self.selection = selection
        if readingPositions[selection] == nil {
            readingPositions[selection] = WindowReadingPosition()
        }
        if drafts[selection] == nil {
            drafts[selection] = ""
        }
    }

    public func readingPosition(for selection: WindowSelection) -> WindowReadingPosition {
        readingPositions[selection] ?? WindowReadingPosition()
    }

    public mutating func remember(_ position: WindowReadingPosition, for selection: WindowSelection) {
        readingPositions[selection] = position
    }

    public mutating func rememberCurrentReadingPosition(_ position: WindowReadingPosition) {
        remember(position, for: selection)
    }

    public func draft(for selection: WindowSelection) -> String {
        drafts[selection] ?? ""
    }

    public mutating func updateDraft(_ text: String, for selection: WindowSelection) {
        drafts[selection] = text
    }

    public mutating func updateCurrentDraft(_ text: String) {
        updateDraft(text, for: selection)
    }
}

/// 跨窗口共享的任务索引条目：只保存路由标识，不保存案名、文件名或正文。
public struct SharedTaskIndexEntry: Identifiable, Equatable, Sendable {
    public let taskID: String
    public let sessionID: String
    public let isActive: Bool

    public var id: String { taskID }

    public init(taskID: String, sessionID: String, isActive: Bool) {
        self.taskID = taskID
        self.sessionID = sessionID
        self.isActive = isActive
    }
}

/// 所有窗口共用的任务索引；任一窗口或后台任务更新后，其余窗口立即看到同一份。
public struct SharedTaskIndex: Equatable, Sendable {
    public private(set) var entries: [String: SharedTaskIndexEntry]

    public init(_ entries: [SharedTaskIndexEntry] = []) {
        self.entries = Dictionary(entries.map { ($0.taskID, $0) }, uniquingKeysWith: { _, newer in newer })
    }

    public var orderedEntries: [SharedTaskIndexEntry] {
        entries.values.sorted { $0.taskID < $1.taskID }
    }

    public var activeSessionIDs: Set<String> {
        Set(entries.values.filter(\.isActive).map(\.sessionID))
    }

    public func entry(for taskID: String) -> SharedTaskIndexEntry? {
        entries[taskID]
    }

    public mutating func upsert(_ entry: SharedTaskIndexEntry) {
        entries[entry.taskID] = entry
    }

    public mutating func remove(taskID: String) {
        entries.removeValue(forKey: taskID)
    }
}

/// 同一登录会话内所有窗口共享的上下文：账户、认证代次与任务索引。
public struct WindowSharedServices: Equatable, Sendable {
    public let account: AccountNamespace
    /// 重新登录或切换账号后换新；旧窗口不能借旧代次继续访问。
    public let authGeneration: UUID
    public var taskIndex: SharedTaskIndex

    public init(account: AccountNamespace,
                authGeneration: UUID = UUID(),
                taskIndex: SharedTaskIndex = SharedTaskIndex()) {
        self.account = account
        self.authGeneration = authGeneration
        self.taskIndex = taskIndex
    }
}

/// 多窗口状态容器：共享上下文只有一份，窗口状态按 token 隔离。
///
/// 所有对选择、阅读位置和草稿的读写都必须指明窗口 token，因此不存在一个
/// 被所有窗口同时改写的全局 `currentSessionId`。未知 token 的写入一律返回 `false`。
public struct WindowSessionCoordinator: Equatable, Sendable {
    public private(set) var shared: WindowSharedServices
    public private(set) var windows: [UUID: WindowSessionState]

    public init(shared: WindowSharedServices) {
        self.shared = shared
        windows = [:]
    }

    /// 打开新窗口。同一 token 已存在时返回原窗口状态，不允许另一窗口借重复 token 抢写。
    @discardableResult
    public mutating func openWindow(
        token: UUID = UUID(),
        selection: WindowSelection = .localDraft(UUID())
    ) -> WindowSessionState {
        if let existing = windows[token] { return existing }
        let state = WindowSessionState(token: token, selection: selection)
        windows[token] = state
        return state
    }

    public func window(_ token: UUID) -> WindowSessionState? {
        windows[token]
    }

    public mutating func closeWindow(_ token: UUID) {
        windows.removeValue(forKey: token)
    }

    public func currentSessionId(in token: UUID) -> String? {
        windows[token]?.currentSessionId
    }

    @discardableResult
    public mutating func select(_ selection: WindowSelection, in token: UUID) -> Bool {
        guard var state = windows[token] else { return false }
        state.select(selection)
        windows[token] = state
        return true
    }

    public func readingPosition(for selection: WindowSelection? = nil, in token: UUID) -> WindowReadingPosition? {
        guard let state = windows[token] else { return nil }
        return state.readingPosition(for: selection ?? state.selection)
    }

    @discardableResult
    public mutating func rememberReadingPosition(
        _ position: WindowReadingPosition,
        for selection: WindowSelection? = nil,
        in token: UUID
    ) -> Bool {
        guard var state = windows[token] else { return false }
        state.remember(position, for: selection ?? state.selection)
        windows[token] = state
        return true
    }

    public func draft(for selection: WindowSelection? = nil, in token: UUID) -> String? {
        guard let state = windows[token] else { return nil }
        return state.draft(for: selection ?? state.selection)
    }

    @discardableResult
    public mutating func updateDraft(
        _ text: String,
        for selection: WindowSelection? = nil,
        in token: UUID
    ) -> Bool {
        guard var state = windows[token] else { return false }
        state.updateDraft(text, for: selection ?? state.selection)
        windows[token] = state
        return true
    }

    /// 共享任务索引的更新对所有窗口同时生效。
    public mutating func updateTaskIndex(_ change: (inout SharedTaskIndex) -> Void) {
        change(&shared.taskIndex)
    }

    /// 账号/认证代次变化统一替换共享上下文；窗口仍各自保有自己的选择与草稿。
    public mutating func replaceShared(
        account: AccountNamespace,
        authGeneration: UUID,
        taskIndex: SharedTaskIndex = SharedTaskIndex()
    ) {
        shared = WindowSharedServices(account: account, authGeneration: authGeneration, taskIndex: taskIndex)
    }
}

// MARK: - 草稿并发写入策略

/// 一次草稿写入：编辑器基于 `baseRevision` 修改文字。
public struct DraftWrite: Equatable, Sendable {
    public let baseRevision: UInt64
    public let text: String

    public init(baseRevision: UInt64, text: String) {
        self.baseRevision = baseRevision
        self.text = text
    }
}

/// 版本冲突：当前稿保持原样，冲突里同时保留当前与传入的文字和版本，等待用户显式处理。
public struct DraftConflict: Equatable, Sendable {
    public let baseRevision: UInt64
    public let currentRevision: UInt64
    public let currentText: String
    public let incomingText: String

    public init(baseRevision: UInt64, currentRevision: UInt64, currentText: String, incomingText: String) {
        self.baseRevision = baseRevision
        self.currentRevision = currentRevision
        self.currentText = currentText
        self.incomingText = incomingText
    }
}

public enum DraftMergeOutcome: Equatable, Sendable {
    /// 基准版本与当前稿一致：写入成功，revision 递增。
    case applied(revision: UInt64)
    /// 基准版本不一致：不覆盖当前稿，冲突内容完整保留。
    case conflict(DraftConflict)
}

public struct DraftMergeResult: Equatable, Sendable {
    public let draft: ComposerDraft
    public let outcome: DraftMergeOutcome

    public init(draft: ComposerDraft, outcome: DraftMergeOutcome) {
        self.draft = draft
        self.outcome = outcome
    }

    public var didApply: Bool {
        if case .applied = outcome { return true }
        return false
    }

    public var conflict: DraftConflict? {
        if case .conflict(let conflict) = outcome { return conflict }
        return nil
    }
}

/// 草稿版本闸门：只有 `baseRevision == draft.revision` 才可写；过期写入绝不静默覆盖。
public enum DraftMergePolicy {
    public static func applying(_ write: DraftWrite, to draft: ComposerDraft) -> DraftMergeResult {
        guard write.baseRevision == draft.revision else {
            return DraftMergeResult(
                draft: draft,
                outcome: .conflict(
                    DraftConflict(
                        baseRevision: write.baseRevision,
                        currentRevision: draft.revision,
                        currentText: draft.text,
                        incomingText: write.text
                    )
                )
            )
        }
        var updated = draft
        updated.text = write.text
        updated.revision &+= 1
        return DraftMergeResult(draft: updated, outcome: .applied(revision: updated.revision))
    }
}

// MARK: - 隐私遮罩状态

public enum AppVisibility: String, Equatable, Sendable {
    case active
    case inactive
    case background
}

/// 一次解锁尝试的结果。拒权与传感器不可用都必须停留在遮罩态。
public enum PrivacyUnlockAttempt: Equatable, Sendable {
    case unlock
    case denied
    case sensorUnavailable
}

/// 已记录的解锁失败原因；与 `PrivacyUnlockAttempt` 分开，成功不会残留其中。
public enum PrivacyUnlockBlock: String, Equatable, Sendable {
    case denied
    case sensorUnavailable
}

public enum PrivacyShieldReason: String, Hashable, CaseIterable, Sendable {
    case background
    case locked
    case accountChanged
    case permissionDenied
    case sensorUnavailable
}

/// 供 `PrivacyShieldView` 映射固定文案的解锁提示，不含任何业务文本。
public enum PrivacyUnlockPrompt: Equatable, Sendable {
    case unlockRequired
    case retryAuthentication
    case manualSignIn
    case accountChanged
}

public enum PrivacyShieldEvent: Equatable, Sendable {
    case phaseChanged(AppVisibility)
    case deviceLockChanged(Bool)
    case accountChanged(String?)
    case unlockAttempt(PrivacyUnlockAttempt)
    case lockNow
}

/// 隐私遮罩状态机：后台、未解锁、账号变更都会同时遮住敏感内容与缩略图；
/// 解锁拒权、传感器不可用、认证成功前的前后台变化都保持遮罩，安全降级。
public struct PrivacyShieldState: Equatable, Sendable {
    public private(set) var phase: AppVisibility
    public private(set) var isDeviceLocked: Bool
    public private(set) var isUnlocked: Bool
    public private(set) var accountID: String?
    public private(set) var accountChanged: Bool
    public private(set) var unlockBlock: PrivacyUnlockBlock?

    public init(
        accountID: String? = nil,
        phase: AppVisibility = .active,
        isDeviceLocked: Bool = false,
        isUnlocked: Bool = true
    ) {
        self.accountID = accountID
        self.phase = phase
        self.isDeviceLocked = isDeviceLocked
        // 非活跃或设备已锁定时，即使调用方传 true 也不能视为已解锁。
        self.isUnlocked = isUnlocked && phase == .active && !isDeviceLocked
        accountChanged = false
        unlockBlock = nil
    }

    public var reasons: Set<PrivacyShieldReason> {
        var result: Set<PrivacyShieldReason> = []
        if phase != .active { result.insert(.background) }
        if isDeviceLocked || !isUnlocked { result.insert(.locked) }
        if accountChanged { result.insert(.accountChanged) }
        switch unlockBlock {
        case .denied: result.insert(.permissionDenied)
        case .sensorUnavailable: result.insert(.sensorUnavailable)
        case nil: break
        }
        return result
    }

    public var isShielded: Bool { !reasons.isEmpty }

    /// 遮罩必须同时盖住敏感内容与缩略图/预览。
    public var coversSensitiveContent: Bool { isShielded }
    public var coversThumbnails: Bool { isShielded }

    public var unlockPrompt: PrivacyUnlockPrompt? {
        guard isShielded else { return nil }
        switch unlockBlock {
        case .denied: return .retryAuthentication
        case .sensorUnavailable: return .manualSignIn
        case nil: return accountChanged ? .accountChanged : .unlockRequired
        }
    }

    public mutating func handle(_ event: PrivacyShieldEvent) {
        switch event {
        case .phaseChanged(let newPhase):
            phase = newPhase
            if newPhase != .active {
                isUnlocked = false
                unlockBlock = nil
            }
        case .deviceLockChanged(let locked):
            isDeviceLocked = locked
            if locked {
                isUnlocked = false
                unlockBlock = nil
            }
        case .accountChanged(let newAccountID):
            guard newAccountID != accountID else { return }
            accountID = newAccountID
            accountChanged = true
            isUnlocked = false
            unlockBlock = nil
        case .unlockAttempt(let attempt):
            switch attempt {
            case .unlock:
                // 后台或设备仍锁定时的「成功」不可信，继续保持遮罩。
                guard phase == .active, !isDeviceLocked else { return }
                isUnlocked = true
                accountChanged = false
                unlockBlock = nil
            case .denied:
                unlockBlock = .denied
                isUnlocked = false
            case .sensorUnavailable:
                unlockBlock = .sensorUnavailable
                isUnlocked = false
            }
        case .lockNow:
            isUnlocked = false
            unlockBlock = nil
        }
    }
}

// MARK: - 通知隐私策略

/// 可在锁屏/横幅出现的事件种类；标题与正文是固定通用文案，不接收业务文本。
public enum PrivacyNotificationKind: String, CaseIterable, Equatable, Sendable {
    case taskSucceeded
    case taskFailed
    case taskCancelled
    case taskUpdated
    case approvalPending
    case questionPending

    public var title: String {
        switch self {
        case .taskSucceeded: return "后台任务已完成"
        case .taskFailed: return "后台任务未完成"
        case .taskCancelled: return "后台任务已取消"
        case .taskUpdated: return "后台任务状态更新"
        case .approvalPending: return "有一项操作等待处理"
        case .questionPending: return "有一项提问等待处理"
        }
    }

    public var body: String {
        switch self {
        case .taskSucceeded: return "一项后台任务已完成，打开法穿查看。"
        case .taskFailed: return "一项后台任务未完成，打开法穿查看。"
        case .taskCancelled: return "一项后台任务已取消。"
        case .taskUpdated: return "一项后台任务状态已更新，打开法穿查看。"
        case .approvalPending: return "有一项操作等待你的处理，打开法穿查看。"
        case .questionPending: return "有一项提问等待你的回答，打开法穿查看。"
        }
    }
}

/// 通知载荷只允许携带路由标识；标题和正文无法包含姓名、案名、文件名或正文。
public struct PrivacyNotification: Equatable, Sendable {
    public static let allowedUserInfoKeys: Set<String> = ["sessionId", "accountID", "noticeID"]

    public let kind: PrivacyNotificationKind
    public let title: String
    public let body: String
    public let accountID: String
    public let sessionID: String
    public let noticeID: String

    let userInfo: [String: String]

    init(kind: PrivacyNotificationKind, accountID: String, sessionID: String, noticeID: String) {
        self.kind = kind
        title = kind.title
        body = kind.body
        self.accountID = accountID
        self.sessionID = sessionID
        self.noticeID = noticeID
        userInfo = ["sessionId": sessionID, "accountID": accountID, "noticeID": noticeID]
    }

    /// 供通知投递层使用的载荷；键集合永远限定在 `allowedUserInfoKeys` 内。
    public var routingUserInfo: [String: String] { userInfo }

    /// 防御性校验：标题/正文是否泄露给定敏感值（姓名、案名、文件名、正文片段等）。
    public func leaks(anyOf sensitiveValues: [String]) -> Bool {
        let copy = "\(title)\n\(body)"
        return sensitiveValues.contains { value in
            let trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty else { return false }
            return copy.localizedCaseInsensitiveContains(trimmed)
        }
    }
}

public enum PrivacyNotificationTapOutcome: Equatable, Sendable {
    /// 只导航到对应会话；绝不产生批准、审批或执行动作。
    case navigate(accountID: String, sessionID: String)
    /// 当前未解锁或不在前台：先记下路由，解锁后再跳转。
    case deferredUntilUnlocked(accountID: String, sessionID: String)
    /// 载荷非法、未登录或账号不匹配：丢弃。
    case ignored
}

public enum PrivacyNotificationPolicy {
    /// 生成通知：只接收路由 ID 与事件种类，因此不可能带出姓名、案名、文件名或正文。
    public static func notification(
        kind: PrivacyNotificationKind,
        accountID: String,
        sessionID: String,
        noticeID: String
    ) -> PrivacyNotification? {
        let account = accountID.trimmingCharacters(in: .whitespacesAndNewlines)
        let session = sessionID.trimmingCharacters(in: .whitespacesAndNewlines)
        let notice = noticeID.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !account.isEmpty, !session.isEmpty, !notice.isEmpty, !session.contains("/") else { return nil }
        return PrivacyNotification(kind: kind, accountID: account, sessionID: session, noticeID: notice)
    }

    /// 点击通知只产生跳转决策：忽略载荷里的 approve / approved / action 等动作键，
    /// 不读取也不执行任何审批。账号不匹配或未登录一律丢弃。
    public static func handleTap(
        userInfo: [String: String],
        currentAccountID: String?,
        isUnlocked: Bool,
        isAppActive: Bool
    ) -> PrivacyNotificationTapOutcome {
        guard let accountID = nonEmpty(userInfo["accountID"]),
              let sessionID = nonEmpty(userInfo["sessionId"]),
              !sessionID.contains("/") else {
            return .ignored
        }
        guard let currentAccountID, currentAccountID == accountID else { return .ignored }
        guard isUnlocked, isAppActive else {
            return .deferredUntilUnlocked(accountID: accountID, sessionID: sessionID)
        }
        return .navigate(accountID: accountID, sessionID: sessionID)
    }

    private static func nonEmpty(_ raw: String?) -> String? {
        let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return trimmed.isEmpty ? nil : trimmed
    }
}

// MARK: - 分享 / 扫描 / 语音进入草稿

public enum DraftIntakeSource: String, CaseIterable, Equatable, Sendable {
    case share
    case scan
    case voice
}

/// 用户对本次系统能力的明确选择；只有 `.granted` 表示用户明确授权。
public enum DraftIntakeAuthorization: Equatable, Sendable {
    case notChosen
    case granted
    case denied
    case sensorUnavailable
}

/// 待发稿：用户明确授权后暂存的内容，始终需要用户再次确认发送。
public struct PendingIntakeDraft: Equatable, Sendable {
    public let source: DraftIntakeSource
    public let text: String
    /// 恒为 true：分享、扫描、语音只填充待发稿，不会自动发送。
    public let requiresExplicitSend: Bool

    init(source: DraftIntakeSource, text: String) {
        self.source = source
        self.text = text
        requiresExplicitSend = true
    }
}

public enum DraftIntakeDecision: Equatable, Sendable {
    /// 用户明确授权：进入待发稿，等待再次确认。
    case staged(PendingIntakeDraft)
    /// 未选择授权、拒权或传感器不可用：不生成待发稿，退回普通输入。
    case ordinaryInput
}

public enum DraftIntakePolicy {
    public static func decide(
        source: DraftIntakeSource,
        authorization: DraftIntakeAuthorization,
        content: String?
    ) -> DraftIntakeDecision {
        guard authorization == .granted else { return .ordinaryInput }
        guard let content, !content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return .ordinaryInput
        }
        return .staged(PendingIntakeDraft(source: source, text: content))
    }
}

// MARK: - 系统扩展与权限评审闸门

/// 需要完成安全/隐私评审后才可露出正式设置的系统能力面。
public enum PlatformExtensionCapability: String, CaseIterable, Hashable, Sendable {
    case systemExtension
    case appGroup
    case urlScheme
    case entitlement
}

public enum ExtensionReviewStatus: String, Equatable, Sendable {
    case pending
    case approved
    case rejected
}

/// 评审闸门：系统扩展、App Group、URL scheme、entitlement 任一项未评审通过，
/// 就不显示正式设置；未记录的能力按 `.pending` 处理。
public struct ExtensionReviewGate: Equatable, Sendable {
    public static let allCapabilities = Set(PlatformExtensionCapability.allCases)

    public private(set) var statuses: [PlatformExtensionCapability: ExtensionReviewStatus]

    public init(statuses: [PlatformExtensionCapability: ExtensionReviewStatus] = [:]) {
        self.statuses = statuses
    }

    public func status(for capability: PlatformExtensionCapability) -> ExtensionReviewStatus {
        statuses[capability] ?? .pending
    }

    public var pendingCapabilities: Set<PlatformExtensionCapability> {
        Self.allCapabilities.filter { status(for: $0) == .pending }
    }

    public var approvedCapabilities: Set<PlatformExtensionCapability> {
        Self.allCapabilities.filter { status(for: $0) == .approved }
    }

    /// 单项能力的正式设置只在评审通过后显示；未评审或驳回都不显示。
    public func showsSetting(for capability: PlatformExtensionCapability) -> Bool {
        status(for: capability) == .approved
    }

    /// 正式设置入口要求四类能力全部评审通过；任何一项未评审或驳回都不露出。
    public var showsOfficialSettings: Bool {
        Self.allCapabilities.allSatisfy { status(for: $0) == .approved }
    }

    public mutating func record(_ status: ExtensionReviewStatus, for capability: PlatformExtensionCapability) {
        statuses[capability] = status
    }
}
