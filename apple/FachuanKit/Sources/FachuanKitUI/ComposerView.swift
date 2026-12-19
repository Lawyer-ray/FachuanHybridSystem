// 输入区：统一圆角面板（附件 + 多行输入 + 发送/停止/插话）。
// 中文输入法 PIT-006：不把裸 Enter 当发送（iOS 只点按钮；macOS 用 ⌘↩）。
import SwiftUI

public struct ComposerView: View {
    @Binding private var text: String
    private let isStreaming: Bool
    private let isEnabled: Bool
    private let isSteering: Bool
    private let canSteer: Bool
    private let onSend: () -> Void
    private let onStop: () -> Void
    private let onSteer: (String) -> Void
    private let onFollowUp: ((String) -> Void)?
    private let onPickAttachment: () -> Void

    public init(
        text: Binding<String>,
        isStreaming: Bool,
        isEnabled: Bool = true,
        isSteering: Bool = false,
        canSteer: Bool = true,
        onSend: @escaping () -> Void,
        onStop: @escaping () -> Void,
        onSteer: @escaping (String) -> Void = { _ in },
        onFollowUp: ((String) -> Void)? = nil,
        onPickAttachment: @escaping () -> Void
    ) {
        self._text = text
        self.isStreaming = isStreaming
        self.isEnabled = isEnabled
        self.isSteering = isSteering
        self.canSteer = canSteer
        self.onSend = onSend
        self.onStop = onStop
        self.onSteer = onSteer
        self.onFollowUp = onFollowUp
        self.onPickAttachment = onPickAttachment
    }

    private var trimmedText: String {
        text.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var canSend: Bool {
        isEnabled && !isStreaming && !trimmedText.isEmpty && !isSteering
    }

    private var canSteerNow: Bool {
        isEnabled && isStreaming && canSteer && !trimmedText.isEmpty && !isSteering
    }

    /// 提交当前输入：流式中 → 插话（steer）；否则 → 发送。
    private func submit() {
        if isStreaming {
            guard canSteerNow else { return }
            let value = trimmedText
            text = ""
            onSteer(value)
        } else {
            guard canSend else { return }
            onSend()
        }
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .bottom, spacing: FachuanSpacing.sm) {
                attachmentButton
                inputField
                actionButton
            }
            if isStreaming {
                hintRow
            }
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

    private var hintRow: some View {
        HStack(spacing: FachuanSpacing.xs) {
            Text(canSteer ? "生成中 · 输入可插话，下一段生效" : "生成中 · 当前后端不支持插话")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
            Spacer()
            if let onFollowUp, canSteer, !trimmedText.isEmpty {
                Button("本轮结束后追问") {
                    let value = trimmedText
                    text = ""
                    onFollowUp(value)
                }
                .font(FachuanType.micro)
                .buttonStyle(.plain)
                .foregroundStyle(FachuanColor.statusBlueFg)
                .disabled(isSteering)
            }
        }
        .padding(.top, 4)
        .padding(.horizontal, 4)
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

    private var placeholder: String {
        if isStreaming {
            return canSteer ? "插话：本轮下一段生效…" : "生成中…"
        }
        return "发消息给法穿 Bot…"
    }

    private var inputField: some View {
        ZStack(alignment: .topLeading) {
            if text.isEmpty {
                Text(placeholder)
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
                    let ready = isStreaming ? canSteerNow : canSend
                    guard ready else { return .handled }
                    submit()
                    return .handled
                }
                #endif
        }
    }

    @ViewBuilder
    private var actionButton: some View {
        if isStreaming {
            HStack(spacing: 6) {
                Button(action: onStop) {
                    Image(systemName: "stop.fill")
                        .font(.system(size: 11, weight: .bold))
                        .foregroundStyle(Color.white)
                        .frame(width: 28, height: 28)
                        .background(FachuanColor.destructive, in: Circle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("停止")

                if canSteer {
                    Button(action: submit) {
                        Group {
                            if isSteering {
                                ProgressView().controlSize(.mini)
                            } else {
                                Image(systemName: "bolt.fill")
                                    .font(.system(size: 11, weight: .bold))
                            }
                        }
                        .foregroundStyle(canSteerNow ? FachuanColor.primaryForeground : FachuanColor.mutedForeground)
                        .frame(width: 28, height: 28)
                        .background(canSteerNow ? FachuanColor.primary : FachuanColor.muted, in: Circle())
                    }
                    .buttonStyle(.plain)
                    .disabled(!canSteerNow)
                    .accessibilityLabel("插话")
                    .help("插话：本轮工具调用后、下次模型调用前生效")
                }
            }
        } else {
            Button(action: submit) {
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
    @State private var steerText = "顺便查一下这个案子的保全期限"

    var body: some View {
        VStack(spacing: FachuanSpacing.lg) {
            ComposerView(text: $emptyText, isStreaming: false, onSend: {}, onStop: {}, onPickAttachment: {})
            ComposerView(text: $draftText, isStreaming: true, onSend: {}, onStop: {}, onPickAttachment: {})
            ComposerView(text: $steerText, isStreaming: true, onSend: {}, onStop: {},
                         onSteer: { _ in }, onFollowUp: { _ in }, onPickAttachment: {})
        }
        .padding(.vertical)
        .background(FachuanColor.background)
    }
}

#Preview("Composer") {
    ComposerPreview()
}
