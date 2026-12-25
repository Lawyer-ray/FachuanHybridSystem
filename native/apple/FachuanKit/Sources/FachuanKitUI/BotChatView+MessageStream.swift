// BotChatView 消息流区：分组、工具聚合、向上分页、空态画布与滚动控制。
import Foundation
import SwiftUI
import FachuanKit

extension BotChatView {
    struct MessageGroup: Identifiable {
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
        let latestAssistantID = messages.last(where: { $0.role == .assistant })?.id
        let streamTailVersion = (messages.last?.content.count ?? 0) + (messages.last?.thinking.count ?? 0)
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
                        if hasOlder {
                            loadOlderRow
                        }
                        LazyVStack(alignment: .leading, spacing: FachuanSpacing.lg) {
                            ForEach(groups) { group in
                                messageGroup(group, latestAssistantID: latestAssistantID)
                                    .id(group.id)
                                    // 只写非观察引用盒，滚动跨顶时零 SwiftUI 重绘（不再触发整窗与侧栏重算）。
                                    .onGeometryChange(for: Bool.self) { geometry in
                                        let frame = geometry.frame(in: .scrollView)
                                        return frame.minY <= FachuanSpacing.lg && frame.maxY > 0
                                    } action: { atTop in
                                        if atTop, input.isCurrent() {
                                            readingStore.setTopID(group.id, for: key)
                                        }
                                    }
                            }
                            bottomAnchorSentinel(for: key)
                        }
                        .frame(maxWidth: layoutPolicy.maxReadingWidth, alignment: .leading)
                        .padding(.horizontal, FachuanSpacing.lg)
                        .padding(.vertical, FachuanSpacing.lg)
                        .frame(maxWidth: .infinity)
                    }
                }
            }
            #if os(iOS)
            .scrollDismissesKeyboard(.interactively)
            #endif
            .modifier(ChatScrollTrackingModifier(
                key: key,
                isCurrent: input.isCurrent,
                isStreaming: isStreaming,
                streamTailVersion: streamTailVersion,
                readingStore: readingStore,
                scrollState: scrollState,
                onFollowBottom: {
                    scrollToLast(proxy, animated: false)
                }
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
                guard old != nil, new != nil, old != new,
                      let top = readingStore.anchor(for: key).topID,
                      groups.contains(where: { $0.id == top }) else { return }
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
            }
        }
        .id(input.owner?.selection)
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

    @ViewBuilder
    private func messageGroup(_ group: MessageGroup, latestAssistantID: String?) -> some View {
        let rendered = renderRows(group.rows)
        let openDraft: (CopilotMessage) -> Void = { msg in openCandidateDraft(for: msg, in: group.rows) }
        let saveNote: (CopilotMessage) -> Void = { msg in openMemoryNote(from: msg) }
        let openRewrite: (String, RewriteArgs) -> Void = { id, rw in openRewriteInWorkspace(stepID: id, rewrite: rw) }
        if group.rows.count == 1, rendered.count == 1, case .message(let message) = rendered[0] {
            MessageRow(message: message, userName: userName, onRate: onRate,
                       onRegenerate: onRegenerate, onCancelTool: onCancelTool,
                       onInsertToDraft: onInsertToDraft, onEditAndResend: onEditAndResend,
                       onCopyToNewSession: onCopyToNewSession, evidenceScope: currentScope ?? selectedScope,
                       onQuoteEvidence: onQuoteEvidence, onInsertExcerpt: onInsertExcerpt,
                       onOpenSource: onOpenSource ?? { id, no, citation in openWorkspaceSource(stableMessageID: id, citeNo: no, citation: citation) },
                       onOpenCandidateDraft: openDraft,
                       onSaveAsMemoryNote: saveNote,
                       onOpenRewrite: openRewrite,
                       isLatestAssistant: message.id == latestAssistantID)
        } else if rendered.allSatisfy({ if case .message = $0 { return true }; return false }) && group.rows.count > 1 {
            MultiAnswerView(messages: group.rows, userName: userName, onRate: onRate,
                            onRegenerate: onRegenerate, onCancelTool: onCancelTool,
                            onInsertToDraft: onInsertToDraft, onEditAndResend: onEditAndResend,
                            onCopyToNewSession: onCopyToNewSession, evidenceScope: currentScope ?? selectedScope,
                            onQuoteEvidence: onQuoteEvidence, onInsertExcerpt: onInsertExcerpt,
                            onOpenSource: onOpenSource ?? { id, no, citation in openWorkspaceSource(stableMessageID: id, citeNo: no, citation: citation) },
                            onOpenCandidateDraft: openDraft,
                            onSaveAsMemoryNote: saveNote,
                            onOpenRewrite: openRewrite)
        } else {
            VStack(alignment: .leading, spacing: FachuanSpacing.md) {
                ForEach(rendered) { item in
                    switch item {
                    case .message(let message):
                        MessageRow(message: message, userName: userName, onRate: onRate,
                                   onRegenerate: onRegenerate, onCancelTool: onCancelTool,
                                   onInsertToDraft: onInsertToDraft, onEditAndResend: onEditAndResend,
                                   onCopyToNewSession: onCopyToNewSession, evidenceScope: currentScope ?? selectedScope,
                                   onQuoteEvidence: onQuoteEvidence, onInsertExcerpt: onInsertExcerpt,
                                   onOpenSource: onOpenSource ?? { id, no, citation in openWorkspaceSource(stableMessageID: id, citeNo: no, citation: citation) },
                                   onOpenCandidateDraft: openDraft,
                                   onSaveAsMemoryNote: saveNote,
                                   onOpenRewrite: openRewrite,
                                   isLatestAssistant: message.id == latestAssistantID)
                    case .toolGroup(_, let summary):
                        ToolActivityGroupView(summary: summary, onCancelTool: onCancelTool, onOpenRewrite: openRewrite)
                    }
                }
            }
        }
    }

    /// 显式上翻才加载：不做无限滚动（长会话里自动加载会让人丢掉正在读的位置）。
    private var loadOlderRow: some View {
        Button {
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
            maxReadingWidth: layoutPolicy.maxReadingWidth,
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
    private func renderRows(_ rows: [CopilotMessage]) -> [MessageRenderItem] {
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
