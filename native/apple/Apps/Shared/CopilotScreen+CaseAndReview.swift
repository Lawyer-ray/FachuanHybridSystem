import Foundation
import FachuanKit
import FachuanKitUI

// MARK: - QUALITY §0 #5 评审范围解析缓存

/// `currentReviewScopeResolution` 的输入签名：覆盖它实际读取的每一个字段（会话 id、窗口完整性三态、
/// 选择器、`reviewModel.options.maxLanes`、以及消息数组里会影响力映射/轮次/栏的每条轻量字段）。
/// 消息正文（`content` / `thinking`）不影响解析结果，故意不入签名：流式每 33ms 改正文不会造成重算。
struct ReviewResolutionKey: Equatable, Sendable {
    var sessionId: String
    var windowComplete: Bool
    var selectedBackend: String?
    var selectedAgents: [String]
    var maxLanes: Int?
    var messageCount: Int
    var messagesSignature: UInt64

    /// 消息数组的顺序敏感签名：只取 `ReviewTurnMapping` 读到的字段
    /// （`id`、`role`、`serverId`、`isLocalCopy`、`agentKind`）。
    static func messagesSignature(_ messages: [CopilotMessage]) -> UInt64 {
        var hasher = Hasher()
        hasher.combine(messages.count)
        for message in messages {
            hasher.combine(message.id)
            hasher.combine(message.role.rawValue)
            hasher.combine(message.serverId)
            hasher.combine(message.isLocalCopy)
            hasher.combine(message.agentKind)
        }
        return UInt64(bitPattern: Int64(hasher.finalize()))
    }
}

/// 纯值缓存（与 `SessionStatusCache` 同模式）：同键复用上次解析结果，`buildCount` 供测试钉住不重算。
struct ReviewResolutionCache: Equatable, Sendable {
    struct Entry: Equatable, Sendable {
        var key: ReviewResolutionKey
        var resolution: ReviewScopeResolution
    }

    private(set) var entry: Entry?
    private(set) var buildCount = 0

    func cached(for key: ReviewResolutionKey) -> ReviewScopeResolution? {
        guard let entry, entry.key == key else { return nil }
        return entry.resolution
    }

    @discardableResult
    mutating func refresh(
        for key: ReviewResolutionKey,
        compute: (ReviewResolutionKey) -> ReviewScopeResolution
    ) -> ReviewScopeResolution {
        if let entry, entry.key == key { return entry.resolution }
        buildCount += 1
        let next = compute(key)
        entry = Entry(key: key, resolution: next)
        return next
    }
}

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
            caseDeadlinesLoaded = true; caseDeadlinesLoading = false
            model.syncWidgetSnapshot(deadlines: caseDeadlines)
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

    func currentReviewScopeResolutionKey(store: CopilotStore, messages: [CopilotMessage]? = nil) -> ReviewResolutionKey {
        let resolvedMessages = messages ?? store.messages
        // 与 Web `AnswerGroupView` 同口径：已翻到顶或总量不足一页（<200）才视为完整窗口。
        // 新建会话首轮落库前 noMoreHistory 恒为 false，旧判断会把每一轮都误阻断。
        // R2-006：满页但合并后本地条数 < 200 时不能按条数误判完整；统一走 store 的显式状态。
        let windowComplete = store.isHistoryWindowComplete
            && !store.isLoadingHistory && !store.isStreaming
        return ReviewResolutionKey(
            sessionId: store.currentSessionId ?? "",
            windowComplete: windowComplete,
            selectedBackend: store.selectedBackend,
            selectedAgents: store.selectedAgents.map(\.kind),
            maxLanes: reviewModel?.options?.maxLanes,
            messageCount: resolvedMessages.count,
            messagesSignature: ReviewResolutionKey.messagesSignature(resolvedMessages)
        )
    }

    /// 纯解析（只依赖传入的快照字段，不读 `@Observable` 别名状态；显式 `nonisolated` 供非主线程单测直接调用）。
    nonisolated static func resolveReviewScope(
        sessionId: String,
        windowComplete: Bool,
        messages: [CopilotMessage],
        selectedBackend: String?,
        selectedAgents: [String],
        maxLanes: Int?
    ) -> ReviewScopeResolution {
        let mapping = ReviewTurnMapping.fromCompleteTranscript(
            sessionId: sessionId,
            messages: messages,
            windowComplete: windowComplete
        )
        // 取最后一条非本地副本的用户提问；若它尚未落库（serverId 为空），保持 0 →
        // 显式阻断，绝不回退到上一条旧提问的轮次静默展示旧评审。
        let lastUser = messages.last(where: { $0.role == .user && !$0.isLocalCopy })
        let lastUserMsgId = lastUser?.serverId ?? 0
        let fallbackKinds = selectedAgents.isEmpty
            ? (selectedBackend.map { [$0] } ?? [])
            : selectedAgents
        let lanes = lastUserMsgId > 0
            ? ReviewTurnMapping.lanesForTurn(
                userMessageId: lastUserMsgId,
                in: messages,
                defaultKind: selectedBackend,
                fallbackKinds: fallbackKinds
            )
            : (lastUser != nil
                ? ReviewTurnMapping.lanesForLastTurn(
                    in: messages,
                    defaultKind: selectedBackend,
                    fallbackKinds: fallbackKinds
                )
                : fallbackKinds)
        // 权威映射优先（用户消息均带 serverId）；刚发完一轮的本地 user 气泡还没有
        // serverId 时，完整窗口下用「第几条 user 消息」补出服务端轮次，避免每轮新会话
        // 都被误阻断（与 Web `AnswerGroupView` 的 reviewTurnOf 同口径）。
        let mappedTurn = lastUserMsgId > 0 ? mapping?.turn(sessionId: sessionId, userMessageId: lastUserMsgId) : nil
        let turn = mappedTurn ?? ReviewTurnMapping.completeTranscriptTurn(
            messages: messages,
            windowComplete: windowComplete
        )
        return ReviewScopeResolver.resolve(
            sessionId: sessionId,
            turn: turn,
            userMessageId: lastUserMsgId > 0 ? lastUserMsgId : nil,
            agents: lanes,
            maxLanes: maxLanes
        )
    }

    func currentReviewScopeResolution(store: CopilotStore, messages: [CopilotMessage]? = nil) -> ReviewScopeResolution {
        let resolvedMessages = messages ?? store.messages
        let key = currentReviewScopeResolutionKey(store: store, messages: resolvedMessages)
        return reviewScopeResolution(store: store, messages: resolvedMessages, key: key)
    }

    /// 缓存读路径：同键命中缓存，未命中同步兜底计算但不写 `@State`（body 中禁止写状态）。
    func reviewScopeResolution(
        store: CopilotStore,
        messages: [CopilotMessage]? = nil,
        key: ReviewResolutionKey? = nil
    ) -> ReviewScopeResolution {
        let resolvedMessages = messages ?? store.messages
        let resolvedKey = key ?? currentReviewScopeResolutionKey(store: store, messages: resolvedMessages)
        if let cached = reviewResolutionCache.cached(for: resolvedKey) { return cached }
        return Self.resolveReviewScope(
            sessionId: resolvedKey.sessionId,
            windowComplete: resolvedKey.windowComplete,
            messages: resolvedMessages,
            selectedBackend: resolvedKey.selectedBackend,
            selectedAgents: resolvedKey.selectedAgents,
            maxLanes: resolvedKey.maxLanes
        )
    }

    /// 输入变化时刷新评审范围缓存；同键时不重算、不写状态。
    func refreshReviewResolutionCache(
        store: CopilotStore,
        messages: [CopilotMessage]? = nil,
        key: ReviewResolutionKey? = nil
    ) {
        let resolvedMessages = messages ?? store.messages
        let resolvedKey = key ?? currentReviewScopeResolutionKey(store: store, messages: resolvedMessages)
        var next = reviewResolutionCache
        next.refresh(for: resolvedKey) { key in
            Self.resolveReviewScope(
                sessionId: key.sessionId,
                windowComplete: key.windowComplete,
                messages: resolvedMessages,
                selectedBackend: key.selectedBackend,
                selectedAgents: key.selectedAgents,
                maxLanes: key.maxLanes
            )
        }
        if next != reviewResolutionCache { reviewResolutionCache = next }
    }

    /// R2-003：一个范围是否有资格自动回读评审/综合（纯函数，供单测直接钉）。
    ///
    /// 后端 `GET /review`、`GET /synthesis/jobs`、`GET /synthesis` 对「该轮尚无结果」按契约
    /// 返回 404（Web `useReviewActions` 明确写「404 是正常态」）；客户端每次范围变化都
    /// 无条件三连回读，每选/发会话就多 3 个 404 日志噪声。只有**已经过了评审/综合的回读
    /// 门槛**（完整历史窗口）才自动回读：
    /// - 首屏满页但未翻到顶（窗口不完整）→ 无权威轮次、scope 本就 blocked → 不发；
    /// - 刚建的本地稿/首轮流式前（无任何已落库消息）与单栏会话（评审/综合只对多栏裁决有意义，
    ///   对齐 Web `AnswerGroupView`：单栏不渲染 `ReviewPanel`，根本不发这三条请求；
    ///   后端落库的 12 份 review / 9 份 synthesis 也全是 3–5 栏多答会话）→ 不发。
    ///
    /// 多栏会话的已落库「无评审」轮次仍会发一次三连 —— 客户端无法在不发请求的前提下知道
    /// 该轮有没有评审/综合（后端没有批量状态端点）。要彻底消除只能改后端语义（无结果 204
    /// 或合并端点），不在本批文件所有权内，请在汇报列建议。
    nonisolated static func reviewAutoHydrateShouldFetch(scope: ReviewScope?, windowComplete: Bool) -> Bool {
        guard let scope, windowComplete else { return false }
        return scope.agents.count > 1
    }

    @MainActor
    func syncReviewScope(store: CopilotStore, messages: [CopilotMessage]? = nil, key: ReviewResolutionKey? = nil) {
        guard let rm = reviewModel, let sm = synthesisModel, let am = adoptionModel else { return }
        let resolvedMessages = messages ?? store.messages
        let resolvedKey = key ?? currentReviewScopeResolutionKey(store: store, messages: resolvedMessages)
        let resolution = reviewScopeResolution(store: store, messages: resolvedMessages, key: resolvedKey)
        let changed = rm.scope != resolution.scope || rm.scopeBlockedReason != resolution.blockedReason
        guard changed else { return }
        rm.updateScope(resolution)
        sm.updateScope(resolution)
        am.reset()
        adoptionNoteDraft = ""
        guard resolution.scope != nil else { return }
        // R2-003：只有完整窗口 + 多栏（评审/综合真实适用）才自动回读三连；
        // 单栏/首轮/不完整窗口不发 `/review`、`/synthesis/jobs`、`/synthesis` 的必然 404。
        // 用户在面板里点「生成综合结论/仅跑评审」仍照旧按需提交。
        guard Self.reviewAutoHydrateShouldFetch(scope: resolution.scope, windowComplete: resolvedKey.windowComplete) else {
            if rm.options == nil && !rm.isLoadingOptions {
                Task { @MainActor in await rm.loadOptions() }
            }
            return
        }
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

    func liveReviewSynthesisView(
        store: CopilotStore,
        messages: [CopilotMessage]? = nil,
        key: ReviewResolutionKey? = nil
    ) -> ReviewSynthesisView? {
        guard model.reviewSynthesisAPI != nil else { return nil }
        let rm = reviewModel
        let sm = synthesisModel
        let am = adoptionModel
        let resolution = reviewScopeResolution(store: store, messages: messages, key: key)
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

    /// 错误横幅摘要：兼容后端 `retry_after_seconds` / `retry_after` / camelCase；非数字回退 code。
    static func errorDetailText(_ store: CopilotStore) -> String? {
        FachuanErrorCopy.errorDetailText(detail: store.lastErrorDetail, code: store.lastErrorCode)
    }
}
