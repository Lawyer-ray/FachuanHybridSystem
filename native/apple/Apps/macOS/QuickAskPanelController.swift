#if os(macOS)
import AppKit
import SwiftUI
import FachuanKit
import FachuanKitUI

/// Spotlight 风格的全局悬浮速问面板（`⌥Space` 唤出，可在 Word / PDF / 微信之上直接速问或粘条款）。
@MainActor
final class QuickAskPanelController {
    static let shared = QuickAskPanelController()

    private var panel: NSPanel?

    func toggle(model: AppModel) {
        if let panel, panel.isVisible {
            panel.orderOut(nil)
            return
        }
        show(model: model)
    }

    func show(model: AppModel) {
        let content = QuickAskPanelView(model: model) { [weak self] in
            self?.dismiss()
        }
        let hosting = NSHostingController(rootView: content)

        let targetPanel: NSPanel
        if let existing = panel {
            existing.contentViewController = hosting
            targetPanel = existing
        } else {
            let created = NSPanel(
                contentRect: NSRect(x: 0, y: 0, width: 580, height: 170),
                styleMask: [.titled, .fullSizeContentView, .nonactivatingPanel],
                backing: .buffered,
                defer: false
            )
            created.titleVisibility = .hidden
            created.titlebarAppearsTransparent = true
            created.isMovableByWindowBackground = true
            created.level = .floating
            created.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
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
        targetPanel.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func dismiss() {
        panel?.orderOut(nil)
    }
}

private struct QuickAskPanelView: View {
    @Bindable var model: AppModel
    let onDismiss: () -> Void

    @State private var prompt = ""
    @FocusState private var isFocused: Bool

    private var canDirectSend: Bool {
        guard let store = model.store else { return false }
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
                    .foregroundStyle(FachuanColor.statusPurpleFg)
                Text("法穿SI Copilot 速问")
                    .font(FachuanType.lead)
                    .foregroundStyle(FachuanColor.foreground)
                Spacer()
                Text("⌥Space / Esc 关闭")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }

            if model.user == nil {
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
                    .background(FachuanColor.card.opacity(0.85), in: RoundedRectangle(cornerRadius: FachuanRadius.card))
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
        .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: FachuanRadius.panel + 2))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.panel + 2)
                .stroke(FachuanColor.border.opacity(0.8), lineWidth: 1)
        )
        .onAppear { isFocused = true }
        .onExitCommand { onDismiss() }
    }

    private func sendToDraft() {
        let trimmed = prompt.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        model.ingestEcosystemPrompt(trimmed, autoSend: false)
        prompt = ""
        onDismiss()
    }

    private func sendDirectly() {
        let trimmed = prompt.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, canDirectSend else { return }
        model.ingestEcosystemPrompt(trimmed, autoSend: true)
        prompt = ""
        onDismiss()
    }
}
#endif
