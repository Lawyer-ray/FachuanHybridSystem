// 消息行：user 气泡右对齐、assistant 无卡片（orb + 正文）、tool 低调折叠行。
import Foundation
import SwiftUI
import FachuanKit

private struct ActiveCitation: Identifiable {
    let id = UUID()
    let citation: Citation
}

public struct MessageRow: View {
    public let message: CopilotMessage
    public let userName: String?
    public let onRate: ((Int, String) -> Void)?
    public let onRegenerate: ((Int, RegenerateMode) -> Void)?
    public let onCancelTool: ((String) -> Void)?

    @State private var thinkingExpanded: Bool
    @State private var copied = false
    @State private var activeCitation: ActiveCitation?

    public init(
        message: CopilotMessage,
        userName: String? = nil,
        onRate: ((Int, String) -> Void)? = nil,
        onRegenerate: ((Int, RegenerateMode) -> Void)? = nil,
        onCancelTool: ((String) -> Void)? = nil
    ) {
        self.message = message
        self.userName = userName
        self.onRate = onRate
        self.onRegenerate = onRegenerate
        self.onCancelTool = onCancelTool
        _thinkingExpanded = State(initialValue: !message.thinkingDone)
    }

    public var body: some View {
        switch message.role {
        case .user:
            if message.isLocalCopy {
                DisclosureGroup {
                    userRow
                } label: {
                    Label("本地提问副本 · 无编号可关联", systemImage: "doc.on.doc")
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
            } else { userRow }
        case .assistant:
            assistantRow
        case .tool:
            ToolRowView(message: message, onCancelTool: onCancelTool)
        }
    }

    // MARK: - User

    private var userRow: some View {
        HStack(alignment: .bottom, spacing: FachuanSpacing.sm) {
            Spacer(minLength: 48)
            VStack(alignment: .trailing, spacing: FachuanSpacing.xs) {
                userContextChips
                let trimmed = message.content.trimmingCharacters(in: .whitespacesAndNewlines)
                if !trimmed.isEmpty {
                    Text(message.content)
                        .font(FachuanType.body)
                        .foregroundStyle(FachuanColor.primaryForeground)
                        .textSelection(.enabled)
                        .multilineTextAlignment(.leading)
                        .padding(.horizontal, FachuanSpacing.md)
                        .padding(.vertical, FachuanSpacing.sm)
                        .background(
                            FachuanColor.primary,
                            in: UnevenRoundedRectangle(
                                topLeadingRadius: FachuanRadius.panel,
                                bottomLeadingRadius: FachuanRadius.panel,
                                bottomTrailingRadius: FachuanRadius.tag,
                                topTrailingRadius: FachuanRadius.panel
                            )
                        )
                        .fixedSize(horizontal: false, vertical: true)
                }
                if let createdAt = message.createdAt {
                    Text(fachuanClock(createdAt))
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .monospacedDigit()
                }
            }
            FachuanAvatar(name: userName, size: 24)
        }
    }

    @ViewBuilder
    private var userContextChips: some View {
        VStack(alignment: .trailing, spacing: FachuanSpacing.xs) {
            if let biz = message.bizHint {
                chip(
                    icon: "briefcase",
                    text: "\(biz.kind == "case" ? "本案" : "本委托") · \(biz.title)",
                    trailing: "#\(biz.refId)"
                )
            }
            if let page = message.pageHint, !page.isEmpty {
                chip(icon: "mappin", text: page, trailing: nil)
            }
            if let quote = message.quote, !quote.text.isEmpty {
                HStack(spacing: FachuanSpacing.xs) {
                    Image(systemName: "quote.opening")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                    Text(quote.text)
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .lineLimit(2)
                }
                .padding(.horizontal, FachuanSpacing.sm)
                .padding(.vertical, FachuanSpacing.xs)
                .frame(maxWidth: 320, alignment: .leading)
                .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
                .overlay(
                    RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                        .stroke(FachuanColor.border, lineWidth: 1)
                )
            }
            ForEach(Array(message.refs.enumerated()), id: \.offset) { _, ref in
                chip(icon: ref.isFolder ? "folder" : "doc.text", text: ref.name, trailing: nil)
            }
            ForEach(Array(message.attachmentNames.enumerated()), id: \.offset) { _, name in
                chip(icon: "paperclip", text: name, trailing: nil)
            }
        }
    }

    private func chip(icon: String, text: String, trailing: String?) -> some View {
        HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: icon)
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.foreground)
            Text(text)
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(1)
            if let trailing {
                Text(trailing)
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.foreground)
                    .monospacedDigit()
            }
        }
        .padding(.horizontal, FachuanSpacing.sm)
        .padding(.vertical, 3)
        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
    }

    // MARK: - Assistant

    private var assistantRow: some View {
        HStack(alignment: .top, spacing: FachuanSpacing.sm) {
            FachuanOrb(size: 24)
                .padding(.top, 1)
            VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
                if let model = message.model, !model.isEmpty {
                    Text(model)
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }

                if !message.thinking.isEmpty {
                    thinkingView
                }

                if !message.content.isEmpty {
                    MarkdownContentView(text: message.content, citations: message.citations, streaming: message.streaming) { citeNo in
                        openCitation(citeNo)
                    }
                } else if message.streaming && message.thinking.isEmpty {
                    StreamingDots()
                        .padding(.vertical, FachuanSpacing.sm)
                }

                if message.failed {
                    statusBadge("本轮未完成", bg: FachuanColor.statusRedBg, fg: FachuanColor.statusRedFg)
                }
                if message.truncated {
                    statusBadge("回答已中断", bg: FachuanColor.statusYellowBg, fg: FachuanColor.statusYellowFg)
                }

                if !message.citations.isEmpty {
                    citationsRow
                }

                if !message.streaming && (!message.content.isEmpty || message.serverId != nil) {
                    actionRow
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .popover(item: $activeCitation) { active in
                CitationPopover(citation: active.citation)
                    #if os(iOS)
                    .presentationCompactAdaptation(.popover)
                    #endif
            }
            Spacer(minLength: 0)
        }
    }

    private var thinkingView: some View {
        DisclosureGroup(isExpanded: $thinkingExpanded) {
            Text(message.thinking)
                .font(FachuanType.small)
                .foregroundStyle(FachuanColor.mutedForeground)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.top, FachuanSpacing.xs)
        } label: {
            HStack(spacing: FachuanSpacing.xs) {
                if !message.thinkingDone {
                    StreamingDots()
                }
                Text(message.thinkingDone ? "思考过程" : "正在思考…")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
        }
        .onChange(of: message.thinkingDone) { _, done in
            thinkingExpanded = !done
        }
    }

    /// 行内 `[Kn]` 与底部来源共用同一入口：按 citeNo 查当前消息的引用再打开同一个 CitationPopover。
    private func openCitation(_ citeNo: Int) {
        guard let citation = message.citations.first(where: { $0.citeNo == citeNo }) else { return }
        activeCitation = ActiveCitation(citation: citation)
    }

    private var citationsRow: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: FachuanSpacing.xs) {
                ForEach(uniqueCitations, id: \.citeNo) { citation in
                    Button {
                        openCitation(citation.citeNo)
                    } label: {
                        HStack(spacing: 3) {
                            Text("K\(citation.citeNo)")
                                .font(FachuanType.micro)
                                .foregroundStyle(FachuanColor.mutedForeground)
                                .monospacedDigit()
                            Text(citation.name)
                                .font(FachuanType.micro)
                                .foregroundStyle(FachuanColor.foreground)
                                .lineLimit(1)
                        }
                        .padding(.horizontal, FachuanSpacing.sm)
                        .padding(.vertical, 3)
                        .background(FachuanColor.muted, in: RoundedRectangle(cornerRadius: FachuanRadius.tag))
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("查看来源 \(citation.citeNo)：\(citation.name)")
                    .accessibilityIdentifier("bot.message.citation.\(citation.citeNo)")
                }
            }
        }
    }

    private var uniqueCitations: [Citation] {
        var seen = Set<Int>()
        return message.citations.filter { $0.citeNo > 0 && seen.insert($0.citeNo).inserted }
    }

    private var canRegenerate: Bool {
        guard message.role == .assistant, message.serverId != nil else { return false }
        if message.streaming { return false }
        return message.finishReason == nil || message.finishReason == "ok" || message.finishReason == "degraded"
    }

    private var canContinue: Bool {
        guard message.role == .assistant, message.serverId != nil, !message.streaming else { return false }
        if message.truncated { return true }
        return message.finishReason == "cancelled" || message.finishReason == "error"
    }

    private var actionRow: some View {
        HStack(spacing: FachuanSpacing.xs) {
            if canRegenerate, let serverId = message.serverId, let onRegenerate {
                buttonLabel(systemName: "arrow.clockwise", label: "重生成") {
                    onRegenerate(serverId, .regenerate)
                }
            }
            if canContinue, let serverId = message.serverId, let onRegenerate {
                buttonLabel(systemName: "arrow.uturn.forward", label: "继续写") {
                    onRegenerate(serverId, .continue)
                }
            }
            if !message.content.isEmpty {
                iconButton(systemName: copied ? "checkmark" : "doc.on.doc", label: "复制") {
                    fachuanCopy(message.content)
                    copied = true
                    DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { copied = false }
                }
                iconButton(systemName: "textformat", label: "复制纯文本") {
                    fachuanCopy(MarkdownPlainText.render(message.content))
                }
            }
            if let serverId = message.serverId {
                iconButton(
                    systemName: message.rating == "up" ? "hand.thumbsup.fill" : "hand.thumbsup",
                    label: "赞",
                    active: message.rating == "up"
                ) { onRate?(serverId, message.rating == "up" ? "none" : "up") }
                iconButton(
                    systemName: message.rating == "down" ? "hand.thumbsdown.fill" : "hand.thumbsdown",
                    label: "踩",
                    active: message.rating == "down"
                ) { onRate?(serverId, message.rating == "down" ? "none" : "down") }
            }
            if let createdAt = message.createdAt {
                Text(fachuanClock(createdAt))
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .monospacedDigit()
                    .padding(.leading, FachuanSpacing.xs)
            }
        }
    }

    private func buttonLabel(systemName: String, label: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 3) {
                Image(systemName: systemName).font(FachuanType.micro)
                Text(label).font(FachuanType.meta)
            }
            .foregroundStyle(FachuanColor.mutedForeground)
            .padding(.horizontal, 6)
            .padding(.vertical, 3)
            .background(FachuanColor.muted.opacity(0.6), in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
        }
        .buttonStyle(.plain)
        .accessibilityLabel(label)
    }

    private func iconButton(
        systemName: String,
        label: String,
        active: Bool = false,
        action: @escaping () -> Void
    ) -> some View {
        Button(action: action) {
            Image(systemName: systemName)
                .font(FachuanType.small)
                .foregroundStyle(active ? FachuanColor.statusBlueFg : FachuanColor.mutedForeground)
                .frame(width: 24, height: 24)
                .background(active ? FachuanColor.statusBlueBg : Color.clear)
                .clipShape(RoundedRectangle(cornerRadius: FachuanRadius.ctl))
        }
        .buttonStyle(.plain)
        .accessibilityLabel(label)
    }

    private func statusBadge(_ text: String, bg: Color, fg: Color) -> some View {
        Text(text)
            .font(FachuanType.micro)
            .foregroundStyle(fg)
            .padding(.horizontal, FachuanSpacing.sm)
            .padding(.vertical, 2)
            .background(bg, in: Capsule())
    }

}

private func previewCitations() -> [Citation] {
    let json = #"[{"citeNo":1,"kind":"contract","refId":1,"name":"采购合同.pdf"}]"#
    return (try? JSONDecoder().decode([Citation].self, from: Data(json.utf8))) ?? []
}

#Preview("Message rows") {
    ScrollView {
        VStack(alignment: .leading, spacing: FachuanSpacing.lg) {
            MessageRow(message: CopilotMessage(role: .user, content: "帮我看看这份合同的违约责任条款"), userName: "律师")
            MessageRow(message: CopilotMessage(
                serverId: 42, role: .assistant,
                content: "根据合同第 12 条，**违约金**为合同总额的 10%。[K1]\n\n| 项 | 情况 |\n|---|---|\n| 名称 | 示例合同 |",
                createdAt: Date(),
                thinking: "先检索合同条款，再核对违约金比例。", thinkingDone: true,
                model: "kimi-2.6", citations: previewCitations(), rating: "up"
            ), userName: "律师")
            MessageRow(message: CopilotMessage(
                role: .tool, content: String(repeating: "工具输出内容", count: 30), toolName: "read_contract"
            ))
        }
        .padding()
    }
    .background(FachuanColor.background)
}
