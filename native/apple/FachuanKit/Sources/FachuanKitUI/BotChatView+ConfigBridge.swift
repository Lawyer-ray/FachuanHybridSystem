// BotChatView 配置桥接与兼容构造：
// 内部统一持有单一 `config: BotChatConfiguration`，此处保留 112 散参旧构造器与字段透传，
// 保证所有调用方与测试零破坏兼容。
import Foundation
import SwiftUI
import FachuanKit

extension BotChatView {
    // MARK: - Session slice accessors

    public var sessions: [AgentSession] { config.session.sessions }
    public var currentSessionId: String? { config.session.currentSessionId }
    public var scopeOptions: [ScopeOption] { config.session.scopeOptions }
    public var selectedScope: SessionScope { config.session.selectedScope }
    public var currentScope: SessionScope? { config.session.currentScope }
    public var userName: String? { config.session.userName }
    public var pendingSessionIds: Set<String> { config.session.pendingSessionIds }
    public var runningSessionIds: Set<String> { config.session.runningSessionIds }
    public var usageSummary: UsageSummary? { config.session.usageSummary }
    public var bots: [AgentBotSummary] { config.session.bots }
    public var onSelectSession: (String) -> Void { config.session.onSelectSession }
    public var onNewSession: (SessionScope) -> Void { config.session.onNewSession }
    public var onDeleteSession: (String) -> Void { config.session.onDeleteSession }
    public var onRenameSession: ((String, String) -> Void)? { config.session.onRenameSession }
    public var onSelectScope: ((SessionScope) -> Void)? { config.session.onSelectScope }
    public var onLogout: (() -> Void)? { config.session.onLogout }
    public var onSelectBot: ((AgentBotSummary) -> Void)? { config.session.onSelectBot }
    public var onRefreshSessions: (() async -> Void)? { config.session.onRefreshSessions }
    public var onOpenSettings: (() -> Void)? { config.session.onOpenSettings }

    // MARK: - Conversation slice accessors

    public var messages: [CopilotMessage] { config.conversation.messages }
    public var isStreaming: Bool { config.conversation.isStreaming }
    public var isLoadingHistory: Bool { config.conversation.isLoadingHistory }
    public var approvals: [PendingApproval] { config.conversation.approvals }
    public var questions: [PendingQuestion] { config.conversation.questions }
    public var backends: [BackendOption] { config.conversation.backends }
    public var selectedBackend: String? { config.conversation.selectedBackend }
    public var selectedModel: String { config.conversation.selectedModel }
    public var selectedThinkingLevel: String { config.conversation.selectedThinkingLevel }
    public var contextUsage: ContextUsage { config.conversation.contextUsage }
    public var isCompacting: Bool { config.conversation.isCompacting }
    public var queuedSteers: [String] { config.conversation.queuedSteers }
    public var isSteering: Bool { config.conversation.isSteering }
    public var canSteer: Bool { config.conversation.canSteer }
    public var skills: [SkillOut] { config.conversation.skills }
    public var hasSession: Bool { config.conversation.hasSession }
    public var background: BackgroundOut? { config.conversation.background }
    public var uiActionBanner: (action: String, state: String)? { config.conversation.uiActionBanner }
    public var uiActionPath: String? { config.conversation.uiActionPath }
    public var errorMessage: String? { config.conversation.errorMessage }
    public var lastErrorDetail: String? { config.conversation.lastErrorDetail }
    public var hasOlder: Bool { config.conversation.hasOlder }
    public var isLoadingOlder: Bool { config.conversation.isLoadingOlder }
    public var quoteReplacement: PendingQuoteReplacement? { config.conversation.quoteReplacement }
    public var selectedAgents: [AgentSpec] { config.conversation.selectedAgents }
    public var reviewSynthesis: ReviewSynthesisView? { config.conversation.reviewSynthesis }
    public var crossDeviceBanner: CrossDeviceBannerModel? { config.conversation.crossDeviceBanner }
    public var approvalEntries: [String: PendingEntry] { config.conversation.approvalEntries }
    public var questionEntries: [String: PendingEntry] { config.conversation.questionEntries }
    public var messageCacheNamespace: String? { config.conversation.messageCacheNamespace }
    public var turnOutputTokens: Int { config.conversation.turnOutputTokens }
    public var turnInputTokens: Int { config.conversation.turnInputTokens }
    public var offlineCacheBanner: String? { config.conversation.offlineCacheBanner }
    public var networkStatus: NetworkStatusModel? { config.conversation.networkStatus }
    public var onNetworkRecheck: (() -> Void)? { config.conversation.onNetworkRecheck }
    public var onNetworkDismiss: (() -> Void)? { config.conversation.onNetworkDismiss }
    public var networkPathStatus: NetworkPathStatus { config.conversation.networkPathStatus }
    public var transportFailureKind: TransportFailureKind? { config.conversation.transportFailureKind }
    public var onRevokeQueued: (() -> Void)? { config.conversation.onRevokeQueued }
    public var onRegenerate: ((Int, RegenerateMode) -> Void)? { config.conversation.onRegenerate }
    public var onCancelTool: ((String) -> Void)? { config.conversation.onCancelTool }
    public var onStop: () -> Void { config.conversation.onStop }
    public var onApprove: (String, Bool, String) -> Void { config.conversation.onApprove }
    public var onAnswer: (String, [QuestionAnswerItem], Bool) -> Void { config.conversation.onAnswer }
    public var onRate: ((Int, String) -> Void)? { config.conversation.onRate }
    public var onSelectBackend: ((String) -> Void)? { config.conversation.onSelectBackend }
    public var onSelectModel: ((String) -> Void)? { config.conversation.onSelectModel }
    public var onSelectThinkingLevel: ((String) -> Void)? { config.conversation.onSelectThinkingLevel }
    public var onCompact: (() -> Void)? { config.conversation.onCompact }
    public var onMentionQuery: ((String) async -> [MentionCandidate])? { config.conversation.onMentionQuery }
    public var onManageSkills: (() -> Void)? { config.conversation.onManageSkills }
    public var onToggleSkill: ((String, Bool) -> Void)? { config.conversation.onToggleSkill }
    public var onCreateSkill: ((SkillCreateRequest) async throws -> SkillOut)? { config.conversation.onCreateSkill }
    public var onDeleteSkill: ((String) async throws -> Void)? { config.conversation.onDeleteSkill }
    public var mcpSlice: BotMcpSlice { config.conversation.mcp }
    public var onDismissError: (() -> Void)? { config.conversation.onDismissError }
    public var onRetry: ((UUID) -> Void)? { config.conversation.onRetry }
    public var onLoadOlder: (() -> Void)? { config.conversation.onLoadOlder }
    public var onCancelTask: ((String) async -> TaskCancelOutcome)? { config.conversation.onCancelTask }
    public var onLoadFolder: ((SessionScope, String) async -> FolderEntries)? { config.conversation.onLoadFolder }
    public var onDownloadAttachment: ((String, String) async throws -> DownloadedFolderFile)? { config.conversation.onDownloadAttachment }
    public var onInsertToDraft: ((String) -> Void)? { config.conversation.onInsertToDraft }
    public var onEditAndResend: ((CopilotMessage) -> Void)? { config.conversation.onEditAndResend }
    public var onCopyToNewSession: ((String) -> Void)? { config.conversation.onCopyToNewSession }
    public var onQuoteEvidence: ((SelectionQuote) -> Void)? { config.conversation.onQuoteEvidence }
    public var onInsertExcerpt: ((String) -> Void)? { config.conversation.onInsertExcerpt }
    public var onConfirmQuoteReplacement: (() -> Void)? { config.conversation.onConfirmQuoteReplacement }
    public var onCancelQuoteReplacement: (() -> Void)? { config.conversation.onCancelQuoteReplacement }
    public var onSelectAgents: (([AgentSpec]) -> Void)? { config.conversation.onSelectAgents }
    public var onCrossDeviceRecheck: (() -> Void)? { config.conversation.onCrossDeviceRecheck }
    public var onCrossDeviceDismiss: (() -> Void)? { config.conversation.onCrossDeviceDismiss }
    public var liveStreamBuffer: ((String) -> StreamingMessageBuffer?)? { config.conversation.liveStreamBuffer }
    public var onScrollInteractionChange: ((Bool) -> Void)? { config.conversation.onScrollInteractionChange }

    // MARK: - Workspace / TaskCenter / Layout accessors

    public var input: BotComposerInput { config.input }
    public var caseDeadlineSlice: CaseDeadlineSlice { config.deadline }
    public var workspaceAccount: AccountNamespace { config.workspace.workspaceAccount }
    public var onOpenSource: ((String, Int, Citation) -> Void)? { config.workspace.onOpenSource }
    public var onInspectorOpenChange: ((Bool) -> Void)? { config.workspace.onInspectorOpenChange }
    public var memoryTargets: [MemoryNoteTarget] { config.workspace.memoryTargets }
    public var onPublishMemory: ((MemoryNoteDraft) -> MemoryNotePublishOutcome)? { config.workspace.onPublishMemory }
    public var onConfirmMemoryFact: ((MemoryNoteDraft) -> MemoryNoteConfirmOutcome)? { config.workspace.onConfirmMemoryFact }
    public var onPublishMemoryAsync: ((MemoryNoteDraft) async -> MemoryNotePublishOutcome)? { config.workspace.onPublishMemoryAsync }
    public var onConfirmMemoryFactAsync: ((MemoryNoteDraft) async -> MemoryNoteConfirmOutcome)? { config.workspace.onConfirmMemoryFactAsync }
    public var snapshotTimeline: SnapshotTimelineState? { config.workspace.snapshotTimeline }
    public var onSnapshotAnchorChange: (((ownerKind: String, ownerId: Int, subpath: String)?) -> Void)? { config.workspace.onSnapshotAnchorChange }
    public var onTimelineRefresh: (() -> Void)? { config.workspace.onTimelineRefresh }
    public var onTimelineSelect: ((Int?) -> Void)? { config.workspace.onTimelineSelect }
    public var onTimelineCompare: ((Int) -> Void)? { config.workspace.onTimelineCompare }
    public var onTimelineRestore: ((Int) -> Void)? { config.workspace.onTimelineRestore }
    public var onLoadFolderFile: ((String, Int, String) async throws -> DownloadedFolderFile)? { config.workspace.onLoadFolderFile }
    public var onOpenCaseContext: (() -> Void)? { config.workspace.onOpenCaseContext }
    public var onOpenInWeb: ((String) -> Void)? { config.workspace.onOpenInWeb }
    public var writeBackEnabled: Bool { config.workspace.writeBackEnabled }
    public var onRequestWriteBack: ((String, SessionScope?) -> Void)? { config.workspace.onRequestWriteBack }
    public var onRequestStructuredWriteBack: ((WorkspaceWriteBackRequest) -> Void)? { config.workspace.onRequestStructuredWriteBack }
    public var workspaceReopenTrigger: WorkspaceReopenRequest? { config.workspace.reopenTrigger }

    public var layoutWidth: CGFloat? { config.layoutWidth }
    public var windowRole: ChatWindowRole { config.windowRole }
    public var focusComposerTrigger: UUID? { config.focusComposerTrigger }
    public var windowToken: UUID? { config.taskCenter.windowToken }
    public var isActive: Bool { config.taskCenter.isActive }
    public var accountKey: String? { config.taskCenter.accountKey }
    public var onOpenTaskCenter: (() -> Void)? { config.taskCenter.onOpenTaskCenter }
    public var taskCenterTasks: [TaskItem] { config.taskCenter.tasks }
    public var taskCenterBackgroundById: [String: BackgroundOut] { config.taskCenter.backgroundById }
    public var taskCenterSynthesisJobs: [SynthesisTaskCenterRegistration] { config.taskCenter.synthesisJobs }
    public var taskCenterSessionScopes: [String: SessionScope] { config.taskCenter.sessionScopes }
    public var onTaskCenterResync: (() -> Void)? { config.taskCenter.onResync }
    public var taskCenterIsResyncing: Bool { config.taskCenter.isResyncing }
    public var onTaskCenterCancel: ((String) async -> TaskCancelOutcome)? { config.taskCenter.onCancel }
    public var openTaskCenterTrigger: UUID? { config.taskCenter.openTaskCenterTrigger }
    public var wechatIntakeRecords: [WeChatIntakeRecord] { config.taskCenter.wechatIntakeRecords }
    public var wechatIntakeTotal: Int? { config.taskCenter.wechatIntakeTotal }
    public var onAskAboutIntake: ((WeChatIntakeRecord) -> Void)? { config.taskCenter.onAskAboutIntake }
    public var onOpenIntakeInWeb: ((WeChatIntakeRecord) -> Void)? { config.taskCenter.onOpenIntakeInWeb }

    // MARK: - 兼容旧散参入口（转发至 BotChatConfiguration）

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
        onDownloadAttachment: ((String, String) async throws -> DownloadedFolderFile)? = nil,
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
        self.init(config: BotChatConfiguration(
            session: BotSessionSlice(
                sessions: sessions,
                currentSessionId: currentSessionId,
                scopeOptions: scopeOptions,
                selectedScope: selectedScope,
                currentScope: currentScope,
                userName: userName,
                pendingSessionIds: pendingSessionIds,
                runningSessionIds: runningSessionIds,
                usageSummary: usageSummary,
                bots: bots,
                onSelectSession: onSelectSession,
                onNewSession: onNewSession,
                onDeleteSession: onDeleteSession,
                onRenameSession: onRenameSession,
                onSelectScope: onSelectScope,
                onLogout: onLogout,
                onSelectBot: onSelectBot,
                onRefreshSessions: onRefreshSessions,
                onOpenSettings: onOpenSettings
            ),
            conversation: BotConversationSlice(
                messages: messages,
                isStreaming: isStreaming,
                isLoadingHistory: isLoadingHistory,
                hasOlder: hasOlder,
                isLoadingOlder: isLoadingOlder,
                approvals: approvals,
                questions: questions,
                approvalEntries: approvalEntries,
                questionEntries: questionEntries,
                backends: backends,
                selectedBackend: selectedBackend,
                selectedModel: selectedModel,
                selectedThinkingLevel: selectedThinkingLevel,
                selectedAgents: selectedAgents,
                contextUsage: contextUsage,
                isCompacting: isCompacting,
                queuedSteers: queuedSteers,
                isSteering: isSteering,
                canSteer: canSteer,
                skills: skills,
                hasSession: hasSession,
                background: background,
                uiActionBanner: uiActionBanner,
                uiActionPath: uiActionPath,
                errorMessage: errorMessage,
                lastErrorDetail: lastErrorDetail,
                quoteReplacement: quoteReplacement,
                turnOutputTokens: turnOutputTokens,
                turnInputTokens: turnInputTokens,
                reviewSynthesis: reviewSynthesis,
                crossDeviceBanner: crossDeviceBanner,
                messageCacheNamespace: messageCacheNamespace,
                offlineCacheBanner: offlineCacheBanner,
                networkStatus: networkStatus,
                onNetworkRecheck: onNetworkRecheck,
                onNetworkDismiss: onNetworkDismiss,
                networkPathStatus: networkPathStatus,
                transportFailureKind: transportFailureKind,
                onStop: onStop,
                onApprove: onApprove,
                onAnswer: onAnswer,
                onRevokeQueued: onRevokeQueued,
                onRegenerate: onRegenerate,
                onCancelTool: onCancelTool,
                onRate: onRate,
                onSelectBackend: onSelectBackend,
                onSelectModel: onSelectModel,
                onSelectThinkingLevel: onSelectThinkingLevel,
                onSelectAgents: onSelectAgents,
                onCompact: onCompact,
                onMentionQuery: onMentionQuery,
                onManageSkills: onManageSkills,
                onToggleSkill: onToggleSkill,
                onCreateSkill: onCreateSkill,
                onDeleteSkill: onDeleteSkill,
                onDismissError: onDismissError,
                onRetry: onRetry,
                onLoadOlder: onLoadOlder,
                onCancelTask: onCancelTask,
                onLoadFolder: onLoadFolder,
                onDownloadAttachment: onDownloadAttachment,
                onInsertToDraft: onInsertToDraft,
                onEditAndResend: onEditAndResend,
                onCopyToNewSession: onCopyToNewSession,
                onQuoteEvidence: onQuoteEvidence,
                onInsertExcerpt: onInsertExcerpt,
                onConfirmQuoteReplacement: onConfirmQuoteReplacement,
                onCancelQuoteReplacement: onCancelQuoteReplacement,
                onCrossDeviceRecheck: onCrossDeviceRecheck,
                onCrossDeviceDismiss: onCrossDeviceDismiss
            ),
            workspace: BotWorkspaceSlice(
                workspaceAccount: workspaceAccount,
                snapshotTimeline: snapshotTimeline,
                writeBackEnabled: writeBackEnabled,
                memoryTargets: memoryTargets,
                onOpenSource: onOpenSource,
                onInspectorOpenChange: onInspectorOpenChange,
                onLoadFolderFile: onLoadFolderFile,
                onOpenCaseContext: onOpenCaseContext,
                onOpenInWeb: onOpenInWeb,
                onRequestWriteBack: onRequestWriteBack,
                onRequestStructuredWriteBack: onRequestStructuredWriteBack,
                onSnapshotAnchorChange: onSnapshotAnchorChange,
                onTimelineRefresh: onTimelineRefresh,
                onTimelineSelect: onTimelineSelect,
                onTimelineCompare: onTimelineCompare,
                onTimelineRestore: onTimelineRestore,
                onPublishMemory: onPublishMemory,
                onConfirmMemoryFact: onConfirmMemoryFact,
                onPublishMemoryAsync: onPublishMemoryAsync,
                onConfirmMemoryFactAsync: onConfirmMemoryFactAsync,
                reopenTrigger: workspaceReopenTrigger
            ),
            taskCenter: BotTaskCenterSlice(
                windowToken: windowToken,
                isActive: isActive,
                accountKey: accountKey,
                openTaskCenterTrigger: openTaskCenterTrigger,
                tasks: taskCenterTasks,
                backgroundById: taskCenterBackgroundById,
                synthesisJobs: taskCenterSynthesisJobs,
                sessionScopes: taskCenterSessionScopes,
                wechatIntakeRecords: wechatIntakeRecords,
                wechatIntakeTotal: wechatIntakeTotal,
                isResyncing: taskCenterIsResyncing,
                onOpenTaskCenter: onOpenTaskCenter,
                onResync: onTaskCenterResync,
                onCancel: onTaskCenterCancel,
                onAskAboutIntake: onAskAboutIntake,
                onOpenIntakeInWeb: onOpenIntakeInWeb
            ),
            input: input,
            layoutWidth: layoutWidth,
            windowRole: windowRole,
            focusComposerTrigger: focusComposerTrigger,
            deadline: caseDeadlineSlice
        ))
    }
}
