// BotChatView 弹层、生命周期响应与审批/提问归属判定。
import Foundation
import SwiftUI
import FachuanKit

extension BotChatView {
    var bodyWithLayoutChrome: some View {
        rootLayout
            .environment(\.markdownRenderCache, renderCache)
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
                    }
                )
                .frame(minWidth: 460, minHeight: 460)
            }
            #endif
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
                workspace.switchSession(id ?? "local")
                workspaceBodyState = .missing
                workspaceCitation = nil
                lastClosedSelection = nil
                detailApprovalID = nil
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
            .sheet(item: pendingQuestionBinding) { pending in
                QuestionSheet(
                    question: pending,
                    scopeText: questionScopeText(pending),
                    isActionable: questionEntries[pending.questionId]?.isActionable,
                    ownershipNote: questionOwnershipNote(pending),
                    onAnswer: { answers, skipped in
                        onAnswer(pending.questionId, answers, skipped)
                    }
                )
            }
    }

    var bodyWithSessionActions: some View {
        bodyWithWorkspaceSheets
            .onChange(of: input.owner) { _, _ in
                importerOwner = nil
                showFolderSheet = false
                review = nil
                attachmentNotice = nil
                dropTargeted = false
                detailApprovalID = nil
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
                showFind = true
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
                    onDeleteSkill: onDeleteSkill
                )
            }
            #endif
            #if os(macOS)
            .overlay {
                if showCommandPaletteOverlay {
                    macOSCommandPaletteOverlay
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

    /// 可关闭的审批详情弹窗绑定：点「详情」或高风险审批点「同意」打开；队列中该审批消失时自动收起。
    var approvalDetailBinding: Binding<PendingApproval?> {
        Binding(
            get: {
                guard let id = detailApprovalID else { return nil }
                return approvals.first { $0.approvalId == id }
            },
            set: { next in
                if next == nil { detailApprovalID = nil }
            }
        )
    }

    var pendingQuestionBinding: Binding<PendingQuestion?> {
        Binding(get: { questions.first }, set: { _ in })
    }
}
