#if os(macOS)
import AppKit
import SwiftUI
import FachuanKit
import FachuanKitUI

/// Spotlight 风格的全局悬浮速问面板（`⌥Space` 唤出，可在 Word / PDF / 微信之上直接速问或粘条款）。
@MainActor
final class QuickAskPanelController {
    static let shared = QuickAskPanelController()

    private var panel: QuickAskPanel?

    func toggle(model: AppModel) {
        if let panel, panel.isVisible {
            dismiss()
            return
        }
        // C-12：系统锁屏 / 生物识别锁 / lockOnInactive 切后台时，全局热键不得唤出速问面板。
        guard model.canUseQuickAsk else {
            dismiss()
            return
        }
        show(model: model)
    }

    func show(model: AppModel) {
        // C-12：纵深防御——非热键调用方（菜单/服务）同样不得在遮罩态显示面板。
        guard model.canUseQuickAsk else {
            dismiss()
            return
        }
        let content = QuickAskPanelView(model: model) { [weak self] in
            self?.dismiss()
        }
        let hosting = NSHostingController(rootView: content.fachuanTextScale(model.settings.textScale))

        let targetPanel: QuickAskPanel
        if let existing = panel {
            existing.contentViewController = hosting
            targetPanel = existing
        } else {
            let created = QuickAskPanel(
                contentRect: NSRect(x: 0, y: 0, width: 580, height: 170),
                styleMask: [.titled, .fullSizeContentView, .nonactivatingPanel],
                backing: .buffered,
                defer: false
            )
            created.titleVisibility = .hidden
            created.titlebarAppearsTransparent = true
            created.isMovableByWindowBackground = true
            created.level = .statusBar
            created.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
            created.isFloatingPanel = true
            created.hidesOnDeactivate = false
            created.animationBehavior = .none
            created.becomesKeyOnlyIfNeeded = false
            created.isRestorable = false
            created.backgroundColor = .clear
            created.isOpaque = false
            created.hasShadow = true
            created.contentViewController = hosting
            self.panel = created
            targetPanel = created
        }

        if let screen = NSScreen.main ?? NSScreen.screens.first {
            let frame = screen.visibleFrame
            let x = frame.midX - targetPanel.frame.width / 2
            let y = frame.maxY - targetPanel.frame.height - 120
            targetPanel.setFrameOrigin(NSPoint(x: x.rounded(), y: y.rounded()))
        }
        // 焦点时序：先 orderFrontRegardless（App 未激活也能把面板放到本 level 最前，不改变 key/main），
        // 再 makeKey 让面板成 key（QuickAskPanel.canBecomeKey=true），重建的 contentViewController
        // 触发 SwiftUI .onAppear { isFocused = true } 落焦；不主动激活整个 App，避免把 Word/PDF 踢到后台。
        targetPanel.orderFrontRegardless()
        targetPanel.makeKey()
    }

    func dismiss() {
        panel?.orderOut(nil)
    }
}

/// `.nonactivatingPanel` 只保证不激活整个 App；`canBecomeKey` 让 TextField 仍能拿到键盘焦点。
private final class QuickAskPanel: NSPanel {
    override var canBecomeKey: Bool { true }

    override func resignKey() {
        super.resignKey()
        // 自家 dismiss() 的 orderOut 也会回调 resignKey（此时 isVisible 已为 false）；
        // 只有用户点到别处（isVisible 仍为 true）且无系统模态时才自动关闭。
        guard isVisible, NSApp.modalWindow == nil else { return }
        QuickAskPanelController.shared.dismiss()
    }
}

private struct QuickAskPanelView: View {
    @Bindable var model: AppModel
    let onDismiss: () -> Void

    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorSchemeContrast) private var colorSchemeContrast

    @State private var prompt = ""
    @FocusState private var isFocused: Bool

    private var chrome: FachuanChromePlan {
        FachuanMaterial.panelChrome(
            reduceTransparency: reduceTransparency,
            increaseContrast: colorSchemeContrast == .increased
        )
    }

    /// C-12：隐私遮罩（系统锁屏 / 生物识别锁 / lockOnInactive 切后台）生效时，
    /// 面板内只显示不可用提示，不渲染输入框，也不允许任何发送/带入草稿。
    private var isPrivacyBlocked: Bool {
        !model.canUseQuickAsk
    }

    private var canDirectSend: Bool {
        guard !isPrivacyBlocked, let store = model.store else { return false }
        let trimmed = prompt.trimmingCharacters(in: .whitespacesAndNewlines)
        return !trimmed.isEmpty
            && store.isScopeConfirmed
            && !store.isStreaming
            && !store.isSubmitting
            && !store.isCreatingSession
            && store.runStatus?.blocksSend != true
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Image(systemName: "sparkles")
                    .font(.system(size: 13, weight: .semibold))
                    .accessibilityHidden(true)
                    .foregroundStyle(FachuanColor.statusPurpleFg)
                Text("法穿SI Copilot 速问")
                    .font(FachuanType.lead)
                    .foregroundStyle(FachuanColor.foreground)
                Spacer()
                Text(GlobalHotKeyManager.shared.status.registration == .active ? "⌥Space / Esc 关闭" : "Esc 关闭")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }

            if isPrivacyBlocked {
                Text(verbatim: "当前已锁定，解锁后可使用全局速问。")
                    .font(FachuanType.body)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .padding(.vertical, 8)
                    .accessibilityIdentifier("quickAsk.privacyLocked")
            } else if model.user == nil {
                Text("尚未登录，请先打开主窗口登录后使用全局速问。")
                    .font(FachuanType.body)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .padding(.vertical, 8)
            } else {
                TextField("输入法律问题或粘贴待审条款…", text: $prompt, axis: .vertical)
                    .textFieldStyle(.plain)
                    .font(FachuanType.lead)
                    .lineLimit(2...5)
                    .focused($isFocused)
                    .padding(10)
                    .background(FachuanColor.card.opacity(reduceTransparency ? 1 : 0.85), in: RoundedRectangle(cornerRadius: FachuanRadius.card))
                    .overlay(
                        RoundedRectangle(cornerRadius: FachuanRadius.card)
                            .stroke(FachuanColor.border, lineWidth: 1)
                    )
                    .onSubmit {
                        if canDirectSend { sendDirectly() }
                    }

                HStack(spacing: 8) {
                    Button("粘贴剪贴板") {
                        if let clip = NSPasteboard.general.string(forType: .string) {
                            let trimmed = clip.trimmingCharacters(in: .whitespacesAndNewlines)
                            if !trimmed.isEmpty { prompt = trimmed }
                        }
                    }
                    .controlSize(.small)

                    Spacer()

                    Button("带入草稿") {
                        sendToDraft()
                    }
                    .controlSize(.small)
                    .disabled(prompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)

                    Button("直接发送 ⌘↩") {
                        sendDirectly()
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.small)
                    .keyboardShortcut(.return, modifiers: .command)
                    .disabled(!canDirectSend)
                }
            }
        }
        .padding(14)
        .frame(width: 580)
        .background {
            let shape = RoundedRectangle(cornerRadius: FachuanRadius.panel + 2)
            if chrome.usesMaterial {
                shape.fill(.ultraThinMaterial)
            } else {
                shape.fill(FachuanColor.card)
            }
        }
        .overlay {
            RoundedRectangle(cornerRadius: FachuanRadius.panel + 2)
                .stroke(
                    chrome.usesStrongBorder ? FachuanColor.borderStrong : FachuanColor.border.opacity(chrome.borderOpacity),
                    lineWidth: chrome.borderWidth
                )
        }
        .onAppear { isFocused = true }
        .onExitCommand { onDismiss() }
    }

    private func sendToDraft() {
        // C-12：发送入口再次校验隐私锁状态（按钮禁用与状态切换之间存在竞态窗口）。
        guard !isPrivacyBlocked else {
            prompt = ""
            onDismiss()
            return
        }
        let trimmed = prompt.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        model.ingestEcosystemPrompt(trimmed, autoSend: false)
        prompt = ""
        onDismiss()
    }

    private func sendDirectly() {
        // C-12：直接发送入口再次校验隐私锁状态，锁定时绝不向已登录 Store 提交消息。
        guard !isPrivacyBlocked else {
            prompt = ""
            onDismiss()
            return
        }
        let trimmed = prompt.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, canDirectSend else { return }
        model.ingestEcosystemPrompt(trimmed, autoSend: true)
        prompt = ""
        onDismiss()
    }
}
#endif
