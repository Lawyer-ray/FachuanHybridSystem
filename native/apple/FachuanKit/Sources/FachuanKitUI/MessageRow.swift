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
    /// 是否为当前会话最后一条助手消息（macOS 上保持底栏完整可见，其余助手行静默淡化至悬停显现）。
    public let isLatestAssistant: Bool
    /// 滚动活跃判定（非观察闭包）：滚动途经静止鼠标时不触发行悬停状态翻转与动画。
    public let isScrolling: (() -> Bool)?
    /// 流式助手消息的叶子文本缓冲：存在时仅内部叶子视图订阅 `content`/`thinking`，整条消息行与外层视图零重算。
    public let liveStreamBuffer: StreamingMessageBuffer?

    /// 界面字号倍率：传给下层 Equatable 边界（思考块 / 落定正文），保证 1.0→1.6 切换时重排。
    @Environment(\.fachuanTextScale) private var textScale
    @State private var copied = false
    @State private var copyResetTask: Task<Void, Never>?
    @State private var activeCitation: EvidenceItem?
    #if os(macOS)
    @State private var hoverBox = RowHoverBox()
    #endif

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
        onOpenRewrite: ((String, RewriteArgs) -> Void)? = nil,
        isLatestAssistant: Bool = false,
        isScrolling: (() -> Bool)? = nil,
        liveStreamBuffer: StreamingMessageBuffer? = nil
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
        self.isLatestAssistant = isLatestAssistant
        self.isScrolling = isScrolling
        self.liveStreamBuffer = liveStreamBuffer
    }
    public var body: some View {
        switch message.role {
        case .user:
            if message.isLocalCopy {
                DisclosureGroup {
                    MessageUserBubbleView(message: message, isScrolling: isScrolling, onEditAndResend: onEditAndResend, onCopyToNewSession: onCopyToNewSession)
                } label: {
                    Label("本地提问副本 · 无编号可关联", systemImage: "doc.on.doc")
                        .fachuanFont(.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
            } else {
                MessageUserBubbleView(message: message, isScrolling: isScrolling, onEditAndResend: onEditAndResend, onCopyToNewSession: onCopyToNewSession)
            }
        case .assistant:
            assistantRow
        case .tool:
            ToolRowView(message: message, onCancelTool: onCancelTool, onOpenRewrite: onOpenRewrite)
        }
    }
    // MARK: - Assistant
    private var assistantRow: some View {
        HStack(alignment: .top, spacing: FachuanSpacing.sm) {
            FachuanOrb(size: FachuanGeometryScale.scaled(24, textScale: textScale))
                .padding(.top, max(1, (FachuanType.scaledSize(.body, textScale: textScale) - 13) * 0.25))
            VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
                if message.streaming, let liveStreamBuffer {
                    LiveStreamingAssistantBody(
                        stableID: message.id,
                        citations: message.citations,
                        liveBuffer: liveStreamBuffer,
                        isScrolling: isScrolling,
                        onCitationTap: { citeNo in openCitation(citeNo) },
                        onQuoteSelection: onInsertExcerpt,
                        textScale: textScale
                    )
                } else {
                    if !message.thinking.isEmpty {
                        ThinkingBlockView(
                            thinking: message.thinking,
                            thinkingDone: message.thinkingDone,
                            isScrolling: isScrolling,
                            textScale: textScale
                        )
                        .equatable()
                    }

                    if !message.content.isEmpty {
                        if message.streaming {
                            // 流式叶子已逐帧订阅 content：绕过 EquatableMarkdownBody 的整段 String `==`，
                            // 直接交给 MarkdownContentView 的增量快照 + 块级 Equatable(contentHash) 边界。
                            MarkdownContentView(
                                text: message.content,
                                citations: message.citations,
                                streaming: true,
                                stableID: message.id,
                                onCitationTap: { citeNo in openCitation(citeNo) },
                                onQuoteSelection: onInsertExcerpt
                            )
                            // 流式期间不逐字抢读：标记频繁更新；完成播报只走本行外层 onChange（MessageActions 单一出口）。
                            .accessibilityAddTraits([.updatesFrequently])
                        } else {
                            EquatableMarkdownBody(
                                text: message.content,
                                citations: message.citations,
                                streaming: false,
                                stableID: message.id,
                                hasQuoteSelection: onInsertExcerpt != nil,
                                onCitationTap: { citeNo in openCitation(citeNo) },
                                onQuoteSelection: onInsertExcerpt,
                                textScale: textScale
                            )
                            .equatable()
                        }
                    } else if message.streaming && message.thinking.isEmpty {
                        StreamingDots()
                            .padding(.vertical, FachuanSpacing.sm)
                    }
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
        .fachuanAssistantRowContext(self)
        #if os(macOS)
        .onHover { hovered in
            if hovered && (isScrolling?() == true) { return }
            if hoverBox.isHovered != hovered { hoverBox.isHovered = hovered }
        }
        #endif
        .onChange(of: message.streaming) { wasStreaming, streaming in
            guard let announcement = MessageActions.streamingCompletionAnnouncement(
                wasStreaming: wasStreaming,
                isStreaming: streaming,
                failed: message.failed,
                truncated: message.truncated
            ) else { return }
            AccessibilityNotification.Announcement(announcement).post()
        }
        .onDisappear {
            copyResetTask?.cancel()
            copyResetTask = nil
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
                                .fachuanFont(.micro)
                                .foregroundStyle(FachuanColor.mutedForeground)
                                .monospacedDigit()
                            Text(item.displayName)
                                .fachuanFont(.micro)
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
                    .fachuanCitationRowContext(self, item: item, open: { openCitation(item.citeNo) })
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
        let hasPlainCopy = !message.content.isEmpty
        let showsOverflowMenu = hasPlainCopy || !newActionMenuItems.isEmpty
        let hasRating = message.rating == "up" || message.rating == "down"
        let alwaysVisible = isLatestAssistant || hasRating

        return HStack(spacing: FachuanSpacing.xs) {
            if !message.content.isEmpty {
                iconButton(
                    systemName: copied ? "checkmark" : "doc.on.doc",
                    label: "复制",
                    accessibilityLabel: MessageActions.actionAccessibilityLabel(for: .copyMarkdown),
                    identifier: "bot.message.copy",
                    accessibilityValue: copied ? "已复制" : "未复制"
                ) {
                    fachuanCopy(SessionExporter.messageCopyText(message, markdown: true))
                    copied = true
                    copyResetTask?.cancel()
                    copyResetTask = Task { @MainActor in
                        try? await Task.sleep(for: .seconds(1.5))
                        guard !Task.isCancelled else { return }
                        copied = false
                    }
                }
            }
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
            if showsOverflowMenu {
                newActionMenu
            }
            if let model = message.model, !model.isEmpty {
                Text(model)
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(1)
                    .padding(.leading, FachuanSpacing.xs)
                    .fachuanMetadataScale().opacity(0.75)
            }
            if let createdAt = message.createdAt {
                Text(fachuanClock(createdAt))
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .monospacedDigit()
                    .padding(.leading, FachuanSpacing.xs)
                    .fachuanMetadataScale().opacity(0.75)
            }
        }
        .fachuanChromeScale()
        #if os(macOS)
        .modifier(RowHoverOpacityModifier(hoverBox: hoverBox, alwaysVisible: alwaysVisible, restingOpacity: 0.35))
        #endif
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

    /// 更多操作菜单：收纳「复制纯文本」与 `MessageActions.actionMenu` 的可见动作。
    private var newActionMenu: some View {
        Menu {
            if !message.content.isEmpty {
                Button {
                    fachuanCopy(SessionExporter.messageCopyText(message, markdown: false))
                } label: {
                    Label("复制纯文本", systemImage: "textformat")
                }
                .accessibilityLabel(MessageActions.actionAccessibilityLabel(for: .copyPlainText))
                .accessibilityIdentifier("bot.message.copy.plain")
            }
            if !message.content.isEmpty && !newActionMenuItems.isEmpty {
                Divider()
            }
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
                .fachuanFont(.small)
                .foregroundStyle(FachuanColor.mutedForeground)
                .frame(width: actionHitTarget, height: actionHitTarget)
                .contentShape(Rectangle())
                .accessibilityHidden(true)
        }
        #if os(macOS)
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        #endif
        .fixedSize()
        .accessibilityLabel("更多操作")
        .accessibilityHint("复制纯文本、取回草稿、编辑后另发或复制到新会话")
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
                Image(systemName: systemName)
                    .fachuanFont(.micro)
                    .accessibilityHidden(true)
                Text(label).fachuanFont(.meta)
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
                .fachuanFont(.small)
                .foregroundStyle(active ? FachuanColor.statusBlueFg : FachuanColor.mutedForeground)
                .frame(width: 24, height: 24)
                .background(active ? FachuanColor.statusBlueBg : Color.clear)
                .clipShape(RoundedRectangle(cornerRadius: FachuanRadius.ctl))
                .frame(width: actionHitTarget, height: actionHitTarget)
                .contentShape(Rectangle())
                .accessibilityHidden(true)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(accessibilityLabel ?? label)
        .accessibilityValue(accessibilityValue ?? "")
        .accessibilityIdentifier(identifier)
    }

    private func statusBadge(_ text: String, bg: Color, fg: Color) -> some View {
        Text(text)
            .fachuanFont(.micro)
            .foregroundStyle(fg)
            .padding(.horizontal, FachuanSpacing.sm)
            .padding(.vertical, 2)
            .background(bg, in: Capsule())
    }
}

/// 仅订阅单个 `StreamingMessageBuffer` 的叶子视图：
/// 流式增量到达时只重绘这一个局部节点，完全隔绝 `CopilotScreen` / `BotChatView` / `LazyVStack` / 历史消息行。
private struct LiveStreamingAssistantBody: View {
    let stableID: String
    let citations: [Citation]
    let liveBuffer: StreamingMessageBuffer
    let isScrolling: (() -> Bool)?
    let onCitationTap: (Int) -> Void
    let onQuoteSelection: ((String) -> Void)?
    var textScale: CGFloat = FachuanTextScale.defaultValue

    var body: some View {
        let thinking = liveBuffer.thinking
        let thinkingDone = liveBuffer.thinkingDone
        let content = liveBuffer.content
        Group {
            if !thinking.isEmpty {
                ThinkingBlockView(
                    thinking: thinking,
                    thinkingDone: thinkingDone,
                    isScrolling: isScrolling,
                    textScale: textScale
                )
                .equatable()
            }

            if !content.isEmpty {
                // 本叶子本身就是每帧刷新的订阅者：直接渲染 MarkdownContentView，
                // 避免 EquatableMarkdownBody.== 每帧对整段 String 做一次无意义的全文比较。
                MarkdownContentView(
                    text: content,
                    citations: citations,
                    streaming: true,
                    stableID: stableID,
                    onCitationTap: onCitationTap,
                    onQuoteSelection: onQuoteSelection
                )
                .accessibilityAddTraits([.updatesFrequently])
            } else if thinking.isEmpty {
                StreamingDots()
                    .padding(.vertical, FachuanSpacing.sm)
            }
        }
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
