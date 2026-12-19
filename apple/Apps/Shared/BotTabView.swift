import SwiftUI
import FachuanKit
import FachuanKitUI

/// 「法穿 Bot」Tab：登录门 → 原生 SwiftUI 会话页。
struct BotTabView: View {
    @Bindable var model: AppModel

    var body: some View {
        if model.isRestoring {
            ProgressView("正在恢复登录态…")
        } else if model.user == nil {
            NativeLoginScreen(model: model)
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
    @State private var username = ""
    @State private var password = ""

    var body: some View {
        LoginView(
            username: $username,
            password: $password,
            isLoggingIn: model.isLoggingIn,
            errorMessage: model.loginError,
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
            onSelectSession: { id in Task { await store.selectSession(id) } },
            onNewSession: { scope in
                store.selectedScope = scope
                Task { await store.newSession(agentKind: store.selectedBackend, scope: scope) }
            },
            onDeleteSession: { id in Task { await store.deleteSession(id) } },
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
            onLogout: { Task { await model.logout() } }
        )
        .overlay(alignment: .top) {
            if let message = store.errorMessage {
                HStack(spacing: 6) {
                    Image(systemName: "exclamationmark.triangle")
                    Text(message).lineLimit(2)
                }
                .font(FachuanType.small)
                .foregroundStyle(FachuanColor.statusRedFg)
                .padding(.horizontal, FachuanSpacing.md)
                .padding(.vertical, FachuanSpacing.sm)
                .background(FachuanColor.statusRedBg, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
                .overlay(
                    RoundedRectangle(cornerRadius: FachuanRadius.card)
                        .stroke(FachuanColor.statusRed.opacity(0.3), lineWidth: 1)
                )
                .padding(.top, 48)
                .transition(.opacity)
            }
        }
    }
}
