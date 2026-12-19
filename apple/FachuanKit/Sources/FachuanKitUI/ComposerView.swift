// 输入区：统一圆角面板（附件 + 多行输入 + 发送/停止）。中文输入法 PIT-006：不把裸 Enter 当发送。
import SwiftUI

public struct ComposerView: View {
    @Binding private var text: String
    private let isStreaming: Bool
    private let isEnabled: Bool
    private let onSend: () -> Void
    private let onStop: () -> Void
    private let onPickAttachment: () -> Void

    public init(
        text: Binding<String>,
        isStreaming: Bool,
        isEnabled: Bool = true,
        onSend: @escaping () -> Void,
        onStop: @escaping () -> Void,
        onPickAttachment: @escaping () -> Void
    ) {
        self._text = text
        self.isStreaming = isStreaming
        self.isEnabled = isEnabled
        self.onSend = onSend
        self.onStop = onStop
        self.onPickAttachment = onPickAttachment
    }

    private var trimmedText: String {
        text.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var canSend: Bool {
        isEnabled && !isStreaming && !trimmedText.isEmpty
    }

    public var body: some View {
        HStack(alignment: .bottom, spacing: FachuanSpacing.sm) {
            attachmentButton
            inputField
            actionButton
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .background(
            FachuanColor.card,
            in: RoundedRectangle(cornerRadius: FachuanRadius.panel)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.panel)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
        .shadow(color: Color.black.opacity(0.04), radius: 4, x: 0, y: 2)
        .padding(.horizontal, FachuanSpacing.lg)
        .padding(.vertical, FachuanSpacing.md)
    }

    private var attachmentButton: some View {
        Button(action: onPickAttachment) {
            Image(systemName: "paperclip")
                .font(FachuanType.body)
                .foregroundStyle(FachuanColor.mutedForeground)
                .frame(width: 28, height: 28)
        }
        .buttonStyle(.plain)
        .disabled(isStreaming || !isEnabled)
        .opacity(isStreaming || !isEnabled ? 0.4 : 1)
        .accessibilityLabel("添加附件")
    }

    private var inputField: some View {
        ZStack(alignment: .topLeading) {
            if text.isEmpty {
                Text("发消息给法穿 Bot…")
                    .font(FachuanType.body)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .padding(.horizontal, 5)
                    .padding(.vertical, 8)
                    .allowsHitTesting(false)
            }
            TextEditor(text: $text)
                .font(FachuanType.body)
                .foregroundStyle(FachuanColor.foreground)
                .scrollContentBackground(.hidden)
                .frame(minHeight: 36, maxHeight: 140)
                .padding(.vertical, 4)
                .disabled(!isEnabled)
                #if os(macOS)
                .onKeyPress { keyPress in
                    guard keyPress.key == .return,
                          keyPress.modifiers.contains(.command) else {
                        return .ignored
                    }
                    guard canSend else { return .handled }
                    onSend()
                    return .handled
                }
                #endif
        }
    }

    @ViewBuilder
    private var actionButton: some View {
        if isStreaming {
            Button(action: onStop) {
                Image(systemName: "stop.fill")
                    .font(.system(size: 11, weight: .bold))
                    .foregroundStyle(Color.white)
                    .frame(width: 28, height: 28)
                    .background(FachuanColor.destructive, in: Circle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("停止")
        } else {
            Button(action: onSend) {
                Image(systemName: "arrow.up")
                    .font(.system(size: 12, weight: .bold))
                    .foregroundStyle(canSend ? FachuanColor.primaryForeground : FachuanColor.mutedForeground)
                    .frame(width: 28, height: 28)
                    .background(canSend ? FachuanColor.primary : FachuanColor.muted, in: Circle())
            }
            .buttonStyle(.plain)
            .disabled(!canSend)
            .accessibilityLabel("发送")
        }
    }
}

private struct ComposerPreview: View {
    @State private var emptyText = ""
    @State private var draftText = "帮我审查这份合同的违约责任条款"

    var body: some View {
        VStack(spacing: FachuanSpacing.lg) {
            ComposerView(text: $emptyText, isStreaming: false, onSend: {}, onStop: {}, onPickAttachment: {})
            ComposerView(text: $draftText, isStreaming: true, onSend: {}, onStop: {}, onPickAttachment: {})
        }
        .padding(.vertical)
        .background(FachuanColor.background)
    }
}

#Preview("Composer") {
    ComposerPreview()
}
