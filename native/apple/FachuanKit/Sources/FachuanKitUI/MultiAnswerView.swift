// 多答并排：一轮里多个 agentKind 的回答各占一栏，栏头标 agent 与模型。
//
// 单 kind（或只有一条）时不套分栏容器——直接按顺序堆叠，与引入多答前一致；
// 容器宽 >= 600 时并排 2~3 列（用 ViewThatFits 量宽度而不引入 GeometryReader），
// 窄了就上下堆叠。组内的工具消息按 agentKind 归到各自栏里。
import SwiftUI
import FachuanKit

public struct MultiAnswerView: View {
    public let messages: [CopilotMessage]
    public let userName: String?
    public let onRate: ((Int, String) -> Void)?
    public let onRegenerate: ((Int, RegenerateMode) -> Void)?
    public let onCancelTool: ((String) -> Void)?
    public let onInsertToDraft: ((String) -> Void)?
    public let onEditAndResend: ((CopilotMessage) -> Void)?
    public let onCopyToNewSession: ((String) -> Void)?
    public let evidenceScope: SessionScope?
    public let onQuoteEvidence: ((SelectionQuote) -> Void)?
    public let onInsertExcerpt: ((String) -> Void)?
    public let onOpenSource: ((String, Int, Citation) -> Void)?
    public let onOpenCandidateDraft: ((CopilotMessage) -> Void)?
    public let onSaveAsMemoryNote: ((CopilotMessage) -> Void)?
    public let onOpenRewrite: ((String, RewriteArgs) -> Void)?
    public let isScrolling: (() -> Bool)?
    public let liveStreamBuffer: ((String) -> StreamingMessageBuffer?)?
    /// 分栏用量账本（多答栏头 `LaneUsageChipView` 读取完成态每栏数字）；nil = 不挂用量徽标
    /// （旧构造调用零破坏；默认 nil，生产在 `BotChatView+MessageStream` 传 `.shared`）。
    public let ledger: TurnStatsLedger?

    public init(
        messages: [CopilotMessage],
        userName: String? = nil,
        onRate: ((Int, String) -> Void)? = nil,
        onRegenerate: ((Int, RegenerateMode) -> Void)? = nil,
        onCancelTool: ((String) -> Void)? = nil,
        onInsertToDraft: ((String) -> Void)? = nil,
        onEditAndResend: ((CopilotMessage) -> Void)? = nil,
        onCopyToNewSession: ((String) -> Void)? = nil,
        evidenceScope: SessionScope? = nil,
        onQuoteEvidence: ((SelectionQuote) -> Void)? = nil,
        onInsertExcerpt: ((String) -> Void)? = nil,
        onOpenSource: ((String, Int, Citation) -> Void)? = nil,
        onOpenCandidateDraft: ((CopilotMessage) -> Void)? = nil,
        onSaveAsMemoryNote: ((CopilotMessage) -> Void)? = nil,
        onOpenRewrite: ((String, RewriteArgs) -> Void)? = nil,
        isScrolling: (() -> Bool)? = nil,
        liveStreamBuffer: ((String) -> StreamingMessageBuffer?)? = nil,
        ledger: TurnStatsLedger? = nil
    ) {
        self.messages = messages
        self.userName = userName
        self.onRate = onRate
        self.onRegenerate = onRegenerate
        self.onCancelTool = onCancelTool
        self.onInsertToDraft = onInsertToDraft
        self.onEditAndResend = onEditAndResend
        self.onCopyToNewSession = onCopyToNewSession
        self.evidenceScope = evidenceScope
        self.onQuoteEvidence = onQuoteEvidence
        self.onInsertExcerpt = onInsertExcerpt
        self.onOpenSource = onOpenSource
        self.onOpenCandidateDraft = onOpenCandidateDraft
        self.onSaveAsMemoryNote = onSaveAsMemoryNote
        self.onOpenRewrite = onOpenRewrite
        self.isScrolling = isScrolling
        self.liveStreamBuffer = liveStreamBuffer
        self.ledger = ledger
    }

    private struct AnswerColumn: Identifiable {
        let id: String
        let agentKind: String
        let model: String?
        let messages: [CopilotMessage]
    }

    /// 与 Web `domain/dual.ts` 的 `DEFAULT_AGENT_KIND` 同值：缺 agentKind 的旧消息归 `pi`。
    private static let defaultAgentKind = "pi"

    private static func kind(of message: CopilotMessage) -> String {
        let trimmed = (message.agentKind ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? defaultAgentKind : trimmed
    }

    private var visibleMessages: [CopilotMessage] {
        // 与 Web `domain/dual.ts` 一致：synthesis 归 SynthesisCard 展示，不进入普通多栏并列对比。
        messages.filter { $0.agentKind?.trimmingCharacters(in: .whitespacesAndNewlines) != "synthesis" }
    }

    private var assistantKindCount: Int {
        Set(visibleMessages.filter { $0.role == .assistant }.map(Self.kind(of:))).count
    }

    private var columns: [AnswerColumn] {
        var order: [String] = []
        var grouped: [String: [CopilotMessage]] = [:]
        for message in visibleMessages {
            let kind = Self.kind(of: message)
            if grouped[kind] == nil { order.append(kind) }
            grouped[kind, default: []].append(message)
        }
        return order.map { kind in
            let items = grouped[kind] ?? []
            let model = items.compactMap(\.model).first(where: { !$0.isEmpty })
            return AnswerColumn(id: kind, agentKind: kind, model: model, messages: items)
        }
    }

    public var body: some View {
        if assistantKindCount <= 1 {
            VStack(alignment: .leading, spacing: FachuanSpacing.lg) {
                ForEach(visibleMessages) { message in
                    row(message)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        } else {
            ViewThatFits(in: .horizontal) {
                columnsLayout(perRow: min(3, max(2, columns.count)))
                    .frame(minWidth: 600, alignment: .leading)
                columnsLayout(perRow: 1)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    @ViewBuilder
    private func columnsLayout(perRow: Int) -> some View {
        let columns = self.columns
        let step = max(1, perRow)
        VStack(alignment: .leading, spacing: FachuanSpacing.lg) {
            ForEach(Array(stride(from: 0, to: columns.count, by: step)), id: \.self) { start in
                let row = Array(columns[start..<min(start + step, columns.count)])
                if step == 1 {
                    columnView(row[0])
                } else {
                    HStack(alignment: .top, spacing: FachuanSpacing.md) {
                        ForEach(row) { column in
                            columnView(column)
                        }
                    }
                }
            }
        }
    }

    private func columnView(_ column: AnswerColumn) -> some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            HStack(spacing: FachuanSpacing.xs) {
                Text(agentLabel(column.agentKind))
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(1)
                    .padding(.horizontal, FachuanSpacing.sm)
                    .padding(.vertical, 2)
                    .background(FachuanColor.muted, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
                    .overlay(
                        RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                            .stroke(FachuanColor.border, lineWidth: 1)
                    )
                if let model = column.model {
                    Text(model)
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .lineLimit(1)
                }
                // 分栏用量（对标 Web `LaneUsageChip`）：多答就是为了比较，栏头必须能看出谁快、
                // 谁花费多、缓存命中多少。读完成态静态账（该栏 doneAt 落下后才显示），
                // 流式期间由底部 `TurnStatsFooterView` 承担，栏头不随高频增量重绘。
                if let ledger, let bubbleID = column.messages.last(where: { $0.role == .assistant })?.id {
                    LaneUsageChipView(
                        kind: column.agentKind,
                        stats: ledger.laneStats(forBubbleID: bubbleID, lane: column.agentKind),
                        model: column.model
                    )
                }
                Spacer(minLength: 0)
            }
            ForEach(column.messages) { message in
                row(message)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func row(_ message: CopilotMessage) -> MessageRow {
        MessageRow(
            message: message,
            userName: userName,
            onRate: onRate,
            onRegenerate: onRegenerate,
            onCancelTool: onCancelTool,
            onInsertToDraft: onInsertToDraft,
            onEditAndResend: onEditAndResend,
            onCopyToNewSession: onCopyToNewSession,
            evidenceScope: evidenceScope,
            onQuoteEvidence: onQuoteEvidence,
            onInsertExcerpt: onInsertExcerpt,
            onOpenSource: onOpenSource,
            onOpenCandidateDraft: onOpenCandidateDraft,
            onSaveAsMemoryNote: onSaveAsMemoryNote,
            onOpenRewrite: onOpenRewrite,
            isScrolling: isScrolling,
            liveStreamBuffer: message.streaming ? liveStreamBuffer?(message.id) : nil
        )
    }

    private func agentLabel(_ kind: String) -> String {
        switch kind {
        case "pi": return "Pi"
        case "dsh": return "DeepSeek Harness"
        case "openai-agents": return "OpenAI Agents"
        case "antigravity": return "Antigravity"
        case "claude-agent": return "Claude Agent"
        case "qoder": return "Qoder"
        case "pydantic-ai": return "Pydantic AI"
        case "synthesis": return "综合结论"
        default: return kind
        }
    }
}

#Preview("Multi answers") {
    ScrollView {
        MultiAnswerView(messages: [
            CopilotMessage(
                role: .tool, content: "检索示例合同", agentKind: "pi",
                toolName: "search_contract", toolState: .ok
            ),
            CopilotMessage(
                role: .assistant, content: "示例回答一：违约金比例为 10%。",
                agentKind: "pi", model: "kimi-2.6"
            ),
            CopilotMessage(
                role: .assistant, content: "示例回答二：建议补充履行期限。",
                agentKind: "dsh", model: "kimi-2.6"
            ),
        ])
        .padding()
        .frame(width: 700)
    }
    .background(FachuanColor.background)
}
