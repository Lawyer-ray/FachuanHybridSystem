import Foundation
import FachuanKit
import FachuanKitUI

extension CopilotScreen {
    @MainActor
    func loadCaseNotes(store: CopilotStore) async {
        guard let api = model.memoryNoteAPI else { return }
        let scope = store.currentScope
        let contractId = scope?.kind == .contract ? scope?.refId : nil
        let caseId = scope?.kind == .caseGroup ? scope?.refId : nil
        isLoadingCaseNotes = true
        caseNotesError = nil
        do {
            async let list = api.listNotes(contractId: contractId, caseId: caseId, limit: 50, offset: 0)
            async let snap = api.fetchSnapshot(sessionId: store.currentSessionId)
            caseNotes = try await list
            caseSnapshotText = (try? await snap) ?? ""
            isLoadingCaseNotes = false
        } catch {
            caseNotesError = error.localizedDescription
            isLoadingCaseNotes = false
        }
    }

    func deadlineLoadKey(store: CopilotStore, accountKey: String) -> String {
        guard let scope = store.currentScope, scope.kind == .caseGroup, let id = scope.refId, id > 0 else {
            return "\(accountKey):none"
        }
        return "\(accountKey):case:\(id)"
    }

    /// 仅在案件会话（`scope.kind == .caseGroup`）加载；其它范围清空，不显示预警条。
    @MainActor
    func reloadCaseDeadlines(store: CopilotStore) async {
        guard let scope = store.currentScope, scope.kind == .caseGroup, let caseId = scope.refId, caseId > 0 else {
            caseDeadlines = []
            caseDeadlinesCaseId = nil
            caseDeadlinesLoading = false
            caseDeadlinesLoaded = false
            caseDeadlinesError = nil
            return
        }
        await loadCaseDeadlines(store: store, caseId: caseId)
    }

    @MainActor
    func loadCaseDeadlines(store: CopilotStore, caseId: Int) async {
        guard let api = model.reminderAPI else {
            // API 未接线（未登录 / 登出）：不展示空壳预警条。
            caseDeadlines = []
            caseDeadlinesCaseId = nil
            caseDeadlinesLoading = false
            caseDeadlinesLoaded = false
            caseDeadlinesError = nil
            return
        }
        // 切到新案件时先清空旧案数据，避免上一案期限在新案加载期间闪现。
        let sameCase = caseDeadlinesCaseId == caseId
        caseDeadlinesCaseId = caseId
        if !sameCase {
            caseDeadlines = []
            caseDeadlinesLoaded = false
        }
        caseDeadlinesLoading = true
        caseDeadlinesError = nil
        do {
            let wires = try await api.listCaseReminders(caseId: caseId)
            guard !Task.isCancelled else { return }
            // 切走案件后丢弃迟到响应，避免上一案期限串到本案。
            guard store.currentScope?.kind == .caseGroup, store.currentScope?.refId == caseId else { return }
            caseDeadlines = CaseDeadlineBuilder.makeDeadlines(from: wires, now: Date())
            caseDeadlinesLoaded = true
            caseDeadlinesLoading = false
        } catch {
            guard !Task.isCancelled else { return }
            guard store.currentScope?.kind == .caseGroup, store.currentScope?.refId == caseId else { return }
            caseDeadlines = []
            caseDeadlinesLoaded = true
            caseDeadlinesLoading = false
            caseDeadlinesError = error.localizedDescription
        }
    }

    private func retainReason(for draft: MemoryNoteDraft) -> MemoryNoteRetainReason? {
        if draft.classification == .sessionTemporary { return .sessionOnlyNotPublishable }
        if draft.isContentEmpty { return .emptyContent }
        if draft.isContentTooLong { return .contentTooLong }
        if draft.classification.requiresTrustedTarget {
            guard let target = draft.target else { return .missingTarget }
            if !target.isValid { return .untrustedTarget }
        }
        return nil
    }

    @MainActor
    func publishMemoryNoteOutcome(_ draft: MemoryNoteDraft, store: CopilotStore) async -> MemoryNotePublishOutcome {
        guard let api = model.memoryNoteAPI else {
            return .retained(draft: draft, reason: .permissionDenied)
        }
        if let reason = retainReason(for: draft) {
            return .retained(draft: draft, reason: reason)
        }
        let target = draft.target
        let request = ProjectNoteRequest(
            content: draft.trimmedContent,
            contractId: target?.scope == .contract ? target?.id : nil,
            caseId: target?.scope == .caseFile ? target?.id : nil,
            sessionId: store.currentSessionId,
            kind: draft.kind.wireKind,
            supersedeId: draft.supersedeID
        )
        do {
            let wire = try await api.writeProjectNote(request)
            newNoteRetainReason = nil
            caseNotesError = nil
            if showCaseContext {
                await loadCaseNotes(store: store)
            }
            return .published(note: wire.toMemoryNote(), superseded: nil)
        } catch {
            let reason = MemoryNoteHTTPFailure.retainReason(for: error)
            caseNotesError = "发布失败，草稿已保留：\(error.localizedDescription)"
            store.errorMessage = "发布笔记失败，草稿已保留：\(error.localizedDescription)"
            return .retained(draft: draft, reason: reason)
        }
    }

    @MainActor
    func publishMemoryNote(_ draft: MemoryNoteDraft, store: CopilotStore) async {
        let outcome = await publishMemoryNoteOutcome(draft, store: store)
        switch outcome {
        case .published:
            newNoteRetainReason = nil
            showNewNoteEditor = false
        case .retained(_, let reason):
            newNoteRetainReason = reason
        }
    }

    @MainActor
    func confirmMemoryNoteOutcome(_ draft: MemoryNoteDraft, store: CopilotStore) async -> MemoryNoteConfirmOutcome {
        guard let api = model.memoryNoteAPI else {
            return .retained(draft: draft, reason: .permissionDenied)
        }
        guard let noteID = draft.existingNoteID?.trimmingCharacters(in: .whitespacesAndNewlines), !noteID.isEmpty else {
            return .retained(draft: draft, reason: .noteNotFound)
        }
        if draft.isContentEmpty { return .retained(draft: draft, reason: .emptyContent) }
        if draft.isContentTooLong { return .retained(draft: draft, reason: .contentTooLong) }
        do {
            let wire = try await api.confirmProjectNote(memoryId: noteID, request: NoteConfirmRequest(content: draft.trimmedContent))
            if showCaseContext {
                await loadCaseNotes(store: store)
            }
            return .confirmed(wire.toMemoryNote())
        } catch {
            let reason = MemoryNoteHTTPFailure.retainReason(for: error)
            caseNotesError = "确认项目事实失败：\(error.localizedDescription)"
            return .retained(draft: draft, reason: reason)
        }
    }

    @MainActor
    func confirmMemoryNote(noteID: String, content: String?) async {
        guard let api = model.memoryNoteAPI else { return }
        do {
            _ = try await api.confirmProjectNote(memoryId: noteID, request: NoteConfirmRequest(content: content))
        } catch {
            caseNotesError = "确认项目事实失败：\(error.localizedDescription)"
        }
    }

    @MainActor
    func setupReviewModelsIfNeeded(store: CopilotStore) {
        if snapshotController == nil, let docAPI = model.docWorkspaceAPI {
            snapshotController = SnapshotTimelineController(api: docAPI)
        }
        guard let api = model.reviewSynthesisAPI else { return }
        let apiID = ObjectIdentifier(model)
        if reviewApiBoundID == apiID, reviewModel != nil, synthesisModel != nil, adoptionModel != nil { return }
        reviewApiBoundID = apiID
        let rm = ReviewModel(api: api)
        let sm = SynthesisJobModel(
            api: api,
            kind: store.selectedBackend ?? "pi",
            model: store.selectedModel ?? ""
        )
        let am = AdoptionModel(api: api)
        let monitor = model.taskMonitor
        sm.onTaskCenterRegister = { [weak monitor] _ in
            monitor?.requestRefresh()
        }
        sm.onReviewReloadRequested = { [weak rm, weak am] _ in
            Task { @MainActor in
                await rm?.loadReview()
                if let revId = rm?.result?.reviewId {
                    await am?.load(reviewId: revId)
                }
            }
        }
        reviewModel = rm
        synthesisModel = sm
        adoptionModel = am
    }

    @MainActor
    func loadReviewOptionsIfNeeded() async {
        guard let rm = reviewModel, rm.options == nil, !rm.isLoadingOptions else { return }
        await rm.loadOptions()
    }

    func currentReviewScopeResolution(store: CopilotStore) -> ReviewScopeResolution {
        let sessionId = store.currentSessionId ?? ""
        // 与 Web `AnswerGroupView` 同口径：已翻到顶或总量不足一页（<200）才视为完整窗口。
        // 新建会话首轮落库前 noMoreHistory 恒为 false，旧判断会把每一轮都误阻断。
        let windowComplete = (store.noMoreHistory || store.messages.count < 200)
            && !store.isLoadingHistory && !store.isStreaming
        let mapping = ReviewTurnMapping.fromCompleteTranscript(
            sessionId: sessionId,
            messages: store.messages,
            windowComplete: windowComplete
        )
        // 取最后一条非本地副本的用户提问；若它尚未落库（serverId 为空），保持 0 →
        // 显式阻断，绝不回退到上一条旧提问的轮次静默展示旧评审。
        let lastUser = store.messages.last(where: { $0.role == .user && !$0.isLocalCopy })
        let lastUserMsgId = lastUser?.serverId ?? 0
        let fallbackKinds = store.selectedAgents.isEmpty
            ? (store.selectedBackend.map { [$0] } ?? [])
            : store.selectedAgents.map(\.kind)
        let lanes = lastUserMsgId > 0
            ? ReviewTurnMapping.lanesForTurn(
                userMessageId: lastUserMsgId,
                in: store.messages,
                defaultKind: store.selectedBackend,
                fallbackKinds: fallbackKinds
            )
            : (lastUser != nil
                ? ReviewTurnMapping.lanesForLastTurn(
                    in: store.messages,
                    defaultKind: store.selectedBackend,
                    fallbackKinds: fallbackKinds
                )
                : fallbackKinds)
        // 权威映射优先（用户消息均带 serverId）；刚发完一轮的本地 user 气泡还没有
        // serverId 时，完整窗口下用「第几条 user 消息」补出服务端轮次，避免每轮新会话
        // 都被误阻断（与 Web `AnswerGroupView` 的 reviewTurnOf 同口径）。
        let mappedTurn = lastUserMsgId > 0 ? mapping?.turn(sessionId: sessionId, userMessageId: lastUserMsgId) : nil
        let turn = mappedTurn ?? ReviewTurnMapping.completeTranscriptTurn(
            messages: store.messages,
            windowComplete: windowComplete
        )
        return ReviewScopeResolver.resolve(
            sessionId: sessionId,
            turn: turn,
            userMessageId: lastUserMsgId > 0 ? lastUserMsgId : nil,
            agents: lanes,
            maxLanes: reviewModel?.options?.maxLanes
        )
    }

    @MainActor
    func syncReviewScope(store: CopilotStore) {
        guard let rm = reviewModel, let sm = synthesisModel, let am = adoptionModel else { return }
        let resolution = currentReviewScopeResolution(store: store)
        let changed = rm.scope != resolution.scope || rm.scopeBlockedReason != resolution.blockedReason
        guard changed else { return }
        rm.updateScope(resolution)
        sm.updateScope(resolution)
        am.reset()
        adoptionNoteDraft = ""
        guard resolution.scope != nil else { return }
        Task { @MainActor in
            if rm.options == nil && !rm.isLoadingOptions {
                await rm.loadOptions()
            }
            await rm.loadReview()
            if let revId = rm.result?.reviewId {
                await am.load(reviewId: revId)
            }
            await sm.restore()
        }
    }

    func liveReviewSynthesisView(store: CopilotStore) -> ReviewSynthesisView? {
        guard model.reviewSynthesisAPI != nil else { return nil }
        let rm = reviewModel
        let sm = synthesisModel
        let am = adoptionModel
        let resolution = currentReviewScopeResolution(store: store)
        let availableKinds = store.backends.filter(\.available).map(\.kind)
        return ReviewSynthesisView(
            scope: resolution.scope,
            scopeBlockedReason: resolution.blockedReason,
            options: rm?.options,
            optionsError: rm?.optionsError,
            review: rm?.presentation,
            reviewError: rm?.errorMessage,
            reviewIsRunning: rm?.isRunning ?? false,
            synthesisJob: sm?.jobPresentation,
            synthesis: sm?.synthesis,
            synthesisError: sm?.errorMessage,
            submissionNotice: sm?.submissionNotice,
            synthesisBlockedReason: sm?.blockedReason ?? resolution.blockedReason?.displayText,
            isSubmittingSynthesis: sm?.isSubmitting ?? false,
            isCancellingSynthesis: sm?.isCancelling ?? false,
            withReview: sm?.withReview ?? true,
            selectedKind: sm?.kind ?? (store.selectedBackend ?? "pi"),
            availableKinds: availableKinds.isEmpty ? ["pi"] : availableKinds,
            selectedModel: sm?.model ?? (store.selectedModel ?? ""),
            availableModels: store.backends.first(where: { $0.kind == (sm?.kind ?? store.selectedBackend) })?.models,
            adoption: am?.presentation,
            adoptionNote: adoptionNoteDraft,
            adoptionIsSubmitting: am?.isSubmitting ?? false,
            adoptionError: am?.errorMessage,
            canRunReview: rm?.canRunReview ?? false,
            onRunReview: rm.map { rModel in
                {
                    Task { @MainActor in
                        await rModel.runReview()
                        if let revId = rModel.result?.reviewId {
                            await adoptionModel?.load(reviewId: revId)
                        }
                    }
                }
            },
            onSubmitSynthesis: sm.map { model in { Task { @MainActor in await model.submit() } } },
            onCancelSynthesis: sm.map { model in { Task { @MainActor in await model.cancel() } } },
            onToggleReview: sm.map { model in { flag in model.withReview = flag } },
            onSelectKind: sm.map { model in { kind in model.kind = kind } },
            onSelectModel: sm.map { model in { value in model.model = value } },
            onAdoptLane: am.map { aModel in
                { lane in
                    Task { @MainActor in
                        if aModel.reviewId == nil, let revId = rm?.result?.reviewId {
                            await aModel.load(reviewId: revId)
                        }
                        await aModel.adopt(lane: lane, merged: false, note: adoptionNoteDraft)
                    }
                }
            },
            onAdoptMerged: am.map { aModel in
                {
                    Task { @MainActor in
                        if aModel.reviewId == nil, let revId = rm?.result?.reviewId {
                            await aModel.load(reviewId: revId)
                        }
                        await aModel.adopt(lane: nil, merged: true, note: adoptionNoteDraft)
                    }
                }
            },
            onAdoptionNoteChange: { adoptionNoteDraft = $0 }
        )
    }

    static func precedingUserQuestion(for message: CopilotMessage, in messages: [CopilotMessage]) -> String? {
        guard let index = messages.firstIndex(where: { $0.id == message.id }) else { return nil }
        for candidate in messages[..<index].reversed() where candidate.role == .user {
            let text = MessageActions.stripHiddenBlocks(candidate.content)
                .trimmingCharacters(in: .whitespacesAndNewlines)
            if !text.isEmpty { return text }
        }
        return nil
    }

    /// `@` 引用候选：当前业务范围内的绑定文件夹文件/子目录 + 案件/合同（全局搜索）。
    @MainActor
    static func mentionCandidates(for query: String, store: CopilotStore, owner: DraftOwner) async -> [MentionCandidate] {
        guard store.draftOwner == owner, store.isScopeConfirmed, !Task.isCancelled else { return [] }
        var out: [MentionCandidate] = []
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        if let scope = store.currentScope, let refId = scope.refId, scope.kind != .chat {
            let ownerKind = scope.kind == .caseGroup ? "case" : "contract"
            let rows = await store.loadScopeFolderRows(scope: scope)
            for file in rows where trimmed.isEmpty || file.name.localizedCaseInsensitiveContains(trimmed) {
                out.append(MentionCandidate(
                    kind: "document", label: file.name, sublabel: file.subpath,
                    subpath: file.subpath, ownerKind: ownerKind, ownerId: refId
                ))
            }
        }
        guard store.draftOwner == owner, !Task.isCancelled else { return [] }
        if !trimmed.isEmpty {
            out.append(contentsOf: await store.globalSearchCandidates(query: trimmed))
        }
        guard store.draftOwner == owner, !Task.isCancelled else { return [] }
        return Array(out.prefix(20))
    }

    static func errorDetailText(_ store: CopilotStore) -> String? {
        guard let detail = store.lastErrorDetail, !detail.isEmpty else { return nil }
        if let retry = detail["retry_after"]?.intValue { return "请等待 \(retry) 秒后重试" }
        if let code = store.lastErrorCode, !code.isEmpty { return code }
        return nil
    }
}
