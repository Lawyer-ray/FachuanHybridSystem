import SwiftUI
import FachuanKit
import FachuanKitUI
#if os(macOS)
import AppKit
import ObjectiveC
#endif

/// 「Bot」标签页：登录门 → 原生 SwiftUI 会话页。
struct BotTabView: View {
    @Bindable var model: AppModel
    let onWebLogin: () -> Void
    /// 当前窗口是否停在 Bot 标签；Web 标签时禁用窗口命令与兜底通知。
    var isActive: Bool = true
    /// D4：辅助窗口独立持有 CopilotStore（不抢占主窗口 currentSessionId 与草稿）。
    var isSecondaryWindow: Bool = false
    /// macOS 窗口内独立设置路由回调；未注入时回退系统 `openSettings`。
    var onOpenSettings: (() -> Void)? = nil
    @State private var secondaryStore: CopilotStore?
    @State private var secondaryUserID: String?

    var body: some View {
        Group {
            if model.isRestoring {
                ProgressView("正在恢复登录态…")
            } else if model.user == nil {
                NativeLoginScreen(model: model, onWebLogin: onWebLogin)
                    .onAppear {
                        resetSecondaryStore()
                    }
            } else if let activeStore = resolvedStore {
                CopilotScreen(model: model, store: activeStore, isActive: isActive,
                              isSecondaryWindow: isSecondaryWindow, onOpenSettings: onOpenSettings)
                    .id(ObjectIdentifier(activeStore)) // 换登录时丢弃旧搜索、弹层和选择器；切换 Bot/Web 不变。
            } else {
                ProgressView("正在准备会话…")
                    .onAppear { ensureSecondaryStoreIfNeeded() }
            }
        }
        .onChange(of: currentUserIdentity) { _, _ in
            if model.user == nil {
                resetSecondaryStore()
            } else {
                ensureSecondaryStoreIfNeeded()
            }
        }
        .onChange(of: model.store.map(ObjectIdentifier.init)) { _, _ in
            ensureSecondaryStoreIfNeeded()
        }
    }

    private var currentUserIdentity: String? {
        guard let user = model.user else { return nil }
        return "\(user.id ?? -1):\(user.username)"
    }

    private var resolvedStore: CopilotStore? {
        if isSecondaryWindow {
            guard let store = secondaryStore, model.isOwnedStore(store) else { return nil }
            return store
        }
        return model.store
    }

    private func resetSecondaryStore() {
        secondaryStore?.invalidate()
        secondaryStore = nil
        secondaryUserID = nil
    }

    private func ensureSecondaryStoreIfNeeded() {
        guard isSecondaryWindow, let uid = currentUserIdentity else { return }
        if let existing = secondaryStore, secondaryUserID == uid, model.isOwnedStore(existing) { return }
        secondaryStore?.invalidate()
        secondaryStore = model.makeSecondaryWindowStore()
        secondaryUserID = uid
    }
}

/// 登录页：用 FachuanKitUI.LoginView 的外观，状态由 AppModel 持有。
/// 「立即注册」切到同层级的 `NativeRegisterScreen`（不离开本地登录门）。
private struct NativeLoginScreen: View {
    @Bindable var model: AppModel
    let onWebLogin: () -> Void
    @State private var username = ""
    @State private var password = ""
    @State private var showingRegister = false

    var body: some View {
        Group {
            if showingRegister {
                NativeRegisterScreen(model: model, onBackToLogin: {
                    model.leaveRegistration()
                    showingRegister = false
                })
            } else {
                LoginView(
                    username: $username,
                    password: $password,
                    isLoggingIn: model.isLoggingIn,
                    errorMessage: model.loginError,
                    server: model.apiURL,
                    needsVerification: model.needsAccessVerification,
                    onWebLogin: onWebLogin,
                    onRegister: {
                        model.beginRegistration()
                        showingRegister = true
                    },
                    onSubmit: {
                        let name = username.trimmingCharacters(in: .whitespacesAndNewlines)
                        Task { await model.login(username: name, password: password) }
                    }
                )
            }
        }
    }
}

/// 注册页：用 FachuanKitUI.RegisterView 的外观，状态由 AppModel 持有。
private struct NativeRegisterScreen: View {
    @Bindable var model: AppModel
    let onBackToLogin: () -> Void
    @State private var username = ""
    @State private var password = ""
    @State private var realName = ""
    @State private var phone = ""

    var body: some View {
        RegisterView(
            username: $username,
            password: $password,
            realName: $realName,
            phone: $phone,
            isRegistering: model.isRegistering,
            errorMessage: model.registerError,
            outcome: model.registrationOutcome,
            server: model.apiURL,
            onSubmit: {
                let name = username.trimmingCharacters(in: .whitespacesAndNewlines)
                let real = realName.trimmingCharacters(in: .whitespacesAndNewlines)
                let tel = phone.trimmingCharacters(in: .whitespacesAndNewlines)
                Task {
                    await model.register(
                        username: name,
                        password: password,
                        realName: real.isEmpty ? nil : real,
                        phone: tel.isEmpty ? nil : tel
                    )
                }
            },
            onBackToLogin: onBackToLogin
        )
    }
}

/// 事件绑定在呈现时捕获输入所有者，不能在文件选择器或排队回调回来时才去找当前会话。
extension BotComposerInput {
    init(store: CopilotStore) {
        let owner = store.draftOwner
        let send = store.intent(), steer = store.intent(.steer), followUp = store.intent(.followUp)
        self.init(
            owner: owner, isCurrent: { store.draftOwner == owner && store.isScopeConfirmed }, draft: store.draft,
            text: Binding(get: { store.draftOwner == owner ? store.draft.text : "" },
                          set: { store.setDraftText($0, for: owner) }),
            background: Binding(get: { store.draftOwner == owner && store.draft.sendMode == .background },
                                set: { store.setBackgroundMode($0, for: owner) }),
            scopeConfirmed: store.isScopeConfirmed, memoryOnly: store.draftsInMemoryOnly,
            submitting: store.isSubmitting, creating: store.isCreatingSession,
            localDrafts: store.otherLocalDrafts, recoverable: store.recoverableSends,
            status: store.runStatus, retry: { store.retrySend($0, for: owner) },
            synchronize: { store.synchronize($0, for: owner) },
            acknowledgeCreation: { store.acknowledgeCreation($0, for: owner) },
            submit: { mode in
                switch mode {
                case .message, .background:
                    guard send.mode == mode else { return }
                    store.submit(send)
                case .steer: store.submit(steer)
                case .followUp: store.submit(followUp)
                }
            },
            preview: { store.preview(send) }, confirm: { store.confirm($0) },
            recover: { store.restoreSend($0, for: owner) }, selectLocal: { store.selectLocalDraft($0) },
            quickPrompt: { store.quickPrompt($0, for: owner) },
            addAttachments: { store.addAttachments($0, for: owner) },
            removeAttachment: { store.removeAttachment(id: $0, for: owner) },
            pickMention: { store.pickMention($0, for: owner) },
            removeMention: { store.removeMention(at: $0, for: owner) },
            removeQuote: { store.setPendingQuote(nil, for: owner) }
        )
    }
}

/// 原生 Bot 会话页：把 `CopilotStore` 的状态绑到 `BotChatView`。
private struct CopilotScreen: View {
    let model: AppModel
    let store: CopilotStore
    let isActive: Bool
    /// 主窗 / 「独立办案窗口」：三栏偏好持久化按窗口角色分键（W23-03）。
    let isSecondaryWindow: Bool
    let onOpenSettings: (() -> Void)?
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.isEnabled) private var isEnabled
    @State private var presenceToken = UUID()
    @State private var commandWindowToken = UUID()
    /// 显式聚焦令牌：只由「新建会话 / 切回 Bot 标签」递增，由 BotChatView 转交 Composer 异步消费。
    @State private var composerFocusTrigger: UUID?
    @State private var windowVisible = true
    @State private var appActive = true
    @State private var botVisible = true
    /// 成果区当前是否打开（由 `BotChatView` 通过 `onInspectorOpenChange` 回传，驱动菜单标题）。
    @State private var inspectorOpen = false
    // D3 本案上下文与团队笔记
    @State private var showCaseContext = false
    @State private var caseNotes: [MemoryNoteWire] = []
    @State private var caseSnapshotText = ""
    @State private var isLoadingCaseNotes = false
    @State private var caseNotesError: String?
    @State private var showNewNoteEditor = false
    @State private var newNoteDraft = MemoryNoteDraft()
    @State private var newNoteRetainReason: MemoryNoteRetainReason?
    @State private var confirmingCaseNoteIDs: Set<String> = []
    // W26-12 本案期限预警条（只读，仅案件直挂提醒）
    @State private var caseDeadlines: [CaseDeadline] = []
    @State private var caseDeadlinesCaseId: Int?
    @State private var caseDeadlinesLoading = false
    @State private var caseDeadlinesLoaded = false
    @State private var caseDeadlinesError: String?
    // C5 受控写回确认面板（写回默认关闭）
    @State private var writeConfirmModel: WriteConfirmModel?
    @State private var pendingWritePatches: [DocApplyBatchRequest.Patch] = []
    @State private var writePreflightToken = UUID()
    // C6 文档快照时间线控制器（成果区打开可信文件锚点时自动绑定）
    @State private var snapshotController: SnapshotTimelineController?
    @State private var snapshotAnchorKey: String?
    // C5：写回受阻后的「重新打开成果区核对」触发器与防连点状态
    @State private var workspaceReopenRequest: WorkspaceReopenRequest?
    @State private var isReopeningWorkspace = false
    // D2 评审与综合 live 模型
    @State private var reviewModel: ReviewModel?
    @State private var synthesisModel: SynthesisJobModel?
    @State private var adoptionModel: AdoptionModel?
    @State private var adoptionNoteDraft = ""
    @State private var reviewApiBoundID: ObjectIdentifier?
    /// 网络横幅收起凭据（按 kind + 离线 epoch）：下次进入离线或切换横幅类型自动重新出现。
    @State private var dismissedNetworkStatus: NetworkStatusDismissal?
    /// 离线→在线恢复瞬间的确认态（有未决 4s / 无未决 2s 自动隐藏）。
    @State private var recoveredContext: NetworkRecoveredContext?
    @State private var recoveryHideTask: Task<Void, Never>?
    #if os(iOS)
    @State private var showIOSSettings = false
    #elseif os(macOS)
    @Environment(\.openSettings) private var openSettings
    #endif

    private func taskCenterSessionScopes(store: CopilotStore) -> [String: SessionScope] {
        var out: [String: SessionScope] = [:]
        for session in store.sessions {
            if let scope = session.businessScope { out[session.sessionId] = scope }
        }
        if let monitor = model.taskMonitor {
            for task in monitor.tasks {
                if let scope = task.scope { out[task.sessionId] = scope }
            }
        }
        return out
    }

    private var pendingSessionIDs: Set<String> {
        var ids = Set<String>()
        if let monitor = model.taskMonitor {
            for entry in monitor.pending.entries.values where entry.isActionable {
                let sid = entry.key.sessionID
                if !sid.isEmpty { ids.insert(sid) }
            }
            for task in monitor.tasks where task.state == .queued && task.verification == .verifiedTask {
                if !task.sessionId.isEmpty { ids.insert(task.sessionId) }
            }
        }
        for session in store.sessions where SessionFilter.isPending(session) {
            ids.insert(session.sessionId)
        }
        return ids
    }

    private var runningSessionIDs: Set<String> {
        var ids = store.activeStreamingSessionIDs
        if let monitor = model.taskMonitor {
            for task in monitor.tasks where task.state == .running && task.verification == .verifiedTask {
                if !task.sessionId.isEmpty { ids.insert(task.sessionId) }
            }
        }
        for session in store.sessions where SessionFilter.isRunning(session) {
            ids.insert(session.sessionId)
        }
        // 状态优先级统一（待处理 > 运行中）：两集合在源头就互斥，行内点、命令面板、
        // 快捷筛选与底部/实时活动计数自然同口径，不会同一条会话既算待处理又算运行中。
        return ids.subtracting(pendingSessionIDs)
    }

    private func crossDeviceBannerModel(accountKey: String) -> CrossDeviceBannerModel? {
        guard let monitor = model.taskMonitor else { return nil }
        // 离线/可达性统一由 NetworkStatusBanner 承担；跨设备横幅只承接对端已处理通知。
        let peerHandled = monitor.peerHandledNoticeCount > 0
        guard peerHandled else { return nil }
        let state = CrossDeviceState(deviceID: "apple-client", accountID: accountKey)
        let notices: [CrossDeviceNotice] = [CrossDeviceNotice(kind: .peerHandled)]
        return CrossDeviceBannerModel.make(state: state, notices: notices, isOffline: false, push: .available)
    }

    /// 待决工作判定：只读布尔，不传业务内容。
    private static func hasPendingWork(_ store: CopilotStore) -> Bool {
        if store.isStreaming { return true }
        guard let status = store.runStatus else { return false }
        return status.canRetry || status.canSync || status.needsCreationDecision || status.retryAfter != nil
    }

    /// 恢复/「重新核对」只发读请求：
    /// 任务监控重拉 + 会话列表刷新 + 在可核对时同步本轮状态；绝不调用发送/重试/审批/写回。
    private func readOnlyRecheck(store: CopilotStore, owner: DraftOwner) async {
        guard model.isOwnedStore(store), store.draftOwner == owner else { return }
        model.taskMonitor?.requestRefresh()
        await store.refreshSessionsSilently()
        if let status = store.runStatus, status.canSync {
            _ = store.synchronize(status.id, for: owner)
        }
    }

    private func networkStatusModel(store: CopilotStore) -> NetworkStatusModel? {
        let monitor = model.networkMonitor
        let hasErrorBanner = (store.errorMessage?.isEmpty == false)
            || (model.taskMonitor?.actionMessage?.isEmpty == false)
        let statusModel = NetworkStatusModel.make(
            path: monitor.effectivePath,
            lastFailureKind: monitor.lastFailureKind,
            lastFailureAt: monitor.lastFailureAt,
            lastSuccessAt: monitor.lastSuccessAt,
            cacheState: store.cacheState,
            isStreaming: store.isStreaming,
            runStatus: store.runStatus,
            taskSyncStaleConnectivity: model.taskMonitor?.lastSyncFailureKind != nil,
            hasErrorBanner: hasErrorBanner,
            justRecovered: recoveredContext
        )
        if let statusModel,
           statusModel.isSuppressed(by: dismissedNetworkStatus,
                                    currentOfflineEpoch: monitor.offlineEpoch) {
            return nil
        }
        return statusModel
    }

    var body: some View {
        let owner = store.draftOwner
        let epoch = owner.selection
        let newDraft: (SessionScope) -> Void = { scope in
            guard isEnabled, store.selection == epoch, model.isOwnedStore(store) else { return }
            store.startDraft(scope: scope)
            composerFocusTrigger = UUID()
        }
        let loadFolder: (SessionScope, String) async -> FolderEntries = { scope, subpath in
            guard store.draftOwner == owner,
                  let entries = await store.loadFolderEntries(scope: scope, subpath: subpath),
                  store.draftOwner == owner else { return FolderEntries(browsable: false, message: "目录不可达") }
            return entries
        }
        // C13：顶栏「取消排队」与任务中心共用这一条取消链路，返回同一份服务端回执结果。
        let cancelTaskWithReceipt: (String) async -> TaskCancelOutcome = { sessionId in
            if let monitor = model.taskMonitor {
                let outcome = await monitor.cancelTask(sessionId: sessionId)
                // 取消回执已由顶栏 / 任务中心同源展示；清掉 actionMessage，避免 errorBanner 再重复一条。
                monitor.clearActionMessage()
                await store.loadSessions()
                return outcome
            }
            if let receipt = await store.cancelTask(sessionId: sessionId) {
                if receipt.success { return .cancelled }
                let message = receipt.message.trimmingCharacters(in: .whitespacesAndNewlines)
                return .notCancelled(message: message.isEmpty ? "任务未能取消。" : message)
            }
            return .failed(message: "未收到服务端回执")
        }
        // 本机偏好按 `AccountNamespace` 隔离：用户名可能改名或在不同部署/租户重名，
        // 不能作为跨部署/跨账号的 UserDefaults 键。
        let accountKey = store.draft.key.account.identifier
        let commandContext = SessionCommandContext(
            windowToken: commandWindowToken,
            isActive: isActive,
            accountKey: accountKey,
            pendingSessionIds: pendingSessionIDs,
            runningSessionIds: runningSessionIDs,
            onLoadFolder: loadFolder
        )
        let windowCommands = FachuanWindowCommandHandler(
            windowToken: commandWindowToken,
            isStreaming: store.isStreaming,
            inspectorOpen: inspectorOpen,
            newSession: { newDraft(store.selectedScope) },
            openCommandPalette: {
                SessionWindowNotification.post(.fachuanOpenCommandPalette, windowToken: commandWindowToken)
            },
            focusSearch: {
                SessionWindowNotification.post(.fachuanFocusSearch, windowToken: commandWindowToken)
            },
            findInSession: {
                SessionWindowNotification.post(.fachuanFindInSession, windowToken: commandWindowToken)
            },
            stopStreaming: {
                SessionWindowNotification.post(.fachuanStopStreaming, windowToken: commandWindowToken)
            },
            toggleInspector: {
                SessionWindowNotification.post(.fachuanToggleInspector, windowToken: commandWindowToken)
            },
            openTaskCenter: {
                SessionWindowNotification.post(.fachuanOpenTaskCenter, windowToken: commandWindowToken)
            }
        )
        let sessionSlice = BotSessionSlice(
            sessions: store.sessions,
            currentSessionId: store.currentSessionId,
            scopeOptions: store.scopeOptions,
            selectedScope: store.selectedScope,
            currentScope: store.currentScope,
            userName: model.user?.realName?.isEmpty == false ? model.user?.realName : model.user?.username,
            pendingSessionIds: pendingSessionIDs,
            runningSessionIds: runningSessionIDs,
            usageSummary: store.usage,
            bots: store.bots,
            onSelectSession: { id in store.beginSelection(id) },
            onNewSession: newDraft,
            onDeleteSession: { id in Task { await store.deleteSession(id) } },
            onRenameSession: { id, title in Task { await store.renameSession(id: id, title: title) } },
            onSelectScope: newDraft,
            onLogout: { Task { if model.isOwnedStore(store) { await model.logout() } } },
            onSelectBot: { bot in
                store.selectBackend(bot.agentKind)
                if !bot.model.isEmpty { store.selectedModel = bot.model }
                if bot.scopeOrigin == "contract", let id = bot.scopeRefId {
                    store.startDraft(scope: SessionScope(kind: .contract, refId: id, title: bot.scopeTitle))
                } else if bot.scopeOrigin == "case", let id = bot.scopeRefId {
                    store.startDraft(scope: SessionScope(kind: .caseGroup, refId: id, title: bot.scopeTitle))
                }
            },
            onRefreshSessions: { await store.loadSessions() },
            onOpenSettings: {
                #if os(iOS)
                showIOSSettings = true
                #elseif os(macOS)
                if let onOpenSettings {
                    onOpenSettings()
                } else {
                    openSettings()
                }
                #endif
            }
        )

        let conversationSlice = BotConversationSlice(
            messages: store.messages,
            isStreaming: store.isStreaming,
            isLoadingHistory: store.isLoadingHistory,
            hasOlder: !store.noMoreHistory && store.messages.first(where: { $0.serverId != nil }) != nil,
            isLoadingOlder: store.isLoadingOlder,
            approvals: model.taskMonitor?.approvals(forSession: store.currentSessionId) ?? store.approvals,
            questions: model.taskMonitor?.questions(forSession: store.currentSessionId) ?? store.questions,
            approvalEntries: Dictionary((model.taskMonitor?.pending.allEntries ?? [])
                .compactMap { entry in entry.key.kind == .approval ? (entry.key.itemID, entry) : nil },
                uniquingKeysWith: { first, _ in first }),
            questionEntries: Dictionary((model.taskMonitor?.pending.allEntries ?? [])
                .compactMap { entry in entry.key.kind == .question ? (entry.key.itemID, entry) : nil },
                uniquingKeysWith: { first, _ in first }),
            backends: store.backends,
            selectedBackend: store.selectedBackend,
            selectedModel: store.selectedModel ?? "",
            selectedThinkingLevel: store.selectedThinkingLevel,
            selectedAgents: store.selectedAgents,
            contextUsage: store.contextUsage,
            isCompacting: store.isCompacting,
            queuedSteers: store.queuedSteers,
            isSteering: store.isSteering,
            canSteer: store.canSteer,
            skills: store.skills,
            hasSession: store.currentSessionId != nil && !store.messages.isEmpty,
            background: model.taskMonitor?.background(for: store.currentSessionId) ?? store.background,
            uiActionBanner: store.uiActionBanner,
            uiActionPath: store.uiActionPath,
            errorMessage: model.taskMonitor?.actionMessage ?? store.errorMessage,
            lastErrorDetail: Self.errorDetailText(store),
            quoteReplacement: store.pendingQuoteReplacement,
            turnOutputTokens: store.turnOutputTokens,
            turnInputTokens: store.turnInputTokens,
            reviewSynthesis: liveReviewSynthesisView(store: store),
            crossDeviceBanner: crossDeviceBannerModel(accountKey: accountKey),
            messageCacheNamespace: store.selection.key.sessionID ?? "local",
            offlineCacheBanner: store.offlineCacheBanner,
            networkStatus: networkStatusModel(store: store),
            onNetworkRecheck: { Task { await readOnlyRecheck(store: store, owner: owner) } },
            onNetworkDismiss: {
                if let current = networkStatusModel(store: store) {
                    dismissedNetworkStatus = NetworkStatusDismissal(
                        kind: current.kind,
                        offlineEpoch: model.networkMonitor.offlineEpoch
                    )
                }
            },
            networkPathStatus: model.networkMonitor.effectivePath,
            transportFailureKind: model.networkMonitor.lastFailureKind,
            onStop: { if store.selection == epoch { store.stop() } },
            onApprove: { id, approved, reason in
                guard let approval = store.approvals.first(where: { $0.approvalId == id })
                    ?? model.taskMonitor?.approvals(forSession: store.currentSessionId).first(where: { $0.approvalId == id }) else { return }
                Task {
                    if let monitor = model.taskMonitor {
                        let outcome = await monitor.decide(approval: approval, approved: approved, reason: reason)
                        if case .decided = outcome { store.markPendingHandled(kind: .approval, itemID: id, sessionID: approval.sessionId) }
                    } else if store.selection == epoch {
                        await store.approve(approval, approved: approved, reason: reason)
                    }
                }
            },
            onAnswer: { id, answers, skipped in
                guard let question = store.questions.first(where: { $0.questionId == id })
                    ?? model.taskMonitor?.questions(forSession: store.currentSessionId).first(where: { $0.questionId == id }) else { return }
                Task {
                    if let monitor = model.taskMonitor {
                        let outcome = await monitor.answer(question: question, answers: answers, skipped: skipped)
                        if case .answered = outcome { store.markPendingHandled(kind: .question, itemID: id, sessionID: question.sessionId) }
                        else if case .acceptedAfterTimeout = outcome { store.markPendingHandled(kind: .question, itemID: id, sessionID: question.sessionId) }
                    } else if store.selection == epoch {
                        await store.answer(question: question, answers: answers, skipped: skipped)
                    }
                }
            },
            onRevokeQueued: { Task { if store.selection == epoch { await store.revokeQueuedSteers() } } },
            onRegenerate: { messageId, mode in
                if store.selection == epoch { store.regenerate(fromMessageId: messageId, mode: mode) }
            },
            onCancelTool: { toolCallId in Task { if store.selection == epoch { await store.cancelTool(toolCallId) } } },
            onRate: { messageId, rating in Task { if store.selection == epoch { await store.rate(messageId: messageId, rating: rating) } } },
            onSelectBackend: { kind in store.selectBackend(kind) },
            onSelectModel: { model in store.selectedModel = model },
            onSelectThinkingLevel: { level in store.selectThinkingLevel(level) },
            onSelectAgents: { specs in store.selectedAgents = specs },
            onCompact: { Task { if store.selection == epoch { await store.compactContext() } } },
            onMentionQuery: { query in await Self.mentionCandidates(for: query, store: store, owner: owner) },
            onToggleSkill: { key, enabled in Task { await store.toggleSkill(key: key, enabled: enabled) } },
            onCreateSkill: { payload in try await store.createSkill(payload) },
            onDeleteSkill: { key in try await store.deleteSkill(key: key) },
            onDismissError: {
                model.taskMonitor?.clearActionMessage()
                store.dismissError()
            },
            onRetry: { turn in
                guard store.selection == epoch, store.draftOwner == owner else { return }
                _ = store.retrySend(turn, for: owner)
            },
            onLoadOlder: { Task { if store.selection == epoch { await store.loadOlderHistory() } } },
            onCancelTask: { sessionId in
                guard store.selection == epoch else {
                    return .failed(message: "当前会话已切换，未发送取消请求。")
                }
                return await cancelTaskWithReceipt(sessionId)
            },
            onLoadFolder: loadFolder,
            onInsertToDraft: { text in
                guard store.selection == epoch, store.draftOwner == owner else { return }
                switch MessageActions.planInsertToDraft(existingText: store.draft.text,
                                                         existingHasMaterials: store.draft.hasMaterials,
                                                         incomingText: text) {
                case .insert(let value): store.setDraftText(value, for: owner)
                case .blocked(let reason): store.errorMessage = reason
                }
            },
            onEditAndResend: { message in
                guard store.selection == epoch, store.draftOwner == owner else { return }
                guard let draft = MessageActions.retrieveDraft(from: message) else {
                    store.errorMessage = "这条回复没有可编辑另发的正文。"
                    return
                }
                let original = Self.precedingUserQuestion(for: message, in: store.messages)
                let seed = original ?? draft.insertionText
                let plan = MessageActions.planEditAndResend(
                    assistant: message, originalQuestion: original.map { CopilotMessage(role: .user, content: $0) },
                    editedText: seed, draftIsEmpty: store.draft.isEmpty,
                    reattachedMaterialKeys: [], acknowledgedDroppedKeys: []
                )
                guard plan.canResend else {
                    store.errorMessage = plan.blockReason ?? "当前无法编辑后另发。"
                    return
                }
                switch MessageActions.planInsertToDraft(existingText: store.draft.text,
                                                         existingHasMaterials: store.draft.hasMaterials,
                                                         incomingText: plan.editedQuestion) {
                case .insert(let value): store.setDraftText(value, for: owner)
                case .blocked(let reason): store.errorMessage = reason
                }
            },
            onCopyToNewSession: { seed in
                guard store.selection == epoch, store.draftOwner == owner else { return }
                guard let copy = MessageActions.copyToNewSession(from: CopilotMessage(role: .assistant, content: seed)) else { return }
                store.startDraft(scope: store.selectedScope)
                store.setDraftText(copy.seedText, for: store.draftOwner)
            },
            onQuoteEvidence: { quote in
                guard store.selection == epoch, store.draftOwner == owner else { return }
                store.requestQuoteInsertion(quote, for: owner)
            },
            onInsertExcerpt: { text in
                guard store.selection == epoch, store.draftOwner == owner else { return }
                let current = store.draft.text
                store.setDraftText(current.isEmpty ? text : current + "\n" + text, for: owner)
            },
            onConfirmQuoteReplacement: {
                guard store.selection == epoch, store.draftOwner == owner else { return }
                store.confirmQuoteReplacement(for: owner)
            },
            onCancelQuoteReplacement: {
                guard store.selection == epoch, store.draftOwner == owner else { return }
                store.cancelQuoteReplacement(for: owner)
            },
            onCrossDeviceRecheck: { model.taskMonitor?.requestRefresh() },
            onCrossDeviceDismiss: { model.taskMonitor?.clearPeerHandledNotices() }
        )

        let workspaceSlice = BotWorkspaceSlice(
            workspaceAccount: store.draft.key.account,
            snapshotTimeline: snapshotAnchorKey != nil ? snapshotController?.state : nil,
            writeBackEnabled: model.settings.docWriteBackEnabled,
            memoryTargets: {
                var targets: [MemoryNoteTarget] = []
                if let scope = store.currentScope, let id = scope.refId, id > 0 {
                    targets.append(MemoryNoteTarget(scope: scope.kind == .caseGroup ? .caseFile : .contract,
                                                     id: id, isTrusted: true))
                }
                return targets
            }(),
            onInspectorOpenChange: { inspectorOpen = $0 },
            onLoadFolderFile: { ownerKind, ownerId, subpath in
                try await store.fetchFolderFile(ownerKind: ownerKind, ownerId: ownerId, subpath: subpath)
            },
            onOpenCaseContext: {
                showCaseContext = true
                Task { @MainActor in await loadCaseNotes(store: store) }
            },
            onOpenInWeb: { path in model.openInWeb(path: path) },
            onRequestWriteBack: { draftText, scope in
                let ownerKind = scope?.kind == .caseGroup ? "case" : (scope?.kind == .contract ? "contract" : "")
                let ownerID = scope?.refId ?? 0
                openWriteConfirm(
                    request: WorkspaceWriteBackRequest(
                        ownerKind: ownerKind,
                        ownerID: ownerID,
                        subpath: "",
                        baseMtime: nil,
                        candidateVersion: nil,
                        adoptedCount: 0,
                        unadoptedCount: 0,
                        conflictCount: 0,
                        diffSummary: "未定位原文件与结构化修订片段。",
                        patches: [],
                        draftText: draftText
                    ),
                    store: store
                )
            },
            onRequestStructuredWriteBack: { request in
                openWriteConfirm(request: request, store: store)
            },
            onSnapshotAnchorChange: { anchor in bindSnapshotAnchor(anchor) },
            onTimelineRefresh: { Task { @MainActor in await snapshotController?.reload() } },
            onTimelineSelect: { seq in snapshotController?.select(seq) },
            onTimelineCompare: { seq in Task { @MainActor in await snapshotController?.compare(seq: seq) } },
            onTimelineRestore: { seq in Task { @MainActor in await snapshotController?.restore(seq: seq, confirmed: true) } },
            onPublishMemoryAsync: { draft in await publishMemoryNoteOutcome(draft, store: store) },
            onConfirmMemoryFactAsync: { draft in await confirmMemoryNoteOutcome(draft, store: store) },
            reopenTrigger: workspaceReopenRequest
        )

        let taskCenterSlice = BotTaskCenterSlice(
            windowToken: commandWindowToken,
            isActive: isActive,
            accountKey: accountKey,
            openTaskCenterTrigger: model.store === store ? model.requestedOpenTaskCenter : nil,
            tasks: model.taskMonitor?.tasks ?? [],
            backgroundById: model.taskMonitor?.background ?? [:],
            synthesisJobs: synthesisModel?.taskCenterRegistration.map { [$0] } ?? [],
            sessionScopes: taskCenterSessionScopes(store: store),
            wechatIntakeRecords: store.wechatIntakeRecords,
            wechatIntakeTotal: store.wechatIntakeTotal,
            isResyncing: model.taskMonitor?.isRefreshing ?? false,
            onOpenTaskCenter: { SessionWindowNotification.post(.fachuanOpenTaskCenter, windowToken: commandWindowToken) },
            onResync: { model.taskMonitor?.requestRefresh() },
            onCancel: cancelTaskWithReceipt,
            onAskAboutIntake: { record in
                if let contractId = record.contractId {
                    let scope = SessionScope(kind: .contract, refId: contractId, title: record.contractName)
                    store.startDraft(scope: scope)
                    store.setDraftText("请结合微信新来件「\(record.fileTitle)」核查关键条款风险与需要回复客户的要点。", for: store.draftOwner)
                    composerFocusTrigger = UUID()
                }
            },
            onOpenIntakeInWeb: { record in
                if let contractId = record.contractId {
                    model.openInWeb(path: "/contracts/\(contractId)")
                }
            }
        )

        let deadlineCaseId: Int? = {
            guard let scope = store.currentScope, scope.kind == .caseGroup, let id = scope.refId, id > 0 else { return nil }
            return id
        }()
        let retryDeadlines: (() -> Void)? = deadlineCaseId.map { caseId in
            { Task { @MainActor in await loadCaseDeadlines(store: store, caseId: caseId) } }
        }
        let deadlineSlice = CaseDeadlineSlice(
            caseId: caseDeadlinesCaseId,
            deadlines: caseDeadlines,
            isLoading: caseDeadlinesLoading,
            hasLoaded: caseDeadlinesLoaded,
            errorMessage: caseDeadlinesError,
            onRetry: retryDeadlines
        )

        let chatView = BotChatView(config: BotChatConfiguration(
            session: sessionSlice,
            conversation: conversationSlice,
            workspace: workspaceSlice,
            taskCenter: taskCenterSlice,
            input: BotComposerInput(store: store),
            windowRole: isSecondaryWindow ? .secondaryBot : .main,
            focusComposerTrigger: composerFocusTrigger,
            deadline: deadlineSlice
        ))
        .environment(\.sessionCommandContext, commandContext)
        // 隐私遮罩已上移到 AppRootView 根层（同时覆盖 Web / 认证页 / secondary-bot 窗口），此处不再叠局部 overlay。

        let withSheets = attachSheets(to: chatView, accountKey: accountKey)
        return attachLifecycle(
            to: withSheets,
            accountKey: accountKey,
            windowCommands: windowCommands,
            newDraft: newDraft
        )
    }

    @ViewBuilder
    private func attachSheets<Content: View>(to content: Content, accountKey: String) -> some View {
        content
        #if os(iOS)
        .sheet(isPresented: $showIOSSettings) {
            iOSSettingsView(settings: model.settings, model: model)
        }
        #endif
        .userActivity(
            HandoffCoordinator.viewSessionActivityType,
            isActive: isActive && store.currentSessionId != nil
        ) { activity in
            guard let sessionID = store.currentSessionId else { return }
            let title = store.sessions.first(where: { $0.sessionId == sessionID })?.title ?? ""
            HandoffCoordinator.configure(activity, sessionID: sessionID, accountID: accountKey, title: title)
        }
        .sheet(isPresented: $showCaseContext) {
            CaseContextSheet(
                title: store.currentScope?.title ?? "当前会话",
                notes: caseNotes,
                snapshotText: caseSnapshotText,
                isLoading: isLoadingCaseNotes,
                errorMessage: caseNotesError,
                onRefresh: { Task { @MainActor in await loadCaseNotes(store: store) } },
                onNewNote: {
                    let scope = store.currentScope
                    let target: MemoryNoteTarget? = scope.flatMap { s in
                        guard s.kind != .chat, let id = s.refId, id > 0 else { return nil }
                        return MemoryNoteTarget(scope: s.kind == .caseGroup ? .caseFile : .contract, id: id, isTrusted: true)
                    }
                    newNoteDraft = MemoryNoteDraft(content: "", target: target, sessionID: store.currentSessionId, kind: .inference, classification: .teamCaseNote)
                    newNoteRetainReason = nil
                    showNewNoteEditor = true
                },
                onConfirmFact: { note in
                    guard confirmingCaseNoteIDs.insert(note.id).inserted else { return }
                    Task { @MainActor in
                        defer { confirmingCaseNoteIDs.remove(note.id) }
                        await confirmMemoryNote(noteID: note.id, content: nil)
                        await loadCaseNotes(store: store)
                    }
                },
                onSupersede: { note in
                    let target: MemoryNoteTarget? = {
                        if let cid = note.caseId, cid > 0 { return MemoryNoteTarget(scope: .caseFile, id: cid, isTrusted: true) }
                        if let tid = note.contractId, tid > 0 { return MemoryNoteTarget(scope: .contract, id: tid, isTrusted: true) }
                        return nil
                    }()
                    newNoteDraft = MemoryNoteDraft(content: note.content, target: target, sessionID: store.currentSessionId, kind: .correction, supersedeID: note.id, classification: .teamCaseNote)
                    newNoteRetainReason = nil
                    showNewNoteEditor = true
                },
                confirmingNoteIDs: confirmingCaseNoteIDs
            )
            .sheet(isPresented: $showNewNoteEditor) {
                let targets: [MemoryNoteTarget] = {
                    guard let s = store.currentScope, s.kind != .chat, let id = s.refId, id > 0 else { return [] }
                    return [MemoryNoteTarget(scope: s.kind == .caseGroup ? .caseFile : .contract, id: id, isTrusted: true)]
                }()
                MemoryNoteEditorView(
                    draft: $newNoteDraft,
                    availableTargets: targets,
                    retainReason: newNoteRetainReason,
                    onPublish: { draft in
                        Task { @MainActor in
                            await publishMemoryNote(draft, store: store)
                            await loadCaseNotes(store: store)
                        }
                    },
                    onCancel: { showNewNoteEditor = false }
                )
                .frame(minWidth: 420, minHeight: 480)
            }
        }
        .sheet(isPresented: Binding(
            get: { writeConfirmModel != nil },
            set: { if !$0 { writeConfirmModel = nil } }
        )) {
            if let wm = writeConfirmModel {
                WriteConfirmView(
                    model: wm,
                    onConfirm: {
                        Task { @MainActor in await submitWriteBack(store: store) }
                    },
                    onCancel: { writeConfirmModel = nil },
                    onReopenWorkspace: {
                        Task { @MainActor in await reopenWorkspaceForVerification(store: store) }
                    }
                )
                .frame(minWidth: 440, minHeight: 380)
            }
        }
    }

    @ViewBuilder
    private func attachLifecycle<Content: View>(
        to content: Content,
        accountKey: String,
        windowCommands: FachuanWindowCommandHandler,
        newDraft: @escaping (SessionScope) -> Void
    ) -> some View {
        #if os(macOS)
        // 隐私遮罩（锁屏 / lockOnInactive 切后台 / 生物识别锁）任一成立即屏蔽 Spotlight 域，
        // 遮罩真正撤下才重建；iOS 切后台是 Spotlight 正常使用场景，不在此清索引。
        let spotlightShielded = model.biometricLock.shieldState(
            accountID: accountKey,
            sceneShielded: shouldShowPrivacyShield,
            deviceLocked: model.isMacScreenLocked
        ).isShielded
        #endif
        let base = content
            .background(WindowTokenAttachment(token: commandWindowToken))
            .focusedSceneValue(\.fachuanWindowCommands, isActive ? windowCommands : nil)
            .task {
                setupReviewModelsIfNeeded(store: store)
                async let o: Void = loadReviewOptionsIfNeeded()
                async let s: Void = store.loadSkills()
                async let u: Void = store.loadUsage(days: 30)
                async let b: Void = store.loadBots()
                async let w: Void = store.loadWeChatIntake(limit: 20)
                _ = await (o, s, u, b, w)
                syncReviewScope(store: store)
            }
            .task(id: deadlineLoadKey(store: store, accountKey: accountKey)) {
                await reloadCaseDeadlines(store: store)
            }
            .onDisappear {
                store.flushDrafts()
                model.removePresence(token: presenceToken)
            }
            .onChange(of: scenePhase) { _, phase in
                if phase != .active {
                    store.flushDrafts()
                    model.biometricLock.noteBackgrounded(enabled: model.settings.biometricLockEnabled)
                    // 先 flush 再驱逐：锁屏/切后台后内存不再驻留对称密钥，解锁时按需从 Keychain 重取。
                    model.evictSensitiveMemoryKeys()
                    #if os(iOS)
                    PushNotificationManager.shared.scheduleBackgroundRefresh()
                    #endif
                } else {
                    model.biometricLock.noteBecameActive(
                        enabled: model.settings.biometricLockEnabled,
                        timeoutMinutes: model.settings.biometricLockTimeoutMinutes
                    )
                }
                appActive = phase == .active
                model.updatePresence(token: presenceToken, windowVisible: windowVisible,
                                     appActive: appActive, botVisible: isActive)
            }
            #if os(macOS)
            .onChange(of: spotlightShielded) { _, shielded in
                model.setSpotlightPrivacyShielded(shielded, accountID: accountKey)
            }
            #endif
            .onChange(of: model.networkMonitor.effectivePath) { oldPath, newPath in
                if oldPath == .unsatisfied, newPath == .satisfied {
                    let pending = Self.hasPendingWork(store)
                    recoveredContext = NetworkRecoveredContext(hadPendingWork: pending)
                    recoveryHideTask?.cancel()
                    let hideDelay: Duration = pending ? .seconds(4) : .seconds(2)
                    recoveryHideTask = Task { @MainActor in
                        try? await Task.sleep(for: hideDelay)
                        guard !Task.isCancelled else { return }
                        recoveredContext = nil
                    }
                    // 恢复只做只读核对；不自动重发 POST。
                    Task { await readOnlyRecheck(store: store, owner: store.draftOwner) }
                } else if newPath == .unsatisfied {
                    recoveredContext = nil
                    recoveryHideTask?.cancel()
                }
            }
            .onChange(of: isActive) { _, active in
                botVisible = active
                model.updatePresence(token: presenceToken, windowVisible: windowVisible,
                                     appActive: appActive, botVisible: active)
                if active {
                    model.updateBotSelection(sessionId: store.currentSessionId, streaming: store.isStreaming || store.hasActiveRuns)
                    // 从 Web 标签切回 Bot：显式令牌让 Composer 异步拿回第一响应者。
                    composerFocusTrigger = UUID()
                    // 期限只读快照：切回 Bot 时重拉一次，反映 Web 上的改动。
                    Task { @MainActor in await reloadCaseDeadlines(store: store) }
                }
            }
            .onAppear {
                appActive = scenePhase == .active
                botVisible = isActive
                model.updatePresence(token: presenceToken, windowVisible: windowVisible,
                                     appActive: appActive, botVisible: isActive)
                model.updateBotSelection(sessionId: store.currentSessionId, streaming: store.isStreaming || store.hasActiveRuns)
                if model.store === store, model.requestedOpenTaskCenter != nil {
                    model.taskMonitor?.requestRefresh()
                }
                #if os(macOS)
                // 遮罩在视图出现前已生效（如冷启动时锁屏）则补一次屏蔽；已撤下则恢复重建。
                model.setSpotlightPrivacyShielded(spotlightShielded, accountID: accountKey)
                #endif
            }

        let liveActivityKey = "\(runningSessionIDs.count):\(pendingSessionIDs.count)"
        base
            #if os(iOS)
            .onChange(of: liveActivityKey) { _, _ in
                LiveActivityCoordinator.shared.sync(
                    runningCount: runningSessionIDs.count,
                    pendingApprovals: model.taskMonitor?.pending.entries.values.filter(\.isActionable).count ?? 0,
                    accountTag: String(accountKey.prefix(8))
                )
            }
            #endif
            .onChange(of: model.requestedOpenTaskCenter) { _, trigger in
                if model.store === store, trigger != nil {
                    model.taskMonitor?.requestRefresh()
                }
            }
            .onChange(of: store.currentSessionId) { _, id in
                model.updateBotSelection(sessionId: id, streaming: store.isStreaming || store.hasActiveRuns)
                syncReviewScope(store: store)
            }
            .onChange(of: store.isStreaming) { _, streaming in
                model.updateBotSelection(sessionId: store.currentSessionId, streaming: streaming || store.hasActiveRuns)
                if !streaming { syncReviewScope(store: store) }
            }
            .onChange(of: store.hasActiveRuns) { _, hasRuns in
                model.updateBotSelection(sessionId: store.currentSessionId, streaming: store.isStreaming || hasRuns)
            }
            .onChange(of: store.messages.count) { _, _ in
                syncReviewScope(store: store)
            }
            .onChange(of: store.messages.map(\.serverId)) { _, _ in
                // 历史刷新/user 主键回填会改变 serverId 而不改 count，需重新解析权威轮次。
                syncReviewScope(store: store)
            }
            .onChange(of: store.noMoreHistory) { _, _ in
                syncReviewScope(store: store)
            }
            .onChange(of: store.selectedAgents) { _, _ in
                syncReviewScope(store: store)
            }
            .onReceive(NotificationCenter.default.publisher(for: .fachuanNewSession)) { note in
                guard SessionWindowNotification.shouldHandle(notificationObject: note.object,
                                                             userInfo: note.userInfo,
                                                             windowToken: commandWindowToken,
                                                             isActive: isActive) else { return }
                newDraft(store.selectedScope)
            }
            .onReceive(NotificationCenter.default.publisher(for: .fachuanOpenTaskCenter)) { note in
                guard SessionWindowNotification.shouldHandle(notificationObject: note.object,
                                                             userInfo: note.userInfo,
                                                             windowToken: commandWindowToken,
                                                             isActive: isActive) else { return }
                model.taskMonitor?.requestRefresh()
            }
    }

    private var shouldShowPrivacyShield: Bool {
        #if os(macOS)
        return model.isMacScreenLocked || (model.settings.lockOnInactive && scenePhase != .active)
        #else
        return scenePhase != .active
        #endif
    }

    @MainActor
    private func loadCaseNotes(store: CopilotStore) async {
        guard let api = model.memoryNoteAPI else { return }
        let scope = store.currentScope
        let contractId = scope?.kind == .contract ? scope?.refId : nil
        let caseId = scope?.kind == .caseGroup ? scope?.refId : nil
        isLoadingCaseNotes = true
        caseNotesError = nil
        do {
            async let list = api.listNotes(contractId: contractId, caseId: caseId, limit: 50, offset: 0)
            async let snap = api.fetchSnapshot(sessionId: store.currentSessionId)
            caseNotes = try await list
            caseSnapshotText = (try? await snap) ?? ""
            isLoadingCaseNotes = false
        } catch {
            caseNotesError = error.localizedDescription
            isLoadingCaseNotes = false
        }
    }

    private func deadlineLoadKey(store: CopilotStore, accountKey: String) -> String {
        guard let scope = store.currentScope, scope.kind == .caseGroup, let id = scope.refId, id > 0 else {
            return "\(accountKey):none"
        }
        return "\(accountKey):case:\(id)"
    }

    /// 仅在案件会话（`scope.kind == .caseGroup`）加载；其它范围清空，不显示预警条。
    @MainActor
    private func reloadCaseDeadlines(store: CopilotStore) async {
        guard let scope = store.currentScope, scope.kind == .caseGroup, let caseId = scope.refId, caseId > 0 else {
            caseDeadlines = []
            caseDeadlinesCaseId = nil
            caseDeadlinesLoading = false
            caseDeadlinesLoaded = false
            caseDeadlinesError = nil
            return
        }
        await loadCaseDeadlines(store: store, caseId: caseId)
    }

    @MainActor
    private func loadCaseDeadlines(store: CopilotStore, caseId: Int) async {
        guard let api = model.reminderAPI else {
            // API 未接线（未登录 / 登出）：不展示空壳预警条。
            caseDeadlines = []
            caseDeadlinesCaseId = nil
            caseDeadlinesLoading = false
            caseDeadlinesLoaded = false
            caseDeadlinesError = nil
            return
        }
        // 切到新案件时先清空旧案数据，避免上一案期限在新案加载期间闪现。
        let sameCase = caseDeadlinesCaseId == caseId
        caseDeadlinesCaseId = caseId
        if !sameCase {
            caseDeadlines = []
            caseDeadlinesLoaded = false
        }
        caseDeadlinesLoading = true
        caseDeadlinesError = nil
        do {
            let wires = try await api.listCaseReminders(caseId: caseId)
            guard !Task.isCancelled else { return }
            // 切走案件后丢弃迟到响应，避免上一案期限串到本案。
            guard store.currentScope?.kind == .caseGroup, store.currentScope?.refId == caseId else { return }
            caseDeadlines = CaseDeadlineBuilder.makeDeadlines(from: wires, now: Date())
            caseDeadlinesLoaded = true
            caseDeadlinesLoading = false
        } catch {
            guard !Task.isCancelled else { return }
            guard store.currentScope?.kind == .caseGroup, store.currentScope?.refId == caseId else { return }
            caseDeadlines = []
            caseDeadlinesLoaded = true
            caseDeadlinesLoading = false
            caseDeadlinesError = error.localizedDescription
        }
    }

    private func retainReason(for draft: MemoryNoteDraft) -> MemoryNoteRetainReason? {
        if draft.classification == .sessionTemporary { return .sessionOnlyNotPublishable }
        if draft.isContentEmpty { return .emptyContent }
        if draft.isContentTooLong { return .contentTooLong }
        if draft.classification.requiresTrustedTarget {
            guard let target = draft.target else { return .missingTarget }
            if !target.isValid { return .untrustedTarget }
        }
        return nil
    }

    @MainActor
    private func publishMemoryNoteOutcome(_ draft: MemoryNoteDraft, store: CopilotStore) async -> MemoryNotePublishOutcome {
        guard let api = model.memoryNoteAPI else {
            return .retained(draft: draft, reason: .permissionDenied)
        }
        if let reason = retainReason(for: draft) {
            return .retained(draft: draft, reason: reason)
        }
        let target = draft.target
        let request = ProjectNoteRequest(
            content: draft.trimmedContent,
            contractId: target?.scope == .contract ? target?.id : nil,
            caseId: target?.scope == .caseFile ? target?.id : nil,
            sessionId: store.currentSessionId,
            kind: draft.kind.wireKind,
            supersedeId: draft.supersedeID
        )
        do {
            let wire = try await api.writeProjectNote(request)
            newNoteRetainReason = nil
            caseNotesError = nil
            if showCaseContext {
                await loadCaseNotes(store: store)
            }
            return .published(note: wire.toMemoryNote(), superseded: nil)
        } catch {
            let reason = MemoryNoteHTTPFailure.retainReason(for: error)
            caseNotesError = "发布失败，草稿已保留：\(error.localizedDescription)"
            store.errorMessage = "发布笔记失败，草稿已保留：\(error.localizedDescription)"
            return .retained(draft: draft, reason: reason)
        }
    }

    @MainActor
    private func publishMemoryNote(_ draft: MemoryNoteDraft, store: CopilotStore) async {
        let outcome = await publishMemoryNoteOutcome(draft, store: store)
        switch outcome {
        case .published:
            newNoteRetainReason = nil
            showNewNoteEditor = false
        case .retained(_, let reason):
            newNoteRetainReason = reason
        }
    }

    @MainActor
    private func confirmMemoryNoteOutcome(_ draft: MemoryNoteDraft, store: CopilotStore) async -> MemoryNoteConfirmOutcome {
        guard let api = model.memoryNoteAPI else {
            return .retained(draft: draft, reason: .permissionDenied)
        }
        guard let noteID = draft.existingNoteID?.trimmingCharacters(in: .whitespacesAndNewlines), !noteID.isEmpty else {
            return .retained(draft: draft, reason: .noteNotFound)
        }
        if draft.isContentEmpty { return .retained(draft: draft, reason: .emptyContent) }
        if draft.isContentTooLong { return .retained(draft: draft, reason: .contentTooLong) }
        do {
            let wire = try await api.confirmProjectNote(memoryId: noteID, request: NoteConfirmRequest(content: draft.trimmedContent))
            if showCaseContext {
                await loadCaseNotes(store: store)
            }
            return .confirmed(wire.toMemoryNote())
        } catch {
            let reason = MemoryNoteHTTPFailure.retainReason(for: error)
            caseNotesError = "确认项目事实失败：\(error.localizedDescription)"
            return .retained(draft: draft, reason: reason)
        }
    }

    @MainActor
    private func confirmMemoryNote(noteID: String, content: String?) async {
        guard let api = model.memoryNoteAPI else { return }
        do {
            _ = try await api.confirmProjectNote(memoryId: noteID, request: NoteConfirmRequest(content: content))
        } catch {
            caseNotesError = "确认项目事实失败：\(error.localizedDescription)"
        }
    }

    private func openWriteConfirm(request: WorkspaceWriteBackRequest, store: CopilotStore) {
        let token = UUID()
        writePreflightToken = token
        pendingWritePatches = request.patches
        let formatSupported = request.subpath.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || request.isDocx
        let preflight = WritePreflight(
            ownerKind: request.ownerKind,
            ownerID: request.ownerID,
            subpath: request.subpath,
            baseMtime: request.baseMtime,
            candidateVersion: request.candidateVersion,
            adoptedCount: request.adoptedCount,
            unadoptedCount: request.unadoptedCount,
            conflictCount: request.conflictCount,
            mirrorToCanvas: false,
            hasCanvasHolder: false,
            formatSupported: formatSupported
        )
        let settings = DocWriteSettings(writeBackEnabled: model.settings.docWriteBackEnabled)
        writeConfirmModel = WriteConfirmModel(
            preflight: preflight,
            settings: settings,
            diffSummary: request.diffSummary,
            canRestore: preflight.hasFileAnchor && request.baseMtime != nil
        )
        if request.baseMtime == nil, preflight.hasFileAnchor {
            Task { @MainActor in
                await resolveFolderBaseMtimeIfNeeded(
                    token: token,
                    ownerKind: request.ownerKind,
                    ownerID: request.ownerID,
                    subpath: request.subpath,
                    store: store
                )
            }
        }
    }

    @MainActor
    private func resolveFolderBaseMtimeIfNeeded(
        token: UUID,
        ownerKind: String,
        ownerID: Int,
        subpath: String,
        store: CopilotStore
    ) async {
        let scopeKind: SessionScope.Kind = ownerKind == "case" ? .caseGroup : .contract
        let scope = SessionScope(kind: scopeKind, refId: ownerID)
        let parts = subpath.split(separator: "/")
        let parentDir = parts.count > 1 ? parts.dropLast().joined(separator: "/") : ""
        guard let entries = await store.loadFolderEntries(scope: scope, subpath: parentDir),
              writePreflightToken == token,
              var current = writeConfirmModel else { return }
        if let entry = entries.files.first(where: { $0.subpath == subpath || $0.name == parts.last.map(String.init) }),
           let mtime = DocWriteTimestampParser.parseEpochSeconds(entry.modifiedAt) {
            current.preflight.baseMtime = mtime
            current.originalVersion = "基准 \(entry.modifiedAt)"
            current.canRestore = true
            writeConfirmModel = current
        }
    }

    @MainActor
    private func submitWriteBack(store: CopilotStore) async {
        guard let wm = writeConfirmModel, wm.canConfirm,
              !pendingWritePatches.isEmpty,
              let api = model.docWorkspaceAPI else { return }
        var updating = wm
        updating.isSubmitting = true
        writeConfirmModel = updating
        do {
            let response: DocApplyResponse
            let httpStatus: Int?
            if pendingWritePatches.count == 1, let patch = pendingWritePatches.first {
                let result = try await api.applySpanWithStatus(DocApplySpanRequest(
                    kind: wm.preflight.ownerKind,
                    ownerId: wm.preflight.ownerID,
                    subpath: wm.preflight.subpath,
                    selection: patch.selection,
                    suggested: patch.suggested,
                    baseMtime: wm.preflight.baseMtime
                ))
                response = result.response
                httpStatus = result.httpStatus
            } else {
                let result = try await api.applyBatchWithStatus(DocApplyBatchRequest(
                    kind: wm.preflight.ownerKind,
                    ownerId: wm.preflight.ownerID,
                    subpath: wm.preflight.subpath,
                    patches: pendingWritePatches,
                    baseMtime: wm.preflight.baseMtime
                ))
                response = result.response
                httpStatus = result.httpStatus
            }
            // httpStatus 从成功响应的 HTTPURLResponse 补传；仅作辅助，不参与成功判定。
            let receipt = WriteReceipt(response: response, httpStatus: httpStatus)
            let outcome = WriteReceiptInterpreter.interpret(receipt)
            if outcome == .written {
                writeConfirmModel = nil
                pendingWritePatches = []
                await snapshotController?.reload()
            } else {
                // 落盘成功但要求重放画布（awaitingEditor）也不得再次提交同一批修订；
                // 其余（仅画布 / 待核对 / 失败）同样保留面板并展示真实回执，
                // 同时锁住确认键，避免盲重发。
                writeConfirmModel = lockedWriteConfirm(after: wm, notice: outcome.message, receipt: receipt)
                if outcome.isDiskWriteConfirmed {
                    pendingWritePatches = []
                    await snapshotController?.reload()
                }
            }
        } catch {
            // 结果未知（超时 / 断网 / 409 冲突）：不允许直接再点确认造成第二次写入，
            // 必须关闭面板重新从成果区发起并经服务端版本校验。
            let notice = "写回请求失败：\(error.localizedDescription)。为避免重复写入，请重新打开成果区核对后再提交。"
            let httpStatus: Int?
            if let apiError = error as? FachuanAPIError,
               case .http(let status, _) = apiError {
                httpStatus = status
            } else {
                httpStatus = nil
            }
            let clientReceipt = WriteReceipt(
                applied: false,
                mode: "",
                wroteDisk: false,
                mirrorToCanvas: false,
                reason: error.localizedDescription,
                httpStatus: httpStatus
            )
            writeConfirmModel = lockedWriteConfirm(
                after: wm,
                notice: notice,
                receipt: clientReceipt,
                receiptIsClientOnly: true
            )
            // lane1（W31-02）: 不给 store.errorMessage 重复写（面板内 outcomeNotice 已展示同一句）
        }
    }

    private func lockedWriteConfirm(
        after wm: WriteConfirmModel,
        notice: String,
        receipt: WriteReceipt? = nil,
        receiptIsClientOnly: Bool = false
    ) -> WriteConfirmModel {
        var locked = wm
        locked.isSubmitting = false
        locked.outcomeNotice = notice
        locked.requiresReopen = true
        locked.receipt = receipt
        locked.receiptIsClientOnly = receiptIsClientOnly
        return locked
    }

    /// C5：写回受阻后的唯一出路：关面板 → 清错误横幅 → 刷新时间线 → 重新打开成果区定位到该文件锚点。
    @MainActor
    private func reopenWorkspaceForVerification(store: CopilotStore) async {
        guard !isReopeningWorkspace else { return }
        isReopeningWorkspace = true
        defer { isReopeningWorkspace = false }
        let preflight = writeConfirmModel?.preflight
        writeConfirmModel = nil
        pendingWritePatches = []
        store.dismissError()
        await snapshotController?.reload()
        guard let preflight, preflight.hasFileAnchor else { return }
        let normalizedKind = preflight.ownerKind.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard let ownerKind = WorkspaceOwnerKind(rawValue: normalizedKind) else { return }
        workspaceReopenRequest = WorkspaceReopenRequest(
            ownerKind: ownerKind.rawValue,
            ownerID: preflight.ownerID,
            subpath: preflight.subpath
        )
    }

    @MainActor
    private func bindSnapshotAnchor(_ anchor: (ownerKind: String, ownerId: Int, subpath: String)?) {
        guard let anchor, let api = model.docWorkspaceAPI else {
            snapshotAnchorKey = nil
            snapshotController?.reset()
            return
        }
        let key = "\(anchor.ownerKind):\(anchor.ownerId):\(anchor.subpath)"
        if snapshotController == nil {
            snapshotController = SnapshotTimelineController(api: api)
        }
        guard snapshotAnchorKey != key else { return }
        snapshotAnchorKey = key
        let controller = snapshotController
        Task { @MainActor in
            await controller?.bind(kind: anchor.ownerKind, ownerId: anchor.ownerId, subpath: anchor.subpath)
        }
    }

    @MainActor
    private func setupReviewModelsIfNeeded(store: CopilotStore) {
        if snapshotController == nil, let docAPI = model.docWorkspaceAPI {
            snapshotController = SnapshotTimelineController(api: docAPI)
        }
        guard let api = model.reviewSynthesisAPI else { return }
        let apiID = ObjectIdentifier(model)
        if reviewApiBoundID == apiID, reviewModel != nil, synthesisModel != nil, adoptionModel != nil { return }
        reviewApiBoundID = apiID
        let rm = ReviewModel(api: api)
        let sm = SynthesisJobModel(
            api: api,
            kind: store.selectedBackend ?? "pi",
            model: store.selectedModel ?? ""
        )
        let am = AdoptionModel(api: api)
        let monitor = model.taskMonitor
        sm.onTaskCenterRegister = { [weak monitor] _ in
            monitor?.requestRefresh()
        }
        sm.onReviewReloadRequested = { [weak rm, weak am] _ in
            Task { @MainActor in
                await rm?.loadReview()
                if let revId = rm?.result?.reviewId {
                    await am?.load(reviewId: revId)
                }
            }
        }
        reviewModel = rm
        synthesisModel = sm
        adoptionModel = am
    }

    @MainActor
    private func loadReviewOptionsIfNeeded() async {
        guard let rm = reviewModel, rm.options == nil, !rm.isLoadingOptions else { return }
        await rm.loadOptions()
    }

    private func currentReviewScopeResolution(store: CopilotStore) -> ReviewScopeResolution {
        let sessionId = store.currentSessionId ?? ""
        // 与 Web `AnswerGroupView` 同口径：已翻到顶或总量不足一页（<200）才视为完整窗口。
        // 新建会话首轮落库前 noMoreHistory 恒为 false，旧判断会把每一轮都误阻断。
        let windowComplete = (store.noMoreHistory || store.messages.count < 200)
            && !store.isLoadingHistory && !store.isStreaming
        let mapping = ReviewTurnMapping.fromCompleteTranscript(
            sessionId: sessionId,
            messages: store.messages,
            windowComplete: windowComplete
        )
        // 取最后一条非本地副本的用户提问；若它尚未落库（serverId 为空），保持 0 →
        // 显式阻断，绝不回退到上一条旧提问的轮次静默展示旧评审。
        let lastUser = store.messages.last(where: { $0.role == .user && !$0.isLocalCopy })
        let lastUserMsgId = lastUser?.serverId ?? 0
        let fallbackKinds = store.selectedAgents.isEmpty
            ? (store.selectedBackend.map { [$0] } ?? [])
            : store.selectedAgents.map(\.kind)
        let lanes = lastUserMsgId > 0
            ? ReviewTurnMapping.lanesForTurn(
                userMessageId: lastUserMsgId,
                in: store.messages,
                defaultKind: store.selectedBackend,
                fallbackKinds: fallbackKinds
            )
            : (lastUser != nil
                ? ReviewTurnMapping.lanesForLastTurn(
                    in: store.messages,
                    defaultKind: store.selectedBackend,
                    fallbackKinds: fallbackKinds
                )
                : fallbackKinds)
        // 权威映射优先（用户消息均带 serverId）；刚发完一轮的本地 user 气泡还没有
        // serverId 时，完整窗口下用「第几条 user 消息」补出服务端轮次，避免每轮新会话
        // 都被误阻断（与 Web `AnswerGroupView` 的 reviewTurnOf 同口径）。
        let mappedTurn = lastUserMsgId > 0 ? mapping?.turn(sessionId: sessionId, userMessageId: lastUserMsgId) : nil
        let turn = mappedTurn ?? ReviewTurnMapping.completeTranscriptTurn(
            messages: store.messages,
            windowComplete: windowComplete
        )
        return ReviewScopeResolver.resolve(
            sessionId: sessionId,
            turn: turn,
            userMessageId: lastUserMsgId > 0 ? lastUserMsgId : nil,
            agents: lanes,
            maxLanes: reviewModel?.options?.maxLanes
        )
    }

    @MainActor
    private func syncReviewScope(store: CopilotStore) {
        guard let rm = reviewModel, let sm = synthesisModel, let am = adoptionModel else { return }
        let resolution = currentReviewScopeResolution(store: store)
        let changed = rm.scope != resolution.scope || rm.scopeBlockedReason != resolution.blockedReason
        guard changed else { return }
        rm.updateScope(resolution)
        sm.updateScope(resolution)
        am.reset()
        adoptionNoteDraft = ""
        guard resolution.scope != nil else { return }
        Task { @MainActor in
            if rm.options == nil && !rm.isLoadingOptions {
                await rm.loadOptions()
            }
            await rm.loadReview()
            if let revId = rm.result?.reviewId {
                await am.load(reviewId: revId)
            }
            await sm.restore()
        }
    }

    private func liveReviewSynthesisView(store: CopilotStore) -> ReviewSynthesisView? {
        guard model.reviewSynthesisAPI != nil else { return nil }
        let rm = reviewModel
        let sm = synthesisModel
        let am = adoptionModel
        let resolution = currentReviewScopeResolution(store: store)
        let availableKinds = store.backends.filter(\.available).map(\.kind)
        return ReviewSynthesisView(
            scope: resolution.scope,
            scopeBlockedReason: resolution.blockedReason,
            options: rm?.options,
            optionsError: rm?.optionsError,
            review: rm?.presentation,
            reviewError: rm?.errorMessage,
            reviewIsRunning: rm?.isRunning ?? false,
            synthesisJob: sm?.jobPresentation,
            synthesis: sm?.synthesis,
            synthesisError: sm?.errorMessage,
            submissionNotice: sm?.submissionNotice,
            synthesisBlockedReason: sm?.blockedReason ?? resolution.blockedReason?.displayText,
            isSubmittingSynthesis: sm?.isSubmitting ?? false,
            isCancellingSynthesis: sm?.isCancelling ?? false,
            withReview: sm?.withReview ?? true,
            selectedKind: sm?.kind ?? (store.selectedBackend ?? "pi"),
            availableKinds: availableKinds.isEmpty ? ["pi"] : availableKinds,
            selectedModel: sm?.model ?? (store.selectedModel ?? ""),
            availableModels: store.backends.first(where: { $0.kind == (sm?.kind ?? store.selectedBackend) })?.models,
            adoption: am?.presentation,
            adoptionNote: adoptionNoteDraft,
            adoptionIsSubmitting: am?.isSubmitting ?? false,
            adoptionError: am?.errorMessage,
            canRunReview: rm?.canRunReview ?? false,
            onRunReview: rm.map { rModel in
                {
                    Task { @MainActor in
                        await rModel.runReview()
                        if let revId = rModel.result?.reviewId {
                            await adoptionModel?.load(reviewId: revId)
                        }
                    }
                }
            },
            onSubmitSynthesis: sm.map { model in { Task { @MainActor in await model.submit() } } },
            onCancelSynthesis: sm.map { model in { Task { @MainActor in await model.cancel() } } },
            onToggleReview: sm.map { model in { flag in model.withReview = flag } },
            onSelectKind: sm.map { model in { kind in model.kind = kind } },
            onSelectModel: sm.map { model in { value in model.model = value } },
            onAdoptLane: am.map { aModel in
                { lane in
                    Task { @MainActor in
                        if aModel.reviewId == nil, let revId = rm?.result?.reviewId {
                            await aModel.load(reviewId: revId)
                        }
                        await aModel.adopt(lane: lane, merged: false, note: adoptionNoteDraft)
                    }
                }
            },
            onAdoptMerged: am.map { aModel in
                {
                    Task { @MainActor in
                        if aModel.reviewId == nil, let revId = rm?.result?.reviewId {
                            await aModel.load(reviewId: revId)
                        }
                        await aModel.adopt(lane: nil, merged: true, note: adoptionNoteDraft)
                    }
                }
            },
            onAdoptionNoteChange: { adoptionNoteDraft = $0 }
        )
    }

    private static func precedingUserQuestion(for message: CopilotMessage, in messages: [CopilotMessage]) -> String? {
        guard let index = messages.firstIndex(where: { $0.id == message.id }) else { return nil }
        for candidate in messages[..<index].reversed() where candidate.role == .user {
            let text = MessageActions.stripHiddenBlocks(candidate.content)
                .trimmingCharacters(in: .whitespacesAndNewlines)
            if !text.isEmpty { return text }
        }
        return nil
    }

    /// `@` 引用候选：当前业务范围内的绑定文件夹文件/子目录 + 案件/合同（全局搜索）。
    @MainActor
    private static func mentionCandidates(for query: String, store: CopilotStore, owner: DraftOwner) async -> [MentionCandidate] {
        guard store.draftOwner == owner, store.isScopeConfirmed, !Task.isCancelled else { return [] }
        var out: [MentionCandidate] = []
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        if let scope = store.currentScope, let refId = scope.refId, scope.kind != .chat {
            let ownerKind = scope.kind == .caseGroup ? "case" : "contract"
            let rows = await store.loadScopeFolderRows(scope: scope)
            for file in rows where trimmed.isEmpty || file.name.localizedCaseInsensitiveContains(trimmed) {
                out.append(MentionCandidate(
                    kind: "document", label: file.name, sublabel: file.subpath,
                    subpath: file.subpath, ownerKind: ownerKind, ownerId: refId
                ))
            }
        }
        guard store.draftOwner == owner, !Task.isCancelled else { return [] }
        if !trimmed.isEmpty {
            out.append(contentsOf: await store.globalSearchCandidates(query: trimmed))
        }
        guard store.draftOwner == owner, !Task.isCancelled else { return [] }
        return Array(out.prefix(20))
    }

    private static func errorDetailText(_ store: CopilotStore) -> String? {
        guard let detail = store.lastErrorDetail, !detail.isEmpty else { return nil }
        if let retry = detail["retry_after"]?.intValue { return "请等待 \(retry) 秒后重试" }
        if let code = store.lastErrorCode, !code.isEmpty { return code }
        return nil
    }
}

#if os(macOS)
@MainActor
private var fachuanWindowTokenAssociationKey: UInt8 = 0

extension NSWindow {
    /// 当前窗口的 Bot 命令令牌：供 `FachuanCommands` 在 FocusedValue 不可用时按窗口兜底。
    var fachuanWindowToken: UUID? {
        get {
            (objc_getAssociatedObject(self, &fachuanWindowTokenAssociationKey) as? String)
                .flatMap(UUID.init(uuidString:))
        }
        set {
            objc_setAssociatedObject(self, &fachuanWindowTokenAssociationKey,
                                     newValue?.uuidString, .OBJC_ASSOCIATION_RETAIN_NONATOMIC)
        }
    }
}

/// 把当前 Bot 窗口令牌挂到所在 `NSWindow` 上（不改窗口 identifier，避免干扰系统状态恢复）。
private struct WindowTokenAttachment: NSViewRepresentable {
    let token: UUID

    func makeNSView(context: Context) -> TokenView {
        let view = TokenView(frame: .zero)
        view.token = token
        return view
    }

    func updateNSView(_ nsView: TokenView, context: Context) {
        nsView.token = token
        nsView.attach()
    }

    static func dismantleNSView(_ nsView: TokenView, coordinator: ()) {
        nsView.detach()
    }

    final class TokenView: NSView {
        var token: UUID?

        override init(frame frameRect: NSRect) {
            super.init(frame: frameRect)
        }

        required init?(coder: NSCoder) {
            fatalError("init(coder:) has not been implemented")
        }

        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            attach()
        }

        func attach() {
            guard let token, let window else { return }
            window.fachuanWindowToken = token
        }

        func detach() {
            guard let token, let window, window.fachuanWindowToken == token else { return }
            window.fachuanWindowToken = nil
        }
    }
}
#else
private struct WindowTokenAttachment: View {
    let token: UUID
    var body: some View { EmptyView() }
}
#endif
