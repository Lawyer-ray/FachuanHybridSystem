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
            LoginView(model: model)
        } else if let store = model.store {
            CopilotScreen(model: model, store: store)
        } else {
            ProgressView("正在准备会话…")
        }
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
            approvals: store.approvals,
            questions: store.questions,
            backends: store.backends,
            selectedBackend: store.selectedBackend,
            onSelectSession: { id in Task { await store.selectSession(id) } },
            onNewSession: { Task { await store.newSession(agentKind: store.selectedBackend) } },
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
            }
        )
        .overlay(alignment: .top) {
            if let message = store.errorMessage {
                Text(message)
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.statusRedFg)
                    .padding(.horizontal, FachuanSpacing.md)
                    .padding(.vertical, FachuanSpacing.sm)
                    .background(FachuanColor.statusRedBg, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
                    .padding(.top, FachuanSpacing.sm)
                    .transition(.opacity)
            }
        }
        .toolbar {
            ToolbarItem(placement: .automatic) {
                Button("退出") {
                    Task { await model.logout() }
                }
            }
        }
    }
}

/// 原生登录页：账号密码 → `AuthManager.login`（Playwright/passkey 等仍走 Web Tab）。
private struct LoginView: View {
    @Bindable var model: AppModel
    @State private var username = ""
    @State private var password = ""
    @State private var showPassword = false

    var body: some View {
        VStack(spacing: FachuanSpacing.lg) {
            Spacer()
            Text("法穿 SI Copilot")
                .font(FachuanType.display)
                .foregroundStyle(FachuanColor.foreground)
            Text("原生 Bot · 登录")
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)

            VStack(spacing: FachuanSpacing.sm) {
                TextField("用户名", text: $username)
                    .textContentType(.username)
                    #if os(iOS)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    #endif
                HStack {
                    Group {
                        if showPassword {
                            TextField("密码", text: $password)
                        } else {
                            SecureField("密码", text: $password)
                        }
                    }
                    .textContentType(.password)
                    #if os(iOS)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    #endif
                    Button(showPassword ? "隐藏" : "显示") { showPassword.toggle() }
                        .font(FachuanType.meta)
                        .buttonStyle(.plain)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
            }
            .textFieldStyle(.roundedBorder)
            .frame(maxWidth: 320)

            if let error = model.loginError {
                Text(error)
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.statusRedFg)
            }

            Button {
                let name = username.trimmingCharacters(in: .whitespacesAndNewlines)
                Task { await model.login(username: name, password: password) }
            } label: {
                if model.isLoggingIn {
                    ProgressView().controlSize(.small)
                } else {
                    Text("登录").frame(maxWidth: 320)
                }
            }
            .buttonStyle(.borderedProminent)
            .disabled(username.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || password.isEmpty || model.isLoggingIn)

            Text("其他登录方式（通行密钥 / 社交登录）请使用「法穿 Web」标签。")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
            Spacer()
        }
        .padding(FachuanSpacing.xl)
        .background(FachuanColor.background)
    }
}
