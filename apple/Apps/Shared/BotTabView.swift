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
    @State private var secondaryStore: CopilotStore?
    @State private var secondaryUserID: String?

    var body: some View {
        if model.isRestoring {
            ProgressView("正在恢复登录态…")
        } else if model.user == nil {
            NativeLoginScreen(model: model, onWebLogin: onWebLogin)
                .onAppear {
                    secondaryStore?.invalidate()
                    secondaryStore = nil
                    secondaryUserID = nil
                }
        } else if let activeStore = resolvedStore {
            CopilotScreen(model: model, store: activeStore, isActive: isActive)
                .id(ObjectIdentifier(activeStore)) // 换登录时丢弃旧搜索、弹层和选择器；切换 Bot/Web 不变。
        } else {
            ProgressView("正在准备会话…")
                .onAppear { ensureSecondaryStoreIfNeeded() }
        }
    }

    private var resolvedStore: CopilotStore? {
        if isSecondaryWindow {
            return secondaryStore
        }
        return model.store
    }

    private func ensureSecondaryStoreIfNeeded() {
        guard isSecondaryWindow, let user = model.user else { return }
        let uid = "\(user.id ?? -1):\(user.username)"
        if secondaryStore != nil, secondaryUserID == uid { return }
        secondaryStore?.invalidate()
        secondaryStore = model.makeSecondaryWindowStore()
        secondaryUserID = uid
    }
}

/// 登录页：用 FachuanKitUI.LoginView 的外观，状态由 AppModel 持有。
private struct NativeLoginScreen: View {
    @Bindable var model: AppModel
    let onWebLogin: () -> Void
    @State private var username = ""
    @State private var password = ""

    var body: some View {
        LoginView(
            username: $username,
            password: $password,
            isLoggingIn: model.isLoggingIn,
            errorMessage: model.loginError,
            server: model.apiURL,
            needsVerification: model.needsAccessVerification,
            onWebLogin: onWebLogin,
            onSubmit: {
                let name = username.trimmingCharacters(in: .whitespacesAndNewlines)
                Task { await model.login(username: name, password: password) }
            }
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
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.isEnabled) private var isEnabled
    @State private var presenceToken = UUID()
    @State private var commandWindowToken = UUID()
    @State private var windowVisible = true
    @State private var appActive = true
    @State private var botVisible = true
    // D3 本案上下文与团队笔记
    @State private var showCaseContext = false
    @State private var caseNotes: [MemoryNoteWire] = []
    @State private var caseSnapshotText = ""
    @State private var isLoadingCaseNotes = false
    @State private var caseNotesError: String?
    @State private var showNewNoteEditor = false
    @State private var newNoteDraft = MemoryNoteDraft()
    @State private var newNoteRetainReason: MemoryNoteRetainReason?
    // C5 受控写回确认面板（写回默认关闭）
    @State private var writeConfirmModel: WriteConfirmModel?
    @State private var pendingWriteText: String?
    @State private var pendingWriteScope: SessionScope?
    // D2 评审与综合 live 模型
    @State private var reviewModel: ReviewModel?
    @State private var synthesisModel: SynthesisJobModel?
    @State private var adoptionModel: AdoptionModel?
    @State private var adoptionNoteDraft = ""
    @State private var reviewApiBoundID: ObjectIdentifier?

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
        var ids = Set<String>()
        if let monitor = model.taskMonitor {
            for task in monitor.tasks where task.state == .running && task.verification == .verifiedTask {
                if !task.sessionId.isEmpty { ids.insert(task.sessionId) }
            }
        }
        for session in store.sessions where SessionFilter.isRunning(session) {
            ids.insert(session.sessionId)
        }
        return ids
    }

    var body: some View {
        let owner = store.draftOwner
        let epoch = owner.selection
        let newDraft: (SessionScope) -> Void = { scope in
            guard isEnabled, store.selection == epoch, model.store === store else { return }
            store.startDraft(scope: scope)
        }
        let loadFolder: (SessionScope, String) async -> FolderEntries = { scope, subpath in
            guard store.draftOwner == owner,
                  let entries = await store.loadFolderEntries(scope: scope, subpath: subpath),
                  store.draftOwner == owner else { return FolderEntries(browsable: false, message: "目录不可达") }
            return entries
        }
        // 本机偏好按 `AccountNamespace` 隔离：用户名可能改名或在不同部署/租户重名，
        // 不能作为跨部署/跨账号的 UserDefaults 键。
        let accountKey = store.draft.key.account.identifier
        let commandContext = SessionCommandContext(
            windowToken: commandWindowToken,
            accountKey: accountKey,
            pendingSessionIds: pendingSessionIDs,
            runningSessionIds: runningSessionIDs,
            onLoadFolder: loadFolder
        )
        let windowCommands = FachuanWindowCommandHandler(
            windowToken: commandWindowToken,
            newSession: { newDraft(store.selectedScope) },
            openCommandPalette: {
                SessionWindowNotification.post(.fachuanOpenCommandPalette, windowToken: commandWindowToken)
            },
            focusSearch: {
                SessionWindowNotification.post(.fachuanFocusSearch, windowToken: commandWindowToken)
            },
            findInSession: {
                SessionWindowNotification.post(.fachuanFindInSession, windowToken: commandWindowToken)
            }
        )
        BotChatView(
            messages: store.messages,
            sessions: store.sessions,
            currentSessionId: store.currentSessionId,
            isStreaming: store.isStreaming,
            isLoadingHistory: store.isLoadingHistory,
            approvals: model.taskMonitor?.approvals(forSession: store.currentSessionId) ?? store.approvals,
            questions: model.taskMonitor?.questions(forSession: store.currentSessionId) ?? store.questions,
            backends: store.backends,
            selectedBackend: store.selectedBackend,
            selectedModel: store.selectedModel ?? "",
            selectedThinkingLevel: store.selectedThinkingLevel,
            contextUsage: store.contextUsage,
            isCompacting: store.isCompacting,
            scopeOptions: store.scopeOptions,
            selectedScope: store.selectedScope,
            userName: model.user?.realName?.isEmpty == false ? model.user?.realName : model.user?.username,
            queuedSteers: store.queuedSteers,
            isSteering: store.isSteering,
            canSteer: store.canSteer,
            input: BotComposerInput(store: store),
            onRevokeQueued: { Task { if store.selection == epoch { await store.revokeQueuedSteers() } } },
            onRegenerate: { messageId, mode in
                if store.selection == epoch { store.regenerate(fromMessageId: messageId, mode: mode) }
            },
            onCancelTool: { toolCallId in Task { if store.selection == epoch { await store.cancelTool(toolCallId) } } },
            onSelectSession: { id in store.beginSelection(id) },
            onNewSession: newDraft,
            onDeleteSession: { id in Task { await store.deleteSession(id) } },
            onRenameSession: { id, title in Task { await store.renameSession(id: id, title: title) } },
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
            onRate: { messageId, rating in Task { if store.selection == epoch { await store.rate(messageId: messageId, rating: rating) } } },
            onSelectBackend: { kind in
                store.selectBackend(kind)
            },
            onSelectModel: { model in store.selectedModel = model },
            onSelectThinkingLevel: { level in store.selectThinkingLevel(level) },
            onCompact: { Task { if store.selection == epoch { await store.compactContext() } } },
            onSelectScope: newDraft,
            onLogout: { Task { if model.store === store { await model.logout() } } },
            onMentionQuery: { query in await Self.mentionCandidates(for: query, store: store, owner: owner) },
            skills: store.skills,
            hasSession: store.currentSessionId != nil && !store.messages.isEmpty,
            onToggleSkill: { key, enabled in Task { await store.toggleSkill(key: key, enabled: enabled) } },
            background: model.taskMonitor?.background(for: store.currentSessionId) ?? store.background,
            uiActionBanner: store.uiActionBanner,
            errorMessage: model.taskMonitor?.actionMessage ?? store.errorMessage,
            lastErrorDetail: Self.errorDetailText(store),
            onDismissError: {
                model.taskMonitor?.clearActionMessage()
                store.dismissError()
            },
            onRetry: { turn in
                guard store.selection == epoch, store.draftOwner == owner else { return }
                _ = store.retrySend(turn, for: owner)
            },
            onLoadOlder: { Task { if store.selection == epoch { await store.loadOlderHistory() } } },
            hasOlder: !store.noMoreHistory && store.messages.first(where: { $0.serverId != nil }) != nil,
            isLoadingOlder: store.isLoadingOlder,
            currentScope: store.currentScope,
            onCancelTask: { sessionId in
                guard let target = sessionId, store.selection == epoch else { return }
                Task {
                    if let monitor = model.taskMonitor {
                        _ = await monitor.cancelTask(sessionId: target)
                        await store.loadSessions()
                    } else {
                        _ = await store.cancelTask(sessionId: target)
                    }
                }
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
                // 编辑后另发：优先把原提问带回编辑区（不含隐藏协议块），没有原提问时用回答正文。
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
                // 复制到新会话：新建独立本地稿并放入文本，不继承当前会话完整上下文。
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
            quoteReplacement: store.pendingQuoteReplacement,
            onConfirmQuoteReplacement: {
                guard store.selection == epoch, store.draftOwner == owner else { return }
                store.confirmQuoteReplacement(for: owner)
            },
            onCancelQuoteReplacement: {
                guard store.selection == epoch, store.draftOwner == owner else { return }
                store.cancelQuoteReplacement(for: owner)
            },
            workspaceAccount: store.draft.key.account,
            onSelectAgents: { specs in
                store.selectedAgents = specs
            },
            selectedAgents: store.selectedAgents,
            memoryTargets: {
                var targets: [MemoryNoteTarget] = []
                if let scope = store.currentScope, let id = scope.refId, id > 0 {
                    targets.append(MemoryNoteTarget(scope: scope.kind == .caseGroup ? .caseFile : .contract,
                                                     id: id, isTrusted: true))
                }
                return targets
            }(),
            onPublishMemory: { draft in
                guard model.memoryNoteAPI != nil else {
                    var service = MemoryNoteService(notes: [], currentUserID: accountKey, canPublish: false)
                    return service.publish(draft)
                }
                if let reason = retainReason(for: draft) {
                    return .retained(draft: draft, reason: reason)
                }
                Task { @MainActor in
                    await publishMemoryNote(draft, store: store)
                }
                return .retained(draft: draft, reason: .anchorConflict)
            },
            onConfirmMemoryFact: { draft in
                guard model.memoryNoteAPI != nil, let noteID = draft.existingNoteID, !noteID.isEmpty else {
                    var service = MemoryNoteService(notes: [], currentUserID: accountKey, canPublish: false, canConfirmFacts: false)
                    return service.confirmFact(draft, noteID: draft.existingNoteID ?? "")
                }
                Task { @MainActor in
                    await confirmMemoryNote(noteID: noteID, content: draft.trimmedContent)
                }
                return .retained(draft: draft, reason: .permissionDenied)
            },
            reviewSynthesis: liveReviewSynthesisView(store: store),
            approvalEntries: Dictionary((model.taskMonitor?.pending.allEntries ?? [])
                .compactMap { entry in entry.key.kind == .approval ? (entry.key.itemID, entry) : nil },
                uniquingKeysWith: { first, _ in first }),
            questionEntries: Dictionary((model.taskMonitor?.pending.allEntries ?? [])
                .compactMap { entry in entry.key.kind == .question ? (entry.key.itemID, entry) : nil },
                uniquingKeysWith: { first, _ in first }),
            windowToken: commandWindowToken,
            accountKey: accountKey,
            pendingSessionIds: pendingSessionIDs,
            runningSessionIds: runningSessionIDs,
            onOpenTaskCenter: { SessionWindowNotification.post(.fachuanOpenTaskCenter, windowToken: commandWindowToken) },
            taskCenterTasks: model.taskMonitor?.tasks ?? [],
            taskCenterBackgroundById: model.taskMonitor?.background ?? [:],
            onTaskCenterResync: { model.taskMonitor?.requestRefresh() },
            onTaskCenterCancel: { sessionId in
                if let monitor = model.taskMonitor {
                    let outcome = await monitor.cancelTask(sessionId: sessionId)
                    await store.loadSessions()
                    return outcome
                }
                return .failed(message: "任务监控器不可用")
            },
            messageCacheNamespace: store.selection.key.sessionID ?? "local",
            turnOutputTokens: store.turnOutputTokens,
            turnInputTokens: store.turnInputTokens,
            onLoadFolderFile: { ownerKind, ownerId, subpath in
                try await store.fetchFolderFile(ownerKind: ownerKind, ownerId: ownerId, subpath: subpath)
            },
            onOpenCaseContext: {
                showCaseContext = true
                Task { @MainActor in await loadCaseNotes(store: store) }
            },
            onOpenInWeb: { path in model.openInWeb(path: path) },
            writeBackEnabled: model.settings.docWriteBackEnabled,
            onRequestWriteBack: { draftText, scope in
                openWriteConfirm(draftText: draftText, scope: scope)
            },
            wechatIntakeRecords: store.wechatIntakeRecords,
            onAskAboutIntake: { record in
                if let contractId = record.contractId {
                    let scope = SessionScope(kind: .contract, refId: contractId, title: record.contractName)
                    store.startDraft(scope: scope)
                    store.setDraftText("请结合微信新来件「\(record.fileTitle)」核查关键条款风险与需要回复客户的要点。", for: store.draftOwner)
                }
            },
            onOpenIntakeInWeb: { record in
                if let contractId = record.contractId {
                    model.openInWeb(path: "/contracts/\(contractId)")
                }
            },
            usageSummary: store.usage,
            bots: store.bots,
            onSelectBot: { bot in
                store.selectBackend(bot.agentKind)
                if !bot.model.isEmpty { store.selectedModel = bot.model }
                if bot.scopeOrigin == "contract", let id = bot.scopeRefId {
                    store.startDraft(scope: SessionScope(kind: .contract, refId: id, title: bot.scopeTitle))
                } else if bot.scopeOrigin == "case", let id = bot.scopeRefId {
                    store.startDraft(scope: SessionScope(kind: .caseGroup, refId: id, title: bot.scopeTitle))
                }
            }
        )
        .environment(\.sessionCommandContext, commandContext)
        .overlay {
            if shouldShowPrivacyShield {
                PrivacyShieldView(state: PrivacyShieldState(
                    accountID: accountKey,
                    phase: shouldShowPrivacyShield ? .background : .active,
                    isDeviceLocked: model.isMacScreenLocked,
                    isUnlocked: !model.isMacScreenLocked
                ))
            }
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
                    Task { @MainActor in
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
                }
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
                    onCancel: { writeConfirmModel = nil }
                )
                .frame(minWidth: 440, minHeight: 380)
            }
        }
        .background(WindowTokenAttachment(token: commandWindowToken))
        .focusedSceneValue(\.fachuanWindowCommands, isActive ? windowCommands : nil)
        .task {
            setupReviewModelsIfNeeded(store: store)
            async let s: Void = store.loadSkills()
            async let u: Void = store.loadUsage(days: 30)
            async let b: Void = store.loadBots()
            async let w: Void = store.loadWeChatIntake(limit: 20)
            _ = await (s, u, b, w)
        }
        .onDisappear { store.flushDrafts() }
        .onChange(of: scenePhase) { _, phase in
            if phase != .active { store.flushDrafts() }
            appActive = phase == .active
            model.updatePresence(token: presenceToken, windowVisible: windowVisible,
                                 appActive: appActive, botVisible: botVisible)
        }
        .onAppear {
            appActive = scenePhase == .active
            model.updatePresence(token: presenceToken, windowVisible: windowVisible,
                                 appActive: appActive, botVisible: botVisible)
            model.updateBotSelection(sessionId: store.currentSessionId, streaming: store.isStreaming)
        }
        .onChange(of: store.currentSessionId) { _, id in
            model.updateBotSelection(sessionId: id, streaming: store.isStreaming)
        }
        .onChange(of: store.isStreaming) { _, streaming in
            model.updateBotSelection(sessionId: store.currentSessionId, streaming: streaming)
        }
        .onReceive(NotificationCenter.default.publisher(for: .fachuanNewSession)) { note in
            guard isActive,
                  SessionWindowNotification.matches(notificationObject: note.object,
                                                    userInfo: note.userInfo,
                                                    windowToken: commandWindowToken) else { return }
            newDraft(store.selectedScope)
        }
        .onReceive(NotificationCenter.default.publisher(for: .fachuanOpenTaskCenter)) { note in
            guard isActive,
                  SessionWindowNotification.matches(notificationObject: note.object,
                                                    userInfo: note.userInfo,
                                                    windowToken: commandWindowToken) else { return }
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
    private func publishMemoryNote(_ draft: MemoryNoteDraft, store: CopilotStore) async {
        guard let api = model.memoryNoteAPI else {
            newNoteRetainReason = .permissionDenied
            caseNotesError = "记忆发布服务未就绪"
            return
        }
        if let reason = retainReason(for: draft) {
            newNoteRetainReason = reason
            return
        }
        let target = draft.target
        let request = ProjectNoteRequest(
            content: draft.trimmedContent,
            contractId: target?.scope == .contract ? target?.id : nil,
            caseId: target?.scope == .caseFile ? target?.id : nil,
            sessionId: store.currentSessionId,
            kind: draft.kind.rawValue,
            supersedeId: draft.supersedeID
        )
        do {
            _ = try await api.writeProjectNote(request)
            newNoteRetainReason = nil
            caseNotesError = nil
            showNewNoteEditor = false
        } catch {
            newNoteRetainReason = .permissionDenied
            caseNotesError = "发布失败，草稿已保留：\(error.localizedDescription)"
            store.errorMessage = "发布笔记失败，草稿已保留：\(error.localizedDescription)"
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

    private func openWriteConfirm(draftText: String, scope: SessionScope?) {
        let ownerKind = scope?.kind == .caseGroup ? "case" : (scope?.kind == .contract ? "contract" : "")
        let ownerID = scope?.refId ?? 0
        let preflight = WritePreflight(
            ownerKind: ownerKind,
            ownerID: ownerID,
            subpath: "",
            baseMtime: nil,
            candidateVersion: draftText.isEmpty ? nil : 1,
            adoptedCount: draftText.isEmpty ? 0 : 1,
            unadoptedCount: 0,
            conflictCount: 0,
            mirrorToCanvas: false,
            hasCanvasHolder: false,
            formatSupported: true
        )
        let settings = DocWriteSettings(writeBackEnabled: model.settings.docWriteBackEnabled)
        pendingWriteText = draftText
        pendingWriteScope = scope
        writeConfirmModel = WriteConfirmModel(preflight: preflight, settings: settings)
    }

    @MainActor
    private func submitWriteBack(store: CopilotStore) async {
        guard let wm = writeConfirmModel, wm.canConfirm,
              let api = model.docWorkspaceAPI else { return }
        var updating = wm
        updating.isSubmitting = true
        writeConfirmModel = updating
        let request = DocApplySpanRequest(
            kind: wm.preflight.ownerKind,
            ownerId: wm.preflight.ownerID,
            subpath: wm.preflight.subpath,
            selection: "",
            suggested: pendingWriteText ?? "",
            baseMtime: wm.preflight.baseMtime
        )
        do {
            _ = try await api.applySpan(request)
            writeConfirmModel = nil
        } catch {
            var failed = wm
            failed.isSubmitting = false
            store.errorMessage = "写回请求失败：\(error.localizedDescription)"
            writeConfirmModel = failed
        }
    }

    @MainActor
    private func setupReviewModelsIfNeeded(store: CopilotStore) {
        guard let api = model.reviewSynthesisAPI else { return }
        let apiID = ObjectIdentifier(model)
        if reviewApiBoundID == apiID, reviewModel != nil, synthesisModel != nil, adoptionModel != nil { return }
        reviewApiBoundID = apiID
        reviewModel = ReviewModel(api: api)
        synthesisModel = SynthesisJobModel(api: api)
        adoptionModel = AdoptionModel(api: api)
    }

    private func liveReviewSynthesisView(store: CopilotStore) -> ReviewSynthesisView? {
        guard model.reviewSynthesisAPI != nil else { return nil }
        let rm = reviewModel
        let sm = synthesisModel
        let am = adoptionModel
        let activeKinds = store.selectedAgents.isEmpty
            ? (store.selectedBackend.map { [$0] } ?? [])
            : store.selectedAgents.map(\.kind)
        // D2 规则：缺权威轮次映射时显式阻断，不按消息数组下标猜测轮次。
        let resolution = ReviewScopeResolver.resolve(
            sessionId: store.currentSessionId ?? "",
            userMessageId: store.messages.last(where: { $0.role == .user })?.serverId ?? 0,
            mapping: nil,
            agents: activeKinds
        )
        let availableKinds = store.backends.filter(\.available).map(\.kind)
        return ReviewSynthesisView(
            scope: resolution.scope,
            scopeBlockedReason: resolution.blockedReason,
            options: rm?.options,
            optionsError: rm?.errorMessage,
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
            onSubmitSynthesis: sm.map { model in { Task { @MainActor in await model.submit() } } },
            onCancelSynthesis: sm.map { model in { Task { @MainActor in await model.cancel() } } },
            onToggleReview: sm.map { model in { flag in model.withReview = flag } },
            onSelectKind: sm.map { model in { kind in model.kind = kind } },
            onSelectModel: sm.map { model in { value in model.model = value } },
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
