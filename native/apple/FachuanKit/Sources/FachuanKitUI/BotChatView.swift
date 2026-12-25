// 法穿 Bot 主界面：会话侧栏 + 居中消息流 + 统一圆角输入区。
import Foundation
import Observation
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit

public struct BotChatView: View {
    public let messages: [CopilotMessage]
    public let sessions: [AgentSession]
    public let currentSessionId: String?
    public let isStreaming: Bool
    public let isLoadingHistory: Bool
    public let approvals: [PendingApproval]
    public let questions: [PendingQuestion]
    public let backends: [BackendOption]
    public let selectedBackend: String?
    public let selectedModel: String
    public let selectedThinkingLevel: String
    public let contextUsage: ContextUsage
    public let isCompacting: Bool
    public let scopeOptions: [ScopeOption]
    public let selectedScope: SessionScope
    public let userName: String?
    public let queuedSteers: [String]
    public let isSteering: Bool
    public let canSteer: Bool
    public let input: BotComposerInput
    public let onRevokeQueued: (() -> Void)?
    public let onRegenerate: ((Int, RegenerateMode) -> Void)?
    public let onCancelTool: ((String) -> Void)?
    public let onSelectSession: (String) -> Void
    public let onNewSession: (SessionScope) -> Void
    public let onDeleteSession: (String) -> Void
    public let onRenameSession: ((String, String) -> Void)?
    public let onStop: () -> Void
    public let onApprove: (String, Bool, String) -> Void
    public let onAnswer: (String, [QuestionAnswerItem], Bool) -> Void
    public let onRate: ((Int, String) -> Void)?
    public let onSelectBackend: ((String) -> Void)?
    public let onSelectModel: ((String) -> Void)?
    public let onSelectThinkingLevel: ((String) -> Void)?
    public let onCompact: (() -> Void)?
    public let onSelectScope: ((SessionScope) -> Void)?
    public let onLogout: (() -> Void)?
    public let onMentionQuery: ((String) async -> [MentionCandidate])?
    public let skills: [SkillOut]
    public let hasSession: Bool
    public let onManageSkills: (() -> Void)?
    public let onToggleSkill: ((String, Bool) -> Void)?
    public let onCreateSkill: ((SkillCreateRequest) async throws -> SkillOut)?
    public let onDeleteSkill: ((String) async throws -> Void)?
    public let background: BackgroundOut?
    public let uiActionBanner: (action: String, state: String)?
    /// `ui_action` 指向的站内路径（`ui_navigate.path` 或 `ui_copilot_open` 业务归属）。
    public let uiActionPath: String?
    public let errorMessage: String?
    public let lastErrorDetail: String?
    public let onDismissError: (() -> Void)?
    public let onRetry: ((UUID) -> Void)?
    public let onLoadOlder: (() -> Void)?
    public let hasOlder: Bool
    public let isLoadingOlder: Bool
    public let currentScope: SessionScope?
    /// W26-12：本案期限预警条（只读，值驱动）。
    public let caseDeadlineSlice: CaseDeadlineSlice
    /// C13：顶栏「取消排队」与任务中心同源，返回服务端回执映射后的 `TaskCancelOutcome`。
    public let onCancelTask: ((String) async -> TaskCancelOutcome)?
    public let onLoadFolder: ((SessionScope, String) async -> FolderEntries)?
    /// B6：取回到草稿 / 编辑另发 / 复制到新会话（壳层负责不覆盖已有草稿与材料校验）。
    public let onInsertToDraft: ((String) -> Void)?
    public let onEditAndResend: ((CopilotMessage) -> Void)?
    public let onCopyToNewSession: ((String) -> Void)?
    /// C2：来源弹窗的引用此段 / 文字摘录插入。
    public let onQuoteEvidence: ((SelectionQuote) -> Void)?
    public let onInsertExcerpt: ((String) -> Void)?
    /// 已有选段时的替换确认：不能静默覆盖原选段。
    public let quoteReplacement: PendingQuoteReplacement?
    public let onConfirmQuoteReplacement: (() -> Void)?
    public let onCancelQuoteReplacement: (() -> Void)?
    /// C1：成果区打开回调（传来源 K 号和当前消息引用）；宿主可忽略，由内建检查器展示。
    public let workspaceAccount: AccountNamespace
    public let onOpenSource: ((String, Int, Citation) -> Void)?
    /// 成果区开合回传（菜单动态标题「显示 / 隐藏成果区」用）。
    public let onInspectorOpenChange: ((Bool) -> Void)?
    /// D1：多答选择回调（壳层写回 store.selectedAgents）；nil 时选择器仅展示。
    public let onSelectAgents: (([AgentSpec]) -> Void)?
    /// 当前真实参与栏（用于重开选择器时回显 Store 中的选择）。
    public let selectedAgents: [AgentSpec]
    /// D3：案件笔记预填与发布回调。
    public let memoryTargets: [MemoryNoteTarget]
    public let onPublishMemory: ((MemoryNoteDraft) -> MemoryNotePublishOutcome)?
    public let onConfirmMemoryFact: ((MemoryNoteDraft) -> MemoryNoteConfirmOutcome)?
    public let onPublishMemoryAsync: ((MemoryNoteDraft) async -> MemoryNotePublishOutcome)?
    public let onConfirmMemoryFactAsync: ((MemoryNoteDraft) async -> MemoryNoteConfirmOutcome)?
    /// D2：评审/综合模型由壳层创建并传入值驱动视图。
    public let reviewSynthesis: ReviewSynthesisView?
    /// D5：跨设备同步横幅模型（可选，nil 不显示）。
    public let crossDeviceBanner: CrossDeviceBannerModel?
    public let onCrossDeviceRecheck: (() -> Void)?
    public let onCrossDeviceDismiss: (() -> Void)?
    /// C6：成果区文件快照时间线状态与回调（nil = 未绑定时不显示）。
    public let snapshotTimeline: SnapshotTimelineState?
    public let onSnapshotAnchorChange: (((ownerKind: String, ownerId: Int, subpath: String)?) -> Void)?
    public let onTimelineRefresh: (() -> Void)?
    public let onTimelineSelect: ((Int?) -> Void)?
    public let onTimelineCompare: ((Int) -> Void)?
    public let onTimelineRestore: ((Int) -> Void)?
    /// B5：审批/提问卡片的归属与提交状态；nil 时保持旧行为（仅 waiterDead/倒计时）。
    public let approvalEntries: [String: PendingEntry]
    public let questionEntries: [String: PendingEntry]
    /// B1：当前窗口可用宽度（由父层测得）；用于决定侧栏/检查器列数与阅读宽度。
    public let layoutWidth: CGFloat?
    /// 窗口角色（主窗 / 独立办案窗口）：三栏偏好持久化键按 账号 × 角色 分开。
    public let windowRole: ChatWindowRole
    /// B2：当前窗口令牌与命令上下文（待处理/运行中筛选、任务中心、材料目录）。
    public let windowToken: UUID?
    /// 所在标签是否激活（Web 标签下本视图仍在视图树内，窗口命令通知须按此拦截）。
    public let isActive: Bool
    public let accountKey: String?
    public let pendingSessionIds: Set<String>
    public let runningSessionIds: Set<String>
    public let onOpenTaskCenter: (() -> Void)?
    /// A5：应用级任务中心数据（由 TaskMonitor/TabView 投影成值，FachuanKitUI 不依赖 Store）。
    public let taskCenterTasks: [TaskItem]
    public let taskCenterBackgroundById: [String: BackgroundOut]
    /// 当前会话综合结论 job 的客户端投影响（`SynthesisJobModel.taskCenterRegistration`）。
    public let taskCenterSynthesisJobs: [SynthesisTaskCenterRegistration]
    /// 会话 ID → 已核验业务归属（来自会话列表，供任务中心范围标签 / 按案件筛选）。
    public let taskCenterSessionScopes: [String: SessionScope]
    public let onTaskCenterResync: (() -> Void)?
    /// A5：任务监控器是否有刷新轮在途（任务中心「同步中…」busy 态）。
    public let taskCenterIsResyncing: Bool
    public let onTaskCenterCancel: ((String) async -> TaskCancelOutcome)?
    /// B4：返回会话级滚动状态释放信号（切会话/退登后清理缓存）。
    public let messageCacheNamespace: String?
    /// 单轮 Token 统计（透传给 ComposerView 底栏显示）。
    public let turnOutputTokens: Int
    public let turnInputTokens: Int
    /// C3：受权原件字节加载器（供 PDFKit / QuickLook 只读预览）。
    public let onLoadFolderFile: ((String, Int, String) async throws -> DownloadedFolderFile)?
    /// D3：打开本案上下文面板（团队笔记）。
    public let onOpenCaseContext: (() -> Void)?
    /// Bot ↔ Web Tab 联动（传入站内相对路由，如 `/contracts/12`）。
    public let onOpenInWeb: ((String) -> Void)?
    /// C5：是否允许在工作区弹出写回确认（默认关闭）。
    public let writeBackEnabled: Bool
    public let onRequestWriteBack: ((String, SessionScope?) -> Void)?
    public let onRequestStructuredWriteBack: ((WorkspaceWriteBackRequest) -> Void)?
    /// C5：写回受阻后重新打开成果区并定位文件锚点的一次性触发器（UUID 去重）。
    public let workspaceReopenTrigger: WorkspaceReopenRequest?
    /// 应用级触发打开任务中心的单调令牌（解决菜单栏 / URL 深链无焦点窗口令牌问题）。
    public let openTaskCenterTrigger: UUID?
    /// 微信来件最近记录（展示在任务中心与空态态势卡）。
    public let wechatIntakeRecords: [WeChatIntakeRecord]
    /// 微信来件服务端总数（nil = 未知）。
    public let wechatIntakeTotal: Int?
    public let onAskAboutIntake: ((WeChatIntakeRecord) -> Void)?
    public let onOpenIntakeInWeb: ((WeChatIntakeRecord) -> Void)?
    /// 侧栏真实用量汇总（`/agent/usage`）。
    public let usageSummary: UsageSummary?
    /// 专业 Bot 清单（`/agent/bots`）。
    public let bots: [AgentBotSummary]
    public let onSelectBot: ((AgentBotSummary) -> Void)?
    /// iOS 下拉刷新会话列表。
    public let onRefreshSessions: (() async -> Void)?
    /// iOS 原生设置面板入口。
    public let onOpenSettings: (() -> Void)?
    /// 旧字段：保留兼容；视图不再直接渲染（内嵌蓝条已由单一 `NetworkStatusBanner` 取代）。
    public let offlineCacheBanner: String?
    /// 壳层递增的显式焦点令牌（新建会话 / 切回 Bot 标签）；只转交给 Composer，不在视图层直接抢第一响应者。
    public let focusComposerTrigger: UUID?
    /// 单一网络/可达性横幅模型（nil 不显示）。
    public let networkStatus: NetworkStatusModel?
    public let onNetworkRecheck: (() -> Void)?
    public let onNetworkDismiss: (() -> Void)?
    /// 传给 `ComposerView` 的设备路径状态与传输失败分类（仅影响 `@` 菜单提示，不参与发送校验）。
    public let networkPathStatus: NetworkPathStatus
    public let transportFailureKind: TransportFailureKind?

    @State private var review: SendSnapshot?
    @State private var recovering = false
    @State private var importerOwner: DraftOwner?
    @State private var showFolderSheet = false
    @State private var showSkillDrawer = false
    @State private var activeDetailSection: SessionSidebarSection = .chat
    @State private var showCommandPaletteOverlay = false
    /// 附件被拒的原因（不支持的格式 / 超限）——静默 `continue` 会让律师以为自己选上了
    @State private var attachmentNotice: String?
    #if os(macOS)
    @Environment(\.isEnabled) private var isEnabled
    #endif
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.colorScheme) private var colorScheme
    @State private var showSessions = false
    /// 阅读位置只在当前窗口内按会话保存，不进草稿或发送快照。
    /// 放在非观察引用盒中：滚动过程写 `topID` 零视图失效，避免触发整窗（含侧栏）重绘。
    @State private var readingStore = ReadingAnchorStore()
    /// 仅由底部「回到底部 / 有新内容」悬浮钮订阅的贴底态；与消息流及侧栏隔离。
    @State private var scrollState = ChatScrollBottomState()
    @State private var dropTargeted = false
    @State private var showTaskCenter = false
    @State private var showFind = false
    @State private var findQuery = ""
    @State private var findIndex = 0
    @State private var pendingJumpMessageID: String?
    @State private var exportNotice: String?
    /// 「复制整段答复」命中敏感内容（思考/工具）时的待确认载荷。
    @State private var pendingSensitiveCopy: SessionExporter.SessionClipboardPayload?
    @State private var measuredWidth: CGFloat = 0
    /// W23-03：三栏列宽/开合偏好（按账号 × 窗口角色分键，不用裸 @SceneStorage）。
    @State private var layoutPreferences = ChatLayoutPreferences.default
    @State private var layoutPreferencesLoaded = false
    @State private var columnVisibility: NavigationSplitViewVisibility = .all
    @State private var renderCache = MarkdownRenderCache()
    /// C1：当前窗口的成果区状态（切会话时由壳层重置或按会话隔离）。
    @State private var workspace = WindowWorkspaceState(account: .temporary, session: "local")
    @State private var workspaceBodyState: WorkspaceBodyState = .missing
    @State private var workspaceCitation: Citation?
    @State private var lastClosedSelection: WorkspaceSelection?
    @State private var lastHandledWorkspaceReopenTrigger: UUID?
    /// C4：按 `DraftArtifactID` 隔离的候选稿与逐条修订历史（支持采纳/保留/撤回/重做）。
    @State private var draftArtifacts: [DraftArtifactID: DraftArtifact] = [:]
    /// C3：本机核验记录（仅本机未同步，按目标 key 存储）。
    @State private var localVerificationRecords: [String: [EvidenceVerificationRecord]] = [:]
    @State private var showMultiLane = false
    @State private var multiLaneSelection: MultiLaneSelection
    @State private var showMemoryNote = false
    @State private var memoryDraft = MemoryNoteDraft()
    @State private var memoryRetainReason: MemoryNoteRetainReason?
    @State private var isSubmittingMemoryNote = false
    @State private var showReviewSynthesis = false
    @State private var lastHandledTaskCenterTrigger: UUID?
    /// C13：正在取消排队的会话集合（按会话防连点，切会话不互相禁用）。
    @State private var cancellingTaskSessionIds: Set<String> = []
    /// C13：按会话保存最近一次取消回执（同一份任务中心同源文案；切走不串显、切回仍可看到）。
    @State private var taskCancelNotices: [String: TaskCancelTopBarModel.Notice] = [:]
    @State private var composerFocusRequest: UUID?
    /// 点击悬浮审批条「详情」（或高风险/对象不明点「同意」）时打开完整 ApprovalSheet。
    @State private var detailApprovalID: String?


    public init(
        messages: [CopilotMessage], sessions: [AgentSession], currentSessionId: String?,
        isStreaming: Bool, isLoadingHistory: Bool = false,
        approvals: [PendingApproval], questions: [PendingQuestion],
        backends: [BackendOption], selectedBackend: String?,
        selectedModel: String = "", selectedThinkingLevel: String = "",
        contextUsage: ContextUsage = ContextUsage(), isCompacting: Bool = false,
        scopeOptions: [ScopeOption] = [], selectedScope: SessionScope = .chat,
        userName: String? = nil,
        queuedSteers: [String] = [], isSteering: Bool = false, canSteer: Bool = true,
        input: BotComposerInput,
        onRevokeQueued: (() -> Void)? = nil,
        onRegenerate: ((Int, RegenerateMode) -> Void)? = nil,
        onCancelTool: ((String) -> Void)? = nil,
        onSelectSession: @escaping (String) -> Void,
        onNewSession: @escaping (SessionScope) -> Void = { _ in },
        onDeleteSession: @escaping (String) -> Void,
        onRenameSession: ((String, String) -> Void)? = nil,
        onStop: @escaping () -> Void,
        onApprove: @escaping (String, Bool, String) -> Void,
        onAnswer: @escaping (String, [QuestionAnswerItem], Bool) -> Void,
        onRate: ((Int, String) -> Void)? = nil, onSelectBackend: ((String) -> Void)? = nil,
        onSelectModel: ((String) -> Void)? = nil,
        onSelectThinkingLevel: ((String) -> Void)? = nil,
        onCompact: (() -> Void)? = nil,
        onSelectScope: ((SessionScope) -> Void)? = nil,
        onLogout: (() -> Void)? = nil,
        onMentionQuery: ((String) async -> [MentionCandidate])? = nil,
        skills: [SkillOut] = [],
        hasSession: Bool = false,
        onManageSkills: (() -> Void)? = nil,
        onToggleSkill: ((String, Bool) -> Void)? = nil,
        onCreateSkill: ((SkillCreateRequest) async throws -> SkillOut)? = nil,
        onDeleteSkill: ((String) async throws -> Void)? = nil,
        background: BackgroundOut? = nil,
        uiActionBanner: (action: String, state: String)? = nil,
        uiActionPath: String? = nil,
        errorMessage: String? = nil,
        lastErrorDetail: String? = nil,
        onDismissError: (() -> Void)? = nil,
        onRetry: ((UUID) -> Void)? = nil,
        onLoadOlder: (() -> Void)? = nil,
        hasOlder: Bool = false,
        isLoadingOlder: Bool = false,
        currentScope: SessionScope? = nil,
        onCancelTask: ((String) async -> TaskCancelOutcome)? = nil,
        onLoadFolder: ((SessionScope, String) async -> FolderEntries)? = nil,
        onInsertToDraft: ((String) -> Void)? = nil,
        onEditAndResend: ((CopilotMessage) -> Void)? = nil,
        onCopyToNewSession: ((String) -> Void)? = nil,
        onQuoteEvidence: ((SelectionQuote) -> Void)? = nil,
        onInsertExcerpt: ((String) -> Void)? = nil,
        quoteReplacement: PendingQuoteReplacement? = nil,
        onConfirmQuoteReplacement: (() -> Void)? = nil,
        onCancelQuoteReplacement: (() -> Void)? = nil,
        workspaceAccount: AccountNamespace = .temporary,
        onOpenSource: ((String, Int, Citation) -> Void)? = nil,
        onInspectorOpenChange: ((Bool) -> Void)? = nil,
        onSelectAgents: (([AgentSpec]) -> Void)? = nil,
        selectedAgents: [AgentSpec] = [],
        memoryTargets: [MemoryNoteTarget] = [],
        onPublishMemory: ((MemoryNoteDraft) -> MemoryNotePublishOutcome)? = nil,
        onConfirmMemoryFact: ((MemoryNoteDraft) -> MemoryNoteConfirmOutcome)? = nil,
        onPublishMemoryAsync: ((MemoryNoteDraft) async -> MemoryNotePublishOutcome)? = nil,
        onConfirmMemoryFactAsync: ((MemoryNoteDraft) async -> MemoryNoteConfirmOutcome)? = nil,
        reviewSynthesis: ReviewSynthesisView? = nil,
        crossDeviceBanner: CrossDeviceBannerModel? = nil,
        onCrossDeviceRecheck: (() -> Void)? = nil,
        onCrossDeviceDismiss: (() -> Void)? = nil,
        snapshotTimeline: SnapshotTimelineState? = nil,
        onSnapshotAnchorChange: (((ownerKind: String, ownerId: Int, subpath: String)?) -> Void)? = nil,
        onTimelineRefresh: (() -> Void)? = nil,
        onTimelineSelect: ((Int?) -> Void)? = nil,
        onTimelineCompare: ((Int) -> Void)? = nil,
        onTimelineRestore: ((Int) -> Void)? = nil,
        approvalEntries: [String: PendingEntry] = [:],
        questionEntries: [String: PendingEntry] = [:],
        layoutWidth: CGFloat? = nil,
        windowRole: ChatWindowRole = .main,
        windowToken: UUID? = nil,
        isActive: Bool = true,
        accountKey: String? = nil,
        pendingSessionIds: Set<String> = [],
        runningSessionIds: Set<String> = [],
        onOpenTaskCenter: (() -> Void)? = nil,
        taskCenterTasks: [TaskItem] = [],
        taskCenterBackgroundById: [String: BackgroundOut] = [:],
        taskCenterSynthesisJobs: [SynthesisTaskCenterRegistration] = [],
        taskCenterSessionScopes: [String: SessionScope] = [:],
        onTaskCenterResync: (() -> Void)? = nil,
        taskCenterIsResyncing: Bool = false,
        onTaskCenterCancel: ((String) async -> TaskCancelOutcome)? = nil,
        messageCacheNamespace: String? = nil,
        turnOutputTokens: Int = 0,
        turnInputTokens: Int = 0,
        onLoadFolderFile: ((String, Int, String) async throws -> DownloadedFolderFile)? = nil,
        onOpenCaseContext: (() -> Void)? = nil,
        onOpenInWeb: ((String) -> Void)? = nil,
        writeBackEnabled: Bool = false,
        onRequestWriteBack: ((String, SessionScope?) -> Void)? = nil,
        onRequestStructuredWriteBack: ((WorkspaceWriteBackRequest) -> Void)? = nil,
        workspaceReopenTrigger: WorkspaceReopenRequest? = nil,
        openTaskCenterTrigger: UUID? = nil,
        wechatIntakeRecords: [WeChatIntakeRecord] = [],
        wechatIntakeTotal: Int? = nil,
        onAskAboutIntake: ((WeChatIntakeRecord) -> Void)? = nil,
        onOpenIntakeInWeb: ((WeChatIntakeRecord) -> Void)? = nil,
        usageSummary: UsageSummary? = nil,
        bots: [AgentBotSummary] = [],
        onSelectBot: ((AgentBotSummary) -> Void)? = nil,
        onRefreshSessions: (() async -> Void)? = nil,
        onOpenSettings: (() -> Void)? = nil,
        offlineCacheBanner: String? = nil,
        focusComposerTrigger: UUID? = nil,
        networkStatus: NetworkStatusModel? = nil,
        onNetworkRecheck: (() -> Void)? = nil,
        onNetworkDismiss: (() -> Void)? = nil,
        networkPathStatus: NetworkPathStatus = .unknown,
        transportFailureKind: TransportFailureKind? = nil,
        caseDeadlineSlice: CaseDeadlineSlice = CaseDeadlineSlice()
    ) {
        self.messages = messages; self.sessions = sessions
        self.currentSessionId = currentSessionId; self.isStreaming = isStreaming
        self.isLoadingHistory = isLoadingHistory
        self.approvals = approvals; self.questions = questions
        self.backends = backends; self.selectedBackend = selectedBackend
        self.selectedModel = selectedModel
        self.selectedThinkingLevel = selectedThinkingLevel
        self.contextUsage = contextUsage
        self.isCompacting = isCompacting
        self.scopeOptions = scopeOptions
        self.selectedScope = selectedScope
        self.userName = userName
        self.queuedSteers = queuedSteers
        self.isSteering = isSteering
        self.canSteer = canSteer
        self.input = input
        self.onRevokeQueued = onRevokeQueued
        self.onRegenerate = onRegenerate
        self.onCancelTool = onCancelTool
        self.onSelectSession = onSelectSession; self.onNewSession = onNewSession
        self.onDeleteSession = onDeleteSession; self.onRenameSession = onRenameSession
        self.onStop = onStop; self.onApprove = onApprove
        self.onAnswer = onAnswer; self.onRate = onRate
        self.onSelectBackend = onSelectBackend
        self.onSelectModel = onSelectModel
        self.onSelectThinkingLevel = onSelectThinkingLevel
        self.onCompact = onCompact
        self.onSelectScope = onSelectScope
        self.onLogout = onLogout
        self.onMentionQuery = onMentionQuery
        self.skills = skills
        self.hasSession = hasSession
        self.onManageSkills = onManageSkills
        self.onToggleSkill = onToggleSkill
        self.onCreateSkill = onCreateSkill
        self.onDeleteSkill = onDeleteSkill
        self.background = background
        self.uiActionBanner = uiActionBanner
        self.uiActionPath = uiActionPath
        self.errorMessage = errorMessage
        self.lastErrorDetail = lastErrorDetail
        self.onDismissError = onDismissError
        self.onRetry = onRetry
        self.onLoadOlder = onLoadOlder
        self.hasOlder = hasOlder
        self.isLoadingOlder = isLoadingOlder
        self.currentScope = currentScope
        self.onCancelTask = onCancelTask
        self.onLoadFolder = onLoadFolder
        self.onInsertToDraft = onInsertToDraft
        self.onEditAndResend = onEditAndResend
        self.onCopyToNewSession = onCopyToNewSession
        self.onQuoteEvidence = onQuoteEvidence
        self.onInsertExcerpt = onInsertExcerpt
        self.quoteReplacement = quoteReplacement
        self.onConfirmQuoteReplacement = onConfirmQuoteReplacement
        self.onCancelQuoteReplacement = onCancelQuoteReplacement
        self.workspaceAccount = workspaceAccount
        self.onOpenSource = onOpenSource
        self.onInspectorOpenChange = onInspectorOpenChange
        self.onSelectAgents = onSelectAgents
        self.selectedAgents = selectedAgents
        let initialLanes = selectedAgents.map {
            MultiLaneChoice(kind: $0.kind, model: $0.model, thinkingLevel: $0.thinkingLevel)
        }
        _multiLaneSelection = State(initialValue: MultiLaneSelection(lanes: initialLanes, defaultKind: selectedBackend))
        self.memoryTargets = memoryTargets
        self.onPublishMemory = onPublishMemory
        self.onConfirmMemoryFact = onConfirmMemoryFact
        self.onPublishMemoryAsync = onPublishMemoryAsync
        self.onConfirmMemoryFactAsync = onConfirmMemoryFactAsync
        self.reviewSynthesis = reviewSynthesis
        self.crossDeviceBanner = crossDeviceBanner
        self.onCrossDeviceRecheck = onCrossDeviceRecheck
        self.onCrossDeviceDismiss = onCrossDeviceDismiss
        self.snapshotTimeline = snapshotTimeline
        self.onSnapshotAnchorChange = onSnapshotAnchorChange
        self.onTimelineRefresh = onTimelineRefresh
        self.onTimelineSelect = onTimelineSelect
        self.onTimelineCompare = onTimelineCompare
        self.onTimelineRestore = onTimelineRestore
        self.approvalEntries = approvalEntries
        self.questionEntries = questionEntries
        self.layoutWidth = layoutWidth
        self.windowRole = windowRole
        self.windowToken = windowToken
        self.isActive = isActive
        self.accountKey = accountKey
        self.pendingSessionIds = pendingSessionIds
        self.runningSessionIds = runningSessionIds
        self.onOpenTaskCenter = onOpenTaskCenter
        self.taskCenterTasks = taskCenterTasks
        self.taskCenterBackgroundById = taskCenterBackgroundById
        self.taskCenterSynthesisJobs = taskCenterSynthesisJobs
        self.taskCenterSessionScopes = taskCenterSessionScopes
        self.onTaskCenterResync = onTaskCenterResync
        self.taskCenterIsResyncing = taskCenterIsResyncing
        self.onTaskCenterCancel = onTaskCenterCancel
        self.messageCacheNamespace = messageCacheNamespace
        self.turnOutputTokens = turnOutputTokens
        self.turnInputTokens = turnInputTokens
        self.onLoadFolderFile = onLoadFolderFile
        self.onOpenCaseContext = onOpenCaseContext
        self.onOpenInWeb = onOpenInWeb
        self.writeBackEnabled = writeBackEnabled
        self.onRequestWriteBack = onRequestWriteBack
        self.onRequestStructuredWriteBack = onRequestStructuredWriteBack
        self.workspaceReopenTrigger = workspaceReopenTrigger
        self.openTaskCenterTrigger = openTaskCenterTrigger
        self.wechatIntakeRecords = wechatIntakeRecords
        self.wechatIntakeTotal = wechatIntakeTotal
        self.onAskAboutIntake = onAskAboutIntake
        self.onOpenIntakeInWeb = onOpenIntakeInWeb
        self.usageSummary = usageSummary
        self.bots = bots
        self.onSelectBot = onSelectBot
        self.onRefreshSessions = onRefreshSessions
        self.onOpenSettings = onOpenSettings
        self.offlineCacheBanner = offlineCacheBanner
        self.focusComposerTrigger = focusComposerTrigger
        self.networkStatus = networkStatus
        self.onNetworkRecheck = onNetworkRecheck
        self.onNetworkDismiss = onNetworkDismiss
        self.networkPathStatus = networkPathStatus
        self.transportFailureKind = transportFailureKind
        self.caseDeadlineSlice = caseDeadlineSlice
    }

    /// 推荐入口：使用领域聚合配置 `BotChatConfiguration`（替代 112 个离散入参）。
    public init(config: BotChatConfiguration) {
        self.init(
            messages: config.conversation.messages,
            sessions: config.session.sessions,
            currentSessionId: config.session.currentSessionId,
            isStreaming: config.conversation.isStreaming,
            isLoadingHistory: config.conversation.isLoadingHistory,
            approvals: config.conversation.approvals,
            questions: config.conversation.questions,
            backends: config.conversation.backends,
            selectedBackend: config.conversation.selectedBackend,
            selectedModel: config.conversation.selectedModel,
            selectedThinkingLevel: config.conversation.selectedThinkingLevel,
            contextUsage: config.conversation.contextUsage,
            isCompacting: config.conversation.isCompacting,
            scopeOptions: config.session.scopeOptions,
            selectedScope: config.session.selectedScope,
            userName: config.session.userName,
            queuedSteers: config.conversation.queuedSteers,
            isSteering: config.conversation.isSteering,
            canSteer: config.conversation.canSteer,
            input: config.input,
            onRevokeQueued: config.conversation.onRevokeQueued,
            onRegenerate: config.conversation.onRegenerate,
            onCancelTool: config.conversation.onCancelTool,
            onSelectSession: config.session.onSelectSession,
            onNewSession: config.session.onNewSession,
            onDeleteSession: config.session.onDeleteSession,
            onRenameSession: config.session.onRenameSession,
            onStop: config.conversation.onStop,
            onApprove: config.conversation.onApprove,
            onAnswer: config.conversation.onAnswer,
            onRate: config.conversation.onRate,
            onSelectBackend: config.conversation.onSelectBackend,
            onSelectModel: config.conversation.onSelectModel,
            onSelectThinkingLevel: config.conversation.onSelectThinkingLevel,
            onCompact: config.conversation.onCompact,
            onSelectScope: config.session.onSelectScope,
            onLogout: config.session.onLogout,
            onMentionQuery: config.conversation.onMentionQuery,
            skills: config.conversation.skills,
            hasSession: config.conversation.hasSession,
            onManageSkills: config.conversation.onManageSkills,
            onToggleSkill: config.conversation.onToggleSkill,
            onCreateSkill: config.conversation.onCreateSkill,
            onDeleteSkill: config.conversation.onDeleteSkill,
            background: config.conversation.background,
            uiActionBanner: config.conversation.uiActionBanner,
            uiActionPath: config.conversation.uiActionPath,
            errorMessage: config.conversation.errorMessage,
            lastErrorDetail: config.conversation.lastErrorDetail,
            onDismissError: config.conversation.onDismissError,
            onRetry: config.conversation.onRetry,
            onLoadOlder: config.conversation.onLoadOlder,
            hasOlder: config.conversation.hasOlder,
            isLoadingOlder: config.conversation.isLoadingOlder,
            currentScope: config.session.currentScope,
            onCancelTask: config.conversation.onCancelTask,
            onLoadFolder: config.conversation.onLoadFolder,
            onInsertToDraft: config.conversation.onInsertToDraft,
            onEditAndResend: config.conversation.onEditAndResend,
            onCopyToNewSession: config.conversation.onCopyToNewSession,
            onQuoteEvidence: config.conversation.onQuoteEvidence,
            onInsertExcerpt: config.conversation.onInsertExcerpt,
            quoteReplacement: config.conversation.quoteReplacement,
            onConfirmQuoteReplacement: config.conversation.onConfirmQuoteReplacement,
            onCancelQuoteReplacement: config.conversation.onCancelQuoteReplacement,
            workspaceAccount: config.workspace.workspaceAccount,
            onOpenSource: config.workspace.onOpenSource,
            onInspectorOpenChange: config.workspace.onInspectorOpenChange,
            onSelectAgents: config.conversation.onSelectAgents,
            selectedAgents: config.conversation.selectedAgents,
            memoryTargets: config.workspace.memoryTargets,
            onPublishMemory: config.workspace.onPublishMemory,
            onConfirmMemoryFact: config.workspace.onConfirmMemoryFact,
            onPublishMemoryAsync: config.workspace.onPublishMemoryAsync,
            onConfirmMemoryFactAsync: config.workspace.onConfirmMemoryFactAsync,
            reviewSynthesis: config.conversation.reviewSynthesis,
            crossDeviceBanner: config.conversation.crossDeviceBanner,
            onCrossDeviceRecheck: config.conversation.onCrossDeviceRecheck,
            onCrossDeviceDismiss: config.conversation.onCrossDeviceDismiss,
            snapshotTimeline: config.workspace.snapshotTimeline,
            onSnapshotAnchorChange: config.workspace.onSnapshotAnchorChange,
            onTimelineRefresh: config.workspace.onTimelineRefresh,
            onTimelineSelect: config.workspace.onTimelineSelect,
            onTimelineCompare: config.workspace.onTimelineCompare,
            onTimelineRestore: config.workspace.onTimelineRestore,
            approvalEntries: config.conversation.approvalEntries,
            questionEntries: config.conversation.questionEntries,
            layoutWidth: config.layoutWidth,
            windowRole: config.windowRole,
            windowToken: config.taskCenter.windowToken,
            isActive: config.taskCenter.isActive,
            accountKey: config.taskCenter.accountKey,
            pendingSessionIds: config.session.pendingSessionIds,
            runningSessionIds: config.session.runningSessionIds,
            onOpenTaskCenter: config.taskCenter.onOpenTaskCenter,
            taskCenterTasks: config.taskCenter.tasks,
            taskCenterBackgroundById: config.taskCenter.backgroundById,
            taskCenterSynthesisJobs: config.taskCenter.synthesisJobs,
            taskCenterSessionScopes: config.taskCenter.sessionScopes,
            onTaskCenterResync: config.taskCenter.onResync,
            taskCenterIsResyncing: config.taskCenter.isResyncing,
            onTaskCenterCancel: config.taskCenter.onCancel,
            messageCacheNamespace: config.conversation.messageCacheNamespace,
            turnOutputTokens: config.conversation.turnOutputTokens,
            turnInputTokens: config.conversation.turnInputTokens,
            onLoadFolderFile: config.workspace.onLoadFolderFile,
            onOpenCaseContext: config.workspace.onOpenCaseContext,
            onOpenInWeb: config.workspace.onOpenInWeb,
            writeBackEnabled: config.workspace.writeBackEnabled,
            onRequestWriteBack: config.workspace.onRequestWriteBack,
            onRequestStructuredWriteBack: config.workspace.onRequestStructuredWriteBack,
            workspaceReopenTrigger: config.workspace.reopenTrigger,
            openTaskCenterTrigger: config.taskCenter.openTaskCenterTrigger,
            wechatIntakeRecords: config.taskCenter.wechatIntakeRecords,
            wechatIntakeTotal: config.taskCenter.wechatIntakeTotal,
            onAskAboutIntake: config.taskCenter.onAskAboutIntake,
            onOpenIntakeInWeb: config.taskCenter.onOpenIntakeInWeb,
            usageSummary: config.session.usageSummary,
            bots: config.session.bots,
            onSelectBot: config.session.onSelectBot,
            onRefreshSessions: config.session.onRefreshSessions,
            onOpenSettings: config.session.onOpenSettings,
            offlineCacheBanner: config.conversation.offlineCacheBanner,
            focusComposerTrigger: config.focusComposerTrigger,
            networkStatus: config.conversation.networkStatus,
            onNetworkRecheck: config.conversation.onNetworkRecheck,
            onNetworkDismiss: config.conversation.onNetworkDismiss,
            networkPathStatus: config.conversation.networkPathStatus,
            transportFailureKind: config.conversation.transportFailureKind,
            caseDeadlineSlice: config.deadline
        )
    }

    public var body: some View {
        bodyWithSessionActions
    }

    private var bodyWithLayoutChrome: some View {
        rootLayout
            .environment(\.markdownRenderCache, renderCache)
            .background(GeometryReader { proxy in
                Color.clear
                    .onAppear { measuredWidth = proxy.size.width }
                    .onChange(of: proxy.size.width) { _, width in measuredWidth = width }
            })
            .onAppear { loadLayoutPreferences(for: workspaceAccount) }
            .onChange(of: columnVisibility) { _, visibility in
                guard layoutPreferencesLoaded else { return }
                let visible = visibility != .detailOnly
                guard visible != layoutPreferences.sidebarVisible else { return }
                layoutPreferences.sidebarVisible = visible
                saveLayoutPreferences()
            }
            .onChange(of: workspace.isOpen) { _, isOpen in
                guard layoutPreferencesLoaded, layoutPreferences.inspectorOpen != isOpen else { return }
                layoutPreferences.inspectorOpen = isOpen
                saveLayoutPreferences()
            }
    }

    private var bodyWithPrimarySheets: some View {
        bodyWithLayoutChrome
            #if os(iOS)
            .sheet(isPresented: $showTaskCenter) {
                TaskCenterView(
                    tasks: taskCenterTasks,
                    pendingEntries: Array(approvalEntries.values) + Array(questionEntries.values),
                    backgroundById: taskCenterBackgroundById,
                    synthesisJobs: taskCenterSynthesisJobs,
                    sessionScopes: taskCenterSessionScopes,
                    onOpenSession: { id in
                        showTaskCenter = false
                        onSelectSession(id)
                    },
                    onResync: { onTaskCenterResync?() },
                    isResyncing: taskCenterIsResyncing,
                    onCancelTask: onTaskCenterCancel,
                    wechatIntakeRecords: wechatIntakeRecords,
                    wechatIntakeTotal: wechatIntakeTotal,
                    onAskAboutIntake: onAskAboutIntake.map { handler in
                        { record in showTaskCenter = false; handler(record) }
                    },
                    onOpenIntakeInWeb: onOpenIntakeInWeb.map { handler in
                        { record in showTaskCenter = false; handler(record) }
                    }
                )
                .frame(minWidth: 460, minHeight: 460)
            }
            #endif
            .sheet(isPresented: $showFind) {
                SessionFindSheet(
                    messages: messages,
                    query: $findQuery,
                    index: $findIndex,
                    onJumpToMessage: { messageID in
                        pendingJumpMessageID = messageID
                    }
                )
            }
            .onChange(of: selectedAgents) { _, specs in
                let lanes = specs.map {
                    MultiLaneChoice(kind: $0.kind, model: $0.model, thinkingLevel: $0.thinkingLevel)
                }
                if multiLaneSelection.lanes != lanes {
                    multiLaneSelection = MultiLaneSelection(lanes: lanes, defaultKind: selectedBackend)
                }
            }
            .sheet(isPresented: $showMultiLane) {
                MultiLanePickerView(
                    selection: multiLaneSelection,
                    catalog: MultiLaneCatalog(backends: backends, defaultKind: selectedBackend),
                    hasMaterials: input.draft.hasMaterials,
                    isBusy: isStreaming || input.submitting,
                    onToggle: { kind in
                        var next = multiLaneSelection
                        let result = next.toggle(kind)
                        if case .rejected = result { return }
                        multiLaneSelection = next
                        onSelectAgents?(next.lanes.map { AgentSpec(kind: $0.kind, model: $0.model, thinkingLevel: $0.thinkingLevel) })
                    },
                    onSelectModel: { kind, model in
                        var next = multiLaneSelection
                        _ = next.setModel(model, forKind: kind)
                        multiLaneSelection = next
                        onSelectAgents?(next.lanes.map { AgentSpec(kind: $0.kind, model: $0.model, thinkingLevel: $0.thinkingLevel) })
                    },
                    onSelectThinkingLevel: { kind, level in
                        var next = multiLaneSelection
                        _ = next.setThinkingLevel(level, forKind: kind)
                        multiLaneSelection = next
                        onSelectAgents?(next.lanes.map { AgentSpec(kind: $0.kind, model: $0.model, thinkingLevel: $0.thinkingLevel) })
                    }
                )
                .frame(minWidth: 360, minHeight: 420)
            }
            .sheet(isPresented: $showMemoryNote) {
                MemoryNoteEditorView(
                    draft: $memoryDraft,
                    availableTargets: memoryTargets,
                    retainReason: memoryRetainReason,
                    onPublish: (onPublishMemoryAsync != nil || onPublishMemory != nil) ? { draft in
                        if let asyncHandler = onPublishMemoryAsync {
                            guard !isSubmittingMemoryNote else { return }
                            isSubmittingMemoryNote = true
                            Task { @MainActor in
                                let outcome = await asyncHandler(draft)
                                isSubmittingMemoryNote = false
                                switch outcome {
                                case .published:
                                    memoryRetainReason = nil
                                    showMemoryNote = false
                                case .retained(_, let reason):
                                    memoryRetainReason = reason
                                }
                            }
                        } else if let outcome = onPublishMemory?(draft) {
                            switch outcome {
                            case .published:
                                memoryRetainReason = nil
                                showMemoryNote = false
                            case .retained(_, let reason):
                                memoryRetainReason = reason
                            }
                        }
                    } : nil,
                    onConfirmFact: (onConfirmMemoryFactAsync != nil || onConfirmMemoryFact != nil) ? { draft in
                        if let asyncHandler = onConfirmMemoryFactAsync {
                            guard !isSubmittingMemoryNote else { return }
                            isSubmittingMemoryNote = true
                            Task { @MainActor in
                                let outcome = await asyncHandler(draft)
                                isSubmittingMemoryNote = false
                                switch outcome {
                                case .confirmed:
                                    memoryRetainReason = nil
                                    showMemoryNote = false
                                case .retained(_, let reason):
                                    memoryRetainReason = reason
                                }
                            }
                        } else if let outcome = onConfirmMemoryFact?(draft) {
                            switch outcome {
                            case .confirmed:
                                memoryRetainReason = nil
                                showMemoryNote = false
                            case .retained(_, let reason):
                                memoryRetainReason = reason
                            }
                        }
                    } : nil,
                    onCancel: { showMemoryNote = false }
                )
                .frame(minWidth: 420, minHeight: 480)
            }
    }

    private var bodyWithWorkspaceSheets: some View {
        bodyWithPrimarySheets
            .sheet(isPresented: $showReviewSynthesis) {
                if let reviewSynthesis {
                    ScrollView { reviewSynthesis.padding(FachuanSpacing.md) }
                        .frame(minWidth: 460, minHeight: 520)
                }
            }
            .sheet(isPresented: Binding(
                get: { workspace.isOpen && !showsDockedInspector },
                set: { if !$0 { workspace.close() } }
            )) {
                if workspace.isOpen && !showsDockedInspector {
                    workspaceInspectorView
                        .frame(minWidth: 380, minHeight: 460)
                }
            }
            .onChange(of: currentSessionId) { _, id in
                #if os(macOS)
                if activeDetailSection != .chat {
                    activeDetailSection = .chat
                }
                #endif
                workspace.switchSession(id ?? "local")
                workspaceBodyState = .missing
                workspaceCitation = nil
                lastClosedSelection = nil
                detailApprovalID = nil
                onSnapshotAnchorChange?(nil)
            }
            .onAppear { consumeWorkspaceReopenTrigger(workspaceReopenTrigger) }
            .onChange(of: workspaceReopenTrigger) { _, next in
                consumeWorkspaceReopenTrigger(next)
            }
            .onChange(of: workspaceAccount) { _, account in
                if workspace.account != account {
                    workspace = WindowWorkspaceState(account: account, session: currentSessionId ?? "local")
                    workspaceBodyState = .missing
                    workspaceCitation = nil
                    lastClosedSelection = nil
                    draftArtifacts.removeAll()
                    onSnapshotAnchorChange?(nil)
                }
                loadLayoutPreferences(for: account)
            }
            .onChange(of: workspace.isOpen) { _, open in
                onInspectorOpenChange?(open)
            }
            .onAppear {
                consumeTaskCenterTrigger(openTaskCenterTrigger)
                onInspectorOpenChange?(workspace.isOpen)
                // 启动后只发令牌，由 ComposerNativeEditor 等窗口 key 再异步拉焦点（不 onAppear 硬抢）。
                requestComposerFocus()
            }
            .onChange(of: openTaskCenterTrigger) { _, next in
                consumeTaskCenterTrigger(next)
            }
            .onChange(of: focusComposerTrigger) { _, trigger in
                guard trigger != nil else { return }
                requestComposerFocus()
            }
            .onChange(of: showFind) { _, presented in
                if !presented { requestComposerFocus() }
            }
            .sheet(item: pendingQuestionBinding) { pending in
                QuestionSheet(
                    question: pending,
                    scopeText: questionScopeText(pending),
                    isActionable: questionEntries[pending.questionId]?.isActionable,
                    ownershipNote: questionOwnershipNote(pending),
                    onAnswer: { answers, skipped in
                        onAnswer(pending.questionId, answers, skipped)
                    }
                )
            }
    }

    private var bodyWithSessionActions: some View {
        bodyWithWorkspaceSheets
            .onChange(of: input.owner) { _, _ in
                importerOwner = nil
                showFolderSheet = false
                review = nil
                attachmentNotice = nil
                dropTargeted = false
                detailApprovalID = nil
            }
            .onChange(of: sessions.map(\.sessionId)) { _, current in
                readingStore.prune(keepingSessionIDs: Set(current))
            }
            #if os(macOS)
            .onReceive(NotificationCenter.default.publisher(for: .fachuanFindInSession)) { note in
                guard SessionWindowNotification.shouldHandle(notificationObject: note.object,
                                                             userInfo: note.userInfo,
                                                             windowToken: windowToken,
                                                             isActive: isActive,
                                                             allowUntargeted: true) else { return }
                showFind = true
            }
            .onReceive(NotificationCenter.default.publisher(for: .fachuanStopStreaming)) { note in
                guard SessionWindowNotification.shouldHandle(notificationObject: note.object,
                                                             userInfo: note.userInfo,
                                                             windowToken: windowToken,
                                                             isActive: isActive,
                                                             allowUntargeted: true) else { return }
                if isStreaming { onStop() }
            }
            .onReceive(NotificationCenter.default.publisher(for: .fachuanToggleInspector)) { note in
                guard SessionWindowNotification.shouldHandle(notificationObject: note.object,
                                                             userInfo: note.userInfo,
                                                             windowToken: windowToken,
                                                             isActive: isActive,
                                                             allowUntargeted: true) else { return }
                toggleWorkspaceInspector()
            }
            #endif
            .onReceive(NotificationCenter.default.publisher(for: .fachuanOpenTaskCenter)) { note in
                guard SessionWindowNotification.shouldHandle(notificationObject: note.object,
                                                             userInfo: note.userInfo,
                                                             windowToken: windowToken,
                                                             isActive: isActive,
                                                             allowUntargeted: true) else { return }
                openTaskCenterView()
            }
            .sheet(item: $review) { snapshot in
                SendReview(snapshot: snapshot, recovering: recovering, canRecover: input.draft.isEmpty) {
                    if recovering { input.recover(snapshot.id) }
                    else { input.confirm(snapshot) }
                }
            }
            #if os(iOS)
            .sheet(isPresented: $showSkillDrawer) {
                SkillDrawerSheet(
                    skills: skills,
                    onToggle: { key, enabled in onToggleSkill?(key, enabled) },
                    onCreateSkill: onCreateSkill,
                    onDeleteSkill: onDeleteSkill
                )
            }
            #endif
            #if os(macOS)
            .overlay {
                if showCommandPaletteOverlay {
                    macOSCommandPaletteOverlay
                }
            }
            #endif
            .dynamicTypeSize(...DynamicTypeSize.xxxLarge)
    }

    private var layoutPolicy: ChatLayoutPolicy { .default }

    private var layoutDecision: ChatLayoutDecision {
        ChatLayout.decide(width: layoutWidth ?? measuredWidth,
                          sidebarPreferred: layoutPreferences.sidebarVisible,
                          inspectorOpen: workspace.isOpen,
                          policy: layoutPolicy)
    }

    /// 系统 `.inspector` 的开关绑定：读 `showsDockedInspector`，关闭时沿用「记住上次选中再 close」。
    private var dockedInspectorBinding: Binding<Bool> {
        Binding(
            get: { showsDockedInspector },
            set: { isPresented in
                guard !isPresented, workspace.isOpen else { return }
                lastClosedSelection = workspace.selection
                workspace.close()
            }
        )
    }

    /// 临时账号（未登录）的 identifier 每次启动都是新 UUID，不能落盘。
    private func layoutOwnerIdentifier(_ account: AccountNamespace) -> String? {
        account.isPersistent ? account.identifier : nil
    }

    private func loadLayoutPreferences(for account: AccountNamespace) {
        let loaded: ChatLayoutPreferences
        if let owner = layoutOwnerIdentifier(account) {
            loaded = ChatLayoutPreferencesStore().load(accountIdentifier: owner, role: windowRole, policy: layoutPolicy)
        } else {
            loaded = ChatLayoutPreferences.default.sanitized(policy: layoutPolicy)
        }
        layoutPreferences = loaded
        layoutPreferencesLoaded = true
        let visibility: NavigationSplitViewVisibility = loaded.sidebarVisible ? .all : .detailOnly
        if columnVisibility != visibility { columnVisibility = visibility }
    }

    private func saveLayoutPreferences() {
        guard let owner = layoutOwnerIdentifier(workspaceAccount) else { return }
        ChatLayoutPreferencesStore().save(layoutPreferences, accountIdentifier: owner,
                                          role: windowRole, policy: layoutPolicy)
    }

    /// 侧栏列宽由系统分栏拖拽产生，只能用 GeometryReader 观测后回写；写入前 clamp 到 policy 区间。
    private func persistSidebarWidth(_ width: CGFloat) {
        guard layoutPreferencesLoaded, layoutOwnerIdentifier(workspaceAccount) != nil,
              width.isFinite, width >= 1 else { return }
        let clamped = min(max(width, layoutPolicy.sidebarMinimumWidth), layoutPolicy.sidebarMaximumWidth)
        guard abs(clamped - layoutPreferences.sidebarWidth) >= 1 else { return }
        layoutPreferences.sidebarWidth = clamped
        saveLayoutPreferences()
    }

    private var showsDockedInspector: Bool {
        #if os(macOS)
        return workspace.isOpen && layoutDecision.canShowInspector
        #else
        return false
        #endif
    }

    private var currentVerificationKey: String {
        let session = currentSessionId ?? "local"
        let target: String
        switch workspace.selection?.target {
        case .citation(let key): target = "cite:\(key.stableMessageID):\(key.citeNo)"
        case .document(let key): target = "doc:\(key.ownerKind.rawValue):\(key.ownerID):\(key.subpath)"
        case nil: target = "none"
        }
        return "\(workspaceAccount.identifier):\(session):\(target)"
    }

    private var scopeWebPath: String? {
        guard let scope = currentScope, let refId = scope.refId, refId > 0 else { return nil }
        switch scope.kind {
        case .caseGroup: return "/cases/\(refId)"
        case .contract: return "/contracts/\(refId)"
        case .chat: return nil
        }
    }

    /// 期限预警条的「去 Web 核对」深链：复用当前案件页路径，不新造路由。
    private var deadlineWebAction: (() -> Void)? {
        guard let path = scopeWebPath, let onOpenInWeb else { return nil }
        return { onOpenInWeb(path) }
    }

    private func consumeTaskCenterTrigger(_ trigger: UUID?) {
        guard let trigger, trigger != lastHandledTaskCenterTrigger else { return }
        lastHandledTaskCenterTrigger = trigger
        openTaskCenterView()
    }

    /// C5：按可信文件锚点重新打开成果区原件页，不猜路径、不信任本地状态。
    private func consumeWorkspaceReopenTrigger(_ trigger: WorkspaceReopenRequest?) {
        guard let trigger, trigger.id != lastHandledWorkspaceReopenTrigger else { return }
        lastHandledWorkspaceReopenTrigger = trigger.id
        guard let ownerKind = WorkspaceOwnerKind(rawValue: trigger.ownerKind),
              trigger.ownerID > 0,
              DocumentKey.trustedSubpath(trigger.subpath) == trigger.subpath else { return }
        if workspace.account != workspaceAccount {
            workspace = WindowWorkspaceState(account: workspaceAccount, session: currentSessionId ?? "local")
        }
        let key = DocumentKey(
            account: workspaceAccount,
            ownerKind: ownerKind,
            ownerID: trigger.ownerID,
            subpath: trigger.subpath
        )
        guard workspace.openDocument(key) else { return }
        _ = workspace.selectTab(.original)
        workspaceCitation = nil
        workspaceBodyState = workspace.currentBody ?? .missing
    }

    private var workspaceInspectorView: some View {
        let recordKey = currentVerificationKey
        let currentArtifactID = workspace.currentArtifactID
        let currentDraftArtifact = currentArtifactID.flatMap { draftArtifacts[$0] }
        let openWebAction: (() -> Void)? = {
            guard let path = scopeWebPath, let onOpenInWeb else { return nil }
            return { onOpenInWeb(path) }
        }()
        return WorkspaceView(
            state: workspace,
            bodyState: workspaceBodyState,
            onSelectTab: { tab in workspace.selectTab(tab) },
            onClose: {
                lastClosedSelection = workspace.selection
                workspace.close()
            },
            onEditDraft: { text in
                workspace.editDraft(text)
                if let id = currentArtifactID, var art = draftArtifacts[id] {
                    art.editCandidate(to: text)
                    draftArtifacts[id] = art
                }
            },
            evidenceScope: currentScope ?? selectedScope,
            onQuoteEvidence: { quote in
                if !showsDockedInspector { workspace.close() }
                onQuoteEvidence?(quote)
            },
            onInsertExcerpt: { text in
                if !showsDockedInspector { workspace.close() }
                onInsertExcerpt?(text)
            },
            sourceCitation: workspaceCitation,
            onLoadFolderFile: onLoadFolderFile,
            verificationRecords: localVerificationRecords[recordKey] ?? [],
            onRecordVerification: { decision, note in
                let record = EvidenceVerificationRecord(
                    layer: .citationSnapshot,
                    sourceKey: recordKey,
                    version: "unverified",
                    scope: currentScope?.title ?? "当前会话",
                    time: Date(),
                    user: userName ?? "当前用户",
                    decision: decision,
                    note: note,
                    isLocalOnly: true
                )
                localVerificationRecords[recordKey, default: []].append(record)
            },
            draftPreview: currentDraftArtifact?.mergedPreview(),
            onDraftDecide: currentArtifactID.map { id in
                { proposalID, decision in
                    guard var art = draftArtifacts[id] else { return }
                    art.decide(proposalID, decision)
                    draftArtifacts[id] = art
                    workspace.editDraft(art.mergedPreview().candidate)
                }
            },
            onDraftUndo: currentArtifactID.map { id in
                {
                    guard var art = draftArtifacts[id], art.undoDecision() else { return }
                    draftArtifacts[id] = art
                    workspace.editDraft(art.mergedPreview().candidate)
                }
            },
            onDraftRedo: currentArtifactID.map { id in
                {
                    guard var art = draftArtifacts[id], art.redoDecision() else { return }
                    draftArtifacts[id] = art
                    workspace.editDraft(art.mergedPreview().candidate)
                }
            },
            writeBackEnabled: writeBackEnabled,
            onRequestWriteBack: onRequestWriteBack.map { handler in
                {
                    let draftText = workspace.currentDraft?.text ?? ""
                    handler(draftText, currentScope ?? selectedScope)
                }
            },
            onRequestStructuredWriteBack: onRequestStructuredWriteBack,
            onOpenInWeb: openWebAction,
            snapshotTimeline: snapshotTimeline,
            onSnapshotAnchorChange: onSnapshotAnchorChange,
            onTimelineRefresh: onTimelineRefresh,
            onTimelineSelect: onTimelineSelect,
            onTimelineCompare: onTimelineCompare,
            onTimelineRestore: onTimelineRestore
        )
    }

    private func openTaskCenterView() {
        #if os(macOS)
        activeDetailSection = .taskCenter
        #else
        showTaskCenter = true
        #endif
    }

    private func openSkillsView() {
        #if os(macOS)
        activeDetailSection = .skills
        #else
        showSkillDrawer = true
        #endif
    }

    private var sessionListView: some View {
        EquatableSessionListContainer(
            sessions: sessions,
            scopeOptions: scopeOptions,
            currentSessionId: activeDetailSection == .chat ? currentSessionId : nil,
            userName: userName,
            selectedScope: selectedScope,
            pendingSessionIds: pendingSessionIds,
            runningSessionIds: runningSessionIds,
            accountKey: accountKey,
            windowToken: windowToken,
            usageSummary: usageSummary,
            networkStatus: networkStatus,
            // 侧栏「技能」角标仅统计用户/团队/律所自建技能，不把系统内置 MCP 调用指引混成莫名数字
            skillsCount: skills.filter { $0.scope != "builtin" && $0.enabled && $0.effective }.count,
            intakeCount: wechatIntakeRecords.count,
            activeSection: activeDetailSection,
            draftSelectionGeneration: input.owner?.selection.generation,
            hasFolderLoader: onLoadFolder != nil,
            hasRename: onRenameSession != nil,
            hasLogout: onLogout != nil,
            hasRefresh: onRefreshSessions != nil,
            hasSettings: onOpenSettings != nil,
            onSelect: { id in
                showSessions = false
                activeDetailSection = .chat
                onSelectSession(id)
            },
            onNewSession: { scope in
                showSessions = false
                activeDetailSection = .chat
                onNewSession(scope)
            },
            onDelete: onDeleteSession,
            onRename: onRenameSession,
            onLogout: onLogout,
            onSelectScope: { scope in
                showSessions = false
                activeDetailSection = .chat
                onSelectScope?(scope)
            },
            onOpenTaskCenter: {
                showSessions = false
                openTaskCenterView()
            },
            onLoadFolder: onLoadFolder,
            onRefresh: onRefreshSessions,
            onOpenSettings: onOpenSettings,
            onNetworkRecheck: onNetworkRecheck,
            onNetworkDismiss: onNetworkDismiss,
            onOpenSkills: {
                showSessions = false
                handleManageSkills()
            },
            onOpenCommandPaletteHost: {
                #if os(macOS)
                return {
                    FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.14)) {
                        showCommandPaletteOverlay = true
                    }
                }
                #else
                return nil
                #endif
            }()
        )
        .equatable()
    }

    @ViewBuilder
    private var rootLayout: some View {
        #if os(iOS)
        NavigationStack {
            chatContent
                .navigationTitle("法穿 Bot")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .topBarLeading) {
                        Button { showSessions = true } label: { Image(systemName: "list.bullet") }
                            .accessibilityLabel("会话列表")
                    }
                    ToolbarItem(placement: .topBarTrailing) {
                        Button { showFind = true } label: { Image(systemName: "magnifyingglass") }
                            .accessibilityLabel("在当前会话查找")
                    }
                }
        }
        .sheet(isPresented: $showSessions) {
            NavigationStack {
                sessionListView
                    .navigationTitle("会话")
                    .navigationBarTitleDisplayMode(.inline)
                    .toolbar {
                        ToolbarItem(placement: .confirmationAction) { Button("完成") { showSessions = false } }
                    }
            }
        }
        #else
        Group {
            if layoutDecision.mode == .wide {
                NavigationSplitView(columnVisibility: $columnVisibility) {
                    sessionListView
                        // 后台的 Bot 仍保留草稿；要在侧栏这一列移除系统按钮，禁用视图只会把它变灰。
                        .toolbar(removing: isEnabled ? nil : .sidebarToggle)
                        // 列宽放在 toolbar(removing:) 外层，否则系统分栏会回落到 140 pt。
                        // 列宽全部读 ChatLayoutPolicy：ideal 来自持久化偏好，max 随可用宽度夹紧。
                        .navigationSplitViewColumnWidth(
                            min: layoutPolicy.sidebarMinimumWidth,
                            ideal: layoutPreferences.sidebarWidth,
                            max: layoutDecision.sidebarMaximumWidth
                        )
                        .background(GeometryReader { proxy in
                            Color.clear
                                .onChange(of: proxy.size.width) { _, width in
                                    persistSidebarWidth(width)
                                }
                        })
                } detail: {
                    macOSDetailPane
                        .frame(minWidth: layoutPolicy.chatMinimumWidth, maxWidth: .infinity)
                        // 系统 inspector：可拖拽列宽、随系统分栏渲染，取代手写 HStack + 1pt 分隔线 + 固定 frame。
                        .inspector(isPresented: dockedInspectorBinding) {
                            workspaceInspectorView
                                .inspectorColumnWidth(
                                    min: layoutPolicy.inspectorMinimumWidth,
                                    ideal: layoutPreferences.inspectorWidth,
                                    max: layoutPolicy.inspectorMaximumWidth
                                )
                        }
                }
            } else {
                // B1：小 Mac / iPad 分屏自动收侧栏，聊天优先；侧栏从工具栏按钮以 sheet 打开。
                NavigationStack {
                    macOSDetailPane
                        .toolbar {
                            ToolbarItem(placement: .navigation) {
                                Button { showSessions = true } label: { Image(systemName: "list.bullet") }
                                    .accessibilityLabel("会话列表")
                            }
                        }
                }
            }
        }
        .sheet(isPresented: $showSessions) { sessionListView }
        #endif
    }

    /// macOS 空对话且无阻塞提示/审批时采用居中迎宾画布，将悬浮输入框直接置于问候语与快捷胶囊之间。
    private var usesCenteredEmptyHero: Bool {
        #if os(macOS)
        return messages.isEmpty
            && !isLoadingHistory
            && (errorMessage ?? "").isEmpty
            && input.status == nil
            && approvals.isEmpty
        #else
        return false
        #endif
    }

    private var chatContent: some View {
        VStack(spacing: 0) {
            if showsTopBar { topBar }
            if let crossDeviceBanner {
                CrossDeviceBannerView(
                    model: crossDeviceBanner,
                    onRecheck: onCrossDeviceRecheck,
                    onDismiss: onCrossDeviceDismiss
                )
                    .frame(maxWidth: layoutPolicy.maxReadingWidth)
                    .frame(maxWidth: .infinity)
                    .padding(.horizontal, FachuanSpacing.lg)
                    .padding(.top, FachuanSpacing.xs)
            }
            if currentScope?.kind == .caseGroup,
               let caseId = currentScope?.refId,
               caseDeadlineSlice.caseId == caseId {
                CaseDeadlineStrip(
                    deadlines: caseDeadlineSlice.deadlines,
                    isLoading: caseDeadlineSlice.isLoading,
                    hasLoaded: caseDeadlineSlice.hasLoaded,
                    errorMessage: caseDeadlineSlice.errorMessage,
                    onRetry: caseDeadlineSlice.onRetry,
                    onOpenWeb: deadlineWebAction
                )
                    .frame(maxWidth: layoutPolicy.maxReadingWidth)
                    .frame(maxWidth: .infinity)
                    .padding(.horizontal, FachuanSpacing.lg)
                    .padding(.top, FachuanSpacing.xs)
            }
            if let notice = visibleTaskCancelNotice {
                taskCancelNoticeView(notice)
            }
            if let networkStatus, networkStatus.isVisible {
                NetworkStatusBanner(
                    model: networkStatus,
                    onRecheck: onNetworkRecheck,
                    onDismiss: onNetworkDismiss
                )
                    .frame(maxWidth: layoutPolicy.maxReadingWidth)
                    .frame(maxWidth: .infinity)
                    .padding(.horizontal, FachuanSpacing.lg)
                    .padding(.top, FachuanSpacing.xs)
            }
            if let uiActionBanner {
                uiActionBannerView(uiActionBanner)
            }
            if let errorMessage, !errorMessage.isEmpty {
                errorBanner(errorMessage)
            }
            if usesCenteredEmptyHero {
                emptyStateView(showsCenteredComposer: true) {
                    VStack(spacing: 0) {
                        composerPreDockAccessories
                        composerWithPanels
                    }
                }
            } else {
                messageArea
                composerPreDockAccessories
                if let status = input.status {
                    let titles = Dictionary(sessions.map { ($0.sessionId, $0.title) }, uniquingKeysWith: { first, _ in first })
                    RunStatusView(status: status, input: input, sessionTitles: titles, select: onSelectSession)
                        .id(status.id)
                }
                if let pendingApproval = approvals.first {
                    InlineApprovalBar(
                        approval: pendingApproval,
                        entry: approvalEntries[pendingApproval.approvalId],
                        isActionable: approvalEntries[pendingApproval.approvalId]?.isActionable,
                        ownershipNote: approvalOwnershipNote(pendingApproval),
                        queuedCount: approvals.count,
                        onOpenDetail: { detailApprovalID = pendingApproval.approvalId },
                        onDecide: { approved, reason in
                            onApprove(pendingApproval.approvalId, approved, reason)
                        }
                    )
                    .frame(maxWidth: layoutPolicy.maxReadingWidth)
                    .frame(maxWidth: .infinity)
                    .padding(.horizontal, FachuanSpacing.lg)
                    .padding(.bottom, FachuanSpacing.sm)
                }
                composerWithPanels
            }
        }
        .background(FachuanColor.background)
        #if os(macOS)
        .onDrop(of: [.fileURL], isTargeted: $dropTargeted) { providers in
            handleDrop(providers)
        }
        .overlay {
            if dropTargeted {
                RoundedRectangle(cornerRadius: FachuanRadius.panel)
                    .stroke(FachuanColor.statusBlue.opacity(0.6), style: StrokeStyle(lineWidth: 2, dash: [6]))
                    .padding(8)
                    .allowsHitTesting(false)
            }
        }
        #endif
        .alert("复制敏感内容？", isPresented: pendingSensitiveCopyBinding, presenting: pendingSensitiveCopy) { payload in
            Button("取消", role: .cancel) { pendingSensitiveCopy = nil }
            Button("仍要复制") {
                finishCopy(payload)
                pendingSensitiveCopy = nil
            }
        } message: { payload in
            Text(payload.preflight.sensitivityNotice ?? "包含思考过程或工具调用记录，请确认后再粘贴到外部文档。")
        }
        .sheet(item: approvalDetailBinding) { approval in
            ApprovalSheet(
                approval: approval,
                isActionable: approvalEntries[approval.approvalId]?.isActionable,
                ownershipNote: approvalOwnershipNote(approval),
                onDecide: { approved, reason in
                    detailApprovalID = nil
                    onApprove(approval.approvalId, approved, reason)
                }
            )
        }
    }

    @ViewBuilder
    private var composerPreDockAccessories: some View {
        if !queuedSteers.isEmpty {
            queuedSteerBar
        }
        if let attachmentNotice {
            attachmentNoticeRow(attachmentNotice)
        }
        if let exportNotice {
            HStack(spacing: FachuanSpacing.xs) {
                Image(systemName: "square.and.arrow.up")
                    .font(FachuanType.micro)
                    .accessibilityHidden(true)
                Text(exportNotice).font(FachuanType.meta).lineLimit(2)
                Spacer(minLength: 0)
                Button { self.exportNotice = nil } label: {
                    Image(systemName: "xmark")
                        .font(FachuanType.micro)
                        .accessibilityHidden(true)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("关闭导出提示")
            }
            .foregroundStyle(FachuanColor.statusBlueFg)
            .padding(.horizontal, FachuanSpacing.lg)
            .padding(.vertical, 4)
        }
        // 首行选段或已选材料（@ 引用 / 附件）有内容时才出现材料区。
        if input.draft.hasMaterials {
            VStack(spacing: 0) {
                if let pending = quoteReplacement {
                    quoteReplacementBar(pending)
                }
                if let quote = input.draft.quote {
                    QuotedBar(quote: quote, onRemove: input.removeQuote)
                }
                if !input.draft.mentions.isEmpty {
                    MentionChips(
                        mentions: input.draft.mentions,
                        onRemove: input.removeMention,
                        scope: currentScope
                    )
                }
                if !input.draft.attachments.isEmpty {
                    AttachmentChipsView(
                        attachments: input.draft.attachments,
                        onRemove: input.removeAttachment
                    )
                }
            }
            .frame(maxWidth: layoutPolicy.maxReadingWidth)
            .frame(maxWidth: .infinity)
        }
        BackgroundRunsBar(background: background)
            .frame(maxWidth: layoutPolicy.maxReadingWidth)
            .frame(maxWidth: .infinity)
    }

    private var composerWithPanels: some View {
        composer
            .background {
                // 面板跟随单稿失效；同一会话提交后保留 TextEditor 焦点，下一句可直接输入。
                Color.clear
                    .fileImporter(isPresented: presentingImporter, allowedContentTypes: [.data],
                                  allowsMultipleSelection: true, onCompletion: handleImport)
                    .sheet(isPresented: $showFolderSheet) { folderTreeSheet }
                    .id(input.owner)
            }
            .id(input.owner?.selection.generation)
    }

    @ViewBuilder
    private var draftStatus: some View {
        if input.memoryOnly || !input.localDrafts.isEmpty || !input.recoverable.isEmpty {
            HStack(spacing: FachuanSpacing.sm) {
                if input.memoryOnly {
                    HStack(spacing: 4) {
                        Image(systemName: "lock.slash")
                            .font(.system(size: 10, weight: .medium))
                            .accessibilityHidden(true)
                        Text("草稿仅本次可用")
                            .fachuanFont(.micro)
                    }
                    .foregroundStyle(FachuanColor.mutedForeground)
                }
                if !input.localDrafts.isEmpty {
                    Menu {
                        ForEach(input.localDrafts, id: \.key) { item in
                            Button(draftLabel(item)) { input.selectLocal(item.key) }
                        }
                    } label: {
                        HStack(spacing: 4) {
                            Image(systemName: "doc.text")
                                .font(.system(size: 10, weight: .medium))
                                .accessibilityHidden(true)
                            Text("草稿 \(input.localDrafts.count)")
                                .fachuanFont(.micro, weight: .medium)
                        }
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 4)
                        .background(FachuanColor.muted, in: Capsule())
                    }
                    .menuStyle(.borderlessButton)
                    .menuIndicator(.hidden)
                    .fixedSize()
                }
                if !input.recoverable.isEmpty {
                    Menu {
                        ForEach(input.recoverable) { snapshot in
                            Button(String(snapshot.text.prefix(36))) { recovering = true; review = snapshot }
                        }
                    } label: {
                        HStack(spacing: 4) {
                            Image(systemName: "clock.arrow.circlepath")
                                .font(.system(size: 10, weight: .medium))
                                .accessibilityHidden(true)
                            Text("未确认发送 \(input.recoverable.count)")
                                .fachuanFont(.micro, weight: .medium)
                        }
                        .foregroundStyle(FachuanColor.statusYellowFg)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 4)
                        .background(FachuanColor.statusYellowBg, in: Capsule())
                    }
                    .menuStyle(.borderlessButton)
                    .menuIndicator(.hidden)
                    .fixedSize()
                }
                Spacer(minLength: 0)
            }
            .frame(maxWidth: layoutPolicy.maxReadingWidth)
            .frame(maxWidth: .infinity)
            .padding(.horizontal, FachuanSpacing.lg)
            .padding(.bottom, FachuanSpacing.xs)
        }
    }

    /// askReplace：已有选段与新选段都列出来，由用户决定替换或保留原选段。
    private func quoteReplacementBar(_ pending: PendingQuoteReplacement) -> some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            Text("已有一段引用，是否替换？")
                .font(FachuanType.meta.weight(.medium))
                .foregroundStyle(FachuanColor.foreground)
            Text("当前：\(pending.existing.name) · \(pending.existing.text)")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(2)
            Text("新的：\(pending.incoming.name) · \(pending.incoming.text)")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(2)
            HStack(spacing: FachuanSpacing.sm) {
                Button("替换") { onConfirmQuoteReplacement?() }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.small)
                    .disabled(onConfirmQuoteReplacement == nil)
                Button("保留原选段") { onCancelQuoteReplacement?() }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                    .disabled(onCancelQuoteReplacement == nil)
            }
        }
        .padding(FachuanSpacing.sm)
        .frame(maxWidth: layoutPolicy.maxReadingWidth, alignment: .leading)
        .background(FachuanColor.statusYellowBg, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .padding(.horizontal, FachuanSpacing.lg)
        .accessibilityIdentifier("bot.quote.replacement")
    }

    private func draftLabel(_ draft: ComposerDraft) -> String {
        let scope = scopeOptions.first { $0.id == "\(draft.key.kind?.rawValue ?? ""):\(draft.key.refID ?? 0)" }
        let text = draft.text.isEmpty ? "材料或待发消息" : String(draft.text.prefix(24))
        return "\(scope?.name ?? "通用对话") · \(text)"
    }

    /// 显式 focus token：只递增令牌，不直接 makeFirstResponder；异步与 IME/sheet 守卫在 ComposerNativeEditor。
    private func requestComposerFocus() {
        composerFocusRequest = UUID()
    }

    private var composer: some View {
        Group {
            if input.scopeConfirmed {
                composerView
                    .transition(.opacity)
            } else {
                ComposerScopePlaceholder(
                    isPending: isLoadingHistory,
                    showsDisclaimerFooter: !usesCenteredEmptyHero
                )
                    .transition(.opacity)
            }
        }
        .animation(reduceMotion ? nil : .easeOut(duration: 0.18), value: input.scopeConfirmed)
    }

    private var composerView: some View {
        ComposerView(
            text: input.text, isStreaming: isStreaming, isEnabled: !isLoadingHistory,
            isSteering: isSteering || input.submitting || input.creating || input.status?.blocksSend == true,
            canSteer: canSteer,
            background: input.background, onSubmit: input.submit,
            onPreview: { recovering = false; review = input.preview() }, onStop: onStop,
            onPickAttachment: { if input.isCurrent() { importerOwner = input.owner } },
            onMentionQuery: onMentionQuery, onPickMention: input.pickMention,
            skills: skills, hasSession: hasSession, onCompact: onCompact,
            onManageSkills: { handleManageSkills() },
            outputTokens: turnOutputTokens, inputTokens: turnInputTokens,
            contextUsage: contextUsage, isCompacting: isCompacting,
            onPasteAttachment: { addPastedAttachment($0) },
            onPasteFileURLs: { urls in
                guard input.isCurrent() else { return }
                addAttachments(from: urls)
            },
            onPickFolder: folderPickAction,
            backends: backends, selectedBackend: selectedBackend,
            selectedModel: selectedModel, selectedThinkingLevel: selectedThinkingLevel,
            onSelectBackend: onSelectBackend, onSelectModel: onSelectModel,
            onSelectThinkingLevel: onSelectThinkingLevel,
            mentionScope: currentScope,
            mentionDraftGeneration: input.owner?.selection.generation.uuidString,
            mentionErrorText: [errorMessage, lastErrorDetail]
                .compactMap { $0 }
                .filter { !$0.isEmpty }
                .joined(separator: " "),
            focusRequest: composerFocusRequest,
            networkPathStatus: networkPathStatus,
            transportFailureKind: transportFailureKind,
            activeScopeTitle: activeScopeTitle,
            showsDisclaimerFooter: !usesCenteredEmptyHero,
            scopeOptions: scopeOptions,
            selectedScope: currentScope ?? selectedScope,
            onSelectScope: onSelectScope,
            localDraftMenus: Array(input.localDrafts.enumerated()).map { idx, item in
                ComposerDraftMenuItem(id: "draft-\(idx)-\(item.key.hashValue)", title: draftLabel(item)) {
                    input.selectLocal(item.key)
                }
            },
            recoverableSendMenus: input.recoverable.map { snapshot in
                let preview = snapshot.text.trimmingCharacters(in: .whitespacesAndNewlines)
                let label = preview.isEmpty ? "含材料/选段" : String(preview.prefix(32))
                return ComposerDraftMenuItem(id: snapshot.id.uuidString, title: label) {
                    recovering = true
                    review = snapshot
                }
            }
        )
    }

    /// 文件夹按钮：只有外部给得出目录加载器且有绑定业务范围时才出现
    private var folderPickAction: (() -> Void)? {
        guard onLoadFolder != nil, currentScope?.refId != nil else { return nil }
        return { showFolderSheet = true }
    }

    private func handleManageSkills() {
        if let onManageSkills {
            onManageSkills()
        } else {
            openSkillsView()
        }
    }

    #if os(macOS)
    private var macOSCommandPaletteOverlay: some View {
        let localKey = (accountKey ?? userName ?? "anonymous").trimmingCharacters(in: .whitespacesAndNewlines)
        let archived = SessionLocalStore(accountKey: localKey.isEmpty ? "anonymous" : localKey).load().archivedIDs
        return ZStack(alignment: .top) {
            Color.black.opacity(colorScheme == .dark ? 0.36 : 0.14)
                .ignoresSafeArea()
                .contentShape(Rectangle())
                .onTapGesture {
                    FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.12)) {
                        showCommandPaletteOverlay = false
                    }
                }

            SessionCommandPaletteView(
                sessions: sessions,
                scopeOptions: scopeOptions,
                selectedScope: selectedScope,
                pendingSessionIds: pendingSessionIds,
                runningSessionIds: runningSessionIds,
                archivedIDs: archived,
                includeOpenMaterials: onLoadFolder != nil && selectedScope.refId != nil,
                onPickSession: { sessionId in
                    activeDetailSection = .chat
                    onSelectSession(sessionId)
                },
                onPickScope: { option in
                    guard let scope = SessionFilter.scope(from: option) else { return }
                    activeDetailSection = .chat
                    onSelectScope?(scope)
                },
                onAction: { action in
                    switch action {
                    case .newSessionInScope:
                        activeDetailSection = .chat
                        onNewSession(selectedScope)
                    case .openTaskCenter:
                        openTaskCenterView()
                    case .openMaterials:
                        if onLoadFolder != nil, selectedScope.refId != nil {
                            showFolderSheet = true
                        }
                    }
                },
                onDismiss: {
                    FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.12)) {
                        showCommandPaletteOverlay = false
                    }
                }
            )
            .fachuanFloatingCard(cornerRadius: FachuanRadius.panel)
            .padding(.top, 84)
            .padding(.horizontal, 24)
        }
        .transition(.opacity)
        .zIndex(50)
    }

    @ViewBuilder
    private var macOSDetailPane: some View {
        switch activeDetailSection {
        case .chat:
            chatContent
        case .skills:
            SkillDrawerSheet(
                skills: skills,
                isEmbedded: true,
                onClose: { activeDetailSection = .chat },
                onToggle: { key, enabled in onToggleSkill?(key, enabled) },
                onCreateSkill: onCreateSkill,
                onDeleteSkill: onDeleteSkill
            )
            .onExitCommand { activeDetailSection = .chat }
        case .taskCenter:
            TaskCenterView(
                tasks: taskCenterTasks,
                pendingEntries: Array(approvalEntries.values) + Array(questionEntries.values),
                backgroundById: taskCenterBackgroundById,
                synthesisJobs: taskCenterSynthesisJobs,
                sessionScopes: taskCenterSessionScopes,
                onOpenSession: { id in
                    activeDetailSection = .chat
                    onSelectSession(id)
                },
                onResync: { onTaskCenterResync?() },
                isResyncing: taskCenterIsResyncing,
                onCancelTask: onTaskCenterCancel,
                wechatIntakeRecords: wechatIntakeRecords,
                wechatIntakeTotal: wechatIntakeTotal,
                onAskAboutIntake: onAskAboutIntake.map { handler in
                    { record in activeDetailSection = .chat; handler(record) }
                },
                onOpenIntakeInWeb: onOpenIntakeInWeb.map { handler in
                    { record in activeDetailSection = .chat; handler(record) }
                },
                onClose: { activeDetailSection = .chat }
            )
            .onExitCommand { activeDetailSection = .chat }
        }
    }
    #endif

    private var queuedSteerBar: some View {
        HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: "text.bubble")
                .font(FachuanType.micro)
            Text("已插话 \(queuedSteers.count) 条，将在本轮生效")
                .font(FachuanType.meta)
                .lineLimit(1)
            Spacer()
            if let onRevokeQueued {
                Button("撤回", action: onRevokeQueued)
                    .font(FachuanType.meta)
                    .buttonStyle(.plain)
            }
        }
        .foregroundStyle(FachuanColor.mutedForeground)
        .padding(.horizontal, FachuanSpacing.lg)
        .padding(.vertical, 4)
    }

    private var availableBackends: [BackendOption] { backends.filter(\.available) }

    // MARK: - 会话顶栏 / 界面动作横幅 / 错误横幅

    /// 有业务归属、已有会话或正在生成时才显示；Agent / 模型 / 思考强度 / 上下文
    /// 都在输入区底栏，顶栏只保留会话身份与导出。
    private var showsTopBar: Bool {
        currentScope != nil || currentSession != nil || isStreaming || !messages.isEmpty
    }

    private var topBar: some View {
        ChatHeaderBar(
            currentSession: currentSession,
            currentScope: currentScope,
            scopeContextText: scopeContextText,
            scopeWebPath: scopeWebPath,
            isCurrentTask: isCurrentTask,
            isStreaming: isStreaming,
            hasMessages: !messages.isEmpty,
            cancelAction: topBarCancelAction,
            isCancellingTask: currentSessionId.map { cancellingTaskSessionIds.contains($0) } ?? false,
            bots: bots,
            hasReviewSynthesis: reviewSynthesis != nil,
            onRenameSession: onRenameSession,
            onCancelTask: onCancelTask.map { handler in { runCancelTask(handler) } },
            onOpenFind: { showFind = true },
            onOpenCaseContext: onOpenCaseContext,
            onOpenInWeb: onOpenInWeb,
            onSelectBot: onSelectBot,
            onOpenMultiLane: { showMultiLane = true },
            onOpenReviewSynthesis: { showReviewSynthesis = true },
            onOpenMemoryNote: {
                memoryDraft = MemoryNoteDraft(
                    content: "",
                    target: memoryTargets.first(where: \.isValid),
                    sessionID: currentSessionId,
                    kind: .inference,
                    classification: .teamCaseNote
                )
                memoryRetainReason = nil
                showMemoryNote = true
            },
            onExport: { format, includeThinking, includeTools, jsonMode in
                exportSession(
                    format: format,
                    includeThinking: includeThinking,
                    includeTools: includeTools,
                    jsonMode: jsonMode
                )
            },
            onCopySession: { markdown, includeThinking, includeTools in
                copySession(
                    markdown: markdown,
                    includeThinking: includeThinking,
                    includeTools: includeTools
                )
            }
        )
    }

    private var isCurrentTask: Bool { currentSession?.origin == "task" }

    private var currentSession: AgentSession? {
        guard let currentSessionId else { return nil }
        return sessions.first { $0.sessionId == currentSessionId }
    }

    /// C13：顶栏取消动作与任务中心同一判定：排队中给「取消排队」，运行中只提示不支持强停。
    private var topBarCancelAction: TaskCancelTopBarModel.Action {
        TaskCancelTopBarModel.action(
            taskState: currentSession?.taskState,
            isTaskSession: isCurrentTask,
            isCancelling: currentSessionId.map { cancellingTaskSessionIds.contains($0) } ?? false
        )
    }

    private var visibleTaskCancelNotice: TaskCancelTopBarModel.Notice? {
        guard let sessionId = currentSessionId else { return nil }
        return TaskCancelTopBarModel.visibleNotice(currentSessionId: sessionId, notice: taskCancelNotices[sessionId])
    }

    /// 顶栏取消排队回执行：文案、语气、是否需要「重新同步」全部取任务中心同一份纯模型。
    private func taskCancelNoticeView(_ notice: TaskCancelTopBarModel.Notice) -> some View {
        let isFailure = notice.tone == .failure
        let canResync = notice.needsResync && onTaskCenterResync != nil
        return HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: isFailure ? "exclamationmark.triangle" : "info.circle")
                .font(FachuanType.micro)
            Text(TaskCancelTopBarModel.displayText(for: notice, canResync: canResync))
                .font(FachuanType.meta)
                .lineLimit(2)
                .accessibilityIdentifier("bot.topBar.cancelFeedback")
            Spacer(minLength: 0)
            if canResync, let onTaskCenterResync {
                Button("重新同步") {
                    // MF-1：重新同步后立即清掉失败回执，避免红条与「重新同步」文案残留到手动关闭。
                    taskCancelNotices[notice.sessionId] = nil
                    onTaskCenterResync()
                }
                    .font(FachuanType.meta)
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("bot.topBar.cancelResync")
            }
            Button {
                taskCancelNotices[notice.sessionId] = nil
            } label: {
                Image(systemName: "xmark").font(FachuanType.micro)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("关闭取消回执")
        }
        .foregroundStyle(isFailure ? FachuanColor.statusRedFg : FachuanColor.statusBlueFg)
        .padding(.horizontal, FachuanSpacing.lg)
        .padding(.vertical, FachuanSpacing.xs)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(isFailure ? FachuanColor.statusRedBg : FachuanColor.statusBlueBg)
    }

    /// C13：走与任务中心相同的回执链路（`TaskCancelOutcome` → `TaskCenterModel.cancelFeedback`）。
    /// 请求中禁用按钮显示「取消中…」；回执按会话归属展示，成功 3 秒自动收起，失败保留到重新同步/关闭。
    private func runCancelTask(_ cancel: @escaping (String) async -> TaskCancelOutcome) {
        guard let sessionId = currentSessionId, !cancellingTaskSessionIds.contains(sessionId) else { return }
        cancellingTaskSessionIds.insert(sessionId)
        taskCancelNotices[sessionId] = nil
        Task { @MainActor in
            let outcome = await cancel(sessionId)
            cancellingTaskSessionIds.remove(sessionId)
            let notice = TaskCancelTopBarModel.notice(sessionId: sessionId, outcome: outcome)
            taskCancelNotices[sessionId] = notice
            if let delay = notice.autoDismissAfter {
                try? await Task.sleep(for: delay)
                if taskCancelNotices[sessionId] == notice {
                    taskCancelNotices[sessionId] = nil
                }
            }
        }
    }

    /// 「本委托 · 项目名」/「本案 · 案件名」；任务式会话没业务范围时退回会话标题。
    private var scopeContextText: String {
        if let scope = currentScope, scope.kind != .chat {
            let unit = scope.kind == .caseGroup ? "本案" : "本委托"
            let fallback = scope.kind == .caseGroup
                ? "案件 #\(scope.refId ?? 0)"
                : "项目 #\(scope.refId ?? 0)"
            return "\(unit) · \(scope.title.isEmpty ? fallback : scope.title)"
        }
        let title = currentSession?.title ?? ""
        return title.isEmpty ? "任务会话" : "任务 · \(title)"
    }

    /// 仅在已绑定案件/委托时返回的归属文案（供输入框顶部状态条展示；通用对话返回 nil）。
    private var activeScopeTitle: String? {
        guard let scope = currentScope, scope.kind != .chat else { return nil }
        return scopeContextText
    }

    /// 动作名 → 中文名；未知动作原样回落（「AI 操作了 ui_xxx」比一行空白更可诊断）。
    public static func uiActionLabel(_ action: String) -> String {
        switch action {
        case "ui_navigate": return "跳转页面"
        case "ui_copilot_open": return "打开助手"
        default: return action
        }
    }

    /// 动作执行态 → 文案；ok 只说完成，其余带动作名。
    public static func uiActionBannerText(action: String, state: String) -> String {
        switch state {
        case "ok": return "AI 已完成"
        case "error": return "AI 操作失败：\(uiActionLabel(action))"
        case "aborted": return "AI 操作已取消：\(uiActionLabel(action))"
        default: return "AI 正在操作：\(uiActionLabel(action))"
        }
    }

    private func uiActionBannerView(_ banner: (action: String, state: String)) -> some View {
        let tone: (bg: Color, fg: Color) = banner.state == "error"
            ? (FachuanColor.statusRedBg, FachuanColor.statusRedFg)
            : (FachuanColor.statusBlueBg, FachuanColor.statusBlueFg)
        return HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: banner.state == "error" ? "exclamationmark.triangle" : "wand.and.stars")
                .font(FachuanType.micro)
            Text(Self.uiActionBannerText(action: banner.action, state: banner.state))
                .font(FachuanType.meta)
                .lineLimit(1)
            Spacer(minLength: 0)
            if banner.state == "error", let onOpenInWeb {
                Button("在 Web 标签打开") {
                    onOpenInWeb(uiActionPath ?? scopeWebPath ?? "/")
                }
                .font(FachuanType.micro.weight(.medium))
                .buttonStyle(.bordered)
                .controlSize(.mini)
            }
        }
        .foregroundStyle(tone.fg)
        .padding(.horizontal, FachuanSpacing.lg)
        .padding(.vertical, 4)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(tone.bg)
    }

    private func errorBanner(_ message: String) -> some View {
        HStack(alignment: .top, spacing: FachuanSpacing.xs) {
            Image(systemName: "exclamationmark.triangle")
                .font(FachuanType.micro)
            VStack(alignment: .leading, spacing: 1) {
                Text(message)
                    .font(FachuanType.small)
                    .lineLimit(2)
                if let lastErrorDetail, !lastErrorDetail.isEmpty {
                    Text(lastErrorDetail)
                        .font(FachuanType.micro)
                        .lineLimit(2)
                        .opacity(0.85)
                }
            }
            Spacer(minLength: 0)
            if let status = input.status, status.canRetry, let onRetry {
                retryButton(status, onRetry)
                    .font(FachuanType.meta)
                    .buttonStyle(.plain)
            }
            if let onDismissError {
                Button(action: onDismissError) {
                    Image(systemName: "xmark").font(FachuanType.micro)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("关闭错误提示")
            }
        }
        .foregroundStyle(FachuanColor.statusRedFg)
        .padding(.horizontal, FachuanSpacing.lg)
        .padding(.vertical, FachuanSpacing.xs)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(FachuanColor.statusRedBg)
    }

    /// 错误横幅的重试只指向原失败操作（`RunStatus.id`），不重发当前草稿；冷却期内禁用倒计时。
    @ViewBuilder
    private func retryButton(_ status: RunStatus, _ onRetry: @escaping (UUID) -> Void) -> some View {
        if let deadline = status.retryAfter, deadline > Date() {
            TimelineView(.periodic(from: .now, by: 1)) { context in
                let remaining = deadline.timeIntervalSince(context.date)
                if remaining > 0 {
                    Text("\(Int(ceil(remaining))) 秒后可重试")
                        .monospacedDigit()
                        .foregroundStyle(FachuanColor.mutedForeground)
                } else {
                    Button("重试") { onRetry(status.id) }
                }
            }
        } else {
            Button("重试") { onRetry(status.id) }
                .disabled(input.submitting || status.blocksSend)
                .accessibilityIdentifier("bot.error.retry")
        }
    }

    private func attachmentNoticeRow(_ notice: String) -> some View {
        HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: "exclamationmark.triangle")
                .font(FachuanType.micro)
            Text(notice)
                .font(FachuanType.meta)
                .lineLimit(2)
            Spacer(minLength: 0)
            Button {
                attachmentNotice = nil
            } label: {
                Image(systemName: "xmark").font(FachuanType.micro)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("关闭附件提示")
        }
        .foregroundStyle(FachuanColor.statusYellowFg)
        .padding(.horizontal, FachuanSpacing.lg)
        .padding(.vertical, 4)
    }

    // MARK: - 目录树 sheet

    @ViewBuilder
    private var folderTreeSheet: some View {
        if let onLoadFolder, let scope = currentScope, let ownerId = scope.refId {
            FolderTreeSheet(
                title: scope.kind == .caseGroup ? "案件材料" : "合同材料",
                ownerKind: scope.kind == .caseGroup ? "case" : "contract",
                ownerId: ownerId,
                loadEntries: { subpath in await onLoadFolder(scope, subpath) },
                onPick: { pick in
                    showFolderSheet = false
                    _ = input.pickMention(MentionCandidate(
                        kind: pick.isFolder ? "folder" : "document",
                        label: pick.name,
                        sublabel: pick.subpath,
                        subpath: pick.subpath,
                        ownerKind: pick.kind,
                        ownerId: pick.ownerId
                    ))
                }
            )
        } else {
            Text("当前会话没有绑定文件夹")
                .font(FachuanType.small)
                .foregroundStyle(FachuanColor.mutedForeground)
                .padding(FachuanSpacing.xl)
        }
    }

    private var messageArea: some View {
        let key = input.draft.key
        let groups = Self.messageGroups(messages)
        let latestAssistantID = messages.last(where: { $0.role == .assistant })?.id
        let streamTailVersion = (messages.last?.content.count ?? 0) + (messages.last?.thinking.count ?? 0)
        return ScrollViewReader { proxy in
            ScrollView {
                if isLoadingHistory && messages.isEmpty {
                    VStack(spacing: FachuanSpacing.sm) {
                        ProgressView()
                        Text("正在加载历史…")
                            .font(FachuanType.small)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.top, 80)
                } else if messages.isEmpty {
                    emptyState
                } else {
                    VStack(spacing: 0) {
                        if hasOlder {
                            loadOlderRow
                        }
                        LazyVStack(alignment: .leading, spacing: FachuanSpacing.lg) {
                            ForEach(groups) { group in
                                messageGroup(group, latestAssistantID: latestAssistantID)
                                    .id(group.id)
                                    // 只写非观察引用盒，滚动跨顶时零 SwiftUI 重绘（不再触发整窗与侧栏重算）。
                                    .onGeometryChange(for: Bool.self) { geometry in
                                        let frame = geometry.frame(in: .scrollView)
                                        return frame.minY <= FachuanSpacing.lg && frame.maxY > 0
                                    } action: { atTop in
                                        if atTop, input.isCurrent() {
                                            readingStore.setTopID(group.id, for: key)
                                        }
                                    }
                            }
                            bottomAnchorSentinel(for: key)
                        }
                        .frame(maxWidth: layoutPolicy.maxReadingWidth, alignment: .leading)
                        .padding(.horizontal, FachuanSpacing.lg)
                        .padding(.vertical, FachuanSpacing.lg)
                        .frame(maxWidth: .infinity)
                    }
                }
            }
            #if os(iOS)
            .scrollDismissesKeyboard(.interactively)
            #endif
            .modifier(ChatScrollTrackingModifier(
                key: key,
                isCurrent: input.isCurrent,
                isStreaming: isStreaming,
                streamTailVersion: streamTailVersion,
                readingStore: readingStore,
                scrollState: scrollState,
                onFollowBottom: {
                    scrollToLast(proxy, animated: false)
                }
            ))
            .onChange(of: messages.last?.id) { _, _ in
                if scrollState.isAtBottom && !scrollState.isUserInteracting {
                    scrollToLast(proxy, animated: !isStreaming)
                }
            }
            .onChange(of: pendingJumpMessageID) { _, targetID in
                guard let targetID else { return }
                if let group = groups.first(where: { g in g.rows.contains(where: { $0.id == targetID }) }) {
                    scrollState.cancelPendingFollow()
                    scrollState.setAtBottom(false)
                    readingStore.setAtBottom(false, for: key)
                    FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeInOut(duration: 0.2)) {
                        proxy.scrollTo(group.id, anchor: .center)
                    }
                }
                pendingJumpMessageID = nil
            }
            // B4：向上分页头插更早历史时保持当前可见消息不跳底。
            .onChange(of: messages.first?.id) { old, new in
                guard old != nil, new != nil, old != new,
                      let top = readingStore.anchor(for: key).topID,
                      groups.contains(where: { $0.id == top }) else { return }
                Task { @MainActor in
                    try? await Task.sleep(for: .milliseconds(30))
                    proxy.scrollTo(top, anchor: .top)
                }
            }
            .onAppear {
                let saved = readingStore.anchor(for: key)
                scrollState.resetForSession(atBottom: saved.atBottom)
                if !saved.atBottom, let id = saved.topID, groups.contains(where: { $0.id == id }) {
                    proxy.scrollTo(id, anchor: .top)
                } else {
                    scrollToLast(proxy, animated: false)
                }
            }
            .onDisappear {
                scrollState.cancelPendingFollow()
            }
            .overlay(alignment: .bottomTrailing) {
                ScrollToBottomOverlayButton(
                    scrollState: scrollState,
                    hasMessages: !messages.isEmpty,
                    isStreaming: isStreaming
                ) {
                    scrollState.cancelPendingFollow()
                    scrollState.setAtBottom(true)
                    readingStore.setAtBottom(true, for: key)
                    scrollToLast(proxy)
                }
            }
        }
        .id(input.owner?.selection)
    }

    @ViewBuilder
    private func bottomAnchorSentinel(for key: DraftKey) -> some View {
        if #available(macOS 15.0, iOS 18.0, *) {
            Color.clear
                .frame(height: 1)
                .id("bottom-anchor")
        } else {
            Color.clear
                .frame(height: 1)
                .id("bottom-anchor")
                .onAppear {
                    guard input.isCurrent() else { return }
                    scrollState.setAtBottom(true)
                    readingStore.setAtBottom(true, for: key)
                }
                .onDisappear {
                    guard input.isCurrent() else { return }
                    scrollState.cancelPendingFollow()
                    scrollState.setAtBottom(false)
                    readingStore.setAtBottom(false, for: key)
                }
        }
    }


    /// C1：点击行内/底部来源打开可返回的成果区（原文 / 修订 / 草稿），按本条消息稳定 ID + K 号定位。
    private func openWorkspaceSource(stableMessageID: String, citeNo: Int, citation: Citation) {
        let session = currentSessionId ?? "local"
        let key = SourceKey(
            account: workspaceAccount,
            session: session,
            stableMessageID: stableMessageID,
            lane: nil,
            citeNo: citeNo
        )
        let trustedOwner: WorkspaceOwner? = {
            let scope = currentScope ?? selectedScope
            guard scope.kind != .chat, let refId = scope.refId, refId > 0 else { return nil }
            return WorkspaceOwner(kind: scope.kind == .caseGroup ? .caseGroup : .contract, id: refId)
        }()
        // 账号或会话变化必须重建命名空间：新本地稿的 session 常量是 "local"，
        // 若只比 session，默认 `.temporary` 账号的旧状态会拒绝新账号的 SourceKey。
        if workspace.session != session || workspace.account != workspaceAccount {
            workspace = WindowWorkspaceState(account: workspaceAccount, session: session)
        }
        workspaceCitation = citation
        // 同一引用重开保持上次页签；不要无条件覆盖回原文。
        _ = workspace.openCitation(key, citation: citation, trustedOwner: trustedOwner)
        workspaceBodyState = workspace.currentBody ?? .missing
    }

    /// C4：从助手回复或同轮改写工具构建候选稿，并在成果区打开「修订」或「草稿」页。
    private func openCandidateDraft(for message: CopilotMessage, in groupRows: [CopilotMessage]) {
        let session = currentSessionId ?? "local"
        if workspace.session != session || workspace.account != workspaceAccount {
            workspace = WindowWorkspaceState(account: workspaceAccount, session: session)
        }
        let rewrites: [RewriteArgs] = groupRows.compactMap { row in
            guard row.role == .tool else { return nil }
            let st = ToolView.state(of: row)
            guard (st == .ok || st == .error), DiffModel.isRewriteTool(row.toolName) else { return nil }
            return DiffModel.rewriteArgs(from: row.toolArgs)
        }
        let scope = currentScope ?? selectedScope
        let candidateSubpath = DocumentKey.trustedSubpath(rewrites.first?.subpath)
            ?? message.citations.compactMap({ DocumentKey.trustedSubpath($0.name) }).first(where: { $0.contains(".") })
        if scope.kind != .chat, let refId = scope.refId, refId > 0, let subpath = candidateSubpath {
            let docKey = DocumentKey(
                account: workspaceAccount,
                ownerKind: scope.kind == .caseGroup ? .caseGroup : .contract,
                ownerID: refId,
                subpath: subpath
            )
            workspaceCitation = message.citations.first
            _ = workspace.openDocument(docKey)
        } else {
            let firstCite = message.citations.first
            let key = SourceKey(
                account: workspaceAccount,
                session: session,
                stableMessageID: message.id,
                lane: message.agentKind,
                citeNo: max(1, firstCite?.citeNo ?? 1)
            )
            workspaceCitation = firstCite
            _ = workspace.openCitation(key)
        }
        guard let artID = workspace.currentArtifactID else { return }
        if !rewrites.isEmpty {
            var uniqueOriginals: [String] = []
            for rw in rewrites where !uniqueOriginals.contains(rw.original) {
                uniqueOriginals.append(rw.original)
            }
            let baseOriginal = uniqueOriginals.joined(separator: "\n\n")
            let proposals = rewrites.enumerated().map { idx, rw in
                RevisionProposal(
                    stableID: "\(message.id)-rev-\(idx)",
                    documentVersion: 1,
                    anchor: .snippet(rw.original),
                    original: rw.original,
                    candidate: rw.replacement,
                    reason: rw.filename ?? "工具改写建议 #\(idx + 1)"
                )
            }
            let artifact = DraftArtifact(
                artifactID: "\(session):\(message.id)",
                sourceMessageID: message.id,
                documentKey: candidateSubpath,
                original: baseOriginal,
                revisions: proposals
            )
            draftArtifacts[artID] = artifact
            _ = workspace.setRevision(rewrites.first)
            _ = workspace.editDraft(artifact.mergedPreview().candidate)
            _ = workspace.selectTab(.revision)
        } else if let retrieved = MessageActions.retrieveDraft(from: message) {
            let artifact = DraftArtifact(
                artifactID: "\(session):\(message.id)",
                sourceMessageID: message.id,
                documentKey: candidateSubpath,
                original: retrieved.markdown,
                revisions: []
            )
            draftArtifacts[artID] = artifact
            _ = workspace.editDraft(retrieved.markdown)
            _ = workspace.selectTab(.draft)
        }
        workspaceBodyState = workspace.currentBody ?? .missing
    }

    /// C4：点击工具改写行「审阅修订」直接打开成果区修订对比。
    private func openRewriteInWorkspace(stepID: String, rewrite: RewriteArgs) {
        let session = currentSessionId ?? "local"
        if workspace.session != session || workspace.account != workspaceAccount {
            workspace = WindowWorkspaceState(account: workspaceAccount, session: session)
        }
        let scope = currentScope ?? selectedScope
        let subpath = DocumentKey.trustedSubpath(rewrite.subpath)
            ?? DocumentKey.trustedSubpath(rewrite.filename)
        if scope.kind != .chat, let refId = scope.refId, refId > 0, let subpath {
            let docKey = DocumentKey(
                account: workspaceAccount,
                ownerKind: scope.kind == .caseGroup ? .caseGroup : .contract,
                ownerID: refId,
                subpath: subpath
            )
            workspaceCitation = nil
            _ = workspace.openDocument(docKey)
        } else {
            let key = SourceKey(
                account: workspaceAccount,
                session: session,
                stableMessageID: stepID,
                lane: nil,
                citeNo: 1
            )
            workspaceCitation = nil
            _ = workspace.openCitation(key)
        }
        guard let artID = workspace.currentArtifactID else { return }
        let proposal = RevisionProposal(
            stableID: "\(stepID)-rev-0",
            documentVersion: 1,
            anchor: .snippet(rewrite.original),
            original: rewrite.original,
            candidate: rewrite.replacement,
            reason: rewrite.filename ?? "工具改写建议"
        )
        let artifact = DraftArtifact(
            artifactID: "\(session):\(stepID)",
            sourceMessageID: stepID,
            documentKey: subpath,
            original: rewrite.original,
            revisions: [proposal]
        )
        draftArtifacts[artID] = artifact
        _ = workspace.setRevision(rewrite)
        _ = workspace.editDraft(artifact.mergedPreview().candidate)
        _ = workspace.selectTab(.revision)
        workspaceBodyState = workspace.currentBody ?? .missing
    }

    /// D3：从单条助手回复预填案件笔记（去除隐藏协议块，绝不截断超长文本，也不自动保存）。
    private func openMemoryNote(from message: CopilotMessage) {
        let content = MessageActions.retrieveDraft(from: message)?.plainText ?? ""
        memoryDraft = MemoryNoteDraft(
            content: content,
            target: memoryTargets.first(where: \.isValid),
            sessionID: currentSessionId,
            kind: .inference,
            classification: .teamCaseNote
        )
        memoryRetainReason = nil
        showMemoryNote = true
    }

    /// 快捷键 ⌥⌘I 切换成果区显示/隐藏：已打开时收起并记住上次选中，关闭时恢复上次选中或定位最近一条带引用的回复。
    private func toggleWorkspaceInspector() {
        if workspace.isOpen {
            lastClosedSelection = workspace.selection
            workspace.close()
            return
        }
        if let prev = lastClosedSelection {
            switch prev.target {
            case .citation(let key):
                if workspace.openCitation(key) {
                    _ = workspace.selectTab(prev.tab)
                    workspaceBodyState = workspace.currentBody ?? .missing
                    return
                }
            case .document(let key):
                if workspace.openDocument(key) {
                    _ = workspace.selectTab(prev.tab)
                    workspaceBodyState = workspace.currentBody ?? .missing
                    return
                }
            }
        }
        if let msg = messages.last(where: { $0.role == .assistant && !$0.citations.isEmpty }),
           let cite = msg.citations.first {
            openWorkspaceSource(stableMessageID: msg.id, citeNo: cite.citeNo, citation: cite)
        }
    }

    @ViewBuilder
    private func messageGroup(_ group: MessageGroup, latestAssistantID: String?) -> some View {
        let rendered = renderRows(group.rows)
        let openDraft: (CopilotMessage) -> Void = { msg in openCandidateDraft(for: msg, in: group.rows) }
        let saveNote: (CopilotMessage) -> Void = { msg in openMemoryNote(from: msg) }
        let openRewrite: (String, RewriteArgs) -> Void = { id, rw in openRewriteInWorkspace(stepID: id, rewrite: rw) }
        if group.rows.count == 1, rendered.count == 1, case .message(let message) = rendered[0] {
            MessageRow(message: message, userName: userName, onRate: onRate,
                       onRegenerate: onRegenerate, onCancelTool: onCancelTool,
                       onInsertToDraft: onInsertToDraft, onEditAndResend: onEditAndResend,
                       onCopyToNewSession: onCopyToNewSession, evidenceScope: currentScope ?? selectedScope,
                       onQuoteEvidence: onQuoteEvidence, onInsertExcerpt: onInsertExcerpt,
                       onOpenSource: onOpenSource ?? { id, no, citation in openWorkspaceSource(stableMessageID: id, citeNo: no, citation: citation) },
                       onOpenCandidateDraft: openDraft,
                       onSaveAsMemoryNote: saveNote,
                       onOpenRewrite: openRewrite,
                       isLatestAssistant: message.id == latestAssistantID)
        } else if rendered.allSatisfy({ if case .message = $0 { return true }; return false }) && group.rows.count > 1 {
            MultiAnswerView(messages: group.rows, userName: userName, onRate: onRate,
                            onRegenerate: onRegenerate, onCancelTool: onCancelTool,
                            onInsertToDraft: onInsertToDraft, onEditAndResend: onEditAndResend,
                            onCopyToNewSession: onCopyToNewSession, evidenceScope: currentScope ?? selectedScope,
                            onQuoteEvidence: onQuoteEvidence, onInsertExcerpt: onInsertExcerpt,
                            onOpenSource: onOpenSource ?? { id, no, citation in openWorkspaceSource(stableMessageID: id, citeNo: no, citation: citation) },
                            onOpenCandidateDraft: openDraft,
                            onSaveAsMemoryNote: saveNote,
                            onOpenRewrite: openRewrite)
        } else {
            VStack(alignment: .leading, spacing: FachuanSpacing.md) {
                ForEach(rendered) { item in
                    switch item {
                    case .message(let message):
                        MessageRow(message: message, userName: userName, onRate: onRate,
                                   onRegenerate: onRegenerate, onCancelTool: onCancelTool,
                                   onInsertToDraft: onInsertToDraft, onEditAndResend: onEditAndResend,
                                   onCopyToNewSession: onCopyToNewSession, evidenceScope: currentScope ?? selectedScope,
                                   onQuoteEvidence: onQuoteEvidence, onInsertExcerpt: onInsertExcerpt,
                                   onOpenSource: onOpenSource ?? { id, no, citation in openWorkspaceSource(stableMessageID: id, citeNo: no, citation: citation) },
                                   onOpenCandidateDraft: openDraft,
                                   onSaveAsMemoryNote: saveNote,
                                   onOpenRewrite: openRewrite,
                                   isLatestAssistant: message.id == latestAssistantID)
                    case .toolGroup(_, let summary):
                        ToolActivityGroupView(summary: summary, onCancelTool: onCancelTool, onOpenRewrite: openRewrite)
                    }
                }
            }
        }
    }

    /// 显式上翻才加载：不做无限滚动（长会话里自动加载会让人丢掉正在读的位置）。
    private var loadOlderRow: some View {
        Button {
            onLoadOlder?()
        } label: {
            HStack(spacing: FachuanSpacing.xs) {
                if isLoadingOlder {
                    ProgressView().controlSize(.mini)
                }
                Text(isLoadingOlder ? "加载中…" : "加载更早的消息")
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            .padding(.horizontal, FachuanSpacing.md)
            .padding(.vertical, 5)
            .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.card)
                    .stroke(FachuanColor.border, lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
        .disabled(isLoadingOlder)
        .accessibilityLabel("加载更早的消息")
        .padding(.top, FachuanSpacing.md)
    }

    private var emptyState: some View {
        emptyStateView(showsCenteredComposer: false) { EmptyView() }
    }

    private func emptyStateView<ComposerSlot: View>(
        showsCenteredComposer: Bool,
        @ViewBuilder composerSlot: @escaping () -> ComposerSlot
    ) -> some View {
        let scopePending: Int = {
            guard let scope = currentScope, scope.kind != .chat else { return 0 }
            return sessions.filter { s in
                pendingSessionIds.contains(s.sessionId)
                    && ((scope.kind == .caseGroup && s.caseId == scope.refId)
                        || (scope.kind == .contract && s.contractId == scope.refId))
            }.count
        }()
        let scopeRunning: Int = {
            guard let scope = currentScope, scope.kind != .chat else { return 0 }
            return sessions.filter { s in
                runningSessionIds.contains(s.sessionId)
                    && ((scope.kind == .caseGroup && s.caseId == scope.refId)
                        || (scope.kind == .contract && s.contractId == scope.refId))
            }.count
        }()
        let scopeIntake: Int = {
            guard let scope = currentScope, scope.kind == .contract else { return 0 }
            return wechatIntakeRecords.filter { $0.contractId == scope.refId }.count
        }()
        let openWebAction: (() -> Void)? = scopeWebPath.flatMap { path in
            onOpenInWeb.map { handler in { handler(path) } }
        }
        return ChatEmptyStateView(
            userName: userName,
            currentScope: currentScope,
            scopeContextText: scopeContextText,
            quickPrompts: Self.homeQuickPrompts(for: currentScope),
            quickPromptAction: input.quickPromptAction,
            quickPromptHint: input.quickPromptHint,
            promptsDisabled: !input.scopeConfirmed || input.creating || input.submitting || input.status?.blocksSend == true,
            maxReadingWidth: layoutPolicy.maxReadingWidth,
            showsCenteredComposer: showsCenteredComposer,
            isBackgroundMode: input.draft.sendMode == .background,
            enabledSkillsCount: skills.filter { $0.enabled && $0.effective }.count,
            scopePendingCount: scopePending,
            scopeRunningCount: scopeRunning,
            scopeIntakeCount: scopeIntake,
            onOpenInWeb: openWebAction,
            onOpenCaseContext: onOpenCaseContext,
            onQuickPrompt: { item in
                input.quickPrompt(item.prompt)
                // 「插入」语义下光标直接进输入框；「发送」语义下发送后焦点归位。
                requestComposerFocus()
            },
            composerSlot: composerSlot
        )
    }

    private func scrollToLast(_ proxy: ScrollViewProxy, animated: Bool = true) {
        guard !messages.isEmpty else { return }
        // 流式期间（animated == false）与 Reduce Motion 下都直接跳转，不创建动画事务。
        FachuanMotion.run(reduceMotion: !animated || reduceMotion, animation: .easeOut(duration: 0.15)) {
            proxy.scrollTo("bottom-anchor", anchor: .bottom)
        }
    }

    /// B5：每组里连续工具消息折叠成一个摘要行；其余 assistant/user 仍按原样渲染。
    private func renderRows(_ rows: [CopilotMessage]) -> [MessageRenderItem] {
        var items: [MessageRenderItem] = []
        var toolBuffer: [CopilotMessage] = []
        func flushTools() {
            guard !toolBuffer.isEmpty else { return }
            if let summary = ToolActivitySummary.summarize(toolBuffer) {
                items.append(.toolGroup(id: "tools-\(toolBuffer[0].id)", summary: summary))
            } else {
                for message in toolBuffer { items.append(.message(message)) }
            }
            toolBuffer = []
        }
        for message in rows {
            if message.role == .tool {
                toolBuffer.append(message)
            } else {
                flushTools()
                items.append(.message(message))
            }
        }
        flushTools()
        return items
    }

    private enum MessageRenderItem: Identifiable {
        case message(CopilotMessage)
        case toolGroup(id: String, summary: ToolActivitySummary)

        var id: String {
            switch self {
            case .message(let message): return message.id
            case .toolGroup(let id, _): return id
            }
        }
    }

    private var pendingSensitiveCopyBinding: Binding<Bool> {
        Binding(
            get: { pendingSensitiveCopy != nil },
            set: { presented in if !presented { pendingSensitiveCopy = nil } }
        )
    }

    /// 「复制整段答复」：与导出同源（`SessionExporter` 的可见性/脱敏/范围说明），不另写格式。
    /// 含思考或工具调用记录时先弹确认，避免无意把内部推理粘贴到外部文档。
    private func copySession(markdown: Bool, includeThinking: Bool = false, includeTools: Bool = false) {
        let options = SessionExportOptions(includeThinking: includeThinking, includeTools: includeTools)
        let payload = SessionExporter.clipboardPayload(messages, markdown: markdown, options: options)
        guard payload.preflight.loadedCount > 0 else {
            exportNotice = "当前没有可复制的答复。"
            return
        }
        if payload.requiresSensitiveConfirmation {
            pendingSensitiveCopy = payload
            return
        }
        finishCopy(payload)
    }

    private func finishCopy(_ payload: SessionExporter.SessionClipboardPayload) {
        fachuanCopy(payload.text)
        let scope = payload.preflight.completeness == .complete ? "完整" : "部分记录（partial）"
        let sensitive = payload.preflight.includesSensitiveData ? "，含思考与工具" : ""
        exportNotice = "已复制整段答复：\(payload.preflight.loadedCount) 条消息，\(scope)\(sensitive)；已附范围与脱敏说明"
    }

    private func exportSession(
        format: SessionExportFormat,
        includeThinking: Bool = false,
        includeTools: Bool = false,
        jsonMode: SessionJSONExportMode = .full
    ) {
        let options = SessionExportOptions(includeThinking: includeThinking, includeTools: includeTools)
        let preflight = SessionExporter.preflight(messages, options: options)
        exportNotice = [preflight.rangeNotice, preflight.sensitivityNotice].compactMap { $0 }.joined(separator: " ")
        let text: String
        switch format {
        case .markdown: text = SessionExporter.toMarkdown(messages, options: options)
        case .plainText: text = SessionExporter.toPlainText(messages, options: options)
        case .json: text = SessionExporter.toJSON(messages, mode: jsonMode, options: options)
        }
        #if os(macOS)
        let panel = NSSavePanel()
        panel.nameFieldStringValue = SessionExporter.filename(messages, format: format)
        panel.isExtensionHidden = false
        panel.canCreateDirectories = true
        if panel.runModal() == .OK, let url = panel.url {
            do {
                try text.write(to: url, atomically: true, encoding: .utf8)
                exportNotice = "已导出\(preflight.completeness == .complete ? "完整" : "部分")记录：\(url.lastPathComponent)"
            } catch {
                exportNotice = "导出失败：\(error.localizedDescription)"
            }
        }
        #else
        // iOS：写到临时目录并调起系统分享；分享结束后删除本应用生成的临时文件。
        let url = SessionExportTemporaryFiles.temporaryURL(filename: SessionExporter.filename(messages, format: format))
        if (try? text.write(to: url, atomically: true, encoding: .utf8)) != nil {
            let activity = UIActivityViewController(activityItems: [url], applicationActivities: nil)
            activity.completionWithItemsHandler = { (_: UIActivity.ActivityType?, _: Bool, _: [Any]?, _: Error?) in
                _ = SessionExportTemporaryFiles.removeTemporaryFile(at: url)
            }
            if let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first,
               let root = scene.windows.first?.rootViewController {
                root.present(activity, animated: true)
            }
        }
        #endif
    }

    private func approvalOwnershipNote(_ approval: PendingApproval) -> String? {
        guard let entry = approvalEntries[approval.approvalId] else {
            return approval.sessionId == nil || approval.sessionId?.isEmpty == true ? "审批未关联会话，归属不明，暂不能处理。" : nil
        }
        if entry.ownership == .unassigned { return "审批未关联会话，归属不明，暂不能处理。" }
        if entry.ownership == .unverifiedSession { return "审批所属会话尚未确认，暂不能处理。" }
        if entry.stale { return "审批可能已超时或等待进程失效，请先重新同步确认。" }
        return nil
    }

    private func questionOwnershipNote(_ question: PendingQuestion) -> String? {
        guard let entry = questionEntries[question.questionId] else {
            return question.sessionId.isEmpty ? "提问未关联会话，归属不明，暂不能回答。" : nil
        }
        if entry.ownership == .unassigned { return "提问未关联会话，归属不明，暂不能回答。" }
        if entry.ownership == .unverifiedSession { return "提问所属会话尚未确认，暂不能回答。" }
        return nil
    }

    private func questionScopeText(_ question: PendingQuestion) -> String? {
        if let scope = currentScope, !question.sessionId.isEmpty, question.sessionId == currentSessionId {
            let name = scope.title.isEmpty ? (scope.kind == .caseGroup ? "案件 #\(scope.refId ?? 0)" : "项目 #\(scope.refId ?? 0)") : scope.title
            return scope.kind == .caseGroup ? "本案 · \(name)" : "本委托 · \(name)"
        }
        return nil
    }

    /// 旧面板的关闭事件不能关闭下一份草稿的面板，迟到的错误也不能在新上下文显示。
    private var presentingImporter: Binding<Bool> {
        guard let owner = input.owner else { return .constant(false) }
        return Binding(get: { importerOwner == owner }, set: { presented in
            if !presented, importerOwner == owner { importerOwner = nil }
        })
    }

    private func handleImport(_ result: Result<[URL], Error>) {
        guard input.isCurrent() else { return }
        switch result {
        case .success(let urls): addAttachments(from: urls)
        case .failure: attachmentNotice = "无法读取所选文件，请重新选择。"
        }
    }

    #if os(macOS)
    private func handleDrop(_ providers: [NSItemProvider]) -> Bool {
        let files = providers.filter { $0.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) }
        guard input.scopeConfirmed, !files.isEmpty else { return false }
        // 捕获当前输入的回调；顺序读取，不让多个 provider 并发修改同一个数组。
        Task { @MainActor in
            var urls: [URL] = []
            for provider in files {
                let url: URL? = await withCheckedContinuation { continuation in
                    Self.loadDroppedFileURL(from: provider) { resolved in
                        continuation.resume(returning: resolved)
                    }
                }
                guard input.isCurrent(), !Task.isCancelled else { return }
                if let url, url.isFileURL { urls.append(url) }
            }
            addAttachments(from: urls, unreadable: files.count - urls.count)
        }
        return true
    }

    /// Swift 6：`NSItemProvider.loadObject` 在 XPC 后台队列回调，同步 `nonisolated static` 包装避免继承 `@MainActor` 崩溃。
    nonisolated private static func loadDroppedFileURL(
        from provider: NSItemProvider,
        completion: @escaping @Sendable (URL?) -> Void
    ) {
        provider.loadObject(ofClass: NSURL.self) { item, _ in
            completion(item as? URL)
        }
    }
    #endif

    private func addAttachments(from urls: [URL], unreadable: Int = 0) {
        var loaded: [OutgoingAttachment] = []
        var rejected: [String] = unreadable > 0 ? ["有 \(unreadable) 个文件无法读取，请重新选择。"] : []
        for url in urls {
            guard url.isFileURL else { rejected.append("仅支持本地文件"); continue }
            let scoped = url.startAccessingSecurityScopedResource()
            defer { if scoped { url.stopAccessingSecurityScopedResource() } }
            let filename = url.lastPathComponent
            let ext = url.pathExtension.lowercased()
            guard Self.allowedExtensions.contains(ext) else {
                rejected.append("\(filename)：不支持的格式")
                continue
            }
            if let size = (try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize),
               size > Self.maxAttachmentBytes {
                rejected.append("\(filename)：超过 \(Self.maxAttachmentLimitText)")
                continue
            }
            guard let data = try? Data(contentsOf: url), data.count <= Self.maxAttachmentBytes else {
                rejected.append("\(filename)：无法读取或超过 \(Self.maxAttachmentLimitText)")
                continue
            }
            loaded.append(OutgoingAttachment(filename: filename, mime: Self.mime(forExtension: ext), data: data))
        }
        appendAttachments(loaded, rejected: rejected)
    }

    /// 剪贴板图片：同样过格式/体量预检，再追加到待发附件
    private func addPastedAttachment(_ attachment: OutgoingAttachment) {
        guard input.isCurrent() else { return }
        let ext = (attachment.filename as NSString).pathExtension.lowercased()
        guard Self.allowedExtensions.contains(ext) else {
            attachmentNotice = "\(attachment.filename)：不支持的格式"
            return
        }
        guard attachment.data.count <= Self.maxAttachmentBytes else {
            attachmentNotice = "\(attachment.filename)：超过 \(Self.maxAttachmentLimitText)"
            return
        }
        appendAttachments([attachment], rejected: [])
    }

    /// 被拒的附件必须说出原因：静默 `continue` 会让律师以为自己选上了。
    private func appendAttachments(_ loaded: [OutgoingAttachment], rejected: [String]) {
        if !loaded.isEmpty { input.addAttachments(loaded) }
        attachmentNotice = rejected.isEmpty ? nil : rejected.joined(separator: "；")
    }

    private static let allowedExtensions = DraftAttachment.allowedExtensions
    private static let maxAttachmentBytes = DraftAttachment.maxBytes
    private static let maxAttachmentLimitText = "20MB"
    private static func mime(forExtension ext: String) -> String {
        switch ext {
        case "pdf": return "application/pdf"
        case "docx": return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        case "doc": return "application/msword"
        case "png": return "image/png"
        case "jpg", "jpeg": return "image/jpeg"
        case "tif", "tiff": return "image/tiff"
        case "txt": return "text/plain"
        default: return "application/octet-stream"
        }
    }

    /// 可关闭的审批详情弹窗绑定：点「详情」或高风险审批点「同意」打开；队列中该审批消失时自动收起。
    private var approvalDetailBinding: Binding<PendingApproval?> {
        Binding(
            get: {
                guard let id = detailApprovalID else { return nil }
                return approvals.first { $0.approvalId == id }
            },
            set: { next in
                if next == nil { detailApprovalID = nil }
            }
        )
    }

    private var pendingQuestionBinding: Binding<PendingQuestion?> {
        Binding(get: { questions.first }, set: { _ in })
    }
}

/// 空态快捷卡：已有草稿时只预填（`prompt` 是给模型的完整问法，`label` 是卡面文字）。
public struct QuickPromptCard: Identifiable, Equatable, Sendable {
    public let id: String
    public let icon: String
    public let label: String
    public let prompt: String

    public init(id: String, icon: String, label: String, prompt: String) {
        self.id = id
        self.icon = icon
        self.label = label
        self.prompt = prompt
    }
}

extension BotChatView {
    /// 通用空态两张卡：只给律师日常真实会问的短场景，不展示任何虚构统计。
    public static let generalQuickPrompts: [QuickPromptCard] = [
        QuickPromptCard(id: "followups", icon: "tray", label: "今日待跟进",
                        prompt: "我今天有哪些需要跟进的事项？"),
        QuickPromptCard(id: "deadlines", icon: "calendar", label: "到期期限",
                        prompt: "近两周有哪些到期的期限？按紧急程度排一下。"),
    ]

    /// 本案/本委托内三张卡：优先围绕已绑定材料提问。
    public static let scopeQuickPrompts: [QuickPromptCard] = [
        QuickPromptCard(id: "evidence-gaps", icon: "list.bullet", label: "核对证据缺口",
                        prompt: "结合本案已绑定材料核对证据链缺口，列出还需要补充的证据与材料。"),
        QuickPromptCard(id: "timeline", icon: "clock", label: "整理时间线",
                        prompt: "根据本案材料整理关键事件时间线，并标注对应证据。"),
        QuickPromptCard(id: "draft-terms", icon: "doc.text", label: "起草条款",
                        prompt: "结合本案材料，起草一段可直接使用的条款或文书段落，并标明依据。"),
    ]

    /// 有业务范围用本委托/本案那套，否则用通用那套。
    public static func quickPrompts(for scope: SessionScope?) -> [QuickPromptCard] {
        scope == nil ? generalQuickPrompts : scopeQuickPrompts
    }

    /// BOT 首页迎宾快捷胶囊：在既有两条高频待办基础上补全「合同审查 / 起草合同」形成四枚平衡排布，
    /// 同时保持 `generalQuickPrompts` 静态集合不变以兼容既有单测契约。
    private static let extraHomeQuickPrompts: [QuickPromptCard] = [
        QuickPromptCard(id: "contract-review", icon: "doc.text.magnifyingglass", label: "合同审查",
                        prompt: "我准备发你一份合同，请帮我从违约责任、付款条件与争议解决角度做风险审查。"),
        QuickPromptCard(id: "contract-draft", icon: "square.and.pencil", label: "起草合同",
                        prompt: "帮我起草一份结构清晰、可直接使用的合同初稿，先向我确认核心交易要素。"),
    ]

    static func homeQuickPrompts(for scope: SessionScope?) -> [QuickPromptCard] {
        guard scope == nil || scope?.kind == .chat else { return scopeQuickPrompts }
        return generalQuickPrompts + extraHomeQuickPrompts
    }
}

extension BotChatView {
    private struct MessageGroup: Identifiable {
        let id: String
        var rows: [CopilotMessage]
    }

    /// user 单独成组，连续的 assistant / 工具共用一组。用首条消息 ID 定位，前插历史不会改号。
    private static func messageGroups(_ messages: [CopilotMessage]) -> [MessageGroup] {
        var groups: [MessageGroup] = []
        for message in messages {
            if message.role != .user, let previous = groups.last?.rows.first, previous.role != .user {
                groups[groups.count - 1].rows.append(message)
            } else {
                groups.append(MessageGroup(id: message.id, rows: [message]))
            }
        }
        return groups
    }
}

private func previewBackends() -> [BackendOption] {
    let json = #"[{"kind":"pi","label":"法穿 Agent","description":"默认后端","available":true,"reason":""}]"#
    return (try? JSONDecoder().decode([BackendOption].self, from: Data(json.utf8))) ?? []
}

#Preview("Bot chat") {
    BotChatView(
        messages: [CopilotMessage(role: .user, content: "帮我看看这份合同的违约责任条款")],
        sessions: [AgentSession(sessionId: "s-1", title: "采购合同违约责任审查", updatedAt: "2026-12-19T10:30:00+08:00")],
        currentSessionId: "s-1", isStreaming: false, approvals: [], questions: [],
        backends: previewBackends(), selectedBackend: "pi", userName: "律师",
        input: BotComposerInput(owner: nil, isCurrent: { true }, draft: ComposerDraft(), text: .constant(""), background: .constant(false),
                                scopeConfirmed: true, memoryOnly: false, submitting: false, creating: false,
                                localDrafts: [], recoverable: [], submit: { _ in }, preview: { nil }, confirm: { _ in },
                                recover: { _ in }, selectLocal: { _ in }, quickPrompt: { _ in }, addAttachments: { _ in },
                                removeAttachment: { _ in }, pickMention: { _ in true }, removeMention: { _ in }, removeQuote: {}),
        onSelectSession: { _ in }, onNewSession: { _ in }, onDeleteSession: { _ in },
        onStop: {}, onApprove: { _, _, _ in },
        onAnswer: { _, _, _ in }, onRate: { _, _ in }
    )
}


/// 会话内查找（⌘F）：只查当前已加载消息并明确标注范围，不冒充服务端全文搜索。
public struct SessionFindSheet: View {
    public let messages: [CopilotMessage]
    @Binding public var query: String
    @Binding public var index: Int
    public let onJumpToMessage: ((String) -> Void)?
    @Environment(\.dismiss) private var dismiss
    @FocusState private var queryFocused: Bool

    public init(
        messages: [CopilotMessage],
        query: Binding<String>,
        index: Binding<Int>,
        onJumpToMessage: ((String) -> Void)? = nil
    ) {
        self.messages = messages
        self._query = query
        self._index = index
        self.onJumpToMessage = onJumpToMessage
    }

    private var hits: [(id: String, snippet: String)] {
        let keyword = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !keyword.isEmpty else { return [] }
        var out: [(id: String, snippet: String)] = []
        for message in messages {
            let body = message.content
            guard let range = body.range(of: keyword, options: [.caseInsensitive]) else { continue }
            let start = body.index(range.lowerBound, offsetBy: -24, limitedBy: body.startIndex) ?? body.startIndex
            let end = body.index(range.upperBound, offsetBy: 36, limitedBy: body.endIndex) ?? body.endIndex
            out.append((message.id, String(body[start..<end]).replacingOccurrences(of: "\n", with: " ")))
        }
        return out
    }

    public var body: some View {
        let list = hits
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            HStack(spacing: FachuanSpacing.sm) {
                Image(systemName: "magnifyingglass")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                TextField("在当前会话已加载消息中查找", text: $query)
                    .textFieldStyle(.plain)
                    .font(FachuanType.body)
                    .focused($queryFocused)
                Text("已加载 \(messages.count) 条 · 仅当前会话")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .fixedSize()
            }
            if list.isEmpty {
                Text(query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "输入关键词开始查找" : "当前已加载内容中没有找到匹配")
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
            } else {
                HStack(spacing: FachuanSpacing.sm) {
                    Text("找到 \(list.count) 处")
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                    Button("上一个") {
                        index = max(0, index - 1)
                        if list.indices.contains(index) { onJumpToMessage?(list[index].id) }
                    }.disabled(index <= 0)
                    Button("下一个") {
                        index = min(list.count - 1, index + 1)
                        if list.indices.contains(index) { onJumpToMessage?(list[index].id) }
                    }.disabled(index >= list.count - 1)
                }
                ScrollView {
                    VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                        ForEach(Array(list.enumerated()), id: \.offset) { offset, hit in
                            Button {
                                index = offset
                                onJumpToMessage?(hit.id)
                                dismiss()
                            } label: {
                                Text((offset == index ? "▸ " : "  ") + hit.snippet)
                                    .font(FachuanType.meta)
                                    .foregroundStyle(offset == index ? FachuanColor.foreground : FachuanColor.mutedForeground)
                                    .lineLimit(2)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .padding(.horizontal, FachuanSpacing.sm)
                                    .padding(.vertical, 4)
                                    .background(offset == index ? FachuanColor.muted : Color.clear,
                                                in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
                                    .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
            }
            HStack { Spacer(); Button("关闭") { dismiss() } }
        }
        .padding(FachuanSpacing.md)
        #if os(macOS)
        .frame(minWidth: 420, minHeight: 220)
        #else
        .presentationDetents([.medium])
        #endif
        .onChange(of: query) { _, _ in index = 0 }
        .onAppear {
            // sheet 首帧可能尚未挂好第一响应者，延后一个 runloop 再置焦点。
            Task { @MainActor in queryFocused = true }
        }
        #if os(macOS)
        .onExitCommand { dismiss() }
        #endif
    }
}

// MARK: - 滚动状态与侧栏隔离组件

/// 阅读位置（`topID` / `atBottom`）按会话保存在非观察引用盒中：
/// 滚动时更新锚点不触发 `BotChatView` 整树重绘。
@MainActor
private final class ReadingAnchorStore {
    struct Anchor {
        var topID: String?
        var atBottom = true
    }

    private var storage: [DraftKey: Anchor] = [:]

    func anchor(for key: DraftKey) -> Anchor {
        storage[key] ?? Anchor()
    }

    func setTopID(_ topID: String, for key: DraftKey) {
        var next = storage[key] ?? Anchor()
        guard next.topID != topID else { return }
        next.topID = topID
        storage[key] = next
    }

    func setAtBottom(_ atBottom: Bool, for key: DraftKey) {
        var next = storage[key] ?? Anchor()
        guard next.atBottom != atBottom else { return }
        next.atBottom = atBottom
        storage[key] = next
    }

    func prune(keepingSessionIDs visible: Set<String>) {
        storage = storage.filter { visible.contains($0.key.sessionID ?? "") }
    }
}

/// 滚动几何快照（纯值类型，供 `ChatScrollFollowPolicy` 判底与流式跟底使用）。
struct ChatScrollGeometryMetrics: Equatable, Sendable {
    let contentHeight: CGFloat
    let visibleMinY: CGFloat
    let visibleMaxY: CGFloat
    let visibleHeight: CGFloat

    var distanceFromBottom: CGFloat {
        max(0, contentHeight - visibleMaxY)
    }

    var isContentShort: Bool {
        contentHeight <= visibleHeight + 4
    }

    var isNearBottom: Bool {
        isContentShort || distanceFromBottom <= ChatScrollFollowPolicy.bottomThreshold
    }
}

/// 聊天滚动自动跟底决策（纯函数）：
/// - 杜绝动态切换 `.defaultScrollAnchor(.bottom / nil)` 与 `NSScrollView` 惯性打架；
/// - 用户一旦上翻（触控板 / 滚轮 / 拖动滚动条），立刻解除跟底并取消待发跟底任务；
/// - 仅在已贴底且非用户交互期间，内容向下增长才触发节流跟底。
enum ChatScrollFollowPolicy {
    static let bottomThreshold: CGFloat = 40

    struct Decision: Equatable, Sendable {
        let isAtBottom: Bool
        let shouldFollowBottom: Bool
        let shouldCancelFollow: Bool
    }

    static func evaluate(
        previous: ChatScrollGeometryMetrics?,
        current: ChatScrollGeometryMetrics,
        wasAtBottom: Bool,
        isUserInteracting: Bool
    ) -> Decision {
        if current.isNearBottom {
            let contentGrew = previous.map { current.contentHeight > $0.contentHeight + 1 } ?? false
            let needsFollow = contentGrew && !current.isContentShort && !isUserInteracting && current.distanceFromBottom > 2
            return Decision(isAtBottom: true, shouldFollowBottom: needsFollow, shouldCancelFollow: false)
        }

        let contentShrank = previous.map { current.contentHeight < $0.contentHeight - 2 } ?? false
        let scrolledUp = previous.map { current.visibleMinY < $0.visibleMinY - 2 } ?? false
        if isUserInteracting || (scrolledUp && !contentShrank) {
            return Decision(isAtBottom: false, shouldFollowBottom: false, shouldCancelFollow: true)
        }

        let contentGrew = previous.map { current.contentHeight > $0.contentHeight + 1 } ?? false
        if wasAtBottom {
            return Decision(isAtBottom: true, shouldFollowBottom: contentGrew, shouldCancelFollow: false)
        }
        return Decision(isAtBottom: false, shouldFollowBottom: false, shouldCancelFollow: false)
    }
}

/// 仅由底部「回到底部 / 有新内容」悬浮钮订阅的贴底态；
/// 贴底切换与流式跟底节流都在此收敛，不触发消息行或侧栏重绘。
@MainActor
@Observable
private final class ChatScrollBottomState {
    private(set) var isAtBottom = true
    @ObservationIgnored private(set) var isUserInteracting = false
    @ObservationIgnored private var pendingFollowTask: Task<Void, Never>?
    @ObservationIgnored private var lastFollowTime: ContinuousClock.Instant?

    private static let followThrottle: Duration = .milliseconds(100)

    func resetForSession(atBottom: Bool) {
        cancelPendingFollow()
        isUserInteracting = false
        lastFollowTime = nil
        if isAtBottom != atBottom {
            isAtBottom = atBottom
        }
    }

    func setAtBottom(_ value: Bool) {
        if isAtBottom != value {
            isAtBottom = value
        }
    }

    func setUserInteracting(_ interacting: Bool) {
        isUserInteracting = interacting
        if interacting {
            cancelPendingFollow()
        }
    }

    func cancelPendingFollow() {
        pendingFollowTask?.cancel()
        pendingFollowTask = nil
    }

    func scheduleFollowBottom(_ action: @escaping @MainActor () -> Void) {
        guard isAtBottom, !isUserInteracting else { return }
        let now = ContinuousClock.now
        if let last = lastFollowTime, now - last < Self.followThrottle {
            guard pendingFollowTask == nil else { return }
            let remaining = Self.followThrottle - (now - last)
            pendingFollowTask = Task { @MainActor [weak self] in
                try? await Task.sleep(for: remaining)
                guard let self, !Task.isCancelled else { return }
                self.pendingFollowTask = nil
                guard self.isAtBottom, !self.isUserInteracting else { return }
                self.lastFollowTime = ContinuousClock.now
                action()
            }
            return
        }
        lastFollowTime = now
        action()
    }
}

/// 仅订阅 `scrollState.isAtBottom` 的轻量悬浮按钮。
private struct ScrollToBottomOverlayButton: View {
    let scrollState: ChatScrollBottomState
    let hasMessages: Bool
    let isStreaming: Bool
    let onTap: () -> Void

    var body: some View {
        if !scrollState.isAtBottom && hasMessages {
            Button(action: onTap) {
                HStack(spacing: 4) {
                    Image(systemName: "arrow.down")
                        .font(.system(size: 12, weight: .semibold))
                        .accessibilityHidden(true)
                    if isStreaming {
                        Text("有新内容")
                            .font(FachuanType.meta)
                    }
                }
                .foregroundStyle(FachuanColor.foreground)
                .padding(.horizontal, 10)
                .frame(minWidth: 30, minHeight: 30)
                .background(FachuanColor.card, in: Capsule())
                .overlay(Capsule().stroke(FachuanColor.border, lineWidth: 1))
                .shadow(color: Color.black.opacity(0.08), radius: 4, x: 0, y: 2)
            }
            .buttonStyle(.plain)
            .padding(.trailing, FachuanSpacing.lg)
            .padding(.bottom, 12)
            .accessibilityLabel("回到底部")
        }
    }
}

/// macOS 15+ / iOS 18+ 使用 `onScrollGeometryChange` + `onScrollPhaseChange` 精确识别用户上翻与流式增长；
/// macOS 14 / iOS 17 回退到尾部字数变化时的节流跟底，同样不动态切换 `defaultScrollAnchor`。
private struct ChatScrollTrackingModifier: ViewModifier {
    let key: DraftKey
    let isCurrent: () -> Bool
    let isStreaming: Bool
    let streamTailVersion: Int
    let readingStore: ReadingAnchorStore
    let scrollState: ChatScrollBottomState
    let onFollowBottom: @MainActor () -> Void

    func body(content: Content) -> some View {
        if #available(macOS 15.0, iOS 18.0, *) {
            content
                .onScrollPhaseChange { _, newPhase in
                    scrollState.setUserInteracting(newPhase == .interacting || newPhase == .decelerating)
                }
                .onScrollGeometryChange(for: ChatScrollGeometryMetrics.self) { geo in
                    ChatScrollGeometryMetrics(
                        contentHeight: (geo.contentSize.height / 4).rounded() * 4,
                        visibleMinY: (geo.visibleRect.minY / 4).rounded() * 4,
                        visibleMaxY: (geo.visibleRect.maxY / 4).rounded() * 4,
                        visibleHeight: (geo.visibleRect.height / 4).rounded() * 4
                    )
                } action: { previous, current in
                    guard isCurrent() else { return }
                    let decision = ChatScrollFollowPolicy.evaluate(
                        previous: previous,
                        current: current,
                        wasAtBottom: scrollState.isAtBottom,
                        isUserInteracting: scrollState.isUserInteracting
                    )
                    if decision.shouldCancelFollow {
                        scrollState.cancelPendingFollow()
                    }
                    scrollState.setAtBottom(decision.isAtBottom)
                    readingStore.setAtBottom(decision.isAtBottom, for: key)
                    if decision.shouldFollowBottom {
                        scrollState.scheduleFollowBottom(onFollowBottom)
                    }
                }
        } else {
            content
                .onChange(of: streamTailVersion) { _, _ in
                    guard isStreaming, isCurrent(), scrollState.isAtBottom, !scrollState.isUserInteracting else { return }
                    scrollState.scheduleFollowBottom(onFollowBottom)
                }
        }
    }
}

/// 将 `SessionListView` 隔在 `Equatable` 值边界之后：
/// 流式 33ms 更新消息文本时，会话列表、归属、待办/运行集合均未变化，直接跳过 161+ 条侧栏重建。
private struct EquatableSessionListContainer: View, Equatable {
    let sessions: [AgentSession]
    let scopeOptions: [ScopeOption]
    let currentSessionId: String?
    let userName: String?
    let selectedScope: SessionScope
    let pendingSessionIds: Set<String>
    let runningSessionIds: Set<String>
    let accountKey: String?
    let windowToken: UUID?
    let usageSummary: UsageSummary?
    let networkStatus: NetworkStatusModel?
    let skillsCount: Int
    let intakeCount: Int
    let activeSection: SessionSidebarSection
    let draftSelectionGeneration: UUID?
    let hasFolderLoader: Bool
    let hasRename: Bool
    let hasLogout: Bool
    let hasRefresh: Bool
    let hasSettings: Bool

    let onSelect: (String) -> Void
    let onNewSession: (SessionScope) -> Void
    let onDelete: (String) -> Void
    let onRename: ((String, String) -> Void)?
    let onLogout: (() -> Void)?
    let onSelectScope: (SessionScope) -> Void
    let onOpenTaskCenter: () -> Void
    let onLoadFolder: ((SessionScope, String) async -> FolderEntries)?
    let onRefresh: (() async -> Void)?
    let onOpenSettings: (() -> Void)?
    let onNetworkRecheck: (() -> Void)?
    let onNetworkDismiss: (() -> Void)?
    let onOpenSkills: () -> Void
    let onOpenCommandPaletteHost: (() -> Void)?

    nonisolated static func == (lhs: Self, rhs: Self) -> Bool {
        lhs.sessions == rhs.sessions
            && lhs.scopeOptions == rhs.scopeOptions
            && lhs.currentSessionId == rhs.currentSessionId
            && lhs.userName == rhs.userName
            && lhs.selectedScope == rhs.selectedScope
            && lhs.pendingSessionIds == rhs.pendingSessionIds
            && lhs.runningSessionIds == rhs.runningSessionIds
            && lhs.accountKey == rhs.accountKey
            && lhs.windowToken == rhs.windowToken
            && lhs.usageSummary == rhs.usageSummary
            && lhs.networkStatus == rhs.networkStatus
            && lhs.skillsCount == rhs.skillsCount
            && lhs.intakeCount == rhs.intakeCount
            && lhs.activeSection == rhs.activeSection
            && lhs.draftSelectionGeneration == rhs.draftSelectionGeneration
            && lhs.hasFolderLoader == rhs.hasFolderLoader
            && lhs.hasRename == rhs.hasRename
            && lhs.hasLogout == rhs.hasLogout
            && lhs.hasRefresh == rhs.hasRefresh
            && lhs.hasSettings == rhs.hasSettings
    }

    var body: some View {
        SessionListView(
            sessions: sessions,
            scopeOptions: scopeOptions,
            currentSessionId: currentSessionId,
            userName: userName,
            selectedScope: selectedScope,
            onSelect: onSelect,
            onNewSession: onNewSession,
            onDelete: onDelete,
            onRename: onRename,
            onLogout: onLogout,
            onSelectScope: onSelectScope,
            pendingSessionIds: pendingSessionIds,
            runningSessionIds: runningSessionIds,
            onOpenTaskCenter: onOpenTaskCenter,
            onLoadFolder: onLoadFolder,
            accountKey: accountKey,
            windowToken: windowToken,
            usageSummary: usageSummary,
            onRefresh: onRefresh,
            onOpenSettings: onOpenSettings,
            networkStatus: networkStatus,
            onNetworkRecheck: onNetworkRecheck,
            onNetworkDismiss: onNetworkDismiss,
            skillsCount: skillsCount,
            onOpenSkills: onOpenSkills,
            intakeCount: intakeCount,
            activeSection: activeSection,
            onOpenCommandPaletteHost: onOpenCommandPaletteHost
        )
    }
}
