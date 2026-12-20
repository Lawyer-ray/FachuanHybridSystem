import SwiftUI
import FachuanKit
import FachuanKitUI

/// 「Bot」标签页：登录门 → 原生 SwiftUI 会话页。
struct BotTabView: View {
    @Bindable var model: AppModel
    let onWebLogin: () -> Void

    var body: some View {
        if model.isRestoring {
            ProgressView("正在恢复登录态…")
        } else if model.user == nil {
            NativeLoginScreen(model: model, onWebLogin: onWebLogin)
        } else if let store = model.store {
            CopilotScreen(model: model, store: store)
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
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        let owner = store.draftOwner
        let epoch = owner.selection
        BotChatView(
            messages: store.messages,
            sessions: store.sessions,
            currentSessionId: store.currentSessionId,
            isStreaming: store.isStreaming,
            isLoadingHistory: store.isLoadingHistory,
            approvals: store.approvals,
            questions: store.questions,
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
            onNewSession: { scope in createSession(scope, from: epoch) },
            onDeleteSession: { id in Task { await store.deleteSession(id) } },
            onRenameSession: { id, title in Task { await store.renameSession(id: id, title: title) } },
            onStop: { if store.selection == epoch { store.stop() } },
            onApprove: { id, approved, reason in
                guard let approval = store.approvals.first(where: { $0.approvalId == id }) else { return }
                Task { if store.selection == epoch { await store.approve(approval, approved: approved, reason: reason) } }
            },
            onAnswer: { id, answers, skipped in
                guard let question = store.questions.first(where: { $0.questionId == id }) else { return }
                Task { if store.selection == epoch { await store.answer(question: question, answers: answers, skipped: skipped) } }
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
            onSelectScope: { scope in store.startDraft(scope: scope) },
            onLogout: { Task { if model.store === store { await model.logout() } } },
            onMentionQuery: { query in await Self.mentionCandidates(for: query, store: store, owner: owner) },
            skills: store.skills,
            hasSession: store.currentSessionId != nil && !store.messages.isEmpty,
            onToggleSkill: { key, enabled in Task { await store.toggleSkill(key: key, enabled: enabled) } },
            background: store.background,
            uiActionBanner: store.uiActionBanner,
            errorMessage: store.errorMessage,
            lastErrorDetail: Self.errorDetailText(store),
            onDismissError: { store.dismissError() },
            onLoadOlder: { Task { if store.selection == epoch { await store.loadOlderHistory() } } },
            hasOlder: !store.noMoreHistory && store.messages.first(where: { $0.serverId != nil }) != nil,
            isLoadingOlder: store.isLoadingOlder,
            currentScope: store.currentScope,
            onCancelTask: { Task { if store.selection == epoch { await store.cancelTask() } } },
            onLoadFolder: { scope, subpath in
                guard store.draftOwner == owner,
                      let entries = await store.loadFolderEntries(scope: scope, subpath: subpath),
                      store.draftOwner == owner else { return FolderEntries(browsable: false, message: "目录不可达") }
                return entries
            }
        )
        .task {
            store.startPolling()
            await store.loadSkills()
        }
        .onDisappear { store.flushDrafts(); store.stopPolling() }
        .onChange(of: scenePhase) { _, phase in if phase != .active { store.flushDrafts() } }
        .onReceive(NotificationCenter.default.publisher(for: .fachuanNewSession)) { _ in
            createSession(store.selectedScope, from: epoch)
        }
        .onChange(of: store.sessions.map { "\($0.sessionId):\($0.taskState ?? "")" }) { old, new in
            guard model.store === store else { return }
            Self.notifyTaskTransitions(old: old, new: new, sessions: store.sessions, model: model)
        }
    }

    private func createSession(_ scope: SessionScope, from epoch: SelectionEpoch) {
        guard store.selection == epoch, !store.isCreatingSession else { return }
        if store.currentSessionId != nil || store.selectedScope != scope { store.startDraft(scope: scope) }
        let local = store.selection
        Task {
            guard store.selection == local else { return }
            await store.newSession(agentKind: store.selectedBackend, scope: scope)
        }
    }

    /// 后台任务跑完（taskState 从 queued/running 转终态）时发一条本地通知。
    @MainActor
    private static func notifyTaskTransitions(old: [String], new: [String], sessions: [AgentSession], model: AppModel) {
        var previous: [String: String] = [:]
        for pair in old {
            let parts = pair.split(separator: ":", maxSplits: 1).map(String.init)
            previous[parts.first ?? ""] = parts.count > 1 ? parts[1] : ""
        }
        for session in sessions where session.origin == "task" {
            let before = previous[session.sessionId] ?? ""
            let after = session.taskState ?? ""
            guard before == "queued" || before == "running",
                  after == "succeeded" || after == "failed" || after == "cancelled" else { continue }
            let label = after == "succeeded" ? "已完成" : after == "failed" ? "失败" : "已取消"
            model.postNotification(title: "后台任务\(label)", body: "打开 Bot 查看任务详情。")
        }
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
