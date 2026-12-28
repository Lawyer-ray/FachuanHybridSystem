// 法穿 Bot 视图的领域切片配置：把 112 个散装入参归拢为 4 个职责清晰的值切片，
// 保持 FachuanKitUI 与 CopilotStore 解耦，同时降低调用方与 SwiftUI diff 的心智与构造开销。
import Foundation
import SwiftUI
import FachuanKit

/// 统一「技能与 MCP」页面的 MCP 领域切片（数据与增删改/测活/全局审批回调聚合）。
public struct BotMcpSlice {
    public var overview: McpServerListOut
    public var globalApprovalMode: GlobalApprovalMode
    public var onRefresh: (() async -> Void)?
    public var onCreate: ((McpServerCreateRequest) async throws -> ExternalMcpServerOut)?
    public var onUpdate: ((String, McpServerUpdateRequest) async throws -> ExternalMcpServerOut)?
    public var onToggle: ((String, Bool) async throws -> ExternalMcpServerOut)?
    public var onProbe: ((String) async throws -> McpServerProbeOut)?
    public var onDelete: ((String) async throws -> Void)?
    public var onSetGlobalApprovalMode: ((GlobalApprovalMode) async throws -> Void)?

    public init(
        overview: McpServerListOut = McpServerListOut(),
        globalApprovalMode: GlobalApprovalMode = .ask,
        onRefresh: (() async -> Void)? = nil,
        onCreate: ((McpServerCreateRequest) async throws -> ExternalMcpServerOut)? = nil,
        onUpdate: ((String, McpServerUpdateRequest) async throws -> ExternalMcpServerOut)? = nil,
        onToggle: ((String, Bool) async throws -> ExternalMcpServerOut)? = nil,
        onProbe: ((String) async throws -> McpServerProbeOut)? = nil,
        onDelete: ((String) async throws -> Void)? = nil,
        onSetGlobalApprovalMode: ((GlobalApprovalMode) async throws -> Void)? = nil
    ) {
        self.overview = overview
        self.globalApprovalMode = globalApprovalMode
        self.onRefresh = onRefresh
        self.onCreate = onCreate
        self.onUpdate = onUpdate
        self.onToggle = onToggle
        self.onProbe = onProbe
        self.onDelete = onDelete
        self.onSetGlobalApprovalMode = onSetGlobalApprovalMode
    }
}

/// 注入到视图树的全局审批模式上下文，供 `ComposerToolbar` 一键切换，无需层层透传。
public struct FachuanGlobalApprovalContext: @unchecked Sendable {
    public let mode: GlobalApprovalMode
    public let onSetMode: ((GlobalApprovalMode) async throws -> Void)?

    public init(mode: GlobalApprovalMode = .ask, onSetMode: ((GlobalApprovalMode) async throws -> Void)? = nil) {
        self.mode = mode
        self.onSetMode = onSetMode
    }
}

private struct FachuanGlobalApprovalKey: EnvironmentKey {
    static let defaultValue = FachuanGlobalApprovalContext()
}

public extension EnvironmentValues {
    var fachuanGlobalApproval: FachuanGlobalApprovalContext {
        get { self[FachuanGlobalApprovalKey.self] }
        set { self[FachuanGlobalApprovalKey.self] = newValue }
    }
}

/// 左侧会话树、归属范围、专业 Bot 与账号操作切片。
public struct BotSessionSlice {
    public var sessions: [AgentSession]
    public var currentSessionId: String?
    public var scopeOptions: [ScopeOption]
    public var selectedScope: SessionScope
    public var currentScope: SessionScope?
    public var userName: String?
    public var pendingSessionIds: Set<String>
    public var runningSessionIds: Set<String>
    public var usageSummary: UsageSummary?
    public var bots: [AgentBotSummary]

    public var onSelectSession: (String) -> Void
    public var onNewSession: (SessionScope) -> Void
    public var onDeleteSession: (String) -> Void
    public var onRenameSession: ((String, String) -> Void)?
    public var onSelectScope: ((SessionScope) -> Void)?
    public var onLogout: (() -> Void)?
    public var onSelectBot: ((AgentBotSummary) -> Void)?
    /// iOS 下拉刷新会话列表回调。
    public var onRefreshSessions: (() async -> Void)?
    /// iOS 打开原生设置面板回调。
    public var onOpenSettings: (() -> Void)?

    public init(
        sessions: [AgentSession],
        currentSessionId: String?,
        scopeOptions: [ScopeOption] = [],
        selectedScope: SessionScope = .chat,
        currentScope: SessionScope? = nil,
        userName: String? = nil,
        pendingSessionIds: Set<String> = [],
        runningSessionIds: Set<String> = [],
        usageSummary: UsageSummary? = nil,
        bots: [AgentBotSummary] = [],
        onSelectSession: @escaping (String) -> Void,
        onNewSession: @escaping (SessionScope) -> Void = { _ in },
        onDeleteSession: @escaping (String) -> Void,
        onRenameSession: ((String, String) -> Void)? = nil,
        onSelectScope: ((SessionScope) -> Void)? = nil,
        onLogout: (() -> Void)? = nil,
        onSelectBot: ((AgentBotSummary) -> Void)? = nil,
        onRefreshSessions: (() async -> Void)? = nil,
        onOpenSettings: (() -> Void)? = nil
    ) {
        self.sessions = sessions
        self.currentSessionId = currentSessionId
        self.scopeOptions = scopeOptions
        self.selectedScope = selectedScope
        self.currentScope = currentScope
        self.userName = userName
        self.pendingSessionIds = pendingSessionIds
        self.runningSessionIds = runningSessionIds
        self.usageSummary = usageSummary
        self.bots = bots
        self.onSelectSession = onSelectSession
        self.onNewSession = onNewSession
        self.onDeleteSession = onDeleteSession
        self.onRenameSession = onRenameSession
        self.onSelectScope = onSelectScope
        self.onLogout = onLogout
        self.onSelectBot = onSelectBot
        self.onRefreshSessions = onRefreshSessions
        self.onOpenSettings = onOpenSettings
    }
}

/// 主消息流、流式控制、审批/提问、模型与技能操作切片。
public struct BotConversationSlice {
    public var messages: [CopilotMessage]
    public var isStreaming: Bool
    public var isLoadingHistory: Bool
    public var hasOlder: Bool
    public var isLoadingOlder: Bool
    public var approvals: [PendingApproval]
    public var questions: [PendingQuestion]
    public var approvalEntries: [String: PendingEntry]
    public var questionEntries: [String: PendingEntry]
    public var backends: [BackendOption]
    public var selectedBackend: String?
    public var selectedModel: String
    public var selectedThinkingLevel: String
    public var selectedAgents: [AgentSpec]
    public var contextUsage: ContextUsage
    public var isCompacting: Bool
    public var queuedSteers: [String]
    public var isSteering: Bool
    public var canSteer: Bool
    public var skills: [SkillOut]
    public var hasSession: Bool
    public var background: BackgroundOut?
    public var uiActionBanner: (action: String, state: String)?
    public var uiActionPath: String?
    public var errorMessage: String?
    public var lastErrorDetail: String?
    public var quoteReplacement: PendingQuoteReplacement?
    public var turnOutputTokens: Int
    public var turnInputTokens: Int
    public var reviewSynthesis: ReviewSynthesisView?
    public var crossDeviceBanner: CrossDeviceBannerModel?
    public var messageCacheNamespace: String?
    /// 旧字段：保留兼容（视图不再读取，内嵌蓝条已由单一 `NetworkStatusBanner` 取代）。
    public var offlineCacheBanner: String?
    /// 单一网络/可达性横幅模型（nil 不显示）。
    public var networkStatus: NetworkStatusModel?
    public var onNetworkRecheck: (() -> Void)?
    public var onNetworkDismiss: (() -> Void)?
    /// 传给 ComposerView 的设备路径状态与传输失败分类（仅影响 `@` 菜单提示）。
    public var networkPathStatus: NetworkPathStatus
    public var transportFailureKind: TransportFailureKind?

    public var onStop: () -> Void
    public var onApprove: (String, Bool, String) -> Void
    public var onAnswer: (String, [QuestionAnswerItem], Bool) -> Void
    public var onRevokeQueued: (() -> Void)?
    public var onRegenerate: ((Int, RegenerateMode) -> Void)?
    public var onCancelTool: ((String) -> Void)?
    public var onRate: ((Int, String) -> Void)?
    public var onSelectBackend: ((String) -> Void)?
    public var onSelectModel: ((String) -> Void)?
    public var onSelectThinkingLevel: ((String) -> Void)?
    public var onSelectAgents: (([AgentSpec]) -> Void)?
    public var onCompact: (() -> Void)?
    public var onMentionQuery: ((String) async -> [MentionCandidate])?
    public var onManageSkills: (() -> Void)?
    public var onToggleSkill: ((String, Bool) -> Void)?
    public var onCreateSkill: ((SkillCreateRequest) async throws -> SkillOut)?
    public var onDeleteSkill: ((String) async throws -> Void)?
    public var mcp: BotMcpSlice
    public var onDismissError: (() -> Void)?
    public var onRetry: ((UUID) -> Void)?
    public var onLoadOlder: (() -> Void)?
    /// C13：顶栏「取消排队」与任务中心同源——返回服务端回执映射后的 `TaskCancelOutcome`。
    public var onCancelTask: ((String) async -> TaskCancelOutcome)?
    public var onLoadFolder: ((SessionScope, String) async -> FolderEntries)?
    /// 历史附件下载：按 `(当前会话 id, attachment_id)` 取原件（后端校验登录用户 + 会话归属）。
    /// nil = 不提供下载入口，气泡附件 chip 保持静态只读（旧构造与单测兼容）。
    public var onDownloadAttachment: ((String, String) async throws -> DownloadedFolderFile)?
    public var onInsertToDraft: ((String) -> Void)?
    public var onEditAndResend: ((CopilotMessage) -> Void)?
    public var onCopyToNewSession: ((String) -> Void)?
    public var onQuoteEvidence: ((SelectionQuote) -> Void)?
    public var onInsertExcerpt: ((String) -> Void)?
    public var onConfirmQuoteReplacement: (() -> Void)?
    public var onCancelQuoteReplacement: (() -> Void)?
    public var onCrossDeviceRecheck: (() -> Void)?
    public var onCrossDeviceDismiss: (() -> Void)?
    /// 单条活跃流式气泡的叶子文本缓冲查询器：仅正在生成的 `MessageRow` 订阅，外层大视图保持 0Hz 刷新。
    public var liveStreamBuffer: ((String) -> StreamingMessageBuffer?)?
    /// 滚动交互活跃态变更回调：用户触控板/滚轮滑动时暂缓把流式增量发布到 UI，停滚立刻补齐。
    public var onScrollInteractionChange: ((Bool) -> Void)?

    public init(
        messages: [CopilotMessage],
        isStreaming: Bool,
        isLoadingHistory: Bool = false,
        hasOlder: Bool = false,
        isLoadingOlder: Bool = false,
        approvals: [PendingApproval] = [],
        questions: [PendingQuestion] = [],
        approvalEntries: [String: PendingEntry] = [:],
        questionEntries: [String: PendingEntry] = [:],
        backends: [BackendOption] = [],
        selectedBackend: String? = nil,
        selectedModel: String = "",
        selectedThinkingLevel: String = "",
        selectedAgents: [AgentSpec] = [],
        contextUsage: ContextUsage = ContextUsage(),
        isCompacting: Bool = false,
        queuedSteers: [String] = [],
        isSteering: Bool = false,
        canSteer: Bool = true,
        skills: [SkillOut] = [],
        hasSession: Bool = false,
        background: BackgroundOut? = nil,
        uiActionBanner: (action: String, state: String)? = nil,
        uiActionPath: String? = nil,
        errorMessage: String? = nil,
        lastErrorDetail: String? = nil,
        quoteReplacement: PendingQuoteReplacement? = nil,
        turnOutputTokens: Int = 0,
        turnInputTokens: Int = 0,
        reviewSynthesis: ReviewSynthesisView? = nil,
        crossDeviceBanner: CrossDeviceBannerModel? = nil,
        messageCacheNamespace: String? = nil,
        offlineCacheBanner: String? = nil,
        networkStatus: NetworkStatusModel? = nil,
        onNetworkRecheck: (() -> Void)? = nil,
        onNetworkDismiss: (() -> Void)? = nil,
        networkPathStatus: NetworkPathStatus = .unknown,
        transportFailureKind: TransportFailureKind? = nil,
        onStop: @escaping () -> Void,
        onApprove: @escaping (String, Bool, String) -> Void,
        onAnswer: @escaping (String, [QuestionAnswerItem], Bool) -> Void,
        onRevokeQueued: (() -> Void)? = nil,
        onRegenerate: ((Int, RegenerateMode) -> Void)? = nil,
        onCancelTool: ((String) -> Void)? = nil,
        onRate: ((Int, String) -> Void)? = nil,
        onSelectBackend: ((String) -> Void)? = nil,
        onSelectModel: ((String) -> Void)? = nil,
        onSelectThinkingLevel: ((String) -> Void)? = nil,
        onSelectAgents: (([AgentSpec]) -> Void)? = nil,
        onCompact: (() -> Void)? = nil,
        onMentionQuery: ((String) async -> [MentionCandidate])? = nil,
        onManageSkills: (() -> Void)? = nil,
        onToggleSkill: ((String, Bool) -> Void)? = nil,
        onCreateSkill: ((SkillCreateRequest) async throws -> SkillOut)? = nil,
        onDeleteSkill: ((String) async throws -> Void)? = nil,
        mcp: BotMcpSlice = BotMcpSlice(),
        onDismissError: (() -> Void)? = nil,
        onRetry: ((UUID) -> Void)? = nil,
        onLoadOlder: (() -> Void)? = nil,
        onCancelTask: ((String) async -> TaskCancelOutcome)? = nil,
        onLoadFolder: ((SessionScope, String) async -> FolderEntries)? = nil,
        onDownloadAttachment: ((String, String) async throws -> DownloadedFolderFile)? = nil,
        onInsertToDraft: ((String) -> Void)? = nil,
        onEditAndResend: ((CopilotMessage) -> Void)? = nil,
        onCopyToNewSession: ((String) -> Void)? = nil,
        onQuoteEvidence: ((SelectionQuote) -> Void)? = nil,
        onInsertExcerpt: ((String) -> Void)? = nil,
        onConfirmQuoteReplacement: (() -> Void)? = nil,
        onCancelQuoteReplacement: (() -> Void)? = nil,
        onCrossDeviceRecheck: (() -> Void)? = nil,
        onCrossDeviceDismiss: (() -> Void)? = nil,
        liveStreamBuffer: ((String) -> StreamingMessageBuffer?)? = nil,
        onScrollInteractionChange: ((Bool) -> Void)? = nil
    ) {
        self.messages = messages
        self.isStreaming = isStreaming
        self.isLoadingHistory = isLoadingHistory
        self.hasOlder = hasOlder
        self.isLoadingOlder = isLoadingOlder
        self.approvals = approvals
        self.questions = questions
        self.approvalEntries = approvalEntries
        self.questionEntries = questionEntries
        self.backends = backends
        self.selectedBackend = selectedBackend
        self.selectedModel = selectedModel
        self.selectedThinkingLevel = selectedThinkingLevel
        self.selectedAgents = selectedAgents
        self.contextUsage = contextUsage
        self.isCompacting = isCompacting
        self.queuedSteers = queuedSteers
        self.isSteering = isSteering
        self.canSteer = canSteer
        self.skills = skills
        self.hasSession = hasSession
        self.background = background
        self.uiActionBanner = uiActionBanner
        self.uiActionPath = uiActionPath
        self.errorMessage = errorMessage
        self.lastErrorDetail = lastErrorDetail
        self.quoteReplacement = quoteReplacement
        self.turnOutputTokens = turnOutputTokens
        self.turnInputTokens = turnInputTokens
        self.reviewSynthesis = reviewSynthesis
        self.crossDeviceBanner = crossDeviceBanner
        self.messageCacheNamespace = messageCacheNamespace
        self.offlineCacheBanner = offlineCacheBanner
        self.networkStatus = networkStatus
        self.onNetworkRecheck = onNetworkRecheck
        self.onNetworkDismiss = onNetworkDismiss
        self.networkPathStatus = networkPathStatus
        self.transportFailureKind = transportFailureKind
        self.onStop = onStop
        self.onApprove = onApprove
        self.onAnswer = onAnswer
        self.onRevokeQueued = onRevokeQueued
        self.onRegenerate = onRegenerate
        self.onCancelTool = onCancelTool
        self.onRate = onRate
        self.onSelectBackend = onSelectBackend
        self.onSelectModel = onSelectModel
        self.onSelectThinkingLevel = onSelectThinkingLevel
        self.onSelectAgents = onSelectAgents
        self.onCompact = onCompact
        self.onMentionQuery = onMentionQuery
        self.onManageSkills = onManageSkills
        self.onToggleSkill = onToggleSkill
        self.onCreateSkill = onCreateSkill
        self.onDeleteSkill = onDeleteSkill
        self.mcp = mcp
        self.onDismissError = onDismissError
        self.onRetry = onRetry
        self.onLoadOlder = onLoadOlder
        self.onCancelTask = onCancelTask
        self.onLoadFolder = onLoadFolder
        self.onDownloadAttachment = onDownloadAttachment
        self.onInsertToDraft = onInsertToDraft
        self.onEditAndResend = onEditAndResend
        self.onCopyToNewSession = onCopyToNewSession
        self.onQuoteEvidence = onQuoteEvidence
        self.onInsertExcerpt = onInsertExcerpt
        self.onConfirmQuoteReplacement = onConfirmQuoteReplacement
        self.onCancelQuoteReplacement = onCancelQuoteReplacement
        self.onCrossDeviceRecheck = onCrossDeviceRecheck
        self.onCrossDeviceDismiss = onCrossDeviceDismiss
        self.liveStreamBuffer = liveStreamBuffer
        self.onScrollInteractionChange = onScrollInteractionChange
    }
}

/// 写回结果未确认后，壳层请求成果区重新定位到可信文件锚点的一次性触发器。
/// 只携带已通过 `WritePreflight.hasFileAnchor` 校验的锚点；消费方仍按 `DocumentKey` 再校验。
public struct WorkspaceReopenRequest: Equatable, Sendable {
    public var id: UUID
    public var ownerKind: String
    public var ownerID: Int
    public var subpath: String

    public init(id: UUID = UUID(), ownerKind: String, ownerID: Int, subpath: String) {
        self.id = id
        self.ownerKind = ownerKind
        self.ownerID = ownerID
        self.subpath = subpath
    }
}

/// 右侧成果区、原件预览、候选稿写回、快照时间线与案件记忆切片。
public struct BotWorkspaceSlice {
    public var workspaceAccount: AccountNamespace
    public var snapshotTimeline: SnapshotTimelineState?
    public var writeBackEnabled: Bool
    public var memoryTargets: [MemoryNoteTarget]

    public var onOpenSource: ((String, Int, Citation) -> Void)?
    /// 成果区开合状态回传壳层（驱动菜单动态标题「显示成果区 / 隐藏成果区」）。
    public var onInspectorOpenChange: ((Bool) -> Void)?
    public var onLoadFolderFile: ((String, Int, String) async throws -> DownloadedFolderFile)?
    public var onOpenCaseContext: (() -> Void)?
    public var onOpenInWeb: ((String) -> Void)?
    public var onRequestWriteBack: ((String, SessionScope?) -> Void)?
    public var onRequestStructuredWriteBack: ((WorkspaceWriteBackRequest) -> Void)?
    public var onSnapshotAnchorChange: (((ownerKind: String, ownerId: Int, subpath: String)?) -> Void)?
    public var onTimelineRefresh: (() -> Void)?
    public var onTimelineSelect: ((Int?) -> Void)?
    public var onTimelineCompare: ((Int) -> Void)?
    public var onTimelineRestore: ((Int) -> Void)?
    public var onPublishMemory: ((MemoryNoteDraft) -> MemoryNotePublishOutcome)?
    public var onConfirmMemoryFact: ((MemoryNoteDraft) -> MemoryNoteConfirmOutcome)?
    public var onPublishMemoryAsync: ((MemoryNoteDraft) async -> MemoryNotePublishOutcome)?
    public var onConfirmMemoryFactAsync: ((MemoryNoteDraft) async -> MemoryNoteConfirmOutcome)?
    /// C5：写回受阻后的「重新打开成果区核对」一次性触发器（UUID 去重）。
    public var reopenTrigger: WorkspaceReopenRequest?

    public init(
        workspaceAccount: AccountNamespace = .temporary,
        snapshotTimeline: SnapshotTimelineState? = nil,
        writeBackEnabled: Bool = false,
        memoryTargets: [MemoryNoteTarget] = [],
        onOpenSource: ((String, Int, Citation) -> Void)? = nil,
        onInspectorOpenChange: ((Bool) -> Void)? = nil,
        onLoadFolderFile: ((String, Int, String) async throws -> DownloadedFolderFile)? = nil,
        onOpenCaseContext: (() -> Void)? = nil,
        onOpenInWeb: ((String) -> Void)? = nil,
        onRequestWriteBack: ((String, SessionScope?) -> Void)? = nil,
        onRequestStructuredWriteBack: ((WorkspaceWriteBackRequest) -> Void)? = nil,
        onSnapshotAnchorChange: (((ownerKind: String, ownerId: Int, subpath: String)?) -> Void)? = nil,
        onTimelineRefresh: (() -> Void)? = nil,
        onTimelineSelect: ((Int?) -> Void)? = nil,
        onTimelineCompare: ((Int) -> Void)? = nil,
        onTimelineRestore: ((Int) -> Void)? = nil,
        onPublishMemory: ((MemoryNoteDraft) -> MemoryNotePublishOutcome)? = nil,
        onConfirmMemoryFact: ((MemoryNoteDraft) -> MemoryNoteConfirmOutcome)? = nil,
        onPublishMemoryAsync: ((MemoryNoteDraft) async -> MemoryNotePublishOutcome)? = nil,
        onConfirmMemoryFactAsync: ((MemoryNoteDraft) async -> MemoryNoteConfirmOutcome)? = nil,
        reopenTrigger: WorkspaceReopenRequest? = nil
    ) {
        self.workspaceAccount = workspaceAccount
        self.snapshotTimeline = snapshotTimeline
        self.writeBackEnabled = writeBackEnabled
        self.memoryTargets = memoryTargets
        self.onOpenSource = onOpenSource
        self.onInspectorOpenChange = onInspectorOpenChange
        self.onLoadFolderFile = onLoadFolderFile
        self.onOpenCaseContext = onOpenCaseContext
        self.onOpenInWeb = onOpenInWeb
        self.onRequestWriteBack = onRequestWriteBack
        self.onRequestStructuredWriteBack = onRequestStructuredWriteBack
        self.onSnapshotAnchorChange = onSnapshotAnchorChange
        self.onTimelineRefresh = onTimelineRefresh
        self.onTimelineSelect = onTimelineSelect
        self.onTimelineCompare = onTimelineCompare
        self.onTimelineRestore = onTimelineRestore
        self.onPublishMemory = onPublishMemory
        self.onConfirmMemoryFact = onConfirmMemoryFact
        self.onPublishMemoryAsync = onPublishMemoryAsync
        self.onConfirmMemoryFactAsync = onConfirmMemoryFactAsync
        self.reopenTrigger = reopenTrigger
    }
}

/// 应用级任务中心、窗口命令与微信来件切片。
public struct BotTaskCenterSlice {
    public var windowToken: UUID?
    /// 所在标签是否激活（Web 标签下 Bot 视图仍在视图树内，命令通知须按此拦截）。
    public var isActive: Bool
    public var accountKey: String?
    public var openTaskCenterTrigger: UUID?
    public var tasks: [TaskItem]
    public var backgroundById: [String: BackgroundOut]
    public var synthesisJobs: [SynthesisTaskCenterRegistration]
    public var sessionScopes: [String: SessionScope]
    public var wechatIntakeRecords: [WeChatIntakeRecord]
    public var wechatIntakeTotal: Int?
    /// 任务监控器是否有刷新轮在途（任务中心「同步中…」busy 态）。
    public var isResyncing: Bool

    public var onOpenTaskCenter: (() -> Void)?
    public var onResync: (() -> Void)?
    public var onCancel: ((String) async -> TaskCancelOutcome)?
    public var onAskAboutIntake: ((WeChatIntakeRecord) -> Void)?
    public var onOpenIntakeInWeb: ((WeChatIntakeRecord) -> Void)?

    public init(
        windowToken: UUID? = nil,
        isActive: Bool = true,
        accountKey: String? = nil,
        openTaskCenterTrigger: UUID? = nil,
        tasks: [TaskItem] = [],
        backgroundById: [String: BackgroundOut] = [:],
        synthesisJobs: [SynthesisTaskCenterRegistration] = [],
        sessionScopes: [String: SessionScope] = [:],
        wechatIntakeRecords: [WeChatIntakeRecord] = [],
        wechatIntakeTotal: Int? = nil,
        isResyncing: Bool = false,
        onOpenTaskCenter: (() -> Void)? = nil,
        onResync: (() -> Void)? = nil,
        onCancel: ((String) async -> TaskCancelOutcome)? = nil,
        onAskAboutIntake: ((WeChatIntakeRecord) -> Void)? = nil,
        onOpenIntakeInWeb: ((WeChatIntakeRecord) -> Void)? = nil
    ) {
        self.windowToken = windowToken
        self.isActive = isActive
        self.accountKey = accountKey
        self.openTaskCenterTrigger = openTaskCenterTrigger
        self.tasks = tasks
        self.backgroundById = backgroundById
        self.synthesisJobs = synthesisJobs
        self.sessionScopes = sessionScopes
        self.wechatIntakeRecords = wechatIntakeRecords
        self.wechatIntakeTotal = wechatIntakeTotal
        self.isResyncing = isResyncing
        self.onOpenTaskCenter = onOpenTaskCenter
        self.onResync = onResync
        self.onCancel = onCancel
        self.onAskAboutIntake = onAskAboutIntake
        self.onOpenIntakeInWeb = onOpenIntakeInWeb
    }
}

/// 本案期限预警条切片（只读）：数据与重试回调由壳层加载注入；默认空切片不渲染。
/// `caseId` 必须等于当前 `SessionScope` 的案件 id 才显示，避免切案瞬间展示上一案期限。
public struct CaseDeadlineSlice {
    public var caseId: Int?
    public var deadlines: [CaseDeadline]
    public var isLoading: Bool
    public var hasLoaded: Bool
    public var errorMessage: String?
    public var onRetry: (() -> Void)?
    public var onSyncToCalendar: (() -> Void)?

    public init(
        caseId: Int? = nil,
        deadlines: [CaseDeadline] = [],
        isLoading: Bool = false,
        hasLoaded: Bool = false,
        errorMessage: String? = nil, onRetry: (() -> Void)? = nil, onSyncToCalendar: (() -> Void)? = nil
    ) {
        self.caseId = caseId; self.deadlines = deadlines; self.isLoading = isLoading
        self.hasLoaded = hasLoaded; self.errorMessage = errorMessage
        self.onRetry = onRetry; self.onSyncToCalendar = onSyncToCalendar
    }
}

/// `BotChatView` 顶层聚合配置：将 112 个离散参数收拢为 6 个语义清晰的组合切片。
public struct BotChatConfiguration {
    public var session: BotSessionSlice
    public var conversation: BotConversationSlice
    public var workspace: BotWorkspaceSlice
    public var taskCenter: BotTaskCenterSlice
    public var input: BotComposerInput
    public var layoutWidth: CGFloat?
    /// W23-03：窗口角色（主窗 / 独立办案窗口），三栏偏好持久化键按 账号 × 角色 分开。
    public var windowRole: ChatWindowRole
    /// 壳层显式焦点令牌：新建会话 / 切回 Bot 标签时递增，触发器由 Composer 异步消费。
    public var focusComposerTrigger: UUID?
    /// W26-12：本案期限预警条（只读）；默认空切片不占位。
    public var deadline: CaseDeadlineSlice

    public init(
        session: BotSessionSlice,
        conversation: BotConversationSlice,
        workspace: BotWorkspaceSlice = BotWorkspaceSlice(),
        taskCenter: BotTaskCenterSlice = BotTaskCenterSlice(),
        input: BotComposerInput,
        layoutWidth: CGFloat? = nil,
        windowRole: ChatWindowRole = .main,
        focusComposerTrigger: UUID? = nil,
        deadline: CaseDeadlineSlice = CaseDeadlineSlice()
    ) {
        self.session = session
        self.conversation = conversation
        self.workspace = workspace
        self.taskCenter = taskCenter
        self.input = input
        self.layoutWidth = layoutWidth
        self.windowRole = windowRole
        self.focusComposerTrigger = focusComposerTrigger
        self.deadline = deadline
    }
}
