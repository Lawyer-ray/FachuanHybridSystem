// BotChatView 输入区装配、草稿/插话配件栏与 macOS 命令面板/右侧画布路由。
import Foundation
import SwiftUI
import FachuanKit

extension BotChatView {
    @ViewBuilder
    var composerPreDockAccessories: some View {
        if !queuedSteers.isEmpty {
            queuedSteerBar
        }
        if let attachmentNotice {
            attachmentNoticeRow(attachmentNotice)
        }
        if let exportNotice {
            HStack(spacing: FachuanSpacing.xs) {
                Image(systemName: "square.and.arrow.up")
                    .font(FachuanType.micro)
                    .accessibilityHidden(true)
                Text(exportNotice).font(FachuanType.meta).lineLimit(2)
                Spacer(minLength: 0)
                Button { self.exportNotice = nil } label: {
                    Image(systemName: "xmark")
                        .font(FachuanType.micro)
                        .accessibilityHidden(true)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("关闭导出提示")
            }
            .foregroundStyle(FachuanColor.statusBlueFg)
            .padding(.horizontal, FachuanSpacing.lg)
            .padding(.vertical, 4)
        }
        // 首行选段或已选材料（@ 引用 / 附件）有内容时才出现材料区。
        if input.draft.hasMaterials {
            VStack(spacing: 0) {
                if let pending = quoteReplacement {
                    quoteReplacementBar(pending)
                }
                if let quote = input.draft.quote {
                    QuotedBar(quote: quote, onRemove: input.removeQuote)
                }
                if !input.draft.mentions.isEmpty {
                    MentionChips(
                        mentions: input.draft.mentions,
                        onRemove: input.removeMention,
                        scope: currentScope
                    )
                }
                if !input.draft.attachments.isEmpty {
                    AttachmentChipsView(
                        attachments: input.draft.attachments,
                        onRemove: input.removeAttachment
                    )
                }
            }
            .frame(maxWidth: effectiveReadingWidth)
            .frame(maxWidth: .infinity)
        }
        BackgroundRunsBar(background: background)
            .frame(maxWidth: effectiveReadingWidth)
            .frame(maxWidth: .infinity)
    }

    var composerWithPanels: some View {
        composer
            .background {
                // 面板跟随单稿失效；同一会话提交后保留 TextEditor 焦点，下一句可直接输入。
                Color.clear
                    .fileImporter(isPresented: presentingImporter, allowedContentTypes: [.data],
                                  allowsMultipleSelection: true, onCompletion: handleImport)
                    .sheet(isPresented: $showFolderSheet) { folderTreeSheet }
                    .id(input.owner)
            }
            .id(input.owner?.selection.generation)
    }

    /// askReplace：已有选段与新选段都列出来，由用户决定替换或保留原选段。
    private func quoteReplacementBar(_ pending: PendingQuoteReplacement) -> some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            Text("已有一段引用，是否替换？")
                .font(FachuanType.meta.weight(.medium))
                .foregroundStyle(FachuanColor.foreground)
            Text("当前：\(pending.existing.name) · \(pending.existing.text)")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(2)
            Text("新的：\(pending.incoming.name) · \(pending.incoming.text)")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(2)
            HStack(spacing: FachuanSpacing.sm) {
                Button("替换") { onConfirmQuoteReplacement?() }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.small)
                    .disabled(onConfirmQuoteReplacement == nil)
                Button("保留原选段") { onCancelQuoteReplacement?() }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                    .disabled(onCancelQuoteReplacement == nil)
            }
        }
        .padding(FachuanSpacing.sm)
        .frame(maxWidth: effectiveReadingWidth, alignment: .leading)
        .background(FachuanColor.statusYellowBg, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .padding(.horizontal, FachuanSpacing.lg)
        .accessibilityIdentifier("bot.quote.replacement")
    }

    private func draftLabel(_ draft: ComposerDraft) -> String {
        let scope = scopeOptions.first { $0.id == "\(draft.key.kind?.rawValue ?? ""):\(draft.key.refID ?? 0)" }
        let text = draft.text.isEmpty ? "材料或待发消息" : String(draft.text.prefix(24))
        return "\(scope?.name ?? "通用对话") · \(text)"
    }

    /// 显式 focus token：只递增令牌，不直接 makeFirstResponder；异步与 IME/sheet 守卫在 ComposerNativeEditor。
    func requestComposerFocus() {
        composerFocusRequest = UUID()
    }

    private var composer: some View {
        Group {
            if input.scopeConfirmed {
                composerView
                    .transition(.opacity)
            } else {
                ComposerScopePlaceholder(
                    isPending: isLoadingHistory,
                    showsDisclaimerFooter: !usesCenteredEmptyHero
                )
                    .transition(.opacity)
            }
        }
        .animation(reduceMotion ? nil : .easeOut(duration: 0.18), value: input.scopeConfirmed)
    }

    private var composerView: some View {
        let localDraftMenus: [ComposerDraftMenuItem] = Array(input.localDrafts.enumerated()).map { idx, item in
            ComposerDraftMenuItem(id: "draft-\(idx)-\(item.key.hashValue)", title: draftLabel(item)) {
                input.selectLocal(item.key)
            }
        }
        let recoverableSendMenus: [ComposerDraftMenuItem] = input.recoverable.map { snapshot in
            let preview = snapshot.text.trimmingCharacters(in: .whitespacesAndNewlines)
            let label = preview.isEmpty ? "含材料/选段" : String(preview.prefix(32))
            return ComposerDraftMenuItem(id: snapshot.id.uuidString, title: label) {
                recovering = true
                review = snapshot
            }
        }
        let mentionErrorText = [errorMessage, lastErrorDetail]
            .compactMap { $0 }
            .filter { !$0.isEmpty }
            .joined(separator: " ")
        let pickFolder = folderPickAction
        return EquatableComposerContainer(
            text: input.text,
            draftText: input.text.wrappedValue,
            bgMode: input.background,
            bgModeValue: input.background.wrappedValue,
            isStreaming: isStreaming,
            isEnabled: !isLoadingHistory,
            isSteering: isSteering || input.submitting || input.creating || input.status?.blocksSend == true,
            canSteer: canSteer,
            skills: skills,
            hasSession: hasSession,
            outputTokens: turnOutputTokens,
            inputTokens: turnInputTokens,
            contextUsage: contextUsage,
            isCompacting: isCompacting,
            backends: backends,
            selectedBackend: selectedBackend,
            selectedModel: selectedModel,
            selectedThinkingLevel: selectedThinkingLevel,
            mentionScope: currentScope,
            mentionDraftGeneration: input.owner?.selection.generation.uuidString,
            mentionErrorText: mentionErrorText,
            focusRequest: composerFocusRequest,
            networkPathStatus: networkPathStatus,
            transportFailureKind: transportFailureKind,
            activeScopeTitle: activeScopeTitle,
            showsDisclaimerFooter: !usesCenteredEmptyHero,
            maxContentWidth: effectiveReadingWidth,
            turnStatsBubbleID: messages.last(where: { $0.role == .assistant })?.id,
            turnStatsDraftKey: input.draft.key,
            scopeOptions: scopeOptions,
            selectedScope: currentScope ?? selectedScope,
            localDraftMenuTokens: localDraftMenus.map { "\($0.id)|\($0.title)" },
            recoverableSendMenuTokens: recoverableSendMenus.map { "\($0.id)|\($0.title)" },
            hasMentionQuery: onMentionQuery != nil,
            hasCompactAction: onCompact != nil,
            hasPickFolderAction: pickFolder != nil,
            hasSelectBackendAction: onSelectBackend != nil,
            hasSelectModelAction: onSelectModel != nil,
            hasSelectThinkingLevelAction: onSelectThinkingLevel != nil,
            hasSelectScopeAction: onSelectScope != nil,
            localDraftMenus: localDraftMenus,
            recoverableSendMenus: recoverableSendMenus,
            onSubmit: input.submit,
            onPreview: { recovering = false; review = input.preview() },
            onStop: onStop,
            onPickAttachment: { if input.isCurrent() { importerOwner = input.owner } },
            onMentionQuery: onMentionQuery,
            onPickMention: input.pickMention,
            onCompact: onCompact,
            onManageSkills: { handleManageSkills() },
            onPasteAttachment: { addPastedAttachment($0) },
            onPasteFileURLs: { urls in
                guard input.isCurrent() else { return }
                addAttachments(from: urls)
            },
            onPickFolder: pickFolder,
            onSelectBackend: onSelectBackend,
            onSelectModel: onSelectModel,
            onSelectThinkingLevel: onSelectThinkingLevel,
            onSelectScope: onSelectScope
        )
        .equatable()
    }

    /// 文件夹按钮：只有外部给得出目录加载器且有绑定业务范围时才出现
    private var folderPickAction: (() -> Void)? {
        guard onLoadFolder != nil, currentScope?.refId != nil else { return nil }
        return { showFolderSheet = true }
    }

    func handleManageSkills() {
        if let onManageSkills {
            onManageSkills()
        } else {
            openSkillsView()
        }
    }

    #if os(macOS)
    func openFindOverlay() {
        FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.14)) {
            showCommandPaletteOverlay = false
            showFind = true
        }
    }

    func dismissFindOverlay() {
        FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.12)) {
            showFind = false
        }
    }

    var macOSFindOverlay: some View {
        ZStack(alignment: .top) {
            Color.black.opacity(colorScheme == .dark ? 0.32 : 0.12)
                .ignoresSafeArea()
                .contentShape(Rectangle())
                .onTapGesture {
                    dismissFindOverlay()
                }
                .accessibilityLabel("关闭查找")
                .accessibilityAddTraits(.isButton)

            SessionFindSheet(
                messages: messages,
                query: $findQuery,
                index: $findIndex,
                onJumpToMessage: { messageID in
                    pendingJumpMessageID = messageID
                },
                onDismiss: {
                    dismissFindOverlay()
                }
            )
            .background {
                Color.clear
                    .contentShape(Rectangle())
                    .onTapGesture {}
            }
            .fachuanFloatingCard(cornerRadius: FachuanRadius.panel)
            .padding(.top, 72)
            .padding(.horizontal, 24)
            .transition(.opacity.combined(with: .scale(scale: 0.985, anchor: .top)))
        }
        .transition(.opacity)
        .zIndex(51)
    }

    var macOSCommandPaletteOverlay: some View {
        let localKey = (accountKey ?? userName ?? "anonymous").trimmingCharacters(in: .whitespacesAndNewlines)
        let archived = SessionLocalStore(accountKey: localKey.isEmpty ? "anonymous" : localKey).load().archivedIDs
        return ZStack(alignment: .top) {
            Color.black.opacity(colorScheme == .dark ? 0.36 : 0.14)
                .ignoresSafeArea()
                .contentShape(Rectangle())
                .onTapGesture {
                    FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.12)) {
                        showCommandPaletteOverlay = false
                    }
                }

            SessionCommandPaletteView(
                sessions: sessions,
                scopeOptions: scopeOptions,
                selectedScope: selectedScope,
                pendingSessionIds: pendingSessionIds,
                runningSessionIds: runningSessionIds,
                archivedIDs: archived,
                includeOpenMaterials: onLoadFolder != nil && selectedScope.refId != nil,
                onPickSession: { sessionId in
                    activeDetailSection = .chat
                    onSelectSession(sessionId)
                },
                onPickScope: { option in
                    guard let scope = SessionFilter.scope(from: option) else { return }
                    activeDetailSection = .chat
                    onSelectScope?(scope)
                },
                onAction: { action in
                    switch action {
                    case .newSessionInScope:
                        activeDetailSection = .chat
                        onNewSession(selectedScope)
                    case .openTaskCenter:
                        openTaskCenterView()
                    case .openMaterials:
                        if onLoadFolder != nil, selectedScope.refId != nil {
                            showFolderSheet = true
                        }
                    }
                },
                onDismiss: {
                    FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.12)) {
                        showCommandPaletteOverlay = false
                    }
                }
            )
            .background {
                Color.clear
                    .contentShape(Rectangle())
                    .onTapGesture {}
            }
            .fachuanFloatingCard(cornerRadius: FachuanRadius.panel)
            .padding(.top, 84)
            .padding(.horizontal, 24)
        }
        .transition(.opacity)
        .zIndex(50)
    }

    @ViewBuilder
    var macOSDetailPane: some View {
        switch activeDetailSection {
        case .chat:
            chatContent
        case .skills:
            SkillDrawerSheet(
                skills: skills,
                isEmbedded: true,
                onClose: { activeDetailSection = .chat },
                onToggle: { key, enabled in onToggleSkill?(key, enabled) },
                onCreateSkill: onCreateSkill,
                onDeleteSkill: onDeleteSkill,
                mcp: mcpSlice
            )
            .onExitCommand { activeDetailSection = .chat }
        case .taskCenter:
            TaskCenterView(
                tasks: taskCenterTasks,
                pendingEntries: Array(approvalEntries.values) + Array(questionEntries.values),
                backgroundById: taskCenterBackgroundById,
                synthesisJobs: taskCenterSynthesisJobs,
                sessionScopes: taskCenterSessionScopes,
                onOpenSession: { id in
                    activeDetailSection = .chat
                    onSelectSession(id)
                },
                onResync: { onTaskCenterResync?() },
                isResyncing: taskCenterIsResyncing,
                onCancelTask: onTaskCenterCancel,
                wechatIntakeRecords: wechatIntakeRecords,
                wechatIntakeTotal: wechatIntakeTotal,
                onAskAboutIntake: onAskAboutIntake.map { handler in
                    { record in activeDetailSection = .chat; handler(record) }
                },
                onOpenIntakeInWeb: onOpenIntakeInWeb.map { handler in
                    { record in activeDetailSection = .chat; handler(record) }
                },
                onClose: { activeDetailSection = .chat }
            )
            .onExitCommand { activeDetailSection = .chat }
        }
    }
    #endif

    private var queuedSteerBar: some View {
        HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: "text.bubble")
                .font(FachuanType.micro)
                .accessibilityHidden(true)
            Text("已插话 \(queuedSteers.count) 条，将在本轮生效")
                .font(FachuanType.meta)
                .lineLimit(1)
            Spacer()
            if let onRevokeQueued {
                Button("撤回", action: onRevokeQueued)
                    .font(FachuanType.meta)
                    .buttonStyle(.plain)
            }
        }
        .foregroundStyle(FachuanColor.mutedForeground)
        .padding(.horizontal, FachuanSpacing.lg)
        .padding(.vertical, 4)
    }
}

/// 输入区 Equatable 边界：流式 33ms 文本增量期间，输入区全部值字段均未变化，
/// 直接跳过 `ComposerView` / `ComposerToolbar` / `ComposerNativeEditor` 的整棵子树 diff。
private struct EquatableComposerContainer: View, Equatable {
    let text: Binding<String>
    let draftText: String
    let bgMode: Binding<Bool>
    let bgModeValue: Bool
    let isStreaming: Bool
    let isEnabled: Bool
    let isSteering: Bool
    let canSteer: Bool
    let skills: [SkillOut]
    let hasSession: Bool
    let outputTokens: Int
    let inputTokens: Int
    let contextUsage: ContextUsage?
    let isCompacting: Bool
    let backends: [BackendOption]
    let selectedBackend: String?
    let selectedModel: String
    let selectedThinkingLevel: String
    let mentionScope: SessionScope?
    let mentionDraftGeneration: String?
    let mentionErrorText: String
    let focusRequest: UUID?
    let networkPathStatus: NetworkPathStatus
    let transportFailureKind: TransportFailureKind?
    let activeScopeTitle: String?
    let showsDisclaimerFooter: Bool
    let maxContentWidth: CGFloat
    let turnStatsBubbleID: String?
    let turnStatsDraftKey: DraftKey?
    let scopeOptions: [ScopeOption]
    let selectedScope: SessionScope
    let localDraftMenuTokens: [String]
    let recoverableSendMenuTokens: [String]
    let hasMentionQuery: Bool
    let hasCompactAction: Bool
    let hasPickFolderAction: Bool
    let hasSelectBackendAction: Bool
    let hasSelectModelAction: Bool
    let hasSelectThinkingLevelAction: Bool
    let hasSelectScopeAction: Bool

    let localDraftMenus: [ComposerDraftMenuItem]
    let recoverableSendMenus: [ComposerDraftMenuItem]
    let onSubmit: (SendMode) -> Void
    let onPreview: () -> Void
    let onStop: () -> Void
    let onPickAttachment: () -> Void
    let onMentionQuery: ((String) async -> [MentionCandidate])?
    let onPickMention: (MentionCandidate) -> Bool
    let onCompact: (() -> Void)?
    let onManageSkills: () -> Void
    let onPasteAttachment: @MainActor (OutgoingAttachment) -> Void
    let onPasteFileURLs: @MainActor ([URL]) -> Void
    let onPickFolder: (() -> Void)?
    let onSelectBackend: ((String) -> Void)?
    let onSelectModel: ((String) -> Void)?
    let onSelectThinkingLevel: ((String) -> Void)?
    let onSelectScope: ((SessionScope) -> Void)?

    nonisolated static func == (lhs: EquatableComposerContainer, rhs: EquatableComposerContainer) -> Bool {
        lhs.draftText == rhs.draftText
            && lhs.bgModeValue == rhs.bgModeValue
            && lhs.isStreaming == rhs.isStreaming
            && lhs.isEnabled == rhs.isEnabled
            && lhs.isSteering == rhs.isSteering
            && lhs.canSteer == rhs.canSteer
            && lhs.skills == rhs.skills
            && lhs.hasSession == rhs.hasSession
            && lhs.outputTokens == rhs.outputTokens
            && lhs.inputTokens == rhs.inputTokens
            && lhs.contextUsage == rhs.contextUsage
            && lhs.isCompacting == rhs.isCompacting
            && lhs.backends == rhs.backends
            && lhs.selectedBackend == rhs.selectedBackend
            && lhs.selectedModel == rhs.selectedModel
            && lhs.selectedThinkingLevel == rhs.selectedThinkingLevel
            && lhs.mentionScope == rhs.mentionScope
            && lhs.mentionDraftGeneration == rhs.mentionDraftGeneration
            && lhs.mentionErrorText == rhs.mentionErrorText
            && lhs.focusRequest == rhs.focusRequest
            && lhs.networkPathStatus == rhs.networkPathStatus
            && lhs.transportFailureKind == rhs.transportFailureKind
            && lhs.activeScopeTitle == rhs.activeScopeTitle
            && lhs.showsDisclaimerFooter == rhs.showsDisclaimerFooter
            && lhs.maxContentWidth == rhs.maxContentWidth
            && lhs.turnStatsBubbleID == rhs.turnStatsBubbleID
            && lhs.turnStatsDraftKey == rhs.turnStatsDraftKey
            && lhs.scopeOptions == rhs.scopeOptions
            && lhs.selectedScope == rhs.selectedScope
            && lhs.localDraftMenuTokens == rhs.localDraftMenuTokens
            && lhs.recoverableSendMenuTokens == rhs.recoverableSendMenuTokens
            && lhs.hasMentionQuery == rhs.hasMentionQuery
            && lhs.hasCompactAction == rhs.hasCompactAction
            && lhs.hasPickFolderAction == rhs.hasPickFolderAction
            && lhs.hasSelectBackendAction == rhs.hasSelectBackendAction
            && lhs.hasSelectModelAction == rhs.hasSelectModelAction
            && lhs.hasSelectThinkingLevelAction == rhs.hasSelectThinkingLevelAction
            && lhs.hasSelectScopeAction == rhs.hasSelectScopeAction
    }

    var body: some View {
        ComposerView(
            text: text,
            isStreaming: isStreaming,
            isEnabled: isEnabled,
            isSteering: isSteering,
            canSteer: canSteer,
            background: bgMode,
            onSubmit: onSubmit,
            onPreview: onPreview,
            onStop: onStop,
            onPickAttachment: onPickAttachment,
            onMentionQuery: onMentionQuery,
            onPickMention: onPickMention,
            skills: skills,
            hasSession: hasSession,
            onCompact: onCompact,
            onManageSkills: onManageSkills,
            outputTokens: outputTokens,
            inputTokens: inputTokens,
            contextUsage: contextUsage,
            isCompacting: isCompacting,
            onPasteAttachment: onPasteAttachment,
            onPasteFileURLs: onPasteFileURLs,
            onPickFolder: onPickFolder,
            backends: backends,
            selectedBackend: selectedBackend,
            selectedModel: selectedModel,
            selectedThinkingLevel: selectedThinkingLevel,
            onSelectBackend: onSelectBackend,
            onSelectModel: onSelectModel,
            onSelectThinkingLevel: onSelectThinkingLevel,
            mentionScope: mentionScope,
            mentionDraftGeneration: mentionDraftGeneration,
            mentionErrorText: mentionErrorText,
            focusRequest: focusRequest,
            networkPathStatus: networkPathStatus,
            transportFailureKind: transportFailureKind,
            activeScopeTitle: activeScopeTitle,
            showsDisclaimerFooter: showsDisclaimerFooter,
            maxContentWidth: maxContentWidth,
            turnStatsBubbleID: turnStatsBubbleID,
            turnStatsDraftKey: turnStatsDraftKey,
            scopeOptions: scopeOptions,
            selectedScope: selectedScope,
            onSelectScope: onSelectScope,
            localDraftMenus: localDraftMenus,
            recoverableSendMenus: recoverableSendMenus
        )
    }
}
