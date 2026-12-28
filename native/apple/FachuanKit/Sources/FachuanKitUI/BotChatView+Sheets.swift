// BotChatView 弹层、生命周期响应与审批/提问归属判定。
import Foundation
import SwiftUI
import FachuanKit

extension BotChatView {
    var bodyWithLayoutChrome: some View {
        rootLayout
            .environment(\.markdownRenderCache, renderCache)
            .environment(\.attachmentDownloadHandler, attachmentDownloadHandlerValue)
            .environment(\.taskCenterPendingOpen, TaskCenterPendingOpenHandler { kind, itemID, sessionID in
                openPendingFromTaskCenter(kind: kind, itemID: itemID, sessionID: sessionID)
            })
            .environment(\.fachuanGlobalApproval, FachuanGlobalApprovalContext(
                mode: mcpSlice.globalApprovalMode,
                onSetMode: mcpSlice.onSetGlobalApprovalMode
            ))
            .background(GeometryReader { proxy in
                Color.clear
                    .onAppear { measuredWidth = proxy.size.width }
                    .onChange(of: proxy.size.width) { _, width in measuredWidth = width }
            })
            .onAppear { loadLayoutPreferences(for: workspaceAccount) }
            .onChange(of: columnVisibility) { _, visibility in
                guard layoutPreferencesLoaded else { return }
                let visible = visibility != .detailOnly
                guard visible != layoutPreferences.sidebarVisible else { return }
                layoutPreferences.sidebarVisible = visible
                saveLayoutPreferences()
            }
            .onChange(of: workspace.isOpen) { _, isOpen in
                guard layoutPreferencesLoaded, layoutPreferences.inspectorOpen != isOpen else { return }
                layoutPreferences.inspectorOpen = isOpen
                saveLayoutPreferences()
            }
    }

    var bodyWithPrimarySheets: some View {
        bodyWithLayoutChrome
            #if os(iOS)
            .sheet(isPresented: $showTaskCenter) {
                TaskCenterView(
                    tasks: taskCenterTasks,
                    pendingEntries: Array(approvalEntries.values) + Array(questionEntries.values),
                    backgroundById: taskCenterBackgroundById,
                    synthesisJobs: taskCenterSynthesisJobs,
                    sessionScopes: taskCenterSessionScopes,
                    onOpenSession: { id in
                        showTaskCenter = false
                        onSelectSession(id)
                    },
                    onResync: { onTaskCenterResync?() },
                    isResyncing: taskCenterIsResyncing,
                    onCancelTask: onTaskCenterCancel,
                    wechatIntakeRecords: wechatIntakeRecords,
                    wechatIntakeTotal: wechatIntakeTotal,
                    onAskAboutIntake: onAskAboutIntake.map { handler in
                        { record in showTaskCenter = false; handler(record) }
                    },
                    onOpenIntakeInWeb: onOpenIntakeInWeb.map { handler in
                        { record in showTaskCenter = false; handler(record) }
                    },
                    onOpenPending: { kind, itemID, sessionID in
                        showTaskCenter = false
                        openPendingFromTaskCenter(kind: kind, itemID: itemID, sessionID: sessionID)
                    }
                )
                .frame(minWidth: 460, minHeight: 460)
            }
            #endif
            #if os(iOS)
            .sheet(isPresented: $showFind) {
                SessionFindSheet(
                    messages: messages,
                    query: $findQuery,
                    index: $findIndex,
                    onJumpToMessage: { messageID in
                        pendingJumpMessageID = messageID
                    }
                )
            }
            #endif
            .onChange(of: selectedAgents) { _, specs in
                let lanes = specs.map {
                    MultiLaneChoice(kind: $0.kind, model: $0.model, thinkingLevel: $0.thinkingLevel)
                }
                if multiLaneSelection.lanes != lanes {
                    multiLaneSelection = MultiLaneSelection(lanes: lanes, defaultKind: selectedBackend)
                }
            }
            .sheet(isPresented: $showMultiLane) {
                MultiLanePickerView(
                    selection: multiLaneSelection,
                    catalog: MultiLaneCatalog(backends: backends, defaultKind: selectedBackend),
                    hasMaterials: input.draft.hasMaterials,
                    isBusy: isStreaming || input.submitting,
                    onToggle: { kind in
                        var next = multiLaneSelection
                        let result = next.toggle(kind)
                        if case .rejected = result { return }
                        multiLaneSelection = next
                        onSelectAgents?(next.lanes.map { AgentSpec(kind: $0.kind, model: $0.model, thinkingLevel: $0.thinkingLevel) })
                    },
                    onSelectModel: { kind, model in
                        var next = multiLaneSelection
                        _ = next.setModel(model, forKind: kind)
                        multiLaneSelection = next
                        onSelectAgents?(next.lanes.map { AgentSpec(kind: $0.kind, model: $0.model, thinkingLevel: $0.thinkingLevel) })
                    },
                    onSelectThinkingLevel: { kind, level in
                        var next = multiLaneSelection
                        _ = next.setThinkingLevel(level, forKind: kind)
                        multiLaneSelection = next
                        onSelectAgents?(next.lanes.map { AgentSpec(kind: $0.kind, model: $0.model, thinkingLevel: $0.thinkingLevel) })
                    }
                )
                .frame(minWidth: 360, minHeight: 420)
            }
            .sheet(isPresented: $showMemoryNote) {
                MemoryNoteEditorView(
                    draft: $memoryDraft,
                    availableTargets: memoryTargets,
                    retainReason: memoryRetainReason,
                    onPublish: (onPublishMemoryAsync != nil || onPublishMemory != nil) ? { draft in
                        if let asyncHandler = onPublishMemoryAsync {
                            guard !isSubmittingMemoryNote else { return }
                            isSubmittingMemoryNote = true
                            Task { @MainActor in
                                let outcome = await asyncHandler(draft)
                                isSubmittingMemoryNote = false
                                switch outcome {
                                case .published:
                                    memoryRetainReason = nil
                                    showMemoryNote = false
                                case .retained(_, let reason):
                                    memoryRetainReason = reason
                                }
                            }
                        } else if let outcome = onPublishMemory?(draft) {
                            switch outcome {
                            case .published:
                                memoryRetainReason = nil
                                showMemoryNote = false
                            case .retained(_, let reason):
                                memoryRetainReason = reason
                            }
                        }
                    } : nil,
                    onConfirmFact: (onConfirmMemoryFactAsync != nil || onConfirmMemoryFact != nil) ? { draft in
                        if let asyncHandler = onConfirmMemoryFactAsync {
                            guard !isSubmittingMemoryNote else { return }
                            isSubmittingMemoryNote = true
                            Task { @MainActor in
                                let outcome = await asyncHandler(draft)
                                isSubmittingMemoryNote = false
                                switch outcome {
                                case .confirmed:
                                    memoryRetainReason = nil
                                    showMemoryNote = false
                                case .retained(_, let reason):
                                    memoryRetainReason = reason
                                }
                            }
                        } else if let outcome = onConfirmMemoryFact?(draft) {
                            switch outcome {
                            case .confirmed:
                                memoryRetainReason = nil
                                showMemoryNote = false
                            case .retained(_, let reason):
                                memoryRetainReason = reason
                            }
                        }
                    } : nil,
                    onCancel: { showMemoryNote = false }
                )
                .frame(minWidth: 420, minHeight: 480)
            }
    }

    var bodyWithWorkspaceSheets: some View {
        bodyWithPrimarySheets
            .sheet(isPresented: $showReviewSynthesis) {
                if let reviewSynthesis {
                    ScrollView { reviewSynthesis.padding(FachuanSpacing.md) }
                        .frame(minWidth: 460, minHeight: 520)
                }
            }
            .sheet(isPresented: Binding(
                get: { workspace.isOpen && !showsDockedInspector },
                set: { if !$0 { workspace.close() } }
            )) {
                if workspace.isOpen && !showsDockedInspector {
                    workspaceInspectorView
                        .frame(minWidth: 380, minHeight: 460)
                }
            }
            .onChange(of: currentSessionId) { _, id in
                #if os(macOS)
                if activeDetailSection != .chat {
                    activeDetailSection = .chat
                }
                #endif
                // 历史附件下载与预览属于上一个会话的上下文：切会话立即取消并清场。
                resetAttachmentDownloadState()
                workspace.switchSession(id ?? "local")
                workspaceBodyState = .missing
                workspaceCitation = nil
                lastClosedSelection = nil
                detailApprovalID = nil
                approvalQueue = PendingQueueSelection()
                questionQueue = PendingQueueSelection()
                resetFullExportState(notice: nil)
                onSnapshotAnchorChange?(nil)
            }
            .onAppear { consumeWorkspaceReopenTrigger(workspaceReopenTrigger) }
            .onChange(of: workspaceReopenTrigger) { _, next in
                consumeWorkspaceReopenTrigger(next)
            }
            .onChange(of: workspaceAccount) { _, account in
                if workspace.account != account {
                    workspace = WindowWorkspaceState(account: account, session: currentSessionId ?? "local")
                    workspaceBodyState = .missing
                    workspaceCitation = nil
                    lastClosedSelection = nil
                    draftArtifacts.removeAll()
                    onSnapshotAnchorChange?(nil)
                }
                loadLayoutPreferences(for: account)
            }
            .onChange(of: workspace.isOpen) { _, open in
                onInspectorOpenChange?(open)
            }
            .onAppear {
                consumeTaskCenterTrigger(openTaskCenterTrigger)
                onInspectorOpenChange?(workspace.isOpen)
                // 启动后只发令牌，由 ComposerNativeEditor 等窗口 key 再异步拉焦点（不 onAppear 硬抢）。
                requestComposerFocus()
                syncPendingQueueSelection()
            }
            .onChange(of: approvals.map(\.approvalId)) { _, _ in
                syncPendingQueueSelection()
            }
            .onChange(of: questions.map(\.questionId)) { _, _ in
                syncPendingQueueSelection()
            }
            .onChange(of: currentSessionId) { _, _ in
                consumePendingQueueRequest()
            }
            .onChange(of: messages.count) { _, _ in
                advanceFullExportIfNeeded()
            }
            .onChange(of: hasOlder) { _, _ in
                advanceFullExportIfNeeded()
            }
            .onChange(of: isLoadingOlder) { _, _ in
                advanceFullExportIfNeeded()
            }
            .onDisappear {
                fullExportWatchdog?.cancel()
                fullExportWatchdog = nil
                resetAttachmentDownloadState()
            }
            .onChange(of: openTaskCenterTrigger) { _, next in
                consumeTaskCenterTrigger(next)
            }
            .onChange(of: focusComposerTrigger) { _, trigger in
                guard trigger != nil else { return }
                requestComposerFocus()
            }
            .onChange(of: showFind) { _, presented in
                if !presented { requestComposerFocus() }
            }
            .sheet(item: pendingQuestionBinding) { presented in
                // `sheet(item:)` 闭包参数是首次弹出快照；队列切换时动态读取当前选中提问并以 id 重建表单。
                let pending = selectedQuestion ?? presented
                let queue = orderedQuestions
                let ids = queue.map(\.questionId)
                QuestionSheet(
                    question: pending,
                    scopeText: questionScopeText(pending),
                    isActionable: questionEntries[pending.questionId]?.isActionable,
                    ownershipNote: questionOwnershipNote(pending),
                    queuedCount: queue.count,
                    queueIndex: questionQueue.index(in: ids) ?? 0,
                    onSelectPrevious: {
                        questionQueue.step(-1, in: orderedQuestions.map(\.questionId))
                    },
                    onSelectNext: {
                        questionQueue.step(1, in: orderedQuestions.map(\.questionId))
                    },
                    onAnswer: { answers, skipped in
                        onAnswer(pending.questionId, answers, skipped)
                    }
                )
                .id(pending.questionId)
            }
    }

    var bodyWithSessionActions: some View {
        bodyWithWorkspaceSheets
            .onChange(of: input.owner) { _, _ in
                importerOwner = nil
                showFolderSheet = false
                review = nil
                attachmentNotice = nil
                resetAttachmentDownloadState()
                dropTargeted = false
                detailApprovalID = nil
                resetFullExportState(notice: nil)
            }
            .sheet(item: $previewAttachment) { item in
                DownloadedAttachmentPreviewSheet(
                    item: item,
                    onShare: {
                        #if os(iOS)
                        shareDownloadedAttachment($0)
                        #else
                        _ = $0
                        #endif
                    },
                    onClose: { previewAttachment = nil }
                )
            }
            .onChange(of: sessions.map(\.sessionId)) { _, current in
                readingStore.prune(keepingSessionIDs: Set(current))
            }
            #if os(macOS)
            .onReceive(NotificationCenter.default.publisher(for: .fachuanFindInSession)) { note in
                guard SessionWindowNotification.shouldHandle(notificationObject: note.object,
                                                             userInfo: note.userInfo,
                                                             windowToken: windowToken,
                                                             isActive: isActive,
                                                             allowUntargeted: true) else { return }
                openFindOverlay()
            }
            .onReceive(NotificationCenter.default.publisher(for: .fachuanStopStreaming)) { note in
                guard SessionWindowNotification.shouldHandle(notificationObject: note.object,
                                                             userInfo: note.userInfo,
                                                             windowToken: windowToken,
                                                             isActive: isActive,
                                                             allowUntargeted: true) else { return }
                if isStreaming { onStop() }
            }
            .onReceive(NotificationCenter.default.publisher(for: .fachuanToggleInspector)) { note in
                guard SessionWindowNotification.shouldHandle(notificationObject: note.object,
                                                             userInfo: note.userInfo,
                                                             windowToken: windowToken,
                                                             isActive: isActive,
                                                             allowUntargeted: true) else { return }
                toggleWorkspaceInspector()
            }
            #endif
            .onReceive(NotificationCenter.default.publisher(for: .fachuanOpenTaskCenter)) { note in
                guard SessionWindowNotification.shouldHandle(notificationObject: note.object,
                                                             userInfo: note.userInfo,
                                                             windowToken: windowToken,
                                                             isActive: isActive,
                                                             allowUntargeted: true) else { return }
                openTaskCenterView()
            }
            .sheet(item: $review) { snapshot in
                SendReview(snapshot: snapshot, recovering: recovering, canRecover: input.draft.isEmpty) {
                    if recovering { input.recover(snapshot.id) }
                    else { input.confirm(snapshot) }
                }
            }
            #if os(iOS)
            .sheet(isPresented: $showSkillDrawer) {
                SkillDrawerSheet(
                    skills: skills,
                    onToggle: { key, enabled in onToggleSkill?(key, enabled) },
                    onCreateSkill: onCreateSkill,
                    onDeleteSkill: onDeleteSkill,
                    mcp: mcpSlice
                )
            }
            #endif
            #if os(macOS)
            .overlay {
                if showCommandPaletteOverlay {
                    macOSCommandPaletteOverlay
                } else if showFind {
                    macOSFindOverlay
                }
            }
            #endif
            .dynamicTypeSize(...DynamicTypeSize.xxxLarge)
    }

    // MARK: - 目录树 sheet 与审批/提问绑定

    @ViewBuilder
    var folderTreeSheet: some View {
        if let onLoadFolder, let scope = currentScope, let ownerId = scope.refId {
            FolderTreeSheet(
                title: scope.kind == .caseGroup ? "案件材料" : "合同材料",
                ownerKind: scope.kind == .caseGroup ? "case" : "contract",
                ownerId: ownerId,
                loadEntries: { subpath in await onLoadFolder(scope, subpath) },
                onPick: { pick in
                    showFolderSheet = false
                    _ = input.pickMention(MentionCandidate(
                        kind: pick.isFolder ? "folder" : "document",
                        label: pick.name,
                        sublabel: pick.subpath,
                        subpath: pick.subpath,
                        ownerKind: pick.kind,
                        ownerId: pick.ownerId
                    ))
                }
            )
        } else {
            Text("当前会话没有绑定文件夹")
                .font(FachuanType.small)
                .foregroundStyle(FachuanColor.mutedForeground)
                .padding(FachuanSpacing.xl)
        }
    }

    func approvalOwnershipNote(_ approval: PendingApproval) -> String? {
        guard let entry = approvalEntries[approval.approvalId] else {
            return approval.sessionId == nil || approval.sessionId?.isEmpty == true ? "审批未关联会话，归属不明，暂不能处理。" : nil
        }
        if entry.ownership == .unassigned { return "审批未关联会话，归属不明，暂不能处理。" }
        if entry.ownership == .unverifiedSession { return "审批所属会话尚未确认，暂不能处理。" }
        if entry.stale { return "审批可能已超时或等待进程失效，请先重新同步确认。" }
        return nil
    }

    func questionOwnershipNote(_ question: PendingQuestion) -> String? {
        guard let entry = questionEntries[question.questionId] else {
            return question.sessionId.isEmpty ? "提问未关联会话，归属不明，暂不能回答。" : nil
        }
        if entry.ownership == .unassigned { return "提问未关联会话，归属不明，暂不能回答。" }
        if entry.ownership == .unverifiedSession { return "提问所属会话尚未确认，暂不能回答。" }
        if entry.stale { return "提问可能已超时或等待进程失效，请先重新同步确认。" }
        return nil
    }

    func questionScopeText(_ question: PendingQuestion) -> String? {
        if let scope = currentScope, !question.sessionId.isEmpty, question.sessionId == currentSessionId {
            let name = scope.title.isEmpty ? (scope.kind == .caseGroup ? "案件 #\(scope.refId ?? 0)" : "项目 #\(scope.refId ?? 0)") : scope.title
            return scope.kind == .caseGroup ? "本案 · \(name)" : "本委托 · \(name)"
        }
        return nil
    }

    /// 待审批队列（按到达序号 / createdAt 稳定排序）：InlineApprovalBar 与 ApprovalSheet 共用同一顺序。
    var orderedApprovals: [PendingApproval] {
        PendingQueueOrdering.approvals(approvals, entries: approvalEntries)
    }

    /// 待答提问队列（与审批同口径稳定排序）。
    var orderedQuestions: [PendingQuestion] {
        PendingQueueOrdering.questions(questions, entries: questionEntries)
    }

    /// 当前悬浮条展示的审批：由 `approvalQueue` 选中 id 决定；选中项消失时回退第一条。
    var selectedApproval: PendingApproval? {
        let queue = orderedApprovals
        guard let id = approvalQueue.selectedID(in: queue.map(\.approvalId)) else { return nil }
        return queue.first { $0.approvalId == id }
    }

    /// 当前提问弹窗展示的提问：由 `questionQueue` 选中 id 决定；选中项消失时回退第一条。
    var selectedQuestion: PendingQuestion? {
        let queue = orderedQuestions
        guard let id = questionQueue.selectedID(in: queue.map(\.questionId)) else { return nil }
        return queue.first { $0.questionId == id }
    }

    /// 队列变化时同步选中态：新项到达或选中项消失 → 回退第一条；同时消费任务中心带入的选择请求。
    func syncPendingQueueSelection() {
        approvalQueue.sync(ids: orderedApprovals.map(\.approvalId))
        questionQueue.sync(ids: orderedQuestions.map(\.questionId))
        consumePendingQueueRequest()
    }

    /// 任务中心「审批 / 回答」入口：先切会话，待列表同步到目标项后再选中并打开对应弹层。
    func openPendingFromTaskCenter(kind: PendingKind, itemID: String, sessionID: String?) {
        pendingQueueRequest = PendingQueueRequest(kind: kind, itemID: itemID, sessionID: sessionID)
        if let sessionID, !sessionID.isEmpty, sessionID != currentSessionId {
            onSelectSession(sessionID)
            return
        }
        consumePendingQueueRequest()
    }

    /// 只在目标待办实际出现后消费请求；会话尚未切完或列表未到时保留，下一次队列变化再试。
    func consumePendingQueueRequest() {
        guard let request = pendingQueueRequest else { return }
        switch request.kind {
        case .approval:
            let ids = orderedApprovals.map(\.approvalId)
            guard ids.contains(request.itemID) else { return }
            approvalQueue.select(request.itemID, in: ids)
            detailApprovalID = request.itemID
            pendingQueueRequest = nil
        case .question:
            let ids = orderedQuestions.map(\.questionId)
            guard ids.contains(request.itemID) else { return }
            questionQueue.select(request.itemID, in: ids)
            pendingQueueRequest = nil
        }
    }

    /// 可关闭的审批详情弹窗绑定：点「详情」或高风险审批点「同意」打开；队列中该审批消失时自动收起。
    var approvalDetailBinding: Binding<PendingApproval?> {
        Binding(
            get: {
                guard let id = detailApprovalID else { return nil }
                return orderedApprovals.first { $0.approvalId == id }
            },
            set: { next in
                if next == nil { detailApprovalID = nil }
            }
        )
    }

    var pendingQuestionBinding: Binding<PendingQuestion?> {
        Binding(get: { selectedQuestion }, set: { _ in })
    }
}
