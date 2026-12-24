// 工具行：六态图标 + 折叠摘要（短名 / 状态词 / 耗时 / 停止）；
// 展开看改写 diff、入参（美化 JSON）与 `ToolContent.format` 后的返回原文。
import SwiftUI
import FachuanKit

public struct ToolRowView: View {
    public let message: CopilotMessage
    public let onCancelTool: ((String) -> Void)?
    public let onOpenRewrite: ((String, RewriteArgs) -> Void)?

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var expanded = false

    public init(
        message: CopilotMessage,
        onCancelTool: ((String) -> Void)? = nil,
        onOpenRewrite: ((String, RewriteArgs) -> Void)? = nil
    ) {
        self.message = message
        self.onCancelTool = onCancelTool
        self.onOpenRewrite = onOpenRewrite
    }

    private var state: ToolState {
        ToolView.state(of: message)
    }

    /// 改写类工具只在结算（ok / error）后画 diff：运行中参数还没长全，画出来是半截。
    private var settledRewrite: RewriteArgs? {
        guard state == .ok || state == .error else { return nil }
        guard DiffModel.isRewriteTool(message.toolName) else { return nil }
        return DiffModel.rewriteArgs(from: message.toolArgs)
    }

    private var rewriteOutcome: RewriteOutcome? {
        ToolView.rewriteOutcome(for: message)
    }

    public var body: some View {
        let shape = RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
        return VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            header
            if expanded {
                expandedContent
            }
        }
        .padding(.horizontal, FachuanSpacing.sm)
        .padding(.vertical, FachuanSpacing.sm)
        .background(FachuanColor.muted.opacity(0.45), in: shape)
        .overlay(
            shape.strokeBorder(
                state == .error ? FachuanColor.statusRed.opacity(0.35) : FachuanColor.border.opacity(0.65),
                lineWidth: 0.5
            )
        )
    }

    private var header: some View {
        let (stateText, tone) = ToolView.label(for: state)
        let name = ToolView.shortName(message.toolName)
        return HStack(spacing: FachuanSpacing.xs) {
            Button {
                FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.15)) {
                    expanded.toggle()
                }
            } label: {
                HStack(spacing: FachuanSpacing.xs) {
                    Image(systemName: expanded ? "chevron.down" : "chevron.right")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .accessibilityHidden(true)
                    stateIcon
                        .frame(width: 12, height: 12)
                    Text(name)
                        .font(FachuanType.meta.weight(.medium))
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(1)
                    Text(stateText)
                        .font(FachuanType.micro)
                        .foregroundStyle(toneColor(tone))
                    if let duration = ToolView.durationText(message) {
                        Text(duration)
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .monospacedDigit()
                    }
                }
            }
            .buttonStyle(.plain)
            .accessibilityLabel("\(name)，\(stateText)")
            Spacer(minLength: 0)
            if let rewrite = settledRewrite, let onOpenRewrite {
                Button("审阅修订") { onOpenRewrite(message.id, rewrite) }
                    .font(FachuanType.micro.weight(.medium))
                    .buttonStyle(.plain)
                    .foregroundStyle(FachuanColor.statusBlueFg)
                    .help("在成果区检查器中逐条审阅修订差异")
            }
            if state == .running, let callId = message.toolCallId, let onCancelTool {
                Button("停止") { onCancelTool(callId) }
                    .font(FachuanType.micro)
                    .buttonStyle(.plain)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .help("只取消这一个工具调用，不影响本轮")
            }
        }
    }

    @ViewBuilder
    private var stateIcon: some View {
        switch state {
        case .preparing:
            Circle()
                // a11y-allow-nontext-alpha: 8pt 装饰圆点（SC 1.4.11 非文本 3:1，已过）
                .fill(FachuanColor.mutedForeground.opacity(0.4))
                .frame(width: 8, height: 8)
        case .running:
            ProgressView()
                .controlSize(.mini)
        case .paused:
            Image(systemName: "pause.fill")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.statusYellowFg)
                .accessibilityHidden(true)
        case .ok:
            Image(systemName: "checkmark")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.statusGreenFg)
                .accessibilityHidden(true)
        case .error:
            Image(systemName: "xmark")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.statusRedFg)
                .accessibilityHidden(true)
        case .stopped:
            Image(systemName: "minus")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityHidden(true)
        }
    }

    @ViewBuilder
    private var expandedContent: some View {
        let output = ToolRedaction.redactText(ToolContent.format(message.content))
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            if let rewrite = settledRewrite {
                if let outcome = rewriteOutcome {
                    Text(outcome.caption)
                        .font(FachuanType.micro)
                        .foregroundStyle(outcomeColor(outcome))
                }
                DiffView(original: rewrite.original, replacement: rewrite.replacement, filename: rewrite.filename)
            }
            if let args = message.toolArgs {
                VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                    Text("入参")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                    ScrollView {
                        Text(prettyArgs(ToolRedaction.redactArgs(args)))
                            .font(FachuanType.meta.monospaced())
                            .foregroundStyle(FachuanColor.foreground)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .frame(maxHeight: 160)
                }
            }
            if !output.isEmpty {
                VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                    Text("返回")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                    ScrollView {
                        Text(output)
                            .font(FachuanType.meta.monospaced())
                            .foregroundStyle(FachuanColor.foreground)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .frame(maxHeight: 280)
                }
            }
            if output.isEmpty {
                if state == .error {
                    Text("工具失败，未返回内容")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.statusRedFg)
                } else if state == .stopped {
                    Text("已取消，无返回内容")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                } else if settledRewrite == nil && message.toolArgs == nil {
                    Text("（无返回内容）")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
            }
        }
        .padding(.top, FachuanSpacing.xs)
    }

    private func outcomeColor(_ outcome: RewriteOutcome) -> Color {
        switch outcome {
        case .applied: return FachuanColor.statusGreenFg
        case .attemptFailed: return FachuanColor.statusRedFg
        case .attemptUnconfirmed: return FachuanColor.statusYellowFg
        }
    }

    /// 入参美化：对象按键排序逐行展开；其余走同一个 `fachuanReadableJSON`。
    /// 改写工具的长文 original/replacement 已在 DiffView 展示，这里折叠为占位避免重复倾倒。
    private func prettyArgs(_ args: JSONValue) -> String {
        if case .object(let fields) = args, !fields.isEmpty {
            return fields.keys.sorted().map { key in
                if DiffModel.isRewriteTool(message.toolName), key == "original" || key == "replacement" {
                    return "\(key): （见上方修订）"
                }
                return "\(key): \(fachuanReadableJSON(fields[key] ?? .null))"
            }.joined(separator: "\n")
        }
        return fachuanReadableJSON(args)
    }

    private func toneColor(_ tone: ToolStateTone) -> Color {
        switch tone {
        case .muted: return FachuanColor.mutedForeground
        case .ok: return FachuanColor.statusGreenFg
        case .warn: return FachuanColor.statusYellowFg
        case .error: return FachuanColor.statusRedFg
        }
    }
}

/// 同轮连续工具的折叠视图：折叠时只显示按真实动作归类的摘要，展开后可看对象、步骤、耗时、失败原因与取消动作。
public struct ToolActivityGroupView: View {
    public let summary: ToolActivitySummary
    public let onCancelTool: ((String) -> Void)?
    public let onOpenRewrite: ((String, RewriteArgs) -> Void)?

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var expanded: Bool

    public init(
        summary: ToolActivitySummary,
        initiallyExpanded: Bool = false,
        onCancelTool: ((String) -> Void)? = nil,
        onOpenRewrite: ((String, RewriteArgs) -> Void)? = nil
    ) {
        self.summary = summary
        self.onCancelTool = onCancelTool
        self.onOpenRewrite = onOpenRewrite
        _expanded = State(initialValue: initiallyExpanded)
    }

    public var body: some View {
        let shape = RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
        return VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            Button {
                FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.15)) {
                    expanded.toggle()
                }
            } label: {
                HStack(spacing: FachuanSpacing.xs) {
                    Image(systemName: expanded ? "chevron.down" : "chevron.right")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .accessibilityHidden(true)
                    if summary.isActive {
                        ProgressView()
                            .controlSize(.mini)
                    } else if summary.hasFailure {
                        Image(systemName: "exclamationmark.triangle")
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.statusRedFg)
                            .accessibilityHidden(true)
                    } else {
                        Image(systemName: "checkmark")
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.statusGreenFg)
                            .accessibilityHidden(true)
                    }
                    Text(summary.headline)
                        .font(FachuanType.meta.weight(.medium))
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(2)
                        .multilineTextAlignment(.leading)
                    Spacer(minLength: 0)
                }
            }
            .buttonStyle(.plain)
            .accessibilityLabel(summary.headline)
            .accessibilityHint(expanded ? "收起工具步骤" : "展开查看工具步骤")

            if expanded {
                VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                    ForEach(summary.steps) { step in
                        ToolActivityStepRow(step: step, onCancelTool: onCancelTool, onOpenRewrite: onOpenRewrite)
                    }
                }
                .padding(.top, FachuanSpacing.xs)
            }
        }
        .padding(.horizontal, FachuanSpacing.sm)
        .padding(.vertical, FachuanSpacing.sm)
        .background(FachuanColor.muted.opacity(0.45), in: shape)
        .overlay(
            shape.strokeBorder(
                summary.hasFailure ? FachuanColor.statusRed.opacity(0.35) : FachuanColor.border.opacity(0.65),
                lineWidth: 0.5
            )
        )
    }
}

private struct ToolActivityStepRow: View {
    let step: ToolActivityStep
    let onCancelTool: ((String) -> Void)?
    let onOpenRewrite: ((String, RewriteArgs) -> Void)?

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: FachuanSpacing.xs) {
                Image(systemName: iconName)
                    .font(FachuanType.micro)
                    .foregroundStyle(iconColor)
                    .frame(width: 12)
                    .accessibilityHidden(true)
                Text(step.toolName)
                    .font(FachuanType.meta.weight(.medium))
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                Text(step.stateText)
                    .font(FachuanType.micro)
                    .foregroundStyle(iconColor)
                if let duration = step.durationText {
                    Text(duration)
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .monospacedDigit()
                }
                Spacer(minLength: 0)
                if let rewrite = step.rewriteArgs, let onOpenRewrite {
                    Button("审阅修订") { onOpenRewrite(step.id, rewrite) }
                        .font(FachuanType.micro.weight(.medium))
                        .buttonStyle(.plain)
                        .foregroundStyle(FachuanColor.statusBlueFg)
                }
                if let callId = step.cancelCallId, let onCancelTool {
                    Button("停止") { onCancelTool(callId) }
                        .font(FachuanType.micro)
                        .buttonStyle(.plain)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .help("只取消这一个工具调用，不影响本轮")
                }
            }
            if let object = step.objectText, !object.isEmpty {
                Text("对象：\(object)")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .textSelection(.enabled)
            }
            if let caption = step.rewriteCaption, !caption.isEmpty {
                Text(caption)
                    .font(FachuanType.micro)
                    .foregroundStyle(rewriteCaptionColor(caption))
            }
            if let reason = step.failureReason, !reason.isEmpty {
                Text("失败原因：\(reason)")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.statusRedFg)
                    .textSelection(.enabled)
            }
        }
        .padding(.vertical, 2)
    }

    private var iconName: String {
        switch step.state {
        case .preparing: return "circle"
        case .running: return "arrow.triangle.2.circlepath"
        case .paused: return "pause.fill"
        case .ok: return "checkmark"
        case .error: return "xmark"
        case .stopped: return "minus"
        }
    }

    private var iconColor: Color {
        switch step.state {
        case .ok: return FachuanColor.statusGreenFg
        case .error: return FachuanColor.statusRedFg
        case .running, .paused, .preparing: return FachuanColor.statusYellowFg
        case .stopped: return FachuanColor.mutedForeground
        }
    }

    private func rewriteCaptionColor(_ caption: String) -> Color {
        if caption.hasPrefix("已写回") { return FachuanColor.statusGreenFg }
        if caption.contains("工具失败") { return FachuanColor.statusRedFg }
        return FachuanColor.statusYellowFg
    }
}

#Preview("Tool rows") {
    ScrollView {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            ToolRowView(message: CopilotMessage(
                role: .tool,
                content: String(repeating: "工具返回内容", count: 30),
                toolName: "mcp__fachuan__read_contract",
                toolState: .ok,
                toolStartedAt: Date().addingTimeInterval(-1.2),
                toolEndedAt: Date(),
                toolArgs: .object(["path": .string("示例采购合同.pdf")])
            ))
            ToolRowView(message: CopilotMessage(
                role: .tool,
                content: String(repeating: "改写结果", count: 20),
                toolName: "mcp__fachuan__rewrite_folder_file",
                toolState: .ok,
                toolStartedAt: Date().addingTimeInterval(-0.8),
                toolEndedAt: Date(),
                toolArgs: .object([
                    "subpath": .string("示例采购合同.docx"),
                    "original": .string("第一条 甲方应于 5 日内支付预付款。\n第二条 每日按千分之一支付违约金。"),
                    "replacement": .string("第一条 甲方应于 5 日内支付预付款。\n第二条 每日按千分之三支付违约金。"),
                ])
            ))
            ToolRowView(message: CopilotMessage(
                role: .tool,
                content: "",
                toolName: "mcp__fachuan__search_cases",
                toolCallId: "call-1",
                toolState: .running
            ), onCancelTool: { _ in })
        }
        .padding()
    }
    .background(FachuanColor.background)
}
