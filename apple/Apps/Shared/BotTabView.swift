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

/// 原生 Bot 会话页：把 `CopilotStore` 的状态绑到 `BotChatView`。
private struct CopilotScreen: View {
    let model: AppModel
    let store: CopilotStore

    var body: some View {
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
            canSteer: store.backends.first(where: { $0.kind == store.selectedBackend })?.capabilities?.steer ?? true,
            onSteer: { text in Task { await store.steer(text: text) } },
            onFollowUp: { text in Task { await store.followUp(text: text) } },
            onRevokeQueued: { Task { await store.revokeQueuedSteers() } },
            onRegenerate: { messageId, mode in store.regenerate(fromMessageId: messageId, mode: mode) },
            onCancelTool: { toolCallId in Task { await store.cancelTool(toolCallId) } },
            onSelectSession: { id in Task { await model.selectSession(id) } },
            onNewSession: { scope in
                store.selectedScope = scope
                Task { await store.newSession(agentKind: store.selectedBackend, scope: scope) }
            },
            onDeleteSession: { id in Task { await store.deleteSession(id) } },
            onRenameSession: { id, title in Task { await store.renameSession(id: id, title: title) } },
            onSend: { text, attachments in store.send(text: text, attachments: attachments) },
            onStop: { store.stop() },
            onApprove: { id, approved, reason in
                guard let approval = store.approvals.first(where: { $0.approvalId == id }) else { return }
                Task { await store.approve(approval, approved: approved, reason: reason) }
            },
            onAnswer: { id, answers, skipped in
                guard let question = store.questions.first(where: { $0.questionId == id }) else { return }
                Task { await store.answer(question: question, answers: answers, skipped: skipped) }
            },
            onRate: { messageId, rating in Task { await store.rate(messageId: messageId, rating: rating) } },
            onSelectBackend: { kind in
                store.selectedBackend = kind
                if let backend = store.backends.first(where: { $0.kind == kind }) {
                    store.selectedModel = backend.defaultModel
                }
            },
            onSelectModel: { model in store.selectedModel = model },
            onSelectThinkingLevel: { level in store.selectedThinkingLevel = level },
            onCompact: { Task { await store.compactContext() } },
            onSelectScope: { scope in store.selectedScope = scope },
            onLogout: { Task { await model.logout() } },
            onSendAsTask: { text in Task { await store.submitTask(text: text) } },
            onMentionQuery: { query in await Self.mentionCandidates(for: query, store: store) },
            pendingMentions: store.pendingMentions,
            onPickMention: { candidate in store.addMention(candidate) },
            onRemoveMention: { index in store.removeMention(at: index) },
            pendingQuote: store.pendingQuote,
            onRemoveQuote: { store.setPendingQuote(nil) },
            skills: store.skills,
            hasSession: store.currentSessionId != nil && !store.messages.isEmpty,
            onToggleSkill: { key, enabled in Task { await store.toggleSkill(key: key, enabled: enabled) } },
            background: store.background,
            uiActionBanner: store.uiActionBanner,
            errorMessage: store.errorMessage,
            lastErrorDetail: Self.errorDetailText(store),
            onDismissError: { store.dismissError() },
            onLoadOlder: { Task { await store.loadOlderHistory() } },
            hasOlder: !store.noMoreHistory && store.messages.first(where: { $0.serverId != nil }) != nil,
            isLoadingOlder: store.isLoadingOlder,
            currentScope: store.currentScope,
            onCancelTask: { Task { await store.cancelTask() } },
            onLoadFolder: { scope, subpath in await store.loadFolderEntries(scope: scope, subpath: subpath) ?? FolderEntries(browsable: false, message: "目录不可达") }
        )
        .task {
            store.startPolling()
            await store.loadSkills()
        }
        .onDisappear { store.stopPolling() }
        .onReceive(NotificationCenter.default.publisher(for: .fachuanNewSession)) { _ in
            Task { await store.newSession(agentKind: store.selectedBackend, scope: store.selectedScope) }
        }
        .onChange(of: store.sessions.map { "\($0.sessionId):\($0.taskState ?? "")" }) { old, new in
            Self.notifyTaskTransitions(old: old, new: new, sessions: store.sessions, model: model)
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
            model.postNotification(title: "后台任务\(label)", body: session.title)
        }
    }

    /// `@` 引用候选：当前业务范围内的绑定文件夹文件/子目录 + 案件/合同（全局搜索）。
    @MainActor
    private static func mentionCandidates(for query: String, store: CopilotStore) async -> [MentionCandidate] {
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
        if !trimmed.isEmpty {
            out.append(contentsOf: await store.globalSearchCandidates(query: trimmed))
        }
        return Array(out.prefix(20))
    }

    private static func errorDetailText(_ store: CopilotStore) -> String? {
        guard let detail = store.lastErrorDetail, !detail.isEmpty else { return nil }
        if let retry = detail["retry_after"]?.intValue { return "请等待 \(retry) 秒后重试" }
        if let code = store.lastErrorCode, !code.isEmpty { return code }
        return nil
    }
}
