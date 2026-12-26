import SwiftUI
import FachuanKit
import FachuanKitUI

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
                    // README:75：草稿仅内存（身份/存储保护不可用或副窗口）时输入区顶部提示「草稿仅本次可用」。
                    .environment(\.draftStorageMemoryOnly, activeStore.draftsInMemoryOnly)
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
