// 消息行：user 气泡右对齐、assistant 无卡片（orb + 正文）、tool 低调折叠行。
import Foundation
import SwiftUI
import FachuanKit

public struct MessageRow: View {
    public let message: CopilotMessage
    public let userName: String?
    public let onRate: ((Int, String) -> Void)?
    public let onRegenerate: ((Int, RegenerateMode) -> Void)?
    public let onCancelTool: ((String) -> Void)?
    /// 取回回答到草稿：MessageRow 只回调文本，壳层须用 `MessageActions.planInsertToDraft` 守住「已有草稿不覆盖」。
    public let onInsertToDraft: ((String) -> Void)?
    /// 编辑后另发：只回调原助手消息，壳层负责生成可编辑草稿与材料校验（`planEditAndResend`）。
    public let onEditAndResend: ((CopilotMessage) -> Void)?
    /// 复制到新会话：只传本条文本，不继承当前会话完整上下文（`MessageActions.copyToNewSession`）。
    public let onCopyToNewSession: ((String) -> Void)?
    /// C2：来源弹窗的「引用此段」与「作为文字摘录插入」；缺回调时对应按钮禁用。
    public let evidenceScope: SessionScope?
    public let onQuoteEvidence: ((SelectionQuote) -> Void)?
    public let onInsertExcerpt: ((String) -> Void)?
    /// C1：打开成果区检查器（传消息稳定 ID、K 号、引用）；缺回调时仍用 CitationPopover。
    public let onOpenSource: ((String, Int, Citation) -> Void)?
    /// C4：将本条回复及同轮改写建议生成候选稿并在成果区审阅。
    public let onOpenCandidateDraft: ((CopilotMessage) -> Void)?
    /// D3：将本条助手回复带入案件笔记编辑器（预填不截断、不自动保存）。
    public let onSaveAsMemoryNote: ((CopilotMessage) -> Void)?
    /// C4：从工具改写行直接打开成果区修订对比。
    public let onOpenRewrite: ((String, RewriteArgs) -> Void)?

    @State private var thinkingExpanded: Bool
    @State private var copied = false
    @State private var activeCitation: EvidenceItem?

    public init(
        message: CopilotMessage,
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
        onOpenRewrite: ((String, RewriteArgs) -> Void)? = nil
    ) {
        self.message = message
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
            ToolRowView(message: message, onCancelTool: onCancelTool, onOpenRewrite: onOpenRewrite)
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
                    MarkdownContentView(
                        text: message.content,
                        citations: message.citations,
                        streaming: message.streaming,
                        stableID: message.id,
                        onCitationTap: { citeNo in openCitation(citeNo) },
                        onQuoteSelection: onInsertExcerpt
                    )
                    // 流式期间不逐字抢读：标记频繁更新，完成时由 onChange 统一播报一次。
                    .accessibilityAddTraits(message.streaming ? [.updatesFrequently] : [])
                    .onChange(of: message.streaming) { wasStreaming, isNowStreaming in
                        if wasStreaming && !isNowStreaming && !message.content.isEmpty {
                            AccessibilityNotification.Announcement("法穿已完成回复").post()
                        }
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
                // C2：来源弹窗展示可信节选状态；同号冲突不任取一份，直接展示冲突占位。
                EvidenceView(
                    evidence: active,
                    scope: evidenceScope,
                    onQuote: onQuoteEvidence,
                    onInsertExcerpt: onInsertExcerpt,
                    onCopy: { fachuanCopy($0) }
                )
                #if os(iOS)
                .presentationCompactAdaptation(.popover)
                #endif
            }
            Spacer(minLength: 0)
        }
        .onChange(of: message.streaming) { wasStreaming, streaming in
            guard let announcement = MessageActions.streamingCompletionAnnouncement(
                wasStreaming: wasStreaming,
                isStreaming: streaming,
                failed: message.failed,
                truncated: message.truncated
            ) else { return }
            AccessibilityNotification.Announcement(announcement).post()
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

    /// 同号同内容去重，同号不同内容标为来源冲突（不任取其中一条）；
    /// 行内 `[Kn]` 与底部来源共用同一入口。
    private var normalizedCitations: [EvidenceItem] {
        EvidenceModel.normalizeCitations(message.citations)
    }

    /// 行内 `[Kn]` 与底部来源共用同一入口：按 citeNo 查当前消息的引用再打开同一个来源弹窗。
    private func openCitation(_ citeNo: Int) {
        guard let item = normalizedCitations.first(where: { $0.citeNo == citeNo }) else { return }
        if item.conflict {
            // 同号内容不一致：只展示冲突占位，不开放“引用此段”，也不进成果区冒充可信来源。
            activeCitation = item
            return
        }
        if let onOpenSource, let citation = message.citations.first(where: { $0.citeNo == citeNo }) {
            onOpenSource(message.id, citeNo, citation)
        } else {
            activeCitation = item
        }
    }

    private var citationsRow: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: FachuanSpacing.xs) {
                ForEach(normalizedCitations, id: \.citeNo) { item in
                    Button {
                        openCitation(item.citeNo)
                    } label: {
                        HStack(spacing: 3) {
                            Text("K\(item.citeNo)")
                                .font(FachuanType.micro)
                                .foregroundStyle(FachuanColor.mutedForeground)
                                .monospacedDigit()
                            Text(item.displayName)
                                .font(FachuanType.micro)
                                .foregroundStyle(item.conflict ? FachuanColor.statusRedFg : FachuanColor.foreground)
                                .lineLimit(1)
                        }
                        .padding(.horizontal, FachuanSpacing.sm)
                        .padding(.vertical, 3)
                        .background(item.conflict ? FachuanColor.statusRedBg : FachuanColor.muted,
                                    in: RoundedRectangle(cornerRadius: FachuanRadius.tag))
                        .frame(minWidth: actionHitTarget, minHeight: actionHitTarget)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel(MessageActions.citationAccessibilityLabel(citeNo: item.citeNo, name: item.displayName))
                    .accessibilityHint(item.conflict ? "查看来源编号冲突" : "查看来源节选")
                    .accessibilityIdentifier("bot.message.citation.\(item.citeNo)")
                }
            }
        }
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
                buttonLabel(
                    systemName: "arrow.clockwise",
                    label: "重生成",
                    accessibilityLabel: MessageActions.actionAccessibilityLabel(for: .regenerate)
                ) {
                    onRegenerate(serverId, .regenerate)
                }
            }
            if canContinue, let serverId = message.serverId, let onRegenerate {
                buttonLabel(
                    systemName: "arrow.uturn.forward",
                    label: "继续写",
                    accessibilityLabel: MessageActions.actionAccessibilityLabel(for: .continueWriting)
                ) {
                    onRegenerate(serverId, .continue)
                }
            }
            if !message.content.isEmpty {
                iconButton(
                    systemName: copied ? "checkmark" : "doc.on.doc",
                    label: "复制",
                    accessibilityLabel: MessageActions.actionAccessibilityLabel(for: .copyMarkdown),
                    identifier: "bot.message.copy"
                ) {
                    fachuanCopy(message.content)
                    copied = true
                    DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { copied = false }
                }
                iconButton(
                    systemName: "textformat",
                    label: "复制纯文本",
                    accessibilityLabel: MessageActions.actionAccessibilityLabel(for: .copyPlainText),
                    identifier: "bot.message.copy.plain"
                ) {
                    fachuanCopy(MarkdownPlainText.render(message.content))
                }
            }
            if !newActionMenuItems.isEmpty {
                newActionMenu
            }
            if let serverId = message.serverId {
                iconButton(
                    systemName: message.rating == "up" ? "hand.thumbsup.fill" : "hand.thumbsup",
                    label: "赞",
                    accessibilityLabel: MessageActions.actionAccessibilityLabel(for: .rateUp),
                    identifier: "bot.message.rate.up",
                    active: message.rating == "up",
                    accessibilityValue: message.rating == "up" ? "已选" : "未选"
                ) { onRate?(serverId, message.rating == "up" ? "none" : "up") }
                iconButton(
                    systemName: message.rating == "down" ? "hand.thumbsdown.fill" : "hand.thumbsdown",
                    label: "踩",
                    accessibilityLabel: MessageActions.actionAccessibilityLabel(for: .rateDown),
                    identifier: "bot.message.rate.down",
                    active: message.rating == "down",
                    accessibilityValue: message.rating == "down" ? "已选" : "未选"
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

    /// 关键交互命中区：iOS 44×44；macOS 用 28×28 作为等价命中密度。
    private var actionHitTarget: CGFloat {
        #if os(iOS)
        44
        #else
        28
        #endif
    }

    private var newActionMenuItems: [MessageActions.MessageActionItem] {
        MessageActions.actionMenu(
            for: message,
            hasInsertToDraft: onInsertToDraft != nil,
            hasEditAndResend: onEditAndResend != nil,
            hasCopyToNewSession: onCopyToNewSession != nil,
            hasOpenCandidateDraft: onOpenCandidateDraft != nil,
            hasSaveAsMemoryNote: onSaveAsMemoryNote != nil
        ).filter(\.isVisible)
    }

    /// 新动作菜单：可用性由 `MessageActions.actionMenu` 决定；`newActionMenuItems` 为空时整个菜单不渲染。
    private var newActionMenu: some View {
        Menu {
            ForEach(newActionMenuItems) { item in
                Button {
                    performMenuItem(item.action)
                } label: {
                    Label(item.menuTitle, systemImage: item.systemImage)
                }
                .disabled(!item.isEnabled)
                .help(item.isEnabled ? (item.detail ?? item.title) : (item.reason ?? ""))
                .accessibilityLabel(item.accessibilityLabel)
            }
        } label: {
            Image(systemName: "ellipsis")
                .font(FachuanType.small)
                .foregroundStyle(FachuanColor.mutedForeground)
                .frame(width: actionHitTarget, height: actionHitTarget)
                .contentShape(Rectangle())
        }
        #if os(macOS)
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        #endif
        .fixedSize()
        .accessibilityLabel("更多操作")
        .accessibilityHint("取回草稿、编辑后另发或复制到新会话")
        .accessibilityIdentifier("bot.message.more")
    }

    private func performMenuItem(_ action: MessageActions.MessageRowAction) {
        switch action {
        case .retrieveToDraft:
            guard let draft = MessageActions.retrieveDraft(from: message) else { return }
            onInsertToDraft?(draft.insertionText)
        case .editAndResend:
            onEditAndResend?(message)
        case .copyToNewSession:
            guard let copy = MessageActions.copyToNewSession(from: message) else { return }
            onCopyToNewSession?(copy.seedText)
        case .openCandidateDraft:
            onOpenCandidateDraft?(message)
        case .saveAsMemoryNote:
            onSaveAsMemoryNote?(message)
        default:
            break
        }
    }

    private func buttonLabel(
        systemName: String,
        label: String,
        accessibilityLabel: String? = nil,
        action: @escaping () -> Void
    ) -> some View {
        Button(action: action) {
            HStack(spacing: 3) {
                Image(systemName: systemName).font(FachuanType.micro)
                Text(label).font(FachuanType.meta)
            }
            .foregroundStyle(FachuanColor.mutedForeground)
            .padding(.horizontal, 6)
            .padding(.vertical, 3)
            .background(FachuanColor.muted.opacity(0.6), in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
            .frame(minHeight: actionHitTarget)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(accessibilityLabel ?? label)
    }

    private func iconButton(
        systemName: String,
        label: String,
        accessibilityLabel: String? = nil,
        identifier: String,
        active: Bool = false,
        accessibilityValue: String? = nil,
        action: @escaping () -> Void
    ) -> some View {
        Button(action: action) {
            Image(systemName: systemName)
                .font(FachuanType.small)
                .foregroundStyle(active ? FachuanColor.statusBlueFg : FachuanColor.mutedForeground)
                .frame(width: 24, height: 24)
                .background(active ? FachuanColor.statusBlueBg : Color.clear)
                .clipShape(RoundedRectangle(cornerRadius: FachuanRadius.ctl))
                .frame(width: actionHitTarget, height: actionHitTarget)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(accessibilityLabel ?? label)
        .accessibilityValue(accessibilityValue ?? "")
        .accessibilityIdentifier(identifier)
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
