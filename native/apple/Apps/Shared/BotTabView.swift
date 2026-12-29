import Foundation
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
    @State private var isRetryingOffline = false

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
                VStack(spacing: 0) {
                    // MAC-R1 P1-2：离线只读壳顶部提示（网络恢复后 isOfflineReadOnly 清零，随观察自动消失）。
                    if let notice = offlineNoticeCopy {
                        OfflineNoticeBar(text: notice, isRetrying: isRetryingOffline, onRetry: retryOfflineRestore)
                    }
                    CopilotScreen(model: model, store: activeStore, isActive: isActive,
                                  isSecondaryWindow: isSecondaryWindow, onOpenSettings: onOpenSettings)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .id(ObjectIdentifier(activeStore)) // 换登录时丢弃旧搜索、弹层和选择器；切换 Bot/Web 不变。
                        // README:75：草稿仅内存（身份/存储保护不可用或副窗口）时输入区顶部提示「草稿仅本次可用」。
                        .environment(\.draftStorageMemoryOnly, activeStore.draftsInMemoryOnly)
                }
            } else {
                ProgressView("正在准备会话…")
                    .onAppear { ensureSecondaryStoreIfNeeded() }
            }
        }
        #if os(macOS)
        .fachuanBotWindowMotion(visible: isActive && !model.isAppInactive && !model.isPrivacyShielded)
        #endif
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

    /// 离线只读提示文案；非离线只读态为 nil（顶部提示条不占位）。
    private var offlineNoticeCopy: String? {
        OfflineNotice.copy(isOfflineReadOnly: model.isOfflineReadOnly, notice: model.offlineRestoreNotice)
    }

    /// 手动重试恢复：先停自动重试循环，避免同一时刻两路请求并发；重试后仍未恢复则重新调度。
    private func retryOfflineRestore() {
        guard !isRetryingOffline else { return }
        isRetryingOffline = true
        let epoch = model.loginEpoch
        Task { @MainActor in
            model.cancelOfflineRecovery()
            await model.retryOfflineRestore(epoch: epoch)
            isRetryingOffline = false
            if model.loginEpoch == epoch, model.isOfflineReadOnly || model.offlineRestoreNotice != nil {
                model.scheduleOfflineRecovery(epoch: epoch)
            }
        }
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

/// 离线只读顶部提示的纯文案决策：只在离线只读壳展示；自定义 notice 优先，空/缺省回落到固定文案。
/// 文案与 README:156（本地加密只读缓存、弱网只读）及 `AppModel+AuthAndWeb` 的离线恢复提示保持一致。
enum OfflineNotice {
    static let defaultCopy = "当前离线，正在显示本地加密只读缓存；联网后自动核对最新内容。"
    static let retryTitle = "重试"
    static let retryingTitle = "正在重试…"

    static func copy(isOfflineReadOnly: Bool, notice: String?) -> String? {
        guard isOfflineReadOnly else { return nil }
        let trimmed = notice?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return trimmed.isEmpty ? defaultCopy : trimmed
    }

    static func retryButtonTitle(isRetrying: Bool) -> String {
        isRetrying ? retryingTitle : retryTitle
    }

    static func accessibilityLabel(isOfflineReadOnly: Bool, notice: String?) -> String? {
        copy(isOfflineReadOnly: isOfflineReadOnly, notice: notice)
    }
}

/// 离线只读顶部提示条：只读 `AppModel.isOfflineReadOnly` / `offlineRestoreNotice` 投影出的值，
/// 不接触业务内容；「重试」只重新核对登录态，不会自动重发消息。
struct OfflineNoticeBar: View {
    let text: String
    let isRetrying: Bool
    let onRetry: () -> Void

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: FachuanSpacing.xs) {
            Image(systemName: "wifi.slash")
                .fachuanFont(.small)
                .accessibilityHidden(true)
            Text(text)
                .fachuanFont(.small)
                .lineLimit(2)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
            Button(action: onRetry) {
                Text(OfflineNotice.retryButtonTitle(isRetrying: isRetrying))
                    .fachuanFont(.small, weight: .medium)
            }
            .buttonStyle(.plain)
            .disabled(isRetrying)
            .accessibilityLabel("重新核对网络与登录状态")
            .accessibilityHint("只重新确认登录态与刷新缓存，不会自动重发消息")
            .accessibilityIdentifier("bot.offline.retry")
        }
        .foregroundStyle(FachuanColor.statusYellowFg)
        .padding(.horizontal, FachuanSpacing.lg)
        .padding(.vertical, FachuanSpacing.xs)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(FachuanColor.statusYellowBg)
        .overlay(alignment: .bottom) {
            Rectangle().fill(FachuanColor.borderLight).frame(height: 0.5)
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("bot.offline.notice")
        .accessibilityLabel(text)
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
