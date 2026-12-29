// BotChatView 消息流区：分组、工具聚合、向上分页、空态画布与滚动控制。
import Foundation
import SwiftUI
import FachuanKit

extension BotChatView {
    struct MessageGroup: Identifiable, Equatable {
        let id: String
        var rows: [CopilotMessage]
    }

    enum MessageRenderItem: Identifiable {
        case message(CopilotMessage)
        case toolGroup(id: String, summary: ToolActivitySummary)

        var id: String {
            switch self {
            case .message(let message): return message.id
            case .toolGroup(let id, _): return id
            }
        }
    }

    /// user 单独成组，连续的 assistant / 工具共用一组。用首条消息 ID 定位，前插历史不会改号。
    static func messageGroups(_ messages: [CopilotMessage]) -> [MessageGroup] {
        var groups: [MessageGroup] = []
        for message in messages {
            if message.role != .user, let previous = groups.last?.rows.first, previous.role != .user {
                groups[groups.count - 1].rows.append(message)
            } else {
                groups.append(MessageGroup(id: message.id, rows: [message]))
            }
        }
        return groups
    }

    var messageArea: some View {
        let key = input.draft.key
        let groups = Self.messageGroups(messages)
        let outlineTurns = TurnOutline.build(from: messages)
        // 轮次大纲的滚动跟踪器：按 `SelectionEpoch` 隔离（切会话/切草稿自动换新），
        // 只存几何数字，不存正文；滚动钩子写盒不触发整树重绘。
        let outlineTracker = TurnOutlineScrollRegistry.shared.tracker(for: input.owner?.selection)
        let latestAssistantID = messages.last(where: { $0.role == .assistant })?.id
        let liveTailBuffer = messages.last(where: { $0.role == .assistant && $0.streaming }).flatMap { liveStreamBuffer?($0.id) }
        #if os(macOS)
        let acceptsScroll = isActive && isEnabled && !showCommandPaletteOverlay && !showFind
        #else
        let acceptsScroll = true
        #endif
        return ScrollViewReader { proxy in
            ScrollView {
                if isLoadingHistory && messages.isEmpty {
                    VStack(spacing: FachuanSpacing.sm) {
                        ProgressView()
                        Text("正在加载历史…")
                            .font(FachuanType.small)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.top, 80)
                } else if messages.isEmpty {
                    emptyState
                } else {
                    VStack(spacing: 0) {
                        // macOS 14 / iOS 17 回退探针：内容顶部相对滚动视口的 minY → scrollTop（0 = 贴顶）。
                        TurnOutlineScrollOffsetProbe(tracker: outlineTracker)
                        if hasOlder {
                            loadOlderRow(anchorID: groups.first?.id, key: key)
                        }
                        LazyVStack(alignment: .leading, spacing: FachuanSpacing.lg) {
                            ForEach(groups) { group in
                                EquatableMessageGroupRow(
                                    group: group,
                                    latestAssistantID: latestAssistantID,
                                    userName: userName,
                                    evidenceScope: currentScope ?? selectedScope,
                                    hasRate: onRate != nil,
                                    hasRegenerate: onRegenerate != nil,
                                    hasCancelTool: onCancelTool != nil,
                                    hasInsertToDraft: onInsertToDraft != nil,
                                    hasEditAndResend: onEditAndResend != nil,
                                    hasCopyToNewSession: onCopyToNewSession != nil,
                                    hasQuoteEvidence: onQuoteEvidence != nil,
                                    hasInsertExcerpt: onInsertExcerpt != nil,
                                    onRate: onRate,
                                    onRegenerate: onRegenerate,
                                    onCancelTool: onCancelTool,
                                    onInsertToDraft: onInsertToDraft,
                                    onEditAndResend: onEditAndResend,
                                    onCopyToNewSession: onCopyToNewSession,
                                    onQuoteEvidence: onQuoteEvidence,
                                    onInsertExcerpt: onInsertExcerpt,
                                    onOpenSource: onOpenSource ?? { id, no, citation in openWorkspaceSource(stableMessageID: id, citeNo: no, citation: citation) },
                                    onOpenCandidateDraft: { msg in openCandidateDraft(for: msg, in: group.rows) },
                                    onSaveAsMemoryNote: { msg in openMemoryNote(from: msg) },
                                    onOpenRewrite: { id, rw in openRewriteInWorkspace(stepID: id, rewrite: rw) },
                                    isScrolling: { scrollState.isUserInteracting },
                                    liveStreamBuffer: liveStreamBuffer
                                )
                                .equatable()
                                .id(group.id)
                                // 每轮用户提问是轮次大纲的锚点：记录该行顶部 minY，
                                // 宿主按「最后一个越过阅读线（顶部 +80pt）的提问」高亮当前轮。
                                .background(alignment: .topLeading) {
                                    if group.rows.first?.role == .user {
                                        TurnOutlinePromptAnchor(promptId: group.id, tracker: outlineTracker)
                                    }
                                }
                            }
                            bottomAnchorSentinel(for: key)
                        }
                        .frame(maxWidth: effectiveReadingWidth, alignment: .leading)
                        .padding(.horizontal, FachuanSpacing.lg)
                        .padding(.top, FachuanSpacing.lg)
                        .padding(.bottom, FachuanSpacing.lg)
                        .frame(maxWidth: .infinity)
                    }
                    #if os(macOS)
                    .background(alignment: .topLeading) {
                        if isStreaming && acceptsScroll {
                            // 放在滚动内容内，才能只观察消息区，避免并排 Web / 侧栏滚动暂停回答。
                            ChatLiveScrollProbe(onChange: scrollState.setWheelInteracting)
                                .frame(width: 1, height: 1)
                                .allowsHitTesting(false)
                                .accessibilityHidden(true)
                                .onDisappear { scrollState.setWheelInteracting(false) }
                        }
                    }
                    #endif
                }
            }
            #if os(iOS)
            .scrollDismissesKeyboard(.interactively)
            #endif
            // 轮次大纲的滚动坐标空间（与各轮次锚点共用）：named space 原点在滚动视口。
            .coordinateSpace(.named(TurnOutlineScrollSpace.name))
            // macOS 15+ / iOS 18+：直接取 scrollTop = contentOffset.y + contentInsets.top。
            .modifier(TurnOutlineScrollGeometryObserver(tracker: outlineTracker))
            .modifier(ChatScrollTrackingModifier(
                key: key,
                isCurrent: input.isCurrent,
                acceptsScroll: acceptsScroll,
                isStreaming: isStreaming,
                streamTailVersion: legacyTailVersion(hasLiveBuffer: liveTailBuffer != nil),
                liveTailBuffer: liveTailBuffer,
                readingStore: readingStore,
                scrollState: scrollState,
                onFollowBottom: {
                    scrollToLast(proxy, animated: false)
                },
                onScrollInteractionChange: onScrollInteractionChange
            ))
            .onChange(of: messages.last?.id) { _, _ in
                if scrollState.isAtBottom && !scrollState.isUserInteracting {
                    scrollToLast(proxy, animated: !isStreaming)
                }
            }
            .onChange(of: pendingJumpMessageID) { _, targetID in
                guard let targetID else { return }
                if let group = groups.first(where: { g in g.rows.contains(where: { $0.id == targetID }) }) {
                    scrollState.cancelPendingFollow()
                    scrollState.setAtBottom(false)
                    readingStore.setAtBottom(false, for: key)
                    FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeInOut(duration: 0.2)) {
                        proxy.scrollTo(group.id, anchor: .center)
                    }
                }
                pendingJumpMessageID = nil
            }
            // B4：向上分页头插更早历史时保持当前可见消息不跳底。
            .onChange(of: messages.first?.id) { old, new in
                guard old != nil, new != nil, old != new else { return }
                let anchorID = readingStore.anchor(for: key).topID ?? old
                guard let top = anchorID, groups.contains(where: { $0.id == top }) else { return }
                Task { @MainActor in
                    try? await Task.sleep(for: .milliseconds(30))
                    proxy.scrollTo(top, anchor: .top)
                }
            }
            .onAppear {
                let saved = readingStore.anchor(for: key)
                scrollState.resetForSession(atBottom: saved.atBottom)
                if !saved.atBottom, let id = saved.topID, groups.contains(where: { $0.id == id }) {
                    proxy.scrollTo(id, anchor: .top)
                } else {
                    scrollToLast(proxy, animated: false)
                }
            }
            .onDisappear {
                scrollState.cancelPendingFollow()
            }
            .overlay(alignment: .bottomTrailing) {
                ScrollToBottomOverlayButton(
                    scrollState: scrollState,
                    hasMessages: !messages.isEmpty,
                    isStreaming: isStreaming
                ) {
                    scrollState.cancelPendingFollow()
                    scrollState.setAtBottom(true)
                    readingStore.setAtBottom(true, for: key)
                    scrollToLast(proxy)
                }
                // 宽屏下贴正文列右缘，不再悬浮在离正文几百 pt 的窗口角落。
                .padding(.trailing, overlayTrailingInset)
            }
            // 轮次大纲（长会话导航）：对齐 Web `MessageList.tsx`——上翻超过 60pt 且 ≥4 轮才显示；
            // 当前轮由滚动位置算（最后一个越过视口顶部 +80pt 的提问锚点），不是固定最后一条 user。
            // 点击只设 `pendingJumpMessageID`，复用现有 `onChange` 路径滚到该轮用户提问（不动 store）。
            .overlay(alignment: .topTrailing) {
                TurnOutlineOverlayHost(
                    turns: outlineTurns,
                    fallbackPromptId: messages.last(where: { $0.role == .user })?.id,
                    tracker: outlineTracker
                ) { promptId in
                    pendingJumpMessageID = promptId
                }
                .padding(.top, FachuanSpacing.sm)
                .padding(.trailing, overlayTrailingInset)
            }
            // 注：本轮输出速度尾注已归位到输入区底部右侧，与「输出/输入 tokens」同一行，
            // 不再悬在滚动区左下角。
        }
        .id(input.owner?.selection)
        // FIX-5：⌘F 查找词沿环境下发到 TextKit 2 正文容器做黄色高亮（不改各层消息行签名）。
        .fachuanSearchQuery(findQuery)
    }

    @ViewBuilder
    private func bottomAnchorSentinel(for key: DraftKey) -> some View {
        if #available(macOS 15.0, iOS 18.0, *) {
            Color.clear
                .frame(height: 1)
                .id("bottom-anchor")
        } else {
            Color.clear
                .frame(height: 1)
                .id("bottom-anchor")
                .onAppear {
                    guard input.isCurrent() else { return }
                    scrollState.setAtBottom(true)
                    readingStore.setAtBottom(true, for: key)
                }
                .onDisappear {
                    guard input.isCurrent() else { return }
                    scrollState.cancelPendingFollow()
                    scrollState.setAtBottom(false)
                    readingStore.setAtBottom(false, for: key)
                }
        }
    }

    /// 仅老系统且没有实时缓冲版本时才扫描正文，避免现代系统每次刷新遍历整篇长答复。
    private func legacyTailVersion(hasLiveBuffer: Bool) -> Int {
        if #available(macOS 15.0, iOS 18.0, *) { return 0 }
        guard isStreaming, !hasLiveBuffer, let last = messages.last else { return 0 }
        return last.content.count + last.thinking.count
    }

    /// 宽屏 overlay（轮次大纲 / 回到底部）对齐正文列右缘的留白。
    var overlayTrailingInset: CGFloat {
        ChatLayout.overlayInset(
            containerWidth: layoutDecision.chatWidth,
            readingWidth: effectiveReadingWidth,
            horizontalPadding: FachuanSpacing.sm
        )
    }

    /// 显式上翻才加载：不做无限滚动（长会话里自动加载会让人丢掉正在读的位置）。
    private func loadOlderRow(anchorID: String?, key: DraftKey) -> some View {
        Button {
            if let anchorID {
                readingStore.setTopID(anchorID, for: key)
            }
            onLoadOlder?()
        } label: {
            HStack(spacing: FachuanSpacing.xs) {
                if isLoadingOlder {
                    ProgressView().controlSize(.mini)
                }
                Text(isLoadingOlder ? "加载中…" : "加载更早的消息")
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            .padding(.horizontal, FachuanSpacing.md)
            .padding(.vertical, 5)
            .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.card)
                    .stroke(FachuanColor.border, lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
        .disabled(isLoadingOlder)
        .accessibilityLabel("加载更早的消息")
        .padding(.top, FachuanSpacing.md)
    }

    private var emptyState: some View {
        emptyStateView(showsCenteredComposer: false) { EmptyView() }
    }

    func emptyStateView<ComposerSlot: View>(
        showsCenteredComposer: Bool,
        @ViewBuilder composerSlot: @escaping () -> ComposerSlot
    ) -> some View {
        let scopePending: Int = {
            guard let scope = currentScope, scope.kind != .chat else { return 0 }
            return sessions.filter { s in
                pendingSessionIds.contains(s.sessionId)
                    && ((scope.kind == .caseGroup && s.caseId == scope.refId)
                        || (scope.kind == .contract && s.contractId == scope.refId))
            }.count
        }()
        let scopeRunning: Int = {
            guard let scope = currentScope, scope.kind != .chat else { return 0 }
            return sessions.filter { s in
                runningSessionIds.contains(s.sessionId)
                    && ((scope.kind == .caseGroup && s.caseId == scope.refId)
                        || (scope.kind == .contract && s.contractId == scope.refId))
            }.count
        }()
        let scopeIntake: Int = {
            guard let scope = currentScope, scope.kind == .contract else { return 0 }
            return wechatIntakeRecords.filter { $0.contractId == scope.refId }.count
        }()
        let openWebAction: (() -> Void)? = scopeWebPath.flatMap { path in
            onOpenInWeb.map { handler in { handler(path) } }
        }
        return ChatEmptyStateView(
            userName: userName,
            currentScope: currentScope,
            scopeContextText: scopeContextText,
            quickPrompts: Self.homeQuickPrompts(for: currentScope),
            quickPromptAction: input.quickPromptAction,
            quickPromptHint: input.quickPromptHint,
            promptsDisabled: !input.scopeConfirmed || input.creating || input.submitting || input.status?.blocksSend == true,
            maxReadingWidth: effectiveReadingWidth,
            showsCenteredComposer: showsCenteredComposer,
            isBackgroundMode: input.draft.sendMode == .background,
            enabledSkillsCount: skills.filter { $0.enabled && $0.effective }.count,
            scopePendingCount: scopePending,
            scopeRunningCount: scopeRunning,
            scopeIntakeCount: scopeIntake,
            onOpenInWeb: openWebAction,
            onOpenCaseContext: onOpenCaseContext,
            onQuickPrompt: { item in
                input.quickPrompt(item.prompt)
                // 「插入」语义下光标直接进输入框；「发送」语义下发送后焦点归位。
                requestComposerFocus()
            },
            composerSlot: composerSlot
        )
    }

    private func scrollToLast(_ proxy: ScrollViewProxy, animated: Bool = true) {
        guard !messages.isEmpty else { return }
        // 流式期间（animated == false）与 Reduce Motion 下都直接跳转，不创建动画事务。
        FachuanMotion.run(reduceMotion: !animated || reduceMotion, animation: .easeOut(duration: 0.15)) {
            proxy.scrollTo("bottom-anchor", anchor: .bottom)
        }
    }

    /// B5：每组里连续工具消息折叠成一个摘要行；其余 assistant/user 仍按原样渲染。
    static func renderRows(_ rows: [CopilotMessage]) -> [MessageRenderItem] {
        var items: [MessageRenderItem] = []
        var toolBuffer: [CopilotMessage] = []
        func flushTools() {
            guard !toolBuffer.isEmpty else { return }
            if let summary = ToolActivitySummary.summarize(toolBuffer) {
                items.append(.toolGroup(id: "tools-\(toolBuffer[0].id)", summary: summary))
            } else {
                for message in toolBuffer { items.append(.message(message)) }
            }
            toolBuffer = []
        }
        for message in rows {
            if message.role == .tool {
                toolBuffer.append(message)
            } else {
                flushTools()
                items.append(.message(message))
            }
        }
        flushTools()
        return items
    }
}

/// 将每组历史消息隔在 `Equatable` 边界之后：
/// 流式每 33ms 仅末尾活跃组 `group.rows` 变化，屏幕内其余历史消息组 O(1) 跳过 `body`、`renderRows` 与工具摘要重算。
struct EquatableMessageGroupRow: View, Equatable {
    let group: BotChatView.MessageGroup
    let latestAssistantID: String?
    let userName: String?
    let evidenceScope: SessionScope?
    let hasRate: Bool
    let hasRegenerate: Bool
    let hasCancelTool: Bool
    let hasInsertToDraft: Bool
    let hasEditAndResend: Bool
    let hasCopyToNewSession: Bool
    let hasQuoteEvidence: Bool
    let hasInsertExcerpt: Bool

    let onRate: ((Int, String) -> Void)?
    let onRegenerate: ((Int, RegenerateMode) -> Void)?
    let onCancelTool: ((String) -> Void)?
    let onInsertToDraft: ((String) -> Void)?
    let onEditAndResend: ((CopilotMessage) -> Void)?
    let onCopyToNewSession: ((String) -> Void)?
    let onQuoteEvidence: ((SelectionQuote) -> Void)?
    let onInsertExcerpt: ((String) -> Void)?
    let onOpenSource: ((String, Int, Citation) -> Void)?
    let onOpenCandidateDraft: (CopilotMessage) -> Void
    let onSaveAsMemoryNote: (CopilotMessage) -> Void
    let onOpenRewrite: (String, RewriteArgs) -> Void
    let isScrolling: () -> Bool
    let liveStreamBuffer: ((String) -> StreamingMessageBuffer?)?

    nonisolated static func == (lhs: Self, rhs: Self) -> Bool {
        lhs.group == rhs.group
            && lhs.latestAssistantID == rhs.latestAssistantID
            && lhs.userName == rhs.userName
            && lhs.evidenceScope == rhs.evidenceScope
            && lhs.hasRate == rhs.hasRate
            && lhs.hasRegenerate == rhs.hasRegenerate
            && lhs.hasCancelTool == rhs.hasCancelTool
            && lhs.hasInsertToDraft == rhs.hasInsertToDraft
            && lhs.hasEditAndResend == rhs.hasEditAndResend
            && lhs.hasCopyToNewSession == rhs.hasCopyToNewSession
            && lhs.hasQuoteEvidence == rhs.hasQuoteEvidence
            && lhs.hasInsertExcerpt == rhs.hasInsertExcerpt
    }

    var body: some View {
        let rendered = BotChatView.renderRows(group.rows)
        if group.rows.count == 1, rendered.count == 1, case .message(let message) = rendered[0] {
            MessageRow(message: message, userName: userName, onRate: onRate,
                       onRegenerate: onRegenerate, onCancelTool: onCancelTool,
                       onInsertToDraft: onInsertToDraft, onEditAndResend: onEditAndResend,
                       onCopyToNewSession: onCopyToNewSession, evidenceScope: evidenceScope,
                       onQuoteEvidence: onQuoteEvidence, onInsertExcerpt: onInsertExcerpt,
                       onOpenSource: onOpenSource,
                       onOpenCandidateDraft: onOpenCandidateDraft,
                       onSaveAsMemoryNote: onSaveAsMemoryNote,
                       onOpenRewrite: onOpenRewrite,
                       isLatestAssistant: message.id == latestAssistantID,
                       isScrolling: isScrolling,
                       liveStreamBuffer: message.streaming ? liveStreamBuffer?(message.id) : nil)
        } else if rendered.allSatisfy({ if case .message = $0 { return true }; return false }) && group.rows.count > 1 {
            MultiAnswerView(messages: group.rows, userName: userName, onRate: onRate,
                            onRegenerate: onRegenerate, onCancelTool: onCancelTool,
                            onInsertToDraft: onInsertToDraft, onEditAndResend: onEditAndResend,
                            onCopyToNewSession: onCopyToNewSession, evidenceScope: evidenceScope,
                            onQuoteEvidence: onQuoteEvidence, onInsertExcerpt: onInsertExcerpt,
                            onOpenSource: onOpenSource,
                            onOpenCandidateDraft: onOpenCandidateDraft,
                            onSaveAsMemoryNote: onSaveAsMemoryNote,
                            onOpenRewrite: onOpenRewrite,
                            isScrolling: isScrolling,
                            liveStreamBuffer: liveStreamBuffer,
                            ledger: .shared)
        } else {
            VStack(alignment: .leading, spacing: FachuanSpacing.md) {
                ForEach(rendered) { item in
                    switch item {
                    case .message(let message):
                        MessageRow(message: message, userName: userName, onRate: onRate,
                                   onRegenerate: onRegenerate, onCancelTool: onCancelTool,
                                   onInsertToDraft: onInsertToDraft, onEditAndResend: onEditAndResend,
                                   onCopyToNewSession: onCopyToNewSession, evidenceScope: evidenceScope,
                                   onQuoteEvidence: onQuoteEvidence, onInsertExcerpt: onInsertExcerpt,
                                   onOpenSource: onOpenSource,
                                   onOpenCandidateDraft: onOpenCandidateDraft,
                                   onSaveAsMemoryNote: onSaveAsMemoryNote,
                                   onOpenRewrite: onOpenRewrite,
                                   isLatestAssistant: message.id == latestAssistantID,
                                   isScrolling: isScrolling,
                                   liveStreamBuffer: message.streaming ? liveStreamBuffer?(message.id) : nil)
                    case .toolGroup(_, let summary):
                        ToolActivityGroupView(summary: summary, onCancelTool: onCancelTool, onOpenRewrite: onOpenRewrite)
                    }
                }
            }
        }
    }
}
