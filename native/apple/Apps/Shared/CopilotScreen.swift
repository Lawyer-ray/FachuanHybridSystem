import SwiftUI
import FachuanKit
import FachuanKitUI

/// 原生 Bot 会话页：把 `CopilotStore` 的状态绑到 `BotChatView`。
struct CopilotScreen: View {
    let model: AppModel
    let store: CopilotStore
    let isActive: Bool
    /// 主窗 / 「独立办案窗口」：三栏偏好持久化按窗口角色分键（W23-03）。
    let isSecondaryWindow: Bool
    let onOpenSettings: (() -> Void)?
    @Environment(\.scenePhase) var scenePhase
    @Environment(\.isEnabled) var isEnabled
    @State var presenceToken = UUID()
    @State var commandWindowToken = UUID()
    /// 显式聚焦令牌：只由「新建会话 / 切回 Bot 标签」递增，由 BotChatView 转交 Composer 异步消费。
    @State var composerFocusTrigger: UUID?
    @State var windowVisible = true
    @State var appActive = true
    @State var botVisible = true
    /// 成果区当前是否打开（由 `BotChatView` 通过 `onInspectorOpenChange` 回传，驱动菜单标题）。
    @State var inspectorOpen = false
    // D3 本案上下文与团队笔记
    @State var showCaseContext = false
    @State var caseNotes: [MemoryNoteWire] = []
    @State var caseSnapshotText = ""
    @State var isLoadingCaseNotes = false
    @State var caseNotesError: String?
    @State var showNewNoteEditor = false
    @State var newNoteDraft = MemoryNoteDraft()
    @State var newNoteRetainReason: MemoryNoteRetainReason?
    @State var confirmingCaseNoteIDs: Set<String> = []
    // W26-12 本案期限预警条（只读，仅案件直挂提醒）
    @State var caseDeadlines: [CaseDeadline] = []
    @State var caseDeadlinesCaseId: Int?
    @State var caseDeadlinesLoading = false
    @State var caseDeadlinesLoaded = false
    @State var caseDeadlinesError: String?
    // C5 受控写回确认面板（写回默认关闭）
    @State var writeConfirmModel: WriteConfirmModel?
    @State var pendingWritePatches: [DocApplyBatchRequest.Patch] = []
    @State var writePreflightToken = UUID()
    // C6 文档快照时间线控制器（成果区打开可信文件锚点时自动绑定）
    @State var snapshotController: SnapshotTimelineController?
    @State var snapshotAnchorKey: String?
    // C5：写回受阻后的「重新打开成果区核对」触发器与防连点状态
    @State var workspaceReopenRequest: WorkspaceReopenRequest?
    @State var isReopeningWorkspace = false
    // D2 评审与综合 live 模型
    @State var reviewModel: ReviewModel?
    @State var synthesisModel: SynthesisJobModel?
    @State var adoptionModel: AdoptionModel?
    @State var adoptionNoteDraft = ""
    @State var reviewApiBoundID: ObjectIdentifier?
    /// 网络横幅收起凭据（按 kind + 离线 epoch）：下次进入离线或切换横幅类型自动重新出现。
    @State var dismissedNetworkStatus: NetworkStatusDismissal?
    /// 离线→在线恢复瞬间的确认态（有未决 4s / 无未决 2s 自动隐藏）。
    @State var recoveredContext: NetworkRecoveredContext?
    @State var recoveryHideTask: Task<Void, Never>?
    // QUALITY §0 #5 投影缓存：把每 body 的 sessionStatusIDs 全量扫描与 review 范围解析收敛到输入变化时。
    @State var statusCache = SessionStatusCache()
    @State var reviewResolutionCache = ReviewResolutionCache()
    #if os(iOS)
    @State var showIOSSettings = false
    #elseif os(macOS)
    @Environment(\.openSettings) var openSettings
    #endif

    var body: some View {
        let owner = store.draftOwner
        let epoch = owner.selection
        // 同一 body 内只读一次快照（`store.messages` 每次 getter 都会重跑 `resolvedMessages()` 拷贝）。
        let messages = store.messages
        let sessions = store.sessions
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
        let statusKey = sessionStatusKey(store: store, sessions: sessions)
        let statusIDs = sessionStatusSnapshot(store: store, key: statusKey)
        // 评审范围缓存只在已接线评审 API 时启用（与 `liveReviewSynthesisView` 的早退条件同口径），
        // 未接线时不额外扫消息构造键。
        let reviewKey: ReviewResolutionKey? = model.reviewSynthesisAPI != nil
            ? currentReviewScopeResolutionKey(store: store, messages: messages)
            : nil
        let commandContext = SessionCommandContext(
            windowToken: commandWindowToken,
            isActive: isActive,
            accountKey: accountKey,
            pendingSessionIds: statusIDs.pending,
            runningSessionIds: statusIDs.running,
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
            sessions: sessions,
            currentSessionId: store.currentSessionId,
            scopeOptions: store.scopeOptions,
            selectedScope: store.selectedScope,
            currentScope: store.currentScope,
            userName: model.user?.realName?.isEmpty == false ? model.user?.realName : model.user?.username,
            pendingSessionIds: statusIDs.pending,
            runningSessionIds: statusIDs.running,
            usageSummary: store.usage,
            bots: store.bots,
            onSelectSession: { id in store.beginSelection(id) },
            onNewSession: newDraft,
            onDeleteSession: { id in Task { await store.deleteSession(id) } },
            onRenameSession: { id, title in Task { await store.renameSession(id: id, title: title) } },
            onSelectScope: newDraft,
            onLogout: { Task { if model.isOwnedStore(store) { await model.logout() } } },
            onSelectBot: { bot in
                // P2-6：专业 Bot 是「下一个新会话交给谁」（与 Web `use-recipient.pick` 同口径）。
                // `bot_id` 只在 POST /agent/sessions 建会话时生效，不能给已建会话换人：
                // 1) 本轮流式中/建会话中不切收件人（给出提示，等本轮结束再选）；
                // 2) 已停在某会话或选的是带业务范围的 Bot → 开新本地稿（旧会话保留在历史）；
                // 3) 记录 `store.selectedBotId`，首轮建会话时带给后端，服务端据此落 agent/model、
                //    注入 Bot 技能清单/instructions 并确定审批档位。
                guard !store.isStreaming, !store.isSubmitting, !store.isCreatingSession else {
                    store.errorMessage = "请等本轮结束再切换专业 Bot"
                    return
                }
                store.selectBackend(bot.agentKind)
                if !bot.model.isEmpty { store.selectedModel = bot.model }
                let plan = Self.botSelectionPlan(
                    bot: bot, currentSessionId: store.currentSessionId, selectedScope: store.selectedScope
                )
                if let draftScope = plan.startDraftScope {
                    store.startDraft(scope: draftScope)
                }
                // 必须在 startDraft 之后写：startDraft 会把收件人槽清回「不指定」。
                store.selectedBotId = plan.botId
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
            messages: messages,
            isStreaming: store.isStreaming,
            isLoadingHistory: store.isLoadingHistory,
            hasOlder: store.hasOlderHistory,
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
            hasSession: store.currentSessionId != nil && !messages.isEmpty,
            background: model.taskMonitor?.background(for: store.currentSessionId) ?? store.background,
            uiActionBanner: store.uiActionBanner,
            uiActionPath: store.uiActionPath,
            errorMessage: model.taskMonitor?.actionMessage ?? store.errorMessage,
            lastErrorDetail: Self.errorDetailText(store),
            quoteReplacement: store.pendingQuoteReplacement,
            turnOutputTokens: store.turnOutputTokens,
            turnInputTokens: store.turnInputTokens,
            reviewSynthesis: liveReviewSynthesisView(store: store, messages: messages, key: reviewKey),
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
            mcp: BotMcpSlice(
                overview: store.mcpOverview,
                globalApprovalMode: store.globalApprovalMode,
                onRefresh: {
                    await store.loadMcpServers()
                    await store.loadGlobalApprovalMode()
                },
                onCreate: { payload in try await store.createMcpServer(payload) },
                onUpdate: { id, payload in try await store.updateMcpServer(id: id, payload) },
                onToggle: { id, enabled in try await store.toggleMcpServer(id: id, enabled: enabled) },
                onProbe: { id in try await store.probeMcpServer(id: id) },
                onDelete: { id in try await store.deleteMcpServer(id: id) },
                onSetGlobalApprovalMode: { mode in try await store.setGlobalApprovalMode(mode) }
            ),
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
            onDownloadAttachment: { sessionId, attachmentId in
                // 不新增 CopilotStore 方法（不属本任务文件所有权）：用同一份 LoginCredentials /
                // URLSession / NetworkMonitor 组装 LiveCopilotAPI，401 单飞刷新仍走 AuthManager。
                // 凭据已失（退登/换号）时直接拒，不借旧代次凭据发请求。
                guard let apiURL = model.apiURL, let credentials = model.credentials else {
                    throw FachuanAPIError.unauthorized
                }
                let api = LiveCopilotAPI(
                    baseURL: apiURL,
                    tokenStore: credentials,
                    session: model.session,
                    monitor: model.networkMonitor
                )
                return try await api.downloadAttachment(sessionId: sessionId, attachmentId: attachmentId)
            },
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
                let original = Self.precedingUserQuestion(for: message, in: messages)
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
            onCrossDeviceDismiss: { model.taskMonitor?.clearPeerHandledNotices() },
            liveStreamBuffer: { id in store.liveStreamBuffer(for: id) },
            onScrollInteractionChange: { interacting in store.setScrollInteracting(interacting) }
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
                    model.openInWeb(path: FachuanRoutes.contractWebPath(contractId))
                }
            }
        )

        let deadlineCaseId: Int? = (store.currentScope?.kind == .caseGroup && (store.currentScope?.refId ?? 0) > 0) ? store.currentScope?.refId : nil
        let retryDeadlines: (() -> Void)? = deadlineCaseId.map { cid in { Task { @MainActor in await loadCaseDeadlines(store: store, caseId: cid) } } }
        let syncCalendar: (() -> Void)? = {
            #if os(macOS)
            guard let cid = caseDeadlinesCaseId, !caseDeadlines.isEmpty else { return nil }
            return { Task { @MainActor in _ = await model.syncDeadlinesToSystemCalendar(deadlines: caseDeadlines, caseId: cid) } }
            #else
            return nil
            #endif
        }()
        let deadlineSlice = CaseDeadlineSlice(
            caseId: caseDeadlinesCaseId, deadlines: caseDeadlines, isLoading: caseDeadlinesLoading,
            hasLoaded: caseDeadlinesLoaded, errorMessage: caseDeadlinesError, onRetry: retryDeadlines, onSyncToCalendar: syncCalendar
        )

        let chatView = attachRuntimeBridges(to: BotChatView(config: BotChatConfiguration(
            session: sessionSlice,
            conversation: conversationSlice,
            workspace: workspaceSlice,
            taskCenter: taskCenterSlice,
            input: BotComposerInput(store: store),
            windowRole: isSecondaryWindow ? .secondaryBot : .main,
            focusComposerTrigger: composerFocusTrigger,
            deadline: deadlineSlice
        ))
        .environment(\.sessionCommandContext, commandContext))

        let withSheets = attachSheets(to: chatView, accountKey: accountKey)
        return attachLifecycle(
            to: withSheets,
            accountKey: accountKey,
            windowCommands: windowCommands,
            newDraft: newDraft,
            messages: messages,
            statusKey: statusKey,
            reviewKey: reviewKey,
            pendingCount: statusIDs.pending.count,
            runningCount: statusIDs.running.count
        )
    }
}

// MARK: - P2-6 专业 Bot 收件人选择计划

/// 点选一条专业 Bot 后的纯决策结果（与 UI/Store 副作用解耦，供单测钉契约）。
struct BotSelectionPlan: Equatable {
    /// 需要新开一份本地草稿时的归属；`nil` = 当前已是可用的新对话，只换收件人。
    /// 已建会话不能改绑 Bot（`bot_id` 只在 `POST /agent/sessions` 生效），所以这里
    /// 要么切到 Bot 的业务范围，要么在旧会话上点选时开新稿（旧会话保留在历史）。
    let startDraftScope: SessionScope?
    /// 写回 `CopilotStore.selectedBotId` 的 `bot_id`（空串归一为 nil）。
    let botId: String?
}

extension CopilotScreen {
    /// 点选专业 Bot 的计划（纯函数）：
    /// - 带业务范围的 Bot（contract / case）→ 切到该范围的新本地稿（与既有行为一致）；
    /// - 全局 Bot 且当前停在某个已建会话上 → 按当前归属开新本地稿；
    /// - 已经在新对话（`currentSessionId == nil`）且无范围 → 不重开草稿，只写收件人槽。
    nonisolated static func botSelectionPlan(
        bot: AgentBotSummary,
        currentSessionId: String?,
        selectedScope: SessionScope
    ) -> BotSelectionPlan {
        let trimmed = bot.botId.trimmingCharacters(in: .whitespacesAndNewlines)
        let botId: String? = trimmed.isEmpty ? nil : trimmed
        if bot.scopeOrigin == "contract", let id = bot.scopeRefId {
            return BotSelectionPlan(
                startDraftScope: SessionScope(kind: .contract, refId: id, title: bot.scopeTitle),
                botId: botId
            )
        }
        if bot.scopeOrigin == "case", let id = bot.scopeRefId {
            return BotSelectionPlan(
                startDraftScope: SessionScope(kind: .caseGroup, refId: id, title: bot.scopeTitle),
                botId: botId
            )
        }
        if currentSessionId != nil {
            return BotSelectionPlan(startDraftScope: selectedScope, botId: botId)
        }
        return BotSelectionPlan(startDraftScope: nil, botId: botId)
    }
}
