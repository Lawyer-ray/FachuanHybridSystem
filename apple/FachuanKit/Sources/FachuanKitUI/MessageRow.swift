// 消息行：user 气泡右对齐、assistant 卡片左对齐、tool 折叠行。
import Foundation
import SwiftUI
import FachuanKit

public struct MessageRow: View {
    public let message: CopilotMessage
    public let onRate: ((Int, String) -> Void)?

    @State private var thinkingExpanded: Bool

    public init(message: CopilotMessage, onRate: ((Int, String) -> Void)? = nil) {
        self.message = message
        self.onRate = onRate
        _thinkingExpanded = State(initialValue: !message.thinkingDone)
    }

    public var body: some View {
        switch message.role {
        case .user:
            userRow
        case .assistant:
            assistantRow
        case .tool:
            toolRow
        }
    }

    // MARK: - User

    private var userRow: some View {
        HStack(alignment: .top) {
            Spacer(minLength: 48)
            Text(message.content)
                .font(FachuanType.body)
                .foregroundStyle(FachuanColor.primaryForeground)
                .textSelection(.enabled)
                .multilineTextAlignment(.leading)
                .padding(.horizontal, FachuanSpacing.md)
                .padding(.vertical, FachuanSpacing.sm)
                .background(FachuanColor.primary, in: RoundedRectangle(cornerRadius: FachuanRadius.panel))
        }
    }

    // MARK: - Assistant

    private var assistantRow: some View {
        HStack(alignment: .top) {
            VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
                if let model = message.model, !model.isEmpty {
                    Text(model).font(FachuanType.micro).foregroundStyle(FachuanColor.mutedForeground)
                }

                if !message.thinking.isEmpty {
                    thinkingView
                }

                if !message.content.isEmpty {
                    markdownBody
                }

                if message.streaming {
                    Text("▍").font(FachuanType.small)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .accessibilityLabel("正在生成")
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

                if let serverId = message.serverId {
                    ratingRow(serverId: serverId)
                }
            }
            .padding(FachuanSpacing.md)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
            .overlay(RoundedRectangle(cornerRadius: FachuanRadius.card).stroke(FachuanColor.border, lineWidth: 1))

            Spacer(minLength: 24)
        }
    }

    private var markdownBody: some View {
        let options = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        return Group {
            if let attributed = try? AttributedString(markdown: message.content, options: options) {
                Text(attributed)
            } else {
                Text(message.content)
            }
        }
        .font(FachuanType.body)
        .foregroundStyle(FachuanColor.foreground)
        .textSelection(.enabled)
        .multilineTextAlignment(.leading)
    }

    private var thinkingView: some View {
        DisclosureGroup(isExpanded: $thinkingExpanded) {
            Text(message.thinking)
                .font(FachuanType.small).foregroundStyle(FachuanColor.mutedForeground)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.top, FachuanSpacing.xs)
        } label: {
            Text(message.thinkingDone ? "思考过程" : "正在思考…")
                .font(FachuanType.meta).foregroundStyle(FachuanColor.mutedForeground)
        }
        .onChange(of: message.thinkingDone) { _, done in
            thinkingExpanded = !done
        }
    }

    private var citationsRow: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: FachuanSpacing.xs) {
                ForEach(message.citations, id: \.citeNo) { citation in
                    Text("[\(citation.citeNo)] \(citation.name)")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(1)
                        .padding(.horizontal, FachuanSpacing.sm)
                        .padding(.vertical, 2)
                        .background(FachuanColor.muted, in: RoundedRectangle(cornerRadius: FachuanRadius.tag))
                        .overlay(RoundedRectangle(cornerRadius: FachuanRadius.tag).stroke(FachuanColor.border, lineWidth: 1))
                }
            }
        }
    }

    private func ratingRow(serverId: Int) -> some View {
        HStack(spacing: FachuanSpacing.sm) {
            ratingButton(
                systemName: message.rating == "up" ? "hand.thumbsup.fill" : "hand.thumbsup",
                label: "赞",
                active: message.rating == "up",
                action: { onRate?(serverId, message.rating == "up" ? "none" : "up") }
            )
            ratingButton(
                systemName: message.rating == "down" ? "hand.thumbsdown.fill" : "hand.thumbsdown",
                label: "踩",
                active: message.rating == "down",
                action: { onRate?(serverId, message.rating == "down" ? "none" : "down") }
            )
        }
        .padding(.top, FachuanSpacing.xs)
    }

    private func ratingButton(
        systemName: String,
        label: String,
        active: Bool,
        action: @escaping () -> Void
    ) -> some View {
        Button(action: action) {
            Image(systemName: systemName)
                .font(FachuanType.small)
                .foregroundStyle(active ? FachuanColor.statusBlueFg : FachuanColor.mutedForeground)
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

    // MARK: - Tool

    private var toolRow: some View {
        let preview = message.content.count > 200
            ? String(message.content.prefix(200)) + "…"
            : message.content
        return HStack(alignment: .top, spacing: FachuanSpacing.sm) {
            Image(systemName: "wrench.and.screwdriver")
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
            VStack(alignment: .leading, spacing: 2) {
                Text(message.toolName ?? "工具调用")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.foreground)
                if !preview.isEmpty {
                    Text(preview)
                        .font(FachuanType.small)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .lineLimit(6)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(FachuanSpacing.sm)
        .background(
            FachuanColor.muted,
            in: RoundedRectangle(cornerRadius: FachuanRadius.card)
        )
    }
}

private func previewCitations() -> [Citation] {
    let json = #"[{"citeNo":1,"kind":"contract","refId":1,"name":"采购合同.pdf"}]"#
    return (try? JSONDecoder().decode([Citation].self, from: Data(json.utf8))) ?? []
}

#Preview("Message rows") {
    ScrollView {
        VStack(alignment: .leading, spacing: FachuanSpacing.md) {
            MessageRow(message: CopilotMessage(role: .user, content: "帮我看看这份合同的违约责任条款"))
            MessageRow(message: CopilotMessage(
                serverId: 42, role: .assistant,
                content: "根据合同第 12 条，**违约金**为合同总额的 10%。[1]",
                thinking: "先检索合同条款，再核对违约金比例。", thinkingDone: true,
                model: "kimi-2.6", citations: previewCitations(), rating: "up"
            ))
            MessageRow(message: CopilotMessage(
                role: .assistant, content: "未完成的回答", failed: true, truncated: true
            ))
            MessageRow(message: CopilotMessage(
                role: .tool, content: String(repeating: "工具输出内容", count: 60), toolName: "read_contract"
            ))
        }
        .padding()
    }
    .background(FachuanColor.background)
}
