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

    var body: some View {
        if model.isRestoring {
            ProgressView("正在恢复登录态…")
        } else if model.user == nil {
            NativeLoginScreen(model: model, onWebLogin: onWebLogin)
        } else if let store = model.store {
            CopilotScreen(model: model, store: store, isActive: isActive)
                .id(ObjectIdentifier(store)) // 换登录时丢弃旧搜索、弹层和选择器；切换 Bot/Web 不变。
        } else {
            ProgressView("正在准备会话…")
        }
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
        let commandContext = SessionCommandContext(
            windowToken: commandWindowToken,
            accountKey: model.user?.username,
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
                store.selectedBackend = kind
                if let backend = store.backends.first(where: { $0.kind == kind }) {
                    store.selectedModel = backend.defaultModel
                }
            },
            onSelectModel: { model in store.selectedModel = model },
            onSelectThinkingLevel: { level in store.selectedThinkingLevel = level },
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
                let outcome = EvidenceModel.prepareQuoteInsertion(
                    state: QuoteInsertionState(quote: store.draft.quote),
                    action: .selection(quote),
                    scope: store.currentScope
                )
                switch outcome.plan {
                case .insert(let value), .replace(let value), .restore(let value):
                    store.setPendingQuote(value, for: owner)
                case .insertText(let value):
                    store.setDraftText(store.draft.text.isEmpty ? value : store.draft.text + "\n" + value, for: owner)
                case .askReplace(let existing, let incoming):
                    // 已有选段：先确认替换，不默默覆盖。
                    store.setPendingQuote(incoming, for: owner)
                    _ = existing
                case .none, .remove:
                    break
                }
            },
            onInsertExcerpt: { text in
                guard store.selection == epoch, store.draftOwner == owner else { return }
                let current = store.draft.text
                store.setDraftText(current.isEmpty ? text : current + "\n" + text, for: owner)
            },
            workspaceAccount: store.draft.key.account,
            onSelectAgents: { specs in
                store.selectedAgents = specs
            },
            memoryTargets: {
                var targets: [MemoryNoteTarget] = []
                if let scope = store.currentScope, let id = scope.refId, id > 0 {
                    targets.append(MemoryNoteTarget(scope: scope.kind == .caseGroup ? .caseFile : .contract,
                                                     id: id, isTrusted: true))
                }
                return targets
            }(),
            onPublishMemory: { draft in
                // 只预填/本地发布由纯模型判定；真实写接口在 D3 联调前保持关闭。
                var service = MemoryNoteService(notes: [], currentUserID: model.user?.username, canPublish: false)
                return service.publish(draft)
            },
            onConfirmMemoryFact: { draft in
                var service = MemoryNoteService(notes: [], currentUserID: model.user?.username, canPublish: false, canConfirmFacts: false)
                return service.confirmFact(draft, noteID: draft.existingNoteID ?? "")
            },
            approvalEntries: Dictionary((model.taskMonitor?.pending.allEntries ?? [])
                .compactMap { entry in entry.key.kind == .approval ? (entry.key.itemID, entry) : nil },
                uniquingKeysWith: { first, _ in first }),
            questionEntries: Dictionary((model.taskMonitor?.pending.allEntries ?? [])
                .compactMap { entry in entry.key.kind == .question ? (entry.key.itemID, entry) : nil },
                uniquingKeysWith: { first, _ in first }),
            windowToken: commandWindowToken,
            accountKey: model.user?.username,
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
            messageCacheNamespace: store.selection.key.sessionID ?? "local"
        )
        .environment(\.sessionCommandContext, commandContext)
        .overlay {
            if scenePhase != .active {
                PrivacyShieldView(state: PrivacyShieldState(
                    accountID: model.user?.username,
                    phase: scenePhase == .active ? .active : .background,
                    isDeviceLocked: false,
                    isUnlocked: true
                ))
            }
        }
        .background(WindowTokenAttachment(token: commandWindowToken))
        .focusedSceneValue(\.fachuanWindowCommands, isActive ? windowCommands : nil)
        .task {
            await store.loadSkills()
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
