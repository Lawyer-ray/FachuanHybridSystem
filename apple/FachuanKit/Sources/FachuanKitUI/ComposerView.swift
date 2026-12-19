// 输入区：多行输入 + 附件 + 发送/停止。中文输入法 PIT-006：不把裸 Enter 当发送。
import SwiftUI

public struct ComposerView: View {
    @Binding private var text: String
    private let isStreaming: Bool
    private let onSend: () -> Void
    private let onStop: () -> Void
    private let onPickAttachment: () -> Void

    public init(
        text: Binding<String>,
        isStreaming: Bool,
        onSend: @escaping () -> Void,
        onStop: @escaping () -> Void,
        onPickAttachment: @escaping () -> Void
    ) {
        self._text = text
        self.isStreaming = isStreaming
        self.onSend = onSend
        self.onStop = onStop
        self.onPickAttachment = onPickAttachment
    }

    private var trimmedText: String {
        text.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var canSend: Bool {
        !isStreaming && !trimmedText.isEmpty
    }

    public var body: some View {
        HStack(alignment: .bottom, spacing: FachuanSpacing.sm) {
            attachmentButton
            inputField
            actionButton
        }
        .padding(.horizontal, FachuanSpacing.md)
        .padding(.vertical, FachuanSpacing.sm)
        .background(FachuanColor.background)
    }

    private var attachmentButton: some View {
        Button(action: onPickAttachment) {
            Image(systemName: "paperclip")
                .font(FachuanType.body)
                .foregroundStyle(FachuanColor.mutedForeground)
                .frame(width: 32, height: 32)
                .background(
                    FachuanColor.muted,
                    in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                )
        }
        .buttonStyle(.plain)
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
                .frame(minHeight: 36, maxHeight: 120)
                .padding(.vertical, 4)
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
        .padding(.horizontal, FachuanSpacing.xs)
        .background(
            FachuanColor.card,
            in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
    }

    @ViewBuilder
    private var actionButton: some View {
        if isStreaming {
            Button(action: onStop) {
                Image(systemName: "stop.fill")
                    .font(FachuanType.small)
                    .foregroundStyle(Color.white)
                    .frame(width: 32, height: 32)
                    .background(
                        FachuanColor.destructive,
                        in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                    )
            }
            .buttonStyle(.plain)
            .accessibilityLabel("停止")
        } else {
            Button(action: onSend) {
                Image(systemName: "arrow.up")
                    .font(FachuanType.small.weight(.semibold))
                    .foregroundStyle(canSend ? FachuanColor.primaryForeground : FachuanColor.mutedForeground)
                    .frame(width: 32, height: 32)
                    .background(
                        canSend ? FachuanColor.primary : FachuanColor.muted,
                        in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                    )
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
            ComposerView(
                text: $emptyText,
                isStreaming: false,
                onSend: {},
                onStop: {},
                onPickAttachment: {}
            )
            ComposerView(
                text: $draftText,
                isStreaming: true,
                onSend: {},
                onStop: {},
                onPickAttachment: {}
            )
        }
        .padding(.vertical)
        .background(FachuanColor.background)
    }
}

#Preview("Composer") {
    ComposerPreview()
}
